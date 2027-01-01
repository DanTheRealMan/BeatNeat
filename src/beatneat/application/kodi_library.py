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
  0.9.9: the songs are also counted by mapped folder (``_Presence``). A share that is off can
  leave an empty folder behind, and Kodi may spell its source another way (``smb://NAS.local/``,
  or one level up), so the source alone doesn't notice. A folder of which none, or hardly any,
  of the songs is on disk looks missing as well.
* **Clean on request** (:meth:`KodiLibrary.preview_clean`, :meth:`KodiLibrary.clean`): Kodi's
  Clean removes every song whose file it can't find, with its history, and has no folder option.
  So it runs only from Tools, after a preview of the exact songs it would remove, and only while
  every mapped folder is reachable on this computer, no music source and no mapped folder looks
  missing (above) and every song Kodi lists is in a mapped folder (otherwise the preview could
  not be exact). The job checks everything again and journals the removed songs' history first.
  0.9.9: a whole folder without a song on disk was deleted, or its drive is off below a mapped
  folder. BeatNeat can't tell, so the preview names these folders (``gone_folders``) and the Clean
  needs exactly their names back (``deleted_folders``); folders with few songs are counted and
  listed (``small_folders``). Only a clear "not found" means gone (``kodi_follow_up.look_at``):
  a folder or file that answers with any other error refuses the Clean, with its name and the
  reason. A Clean can wait minutes for a scan of
  Kodi's own, so once Kodi is idle everything is looked at one last time, right before it is
  asked: anything that differs from the preview sends nothing and closes it.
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
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.jriver_follow_up import FollowUpRefused, separator_for
from beatneat.application.jriver_library import (
    certificate_document,
    discovery_samples,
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
    file_is_gone,
    song_history,
    why_not_read,
)
from beatneat.application.kodi_playlist_repair import moved_songs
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
_CLEAN_STEP: Final = 50  # songs or folders looked for between two looks at Stop
_FOLDERS_AT_ONCE: Final = 8
# How often a Clean looks again because Kodi began another scan during the last look.
_LAST_LOOKS: Final = 5
# The folders that a message names; the rest are counted.
_NAMED_FOLDERS: Final = 5
_BACKUP_CHUNK: Final = 60
# 0.9.9: a folder with songs looks missing when none of them is on disk, or when more than half
# and at least this many are not. A person removes albums and keeps most of a folder; a share
# that is off takes all of it, but for files left under its mount point. Below this number the
# list is short enough to read before a Clean.
_FEW_LEFT: Final = 20
# Above this many songs, the whole song list says sooner which are gone than one question each.
_ASK_EACH_SONG: Final = 500
_DISCOVERY_SAMPLES: Final = 5
_COVER_FILES_LIMIT: Final = 500
STARTUP_OPTION: Final = "Update library on startup"
OTHER_SYSTEMS_OPTION: Final = "Allow remote control from applications on other systems"


class _CheckStopped(Exception):
    """The person stopped a check; nothing was sent or kept."""


class _CleanRefused(Exception):
    """The last look before a Clean found something else than its preview."""


@dataclass(frozen=True, slots=True)
class _GoneFolder:
    """A folder with songs in Kodi and none of them on disk (0.9.9)."""

    folder: str
    songs: int

    def document(self) -> dict[str, Any]:
        return {"folder": self.folder, "songs": self.songs}


@dataclass(frozen=True, slots=True)
class _CleanLook:
    """What a Clean would do now, as this computer sees it."""

    # Why it is refused; empty when it may go.
    reasons: list[str]
    # The songs it would remove, and how many songs Kodi lists.
    stale: list[KodiSong] = field(default_factory=list)
    listed: int = 0
    # The folders without a song on disk: with ``_FEW_LEFT`` songs or more, and with fewer.
    gone: list[_GoneFolder] = field(default_factory=list)
    small: list[_GoneFolder] = field(default_factory=list)
    renamed: list[dict[str, Any]] = field(default_factory=list)


def _song_key(name: str) -> tuple[str, str]:
    """Ignore punctuation and spaces in the basename only. Never change the format."""
    stem, extension = os.path.splitext(name.casefold())
    return "".join(c for c in stem if c.isalnum()), extension


def _scan_first(renamed: int, gone: int) -> str:
    return (
        f"Possible renames: {renamed:,}. Files missing at their old paths without a match: "
        f"{gone:,}. Let Kodi scan first, then check again to protect ratings and plays."
    )


@dataclass(slots=True)
class _Unread:
    """The songs of one folder of which nobody can tell whether they are on disk (0.9.9)."""

    why: str
    songs: int = 0


