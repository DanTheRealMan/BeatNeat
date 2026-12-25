"""Small advisory records of the last completed media-server follow-up.

0.9.9: Kodi's devices share one record, with the last answer of each. Together they are only as
well as the worst one, and a device that nobody asked is not known: the answer of one never
speaks for another.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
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
_MAX_RECORD_BYTES: Final = 16_384
# The answers of a device that leave nothing to look at.
_WELL: Final = frozenset(
    {"accepted", "checked", "clear", "deferred", "ok", "shared_library", "waiting"}
)


@dataclass(frozen=True, slots=True)
class MediaServerHealth:
    label: str
    state: str
    checked_at: datetime | None = None
    # 0.8.63: how many changes wait to be sent, and a short plain detail (a version number).
    waiting: int = 0
    detail: str = ""
    # 0.9.9: which device it is; of Kodi's devices together: the ones whose state this is.
    device: str = ""


@dataclass(frozen=True, slots=True)
class EnabledServer:
    """0.9.9: a server that is on; each Kodi device is one. ``key`` stands for its address."""

    key: str
    kind: str
    name: str
    url: str


def enabled_servers(settings: UserSettings) -> tuple[EnabledServer, ...]:
    found = []
    for kind, (field, label) in _SERVER_FIELDS.items():
        value = getattr(settings, field)
        several = isinstance(value, list | tuple)
        for server in value if several else (value,):
            if server.enabled:
                name = str(server.label) if several else label
                key = _identity(f"{kind}|{server.url}")[:16]
                found.append(EnabledServer(key, kind, name, str(server.url)))
    return tuple(found)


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
            if key == "kodi":
                answers = result.get("answers")
                document["devices"] = _device_answers(
                    path, settings, answers if isinstance(answers, Mapping) else {}, stamp
                )
            with temp.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(document, stream)
            os.replace(temp, path)
        except OSError:
            pass
        finally:
            with suppress(OSError):
                temp.unlink(missing_ok=True)


def _read_record(path: Path) -> dict[str, Any]:
    """A saved record; empty when there is none that can be read."""

    try:
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(_MAX_RECORD_BYTES + 1)
        document = json.loads(raw) if len(raw) <= _MAX_RECORD_BYTES else None
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _saved_answers(document: Mapping[str, Any]) -> dict[str, Any]:
    devices = document.get("devices")
    return dict(devices) if isinstance(devices, dict) else {}


def _device_answers(
    path: Path, settings: UserSettings, answers: Mapping[object, object], stamp: str
) -> dict[str, Any]:
    """The last answer of each Kodi that is on: ``answers`` has (state, detail) by address, for
    the devices that were asked now. The others keep theirs."""

    saved = _saved_answers(_read_record(path))
    found: dict[str, Any] = {}
    for server in enabled_servers(settings):
        answer = answers.get(server.url)
        if server.kind != "kodi":
            continue
        if isinstance(answer, tuple):
            state, detail = answer
            found[server.key] = {"state": state, "checked_at": stamp, "detail": str(detail)[:64]}
        elif server.key in saved:
            found[server.key] = saved[server.key]
    return found


def _health(document: object, label: str, device: str = "") -> MediaServerHealth:
    """One saved answer in the form that everybody reads; "unknown" when it is none."""

    if isinstance(document, Mapping):
        state, checked = document.get("state"), document.get("checked_at")
        if isinstance(state, str) and state in _STATES and isinstance(checked, str):
            try:
                moment = datetime.fromisoformat(checked)
            except ValueError:
                moment = datetime.min
            waiting, detail = document.get("waiting"), document.get("detail")
            if moment.tzinfo is not None:
                return MediaServerHealth(
                    label,
                    state,
                    moment,
                    waiting if type(waiting) is int and waiting >= 0 else 0,
                    detail[:64] if isinstance(detail, str) and detail.isprintable() else "",
                    device,
                )
    return MediaServerHealth(label, "unknown", device=device)


def _after_last_job(
    last: MediaServerHealth, devices: list[MediaServerHealth]
) -> list[MediaServerHealth]:
    """A job can fail after its devices answered. Its problem is then one of every device that it
    asked, or of all when nobody knows which."""

    asked = [device for device in devices if device.checked_at == last.checked_at]
    if (
        last.checked_at is None
        or last.state in _WELL
        or any(device.state not in _WELL for device in asked)
    ):
        return devices
    return [
        replace(device, state=last.state, checked_at=last.checked_at, detail=last.detail)
        if device in (asked or devices)
        else device
        for device in devices
    ]


def _together(last: MediaServerHealth, devices: Sequence[MediaServerHealth]) -> MediaServerHealth:
    """Kodi's devices in one line: the ones with a problem, else the ones nobody asked, else what
    the last job said, as old as the oldest answer."""

    asked = [device for device in devices if device.checked_at is not None]
    trouble = [device for device in asked if device.state not in _WELL]
    unasked = [device for device in devices if device.checked_at is None]
    if worst := trouble or unasked:
        names = ", ".join(item.device for item in worst if item.state == worst[0].state)
        return replace(worst[0], waiting=last.waiting, device=names)
    oldest = min(asked, key=lambda device: device.checked_at or datetime.max.replace(tzinfo=UTC))
    if last.checked_at is None:  # another device was switched on or off since
        return replace(oldest, state="clear", device="")
    return replace(last, checked_at=oldest.checked_at)


def read_media_server_health(
    settings: UserSettings, data_dir: Path, *, each_device: bool = False
) -> tuple[MediaServerHealth, ...]:
    """Read matching saved health for enabled servers without any provider traffic. One line for
    each program; with ``each_device`` (0.9.9) one for each Kodi."""

    folder = data_dir / _FOLDER
    found: list[MediaServerHealth] = []
    for key, (field, label) in _SERVER_FIELDS.items():
        connection = _connection(settings, field)
        if not connection.enabled:
            continue
        document = _read_record(folder / f"{key}.json")
        same = document.get("identity") == _identity(connection.url)
        last = _health(document if same else None, label)
        kodis = [server for server in enabled_servers(settings) if server.kind == key == "kodi"]
        if len(kodis) < 2:
            if last.checked_at is None and kodis:  # another device was switched on or off
                last = _health(_saved_answers(document).get(kodis[0].key), label)
            found.append(last)
            continue
        saved = _saved_answers(document)
        devices = _after_last_job(
            last, [_health(saved.get(server.key), label, server.name) for server in kodis]
        )
        found.extend(devices if each_device else (_together(last, devices),))
    return tuple(found)
