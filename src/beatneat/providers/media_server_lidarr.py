"""Read Lidarr's v1 tag-writing configuration and root folders."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Literal, TypeGuard, cast

from beatneat.providers.media_server_http import MediaServerRequestError

if TYPE_CHECKING:
    from beatneat.providers.http import HttpResponse
    from beatneat.providers.media_server_http import MediaServerRequester

type LidarrTagWriteMode = Literal["no", "newFiles", "allFiles", "sync"]
type LidarrTagSettingsStatus = Literal["known", "unknown", "unavailable"]

_TAG_WRITE_MODES = ("no", "newFiles", "allFiles", "sync")


@dataclass(frozen=True, slots=True)
class LidarrTagSettings:
    """Observed server settings for an advisory overlap check."""

    status: LidarrTagSettingsStatus
    mode: LidarrTagWriteMode | None = None
    roots: tuple[str, ...] = field(default=(), repr=False)
    scrub_audio_tags: bool | None = None
    embed_cover_art: bool | None = None


def read_lidarr_tag_settings(requester: MediaServerRequester, credential: str) -> LidarrTagSettings:
    """Read the known tag mode and configured roots using header authentication."""

    if not credential.strip():
        return LidarrTagSettings("unavailable")
    headers = {"Accept": "application/json", "X-Api-Key": credential}
    try:
        metadata_response = requester.send(
            "GET", "/api/v1/config/metadataprovider", headers=headers
        )
        if metadata_response.status != 200:
            return LidarrTagSettings("unavailable")
        metadata = _json_body(metadata_response)
        if not isinstance(metadata, dict):
            return LidarrTagSettings("unknown")
        mode = metadata.get("writeAudioTags")
        if not isinstance(mode, str) or mode not in _TAG_WRITE_MODES:
            return LidarrTagSettings("unknown")

        roots_response = requester.send("GET", "/api/v1/rootfolder", headers=headers)
        if roots_response.status != 200:
            return LidarrTagSettings("unavailable")
        roots = _root_paths(_json_body(roots_response))
        if roots is None:
            return LidarrTagSettings("unknown")
    except MediaServerRequestError:
        return LidarrTagSettings("unavailable")

    return LidarrTagSettings(
        status="known",
        mode=cast(LidarrTagWriteMode, mode),
        roots=roots,
        scrub_audio_tags=_optional_bool(metadata.get("scrubAudioTags")),
        embed_cover_art=_optional_bool(metadata.get("embedCoverArt")),
    )


def _json_body(response: HttpResponse) -> object:
    try:
        return json.loads(response.body.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Lidarr response contains an ambiguous JSON object.")
    return document


def _root_paths(document: object) -> tuple[str, ...] | None:
    if not isinstance(document, list):
        return None

    roots: list[str] = []
    for entry in document:
        if not isinstance(entry, dict):
            return None
        path = entry.get("path")
        if not _is_absolute_root(path):
            return None
        roots.append(path)
    return tuple(dict.fromkeys(roots))


def _is_absolute_root(value: object) -> TypeGuard[str]:
    if not isinstance(value, str) or not value.isprintable() or value != value.strip():
        return False
    windows_form = value.replace("/", "\\")
    if windows_form.startswith(("\\\\?\\", "\\\\.\\")):
        return False
    if PureWindowsPath(windows_form).is_absolute():
        # PureWindowsPath includes the server and share inside its anchor.
        return ".." not in windows_form.split("\\")
    path = PurePosixPath(value)
    return path.is_absolute() and ".." not in path.parts


def _optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