class _DeviceLeftOut(Exception):
    """A device whose pictures can't be listed although nothing failed, with the reason."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _plain(error: Exception) -> str:
    message = str(error)
    return message if message else "Kodi did not answer."


def _no_answer(error: MediaServerRequestError) -> dict[str, Any]:
    """A read that Kodi didn't answer. ``reason`` (0.9.9) says when it did, and refused the
    password."""

    refused = {"reason": "credential_rejected"} if error.status == 401 else {}
    return {"server": SERVER, "status": "not_answering", **refused, "message": _plain(error)}


def _songs(count: int) -> str:
    return f"{count:,} {'song' if count == 1 else 'songs'}"


def _cached_covers(count: int) -> str:
    return f"{count:,} cached {'cover' if count == 1 else 'covers'}"


def _digest(songs: Sequence[KodiSong]) -> str:
    """The Clean's songs as the preview saw them: each id with its file (0.8.64, T1018: an id
    that names another file since is another song)."""

    pairs = sorted(f"{song.songid} {song.file}" for song in songs)
    return hashlib.sha256("\n".join(pairs).encode()).hexdigest()


def _folders_digest(names: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(sorted(set(names))).encode()).hexdigest()


def _gone_words(
    folders: Sequence[Mapping[str, Any]], count: int, small: Mapping[str, Any] | None = None
) -> str:
    """The folders without a song on disk: the largest by name, and how many more. ``small``: the
    folders with few songs, together."""

    few, songs = (int(small["count"]), int(small["songs"])) if small else (0, 0)
    named = [f"{item['folder']} ({_songs(int(item['songs']))})" for item in folders]
    if count > len(named):
        named.append(f"and {count - len(named):,} more")
    if few:
        kind = f"{'smaller' if named else 'small'} {'folder' if few == 1 else 'folders'}"
        named.append(f"{'and ' if named else ''}{few:,} {kind} with {_songs(songs)}")
    one = count + few == 1
    return (
        f"No files found at Kodi's paths in {'this folder' if one else 'these folders'}: "
        f"{', '.join(named)}. Check for moves and disconnected drives before you continue."
    )


def _unread_words(unread: Mapping[str, _Unread]) -> str:
    """Why nobody can say what a Clean would remove: the folders that answered with an error."""

    songs, count = sum(item.songs for item in unread.values()), len(unread)
    largest = sorted(unread.items(), key=lambda item: (-item[1].songs, item[0]))[:_NAMED_FOLDERS]
    named = [f"{folder} ({_songs(item.songs)}, {item.why})" for folder, item in largest]
    if count > len(named):
        named.append(f"and {count - len(named):,} more")
    which = (
        "This folder can't be read here, so BeatNeat can't tell whether its songs are gone"
        if count == 1
        else "These folders can't be read here, so BeatNeat can't tell whether their songs are "
        f"gone ({_songs(songs)} in {count:,} folders)"
    )
    return f"{which}: {', '.join(named)}."


def _unconfirmed(plan: Mapping[str, Any], deleted_folders: Iterable[str]) -> str:
    """Why a Clean may not go yet: its preview asked about folders, and ``deleted_folders``
    doesn't name exactly those ("" when it does)."""

    if _folders_digest(deleted_folders) == plan.get("gone_digest", _folders_digest(())):
        return ""
    count = int(plan.get("gone_count") or 0)
    if not count:
        return (
            "deleted_folders names a folder that the preview doesn't have in gone_folders. Leave "
            "it out."
        )
    return (
        f"{_gone_words(plan.get('gone_folders') or (), count)} If "
        f"{'it was' if count == 1 else 'they were'} really deleted, pass exactly the names of the "
        "preview's gone_folders as deleted_folders."
    )


def _same_folders(look: _CleanLook, plan: Mapping[str, Any]) -> bool:
    now = _folders_digest(item.folder for item in look.gone)
    return bool(now == plan.get("gone_digest", _folders_digest(())))


