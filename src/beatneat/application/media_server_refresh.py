"""Notify configured media servers after verified media changes."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from beatneat.application.media_server_health import (
    read_media_server_health,
    save_media_server_health,
)
from beatneat.application.media_server_settings import (
    absolute_media_server_path,
    map_navidrome_path,
    map_network_path,
    map_server_path,
    server_paths_overlap,
    trusted_certificate_for,
)
from beatneat.providers.credentials import (
    CredentialResolutionError,
    CredentialResolver,
    SecureCredentialResolver,
)
from beatneat.providers.media_server_http import (
    MediaServerKind,
    MediaServerRequester,
    MediaServerRequestError,
    media_server_credential_reference,
    navidrome_password_reference,
)
from beatneat.providers.media_server_jellyfin_emby import (
    MediaUpdateType,
    PlaylistRequests,
    notify_library_changes,
)
from beatneat.providers.media_server_lidarr import read_lidarr_tag_settings
from beatneat.providers.media_server_navidrome import NavidromeClient

if TYPE_CHECKING:
    from beatneat.application.media_server_settings import (
        MediaServerConnection,
        NavidromeConnection,
    )
    from beatneat.config import UserSettings

type MediaChange = tuple[str, MediaUpdateType]
type RefreshResult = dict[str, object]

_MEDIA_UPDATES_PER_REQUEST = 2_048
_MEDIA_UPDATE_BODY_TARGET = 250_000
_LIDARR_WARNING = {
    "newFiles": "Lidarr can retag shared files on import, including manual imports.",
    "allFiles": "Lidarr can retag existing files in shared folders when it imports them.",
    "sync": "Lidarr can rewrite tags in shared folders as its MusicBrainz metadata changes.",
}


def navidrome_sign_in(credentials: CredentialResolver, url: str) -> dict[str, str] | None:
    """The player key stored for this address, else the password an earlier release stored."""

    if key := credentials.resolve(media_server_credential_reference("navidrome", url)):
        return {"api_key": key}
    if password := credentials.resolve(navidrome_password_reference(url)):
        return {"password": password}
    return None


def media_servers_enabled(settings: UserSettings) -> bool:
    return any(
        connection.enabled
        for connection in (
            settings.media_server_jellyfin,
            settings.media_server_emby,
            settings.media_server_navidrome,
            settings.media_server_lidarr,
            settings.media_server_jriver,
            *settings.media_server_kodi,
        )
    )


def _notification_batches(changes: Sequence[MediaChange]) -> Iterator[list[MediaChange]]:
    batch: list[MediaChange] = []
    size = 0
    for change in changes:
        # JSON escapes non-ASCII and Windows separators. Reserve room for field names and the
        # event type as well as the encoded path before approaching the wire size limit.
        entry_bytes = len(json.dumps(change[0])) + 64
        if batch and (
            len(batch) >= _MEDIA_UPDATES_PER_REQUEST
            or size + entry_bytes > _MEDIA_UPDATE_BODY_TARGET
        ):
            yield batch
            batch = []
            size = 0
        batch.append(change)
        size += entry_bytes
    if batch:
        yield batch


@dataclass(frozen=True, slots=True)
class MediaServerPreview:
    targets: dict[str, RefreshResult]
    mapped: dict[str, frozenset[MediaChange]]


def navidrome_sidecar(change: MediaChange) -> bool:
    """The artist-image and M3U journals project these files for Navidrome scans."""
    path = absolute_media_server_path(change[0])
    return path is not None and (
        path.suffix.casefold() in {".m3u", ".m3u8"}
        or path.name.casefold() in {"artist.jpg", "artist.jpeg", "artist.png"}
    )


def _mapped_notices(
    connection: MediaServerConnection, changes: Sequence[MediaChange]
) -> Iterator[tuple[MediaChange, MediaChange]]:
    for path, kind in changes:
        mapped = map_server_path(path, connection.mappings)
        if mapped is not None:
            yield (path, kind), (mapped, kind)


def _mapped_scan_scopes(
    connection: NavidromeConnection, changes: Sequence[MediaChange]
) -> Iterator[tuple[MediaChange, tuple[int, str]]]:
    for change in changes:
        target = map_navidrome_path(change[0], connection.mappings)
        if target is not None:
            yield change, target


class MediaServerRefresh:
    """Best-effort server requests with per-server results and credential isolation."""

    def __init__(
        self,
        settings: Callable[[], UserSettings],
        *,
        credentials: CredentialResolver | None = None,
        requester: Callable[[str], MediaServerRequester] = MediaServerRequester,
        health_data_directory: Path | None = None,
    ) -> None:
        self._settings = settings
        self._credentials = credentials or SecureCredentialResolver()
        self._requester = requester
        self._health_data_directory = health_data_directory

    def any_integration_enabled(self) -> bool:
        return media_servers_enabled(self._settings())

    def preview_changes(self, changes: Sequence[MediaChange]) -> MediaServerPreview:
        """Count the mapped changes and planned requests without connecting to any server."""

        settings = self._settings()
        all_changes = changes
        changes = tuple(change for change in changes if not navidrome_sidecar(change))
        health = (
            {}
            if self._health_data_directory is None
            else {
                item.label: item
                for item in read_media_server_health(settings, self._health_data_directory)
            }
        )
        targets: dict[str, RefreshResult] = {}
        mapped: dict[str, frozenset[MediaChange]] = {}

        def add(name: str, ready: bool, matched: frozenset[MediaChange], requests: int) -> None:
            last = health.get(name)
            targets[name] = {
                "status": ("ready" if matched else "unmapped") if ready else "not_configured",
                "mapped_change_count": len(matched),
                "request_count": requests,
                "last_reply": (
                    None
                    if last is None or last.checked_at is None
                    else {"status": last.state, "at": last.checked_at.isoformat()}
                ),
            }
            mapped[name] = matched

        for name, connection in (
            ("Jellyfin", settings.media_server_jellyfin),
            ("Emby", settings.media_server_emby),
        ):
            if connection.enabled:
                ready = bool(connection.url and connection.mappings)
                notices = dict(_mapped_notices(connection, changes)) if ready else {}
                requests = sum(
                    1 for _ in _notification_batches(tuple(dict.fromkeys(notices.values())))
                )
                add(name, ready, frozenset(notices), requests)

        navidrome = settings.media_server_navidrome
        if navidrome.enabled:
            ready = bool(navidrome.url and navidrome.username and navidrome.mappings)
            scopes = dict(_mapped_scan_scopes(navidrome, all_changes)) if ready else {}
            # One scan of everything, after the last write.
            add("Navidrome", ready, frozenset(scopes), int(bool(scopes)))

        lidarr = settings.media_server_lidarr
        if lidarr.enabled:
            ready = bool(lidarr.url and lidarr.mappings)
            overlapping = frozenset(
                change
                for change in changes
                if ready
                and any(
                    server_paths_overlap(change[0], mapping.local_root)
                    for mapping in lidarr.mappings
                )
            )
            add("Lidarr", ready, overlapping, 0)

        jriver = settings.media_server_jriver
        if jriver.enabled:
            # 0.8.63: JRiver's exact lines need its values now, so they are previewed with
            # media_servers.waiting.preview; this preview counts the mapped changes only.
            ready = bool(jriver.url and jriver.mappings)
            matched = frozenset(
                change
                for change in changes
                if ready and map_network_path(change[0], jriver.mappings) is not None
            )
            add("JRiver", ready, matched, 0)
            targets["JRiver"]["update_mode"] = settings.jriver_update_mode
            targets["JRiver"]["exact_preview"] = "media_servers.waiting.preview"

        # 0.8.63: each Kodi device; its exact lines (scans, history, cached covers) are
        # previewed with media_servers.waiting.preview as JRiver's are.
        for device in settings.media_server_kodi:
            if not device.enabled:
                continue
            ready = bool(device.url and device.username and device.mappings)
            matched = frozenset(
                change
                for change in changes
                if ready and map_network_path(change[0], device.mappings) is not None
            )
            # A device may be named after another server or have the same name as a sibling.
            name = device.label
            if name in {"JRiver", "Jellyfin", "Emby", "Lidarr", "Navidrome"} or name in targets:
                name = f"Kodi ({device.label})"
                number = 2
                while name in targets:
                    name = f"Kodi ({device.label}) {number}"
                    number += 1
            add(name, ready, matched, 0)
            targets[name]["update_mode"] = settings.kodi_update_mode
            targets[name]["exact_preview"] = "media_servers.waiting.preview"
        return MediaServerPreview(targets, mapped)

    def refresh_changes(self, changes: Sequence[MediaChange]) -> dict[str, RefreshResult]:
        if not changes:
            return {}
        settings = self._settings()
        jobs: dict[str, Callable[[], RefreshResult]] = {}
        if settings.media_server_jellyfin.enabled:
            jobs["jellyfin"] = lambda: self._refresh_files(
                "jellyfin", settings.media_server_jellyfin, changes
            )
        if settings.media_server_emby.enabled:
            jobs["emby"] = lambda: self._refresh_files("emby", settings.media_server_emby, changes)
        if len(jobs) <= 1:
            results = {server: run() for server, run in jobs.items()}
        else:
            with ThreadPoolExecutor(
                max_workers=len(jobs), thread_name_prefix="media-server-refresh"
            ) as pool:
                pending = {server: pool.submit(run) for server, run in jobs.items()}
                results = {server: future.result() for server, future in pending.items()}
        if self._health_data_directory is not None:
            save_media_server_health(self._health_data_directory, settings, results)
        return results

    def _credential(self, server: MediaServerKind, url: str) -> str | None:
        return self._credentials.resolve(media_server_credential_reference(server, url))

    def _requester_for_playlists(
        self, server: Literal["jellyfin", "emby"], url: str
    ) -> PlaylistRequests | None:
        credential = self._credential(server, url)
        return PlaylistRequests(self._requester(url), server, credential) if credential else None

    def _refresh_files(
        self,
        server: Literal["jellyfin", "emby"],
        connection: MediaServerConnection,
        changes: Sequence[MediaChange],
    ) -> RefreshResult:
        if not connection.url or not connection.mappings:
            return {"status": "not_configured"}
        updates = tuple(dict.fromkeys(target for _, target in _mapped_notices(connection, changes)))
        if not updates:
            return {"status": "unmapped"}
        requested = 0
        try:
            credential = self._credential(server, connection.url)
            if not credential:
                return {"status": "credential_missing"}
            requester = self._requester(connection.url)
            for batch in _notification_batches(updates):
                notify_library_changes(
                    requester, server=server, credential=credential, updates=batch
                )
                requested += len(batch)
        except (CredentialResolutionError, MediaServerRequestError, ValueError):
            return {"status": "partial" if requested else "failed", "requested": requested}
        return {"status": "accepted", "requested": requested}

    def navidrome_client(self, connection: NavidromeConnection) -> NavidromeClient:
        """A client for one attempt. A missing or unreadable key reads as a connection problem."""

        try:
            sign_in = navidrome_sign_in(self._credentials, connection.url)
            if sign_in is not None:
                trusted = trusted_certificate_for(
                    self._settings().media_server_trusted_certificates, "navidrome", connection.url
                )
                requester = (
                    self._requester(connection.url)
                    if trusted is None
                    else MediaServerRequester(
                        connection.url,
                        pinned_sha256=trusted.sha256,
                        pinned_other_name=trusted.other_name,
                    )
                )
                return NavidromeClient(requester, username=connection.username, **sign_in)
        except (CredentialResolutionError, ValueError):
            pass
        raise MediaServerRequestError(
            "Store a Navidrome player API key for this address in Settings.",
            reason="invalid_configuration",
        )

    def check_lidarr(self, library_roots: Sequence[str]) -> RefreshResult:
        """Warn only about configured Lidarr roots overlapping mapped library folders."""

        settings = self._settings()
        connection = settings.media_server_lidarr
        result = self._check_lidarr(library_roots, connection)
        if self._health_data_directory is not None:
            save_media_server_health(self._health_data_directory, settings, {"lidarr": result})
        return result

    def _check_lidarr(
        self, library_roots: Sequence[str], connection: MediaServerConnection
    ) -> RefreshResult:
        if not connection.enabled:
            return {"status": "disabled", "message": "The Lidarr check is off."}
        if not connection.url or not connection.mappings:
            return {
                "status": "not_configured",
                "message": "Set a Lidarr address and folder mappings.",
            }
        mapped = {
            map_server_path(library, (mapping,)) or mapping.server_root
            for mapping in connection.mappings
            for library in library_roots
            if server_paths_overlap(library, mapping.local_root)
        }
        if not mapped:
            return {
                "status": "unmapped",
                "message": "No library folders match the Lidarr mappings.",
            }
        unavailable: RefreshResult = {
            "status": "unavailable",
            "message": "Lidarr did not return its tag settings.",
        }
        try:
            credential = self._credential("lidarr", connection.url)
            if not credential:
                return {
                    "status": "credential_missing",
                    "message": "Store the Lidarr credential first.",
                }
            observed = read_lidarr_tag_settings(self._requester(connection.url), credential)
        except (CredentialResolutionError, MediaServerRequestError, ValueError):
            return unavailable
        if observed.status == "unavailable":
            return unavailable
        if observed.status == "unknown" or observed.mode is None:
            return {"status": "unknown", "message": "Lidarr did not confirm its tag-writing mode."}

        shared = sum(
            any(server_paths_overlap(root, remote) for remote in mapped) for root in observed.roots
        )
        if not shared:
            return {
                "status": "unmapped",
                "message": "Lidarr lists no roots overlapping this library.",
            }
        warning = _LIDARR_WARNING.get(observed.mode)
        return {
            "status": "clear" if warning is None else "warning",
            "mode": observed.mode,
            "overlap_count": shared,
            "message": warning or "Lidarr has tag writing off for its shared folders.",
        }
