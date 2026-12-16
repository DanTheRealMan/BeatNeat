"""Kodi's library: the Test, the read-only Check, the history copy, the Clean on request and a
cover refresh for one folder (0.8.63, phase 1).

* **Test** (:meth:`KodiLibrary.test_connection`): for an HTTPS address the certificate and
  whether it is trusted, the version and its tested range, the web-server user (Kodi checks it
  on every request) and a folder mapping suggested from a few songs Kodi names (never saved on
  its own). Plain HTTP to another device adds a note: the password travels unencrypted.
* **Check** (:meth:`KodiLibrary.check`): read-only, song pages of 2,500 with their counted total.
  The version; Kodi's "Update library on startup" (the owner keeps it off: BeatNeat asks
  Kodi to scan right after its own changes) and "Allow remote control from applications on
  other systems" (it opens port 9090, which has no password); whether the device shares its
  library with an earlier one; each music source (below); counts (songs in mapped folders,
  matched, songs whose files are gone, library files Kodi lacks) and samples.
  0.8.64: whether **Kodi: Playlist folder** is set, reachable from this computer and has
  playlists (``application/kodi_playlists.playlist_folder_check``; reported even when Kodi
  does not answer, and never "unreachable" for what BeatNeat can't tell).
* **History copy** (:meth:`KodiLibrary.copy_history`): each song's user rating, plays and last
  played for the mapped folders, read-only, once per library (shared devices are read once).
* **Music sources (0.8.64, Kodi phase 2, finding 1).** Kodi 22 refuses ``Files.GetDirectory``
  for every file-system path (``providers/media_server_kodi.FOLDERS_REFUSED_EVIDENCE``), so a
  refusal says only that BeatNeat can't tell, never that a source is unreachable. Each source
  is checked from this computer instead: its folder here (through the mappings), and whether
  any of its songs is on disk; a source whose folder isn't reachable here, or none of whose
  songs is on disk, looks missing. Kodi's own library address for it
  (``musicdb://sources/<id>/``) is read too, and reported.
* **Clean on request** (:meth:`KodiLibrary.preview_clean`, :meth:`KodiLibrary.clean`): Kodi's
  Clean removes every song whose file it can't find, with its history, and has no folder option.
  So it runs only from Tools, after a preview of the exact songs it would remove, and only while
  every mapped folder is reachable on this computer, no music source looks missing (above) and
  every song Kodi lists is in a mapped folder (otherwise the preview could not be exact). Just
  before it is sent everything is checked again; the removed songs' history is journaled first.
  Afterwards the songs Kodi still lists are counted: songs it removed beyond the preview's (a
  share Kodi itself couldn't reach) are reported. Kodi can't put removed songs back, so it has
  no Undo.
* **Cover refresh for a folder** (:meth:`KodiLibrary.preview_covers`,
  :meth:`KodiLibrary.refresh_covers`): the cached pictures of one folder's songs and folder
  images on every enabled device, with a preview of what is removed and no backup or Undo (the
  picture comes back from the file).
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.jriver_follow_up import FollowUpRefused, separator_for
from beatneat.application.jriver_library import (
    certificate_document,
    inventory_folders,
    is_loopback_address,
    suggest_for_roots,
)
from beatneat.application.kodi_cover_guidance import COVER_GUIDANCE
from beatneat.application.kodi_follow_up import (
    CONFIRMATION_MINUTES,
    IMAGE_SUFFIXES,
    LABEL,
    SERVER,
    KodiFollowUp,
    KodiSettings,
    KodiWaiting,
    song_history,
)
from beatneat.application.kodi_playlists import playlist_folder_check
from beatneat.application.media_server_settings import (
    NetworkPathMapping,
    absolute_media_server_path,
    local_path_for_server,
    map_network_path,
)
from beatneat.db.media_server_follow_up import HistoryRow, latest_preview
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_kodi import (
    OTHER_SYSTEMS,
    PAGE_SIZE,
    UPDATE_ON_STARTUP,
    KodiClient,
    KodiError,
    KodiSong,
    KodiSource,
    KodiSupport,
    ListState,
    last_played_seconds,
    wanted_cover_urls,
)
from beatneat.providers.server_endpoint import parse_server_endpoint

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.config import UserSettings

type Progress = Callable[[int, int, str], None]
SAMPLE_LIMIT: Final = 20
CLEAN_PREVIEW_LINES: Final = 100
_BACKUP_CHUNK: Final = 60
_DISCOVERY_SAMPLES: Final = 5
_COVER_FILES_LIMIT: Final = 500
STARTUP_OPTION: Final = "Update library on startup"
OTHER_SYSTEMS_OPTION: Final = "Allow remote control from applications on other systems"


def _plain(error: Exception) -> str:
    message = str(error)
    return message if message else "Kodi did not answer."


def _songs(count: int) -> str:
    return f"{count:,} {'song' if count == 1 else 'songs'}"


def _cached_covers(count: int) -> str:
    return f"{count:,} cached {'cover' if count == 1 else 'covers'}"


def _digest(songs: Sequence[KodiSong]) -> str:
    """The Clean's songs as the preview saw them: each id with its file (0.8.64, T1018: an id
    that names another file since is another song)."""

    pairs = sorted(f"{song.songid} {song.file}" for song in songs)
    return hashlib.sha256("\n".join(pairs).encode()).hexdigest()


def _name_of(path: str) -> str:
    return PureWindowsPath(path).name if "\\" in path else PurePath(path).name


class KodiLibrary:
    """The Test, the Check, the history copy, the Clean and cover refreshes (see the module)."""

    def __init__(
        self,
        follow_up: KodiFollowUp,
        factory: sessionmaker[Session],
        settings: Callable[[], UserSettings],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._follow_up = follow_up
        self._factory = factory
        self._settings = settings
        self._clock = clock

    # ---- the Test --------------------------------------------------------------------------
    def test_connection(self, device: str | None = None) -> dict[str, Any]:
        try:
            view = self._follow_up.device(device) if device else self._first_device()
        except FollowUpRefused as refusal:
            return {"server": SERVER, "status": "not_configured", "message": str(refusal)}
        if not view.connection.url:
            return {
                "server": SERVER,
                "device": view.name,
                "status": "not_configured",
                "message": f"Enter {view.possessive} web-server address.",
            }
        endpoint = parse_server_endpoint(
            view.connection.url, service="Media server", allow_base_path=True
        )
        result: dict[str, Any] = {
            "server": SERVER,
            "device": view.name,
            "address": endpoint.base_url,
        }
        notes: list[str] = []
        if endpoint.scheme == "http" and not is_loopback_address(endpoint.host):
            notes.append(
                "Kodi checks the password on every request, so it travels unencrypted on your "
                "network."
            )
        certificate = certificate_document(view, self._clock())
        if certificate is not None:
            result["certificate"] = certificate
            if certificate.get("status") not in {"trusted", "system"}:
                result["status"] = "certificate_" + str(certificate.get("status"))
                result["message"] = _certificate_message(view, certificate)
                result["notes"] = notes
                return result
        try:
            client, support = self._follow_up.connect(view)
        except MediaServerRequestError as error:
            status = "credential_rejected" if error.status == 401 else "not_answering"
            return {**result, "status": status, "message": _plain(error), "notes": notes}
        except (FollowUpRefused, ValueError) as refusal:
            return {**result, "status": "not_configured", "message": str(refusal), "notes": notes}
        result["version"] = support.document()
        result["suggested_mapping"] = self._discover(client)
        result["status"] = {"tested": "ok", "untested": "version_not_tested"}.get(
            support.state, "too_old"
        )
        result["message"] = _version_message(view.label, support)
        result["notes"] = notes
        return result

    def _first_device(self) -> KodiSettings:
        devices = self._follow_up.devices()
        if not devices:
            raise FollowUpRefused("Add a Kodi device in Settings.")
        enabled = [view for view in devices if view.connection.enabled]
        return (enabled or devices)[0]

    def _discover(self, client: KodiClient) -> dict[str, Any] | None:
        from sqlalchemy import text

        pairs: list[tuple[str, str]] = []
        with self._factory() as session:
            rows = session.execute(
                text(
                    "SELECT path FROM inventory_records WHERE status != 'unavailable' "
                    "ORDER BY id LIMIT 200"
                )
            ).all()
            roots = [str(row[0]) for row in session.execute(text("SELECT path FROM scan_roots"))]
        seen: set[str] = set()
        for (path,) in rows:
            name = _name_of(str(path))
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            try:
                songs, _total = client.songs_page(
                    0, 10, {"field": "filename", "operator": "is", "value": name}
                )
            except MediaServerRequestError:
                continue
            matches = [song for song in songs if _name_of(song.file).casefold() == name.casefold()]
            if len(matches) == 1:
                pairs.append((str(path), matches[0].file))
            if len(pairs) >= _DISCOVERY_SAMPLES or len(seen) >= 3 * _DISCOVERY_SAMPLES:
                break
        suggestion = suggest_for_roots(pairs, roots)
        if suggestion is None:
            return None
        return {**suggestion, "samples": len(pairs), "saved": False}

    # ---- the Check ---------------------------------------------------------------------------
    def check(
        self,
        device: str | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        try:
            view = self._follow_up.device(device)
            client, support = self._follow_up.connect(view)
            startup = _setting(client, UPDATE_ON_STARTUP)
            other_systems = _setting(client, OTHER_SYSTEMS)
            sources = client.music_sources()
            tally = _SourceTally(sources)
            # 0.8.64 (finding 1): what Kodi says of each folder (Kodi 22 refuses them all:
            # can't tell) and of each source's own library address.
            folder_states = {path: client.list_state(path) for path in tally.paths}
            library_states = {
                source.sourceid: client.list_state(address)
                for source in sources
                if source.sourceid is not None and (address := source.library_address) is not None
            }
        except MediaServerRequestError as error:
            return {
                "server": SERVER,
                "status": "not_answering",
                "message": _plain(error),
                "playlist_folder": playlist_folder_check(view.connection),
            }
        except (FollowUpRefused, ValueError) as refusal:
            return {"server": SERVER, "status": "not_configured", "message": str(refusal)}
        shared = self._shares_with(view)
        mappings = view.connection.mappings
        folders = inventory_folders(self._factory, mappings)
        library = {path.casefold(): path for files in folders.values() for path in files}

        def report(done: int, total: int) -> None:
            if progress is not None:
                progress(done, total, f"Checking {view.label}")

        # 0.8.64: whether its playlist folder is set, reachable and has playlists.
        playlists = playlist_folder_check(view.connection)
        try:
            songs, total, stopped = client.all_songs(is_cancelled=is_cancelled, progress=report)
        except MediaServerRequestError as error:
            return {
                "server": SERVER,
                "status": "not_answering",
                "message": _plain(error),
                "playlist_folder": playlists,
            }
        counts = Counter[str]()
        gone: list[str] = []
        missing: list[str] = []
        found: set[str] = set()
        for song in songs:
            counts["songs"] += 1
            local = local_path_for_server(song.file, mappings)
            if local is None:
                counts["outside_mapped_folders"] += 1
                tally.add(song.file, present=False)
            elif local.casefold() in library:
                counts["matched"] += 1
                found.add(local.casefold())
                tally.add(song.file, present=True)
            elif not self._follow_up.file_exists(local):
                counts["files_gone"] += 1
                tally.add(song.file, present=False)
                if len(gone) < SAMPLE_LIMIT:
                    gone.append(local)
            else:
                counts["not_in_library"] += 1
                tally.add(song.file, present=True)
        if not stopped:
            for key, path in library.items():
                if key not in found:
                    counts["missing_in_kodi"] += 1
                    if len(missing) < SAMPLE_LIMIT:
                        missing.append(path)
        rows = tally.rows(
            mappings,
            self._follow_up.folder_exists,
            complete=not stopped,
            kodi=folder_states,
            library=library_states,
        )
        messages = _check_messages(view, support, startup, other_systems, shared, rows, counts)
        # A folder that is blank or listed is a note; any other state is a warning.
        if playlists["state"] in {"not_set", "reachable"}:
            messages["notes"].append(str(playlists["message"]))
        else:
            messages["warnings"].append(str(playlists["message"]))
        latest = self._follow_up.history.latest(view.scope)
        return {
            "server": SERVER,
            "device": view.name,
            "status": "stopped" if stopped else "warning" if messages["warnings"] else "clear",
            "version": support.document(),
            "settings": {
                "update_library_on_startup": startup,
                "remote_control_from_other_systems": other_systems,
            },
            "shared_library": None if shared is None else {"shares_with": shared.name},
            "sources": {
                "count": len(rows),
                "kodi_lists_folders": bool(rows)
                and all(row.get("kodi") == "listed" for row in rows),
                "missing": [row["path"] for row in rows if row["missing"]][:SAMPLE_LIMIT],
                "unknown_to_library": [
                    row["path"]
                    for row in rows
                    if row.get("library") == "cant_tell" and row["songs"]
                ][:SAMPLE_LIMIT],
                "details": rows[:SAMPLE_LIMIT],
            },
            "playlist_folder": playlists,
            "counts": {
                "songs": total,
                "songs_read": counts["songs"],
                "matched": counts["matched"],
                "files_gone": counts["files_gone"],
                "not_in_library": counts["not_in_library"],
                "outside_mapped_folders": counts["outside_mapped_folders"],
                "missing_in_kodi": counts["missing_in_kodi"],
            },
            "samples": {"files_gone": gone, "missing_in_kodi": missing},
            "history_copy": None
            if latest is None
            else {
                "finished_at": None
                if latest["finished_at"] is None
                else latest["finished_at"].isoformat(),
                "entry_count": latest["entry_count"],
            },
            "warnings": messages["warnings"],
            "notes": messages["notes"],
            "message": " ".join(messages["warnings"])
            or f"{view.label} matches BeatNeat's library.",
        }

    def _shares_with(self, view: KodiSettings) -> KodiSettings | None:
        devices = [item for item in self._follow_up.enabled_devices() if item.configured]
        if len(devices) < 2:
            return None
        return self._follow_up.shared_library(devices).get(view.scope)

    # ---- the history copy -------------------------------------------------------------------
    def copy_history(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Each library's history, once per library (a device sharing an earlier device's
        library is read through that one). ``checkpoint`` keeps each device's copy and
        position, so a Pause continues where it left off, after a restart too."""

        devices = [view for view in self._follow_up.enabled_devices() if view.configured]
        if not devices:
            return {"server": SERVER, "status": "disabled"}
        state: dict[str, dict[str, Any]] = {
            str(key): dict(value)
            for key, value in (checkpoint or {}).items()
            if isinstance(value, Mapping)
        }
        shared = self._follow_up.shared_library(devices) if len(devices) > 1 else {}
        store = self._follow_up.history
        results: list[dict[str, Any]] = []
        for view in devices:
            mine = state.get(view.scope) or {}
            if mine.get("done") or shared.get(view.scope) is not None:
                continue
            try:
                client, _support = self._follow_up.connect(view)
            except MediaServerRequestError as error:
                results.append(
                    {"device": view.name, "status": "not_answering", "message": _plain(error)}
                )
                continue
            copy_id = mine.get("copy_id")
            start = int(mine.get("next") or 0)
            # 0.8.63 (T1002): a copy goes on only under the mappings it began with, and only
            # while its copy is still open (a downgrade and upgrade between remove it); else a
            # fresh copy starts, and an open one of other mappings is closed as failed.
            mapping = _mapping_key(view)
            resumable = isinstance(copy_id, str) and store.resumable(copy_id, SERVER, view.scope)
            if resumable and mine.get("mappings") != mapping:
                store.finish(str(copy_id), "failed", scope=view.scope)
                resumable = False
            if not resumable:
                copy_id, start = store.begin(SERVER, view.scope), 0
            copy_id = str(copy_id)
            kept = 0
            position = start
            size = PAGE_SIZE
            total: int | None = None
            try:
                while total is None or position < total:
                    if is_cancelled is not None and is_cancelled():
                        return {
                            "server": SERVER,
                            "status": "stopped",
                            "copy_id": copy_id,
                            "kept": kept,
                        }
                    try:
                        songs, total = client.songs_page(position, position + size)
                    except MediaServerRequestError as error:
                        if error.reason != "too_large" or size <= 100:
                            raise
                        size //= 2  # an answer past the 1 MB limit: read smaller pages
                        continue
                    rows = _history_rows(songs, view)
                    kept += store.add(copy_id, rows)
                    position += size
                    state[view.scope] = {"copy_id": copy_id, "next": position, "mappings": mapping}
                    if save_checkpoint is not None:
                        save_checkpoint(state)
                    if progress is not None:
                        progress(
                            min(position, total),
                            total,
                            f"Copying {view.possessive} ratings and plays",
                        )
                    if not songs:
                        break
            except MediaServerRequestError as error:
                store.finish(copy_id, "stopped")
                results.append({"device": view.name, "status": "stopped", "message": _plain(error)})
                state.pop(view.scope, None)
                continue
            count = store.finish(copy_id, "completed")
            state[view.scope] = {"done": True}
            if save_checkpoint is not None:
                save_checkpoint(state)
            results.append(
                {
                    "device": view.name,
                    "status": "completed",
                    "copy_id": copy_id,
                    "entry_count": count,
                }
            )
        statuses = {item["status"] for item in results}
        return {
            "server": SERVER,
            "status": "completed" if statuses <= {"completed"} else "partial",
            "devices": results,
            "entry_count": sum(int(item.get("entry_count") or 0) for item in results),
        }

    # ---- Clean on request ----------------------------------------------------------------------
    def _clean_device(self, device: str | None) -> KodiSettings:
        view = self._follow_up.device(device)
        if self._settings().kodi_clean == "never":
            raise FollowUpRefused("Kodi: Clean the library is set to Never in Settings.")
        shared = self._shares_with(view)
        if shared is not None:
            raise FollowUpRefused(
                f"{view.label} shares its library with {shared.label}. Clean it through "
                f"{shared.label}."
            )
        return view

    def _clean_checks(
        self, view: KodiSettings, client: KodiClient
    ) -> tuple[list[str], list[KodiSong], int]:
        """Why a Clean is refused now (empty when it may go), the songs it would remove and
        how many songs Kodi lists. 0.8.64 (finding 1): only what this computer sees decides;
        Kodi 22 refuses to list folders, and its refusal never says one is unreachable."""

        reasons: list[str] = []
        mappings = view.connection.mappings
        for mapping in mappings:
            if not self._follow_up.folder_exists(mapping.local_root):
                reasons.append(f"The folder {mapping.local_root} is not reachable here.")
        if reasons:
            return reasons, [], 0
        tally = _SourceTally(client.music_sources())
        songs, total, _stopped = client.all_songs()
        outside = 0
        stale: list[KodiSong] = []
        for song in songs:
            local = local_path_for_server(song.file, mappings)
            if local is None:
                outside += 1
                tally.add(song.file, present=False)
            elif not self._follow_up.file_exists(local):
                stale.append(song)
                tally.add(song.file, present=False)
            else:
                tally.add(song.file, present=True)
        for row in tally.rows(mappings, self._follow_up.folder_exists):
            if row["missing"]:
                reasons.append(_missing_reason(view, row))
        # 0.8.64 (finding 1, bus 0124): Kodi's own library must still know each source that
        # has songs (its musicdb://sources/<id>/ address answers; it does on Kodi 22).
        for source in tally.sources:
            address = source.library_address
            if (
                address is not None
                and any(tally.songs[folder] for folder in source.paths)
                and client.list_state(address) != "listed"
            ):
                reasons.append(_unknown_source_reason(view, source.paths[0]))
        if outside:
            reasons.append(
                f"{view.label} lists {outside:,} songs outside your mapped folders, so the "
                "preview can't say whether Clean would remove them. Map their folders first."
            )
        return reasons, stale, max(total, len(songs))

    def preview_clean(self, device: str | None = None) -> dict[str, Any]:
        try:
            view = self._clean_device(device)
            client, support = self._follow_up.connect(view)
        except FollowUpRefused as refusal:
            return {
                "server": SERVER,
                "status": "refused",
                "reasons": [str(refusal)],
                "message": str(refusal),
            }
        except MediaServerRequestError as error:
            return {"server": SERVER, "status": "not_answering", "message": _plain(error)}
        if not support.changes:
            message = _version_message(view.label, support)
            return {"server": SERVER, "status": "refused", "reasons": [message], "message": message}
        try:
            reasons, stale, _total = self._clean_checks(view, client)
        except MediaServerRequestError as error:
            return {"server": SERVER, "status": "not_answering", "message": _plain(error)}
        if reasons:
            return {
                "server": SERVER,
                "device": view.name,
                "status": "refused",
                "reasons": reasons,
                "message": "Clean is refused: " + " ".join(reasons),
            }
        if not stale:
            return {
                "server": SERVER,
                "device": view.name,
                "status": "nothing_to_clean",
                "count": 0,
                "message": f"{view.label} lists no song whose file is gone.",
            }
        for entry in self._open_own(view, "clean"):
            self._follow_up.cancel(entry.entry_id)  # a newer preview replaces an older one
        lines = [_clean_line(song, view) for song in stale[:CLEAN_PREVIEW_LINES]]
        confirmation = uuid4().hex
        expires = self._clock() + timedelta(minutes=CONFIRMATION_MINUTES)
        headline = (
            f"{view.label}: Clean would remove {len(stale):,} "
            f"{'song' if len(stale) == 1 else 'songs'} whose files are gone."
        )
        started = self._follow_up.journal.start(
            view.scope,
            headline,
            {"server": SERVER, "device": view.name, "kind": "clean", "receipts": [], "changes": []},
        )
        self._follow_up.journal.append(
            started.entry_id,
            view.scope,
            "PREVIEWED",
            headline,
            {
                "confirmation_id": confirmation,
                "expires_at": expires.isoformat(),
                "count": len(stale),
                "songs_digest": _digest(stale),
                "lines": lines,
                "version": support.document(),
            },
        )
        return {
            "server": SERVER,
            "device": view.name,
            "status": "ready",
            "confirmation_id": confirmation,
            "expires_at": expires.isoformat(),
            "follow_up_id": started.entry_id,
            "count": len(stale),
            "lines": lines,
            "more": max(0, len(stale) - len(lines)),
            "headline": headline,
            "message": headline
            + " Every mapped folder is reachable here and no music source looks missing. Their "
            "ratings and plays are kept in BeatNeat's journal; Kodi can't put removed songs "
            "back.",
        }

    def _open_own(self, view: KodiSettings, kind: str) -> list[JournalEntry]:
        return [
            entry
            for entry in self._follow_up.journal.open_entries(view.scope)
            if entry.started.get("kind") == kind
        ]

    def _own_entry(self, kind: str, confirmation_id: str) -> tuple[KodiSettings, JournalEntry]:
        for view in self._follow_up.enabled_devices():
            for entry in self._open_own(view, kind):
                preview = latest_preview(self._follow_up.journal.events(entry.entry_id))
                if (
                    preview is not None
                    and preview.details.get("confirmation_id") == confirmation_id
                ):
                    expires = preview.details.get("expires_at")
                    if (
                        entry.state == "PREVIEWED"
                        and isinstance(expires, str)
                        and datetime.fromisoformat(expires) < self._clock()
                    ):
                        raise FollowUpRefused("That preview expired. Preview it again.")
                    return view, entry
        raise FollowUpRefused("Preview it again: that preview is not current.")

    def clean(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Send a previewed Clean after checking everything again (see the module)."""

        view, entry = self._own_entry("clean", confirmation_id)
        journal = self._follow_up.journal
        events = journal.events(entry.entry_id)
        preview = latest_preview(events)
        details = {} if preview is None else preview.details
        sent = any(
            event.event_type == "ENTRY_APPLIED" and event.details.get("n") == 0 for event in events
        )
        try:
            client, support = self._follow_up.connect(view)
            if not support.changes:
                return {"server": SERVER, "status": "waiting", "reason": "version_not_tested"}
            if not sent:
                reasons, stale, listed = self._clean_checks(view, client)
                if reasons:
                    return {
                        "server": SERVER,
                        "status": "refused",
                        "reasons": reasons,
                        "message": "Clean is refused: " + " ".join(reasons),
                    }
                if _digest(stale) != details.get("songs_digest"):
                    return {
                        "server": SERVER,
                        "status": "refused",
                        "reasons": ["changed"],
                        "message": f"{view.possessive} library changed since the preview. Preview "
                        "the Clean again.",
                    }
                for start in range(0, len(stale), _BACKUP_CHUNK):
                    journal.append(
                        entry.entry_id,
                        view.scope,
                        "ENTRY_BACKUP",
                        "The removed songs' ratings and plays, read just before the Clean.",
                        {
                            "n": 0,
                            "songs": [
                                _clean_line(song, view)
                                for song in stale[start : start + _BACKUP_CHUNK]
                            ],
                        },
                    )
                wanted = [song.songid for song in stale][:5000]
                expected = {song.songid: song.file for song in stale}

                def journal_sent() -> None:
                    journal.append(
                        entry.entry_id,
                        view.scope,
                        "ENTRY_APPLIED",
                        f"{view.possessive} Clean was sent.",
                        {"n": 0, "count": len(stale), "songids": wanted, "listed": listed},
                    )

                self._follow_up.run_and_wait(
                    client, lambda: client.clean(support), is_cancelled, sent=journal_sent
                )
                sent = True
            else:
                applied = next(
                    event
                    for event in events
                    if event.event_type == "ENTRY_APPLIED" and event.details.get("n") == 0
                )
                wanted = [int(item) for item in applied.details.get("songids") or ()]
                listed = int(applied.details.get("listed") or 0)
                expected = {}
                self._follow_up.wait_until_idle(client, self._follow_up.timing.finish, is_cancelled)
            kept = 0
            for index, songid in enumerate(wanted, start=1):
                if is_cancelled is not None and is_cancelled():
                    raise KodiWaiting(
                        "Paused while checking the Clean. Continue picks up here.", "paused"
                    )
                found = client.song(songid)
                # Still there: the same id naming the same file (an id can be reused).
                if found is not None and expected.get(songid, found.file) == found.file:
                    kept += 1
                if progress is not None:
                    progress(index, len(wanted), f"Checking {view.possessive} Clean")
            # 0.8.64 (finding 1): Kodi can't say whether it reaches a share, so the songs it
            # still lists are counted: any it removed beyond the preview's are reported.
            remaining = client.song_count() if listed else 0
        except KodiWaiting as waiting:
            journal.append(
                entry.entry_id,
                view.scope,
                "STOPPED",
                str(waiting),
                {"at": 1 if sent else 0, "reason": waiting.reason},
            )
            return {"server": SERVER, "status": "stopped", "follow_up_id": entry.entry_id}
        except MediaServerRequestError as error:
            journal.append(
                entry.entry_id,
                view.scope,
                "STOPPED",
                f"{view.label} stopped answering. Continue picks up here.",
                {"at": 1 if sent else 0, "reason": "not_answering"},
            )
            return {
                "server": SERVER,
                "status": "stopped",
                "message": _plain(error),
                "follow_up_id": entry.entry_id,
            }
        removed = len(wanted) - kept
        beyond = max(0, listed - remaining - removed) if listed else 0
        ok = not kept and not beyond
        summary = (
            f"{view.label} removed {_songs(removed)}."
            if not kept
            else f"{view.label} kept {kept:,} of the songs."
        )
        if beyond:
            summary += (
                f" It also removed {_songs(beyond)} the preview didn't list (a share Kodi "
                "couldn't reach, perhaps); their history is only in a history copy, if one ran."
            )
        journal.append(
            entry.entry_id,
            view.scope,
            "ENTRY_APPLIED" if ok else "ENTRY_FAILED",
            summary,
            {"n": 1, "removed": removed, "kept": kept, "beyond": beyond},
        )
        journal.append(
            entry.entry_id,
            view.scope,
            "COMPLETED",
            f"{view.label}: Clean removed {_songs(removed + beyond)}.",
            {"applied": int(ok), "refused": 0, "failed": int(not ok)},
        )
        message = (
            f"{view.possessive} Clean removed {_songs(removed)}. Their ratings and plays are in "
            "BeatNeat's journal."
        )
        if beyond:
            message += (
                f" It also removed {_songs(beyond)} the preview didn't list (a share Kodi "
                "couldn't reach, perhaps); their history is only in a history copy, if one ran."
            )
        return {
            "server": SERVER,
            "device": view.name,
            "status": "completed" if ok else "partial",
            "follow_up_id": entry.entry_id,
            "removed": removed,
            "kept": kept,
            "beyond_preview": beyond,
            "message": message,
        }

    # ---- cover refresh for one folder ----------------------------------------------------------
    def preview_covers(self, folder: str, device: str | None = None) -> dict[str, Any]:
        local_folder = absolute_media_server_path(folder)
        if local_folder is None:
            raise FollowUpRefused("Enter an absolute local folder.")
        views = (
            [self._follow_up.device(device)]
            if device
            else [view for view in self._follow_up.enabled_devices() if view.configured]
        )
        if not views:
            raise FollowUpRefused("Kodi is off in Settings.")
        if not self._settings().kodi_refresh_covers:
            raise FollowUpRefused("Kodi: Refresh cached covers is off in Settings.")
        confirmation = uuid4().hex
        expires = self._clock() + timedelta(minutes=CONFIRMATION_MINUTES)
        all_lines: list[dict[str, Any]] = []
        follow_ups: list[str] = []
        for view in views:
            mappings = view.connection.mappings
            files = sorted(inventory_folders(self._factory, mappings).get(str(local_folder), ()))
            images = _folder_images(Path(str(local_folder)))
            if not files and not images:
                continue
            client, support = self._follow_up.connect(view)
            lines: list[dict[str, Any]] = []
            seen: set[str] = set()
            for local in files[:_COVER_FILES_LIMIT]:
                server = map_network_path(local, mappings)
                mapping = next(
                    (item for item in mappings if map_network_path(local, (item,)) is not None),
                    None,
                )
                if server is None or mapping is None:
                    continue
                song = client.song_by_path(server, separator_for(mapping))
                if song is None:
                    continue
                urls = wanted_cover_urls(client.song_art(song.songid))
                self._follow_up.cover_line(client, lines, seen, local, urls)
            for image in images:
                server = map_network_path(image, mappings)
                if server is not None:
                    self._follow_up.cover_line(client, lines, seen, image, [server])
            if not lines:
                continue
            for entry in self._open_own(view, "covers"):
                self._follow_up.cancel(entry.entry_id)
            for number, line in enumerate(lines):
                line["n"] = number
            headline = f"{view.label}: refresh {_cached_covers(len(lines))}."
            started = self._follow_up.journal.start(
                view.scope,
                headline,
                {
                    "server": SERVER,
                    "device": view.name,
                    "kind": "covers",
                    "receipts": [],
                    "changes": [],
                },
            )
            self._follow_up.journal.append(
                started.entry_id,
                view.scope,
                "PREVIEWED",
                headline,
                {
                    "confirmation_id": confirmation,
                    "expires_at": expires.isoformat(),
                    "lines": lines,
                    "version": support.document(),
                },
            )
            follow_ups.append(started.entry_id)
            all_lines.extend({**line, "device": view.name} for line in lines)
        count = len(all_lines)
        return {
            "server": SERVER,
            "status": "ready" if all_lines else "nothing_cached",
            "confirmation_id": confirmation if all_lines else None,
            "expires_at": expires.isoformat() if all_lines else None,
            "follow_up_ids": follow_ups,
            "lines": all_lines,
            "count": count,
            "headline": f"{LABEL}: refresh {_cached_covers(count)}."
            if count
            else f"{LABEL} has no cached cover for that folder.",
            "message": f"{COVER_GUIDANCE} A refresh changes only Kodi's cache.",
        }

    def refresh_covers(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        entries: list[tuple[KodiSettings, JournalEntry]] = []
        for view in self._follow_up.enabled_devices():
            for entry in self._open_own(view, "covers"):
                preview = latest_preview(self._follow_up.journal.events(entry.entry_id))
                if (
                    preview is not None
                    and preview.details.get("confirmation_id") == confirmation_id
                ):
                    entries.append((view, entry))
        if not entries:
            raise FollowUpRefused("Preview the cover refresh again: that preview is not current.")
        journal = self._follow_up.journal
        total = 0
        plans = []
        for view, entry in entries:
            events = journal.events(entry.entry_id)
            preview = latest_preview(events)
            lines = list((preview.details if preview else {}).get("lines") or ())
            plans.append((view, entry, events, lines))
            total += len(lines)
        done = removed = 0
        for view, entry, events, lines in plans:
            finished = {
                int(event.details["n"])
                for event in events
                if event.event_type in {"ENTRY_APPLIED", "ENTRY_FAILED"} and "n" in event.details
            }
            try:
                client, support = self._follow_up.connect(view)
                for line in lines:
                    number = int(line["n"])
                    if number in finished:
                        done += 1
                        continue
                    if is_cancelled is not None and is_cancelled():
                        journal.append(
                            entry.entry_id,
                            view.scope,
                            "STOPPED",
                            "Paused before the next cover.",
                            {"at": number, "reason": "paused"},
                        )
                        return {
                            "server": SERVER,
                            "status": "stopped",
                            "done_count": done,
                            "removed": removed,
                        }
                    ids = []
                    for texture in client.textures(str(line["url"])):
                        client.remove_texture(texture.textureid, support)
                        ids.append(texture.textureid)
                    removed += len(ids)
                    journal.append(
                        entry.entry_id,
                        view.scope,
                        "ENTRY_APPLIED",
                        "Dropped the cached picture." if ids else "Nothing was cached.",
                        {"n": number, "removed": ids},
                    )
                    done += 1
                    if progress is not None:
                        progress(done, total, "Refreshing Kodi's covers")
            except MediaServerRequestError as error:
                journal.append(
                    entry.entry_id,
                    view.scope,
                    "STOPPED",
                    f"{view.label} stopped answering. Continue picks up here.",
                    {"at": done, "reason": "not_answering"},
                )
                return {
                    "server": SERVER,
                    "status": "stopped",
                    "message": _plain(error),
                    "done_count": done,
                    "removed": removed,
                }
            journal.append(
                entry.entry_id,
                view.scope,
                "COMPLETED",
                f"{view.label}: covers refreshed.",
                {"applied": len(lines), "refused": 0, "failed": 0},
            )
        return {
            "server": SERVER,
            "status": "completed",
            "done_count": done,
            "line_count": total,
            "removed": removed,
            "message": (
                f"Dropped {removed:,} cached {'picture' if removed == 1 else 'pictures'}. "
                f"{COVER_GUIDANCE}"
            ),
        }


def _folder_images(folder: Path) -> list[str]:
    try:
        with os.scandir(folder) as listing:
            return sorted(
                str(Path(item.path))
                for item in listing
                if item.is_file(follow_symlinks=False)
                and Path(item.name).suffix.casefold() in IMAGE_SUFFIXES
            )[:64]
    except OSError:
        return []


def _setting(client: KodiClient, name: str) -> bool | None:
    try:
        value = client.setting(name)
    except KodiError as error:
        if error.status == 401:
            raise
        return None
    return value if isinstance(value, bool) else None


def _mapping_key(view: Any) -> list[list[str]]:
    """The device's mappings as a checkpoint names them (local folder, server folder)."""

    return [
        [str(mapping.local_root), str(mapping.server_root)] for mapping in view.connection.mappings
    ]


def _history_rows(songs: Sequence[KodiSong], view: KodiSettings) -> list[HistoryRow]:
    rows = []
    for song in songs:
        history = song_history(song, view.rating_field)
        rating = history["rating"]
        if not rating and not song.plays and not song.last_played:
            continue
        local = local_path_for_server(song.file, view.connection.mappings)
        if local is None:
            continue
        rows.append(
            HistoryRow(
                local_path=local,
                server_path=song.file,
                entry_key=str(song.songid),
                rating=float(rating) if isinstance(rating, int | float) and rating > 0 else None,
                plays=song.plays,
                last_played=last_played_seconds(song.last_played),
            )
        )
    return rows


def _source_folder(path: str, mappings: Sequence[NetworkPathMapping]) -> str | None:
    """The local folder of a Kodi music source (its folder may be a mapping's own root)."""

    stripped = path.rstrip("\\/")
    for mapping in mappings:
        if stripped.casefold() == mapping.server_root.rstrip("\\/").casefold():
            return mapping.local_root
    return local_path_for_server(stripped, mappings)


class _SourceTally:
    """0.8.64 (Kodi phase 2, finding 1): each music source folder's songs and whether any of
    them is on disk here, from the songs a read already went through (no extra request)."""

    def __init__(self, sources: Sequence[KodiSource]) -> None:
        self.sources = list(sources)
        self.paths = list(dict.fromkeys(path for source in sources for path in source.paths))
        self._prefixes = sorted(
            (
                (
                    (
                        path
                        if path.endswith(("/", "\\"))
                        else path + ("\\" if "\\" in path else "/")
                    ).casefold(),
                    path,
                )
                for path in self.paths
            ),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        self.songs: Counter[str] = Counter()
        self.present: set[str] = set()

    def add(self, file: str, *, present: bool) -> None:
        folded = file.casefold()
        for prefix, path in self._prefixes:
            if folded.startswith(prefix):
                self.songs[path] += 1
                if present:
                    self.present.add(path)
                return

    def rows(
        self,
        mappings: Sequence[NetworkPathMapping],
        folder_exists: Callable[[str], bool],
        *,
        complete: bool = True,
        kodi: Mapping[str, ListState] | None = None,
        library: Mapping[int, ListState] | None = None,
    ) -> list[dict[str, Any]]:
        """Each source folder as this computer sees it (``here``: ``reachable``,
        ``unmapped``, ``not_reachable`` or ``no_songs_on_disk``; the last two look missing),
        with what Kodi said of the folder and of the source's library address."""

        found: list[dict[str, Any]] = []
        for source in self.sources:
            for path in source.paths:
                local = _source_folder(path, mappings)
                count = self.songs[path]
                if local is None:
                    here = "unmapped"
                elif not folder_exists(local):
                    here = "not_reachable"
                elif complete and count and path not in self.present:
                    here = "no_songs_on_disk"
                else:
                    here = "reachable"
                row: dict[str, Any] = {
                    "path": path,
                    "sourceid": source.sourceid,
                    "folder": local,
                    "songs": count,
                    "here": here,
                    "missing": here in {"not_reachable", "no_songs_on_disk"},
                }
                if kodi is not None:
                    row["kodi"] = kodi.get(path, "cant_tell")
                if library is not None:
                    row["library"] = (
                        "cant_tell"
                        if source.sourceid is None
                        else library.get(source.sourceid, "cant_tell")
                    )
                found.append(row)
        return found


def _missing_reason(view: KodiSettings, row: Mapping[str, Any]) -> str:
    """Why a music source looks missing from this computer, in plain words."""

    if row["here"] == "not_reachable":
        why = f"its folder {row['folder']} is not reachable here"
    else:
        count = int(row["songs"])
        why = f"none of its {count:,} {'song is' if count == 1 else 'songs are'} on disk here"
    return f"{view.possessive} music source {row['path']} looks missing: {why}."


def _unknown_source_reason(view: KodiSettings, path: str) -> str:
    """0.8.64 (bus 0124): a source with songs whose musicdb://sources/<id>/ doesn't answer."""

    return f"{view.possessive} own library no longer knows its music source {path}."


def _clean_line(song: KodiSong, view: KodiSettings) -> dict[str, Any]:
    local = local_path_for_server(song.file, view.connection.mappings)
    return {
        "action": "remove",
        "songid": song.songid,
        "file": local or song.file,
        "history": song_history(song, view.rating_field),
    }


def _check_messages(
    view: KodiSettings,
    support: KodiSupport,
    startup: bool | None,
    other_systems: bool | None,
    shared: KodiSettings | None,
    sources: Sequence[Mapping[str, Any]],
    counts: Mapping[str, int],
) -> dict[str, list[str]]:
    warnings: list[str] = []
    notes: list[str] = []
    label = view.label
    if startup:
        warnings.append(
            f'{view.possessive} "{STARTUP_OPTION}" is on. Turn it off in Kodi (Settings > Media > '
            "Music): a scan at start-up can drop a moved song's history before BeatNeat "
            "carries it, and BeatNeat asks Kodi to scan right after its own changes."
        )
    elif startup is None:
        notes.append(f'BeatNeat could not read {view.possessive} "{STARTUP_OPTION}". Keep it off.')
    if other_systems:
        warnings.append(
            f'{view.possessive} "{OTHER_SYSTEMS_OPTION}" is on: its port 9090 answers anyone on '
            "your network without a password. BeatNeat never uses that port. Turn it off in "
            "Kodi (Settings > Services > Control) unless another program needs it."
        )
    if shared is not None:
        notes.append(
            f"{label} shares its library with {shared.label}. BeatNeat scans and writes "
            f"history through {shared.label} only, and refreshes each device's cached covers."
        )
    # 0.8.64 (finding 1): Kodi 22 lets no remote control look into its folders.
    refused = [row for row in sources if row.get("kodi") == "cant_tell"]
    if refused and len(refused) == len(sources):
        notes.append(
            f"{label} doesn't let BeatNeat look into its folders, so BeatNeat checks its "
            "music sources from this computer instead: each one's folder here, and its songs "
            "on disk."
        )
    elif refused:
        notes.append(
            f"{label} didn't let BeatNeat look into {len(refused):,} of its music source "
            "folders, so BeatNeat checks those from this computer instead."
        )
    missing = [row for row in sources if row.get("missing")]
    for row in missing[:SAMPLE_LIMIT]:
        warnings.append(_missing_reason(view, row) + " Clean stays refused until it is back.")
    # 0.8.64 (bus 0124): a source with songs that Kodi's own library no longer knows.
    unknown = [row for row in sources if row.get("library") == "cant_tell" and row.get("songs")]
    for row in unknown[:SAMPLE_LIMIT]:
        warnings.append(
            _unknown_source_reason(view, str(row["path"])) + " Clean stays refused until it does."
        )
    unanswered = [
        row for row in sources if row.get("library") == "cant_tell" and not row.get("songs")
    ]
    if unanswered:
        notes.append(
            f"{view.possessive} library didn't answer for {len(unanswered):,} of its music "
            "sources without songs (its own musicdb://sources/ address)."
        )
    if counts.get("files_gone"):
        warnings.append(
            f"{label} lists {counts['files_gone']:,} songs whose files are gone. Clean the "
            "library from Tools when every folder is reachable."
        )
    if counts.get("outside_mapped_folders"):
        notes.append(
            f"{label} lists {counts['outside_mapped_folders']:,} songs outside your mapped "
            "folders. Map their folders for an exact Clean preview."
        )
    if support.state == "untested":
        warnings.append(
            f"This {label} version has not been tested with BeatNeat yet: changes to its "
            "library wait."
        )
    elif support.state == "too_old":
        warnings.append(f"This {label} version is older than Kodi 19: BeatNeat only reads it.")
    return {"warnings": warnings, "notes": notes}


def _version_message(label: str, support: KodiSupport) -> str:
    version = support.version_text or support.interface_text or "this version"
    if support.state == "tested":
        return f"{label} {version} answered and accepted the web-server user."
    if support.state == "untested":
        return (
            f"{label} {version} has not been tested with BeatNeat yet. Reads and the Check "
            "run; changes to its library wait."
        )
    return f"{label} {version} is older than Kodi 19. BeatNeat only reads it."


def _certificate_message(view: KodiSettings, certificate: Mapping[str, Any]) -> str:
    label, possessive = view.label, view.possessive
    status = certificate.get("status")
    if status == "untrusted":
        return (
            f"{label} uses a certificate no authority vouches for. Review its fingerprint, "
            "subject and dates, then choose Trust this certificate."
        )
    if status == "changed":
        return (
            f"{possessive} certificate changed since you trusted it. Nothing is sent until you "
            "review and trust the new one."
        )
    if status == "expired":
        return f"{possessive} certificate has expired. Renew it in Kodi, then test again."
    if status == "not_yet_valid":
        return f"{possessive} certificate is not valid yet. Check the clock on both devices."
    return f"{label} did not complete a secure connection."


__all__ = ["KodiLibrary"]
