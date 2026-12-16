"""Small advisory records of the last completed media-server follow-up."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final
from uuid import uuid4

from beatneat.config import UserSettings

_SERVER_FIELDS: Final = {
    "jellyfin": ("media_server_jellyfin", "Jellyfin"),
    "emby": ("media_server_emby", "Emby"),
    "navidrome": ("media_server_navidrome", "Navidrome"),
    "lidarr": ("media_server_lidarr", "Lidarr"),
    # 0.8.63: JRiver Media Center and Kodi (phase 1, "Keep up with moves"). Kodi's devices
    # share one row: it is enabled while any device is, and its identity is their addresses.
    "jriver": ("media_server_jriver", "JRiver"),
    "kodi": ("media_server_kodi", "Kodi"),
}
_STATES: Final = frozenset(
    {
        "accepted",
        "clear",
        "warning",
        "failed",
        "partial",
        "unmapped",
        "unknown",
        "unavailable",
        "deferred",
        "credential_missing",
        "not_configured",
        "checked",
        "ok",
        # 0.8.63 (JRiver): changes wait to be sent; the program did not answer; its version is
        # newer than tested or has no "don't touch the file" option; it saves managed fields in
        # file tags; its trusted certificate changed; it refused the stored password.
        "waiting",
        "not_answering",
        "version_not_tested",
        "too_old",
        "tag_settings",
        "certificate_changed",
        "credential_rejected",
        # 0.8.63 (Kodi): "Update library on startup" is on; the device shares its library with
        # an earlier one (written through that one only).
        "startup_scan",
        "shared_library",
        # 0.8.64 (JRiver phase 2): a removed copy's history could not be carried.
        "history_not_carried",
        # 0.8.67 (Navidrome): its last scan reported a problem, such as a folder that is away.
        "scan_problem",
    }
)
_FOLDER: Final = "media-server-health"
_MAX_RECORD_BYTES: Final = 2048


@dataclass(frozen=True, slots=True)
class MediaServerHealth:
    label: str
    state: str
    checked_at: datetime | None = None
    # 0.8.63: how many changes wait to be sent, and a short plain detail (a version number).
    waiting: int = 0
    detail: str = ""


def _identity(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _Connection:
    enabled: bool
    url: str


def _connection(settings: UserSettings, field: str) -> _Connection:
    """A server's connection; Kodi's devices count as one (0.8.63)."""

    value = getattr(settings, field)
    if isinstance(value, list | tuple):
        enabled = [device for device in value if device.enabled]
        return _Connection(bool(enabled), "|".join(sorted(device.url for device in enabled)))
    return _Connection(bool(value.enabled), str(value.url))


def save_media_server_health(
    data_dir: Path,
    settings: UserSettings,
    servers: Mapping[str, Mapping[str, object]],
    *,
    now: datetime | None = None,
) -> None:
    """Keep status and time only. This telemetry cannot change a refresh result."""

    folder = data_dir / _FOLDER
    if folder.is_symlink():
        return
    stamp = (now or datetime.now(UTC)).isoformat()
    for key, result in servers.items():
        if key not in _SERVER_FIELDS:
            continue
        state = result.get("status")
        if not isinstance(state, str) or state not in _STATES:
            continue
        field, _label = _SERVER_FIELDS[key]
        connection = _connection(settings, field)
        if not connection.enabled:
            continue
        path = folder / f"{key}.json"
        temp = folder / f".{key}-{uuid4().hex}.tmp"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            document: dict[str, object] = {
                "identity": _identity(connection.url),
                "checked_at": stamp,
                "state": state,
            }
            waiting = result.get("waiting")
            if type(waiting) is int and waiting >= 0:
                document["waiting"] = waiting
            detail = result.get("detail")
            if isinstance(detail, str) and detail.isprintable():
                document["detail"] = detail[:64]
            with temp.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(document, stream)
            os.replace(temp, path)
        except OSError:
            pass
        finally:
            with suppress(OSError):
                temp.unlink(missing_ok=True)


def _load_media_server_health(path: Path, url: str, label: str) -> MediaServerHealth:
    try:
        if path.is_symlink() or not path.is_file():
            return MediaServerHealth(label, "unknown")
        with path.open("rb") as stream:
            raw = stream.read(_MAX_RECORD_BYTES + 1)
        if len(raw) > _MAX_RECORD_BYTES:
            return MediaServerHealth(label, "unknown")
        document = json.loads(raw)
        if isinstance(document, dict) and document.get("identity") == _identity(url):
            state = document.get("state")
            checked = document.get("checked_at")
            if isinstance(state, str) and state in _STATES and isinstance(checked, str):
                moment = datetime.fromisoformat(checked)
                waiting = document.get("waiting")
                detail = document.get("detail")
                if moment.tzinfo is not None:
                    return MediaServerHealth(
                        label,
                        state,
                        moment,
                        waiting if type(waiting) is int and waiting >= 0 else 0,
                        detail[:64] if isinstance(detail, str) and detail.isprintable() else "",
                    )
    except (OSError, ValueError):
        pass
    return MediaServerHealth(label, "unknown")


def read_media_server_health(
    settings: UserSettings, data_dir: Path
) -> tuple[MediaServerHealth, ...]:
    """Read matching saved health for enabled servers without any provider traffic."""

    folder = data_dir / _FOLDER
    return tuple(
        MediaServerHealth(label, "unknown")
        if folder.is_symlink()
        else _load_media_server_health(folder / f"{key}.json", connection.url, label)
        for key, (field, label) in _SERVER_FIELDS.items()
        if (connection := _connection(settings, field)).enabled
    )