def _changed_since(view: KodiSettings, look: _CleanLook, plan: Mapping[str, Any]) -> str:
    """What the last look before a Clean found that its preview didn't ("": nothing)."""

    if look.reasons:
        return " ".join(look.reasons)
    if _digest(look.stale) != plan.get("songs_digest"):
        now, then = len(look.stale), int(plan.get("count") or 0)
        return (
            f"{_songs(now)} would leave {view.label} now, not the {_songs(then)} of the preview."
            if now != then
            else f"Other songs would leave {view.label} now than those of the preview."
        )
    if not _same_folders(look, plan):
        return "Other folders have no song on disk now than in the preview."
    return ""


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
        result["suggested_mapping"] = self._discover(client, view)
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

    def _still_on(self, view: KodiSettings) -> bool:
        """0.9.10: whether Settings still name this device at this address, and nobody switched
        it off since the Test began (one that isn't on yet can be tested)."""

        try:
            devices = self._follow_up.devices()
        except (SQLAlchemyError, OSError, ValueError):
            return False
        return any(
            now.name == view.name
            and now.connection.url == view.connection.url
            and (now.connection.enabled or not view.connection.enabled)
            for now in devices
        )

    def _discover(self, client: KodiClient, view: KodiSettings) -> dict[str, Any] | None:
        from sqlalchemy import text

        pairs: list[tuple[str, str]] = []
        with self._factory() as session:
            paths = discovery_samples(session)
            roots = [str(row[0]) for row in session.execute(text("SELECT path FROM scan_roots"))]
        seen: set[str] = set()
        for path in paths:
            name = _name_of(path)
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            if not self._still_on(view):
                break
            try:
                songs, _total = client.songs_page(
                    0, 10, {"field": "filename", "operator": "is", "value": name}
                )
            except MediaServerRequestError:
                continue
            matches = [song for song in songs if _name_of(song.file).casefold() == name.casefold()]
            if len(matches) == 1:
                pairs.append((path, matches[0].file))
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
            return {**_no_answer(error), "playlist_folder": playlist_folder_check(view.connection)}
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
            return {**_no_answer(error), "playlist_folder": playlists}
        counts = Counter[str]()
        gone: list[str] = []
        missing: list[str] = []
        found: set[str] = set()
        shares = _MappedFolders(mappings)
        files = [local_path_for_server(song.file, mappings) for song in songs]
        absent, unread, renamed = self._missing_files(
            [path for path in files if path and path.casefold() not in library],
            is_cancelled=None,
            progress=None,
        )
        counts["files_not_read"] = sum(item.songs for item in unread.values())
        for song, local in zip(songs, files, strict=True):
            counts["songs"] += 1
            present = False
            if local is None:
                counts["outside_mapped_folders"] += 1
            elif local.casefold() in library:
                counts["matched"] += 1
                found.add(local.casefold())
                present = True
            else:
                present = local not in absent or local in renamed
                if local in renamed:
                    counts["renamed"] += 1
                else:
                    counts["not_in_library" if present else "files_gone"] += 1
                if not present and len(gone) < SAMPLE_LIMIT:
                    gone.append(local)
            tally.add(song.file, present=present)
            if local is not None:
                shares.add(song.file, local, present=present)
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
        away = [] if stopped else shares.reasons(view, rows)
        messages = _check_messages(
            view, support, startup, other_systems, shared, rows, counts, away
        )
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
                "files_not_read": counts["files_not_read"],
                "not_in_library": counts["not_in_library"] - counts["files_not_read"],
                **({"renamed": counts["renamed"]} if renamed else {}),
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
        self,
        view: KodiSettings,
        client: KodiClient,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> _CleanLook:
        """Why a Clean is refused now (no reasons when it may go), the songs it would remove and
        how many songs Kodi lists. 0.8.64 (finding 1): only what this computer sees decides;
        Kodi 22 refuses to list folders, and its refusal never says one is unreachable.
        0.9.9: a look can be stopped between folders (``_CheckStopped``), a mapped folder
        whose songs are gone is refused whatever Kodi calls its source, and a folder below one
        without a song on disk is named."""

        reasons: list[str] = []
        mappings = view.connection.mappings
        for mapping in mappings:
            if not self._follow_up.folder_exists(mapping.local_root):
                reasons.append(f"The folder {mapping.local_root} is not reachable here.")
        if reasons:
            return _CleanLook(reasons)
        tally = _SourceTally(client.music_sources())
        songs, total, stopped = client.all_songs(is_cancelled=is_cancelled)
        if stopped:
            raise _CheckStopped
        outside = 0
        shares = _MappedFolders(mappings)
        stale: list[KodiSong] = []
        files = [local_path_for_server(song.file, mappings) for song in songs]
        missing, unread, matches = self._missing_files(
            [local for local in files if local is not None],
            is_cancelled=is_cancelled,
            progress=progress,
        )
        if unread:
            reasons.append(_unread_words(unread))
        renamed = []
        for song, local in zip(songs, files, strict=True):
            present = local is not None and (local not in missing or local in matches)
            tally.add(song.file, present=present)
            if local is None:
                outside += 1
                continue
            shares.add(song.file, local, present=present)
            if local in matches:
                renamed.append(
                    {
                        **_clean_line(song, view),
                        "action": "scan",
                        "candidates": sorted(matches[local]),
                    }
                )
            if not present:
                stale.append(song)
        if renamed:
            reasons.insert(0, _scan_first(len(renamed), len(stale)))
        rows = tally.rows(mappings, self._follow_up.folder_exists)
        reasons.extend(_missing_reason(view, row) for row in rows if row["missing"])
        reasons.extend(shares.reasons(view, rows))
        # 0.8.64 (finding 1, bus 0124): Kodi's own library must still know each source that
        # has songs (its musicdb://sources/<id>/ address answers; it does on Kodi 22).
        for source in tally.sources:
            address = source.library_address
            if (
                address is not None
                and any(tally.found[folder].songs for folder in source.paths)
                and client.list_state(address) != "listed"
            ):
                reasons.append(_unknown_source_reason(view, source.paths[0]))
        if outside:
            reasons.append(
                f"{view.label} lists {outside:,} songs outside your mapped folders, so the "
                "preview can't say whether Clean would remove them. Map their folders first."
            )
        return _CleanLook(reasons, stale, max(total, len(songs)), *shares.gone(), renamed)

    def _missing_files(
        self,
        files: Sequence[str],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> tuple[set[str], dict[str, _Unread], dict[str, set[str]]]:
        """The files that are not on disk. 0.9.9: each folder is listed once, several at a time.
        A folder that isn't there has none of its files; a name that isn't in its folder's list
        (another case or accent, perhaps) is asked about by itself. Second: the folders with files
        of which nobody can tell (any answer that isn't a clear "not found")."""

        unread: dict[str, _Unread] = {}

        def not_read(folder: str, error: Exception, songs: int) -> None:
            unread.setdefault(folder, _Unread(why_not_read(error))).songs += songs

        def step(done: int) -> None:
            if is_cancelled is not None and is_cancelled():
                raise _CheckStopped
            if progress is not None:
                progress(done, len(files), "Looking for the songs' files")

        look = self._follow_up.folder_names

        def absent(
            item: tuple[str, list[str]],
        ) -> tuple[bool, list[str], dict[str, set[str]]] | Exception:
            """Whether the folder is there, and which of its files its list doesn't name."""

            folder, inside = item
            if look is None:
                return True, inside, {}
            try:
                names = look(folder)
            except (OSError, ValueError) as error:
                return error
            if names is None:
                return False, inside, {}
            away = [file for file in inside if os.path.basename(file) not in names]
            by_key: dict[tuple[str, str], set[str]] = {}
            if away:
                for name in names:
                    by_key.setdefault(_song_key(name), set()).add(os.path.join(folder, name))
            return (
                True,
                away,
                {
                    path: by_key[key]
                    for path in away
                    if (key := _song_key(os.path.basename(path))) in by_key and key[0]
                },
            )

        def gone(file: str) -> bool | Exception:
            try:
                return self._file_gone(file)
            except (OSError, ValueError) as error:
                return error

        folders: dict[str, list[str]] = {}
        for file in files:
            folders.setdefault(os.path.dirname(file), []).append(file)
        waiting = list(folders.items())
        missing: set[str] = set()
        similar: dict[str, set[str]] = {}
        unsure: list[str] = []
        done = 0
        with ThreadPoolExecutor(_FOLDERS_AT_ONCE, thread_name_prefix="kodi-clean") as pool:
            for start in range(0, len(waiting), _CLEAN_STEP):
                step(done)
                chunk = waiting[start : start + _CLEAN_STEP]
                for (folder, inside), answer in zip(chunk, pool.map(absent, chunk), strict=True):
                    if isinstance(answer, Exception):
                        not_read(folder, answer, len(inside))
                        done += len(inside)
                        continue
                    there, away, folder_matches = answer
                    similar.update(folder_matches)
                    if there:
                        unsure.extend(away)
                        done += len(inside) - len(away)
                    else:
                        missing.update(away)
                        done += len(inside)
            for start in range(0, len(unsure), _CLEAN_STEP):
                step(done + start)
                asked = unsure[start : start + _CLEAN_STEP]
                for file, away_now in zip(asked, pool.map(gone, asked), strict=True):
                    if isinstance(away_now, Exception):
                        not_read(os.path.dirname(file), away_now, 1)
                    elif away_now:
                        missing.add(file)
        matches: dict[str, set[str]] = {}
        if missing:
            with self._factory() as session:
                matches = moved_songs(session, missing)
            for path in missing.intersection(similar):
                candidates = similar[path]
                if self._follow_up.file_exists is os.path.exists:
                    candidates = {name for name in candidates if os.path.isfile(name)}
                if candidates:
                    matches.setdefault(path, set()).update(candidates)
        return missing, unread, matches

    def _file_gone(self, file: str) -> bool:
        """Whether a file is clearly gone; an answer that doesn't tell is raised."""

        there = self._follow_up.file_exists
        # Python's own answer hides every error.
        return file_is_gone(file) if there is os.path.exists else not there(file)

    def preview_clean(
        self,
        device: str | None = None,
        *,
        every_song: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """The songs a Clean would remove, or why it is refused. ``lines`` has the first
        ``CLEAN_PREVIEW_LINES`` songs and ``more`` counts the rest; with ``every_song`` (0.9.9: a
        change without Undo is confirmed by name) it has them all. ``gone_folders`` (0.9.9): the
        folders without a song on disk, largest first; the Clean needs their names back.
        ``small_folders``: those with few songs, counted and listed like the songs."""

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
            return _no_answer(error)
        if not support.changes:
            message = _version_message(view.label, support)
            return {"server": SERVER, "status": "refused", "reasons": [message], "message": message}
        try:
            look = self._clean_checks(view, client, is_cancelled=is_cancelled, progress=progress)
        except _CheckStopped:
            return {"server": SERVER, "device": view.name, "status": "stopped"}
        except MediaServerRequestError as error:
            return _no_answer(error)
        if look.reasons:
            return {
                "server": SERVER,
                "device": view.name,
                "status": "refused",
                "reasons": look.reasons,
                "message": "Clean is refused: " + " ".join(look.reasons),
                # 0.9.9: the songs that nobody can judge now (0 when they weren't read).
                "listed": look.listed,
                "renamed": look.renamed if every_song else look.renamed[:CLEAN_PREVIEW_LINES],
                "renamed_count": len(look.renamed),
                "gone_count": len(look.stale),
            }
        stale = look.stale
        gone = [item.document() for item in look.gone]
        listed = look.small if every_song else look.small[:CLEAN_PREVIEW_LINES]
        small = {
            "count": len(look.small),
            "songs": sum(item.songs for item in look.small),
            "folders": [item.document() for item in listed],
        }
        away = (
            _gone_words(gone[:_NAMED_FOLDERS], len(gone), small)
            if look.gone or look.small
            else "Every mapped folder is reachable here and no music source looks missing."
        )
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
        lines = [
            _clean_line(song, view)
            for song in (stale if every_song else stale[:CLEAN_PREVIEW_LINES])
        ]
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
                "gone_digest": _folders_digest(item.folder for item in look.gone),
                "gone_count": len(gone),
                "gone_folders": gone[:_NAMED_FOLDERS],
                "lines": lines[:CLEAN_PREVIEW_LINES],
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
            "gone_folders": gone,
            "small_folders": small,
            "headline": headline,
            "message": f"{headline} {away} The songs' ratings and plays leave Kodi and are kept "
            "in BeatNeat's journal only; there is no Undo, and Kodi can't put removed songs back.",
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
        deleted_folders: Sequence[str] = (),
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Send a previewed Clean after checking everything again (see the module).
        ``deleted_folders`` (0.9.9): exactly the names of the preview's ``gone_folders``, which
        says that they were really deleted."""

        view, entry = self._own_entry("clean", confirmation_id)
        journal = self._follow_up.journal
        events = journal.events(entry.entry_id)
        preview = latest_preview(events)
        details = {} if preview is None else preview.details
        # The request has no remote idempotency key. After a lost reply, Continue
        # can check the songs but must never send another library-wide Clean.
        request = next(
            (
                event
                for event in reversed(events)
                if (event.event_type == "ENTRY_APPLIED" and event.details.get("n") == 0)
                or (
                    event.event_type == "ENTRY_BACKUP"
                    and event.details.get("clean_request") is True
                )
            ),
            None,
        )
        sent = request is not None
        if not sent and (why := _unconfirmed(details, deleted_folders)):
            return {
                "server": SERVER,
                "status": "refused",
                "reason": "confirm_folders",
                "reasons": [why],
                "gone_folders": details.get("gone_folders") or [],
                "gone_folder_count": int(details.get("gone_count") or 0),
                "message": why,
            }
        try:
            client, support = self._follow_up.connect(view)
            if not support.changes:
                return {"server": SERVER, "status": "waiting", "reason": "version_not_tested"}
            if request is None:
                look = self._clean_checks(
                    view, client, is_cancelled=is_cancelled, progress=progress
                )
                if look.reasons:
                    return {
                        "server": SERVER,
                        "status": "refused",
                        "reasons": look.reasons,
                        "message": "Clean is refused: " + " ".join(look.reasons),
                    }
                if _digest(look.stale) != details.get("songs_digest") or not _same_folders(
                    look, details
                ):
                    return {
                        "server": SERVER,
                        "status": "refused",
                        "reasons": ["changed"],
                        "message": f"{view.possessive} library changed since the preview. Preview "
                        "the Clean again.",
                    }
                lines = [_clean_line(song, view) for song in look.stale]
                self._save_history(entry, lines)
                expected = {int(line["songid"]): str(line["file"]) for line in lines}
                listed = look.listed

                def look_and_send() -> None:
                    nonlocal listed
                    listed = self._last_look(
                        view, client, entry, details, lines, is_cancelled, progress
                    )
                    journal.append(
                        entry.entry_id,
                        view.scope,
                        "ENTRY_BACKUP",
                        "Kodi may have received the Clean request. Continue checks the result.",
                        {"n": 0, "songs": [], "clean_request": True, "listed": listed},
                    )
                    client.clean(support)

                def journal_sent() -> None:
                    journal.append(
                        entry.entry_id,
                        view.scope,
                        "ENTRY_APPLIED",
                        f"{view.possessive} Clean was sent.",
                        {"n": 0, "count": len(lines), "listed": listed},
                    )

                self._follow_up.run_and_wait(client, look_and_send, is_cancelled, sent=journal_sent)
                sent = True
            else:
                # Every song that was sent, from the ratings and plays saved before it.
                expected = {
                    int(song["songid"]): str(song["file"])
                    for event in events
                    if event.event_type == "ENTRY_BACKUP"
                    for song in event.details.get("songs") or ()
                }
                listed = int(request.details.get("listed") or 0)
                self._follow_up.wait_until_idle(client, self._follow_up.timing.finish, is_cancelled)
            kept, remaining = self._still_listed(
                view, client, expected, count=bool(listed), stop=is_cancelled, progress=progress
            )
        except _CleanRefused as refused:
            return self._close_unsent(view, entry, str(refused))
        except _CheckStopped:
            journal.append(
                entry.entry_id,
                view.scope,
                "STOPPED",
                "Paused before Kodi was asked. Continue picks up here.",
                {"at": 0, "reason": "paused"},
            )
            return {"server": SERVER, "status": "stopped", "follow_up_id": entry.entry_id}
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
        removed = len(expected) - kept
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

    def _save_history(self, entry: JournalEntry, lines: Sequence[Mapping[str, Any]]) -> None:
        """Journal the ratings and plays of songs that a Clean removes."""

        for start in range(0, len(lines), _BACKUP_CHUNK):
            self._follow_up.journal.append(
                entry.entry_id,
                entry.scope,
                "ENTRY_BACKUP",
                "The removed songs' ratings and plays, read just before the Clean.",
                {"n": 0, "songs": list(lines[start : start + _BACKUP_CHUNK])},
            )

    def _last_look(
        self,
        view: KodiSettings,
        client: KodiClient,
        entry: JournalEntry,
        plan: Mapping[str, Any],
        saved: Sequence[Mapping[str, Any]],
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> int:
        """0.9.9: Kodi is idle and is asked next. A Clean can have waited minutes for that, so
        look again: the mapped folders, Kodi's songs and which of them are missing must be exactly
        what the preview had (``_CleanRefused``). Kodi ignores a Clean during a scan, so a scan
        that began meanwhile means one more look. Returns how many songs Kodi lists now."""

        known = {line["songid"]: line for line in saved}
        for _look in range(_LAST_LOOKS):
            look = self._clean_checks(view, client, is_cancelled=is_cancelled, progress=progress)
            if why := _changed_since(view, look, plan):
                raise _CleanRefused(why)
            lines = [_clean_line(song, view) for song in look.stale]
            # A rating given while the Clean waited is saved as well.
            self._save_history(entry, [line for line in lines if line != known[line["songid"]]])
            known = {line["songid"]: line for line in lines}
            if not client.is_scanning():
                return look.listed
            self._follow_up.wait_until_idle(client, self._follow_up.timing.idle, is_cancelled)
        raise KodiWaiting(
            "Kodi is still busy with a scan of its own. Continue tries again.", "busy"
        )

    def _close_unsent(self, view: KodiSettings, entry: JournalEntry, why: str) -> dict[str, Any]:
        """The last look differs from the preview: Kodi wasn't asked, and the preview is used
        up."""

        journal = self._follow_up.journal
        message = f"Nothing was sent to Kodi. {why} Check again."
        journal.append(
            entry.entry_id, view.scope, "ENTRY_REFUSED", message, {"n": 0, "reason": "changed"}
        )
        journal.append(
            entry.entry_id,
            view.scope,
            "COMPLETED",
            f"{view.label}: nothing was sent.",
            {"applied": 0, "refused": 1, "failed": 0},
        )
        return {
            "server": SERVER,
            "device": view.name,
            "status": "refused",
            "reasons": [why],
            "message": message,
            "follow_up_id": entry.entry_id,
        }

    def _still_listed(
        self,
        view: KodiSettings,
        client: KodiClient,
        expected: Mapping[int, str],
        *,
        count: bool,
        stop: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> tuple[int, int]:
        """After a Clean: how many of the ``expected`` songs (id to file) Kodi still lists, and
        with ``count`` how many songs it lists at all. 0.8.64 (finding 1): Kodi can't say whether
        it reaches a share, so any it removed beyond the preview's show in that number."""

        paused = KodiWaiting("Paused while checking the Clean. Continue picks up here.", "paused")
        text = f"Checking {view.possessive} Clean"

        def stays(song: KodiSong) -> bool:
            # Still there: the same id naming the same file (an id can be reused).
            return expected.get(song.songid) == str(_clean_line(song, view)["file"])

        if len(expected) > _ASK_EACH_SONG:
            songs, _total, stopped = client.all_songs(
                is_cancelled=stop,
                progress=None
                if progress is None
                else lambda done, total: progress(done, total, text),
            )
            if stopped:
                raise paused
            return sum(song.songid in expected and stays(song) for song in songs), len(songs)
        kept = 0
        for index, songid in enumerate(expected, start=1):
            if stop is not None and stop():
                raise paused
            found = client.song(songid)
            kept += found is not None and stays(found)
            if progress is not None:
                progress(index, len(expected), text)
        return kept, client.song_count() if count else 0

    # ---- cover refresh for one folder ----------------------------------------------------------
    def preview_covers(
        self,
        folder: str,
        device: str | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """The pictures each device keeps for one folder. 0.9.9: it reports its progress and can
        be stopped between files (nothing is kept then). ``not_checked`` names what got no answer,
        each with its reason: a device that is off, refuses the password, has no address or folder
        mapping, doesn't cover this folder or is a version BeatNeat only reads; and (without a
        device) a folder that can't be read here, or files beyond the limit."""

        local_folder = absolute_media_server_path(folder)
        if local_folder is None:
            raise FollowUpRefused("Enter an absolute local folder.")
        views = [self._follow_up.device(device)] if device else self._follow_up.enabled_devices()
        if not views:
            raise FollowUpRefused("Kodi is off in Settings.")
        if not self._settings().kodi_refresh_covers:
            raise FollowUpRefused("Kodi: Refresh cached covers is off in Settings.")
        confirmation = uuid4().hex
        expires = self._clock() + timedelta(minutes=CONFIRMATION_MINUTES)
        all_lines: list[dict[str, Any]] = []
        follow_ups: list[str] = []
        # 0.9.9: a Kodi that is off doesn't hide the pictures of the others.
        left: list[dict[str, Any]] = []
        images = _folder_images(Path(local_folder))
        if images is None:
            message = f"The folder {local_folder} can't be read here."
            left.append({"device": "", "reason": "folder_unread", "message": message})
        asked = 0
        for view in views:
            try:
                looked = self._cached_covers_of(
                    view,
                    str(local_folder),
                    images or [],
                    is_cancelled=is_cancelled,
                    progress=progress,
                )
            except _CheckStopped:
                return {"server": SERVER, "status": "stopped"}
            except _DeviceLeftOut as why:
                left.append({"device": view.name, "reason": why.reason, "message": str(why)})
                continue
            except FollowUpRefused as refusal:
                left.append(
                    {"device": view.name, "reason": "not_configured", "message": str(refusal)}
                )
                continue
            except MediaServerRequestError as error:
                reason = "credential_rejected" if error.status == 401 else "not_answering"
                left.append({"device": view.name, "reason": reason, "message": _plain(error)})
                continue
            lines, support, files = looked
            if files > _COVER_FILES_LIMIT and not any(
                item["reason"] == "too_many_files" for item in left
            ):
                left.append(
                    {
                        "device": "",
                        "reason": "too_many_files",
                        "message": f"Only the first {_COVER_FILES_LIMIT:,} of its {files:,} "
                        "songs were looked at.",
                        "count": files,
                        "limit": _COVER_FILES_LIMIT,
                    }
                )
            if support is None:
                continue  # nothing of this folder is known here, so Kodi wasn't asked
            asked += 1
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
        said = _not_checked_words(left, views)
        if not asked and left:
            silent = [item for item in left if item["device"] or len(views) == 1]
            off = {"not_answering", "credential_rejected"}
            no_answer = bool(silent) and all(item["reason"] in off for item in silent)
            refused = no_answer and silent[0]["reason"] == "credential_rejected"
            return {
                "server": SERVER,
                "status": "not_answering" if no_answer else "not_checked",
                **({"reason": "credential_rejected"} if refused else {}),
                "not_checked": left,
                "message": said,
            }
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
            else "No cached cover was found where BeatNeat looked at it."
            if left
            else f"{LABEL} has no cached cover for that folder.",
            "not_checked": left,
            "message": said or f"{COVER_GUIDANCE} A refresh changes only Kodi's cache.",
        }

    def _cached_covers_of(
        self,
        view: KodiSettings,
        folder: str,
        images: Sequence[str],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> tuple[list[dict[str, Any]], KodiSupport | None, int]:
        """The pictures one device keeps for a folder's songs and folder images, its version
        (None: it wasn't asked, because nothing of the folder is known here) and how many songs
        the folder has."""

        mappings = view.connection.mappings
        mapped = map_network_path(folder, mappings) is not None
        files = sorted(inventory_folders(self._factory, mappings).get(folder, ())) if mapped else []
        lines: list[dict[str, Any]] = []
        if not mapped or not (files or images):
            self._follow_up.client(view)  # what Settings lacks is said first
            if not mapped:
                raise _DeviceLeftOut("not_mapped", f"{view.label} has no mapping for that folder.")
            return lines, None, 0
        client, support = self._follow_up.connect(view)
        if not support.changes:
            raise _DeviceLeftOut("version_not_tested", _version_message(view.label, support))
        seen: set[str] = set()
        looked_at = files[:_COVER_FILES_LIMIT]
        for index, local in enumerate(looked_at):
            if is_cancelled is not None and is_cancelled():
                raise _CheckStopped
            if progress is not None:
                progress(index, len(looked_at), f"Looking for the pictures of {view.label}")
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
        return lines, support, len(files)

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
        stopped: list[str] = []  # 0.9.9: a device that goes off doesn't keep the others waiting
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
                stopped.append(f"{view.label} stopped answering: {_plain(error)}")
                continue
            journal.append(
                entry.entry_id,
                view.scope,
                "COMPLETED",
                f"{view.label}: covers refreshed.",
                {"applied": len(lines), "refused": 0, "failed": 0},
            )
        if stopped:
            return {
                "server": SERVER,
                "status": "stopped",
                "message": " ".join(stopped),
                "done_count": done,
                "line_count": total,
                "removed": removed,
            }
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


def _folder_images(folder: Path) -> list[str] | None:
    """The images in a folder. None: it can't be read here."""

    try:
        with os.scandir(folder) as listing:
            return sorted(
                str(Path(item.path))
                for item in listing
                if item.is_file(follow_symlinks=False)
                and Path(item.name).suffix.casefold() in IMAGE_SUFFIXES
            )[:64]
    except OSError:
        return None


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


def _not_checked_words(left: Sequence[Mapping[str, Any]], views: Sequence[KodiSettings]) -> str:
    """What a check of the cached pictures got no answer for, with the reasons ("" for none)."""

    labels = {view.name: view.label for view in views}
    return " ".join(
        f"The pictures of {labels[str(item['device'])]} aren't listed: {item['message']}"
        if item["reason"] not in {"folder_unread", "too_many_files"}
        else str(item["message"])
        for item in left
    )


def _server_key(path: str) -> str:
    """A server folder the way every spelling of its computer reads: ``smb://nas/``,
    ``smb://NAS.local/`` and ``\\\\nas\\`` are one computer. Any case, forward slashes, and no
    user, port, domain or last slash. An IP address stays itself."""

    folded = path.replace("\\", "/").rstrip("/").casefold()
    scheme, mark, rest = folded.partition("://")
    if not mark:
        if not folded.startswith("//"):
            return folded  # a folder on the server's own disk
        scheme, rest = "smb", folded[2:]
    host, slash, folder = rest.partition("/")
    host = host.rpartition("@")[2]
    if host.startswith("["):
        host = host.partition("]")[0]
    else:
        host = host.partition(":")[0]
        if not host.replace(".", "").isdigit():
            host = host.partition(".")[0]
    return f"{scheme}://{host}{slash}{folder}"


def _within(key: str, root: str) -> bool:
    return key == root or key.startswith(root.rstrip("/") + "/")


def _source_folders(path: str, mappings: Sequence[NetworkPathMapping]) -> list[str]:
    """The local folders of a Kodi music source: its own (it may be a mapping's root or lie
    below one), or for a source above some mappings each of their folders. 0.9.9: the server may
    be spelled another way than in the mapping."""

    key = _server_key(path)
    below: list[str] = []
    for mapping in mappings:
        root = _server_key(mapping.server_root)
        if key == root:
            return [mapping.local_root]
        if _within(root, key):
            below.append(mapping.local_root)
        elif _within(key, root):
            deeper = key.count("/") - root.count("/")
            names = path.replace("\\", "/").rstrip("/").split("/")[-deeper:]
            separator = "\\" if "\\" in mapping.server_root else "/"
            server = separator.join((mapping.server_root.rstrip("\\/"), *names))
            if (local := local_path_for_server(server, mappings)) is not None:
                return [local]
    return below


@dataclass(slots=True)
class _Presence:
    """The songs Kodi lists in one place, and how many of them are on disk here."""

    songs: int = 0
    on_disk: int = 0

    def add(self, present: bool) -> None:
        self.songs += 1
        self.on_disk += present

    @property
    def here(self) -> str:
        """``no_songs_on_disk``, ``few_songs_on_disk`` (``_FEW_LEFT``) or ``reachable``."""

        gone = self.songs - self.on_disk
        if self.songs and not self.on_disk:
            return "no_songs_on_disk"
        if gone >= _FEW_LEFT and 2 * gone > self.songs:
            return "few_songs_on_disk"
        return "reachable"


def _folder_of(file: str) -> str:
    return file[: max(file.rfind("/"), file.rfind("\\")) + 1]


class _MappedFolders:
    """0.9.9: each mapped folder's songs and how many of them are on disk. It needs nothing from
    Kodi's own list of music sources, so a source with another spelling, or none, hides no
    share that is off."""

    def __init__(self, mappings: Sequence[NetworkPathMapping]) -> None:
        self._mappings = tuple(mappings)
        self._found = [_Presence() for _mapping in self._mappings]
        self._by_folder: dict[str, int] = {}
        # The songs directly in each local folder, by the mapping that leads there.
        self._inside: dict[tuple[int, str], _Presence] = {}

    def add(self, file: str, local: str, *, present: bool) -> None:
        """Count a song that Kodi names ``file`` and this computer ``local``."""

        index = 0
        if len(self._mappings) > 1:
            folder = _folder_of(file)
            known = self._by_folder.get(folder)
            if known is None:
                known = self._by_folder[folder] = next(
                    index
                    for index, mapping in enumerate(self._mappings)
                    if local_path_for_server(file, (mapping,)) == local
                )
            index = known
        self._found[index].add(present)
        place = (index, os.path.dirname(local))
        inside = self._inside.get(place)
        if inside is None:
            inside = self._inside[place] = _Presence()
        inside.add(present)

    def gone(self) -> tuple[list[_GoneFolder], list[_GoneFolder]]:
        """The folders below a mapped one that have songs and none of them on disk, the largest
        first: those with ``_FEW_LEFT`` songs or more, and those with fewer. Of a folder in another
        only the outer one: a drive can be mounted at any depth, and all its folders are gone with
        it."""

        within: dict[PurePath, _Presence] = {}
        for (index, folder), found in self._inside.items():
            root, place = PurePath(self._mappings[index].local_root), PurePath(folder)
            while place not in {root, place.parent}:
                here = within.setdefault(place, _Presence())
                here.songs += found.songs
                here.on_disk += found.on_disk
                place = place.parent
        empty = {place for place, found in within.items() if not found.on_disk}
        folders = sorted(
            (
                _GoneFolder(str(place), within[place].songs)
                for place in empty
                if empty.isdisjoint(place.parents)
            ),
            key=lambda item: (-item.songs, item.folder),
        )
        large = sum(item.songs >= _FEW_LEFT for item in folders)
        return folders[:large], folders[large:]

    def reasons(self, view: KodiSettings, rows: Sequence[Mapping[str, Any]]) -> list[str]:
        """Why a mapped folder looks missing, but for one that a music source's row names."""

        told = [(PurePath(str(row["folder"])), row["songs"]) for row in rows if row["missing"]]
        return [
            f"{mapping.local_root} looks missing: {_few_left(found)}."
            for mapping, found in zip(self._mappings, self._found, strict=True)
            if found.here != "reachable"
            and not any(
                songs == found.songs and folder.is_relative_to(mapping.local_root)
                for folder, songs in told
            )
        ]


class _SourceTally:
    """0.8.64 (Kodi phase 2, finding 1): each music source folder's songs and how many of them
    are on disk here, from the songs a read already went through (no extra request)."""

    def __init__(self, sources: Sequence[KodiSource]) -> None:
        self.sources = list(sources)
        self.paths = list(dict.fromkeys(path for source in sources for path in source.paths))
        longest = sorted(self.paths, key=len, reverse=True)
        self._prefixes = [
            (
                (
                    path if path.endswith(("/", "\\")) else path + ("\\" if "\\" in path else "/")
                ).casefold(),
                path,
            )
            for path in longest
        ]
        self._keys = [(_server_key(path), path) for path in longest]
        self._by_folder: dict[str, str | None] = {}
        self.found: dict[str, _Presence] = {path: _Presence() for path in self.paths}

    def _source_of(self, folder: str) -> str | None:
        """The source folder that holds a song's folder, as Kodi spells it or (0.9.9) with
        another spelling of the same server."""

        folded = folder.casefold()
        for prefix, path in self._prefixes:
            if folded.startswith(prefix):
                return path
        key = _server_key(folder)
        return next((path for root, path in self._keys if _within(key, root)), None)

    def add(self, file: str, *, present: bool) -> None:
        folder = _folder_of(file)
        if folder not in self._by_folder:
            self._by_folder[folder] = self._source_of(folder)
        path = self._by_folder[folder]
        if path is not None:
            self.found[path].add(present)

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
        ``unmapped``, ``not_reachable``, ``no_songs_on_disk`` or ``few_songs_on_disk``; the last
        three look missing), with what Kodi said of the folder and of the source's library
        address."""

        found: list[dict[str, Any]] = []
        for source in self.sources:
            for path in source.paths:
                folders = _source_folders(path, mappings)
                away = next((folder for folder in folders if not folder_exists(folder)), None)
                tally = self.found[path]
                if not folders:
                    here = "unmapped"
                elif away is not None:
                    here = "not_reachable"
                else:
                    here = tally.here if complete else "reachable"
                row: dict[str, Any] = {
                    "path": path,
                    "sourceid": source.sourceid,
                    "folder": away or (folders[0] if folders else None),
                    "songs": tally.songs,
                    "here": here,
                    "missing": here not in {"reachable", "unmapped"},
                }
                if row["missing"]:
                    row["on_disk"] = tally.on_disk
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


def _few_left(found: _Presence) -> str:
    """How few of a place's songs are on disk: "none of its 2 songs are on disk here"."""

    songs = f"{found.songs:,} {'song' if found.songs == 1 else 'songs'}"
    if not found.on_disk:
        return f"none of its {songs} {'is' if found.songs == 1 else 'are'} on disk here"
    return (
        f"only {found.on_disk:,} of its {songs} {'is' if found.on_disk == 1 else 'are'} on disk "
        "here. If you removed the others yourself, clean the library in Kodi"
    )


def _missing_reason(view: KodiSettings, row: Mapping[str, Any]) -> str:
    """Why a music source looks missing from this computer, in plain words."""

    if row["here"] == "not_reachable":
        why = f"its folder {row['folder']} is not reachable here"
    else:
        why = _few_left(_Presence(int(row["songs"]), int(row["on_disk"])))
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
    away: Sequence[str] = (),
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
    # 0.9.9: a mapped folder whose songs are gone, whatever Kodi calls its source.
    warnings.extend(f"{reason} Clean stays refused until it is back." for reason in away)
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
    if counts.get("renamed"):
        warnings.append(_scan_first(counts["renamed"], counts["files_gone"]))
    elif counts.get("files_gone"):
        warnings.append(
            f"{label} lists {counts['files_gone']:,} songs whose files are gone. Clean the "
            "library from Tools when every folder is reachable."
        )
    if counts.get("files_not_read"):
        warnings.append(
            f"BeatNeat can't tell whether the files of {_songs(counts['files_not_read'])} of "
            f"{label} are gone: this computer can't read them (access denied, or no answer)."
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
