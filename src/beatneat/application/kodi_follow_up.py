"""Keep Kodi up to date with BeatNeat's moves (0.8.63, phase 1).

Kodi has no way to change a song's file: at its next scan a moved file becomes a new song with
no history, and history is kept only for an unchanged full path. So after a verified write
renames, moves or rewrites files, BeatNeat scans the changed folders itself, one at a time,
and gives each moved file's new song its rating, plays and last-played time back. Every change
to Kodi's library is a **follow-up** in the shared journal (``db/media_server_follow_up``), as
JRiver's are:

1. **Waiting** (``STARTED``): the receipts' mapped changes, per Kodi device, recorded at once and
   without contacting Kodi. The file write is never held back because Kodi is closed.
2. **Exact preview** (``PREVIEWED``): Kodi is read and each line says what it receives: a folder
   to scan, a song's rating, plays and last played (value now and new value; the old song's
   history is journaled here, by path, before any scan can drop it), or the cached cover
   pictures removed after a cover write. **Kodi: Update mode** = With each Apply previews and
   sends at once (except after a Duplicates removal, which only queues); On request (the
   default) waits for Settings, Tools or ``media_servers.waiting.send``.
3. **Send**: just before anything is sent, each old song still in Kodi is read again; when its
   history changed since the preview nothing is sent and a fresh preview is asked for. A scan
   waits until Kodi is not scanning (a scan request stops a running scan), and then until the
   scan is done. A new song's values are read and journaled (``ENTRY_BACKUP``, read back) just
   before its history is set, and the song is read back (``ENTRY_APPLIED``). A dropped
   connection or a Pause ends the batch with ``STOPPED``; Continue picks up at the first
   unfinished line and reads again before it decides.
4. **Undo** gives each changed song its journaled values back after checking it still holds
   what BeatNeat wrote. A scan needs no Undo (the file write's own Undo rescans), and a
   cover cache refresh none (the picture comes back from the file).

**Several devices on one MySQL or MariaDB library** are recognised by their library's
fingerprint (song count, newest song, last update and last addition). Scans and history go
through the first such device in Settings only; each device still gets its own cover-cache
refresh. When the first device does not answer, the others' changes wait: sending through two
devices would add the same plays twice.

**Removed duplicate copies (0.8.64, phase 2)**, with the rules JRiver's follow-up uses. When a
duplicate removal moves a copy to managed recovery (or the Recycle Bin), its write receipt
joins the follow-up as a *removed copy* (``queue`` reads the removal journal for the kept
copy; nothing is sent then, in either update mode, so Duplicates never waits for Kodi, its
scans included: ``after_duplicates_write`` only queues, T1018). It follows **Duplicate
copies: user data**: under ``off`` nothing is carried; otherwise the copy that receives it is
``duplicate_copies_user_data_target``'s, and the rating and plays merge by
``duplicate_copies_user_data_rating`` and ``_play_counts``. Its lines:

* ``carry``: the removed copy's song's rating, plays and last played go to the kept copy's
  song, with the verified backup and Undo of a rename's carry. When Kodi has no song for the
  removed copy any more, the daily copy of ratings and plays gives the history. When Kodi
  doesn't list the kept copy, its folder is scanned first, and the folder above it when Kodi
  skips that scan (a previewed line of its own, at most once per send, never the mapped folder
  and never past the same-tags guard); when it still doesn't, the change goes back on the
  waiting list (journaled, so it survives a restart) and goes once Kodi lists it. The same
  removal is never carried twice. Several removed copies of one kept copy chain in one preview:
  each line starts from what the line before leaves (T1018).
* The removed copy's old song **stays** (a reported line). Kodi's remote control has no call
  that removes one song, only the Clean, so the song goes when **Clean the library** in Tools
  removes the songs whose files are gone, with its preview.
* ``give_back``: when Duplicates' Undo restores a copy whose carry was sent (the restore journal
  names the removal it undoes), the restored copy's folder is scanned and the kept copy's song
  gives back exactly what the carry moved: the carried plays come off (plays since stay), and
  its rating and last played go back where it still holds the carried value. Kodi 22 can't
  clear a last-played time, so a kept copy that had none keeps the carried one, and the line
  says so. When Kodi no longer lists the restored copy's old song (a Clean took it), its new
  song gets the history it had. The send reads both songs again (a restored song that changed
  since the preview is refused), and writes and reads back the restored copy's song before
  anything leaves the kept copy's. Each give-back takes off its own carry's share of plays,
  while the kept song still holds the shares of the other carries standing on it, and several
  onto one kept song chain in one preview (T1018s), planned with one shared reading of the
  journal per device (T1018w). A give-back with nothing to write still goes, writing
  nothing, so its carry counts as taken back for a later one (T1018w). Undo restores exactly
  what the line
  changed, and only while both songs hold what the give-back left (or their backups): the plays
  are never on both. A restored song Kodi no longer lists holds nothing: the kept song gets the
  history back.
* Undo of a removed copy's carry leaves the kept copy as it is unless Kodi lists the removed
  copy's song still holding the carried history (a restored file Kodi hasn't read isn't
  enough), so Undo never loses history. Nor while a newer carry onto the same kept song,
  still standing, moved one of its fields (bus 0140): that carry is undone or given back
  first, so Undo never takes away a value it set.

A device sharing an earlier device's library gets these as reported lines: they go through the
first device, as every history change does.

**One song for two files (0.8.64, the real Kodi 22.0 RC2).** Kodi keeps one song for two files
with the same tags (album, disc, track, title), at whichever path it scanned last: a scan of a
copy moves the song, its id, to the copy, and **clears its rating, plays and last played**. So
every carry compares song ids: when the receiving song is the source song itself (read at the
preview, or the daily copy's entry for the old file), it is one song (``same_song``), for a
rename as for a removed copy. Holding its history still, nothing is carried; cleared by Kodi's
move, it gets exactly its own history back (``kodi_cleared``), never a second share of plays, and
its Undo leaves it so. A restore after such a removal, or of a copy whose tags match the kept
copy's (BeatNeat's own reading), gives nothing back and its folder is not scanned: the scan
would move Kodi's one song away from the kept copy and clear it. A give-back that finds Kodi's
kept song at the restored copy's path subtracts nothing.

BeatNeat never sends a tag field to Kodi and never anything that deletes a file. Kodi's
Clean runs only on request (``application/kodi_library``).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.jriver_follow_up import (
    FollowUpRefused,
    duplicate_removal,
    duplicate_restore,
    separator_for,
)
from beatneat.application.kodi_cover_guidance import COVER_GUIDANCE
from beatneat.application.media_server_follow_up_recovery import (
    FINISHED_STEPS,
    RESUMABLE,
    UNDOABLE_HEADS,
    done_count,
    line_backups,
    line_states,
    undo_follow_up,
)
from beatneat.application.media_server_settings import (
    KodiConnection,
    NetworkPathMapping,
    map_network_path,
    trusted_certificate_for,
)
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_server_follow_up import (
    HistoryCopyStore,
    MediaServerFollowUpJournal,
    latest_preview,
    server_path_key,
    server_scope,
)
from beatneat.db.plex_repair_journal import JournalEntry, JournalEvent
from beatneat.domain.listener_history import (
    ListenerHistory,
    plan_history_carry,
    points_to_stars,
)
from beatneat.filesystem.long_paths import effective_max_path
from beatneat.providers.credentials import (
    CredentialResolutionError,
    CredentialResolver,
    SecureCredentialResolver,
)
from beatneat.providers.media_server_http import (
    MediaServerRequester,
    MediaServerRequestError,
    media_server_credential_reference,
)
from beatneat.providers.media_server_jriver import RequestPace
from beatneat.providers.media_server_kodi import (
    LAST_PLAYED,
    PLAYS,
    RATING,
    USER_RATING,
    KodiClient,
    KodiError,
    KodiSong,
    KodiSupport,
    last_played_seconds,
    last_played_text,
    same_song_path,
    support_for,
    wanted_cover_urls,
)
from beatneat.providers.server_endpoint import parse_server_endpoint

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.config import UserSettings

type MediaChange = tuple[str, str]
type MediaMove = tuple[str, str]
type Line = dict[str, Any]
type Progress = Callable[[int, int, str], None]
SERVER: Final = "kodi"
LABEL: Final = "Kodi"
CONFIRMATION_MINUTES: Final = 60
# The rename carry's choices, as for Plex and JRiver: the new song is the same recording, so
# a rating it already has (read from its tags) wins and plays are added.
RATING_POLICY: Final = "prefer_kept"
PLAY_POLICY: Final = "add"
UNDO_OPERATION: Final = "media_servers.follow_up.undo"
# A Kodi follow-up holds at most 20 changes: a move can need a report, a carry, two scans and
# two cover lines, and the exact preview stays within one 64 KB journal event.
CHANGES_PER_FOLLOW_UP: Final = 20
MAX_LINES: Final = 6 * CHANGES_PER_FOLLOW_UP
IMAGE_SUFFIXES: Final = frozenset({".jpg", ".jpeg", ".png", ".webp", ".tbn"})
# Only these dedicated actions can send their previews. Automatic sends must skip them.
OWN_KINDS: Final = frozenset({"clean", "covers", "album_cover_scan"})
# 0.8.64 (phase 2): a sent line that still stands (applied, or left by an Undo).
_STANDING: Final = frozenset({"ENTRY_APPLIED", "ENTRY_UNDO_SKIPPED"})
_FIELD_WORDS: Final = {
    USER_RATING: "rating",
    RATING: "rating",
    PLAYS: "plays",
    LAST_PLAYED: "last played time",
}
# 0.8.64: what a carry says when Kodi keeps one song for both files.
SAME_SONG_MESSAGE: Final = "Kodi keeps one song for both files; its history stays on it."
KODI_CLEARED_MESSAGE: Final = (
    "Kodi moved its one song for both files here and cleared its history; BeatNeat put it back."
)
DUPLICATES_NEAR_MESSAGE: Final = (
    " BeatNeat doesn't scan the folder above it: another folder there holds a copy with the "
    "same tags, and Kodi would move that copy's song and clear its history. Run Kodi's own "
    "library update, or scan the folder in Kodi."
)
# How far back the journal is read for a removal's carry and its give-back.
_JOURNAL_LOOKBACK: Final = 2_000
# The most files the parent scan's same-tags guard reads in the folder above; more count as a
# same-tags copy there (0.8.64, T1018).
NEAR_ROWS: Final = 20_000


# 0.9.9: Windows' "file not found" and "path not found". A network path, a server or a drive that it
# doesn't find is a FileNotFoundError as well, and says nothing about the file.
_NOT_THERE: Final = frozenset({None, 0, 2, 3})
_PATH_NOT_FOUND: Final = 3  # also what Windows says of a path that is too long for it


def look_at[T](read: Callable[[str], T], path: str) -> T | None:
    """0.9.9: is it there? What ``read`` found, or None when ``path`` is clearly gone. Any other
    answer (access denied, a timeout, no network) is raised: then nobody knows."""

    try:
        return read(path)
    except NotADirectoryError:
        return None
    except FileNotFoundError as error:
        answer = getattr(error, "winerror", None)
        limit = effective_max_path()
        too_long = limit is not None and len(path) > limit - 12
        if answer not in _NOT_THERE or (answer == _PATH_NOT_FOUND and too_long):
            raise
        return None


def names_in_folder(folder: str) -> frozenset[str] | None:
    """0.9.9: every name in a folder, in one look (``look_at``). None: the folder is gone."""

    def names(path: str) -> frozenset[str]:
        with os.scandir(path) as found:
            return frozenset(item.name for item in found)

    return look_at(names, folder)


def file_is_gone(file: str) -> bool:
    """0.9.9: whether a file is clearly gone; an error that doesn't tell is raised."""

    return look_at(os.stat, file) is None


def why_not_read(error: Exception) -> str:
    """0.9.9: a few words for the error of ``look_at``."""

    if isinstance(error, PermissionError):
        return "access denied"
    if isinstance(error, TimeoutError):
        return "no answer in time"
    if isinstance(error, FileNotFoundError):
        return "network path, drive or name not found"
    number = getattr(error, "winerror", None) or getattr(error, "errno", None)
    return f"error {number}" if number else "an error"


@dataclass(frozen=True, slots=True)
class ScanTiming:
    """How long a send waits for Kodi's scans (seconds); tests make these short."""

    idle: float = 600.0
    start: float = 5.0
    finish: float = 1_800.0
    appear: float = 10.0
    poll: float = 1.0


@dataclass(frozen=True, slots=True)
class KodiSettings:
    """One Kodi device's connection and the behaviour settings."""

    connection: KodiConnection
    index: int = 0
    update_mode: str = "on_request"
    scan_old_folders: bool = True
    carry_history: str = "carry"
    rating_field: str = USER_RATING
    clean: str = "on_request"
    refresh_covers: bool = True
    pace: int = 20
    pinned_sha256: str | None = None
    pinned_other_name: bool = False
    # 0.8.64 (phase 2): Duplicate copies: user data, for a removed copy's history.
    carry_user_data: str = "carry_or_refuse"
    user_data_target: str = "playlist_target"
    copy_rating_policy: str = "prefer_kept"
    copy_play_policy: str = "add"

    @classmethod
    def of(cls, settings: UserSettings, connection: KodiConnection, index: int) -> KodiSettings:
        trusted = trusted_certificate_for(
            settings.media_server_trusted_certificates, SERVER, connection.url
        )
        return cls(
            connection=connection,
            index=index,
            update_mode=settings.kodi_update_mode,
            scan_old_folders=settings.kodi_scan_old_folders,
            carry_history=settings.kodi_carry_history,
            rating_field=settings.kodi_rating_field,
            clean=settings.kodi_clean,
            refresh_covers=settings.kodi_refresh_covers,
            pace=settings.media_server_request_pace,
            pinned_sha256=None if trusted is None else trusted.sha256,
            pinned_other_name=bool(trusted is not None and trusted.other_name),
            carry_user_data=settings.duplicate_copies_carry_user_data,
            user_data_target=settings.duplicate_copies_user_data_target,
            copy_rating_policy=settings.duplicate_copies_user_data_rating,
            copy_play_policy=settings.duplicate_copies_user_data_play_counts,
        )

    @property
    def label(self) -> str:
        return self.connection.label

    @property
    def possessive(self) -> str:
        return self.connection.possessive

    @property
    def name(self) -> str:
        return self.connection.name

    @property
    def configured(self) -> bool:
        connection = self.connection
        return bool(connection.url and connection.username and connection.mappings)

    @property
    def base_url(self) -> str:
        if not self.connection.url:
            return ""
        return parse_server_endpoint(
            self.connection.url, service="Media server", allow_base_path=True
        ).base_url

    @property
    def scope(self) -> str:
        return server_scope(SERVER, self.base_url)


def kodi_devices(settings: UserSettings) -> list[KodiSettings]:
    """Every Kodi device in Settings order."""

    return [
        KodiSettings.of(settings, connection, index)
        for index, connection in enumerate(settings.media_server_kodi)
    ]


def kodi_enabled(settings: UserSettings) -> bool:
    return any(device.enabled for device in settings.media_server_kodi)


def kodi_requester(view: KodiSettings) -> MediaServerRequester:
    """A requester bound to one device's address and any approved certificate."""

    return MediaServerRequester(
        view.connection.url,
        pinned_sha256=view.pinned_sha256,
        pinned_other_name=view.pinned_other_name,
    )


def _mapping_for(local: str, mappings: Sequence[NetworkPathMapping]) -> NetworkPathMapping | None:
    for mapping in sorted(mappings, key=lambda item: len(item.local_root), reverse=True):
        if map_network_path(local, (mapping,)) is not None:
            return mapping
    return None


def _suffix(path: str) -> str:
    return PurePath(path.replace("\\", "/")).suffix.casefold()


def _parent(local: str) -> str:
    if "\\" in local or local[1:3] == ":\\":
        return str(PureWindowsPath(local).parent)
    return str(PurePath(local).parent)


def _server_folder(server_path: str, separator: str) -> str:
    return server_path.rsplit(separator, 1)[0]


def _add_parent_scan(
    parents: dict[str, Line],
    view: KodiSettings,
    local: str,
    server_path: str,
    separator: str,
) -> None:
    """0.8.64: name the scan of the folder above ``local``'s folder that the send runs when
    Kodi skips the folder's own scan (the real Kodi 22.0 RC2 sometimes logs "does not exist -
    skipping scan" for a folder that exists, and a scan of its parent finds the file at once).
    Only inside the mapped folder, never the mapped folder itself (the whole library). One line
    per parent, listing the files it is for (T1018: previewed and journaled before it goes)."""

    mapping = _mapping_for(local, view.connection.mappings)
    if mapping is None:
        return
    root = mapping.server_root.rstrip("\\/") + separator
    parent = _server_folder(_server_folder(server_path, separator), separator)
    if len(parent) <= len(root) or not same_song_path(parent[: len(root)], root, separator):
        return
    line = parents.setdefault(
        parent,
        {
            "action": "scan",
            "folder": parent,
            "file": _parent(_parent(local)),
            "role": "parent",
            "separator": separator,
            "files": [],
            "folders": [],
        },
    )
    if server_path not in line["files"]:
        line["files"].append(server_path)
    if _parent(local) not in line["folders"]:
        line["folders"].append(_parent(local))


# ---- history in Kodi's form ---------------------------------------------------------------------
def song_history(song: KodiSong | None, rating_field: str) -> dict[str, Any]:
    """A song's rating, plays and last played as Kodi holds them (``None``: no rating)."""

    if song is None:
        return {"rating": None, "plays": 0, "last_played": ""}
    rating: float | int | None = song.userrating if rating_field == USER_RATING else song.rating
    return {"rating": rating, "plays": song.plays, "last_played": song.last_played}


def _listener(history: Mapping[str, Any]) -> ListenerHistory:
    rating = history.get("rating")
    return ListenerHistory(
        rating=float(rating) if isinstance(rating, int | float) and rating > 0 else None,
        plays=int(history.get("plays") or 0),
        last_played=last_played_seconds(str(history.get("last_played") or "")),
    )


def kodi_rating(points: float | None, rating_field: str) -> int | float | None:
    """A 0-10 rating as Kodi's user rating (a whole number, a half rounding up) or rating."""

    if points is None or points <= 0:
        return None
    if rating_field != USER_RATING:
        return round(min(10.0, float(points)), 1)
    whole = int(Decimal(str(min(10.0, float(points)))).quantize(Decimal(1), ROUND_HALF_UP))
    return max(1, min(10, whole))


def carry_history(
    kept: Mapping[str, Any],
    source: Mapping[str, Any],
    rating_field: str,
    *,
    rating_policy: str = RATING_POLICY,
    play_policy: str = PLAY_POLICY,
) -> dict[str, Any]:
    """What the receiving song holds after the carry: a rename's (prefer kept, add plays, the
    later time), or a removed copy's under Duplicate copies: user data (0.8.64)."""

    held = _listener(kept)
    plan = plan_history_carry(
        held,
        [_listener(source)],
        rating_policy=rating_policy,
        play_count_policy=play_policy,
    )
    values: tuple[object, ...] = (kept.get("last_played"),)
    if play_policy != "off":
        values = (*values, source.get("last_played"))
    times = [str(value) for value in values if value]
    latest = max(times, key=lambda text: last_played_seconds(text) or 0) if times else ""
    kept_rating = kept.get("rating")
    rating = (
        kept_rating  # the kept song's own value, exactly (no rounding through stars)
        if isinstance(kept_rating, int | float)
        and kept_rating > 0
        and plan.after.rating == held.rating
        else kodi_rating(plan.after.rating, rating_field)
    )
    return {"rating": rating, "plays": plan.after.plays, "last_played": latest}


def line_carry(
    kept: Mapping[str, Any], line: Mapping[str, Any], rating_field: str
) -> dict[str, Any]:
    """What a carry line gives ``kept``, with the policies the line was previewed under."""

    return carry_history(
        kept,
        line["source"],
        rating_field,
        rating_policy=str(line.get("rating_policy") or RATING_POLICY),
        play_policy=str(line.get("play_policy") or PLAY_POLICY),
    )


def history_values(history: Mapping[str, Any], rating_field: str) -> dict[str, object]:
    """The fields sent to Kodi for a history (no rating is 0)."""

    rating = history.get("rating")
    field_name = USER_RATING if rating_field == USER_RATING else RATING
    value: object = (
        (int(rating) if field_name == USER_RATING else float(rating))
        if isinstance(rating, int | float) and rating > 0
        else (0 if field_name == USER_RATING else 0.0)
    )
    return {
        field_name: value,
        PLAYS: int(history.get("plays") or 0),
        LAST_PLAYED: str(history.get("last_played") or ""),
    }


def stars_label(rating: object) -> str:
    """A Kodi rating in stars for people (one star is two points; a half rounds up)."""

    stars = points_to_stars(float(rating)) if isinstance(rating, int | float) else None
    if stars is None:
        return "no rating"
    return f"{rating:g} ({stars} {'star' if stars == 1 else 'stars'})"


def summarize(lines: Sequence[Line], label: str = LABEL) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for line in lines:
        # T1018x: a give-back with nothing to write only takes its carry back (``taken_back``).
        key = (
            "taken_back"
            if line["action"] == "give_back" and line.get("nothing_to_change")
            else line["action"]
        )
        counts[key] = counts.get(key, 0) + 1
    words = []
    copies = sum(1 for line in lines if line["action"] == "carry" and line.get("removed_copy"))
    renamed = counts.get("carry", 0) - copies
    if renamed:
        noun = "song" if renamed == 1 else "songs"
        words.append(f"give {renamed:,} renamed {noun} their ratings and plays")
    if copies:
        noun = "copy" if copies == 1 else "copies"
        words.append(f"give {copies:,} kept {noun} a removed copy's ratings and plays")
    taken = counts.get("taken_back", 0)
    if counts.get("give_back"):
        noun = "copy" if counts["give_back"] == 1 else "copies"
        given = f"give back what {counts['give_back']:,} restored {noun} gave"
        words.append(given + (f", and {_taken_back_words(taken, more=True)}" if taken else ""))
    elif taken:
        words.append(_taken_back_words(taken, more=False))
    if counts.get("scan"):
        noun = "folder" if counts["scan"] == 1 else "folders"
        words.append(f"scan {counts['scan']:,} {noun}")
    if counts.get("cover"):
        noun = "cover" if counts["cover"] == 1 else "covers"
        words.append(f"refresh {counts['cover']:,} cached {noun}")
    headline = f"{label}: " + ("; ".join(words) if words else "nothing to change") + "."
    if counts.get("cover"):
        headline += f" {COVER_GUIDANCE}"
    return {"counts": counts, "headline": headline}


def _taken_back_words(taken: int, *, more: bool) -> str:
    """0.8.64 (T1018x): the carries a preview only takes back (nothing changes)."""

    if more:
        return f"take back {taken:,} more {'carry' if taken == 1 else 'carries'} (nothing changes)"
    copies = "restored copy's carry" if taken == 1 else "restored copies' carries"
    return f"take back {taken:,} {copies} (nothing changes)"


@dataclass
class _Plan:
    lines: list[Line] = field(default_factory=list)

    def add(self, line: Line) -> None:
        line["n"] = len(self.lines)
        self.lines.append(line)


@dataclass(frozen=True, slots=True)
class _Device:
    view: KodiSettings
    client: KodiClient
    support: KodiSupport
    shared_with: KodiSettings | None = None
    # 0.8.64 (T1018): what the lines planned so far in this preview leave on a song, by its
    # mapped file: a second removed copy carrying to the same kept copy starts from there.
    projected: dict[str, dict[str, Any]] = field(default_factory=dict)
    # T1018w: the journal reads and plans this preview shares across the device's waiting
    # follow-ups (given back, carry records, the give-backs planned so far), with ``projected``.
    cache: dict[str, Any] = field(default_factory=dict)


class KodiFollowUp:
    """Queue, preview, send, continue and undo Kodi follow-ups for every device."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Callable[[], UserSettings],
        *,
        credentials: CredentialResolver | None = None,
        requester: Callable[[KodiSettings], MediaServerRequester] = kodi_requester,
        pace: Callable[[int], RequestPace | None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        folder_exists: Callable[[str], bool] = os.path.isdir,
        file_exists: Callable[[str], bool] = os.path.exists,
        folder_names: Callable[[str], Collection[str] | None] | None = None,
        timing: ScanTiming | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        removal: Callable[[str, str], Mapping[str, Any] | None] | None = None,
        restore: Callable[[str, str], str | None] | None = None,
        tags: Callable[[str], tuple[str, ...] | None] | None = None,
        duplicates_near: Callable[[str, str], bool] | None = None,
    ) -> None:
        self._factory = factory
        # 0.8.64: what BeatNeat reads of a file's tags (album, disc, track, title), and
        # whether a folder holds, outside a given folder, a file whose tags another file shares.
        self._tags = tags or (lambda local: inventory_tags(factory, local))
        self._duplicates_near = duplicates_near or (
            lambda parent, folder: inventory_duplicates_near(factory, parent, folder)
        )
        # 0.8.64 (phase 2): the removal and restore journals, read when a receipt is queued.
        self._removal = removal or (lambda receipt, path: duplicate_removal(factory, receipt, path))
        self._restore = restore or (lambda receipt, path: duplicate_restore(factory, receipt, path))
        self._settings = settings
        self._credentials = credentials or SecureCredentialResolver()
        self._requester = requester
        self._pace = pace or (lambda per_second: RequestPace(per_second))
        self._clock = clock
        self.folder_exists = folder_exists
        self.file_exists = file_exists
        # 0.9.9: the names in a folder. A caller with files of its own and no such list is asked
        # about each file.
        self.folder_names = folder_names or (
            names_in_folder if file_exists is os.path.exists else None
        )
        self.timing = timing or ScanTiming()
        self._sleep = sleep
        self._monotonic = monotonic
        self.journal = MediaServerFollowUpJournal(factory)
        self.history = HistoryCopyStore(factory)
        self._lock = threading.RLock()
        self._answers: dict[str, tuple[str, str]] = {}  # ``take_answers``
        # 0.8.64 (T1018): the folders above that this send scanned, and why it left one alone
        # (by server path), so each parent is scanned at most once per send.
        self._parents_scanned: set[str] = set()
        self._parents_left: dict[str, str] = {}

    # ---- devices and connections ------------------------------------------------------------
    def devices(self) -> list[KodiSettings]:
        return kodi_devices(self._settings())

    def enabled_devices(self) -> list[KodiSettings]:
        return [view for view in self.devices() if view.connection.enabled]

    def device(self, name: str | None = None) -> KodiSettings:
        """One device by its name (any case); without a name, the first enabled device."""

        devices = self.devices()
        if name is None or not name.strip():
            enabled = [view for view in devices if view.connection.enabled]
            if not enabled:
                raise FollowUpRefused("Kodi is off in Settings.")
            return enabled[0]
        wanted = name.strip().casefold()
        for view in devices:
            if view.name.casefold() == wanted or (not view.name and wanted == "kodi"):
                return view
        raise FollowUpRefused("No Kodi device has that name in Settings.")

    def by_scope(self, scope: str) -> KodiSettings | None:
        return next((view for view in self.devices() if view.scope == scope), None)

    def client(self, view: KodiSettings) -> KodiClient:
        if not view.connection.enabled:
            raise FollowUpRefused(f"{view.label} is off in Settings.")
        if not view.configured:
            raise FollowUpRefused(f"Set {view.possessive} address, web-server user and folders.")
        try:
            password = self._credentials.resolve(
                media_server_credential_reference(SERVER, view.connection.url)
            )
        except CredentialResolutionError:
            password = None
        if not password:
            raise FollowUpRefused(f"Store {view.possessive} web-server password in Settings.")
        return KodiClient(
            self._requester(view),
            username=view.connection.username,
            password=password,
            pace=self._pace(view.pace),
        )

    def connect(self, view: KodiSettings) -> tuple[KodiClient, KodiSupport]:
        try:
            client = self.client(view)
            support = support_for(client.version())
        except (MediaServerRequestError, FollowUpRefused) as error:
            refused = isinstance(error, FollowUpRefused)
            self._answers[view.connection.url] = (
                "not_configured" if refused else _reason(error),
                "",
            )
            raise
        reason = {"untested": "version_not_tested", "too_old": "too_old"}.get(support.state, "")
        self._answers[view.connection.url] = (reason, support.version_text)
        return client, support

    def take_answers(self) -> dict[str, tuple[str, str]]:
        """0.9.9: what each Kodi that was asked since the last call answered, by its address: why
        it can't be used ("" when it can) and its version."""

        answers, self._answers = self._answers, {}
        return answers

    # ---- the shared-library guard -----------------------------------------------------------
    @staticmethod
    def fingerprint(client: KodiClient) -> tuple[object, ...]:
        """A library's fingerprint: two devices on one MySQL or MariaDB library read the same."""

        try:
            properties = client.library_properties()
        except KodiError:
            properties = {}
        newest = client.newest_song()
        return (
            client.song_count(),
            None if newest is None else newest.songid,
            None if newest is None else newest.file,
            properties.get("librarylastupdated"),
            properties.get("songslastadded"),
            properties.get("songsmodified"),
        )

    def shared_library(
        self, views: Sequence[KodiSettings] | None = None
    ) -> dict[str, KodiSettings | None]:
        """For each enabled device's scope, the earlier device it shares a library with
        (``None``: its own library). A device whose earlier devices could not be read is left
        out: its changes wait."""

        views = list(views if views is not None else self.enabled_devices())
        if len(views) == 1:
            return {views[0].scope: None}  # one device: nothing to share with
        prints: list[tuple[KodiSettings, tuple[object, ...] | None]] = []
        found: dict[str, KodiSettings | None] = {}
        for view in views:
            try:
                fingerprint: tuple[object, ...] | None = self.fingerprint(self.client(view))
            except (MediaServerRequestError, FollowUpRefused, ValueError):
                fingerprint = None
            earlier_unknown = any(item is None for _view, item in prints)
            primary = next(
                (other for other, item in prints if item is not None and item == fingerprint),
                None,
            )
            prints.append((view, fingerprint))
            if fingerprint is None or (primary is None and earlier_unknown):
                continue
            found[view.scope] = primary
        return found

    # ---- 1. waiting ------------------------------------------------------------------------
    def queue(
        self,
        receipts: Mapping[str, tuple[Sequence[MediaChange], Sequence[MediaMove], bool]],
    ) -> dict[str, Any]:
        """Record the receipts' mapped changes for each enabled device (no network). The third
        value of each receipt says whether it wrote covers."""

        devices = [view for view in self.enabled_devices() if view.configured]
        if not self.enabled_devices():
            return {"status": "disabled"}
        if not devices:
            return {"status": "not_configured"}
        started: list[str] = []
        total = 0
        already = True
        with self._lock:
            for view in devices:
                open_receipts = self._open_receipts(view.scope)
                changes: list[tuple[str, dict[str, Any]]] = []
                for receipt, (receipt_changes, moves, covers) in receipts.items():
                    if receipt in open_receipts:
                        continue
                    already = False
                    for item in kodi_changes(
                        receipt_changes, moves, view.connection.mappings, covers=covers
                    ):
                        changes.append((receipt, self._copy_change(view, receipt, item)))
                if not changes:
                    continue
                for start in range(0, len(changes), CHANGES_PER_FOLLOW_UP):
                    chunk = changes[start : start + CHANGES_PER_FOLLOW_UP]
                    count = len(chunk)
                    event = self.journal.start(
                        view.scope,
                        f"{view.label}: {count:,} {'change' if count == 1 else 'changes'} waiting.",
                        {
                            "server": SERVER,
                            "device": view.name,
                            "receipts": list(dict.fromkeys(receipt for receipt, _ in chunk)),
                            "changes": [item for _receipt, item in chunk],
                        },
                    )
                    started.append(event.entry_id)
                total += len(changes)
        if not started:
            if receipts and already:
                return {"status": "already_waiting"}
            return {"status": "unmapped" if receipts else "no_changes"}
        return {
            "status": "waiting",
            "follow_up_id": started[0],
            "follow_up_ids": started,
            "change_count": total,
        }

    def _copy_change(
        self, view: KodiSettings, receipt: str, item: dict[str, Any]
    ) -> dict[str, Any]:
        """0.8.64 (phase 2): a deleted file a duplicate removal took away becomes a removed
        copy (with the kept copy that gets its history); a created file a Duplicates restore
        brought back, a restored copy. No network: the removal and restore journals say."""

        path = str(item["path"])
        if item["kind"] == "deleted":
            removal = self._removal(receipt, path)
            if removal is None:
                return item
            kept = removal.get("kept_path")
            target = removal.get("playlist_target") or kept
            receiver = kept if view.user_data_target == "same_class" else target
            if not isinstance(receiver, str) or not receiver:
                return item
            return {
                "kind": "removed_copy",
                "path": path,
                "kept_path": receiver,
                "target_reason": view.user_data_target,
                "destination": removal.get("destination"),
                "operation_id": receipt,
                "carry": view.carry_user_data != "off",
            }
        if item["kind"] == "created":
            removal_id = self._restore(receipt, path)
            if removal_id:
                return {
                    "kind": "restored_copy",
                    "path": path,
                    "operation_id": receipt,
                    "removal_id": removal_id,
                }
        return item

    def _open(self, scope: str) -> list[JournalEntry]:
        entries = self.journal.open_entries(scope)
        return [entry for entry in entries if entry.started.get("kind") not in OWN_KINDS]

    def _open_receipts(self, scope: str) -> set[str]:
        found: set[str] = set()
        for entry in self._open(scope):
            found.update(str(item) for item in entry.started.get("receipts") or ())
        return found

    def waiting(self) -> dict[str, Any]:
        """The follow-ups still to send, per device, with their counts (no network)."""

        devices = [view for view in self.devices() if view.connection.url]
        if not devices:
            return {"server": SERVER, "status": "not_configured", "items": [], "change_count": 0}
        items: list[dict[str, Any]] = []
        total = 0
        for view in devices:
            for entry in self._open(view.scope):
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                count = len(entry.started.get("changes") or ())
                total += count
                items.append(
                    {
                        "follow_up_id": entry.entry_id,
                        "device": view.name,
                        "state": {"STARTED": "waiting", "PREVIEWED": "previewed"}.get(
                            entry.state, "stopped"
                        ),
                        "since": entry.started_at.isoformat(),
                        "change_count": count,
                        "receipt_count": len(entry.started.get("receipts") or ()),
                        "line_count": 0
                        if preview is None
                        else len(preview.details.get("lines") or ()),
                        "done_count": done_count(events),
                        "message": entry.message,
                    }
                )
        return {
            "server": SERVER,
            "status": "waiting" if items else "clear",
            "items": items,
            "change_count": total,
            "headline": (
                f"{LABEL}: {total:,} {'change' if total == 1 else 'changes'} waiting"
                if items
                else f"{LABEL}: nothing waiting"
            ),
        }

    # ---- 2. the exact preview ---------------------------------------------------------------
    def _unlocked_preview(
        self,
        follow_up_ids: Sequence[str] | None = None,
        *,
        confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        views = [view for view in self.enabled_devices() if view.configured]
        wanted = {
            view.scope: [
                entry
                for entry in self._open(view.scope)
                if follow_up_ids is None or entry.entry_id in follow_up_ids
            ]
            for view in views
        }
        if not any(wanted.values()):
            return {"status": "no_changes", "lines": [], "follow_up_ids": []}
        shared = self.shared_library(views)
        confirmation = confirmation_id or uuid4().hex
        expires = self._clock() + timedelta(minutes=CONFIRMATION_MINUTES)
        all_lines: list[Line] = []
        previewed: list[str] = []
        stopped: list[str] = []
        waiting: list[dict[str, str]] = []
        versions: dict[str, Any] = {}
        sends = True
        for view in views:
            entries = wanted[view.scope]
            if not entries:
                continue
            stopped += [entry.entry_id for entry in entries if entry.state in RESUMABLE]
            if view.scope not in shared:
                waiting.append({"device": view.name, "reason": "not_answering"})
                continue
            client, support = self.connect(view)
            device = _Device(view, client, support, shared[view.scope])
            versions[view.name or LABEL] = support.document()
            for entry in entries:
                if entry.state in RESUMABLE:
                    continue  # a stopped batch keeps its own lines: Continue sends it
                plan = self._plan(device, entry)
                if len(plan.lines) > MAX_LINES:
                    raise FollowUpRefused("A Kodi follow-up has more lines than one preview holds.")
                self.journal.append(
                    entry.entry_id,
                    view.scope,
                    "PREVIEWED",
                    summarize(plan.lines, view.label)["headline"],
                    {
                        "confirmation_id": confirmation,
                        "expires_at": expires.isoformat(),
                        "lines": plan.lines,
                        "version": support.document(),
                        "shared_with": None
                        if device.shared_with is None
                        else device.shared_with.name,
                    },
                )
                previewed.append(entry.entry_id)
                all_lines.extend(
                    {**line, "follow_up_id": entry.entry_id, "device": view.name}
                    for line in plan.lines
                )
            sends = sends and (
                support.changes or not any(line["action"] != "report" for line in all_lines)
            )
        summary = summarize(all_lines)
        return {
            "server": SERVER,
            "status": "ready" if previewed else "stopped_only" if stopped else "waiting",
            "confirmation_id": confirmation if previewed else None,
            "expires_at": expires.isoformat() if previewed else None,
            "follow_up_ids": previewed,
            "stopped_follow_up_ids": stopped,
            "waiting_devices": waiting,
            "lines": all_lines,
            "line_count": len(all_lines),
            "headline": summary["headline"],
            "counts": summary["counts"],
            "versions": versions,
            "sends": sends,
        }

    def _plan(self, device: _Device, entry: JournalEntry) -> _Plan:
        view, client = device.view, device.client
        plan = _Plan()
        scans: dict[str, str] = {}
        old_scans: dict[str, str] = {}
        parents: dict[str, Line] = {}
        restored: list[tuple[Mapping[str, Any], tuple[str, str]]] = []
        carries: list[Line] = []
        gives: list[Line] = []
        covers: list[Line] = []
        seen_urls: set[str] = set()
        shared = device.shared_with
        mappings = view.connection.mappings
        cache = device.cache
        for change in entry.started.get("changes") or ():
            kind = str(change.get("kind"))
            local = str(change.get("path"))
            mapping = _mapping_for(local, mappings)
            server = None if mapping is None else map_network_path(local, (mapping,))
            if mapping is None or server is None:
                plan.add({"action": "report", "file": local, "reason": "unmapped"})
                continue
            separator = separator_for(mapping)
            folder = _server_folder(server, separator)
            if kind == "cover_image":
                if view.refresh_covers:
                    self.cover_line(client, covers, seen_urls, local, [server])
                continue
            if kind in {"modified", "created"}:
                if shared is None:
                    scans.setdefault(folder, _parent(local))
                if kind == "modified" and change.get("covers") and view.refresh_covers:
                    song = client.song_by_path(server, separator)
                    if song is not None:
                        urls = wanted_cover_urls(client.song_art(song.songid))
                        self.cover_line(client, covers, seen_urls, local, urls)
                continue
            if kind == "deleted":
                plan.add({"action": "report", "file": local, "reason": "removed"})
                continue
            if kind == "removed_copy":
                self._plan_removed_copy(
                    device, change, (server, separator), plan, scans, parents, carries, cache
                )
                continue
            if kind == "restored_copy":
                removal_id = str(change.get("removal_id") or "")
                if shared is None and (
                    self._same_song_removal(view.scope, removal_id, local, cache)
                    or self._tags_match_kept(view.scope, removal_id, local, cache)
                ):
                    # Kodi keeps one song for the restored copy and the kept copy: nothing to
                    # give back, and no scan (it would move that song away from the kept copy).
                    plan.add({"action": "report", "file": local, "reason": "same_song_restored"})
                    continue
                if shared is None:
                    scans.setdefault(folder, _parent(local))  # Kodi lists the copy again
                restored.append((change, (server, separator)))
                continue
            old_local = str(change.get("from_path"))
            old_mapping = _mapping_for(old_local, mappings)
            old_server = (
                None if old_mapping is None else map_network_path(old_local, (old_mapping,))
            )
            if shared is not None:
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "shared",
                        "through": shared.label,
                    }
                )
                continue
            scans.setdefault(folder, _parent(local))
            if old_mapping is None or old_server is None:
                continue
            old_separator = separator_for(old_mapping)
            old_folder = _server_folder(old_server, old_separator)
            old_song = client.song_by_path(old_server, old_separator)
            if old_folder != folder:
                if view.scan_old_folders and self.folder_exists(_parent(old_local)):
                    old_scans.setdefault(old_folder, _parent(old_local))
                elif old_song is not None:
                    plan.add(
                        {
                            "action": "report",
                            "file": old_local,
                            "reason": "old_song_stays",
                            "songid": old_song.songid,
                        }
                    )
            source = song_history(old_song, view.rating_field)
            origin = "song"
            source_songid = None if old_song is None else old_song.songid
            if old_song is None:
                # Only the copy of this server path: a remapped folder's old history is
                # not this song's (0.8.63, T1002).
                copied = self.history.lookup(view.scope, old_local, old_server)
                if copied is None:
                    plan.add(
                        {
                            "action": "report",
                            "file": local,
                            "from_file": old_local,
                            "reason": "no_history",
                        }
                    )
                    continue
                source = {
                    "rating": kodi_rating(copied.rating, view.rating_field),
                    "plays": copied.plays,
                    "last_played": last_played_text(copied.last_played),
                }
                origin = "copy"
                source_songid = _entry_songid(copied.entry_key)
            if _listener(source).empty:
                continue
            if view.carry_history == "off":
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "carry_off",
                        "source": source,
                    }
                )
                continue
            new_song = client.song_by_path(server, separator)
            if new_song is not None and is_same_song(new_song, source_songid, source):
                # Kodi moved the song itself to the new path: its history came with it.
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "same_song",
                        "songid": new_song.songid,
                    }
                )
                continue
            kept = song_history(new_song, view.rating_field)
            if new_song is None:
                _add_parent_scan(parents, view, local, server, separator)
            carries.append(
                {
                    "action": "carry",
                    "file": local,
                    "from_file": old_local,
                    "server_path": server,
                    "from_server_path": old_server,
                    "separator": separator,
                    "songid": None if new_song is None else new_song.songid,
                    "source_songid": source_songid,
                    "origin": origin,
                    "field": view.rating_field,
                    "source": source,
                    "now": None if new_song is None else kept,
                    "new": carry_history(kept, source, view.rating_field),
                }
            )
        # T1018t: the give-backs onto one kept song go newest carry first, each taking back what
        # its own carry put on it.
        for change, where in self._newest_carry_first(view.scope, restored, cache):
            self._plan_restored_copy(device, change, where, gives, parents, cache)
        for folder, local in scans.items():
            plan.add({"action": "scan", "folder": folder, "file": local, "role": "new"})
        for folder, local in old_scans.items():
            if folder not in scans:
                plan.add({"action": "scan", "folder": folder, "file": local, "role": "old"})
        for folder, line in parents.items():
            if folder not in scans:
                plan.add(line)
        for line in (*carries, *gives, *covers):
            plan.add(line)
        return plan

    # ---- 0.8.64 (phase 2): removed duplicate copies -------------------------------------------
    def _plan_removed_copy(
        self,
        device: _Device,
        change: Mapping[str, Any],
        removed: tuple[str, str],
        plan: _Plan,
        scans: dict[str, str],
        parents: dict[str, Line],
        carries: list[Line],
        cache: dict[str, Any],
    ) -> None:
        """A removed copy's history goes to the kept copy's song; its old song stays (see the
        module). Several removed copies of one kept copy chain: each line starts from what the
        one before leaves (0.8.64, T1018)."""

        view, client = device.view, device.client
        local = str(change["path"])
        server, separator = removed
        if device.shared_with is not None:
            plan.add(
                {
                    "action": "report",
                    "file": local,
                    "reason": "shared",
                    "through": device.shared_with.label,
                }
            )
            return
        if self.file_exists(local):
            plan.add({"action": "report", "file": local, "reason": "copy_back"})
            return
        if not change.get("carry"):
            plan.add({"action": "report", "file": local, "reason": "copy_carry_off"})
            return
        operation = str(change.get("operation_id") or "")
        if self._same_song_removal(view.scope, operation, local, cache):
            plan.add(_same_song_line(local, change))
            return
        if self._sent_carry(view.scope, operation, local, cache) is not None:
            plan.add({"action": "report", "file": local, "reason": "carried_already"})
            return
        kept_local = str(change["kept_path"])
        mapping = _mapping_for(kept_local, view.connection.mappings)
        kept_server = None if mapping is None else map_network_path(kept_local, (mapping,))
        if mapping is None or kept_server is None:
            plan.add(
                {"action": "report", "file": local, "kept": kept_local, "reason": "kept_unmapped"}
            )
            return
        kept_separator = separator_for(mapping)
        old_song = client.song_by_path(server, separator)
        source = song_history(old_song, view.rating_field)
        origin = "song"
        source_songid = None if old_song is None else old_song.songid
        journaled = change.get("source")
        if old_song is None and isinstance(journaled, Mapping):
            # A change back on the waiting list keeps the history its first preview journaled
            # (a scan of the kept copy's folder may have dropped the old song since).
            source, origin = dict(journaled), str(change.get("origin") or "song")
            journaled_id = change.get("source_songid")
            source_songid = journaled_id if isinstance(journaled_id, int) else None
        elif old_song is None:
            copied = self.history.lookup(view.scope, local, server)
            if copied is None:
                plan.add({"action": "report", "file": local, "reason": "no_history"})
                return
            source = {
                "rating": kodi_rating(copied.rating, view.rating_field),
                "plays": copied.plays,
                "last_played": last_played_text(copied.last_played),
            }
            origin = "copy"
            source_songid = _entry_songid(copied.entry_key)
        kept_song = client.song_by_path(kept_server, kept_separator)
        if kept_song is not None and is_same_song(kept_song, source_songid, source):
            # Kodi keeps one song for both copies (the same tags): its history stays on it.
            plan.add({**_same_song_line(local, change), "songid": kept_song.songid})
            return
        kept_folder = _server_folder(kept_server, kept_separator)
        rescanned = kept_song is None and kept_folder.casefold() == (
            _server_folder(server, separator).casefold()
        )
        if old_song is not None:
            plan.add(
                {
                    "action": "report",
                    "file": local,
                    # The scan that lists the kept copy drops the removed copy's song too.
                    "reason": "copy_song_scanned" if rescanned else "copy_song_stays",
                    "songid": old_song.songid,
                }
            )
        if _listener(source).empty:
            return
        projected_key = server_path_key(kept_server)
        prior = device.projected.get(projected_key)
        if kept_song is None:
            # Kodi lists the kept copy after a scan of its folder (the line before), or of the
            # folder above when Kodi skips that one (a line of its own).
            scans.setdefault(kept_folder, _parent(kept_local))
            _add_parent_scan(parents, view, kept_local, kept_server, kept_separator)
        kept = song_history(kept_song, view.rating_field) if prior is None else dict(prior)
        line: Line = {
            "action": "carry",
            "file": kept_local,
            "from_file": local,
            "server_path": kept_server,
            "from_server_path": server,
            "separator": kept_separator,
            "songid": None if kept_song is None else kept_song.songid,
            "source_songid": source_songid,
            "origin": origin,
            "field": view.rating_field,
            "source": source,
            "now": None if kept_song is None and prior is None else kept,
            "removed_copy": True,
            "operation_id": operation,
            "rating_policy": view.copy_rating_policy,
            "play_policy": view.copy_play_policy,
        }
        line["new"] = line_carry(kept, line, view.rating_field)
        device.projected[projected_key] = dict(line["new"])
        carries.append(line)

    def _plan_restored_copy(
        self,
        device: _Device,
        change: Mapping[str, Any],
        restored: tuple[str, str],
        gives: list[Line],
        parents: dict[str, Line],
        cache: dict[str, Any],
    ) -> None:
        """A copy Duplicates restored gives back the history its removal carried (see the
        module), after the scan of its folder (a line before)."""

        view, client = device.view, device.client
        if device.shared_with is not None:
            return  # its give-back goes through the first device
        local = str(change["path"])
        server, separator = restored
        carry = self._sent_carry(view.scope, str(change.get("removal_id") or ""), local, cache)
        if carry is None:
            return  # nothing was carried from it, or it was taken back already
        line = carry["line"]
        rating_field = str(line.get("field") or view.rating_field)
        kept_local = str(line["file"])
        kept_server, kept_separator = str(line["server_path"]), str(line["separator"])
        kept_song = client.song_by_path(kept_server, kept_separator)
        if kept_song is None:
            moved = client.song_by_path(server, separator)
            gives.append(
                {
                    "action": "report",
                    "file": kept_local,
                    "from_file": local,
                    # Kodi moved the kept copy's song to the restored copy's path meanwhile.
                    "reason": "same_song_restored"
                    if moved is not None and moved.songid == carry.get("songid")
                    else "kept_gone",
                }
            )
            return
        projected_key = server_path_key(kept_server)
        prior = device.projected.get(projected_key)
        now = history_values(
            song_history(kept_song, rating_field) if prior is None else prior, rating_field
        )
        # T1018s/t: this carry's own share comes off, while the kept song still holds its own
        # plays from before any carry and the shares of the other carries standing on it; a value
        # an earlier carry put there and that was taken back goes back to what it replaced.
        giving: set[tuple[str, int]] = cache.setdefault("giving_back", set())
        chain = _carry_chain(
            self._carry_records(view.scope, cache),
            projected_key,
            (str(carry["follow_up_id"]), int(carry["n"])),
            giving,
        )
        own = max(0, _count(carry["before"].get(PLAYS)) - chain.earlier_plays)
        new, kept_back = give_back_values(
            carry["before"],
            carry["after"],
            now,
            rating_field,
            others=own + chain.standing_plays,
            walk=chain.walk,
            standing=chain.standing,
            newer=chain.newer,
        )
        held = history_values(line["source"], rating_field)
        fresh = history_values(song_history(None, rating_field), rating_field)
        old_song = client.song_by_path(server, separator)
        old_now = (
            None
            if old_song is None
            else history_values(song_history(old_song, rating_field), rating_field)
        )
        put_back: dict[str, object] | None = None
        if old_now is None or (old_now == fresh and held != fresh):
            put_back = held  # Kodi no longer had its song: the new one gets its history
        elif old_now != held:
            for name, value in list(new.items()):
                if value != now[name] and old_now.get(name) != held.get(name):
                    new[name] = now[name]
                    kept_back.append(
                        {
                            "field": name,
                            "message": "The restored copy's Kodi song no longer holds its "
                            f"{_FIELD_WORDS.get(name, name)}, so the kept copy keeps it.",
                        }
                    )
        if put_back is not None:
            _add_parent_scan(parents, view, local, server, separator)
        # T1018w: with nothing to write on the kept song, the line still goes (and is journaled),
        # so the carry counts as taken back for a later give-back; it writes nothing.
        nothing = new == now and put_back is None
        gives.append(
            {
                "action": "give_back",
                "file": kept_local,
                "from_file": local,
                "server_path": kept_server,
                "separator": kept_separator,
                "old_server_path": server,
                "old_separator": separator,
                "songid": kept_song.songid,
                "field": rating_field,
                "carry": {"follow_up_id": carry["follow_up_id"], "n": carry["n"]},
                "now": now,
                "new": new,
                "old_values": put_back,
                # 0.8.64 (T1018): what the restored copy's song held at the preview (None: Kodi
                # didn't list it); the send reads it again and refuses when it changed.
                "old_now": old_now,
                "not_reversed": kept_back,
                "operation_id": change.get("operation_id"),
                **({"nothing_to_change": True} if nothing else {}),
            }
        )
        device.projected[projected_key] = history_from_values(new, rating_field)
        giving.add((str(carry["follow_up_id"]), int(carry["n"])))

    def _given_back(self, scope: str, cache: dict[str, Any]) -> frozenset[tuple[str, int]]:
        """The carries (follow-up, line) a restore's ``give_back`` took back, still standing,
        and (T1018u, ``cache["given_at"]``) when each give-back was sent."""

        if "given_back" not in cache:
            found: set[tuple[str, int]] = set()
            given_at: dict[tuple[str, int], int] = {}
            for entry in self.journal.recent(limit=_JOURNAL_LOOKBACK):
                if not _own_carries(entry, scope):
                    continue
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                if preview is None:
                    continue
                states = line_states(events)
                for line in _numbered(preview.details.get("lines")):
                    carry = line.get("carry")
                    if (
                        line.get("action") == "give_back"
                        and isinstance(carry, Mapping)
                        and isinstance(carry.get("n"), int)
                        and states.get(int(line["n"])) in _STANDING
                    ):
                        taken = (str(carry.get("follow_up_id")), int(carry["n"]))
                        found.add(taken)
                        # T1018u: when it was sent (the journal's sequence).
                        given_at[taken] = _sent_at(events, preview, int(line["n"]))
            cache["given_back"] = frozenset(found)
            cache["given_at"] = given_at
        return frozenset(cache["given_back"])

    def _sent_carry(
        self, scope: str, removal: str, local: str, cache: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The sent carry of the removal ``removal`` for the removed copy ``local`` that still
        stands (applied, or left by an Undo) and no give-back took back: its line and the kept
        song's values just before and after it."""

        if not removal:
            return None
        given = self._given_back(scope, cache)
        for entry in self.journal.recent(limit=_JOURNAL_LOOKBACK):
            if not _own_carries(entry, scope):
                continue
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            states = line_states(events)
            backups = line_backups(events)
            for line in _numbered(preview.details.get("lines")):
                number = int(line["n"])
                if (
                    line.get("action") != "carry"
                    or not line.get("removed_copy")
                    or line.get("from_file") != local
                    or line.get("operation_id") != removal
                    or states.get(number) not in _STANDING
                    or (entry.entry_id, number) in given
                ):
                    continue
                rating_field = str(line.get("field") or USER_RATING)
                applied = [
                    event.details
                    for event in events
                    if event.event_type == "ENTRY_APPLIED" and event.details.get("n") == number
                ]
                if applied and applied[-1].get("same_song"):
                    continue  # one song for both copies: nothing was carried
                after = applied[-1].get("after") if applied else None
                if number in backups:
                    before = dict(backups[number]["values"])
                elif isinstance(after, Mapping):
                    before = dict(after)  # the song had its history already: nothing moved
                else:
                    continue
                kept_songid = (
                    applied[-1].get("songid") if applied else backups.get(number, {}).get("songid")
                )
                return {
                    "follow_up_id": entry.entry_id,
                    "n": number,
                    "line": line,
                    "songid": kept_songid if isinstance(kept_songid, int) else None,
                    "before": before,
                    "after": dict(after)
                    if isinstance(after, Mapping)
                    else carry_values(before, line, rating_field),
                }
        return None

    def _carry_records(self, scope: str, cache: dict[str, Any]) -> list[dict[str, Any]]:
        """0.8.64 (T1018s/t): every removed-copy carry still applied (applied, or left by an
        Undo), given back or not: its follow-up and line, the kept song's file key, the plays it
        added, the kept song's values just before and after it, when it was sent (the journal's
        sequence) and whether a give-back took it back. Read once per preview."""

        if "carry_records" not in cache:
            given = self._given_back(scope, cache)
            records: list[dict[str, Any]] = []
            for entry in self.journal.recent(limit=_JOURNAL_LOOKBACK):
                if not _own_carries(entry, scope):
                    continue
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                if preview is None:
                    continue
                states = line_states(events)
                backups = line_backups(events)
                for line in _numbered(preview.details.get("lines")):
                    number = int(line["n"])
                    if (
                        line.get("action") != "carry"
                        or not line.get("removed_copy")
                        or states.get(number) not in _STANDING
                        or number not in backups
                    ):
                        continue
                    sent = [
                        event
                        for event in events
                        if event.event_index > preview.event_index
                        and event.details.get("n") == number
                        and event.event_type in {"ENTRY_BACKUP", "ENTRY_APPLIED"}
                    ]
                    applied = [
                        event.details for event in sent if event.event_type == "ENTRY_APPLIED"
                    ]
                    if applied and applied[-1].get("same_song"):
                        continue
                    before = dict(backups[number]["values"])
                    after = applied[-1].get("after") if applied else None
                    if not isinstance(after, Mapping):
                        after = carry_values(before, line, str(line.get("field") or USER_RATING))
                    records.append(
                        {
                            "id": (entry.entry_id, number),
                            "key": server_path_key(str(line.get("server_path") or "")),
                            "moved": max(0, _count(after.get(PLAYS)) - _count(before.get(PLAYS))),
                            "before": before,
                            "after": dict(after),
                            "sequence": max((event.sequence for event in sent), default=0),
                            "given": (entry.entry_id, number) in given,
                            "given_at": cache["given_at"].get((entry.entry_id, number)),
                        }
                    )
            cache["carry_records"] = records
        return list(cache["carry_records"])

    def _newest_carry_first(
        self,
        scope: str,
        restored: Sequence[tuple[Mapping[str, Any], tuple[str, str]]],
        cache: dict[str, Any],
    ) -> list[tuple[Mapping[str, Any], tuple[str, str]]]:
        """0.8.64 (T1018t): restored copies ordered by when their carry went, newest first."""

        sequences = {
            record["id"]: record["sequence"] for record in self._carry_records(scope, cache)
        }

        def newest(item: tuple[Mapping[str, Any], tuple[str, str]]) -> int:
            change = item[0]
            carry = self._sent_carry(
                scope, str(change.get("removal_id") or ""), str(change["path"]), cache
            )
            if carry is None:
                return 0
            return -int(sequences.get((str(carry["follow_up_id"]), int(carry["n"])), 0))

        return sorted(restored, key=newest)

    def _same_song_removal(
        self, scope: str, removal: str, local: str, cache: dict[str, Any]
    ) -> bool:
        """Whether the removal ``removal`` of ``local`` found one Kodi song for the removed and
        the kept copy: a ``same_song`` line in its preview, or its carry sent as one."""

        if not removal:
            return False
        found: dict[tuple[str, str], bool] = cache.setdefault("same_song", {})
        key = (removal, local)
        if key in found:
            return found[key]
        found[key] = False
        for entry in self.journal.recent(limit=_JOURNAL_LOOKBACK):
            if not _own_carries(entry, scope):
                continue
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            same = {
                int(event.details["n"])
                for event in events
                if event.event_type == "ENTRY_APPLIED"
                and isinstance(event.details.get("n"), int)
                and event.event_index > preview.event_index
                and event.details.get("same_song")
            }
            for line in _numbered(preview.details.get("lines")):
                if (
                    line.get("operation_id") == removal
                    and line.get("from_file") == local
                    and (line.get("reason") == "same_song" or int(line["n"]) in same)
                ):
                    found[key] = True
                    return True
        return False

    def _tags_match_kept(self, scope: str, removal: str, local: str, cache: dict[str, Any]) -> bool:
        """0.8.64: whether a restored copy's tags (album, disc, track, title, as BeatNeat
        reads them) match its kept copy's: Kodi would keep one song for both, and a scan of the
        restored copy's folder would move it there and clear its history."""

        mine = self._tags(local)
        if mine is None:
            return False
        kept: set[str] = set()
        carry = self._sent_carry(scope, removal, local, cache)
        if carry is not None:
            kept.add(str(carry["line"]["file"]))
        removed = self._removal(removal, local) if removal else None
        if removed is not None:
            kept.update(
                str(removed[name])
                for name in ("kept_path", "playlist_target")
                if isinstance(removed.get(name), str) and removed.get(name)
            )
        return any(self._tags(path) == mine for path in kept if path != local)

    def _wait_again(self, entry: JournalEntry, line: Mapping[str, Any], waiting: list[str]) -> bool:
        """0.8.64 (phase 2): put the removed copy behind ``line`` back on the waiting list, as a
        new follow-up with the same change and the history this preview journaled (the old song
        may be gone by then), so the next preview plans it again once Kodi lists the kept copy.
        Once per change and send."""

        changes = [
            {
                **change,
                "source": dict(line["source"]),
                "origin": line.get("origin"),
                "source_songid": line.get("source_songid"),
            }
            for change in entry.started.get("changes") or ()
            if change.get("kind") == "removed_copy" and change.get("path") == line.get("from_file")
        ]
        fresh = [change for change in changes if str(change.get("path")) not in waiting]
        if not fresh:
            return bool(changes)
        waiting.extend(str(change.get("path")) for change in fresh)
        count = len(fresh)
        self.journal.start(
            entry.scope,
            f"{LABEL}: {count:,} {'change' if count == 1 else 'changes'} waiting for Kodi to list "
            "the kept copy.",
            {
                "server": SERVER,
                "device": entry.started.get("device"),
                "receipts": list(entry.started.get("receipts") or ()),
                "changes": fresh,
                "waits_since": {"follow_up_id": entry.entry_id, "n": int(line["n"])},
            },
        )
        return True

    @staticmethod
    def cover_line(
        client: KodiClient,
        covers: list[Line],
        seen: set[str],
        local: str,
        urls: Sequence[str],
    ) -> None:
        for url in urls:
            if url in seen:
                continue
            seen.add(url)
            textures = client.textures(url)
            if textures:
                covers.append(
                    {
                        "action": "cover",
                        "file": local,
                        "url": url,
                        "textures": [
                            {"textureid": item.textureid, "cachedurl": item.cachedurl}
                            for item in textures
                        ],
                    }
                )

    # ---- 3. send ------------------------------------------------------------------------------
    def entries_for(self, confirmation_id: str) -> list[tuple[KodiSettings, JournalEntry]]:
        found = []
        for view in self.enabled_devices():
            for entry in self._open(view.scope):
                preview = latest_preview(self.journal.events(entry.entry_id))
                if (
                    preview is not None
                    and preview.details.get("confirmation_id") == confirmation_id
                ):
                    found.append((view, entry))
        return found

    def has_confirmation(self, confirmation_id: str) -> bool:
        return bool(self.entries_for(confirmation_id))

    def _unlocked_send(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        automatic: bool = False,
        continuing: bool = False,
    ) -> dict[str, Any]:
        entries = self.entries_for(confirmation_id)
        if not entries:
            raise FollowUpRefused("Preview the Kodi changes again: that preview is not current.")
        return self._run(
            entries,
            is_cancelled=is_cancelled,
            progress=progress,
            automatic=automatic,
            continuing=continuing,
        )

    def _unlocked_continue_stopped(
        self,
        follow_up_ids: Sequence[str] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        automatic: bool = False,
    ) -> dict[str, Any]:
        confirmations: set[str] = set()
        for view in self.enabled_devices():
            for entry in self._open(view.scope):
                if entry.state not in RESUMABLE or (
                    follow_up_ids is not None and entry.entry_id not in follow_up_ids
                ):
                    continue
                preview = latest_preview(self.journal.events(entry.entry_id))
                if preview is not None and isinstance(preview.details.get("confirmation_id"), str):
                    confirmations.add(preview.details["confirmation_id"])
        if not confirmations:
            return {"status": "no_changes", "follow_ups": []}
        entries = [item for value in sorted(confirmations) for item in self.entries_for(value)]
        return self._run(
            entries,
            is_cancelled=is_cancelled,
            progress=progress,
            automatic=automatic,
            continuing=True,
        )

    def _run(
        self,
        entries: Sequence[tuple[KodiSettings, JournalEntry]],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
        automatic: bool,
        continuing: bool,
    ) -> dict[str, Any]:
        plans: list[tuple[KodiSettings, JournalEntry, Sequence[JournalEvent], list[Line]]] = []
        total = 0
        self._parents_scanned, self._parents_left = set(), {}
        for view, entry in entries:
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            expires = preview.details.get("expires_at")
            if (
                not continuing
                and entry.state == "PREVIEWED"
                and isinstance(expires, str)
                and datetime.fromisoformat(expires) < self._clock()
            ):
                raise FollowUpRefused("That Kodi preview expired. Preview the changes again.")
            lines = [
                line for line in preview.details.get("lines") or () if line["action"] != "report"
            ]
            plans.append((view, entry, events, lines))
            total += len(lines)
        if progress is not None and plans and plans[0][1].started.get("kind") == "album_cover_scan":
            progress(0, total, "Waiting for Kodi to scan the folders")
        connected: dict[str, tuple[KodiClient, KodiSupport]] = {}
        for view, _entry, entry_events, lines in plans:
            try:
                if view.scope not in connected:
                    connected[view.scope] = self.connect(view)
                client, support = connected[view.scope]
                if automatic and lines and not support.automatic_changes:
                    return {"status": "on_request", "reason": "build_not_verified"}
                if not support.changes and lines:
                    return {
                        "server": SERVER,
                        "status": "waiting",
                        "reason": "version_not_tested"
                        if support.state == "untested"
                        else "too_old",
                        "version": support.document(),
                        "follow_ups": [],
                    }
                refusal = self._sources_changed(view, client, entry_events, lines)
            except MediaServerRequestError as error:
                return {
                    "server": SERVER,
                    "status": "waiting",
                    "reason": _reason(error),
                    "follow_ups": [],
                }
            if refusal is not None:
                return {
                    "server": SERVER,
                    "status": "refused",
                    "reason": "changed",
                    "message": refusal,
                    "follow_ups": [],
                }
        done = 0
        results = []
        stopped = False
        for view, entry, entry_events, lines in plans:
            client, support = connected[view.scope]
            outcome = self._run_one(
                view,
                client,
                support,
                entry,
                entry_events,
                lines,
                is_cancelled=is_cancelled,
                progress=_offset_progress(progress, done, total),
            )
            done += outcome["done_count"]
            results.append(outcome)
            if outcome["status"] == "stopped":
                stopped = True
                break
        statuses = {item["status"] for item in results}
        status = "stopped" if stopped else "completed" if statuses <= {"completed"} else "partial"
        return {
            "server": SERVER,
            "status": status,
            "follow_ups": results,
            "done_count": done,
            "line_count": total,
            "undo": {
                "operation": UNDO_OPERATION,
                "follow_up_ids": [item["follow_up_id"] for item in results],
            },
        }

    def _sources_changed(
        self,
        view: KodiSettings,
        client: KodiClient,
        events: Sequence[JournalEvent],
        lines: Sequence[Line],
    ) -> str | None:
        """The verified source: each old song still in Kodi is read again before anything is
        sent; a history that changed since the preview asks for a fresh preview."""

        states = line_states(events)
        for line in lines:
            if line["action"] != "carry" or states.get(int(line["n"])) in FINISHED_STEPS:
                continue
            if any(states.get(int(other["n"])) for other in lines):
                continue  # a batch already under way: its scans may have dropped the old song
            songid = line.get("source_songid")
            if not isinstance(songid, int):
                continue
            current = client.song(songid)
            if current is None or current.file != line.get("from_server_path"):
                continue  # gone already: the preview's journaled history is the source
            if song_history(current, view.rating_field) != line["source"]:
                return (
                    f"{view.possessive} ratings or plays for {line['from_file']} changed since the "
                    "preview. Preview the changes again."
                )
        return None

    def _run_one(
        self,
        view: KodiSettings,
        client: KodiClient,
        support: KodiSupport,
        entry: JournalEntry,
        events: Sequence[JournalEvent],
        lines: Sequence[Line],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, str], None] | None,
    ) -> dict[str, Any]:
        scope = view.scope
        follow_up = entry.entry_id
        state = line_states(events)
        journaled = line_backups(events)
        counts = {"applied": 0, "refused": 0, "failed": 0}
        done = 0
        waits: list[str] = []
        for line in lines:
            number = int(line["n"])
            previous = state.get(number, "")
            if previous in FINISHED_STEPS:
                counts[previous.removeprefix("ENTRY_").lower()] += 1
                done += 1
                continue
            if is_cancelled is not None and is_cancelled():
                self.journal.append(
                    follow_up,
                    scope,
                    "STOPPED",
                    f"Paused before the next {view.label} line. Continue picks up here.",
                    {"at": number, "reason": "paused"},
                )
                return _outcome(follow_up, "stopped", counts, done)

            def backup(
                values: Mapping[str, object],
                song: KodiSong,
                old: Mapping[str, Any] | None = None,
                number: int = number,
            ) -> None:
                # The verified backup: the exact song (its id and file) and its values, journaled
                # and read back before the change is sent; a give-back's second song too.
                if number in journaled:
                    return
                details: dict[str, Any] = {
                    "n": number,
                    "songid": song.songid,
                    "file": song.file,
                    "values": dict(values),
                }
                if old is not None:
                    details["old"] = dict(old)
                stored = self.journal.append(
                    follow_up, scope, "ENTRY_BACKUP", "Read just before the change.", details
                )
                journaled[number] = stored.details
                state[number] = "ENTRY_BACKUP"

            def scanning(position: int = done) -> None:
                if progress is not None:
                    progress(position, "Kodi is scanning a folder")

            try:
                result, details = self._send_line(
                    view,
                    client,
                    support,
                    line,
                    backup,
                    is_cancelled=is_cancelled,
                    interrupted=journaled.get(number),
                    scanning=scanning if entry.started.get("kind") == "album_cover_scan" else None,
                )
            except KodiWaiting as waiting:
                self.journal.append(
                    follow_up,
                    scope,
                    "STOPPED",
                    str(waiting),
                    {"at": number, "reason": waiting.reason},
                )
                return _outcome(follow_up, "stopped", counts, done)
            except MediaServerRequestError as error:
                if isinstance(error, KodiError) and not error.reason and error.status != 401:
                    result, details = "failed", {"message": str(error)}
                else:
                    self.journal.append(
                        follow_up,
                        scope,
                        "STOPPED",
                        f"{view.label} stopped answering. Continue picks up at this line.",
                        {"at": number, "reason": _reason(error)},
                    )
                    return _outcome(follow_up, "stopped", counts, done)
            event = {"applied": "ENTRY_APPLIED", "refused": "ENTRY_REFUSED"}.get(
                result, "ENTRY_FAILED"
            )
            # 0.8.64 (phase 2): Kodi doesn't list the kept copy yet: the removed copy goes back
            # on the waiting list (journaled, so it survives a restart) and goes once it does.
            if (
                result == "refused"
                and details.get("reason") == "not_listed"
                and line.get("removed_copy")
                and self._wait_again(entry, line, waits)
            ):
                details["message"] = (
                    f"{view.label} doesn't list the kept copy yet. Its history waits and goes "
                    "once Kodi lists it."
                )
                details["reason"] = "waiting"
            message = str(details.pop("message", event))
            self.journal.append(follow_up, scope, event, message, {**details, "n": number})
            state[number] = event
            counts[result if result in counts else "failed"] += 1
            done += 1
            if progress is not None:
                progress(done, "Updating Kodi")
        self.journal.append(
            follow_up,
            scope,
            "COMPLETED",
            f"{view.label}: {counts['applied']:,} done, {counts['refused']:,} refused, "
            f"{counts['failed']:,} failed.",
            counts,
        )
        status = "completed" if not counts["refused"] and not counts["failed"] else "partial"
        return _outcome(follow_up, status, counts, done)

    # ---- waiting for Kodi's scans -------------------------------------------------------------
    def wait_until_idle(
        self, client: KodiClient, seconds: float, is_cancelled: Callable[[], bool] | None
    ) -> None:
        deadline = self._monotonic() + seconds
        while client.is_scanning():
            if is_cancelled is not None and is_cancelled():
                raise KodiWaiting(
                    "Paused while Kodi was scanning. Continue picks up here.", "paused"
                )
            if self._monotonic() >= deadline:
                raise KodiWaiting(
                    "Kodi is still busy with a scan of its own. Continue tries again.", "busy"
                )
            self._sleep(self.timing.poll)

    def scan_and_wait(
        self,
        client: KodiClient,
        support: KodiSupport,
        folder: str,
        is_cancelled: Callable[[], bool] | None,
        scanning: Callable[[], None] | None = None,
    ) -> bool:
        """Scan one folder: wait until Kodi is idle (a scan request stops a running scan), ask,
        wait for the scan to start (a small folder may finish first) and to finish."""

        return self.run_and_wait(
            client, lambda: client.scan(folder, support), is_cancelled, scanning=scanning
        )

    def run_and_wait(
        self,
        client: KodiClient,
        request: Callable[[], None],
        is_cancelled: Callable[[], bool] | None,
        *,
        sent: Callable[[], None] | None = None,
        scanning: Callable[[], None] | None = None,
    ) -> bool:
        """Wait until Kodi is idle, send ``request`` (a scan or the Clean), call ``sent`` (to
        journal it) and wait for Kodi's library job to start (a small one may finish first) and
        to finish."""

        self.wait_until_idle(client, self.timing.idle, is_cancelled)
        request()
        if sent is not None:
            sent()
        return self.wait_for_job(client, is_cancelled, scanning)

    def wait_for_job(
        self,
        client: KodiClient,
        is_cancelled: Callable[[], bool] | None,
        scanning: Callable[[], None] | None = None,
    ) -> bool:
        """Only a transition from scanning to idle confirms a finish."""
        timing = self.timing
        started = self._monotonic() + timing.start
        while not client.is_scanning():
            if self._monotonic() >= started:
                return False
            self._sleep(timing.poll)
        if scanning is not None:
            scanning()
        self.wait_until_idle(client, timing.finish, is_cancelled)
        return True

    def _send_line(
        self,
        view: KodiSettings,
        client: KodiClient,
        support: KodiSupport,
        line: Line,
        backup: Callable[..., None],
        *,
        is_cancelled: Callable[[], bool] | None,
        interrupted: Mapping[str, Any] | None = None,
        scanning: Callable[[], None] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        action = line["action"]
        if action == "give_back":
            return self._send_give_back(
                view, client, support, line, backup, interrupted, is_cancelled=is_cancelled
            )
        if action == "scan":
            if not self._folder_still_mapped(view, line):
                return "refused", {
                    "message": "The folder mapping changed. Preview again.",
                    "reason": "changed",
                }
            if line.get("role") == "parent":
                return self._send_parent_scan(view, client, support, line, is_cancelled)
            finished = self.scan_and_wait(
                client, support, str(line["folder"]), is_cancelled, scanning
            )
            return "applied", {
                "message": f"{view.label} scanned the folder."
                if finished
                else f"{view.label} accepted the scan request. The finish was not confirmed.",
                "scan_finished": finished,
            }
        if action == "cover":
            removed = []
            for texture in client.textures(str(line["url"])):
                client.remove_texture(texture.textureid, support)
                removed.append(texture.textureid)
            if client.textures(str(line["url"])) and removed:
                return "failed", {"message": f"{view.label} kept its cached picture."}
            return "applied", {
                "message": f"Dropped the cached picture. {COVER_GUIDANCE}"
                if removed
                else f"Nothing was cached any more. {COVER_GUIDANCE}",
                "removed": removed,
            }
        return self._send_carry(
            view, client, support, line, backup, interrupted, is_cancelled=is_cancelled
        )

    def _find_new_song(
        self,
        client: KodiClient,
        line: Line,
        is_cancelled: Callable[[], bool] | None = None,
        *,
        old: bool = False,
    ) -> KodiSong | None:
        # The identity is the exact mapped file: a scan of its folder (the line before)
        # removes and adds the song again with a new id, and an old id can name another file.
        # ``old``: a give-back's restored copy (0.8.64).
        server_path = str(line["old_server_path" if old else "server_path"])
        separator = str(line["old_separator" if old else "separator"])
        deadline = self._monotonic() + self.timing.appear
        while True:
            found = client.song_by_path(server_path, separator)
            if found is not None or self._monotonic() >= deadline:
                return found
            if is_cancelled is not None and is_cancelled():
                return None
            self._sleep(self.timing.poll)

    @staticmethod
    def _folder_still_mapped(view: KodiSettings, line: Mapping[str, Any]) -> bool:
        """0.8.64 (T1018): a scan line's folder is still where the folder mapping puts its
        local folder (a mapping changed since the preview would scan another folder)."""

        local, folder = str(line.get("file") or ""), str(line.get("folder") or "")
        mapping = _mapping_for(local, view.connection.mappings)
        mapped = None if mapping is None else map_network_path(local, (mapping,))
        return (
            mapping is not None
            and mapped is not None
            and server_path_key(mapped) == server_path_key(folder)
        )

    def _send_parent_scan(
        self,
        view: KodiSettings,
        client: KodiClient,
        support: KodiSupport,
        line: Line,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64: the previewed scan of the folder above (``_add_parent_scan``). It goes only
        when Kodi still doesn't list a file it is for after the folder's own scan, at most once
        per send, and never when another folder in it holds a copy with the same tags as
        another file: Kodi's scan would move that song there and clear its history."""

        folder = str(line["folder"])
        key = server_path_key(folder)
        if key in self._parents_scanned:
            return "applied", {
                "message": f"A scan of that folder was already requested from {view.label}.",
                "scanned": False,
            }
        separator = str(line.get("separator") or "/")
        deadline = self._monotonic() + self.timing.appear
        unlisted = [
            file
            for file in line.get("files") or ()
            if self._listed_by(client, str(file), separator, deadline, is_cancelled) is None
        ]
        if not unlisted:
            return "applied", {
                "message": f"{view.label} lists the files; the folder above wasn't scanned.",
                "scanned": False,
            }
        parent_local = str(line["file"])
        if any(
            self._duplicates_near(parent_local, str(near)) for near in line.get("folders") or ()
        ):
            self._parents_left[key] = "duplicates_near"
            return "applied", {
                "message": "The folder above wasn't scanned." + DUPLICATES_NEAR_MESSAGE,
                "scanned": False,
                "reason": "duplicates_near",
            }
        self._parents_scanned.add(key)
        finished = self.scan_and_wait(client, support, folder, is_cancelled)
        return "applied", {
            "message": f"{view.label} scanned the folder above."
            if finished
            else f"{view.label} accepted the scan request for the folder above.",
            "scanned": finished,
        }

    def _listed_by(
        self,
        client: KodiClient,
        server_path: str,
        separator: str,
        deadline: float,
        is_cancelled: Callable[[], bool] | None,
    ) -> KodiSong | None:
        while True:
            found = client.song_by_path(server_path, separator)
            if found is not None or self._monotonic() >= deadline:
                return found
            if is_cancelled is not None and is_cancelled():
                return None
            self._sleep(self.timing.poll)

    def _skip_note(self, server_path: str, separator: str) -> str:
        """Why the send left the folder above ``server_path``'s folder alone, in words."""

        parent = _server_folder(_server_folder(server_path, separator), separator)
        left = self._parents_left.get(server_path_key(parent))
        return DUPLICATES_NEAR_MESSAGE if left == "duplicates_near" else ""

    def _send_carry(
        self,
        view: KodiSettings,
        client: KodiClient,
        support: KodiSupport,
        line: Line,
        backup: Callable[..., None],
        interrupted: Mapping[str, Any] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        rating_field = str(line.get("field") or view.rating_field)
        if map_network_path(str(line["file"]), view.connection.mappings) != line["server_path"]:
            return "refused", {
                "message": "The folder mapping changed. Preview again.",
                "reason": "changed",
            }
        song = self._find_new_song(client, line, is_cancelled)
        what = "kept copy" if line.get("removed_copy") else "new file"
        if song is None:
            message = f"{view.label} did not list the {what} after its scan."
            message += self._skip_note(str(line["server_path"]), str(line["separator"]))
            return "refused", {
                "message": f"{message} Its history stays in the journal.",
                "reason": "not_listed",
            }
        one_song = song.songid == line.get("source_songid")
        if interrupted is None and is_same_song(song, line.get("source_songid"), line["source"]):
            # 0.8.64: Kodi moved the source song itself here (one song for two files with the
            # same tags), still holding its history, so nothing is carried.
            return "applied", {
                "message": SAME_SONG_MESSAGE,
                "songid": song.songid,
                "same_song": True,
            }
        now = song_history(song, rating_field)
        if interrupted is not None:
            # A change cut off after its backup (a drop, a timeout or the process ending): the
            # request may or may not have reached Kodi. Compare the song with both the journaled
            # values and what the change intended, and never add the plays twice.
            journaled = dict(interrupted.get("values") or {})
            intended = (
                history_values(line["source"], rating_field)
                if one_song
                else carry_values(journaled, line, rating_field)
            )
            current = history_values(now, rating_field)
            field_name = USER_RATING if rating_field == USER_RATING else RATING
            if interrupted.get("file") not in {None, song.file}:
                return "refused", {
                    "message": "Another file holds that song now. Preview again.",
                    "reason": "changed",
                    "songid": song.songid,
                }
            core = (field_name, PLAYS)
            reached = any(intended.get(name) != journaled.get(name) for name in core) and all(
                current.get(name) == intended.get(name) for name in core
            )
            if current == intended or reached:
                return "applied", {
                    "message": "Kodi already had the change; nothing was sent again.",
                    "songid": song.songid,
                    "after": current,
                }
            if current != journaled:
                return "refused", {
                    "message": "The song changed since its backup. Preview again.",
                    "reason": "changed",
                    "songid": song.songid,
                }
        elif line.get("now") is not None and now != line["now"]:
            return "refused", {
                "message": "The song changed since the preview. Preview again.",
                "reason": "changed",
                "songid": song.songid,
            }
        elif one_song and not _listener(now).empty:
            # 0.8.64 (T1018): Kodi's one song holds a history that isn't the source's (rated or
            # played after Kodi's move cleared it): it keeps it.
            return "refused", {
                "message": f"{view.label}'s one song for both files has a history of its own now. "
                "It was left alone.",
                "reason": "changed",
                "songid": song.songid,
            }
        # 0.8.64: Kodi's move of its one song cleared it: it gets exactly its own history back.
        wanted = dict(line["source"]) if one_song else line_carry(now, line, rating_field)
        before = history_values(now, rating_field)
        after = history_values(wanted, rating_field)
        cleared = (
            {"same_song": True, "kodi_cleared": True, "note": KODI_CLEARED_MESSAGE}
            if one_song
            else {}
        )
        changed = {name: value for name, value in after.items() if before.get(name) != value}
        if not changed:
            return "applied", {
                "message": "The song already has its history.",
                "songid": song.songid,
                "after": after,
                **({"same_song": True} if one_song else {}),
            }
        backup(before, song)
        client.set_song(song.songid, changed, support)
        read = client.song(song.songid)
        if read is None or not same_song_path(read.file, song.file, str(line["separator"])):
            return "failed", {
                "message": f"{view.label} did not answer for the song after the change.",
                "songid": song.songid,
            }
        kept = history_values(song_history(read, rating_field), rating_field)
        missing = sorted(name for name in changed if kept.get(name) != changed[name])
        if missing and set(missing) <= {LAST_PLAYED}:
            return "applied", {
                "message": KODI_CLEARED_MESSAGE
                if one_song
                else "Rating and plays carried; Kodi kept its own last played time.",
                "songid": song.songid,
                "after": kept,
                "not_set": missing,
                **cleared,
            }
        if missing:
            return "failed", {
                "message": f"{view.label} did not keep the history.",
                "songid": song.songid,
                "after": kept,
                "not_set": missing,
                **cleared,
            }
        return "applied", {
            "message": KODI_CLEARED_MESSAGE if one_song else "Ratings and plays carried.",
            "songid": song.songid,
            "after": kept,
            **cleared,
        }

    def _send_give_back(
        self,
        view: KodiSettings,
        client: KodiClient,
        support: KodiSupport,
        line: Line,
        backup: Callable[..., None],
        interrupted: Mapping[str, Any] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64 (phase 2): the kept copy's song gives back what its removal's carry moved,
        and a restored copy's new song gets the history it had (see the module). T1018: both
        songs are read again first (the mapping too), and the restored copy's song is written
        and read back before anything leaves the kept copy's."""

        rating_field = str(line.get("field") or view.rating_field)
        separator = str(line["separator"])
        mappings = view.connection.mappings
        if (
            map_network_path(str(line["file"]), mappings) != line["server_path"]
            or map_network_path(str(line["from_file"]), mappings) != line["old_server_path"]
        ):
            return "refused", {
                "message": "The folder mapping changed. Preview again.",
                "reason": "changed",
            }
        kept = client.song_by_path(str(line["server_path"]), separator)
        if kept is None:
            moved = client.song_by_path(str(line["old_server_path"]), str(line["old_separator"]))
            if moved is not None and moved.songid == line.get("songid"):
                # The scan before moved Kodi's one song for both copies to the restored copy.
                return "applied", {
                    "message": f"{view.label} keeps one song for the restored and the kept copy, "
                    "now at the restored copy; nothing is given back.",
                    "songid": moved.songid,
                    "same_song": True,
                }
            return "refused", {
                "message": f"{view.label} no longer lists the kept copy. Preview again.",
                "reason": "kept_gone",
            }
        now = history_values(song_history(kept, rating_field), rating_field)
        wanted = dict(line["new"])
        target = line.get("old_values")
        seen = line.get("old_now")
        # The restored copy's song is always read again (T1018, M7): when the preview saw it
        # holding its history, it must hold exactly that still.
        old = self._find_new_song(client, line, is_cancelled, old=True)
        if old is None:
            if not isinstance(target, Mapping):
                return "refused", {
                    "message": f"{view.label} no longer lists the restored copy's song. Preview "
                    "again.",
                    "reason": "changed",
                }
            return "refused", {
                "message": f"{view.label} did not list the restored copy after its scan."
                + self._skip_note(str(line["old_server_path"]), str(line["old_separator"]))
                + " Preview again.",
                "reason": "not_listed",
            }
        old_now = history_values(song_history(old, rating_field), rating_field)
        fresh = history_values(song_history(None, rating_field), rating_field)
        if interrupted is not None:
            # Cut off after the backup: done when both songs hold what the line intended.
            if now == wanted and (not isinstance(target, Mapping) or old_now == dict(target)):
                return "applied", {
                    "message": "Kodi already had the change; nothing was sent again.",
                    "songid": kept.songid,
                    "after": now,
                    "old_after": old_now,
                }
            if now not in (dict(interrupted.get("values") or {}), wanted):
                return "refused", {
                    "message": "The kept copy changed since its backup. Preview again.",
                    "reason": "changed",
                    "songid": kept.songid,
                }
        elif now != line["now"]:
            return "refused", {
                "message": "The kept copy's history changed since the preview. Preview again.",
                "reason": "changed",
                "songid": kept.songid,
            }
        if isinstance(target, Mapping):
            if old_now not in (fresh, dict(target)):
                return "refused", {
                    "message": "The restored copy's Kodi song has a history of its own now. "
                    "Preview again.",
                    "reason": "changed",
                    "songid": kept.songid,
                }
        elif isinstance(seen, Mapping) and old_now != dict(seen) and interrupted is None:
            return "refused", {
                "message": "The restored copy's Kodi song changed since the preview. Preview "
                "again.",
                "reason": "changed",
                "songid": kept.songid,
            }
        backup(now, kept, {"songid": old.songid, "file": old.file, "values": old_now})
        old_after = old_now
        if isinstance(target, Mapping):
            give = _give_to_restored(old_now, target)
            if give:
                client.set_song(old.songid, give, support)
            old_read = client.song_by_path(str(line["old_server_path"]), str(line["old_separator"]))
            if old_read is None:
                return "failed", {
                    "message": f"{view.label} did not answer for the restored copy's song after "
                    "the change. The kept copy keeps the history.",
                    "songid": kept.songid,
                }
            old_after = history_values(song_history(old_read, rating_field), rating_field)
            not_kept = sorted(
                f"old {name}"
                for name, value in target.items()
                if value and old_after.get(name) != value
            )
            if not_kept:
                # Nothing has left the kept copy yet (T1018, L1): it keeps the history.
                return "failed", {
                    "message": f"{view.label} did not keep the history given to the restored "
                    "copy. The kept copy keeps it.",
                    "songid": kept.songid,
                    "old_after": old_after,
                    "not_set": not_kept,
                }
        changed = {name: value for name, value in wanted.items() if now.get(name) != value}
        if changed:
            client.set_song(kept.songid, changed, support)
        read = client.song_by_path(str(line["server_path"]), separator)
        after = (
            None if read is None else history_values(song_history(read, rating_field), rating_field)
        )
        if after is None:
            return "failed", {
                "message": f"{view.label} did not answer for the songs after the change.",
                "songid": kept.songid,
                "old_after": old_after,
            }
        missing = sorted(name for name, value in wanted.items() if after.get(name) != value)
        if missing:
            return "failed", {
                "message": f"{view.label} did not keep the history given back.",
                "songid": kept.songid,
                "after": after,
                "old_after": old_after,
                "not_set": missing,
            }
        return "applied", {
            # T1018x: a line with nothing to write only took its carry back.
            "message": "Nothing changed on the kept copy; the carry is taken back."
            if line.get("nothing_to_change")
            else "The kept copy gave back the carried history."
            + (
                " The restored copy's song has its history again."
                if isinstance(target, Mapping)
                else ""
            ),
            "songid": kept.songid,
            "after": after,
            "old_after": old_after,
        }

    # ---- automatic mode and the retry ---------------------------------------------------------
    def _unlocked_send_waiting_automatically(self) -> dict[str, Any]:
        settings = self._settings()
        if not kodi_enabled(settings) or settings.kodi_update_mode != "with_apply":
            return {"status": "on_request"}
        try:
            stopped = self._unlocked_continue_stopped(automatic=True)
            if stopped.get("status") in {"stopped", "on_request"}:
                return stopped
            preview = self._unlocked_preview()
        except FollowUpRefused as refusal:
            return {"status": "not_configured", "message": str(refusal)}
        except MediaServerRequestError as error:
            return {"status": "waiting", "reason": _reason(error)}
        confirmation = preview.get("confirmation_id")
        if not confirmation or not preview.get("sends", True):
            return {"status": preview["status"], "preview": preview}
        result = self._unlocked_send(confirmation, automatic=True)
        result["preview"] = {key: preview[key] for key in ("headline", "counts", "line_count")}
        return result

    # ---- 4. Undo -----------------------------------------------------------------------------
    def owns(self, follow_up_id: str) -> bool:
        events = self.journal.events(follow_up_id)
        return bool(events) and events[0].details.get("server") == SERVER

    def _unlocked_undo(self, follow_up_id: str) -> dict[str, Any]:
        entry = self.journal.entry(follow_up_id)
        if entry is None or entry.started.get("server") != SERVER:
            raise FollowUpRefused("BeatNeat could not find this Kodi change in Activity.")
        if entry.state not in UNDOABLE_HEADS:
            raise FollowUpRefused("Only a sent Kodi follow-up can be undone.")
        if entry.started.get("kind") in OWN_KINDS:
            raise FollowUpRefused(
                "Kodi's Clean, cover refresh and folder scan have no Undo. Refresh cached "
                "covers for replacements. Scan folders to show new pictures."
            )
        view = self.by_scope(entry.scope)
        if view is None:
            raise FollowUpRefused("That follow-up belongs to a Kodi device no longer in Settings.")
        events = self.journal.events(follow_up_id)
        client, support = self.connect(view)
        if not support.changes:
            raise FollowUpRefused("This Kodi version gets no library changes, Undo included.")

        # 0.8.64 (bus 0141): the carries still standing, read once when the first removed-copy
        # carry line needs them, and the lines this Undo has undone so far.
        carries: list[dict[str, Any]] | None = None
        undone: set[tuple[str, int]] = set()

        def restore(
            line: Mapping[str, Any], backup: Mapping[str, Any], sent: Mapping[str, Any] | None
        ) -> tuple[bool, str] | tuple[bool, str, Mapping[str, Any]]:
            result = restore_line(line, backup, sent)
            if result[0] and line.get("action") == "carry":
                undone.add((entry.entry_id, int(line["n"])))
            return result

        def restore_line(
            line: Mapping[str, Any], backup: Mapping[str, Any], sent: Mapping[str, Any] | None
        ) -> tuple[bool, str] | tuple[bool, str, Mapping[str, Any]]:
            nonlocal carries
            file = line.get("server_path")
            local = line.get("file")
            saved_file = backup.get("file", file)
            separator = str(line["separator"])
            if (
                not isinstance(file, str)
                or not isinstance(local, str)
                or not isinstance(saved_file, str)
                or map_network_path(local, view.connection.mappings) != file
                or not same_song_path(saved_file, file, separator)
            ):
                return False, "The folder mapping or saved file changed. The song was left alone."
            before = backup["values"]
            rating_field = str(line.get("field") or view.rating_field)
            if line.get("action") == "give_back":
                return self._undo_give_back(client, support, line, backup, sent, rating_field)
            if sent is not None and sent.get("kodi_cleared"):
                # Kodi's one song had its own history put back after Kodi cleared it: undoing
                # that would only clear it again.
                return (
                    True,
                    "Kodi's one song keeps its own history: BeatNeat only put back what "
                    "Kodi's move cleared.",
                    {"unchanged": True},
                )
            if line.get("removed_copy") and not self._history_safe(client, line, rating_field):
                return False, (
                    f"{view.label} doesn't list the removed copy's song holding its history, so "
                    "its history stays on the kept copy until Duplicates restores the copy."
                )
            if line.get("removed_copy"):
                if carries is None:
                    carries = self._carry_records(view.scope, {})
                newer = _newer_carry_fields(carries, (entry.entry_id, int(line["n"])), undone)
                if newer:
                    words = " and ".join(_FIELD_WORDS.get(name, name) for name in newer)
                    return False, (
                        f"A newer removed copy's carry is still on the kept copy and set its "
                        f"{words}, so this carry stays until Duplicates restores the copy (undo "
                        "the newer one first)."
                    )
            after = carry_values(before, line, rating_field) if sent is None else sent.get("after")
            if not after:
                return False, "Kodi did not verify the change. The song was left alone."
            return self._undo_line(client, support, file, before, after, rating_field, separator)

        result = undo_follow_up(
            self.journal,
            entry,
            events,
            label=view.label,
            identity_field="songid",
            restore=restore,
            request_reason=_reason,
        )
        if result["status"] != "stopped":
            result["server"] = SERVER
        return result

    def _history_safe(self, client: KodiClient, line: Mapping[str, Any], rating_field: str) -> bool:
        """0.8.64 (phase 2): whether undoing a removed copy's carry keeps its history somewhere.
        T1018: only when Kodi lists the removed copy's song by its file, still holding what was
        carried (the file being back on disk isn't enough: Kodi may not have read it yet)."""

        source = line.get("from_server_path")
        if not isinstance(source, str):
            return False
        separator = "\\" if "\\" in source else "/"
        song = client.song_by_path(source, separator)
        return song is not None and _holds(song_history(song, rating_field), line["source"])

    def _undo_give_back(
        self,
        client: KodiClient,
        support: KodiSupport,
        line: Mapping[str, Any],
        backup: Mapping[str, Any],
        sent: Mapping[str, Any] | None,
        rating_field: str,
    ) -> tuple[bool, str]:
        """0.8.64 (phase 2): the kept copy's song gets the carried history again, and a restored
        copy's song that got its history back is reset. T1018: both songs are read first, and
        when either no longer holds what the give-back left (or its backup), both are left
        alone, so the plays are never on both. A give-back that failed after its backup is
        undone from what it meant to leave."""

        separator = str(line["separator"])
        old_separator = str(line["old_separator"])
        old_backup = backup.get("old")
        old = old_backup if isinstance(old_backup, Mapping) else None
        kept_after = sent.get("after") if sent is not None else None
        old_after = sent.get("old_after") if sent is not None else None
        if not kept_after:
            kept_after = dict(line.get("new") or {})
            target = line.get("old_values")
            if old is not None and isinstance(target, Mapping):
                old_after = {**old["values"], **_give_to_restored(old["values"], target)}
        kept_now = self._values_at(client, str(line["server_path"]), separator, rating_field)
        if kept_now is None or kept_now not in (dict(backup["values"]), dict(kept_after)):
            return (
                False,
                "The kept copy's history was changed in Kodi since. Both songs were left alone.",
            )
        old_now = None
        if old is not None and old_after:
            old_now = self._values_at(
                client, str(line["old_server_path"]), old_separator, rating_field
            )
            # T1018s: a restored song Kodi no longer lists (its file went again and a Clean
            # dropped it) holds nothing: the kept song gets the history back.
            if old_now is not None and old_now not in (dict(old["values"]), dict(old_after)):
                return False, (
                    "The restored copy's song has another history in Kodi now (played, rated "
                    "or changed since). Both songs were left alone."
                )
        ok, reason = self._undo_line(
            client,
            support,
            str(line["server_path"]),
            backup["values"],
            kept_after,
            rating_field,
            separator,
        )
        if not ok or old is None or not old_after or old_now is None:
            return ok, reason
        return self._undo_line(
            client,
            support,
            str(line["old_server_path"]),
            old["values"],
            old_after,
            rating_field,
            old_separator,
        )

    @staticmethod
    def _values_at(
        client: KodiClient, file: str, separator: str, rating_field: str
    ) -> dict[str, object] | None:
        song = client.song_by_path(file, separator)
        return (
            None if song is None else history_values(song_history(song, rating_field), rating_field)
        )

    @staticmethod
    def _undo_line(
        client: KodiClient,
        support: KodiSupport,
        file: str,
        backup: Mapping[str, object],
        after: Mapping[str, object],
        rating_field: str,
        separator: str,
    ) -> tuple[bool, str]:
        # The exact song: found by the mapped file it was changed for (a rescan gives it a new
        # id, and its old id can name another file), never by its history alone.
        current = client.song_by_path(file, separator)
        if current is None:
            return False, "The song is gone from Kodi."
        now = history_values(song_history(current, rating_field), rating_field)
        if now == backup:
            return True, ""
        if now != after:
            return False, "The song's history was changed in Kodi since. It was left alone."
        wanted = {name: value for name, value in backup.items() if now.get(name) != value}
        if not wanted:
            return True, ""
        client.set_song(current.songid, wanted, support)
        restored = client.song_by_path(file, separator)
        values = (
            {}
            if restored is None
            else history_values(song_history(restored, rating_field), rating_field)
        )
        missing = sorted(name for name, value in wanted.items() if values.get(name) != value)
        if missing == [LAST_PLAYED]:
            return False, "Rating and plays were restored; Kodi kept its newer last played time."
        return not missing, "Kodi did not take the old history back."

    # ---- the locked entry points --------------------------------------------------------------
    def preview(
        self, follow_up_ids: Sequence[str] | None = None, *, confirmation_id: str | None = None
    ) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_preview(follow_up_ids, confirmation_id=confirmation_id)

    def send(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        continuing: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_send(
                confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=continuing
            )

    def preview_album_scan(self, device: str, operation_ids: Sequence[str]) -> dict[str, Any]:
        from beatneat.application.kodi_album_scan import preview_saved_folders

        return preview_saved_folders(
            self._factory, self.journal, self._settings(), device, operation_ids, self._clock()
        )

    def scan_album_folders(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Send only the confirmed new-cover scans, under the same lock as the usual scans."""
        from beatneat.application.kodi_album_scan import confirmed_saved_folders

        with self._lock:
            entries = confirmed_saved_folders(
                self._factory, self.journal, self._settings(), confirmation_id, self._clock()
            )
            # The shared-library guard allows scans through the first device only.
            # Never redirect a confirmation to another device, even one sharing this library.
            device = entries[0][0]
            prior = int(entries[0][1].started["start"])
            devices = [
                item
                for item in self.enabled_devices()
                if item.configured and item.index <= device.index
            ]
            if device not in devices or any(view != device for view, _entry in entries):
                raise FollowUpRefused("The Kodi device changed. Preview the folders again.")
            if len(devices) > 1:
                shared = self.shared_library(devices)
                if device.scope not in shared:
                    return {
                        "status": "waiting",
                        "message": "Check that the earlier Kodi devices are online. Try again.",
                        "done_count": prior,
                    }
                if (first := shared[device.scope]) is not None:
                    return {
                        "status": "refused",
                        "message": (
                            f"{device.label} shares its library with {first.label}. "
                            f"Use Update library in Kodi on {first.label}."
                        ),
                        "done_count": prior,
                    }

            def report(done: int, total: int, text: str) -> None:
                if progress is not None:
                    progress(prior + done, prior + total, text)

            result = self._run(
                entries,
                is_cancelled=is_cancelled,
                progress=report,
                automatic=False,
                continuing=False,
            )
        # A resumed run skips completed journal batches. Keep their folders in both counts.
        result["done_count"] = prior + int(result.get("done_count") or 0)
        if "line_count" in result:
            result["line_count"] += prior
        result.pop("undo", None)  # The picture has its own Undo. A device scan has none.
        if result["status"] == "completed":
            # A completed operation means we sent the requests. Include previous batches
            # when resuming. A missing observation never proves that a scan finished.
            finished = sum(
                event.details.get("scan_finished") is True
                for entry in self.journal.confirmed_entries(confirmation_id)
                for event in self.journal.events(entry.entry_id)
                if event.event_type == "ENTRY_APPLIED"
            )
            result["scan_status"] = (
                "finished" if finished and finished == result["done_count"] else "requested"
            )
            result["message"] = (
                "Kodi finished scanning the folders."
                if result["scan_status"] == "finished"
                else "Kodi accepted the requests. BeatNeat could not confirm every scan finished."
            )
        if result["status"] == "waiting":
            result["message"] = (
                "Kodi could not scan these folders. Check the device connection and version. "
                "Your saved pictures stay in place."
            )
        return result

    def continue_stopped(
        self,
        follow_up_ids: Sequence[str] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_continue_stopped(
                follow_up_ids, is_cancelled=is_cancelled, progress=progress
            )

    def undo(self, follow_up_id: str) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_undo(follow_up_id)

    def send_waiting_automatically(self) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_send_waiting_automatically()

    def cancel(self, follow_up_id: str) -> None:
        with self._lock:
            entry = self.journal.entry(follow_up_id)
            if (
                entry is None
                or entry.started.get("server") != SERVER
                or self.by_scope(entry.scope) is None
            ):
                raise FollowUpRefused("That Kodi follow-up is not in this connection's journal.")
            self.journal.cancel_open(entry)


class KodiWaiting(Exception):
    """Kodi is busy or a Pause came while waiting: the batch stops and Continue picks up."""

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


def kodi_changes(
    changes: Sequence[MediaChange],
    moves: Sequence[MediaMove],
    mappings: Sequence[NetworkPathMapping],
    *,
    covers: bool = False,
) -> list[dict[str, Any]]:
    """The receipt's changes Kodi cares about: audio files under a mapped folder, and pictures
    in them (folder covers Kodi caches). ``covers``: the receipt wrote covers, so a rewritten
    file's cached cover is dropped too."""

    moved_from = {new: old for old, new in moves}
    moved_old = {old for old, _new in moves}
    items: list[dict[str, Any]] = []
    for path, kind in changes:
        suffix = _suffix(path)
        if suffix in IMAGE_SUFFIXES:
            if kind in {"created", "modified"} and map_network_path(path, mappings) is not None:
                items.append({"kind": "cover_image", "path": path})
            continue
        if suffix not in SUPPORTED_MEDIA_SUFFIXES:
            continue
        if kind == "created" and path in moved_from:
            old = moved_from[path]
            if map_network_path(path, mappings) or map_network_path(old, mappings):
                items.append({"kind": "move", "path": path, "from_path": old})
            continue
        if kind == "deleted" and path in moved_old:
            continue
        if map_network_path(path, mappings) is not None:
            item: dict[str, Any] = {"kind": kind, "path": path}
            if covers and kind == "modified":
                item["covers"] = True
            items.append(item)
    return items


def _offset_progress(
    progress: Progress | None, base: int, total: int
) -> Callable[[int, str], None] | None:
    if progress is None:
        return None

    def report(step: int, message: str) -> None:
        progress(base + step, total, message)

    return report


def history_from_values(values: Mapping[str, object], rating_field: str) -> dict[str, Any]:
    """A history from the fields sent to Kodi (the reverse of :func:`history_values`)."""

    name = USER_RATING if rating_field == USER_RATING else RATING
    rating = values.get(name)
    return {
        "rating": rating if isinstance(rating, int | float) and rating > 0 else None,
        "plays": int(values.get(PLAYS) or 0),  # type: ignore[call-overload]
        "last_played": str(values.get(LAST_PLAYED) or ""),
    }


def carry_values(
    before: Mapping[str, object], line: Mapping[str, Any], rating_field: str
) -> dict[str, object]:
    return history_values(
        line_carry(history_from_values(before, rating_field), line, rating_field), rating_field
    )


def give_back_values(
    before: Mapping[str, object],
    after: Mapping[str, object],
    now: Mapping[str, object],
    rating_field: str,
    *,
    others: int = 0,
    walk: Callable[[str, object], object] | None = None,
    standing: Sequence[Mapping[str, object]] = (),
    newer: Sequence[tuple[Mapping[str, object], Mapping[str, object]]] = (),
) -> tuple[dict[str, object], list[dict[str, str]]]:
    """0.8.64 (phase 2): what the kept song holds after giving back exactly what a carry moved
    (its values ``before`` and ``after`` the carry, and ``now``), and why a field it can't
    reverse stays. Kodi 22 can't clear a last-played time. T1018s/t: the plays that come off are
    the carry's own share, while the song still holds it and ``others`` (its own plays from
    before any carry, and the shares of the other carries standing on it); a value it goes back
    to that an earlier carry in its chain put there, taken back since, goes back to what that
    carry replaced (``walk``, ``_carry_chain``); and a value another carry standing on it gave
    (``standing``: after) stays, said so, as does one a newer carry still standing on it moved
    (``newer``: before and after; T1018v)."""

    rating = USER_RATING if rating_field == USER_RATING else RATING
    new = dict(now)
    kept: list[dict[str, str]] = []
    for name in (rating, PLAYS, LAST_PLAYED):
        was, carried, has = before.get(name), after.get(name), now.get(name)
        if name == PLAYS:
            moved = _count(carried) - _count(was)
            if moved <= 0:
                continue
            if _count(has) < moved + others:
                kept.append(
                    {
                        "field": name,
                        "message": "The kept copy has fewer plays than the carry left it, so "
                        "the carried plays stay.",
                    }
                )
            else:
                new[name] = _count(has) - moved
            continue
        if carried == was:
            continue  # the carry didn't move it
        movers = [after for before, after in newer if before.get(name) != after.get(name)]
        if movers:
            kept.append(
                {
                    "field": name,
                    "message": f"A newer removed copy's carry still on the kept copy set its "
                    f"{_FIELD_WORDS[name]}, so it stays."
                    if any(after.get(name) == has for after in movers)
                    else f"The kept copy's {_FIELD_WORDS[name]} changed since the carry, so it "
                    "stays.",
                }
            )
            continue
        if walk is not None:
            walked = walk(name, was)
            was = was if walked is None else walked
        if has == carried:
            if name == LAST_PLAYED and not was:
                kept.append(
                    {
                        "field": name,
                        "message": "Kodi can't clear a last-played time, so the kept copy "
                        "keeps the carried one.",
                    }
                )
            else:
                new[name] = was
        elif any(after.get(name) == has for after in standing):
            kept.append(
                {
                    "field": name,
                    "message": f"Another removed copy's carry still on the kept copy gave its "
                    f"{_FIELD_WORDS[name]}, so it stays.",
                }
            )
        elif name == LAST_PLAYED and (last_played_seconds(str(has or "")) or 0) > (
            last_played_seconds(str(carried or "")) or 0
        ):
            kept.append(
                {
                    "field": name,
                    "message": "The kept copy was played since the carry, so its last played "
                    "time stays.",
                }
            )
        else:
            kept.append(
                {
                    "field": name,
                    "message": f"The kept copy's {_FIELD_WORDS[name]} changed since the carry, so "
                    "it stays.",
                }
            )
    return new, kept


def _give_to_restored(
    old_now: Mapping[str, object], target: Mapping[str, object]
) -> dict[str, object]:
    """The fields a give-back sets on the restored copy's song: what it lacks of ``target``
    (Kodi 22 can't clear a last-played time, so an empty one is never sent)."""

    return {
        name: value
        for name, value in target.items()
        if old_now.get(name) != value and not (name == LAST_PLAYED and not value)
    }


def _holds(have: Mapping[str, Any], carried: Mapping[str, Any]) -> bool:
    """0.8.64 (T1018): whether a song's history ``have`` still holds the carried one: at least
    its plays, a rating when it had one (a rating set in Kodi since is its own), and a last
    played time no earlier."""

    held, wanted = _listener(have), _listener(carried)
    if held.plays < wanted.plays:
        return False
    if wanted.rating is not None and held.rating is None:
        return False
    return wanted.last_played is None or (held.last_played or 0) >= wanted.last_played


@dataclass(frozen=True, slots=True)
class CarryChain:
    """0.8.64 (T1018t/u): the other carries onto one kept copy, as one give-back sees them."""

    # Plays of the carries in this carry's chain (sent before it, still standing when it was
    # sent): its ``before`` holds them.
    earlier_plays: int
    standing_plays: int  # plays the carries still standing on the copy now added
    standing: tuple[Mapping[str, Any], ...]  # still standing now: after
    walk: Callable[[str, object], object]  # a value back along the chain (see _carry_chain)
    # Carries sent after this one and still standing: before, after (T1018v).
    newer: tuple[tuple[Mapping[str, Any], Mapping[str, Any]], ...] = ()


def _carry_chain(
    records: Sequence[Mapping[str, Any]],
    key: str,
    mine: tuple[str, int],
    giving: set[tuple[str, int]] | frozenset[tuple[str, int]],
) -> CarryChain:
    """The other carries onto the kept copy ``key`` as the give-back of carry ``mine`` sees
    them. A carry's chain is the carries onto the same copy sent before it (a smaller journal
    sequence) that were still standing when it was sent (not given back, or given back after).
    ``walk`` takes a value back along it one step at a time, newest predecessor first: while
    that predecessor is taken back (given back, or being given back in this preview) and left
    the value, the value becomes what it replaced, and the walk goes on from it; it stops at a
    predecessor still standing or one that left another value. Sequences go down at every step,
    so it always ends, and never reaches a later or unrelated carry (T1018u)."""

    same = [record for record in records if record["key"] == key]
    me = next((record for record in same if record["id"] == mine), None)

    def taken(record: Mapping[str, Any]) -> bool:
        return bool(record["given"]) or record["id"] in giving

    def chain_of(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        sequence = int(record["sequence"])
        return sorted(
            (
                other
                for other in same
                if other["id"] != record["id"]
                and int(other["sequence"]) < sequence
                and (other["given_at"] is None or int(other["given_at"]) > sequence)
            ),
            key=lambda other: int(other["sequence"]),
            reverse=True,
        )

    def walk(name: str, was: object) -> object:
        current = me
        while current is not None:
            chain = chain_of(current)
            if not chain:
                break
            newest = chain[0]
            # A carry that didn't read a field didn't change it: the walk passes through it with
            # the value unchanged (T1018v).
            if not taken(newest) or str(newest["after"].get(name, was)) != str(was):
                break
            was = newest["before"].get(name, was)
            current = newest
        return was

    others = [record for record in same if record["id"] != mine]
    sequence = int(me["sequence"]) if me is not None else None
    newer = tuple(
        (record["before"], record["after"])
        for record in others
        if sequence is not None and int(record["sequence"]) > sequence and not taken(record)
    )
    return CarryChain(
        earlier_plays=sum(int(record["moved"]) for record in (chain_of(me) if me else ())),
        standing_plays=sum(int(record["moved"]) for record in others if not taken(record)),
        standing=tuple(record["after"] for record in others if not taken(record)),
        walk=walk,
        newer=newer,
    )


def _newer_carry_fields(
    records: Sequence[Mapping[str, Any]],
    mine: tuple[str, int],
    undone: set[tuple[str, int]],
) -> list[str]:
    """0.8.64 (bus 0140, 0141): the fields carry ``mine`` moved that a newer carry onto the
    same kept copy, still standing (not given back, not undone: ``undone`` holds the lines this
    Undo has undone so far), moved too. ``records`` are read once per Undo."""

    me = next((record for record in records if record["id"] == mine), None)
    if me is None:
        return []
    newer = [
        record
        for record in records
        if record["key"] == me["key"]
        and int(record["sequence"]) > int(me["sequence"])
        and not record["given"]
        and record["id"] not in undone
    ]
    return [
        name
        for name in me["after"]
        if me["before"].get(name) != me["after"].get(name)
        and any(record["before"].get(name) != record["after"].get(name) for record in newer)
    ]


def _sent_at(events: Sequence[JournalEvent], preview: JournalEvent, number: int) -> int:
    """When a preview's line was sent: the journal sequence of its last backup or applied event."""

    return max(
        (
            event.sequence
            for event in events
            if event.event_index > preview.event_index
            and event.details.get("n") == number
            and event.event_type in {"ENTRY_BACKUP", "ENTRY_APPLIED"}
        ),
        default=0,
    )


def _own_carries(entry: JournalEntry, scope: str) -> bool:
    """0.8.64: whether a journal entry is one of this device's waiting-change follow-ups (its
    carries and give-backs), not a cancelled one, the Clean's or a cover refresh's."""

    return (
        entry.scope == scope
        and entry.state != "CANCELLED"
        and entry.started.get("kind") not in OWN_KINDS
    )


def _numbered(lines: object) -> list[Mapping[str, Any]]:
    """0.8.64: a preview's lines that carry a line number (the Clean's song lines have none)."""

    if not isinstance(lines, list | tuple):
        return []
    return [line for line in lines if isinstance(line, Mapping) and isinstance(line.get("n"), int)]


def _tag_identity(
    album: object, disc: object, track: object, title: object
) -> tuple[str, ...] | None:
    """The tags Kodi matches songs by (album, disc, track, title), when all are known."""

    if not isinstance(album, str) or not album.strip() or not isinstance(title, str):
        return None
    if not title.strip() or not isinstance(track, int):
        return None
    disc_number = disc if isinstance(disc, int) and disc > 0 else 1
    return (album.strip().casefold(), str(disc_number), str(track), title.strip().casefold())


def inventory_tags(factory: sessionmaker[Session], local: str) -> tuple[str, ...] | None:
    """0.8.64: a file's album, disc, track and title as BeatNeat's inventory reads them."""

    from sqlalchemy import text

    with factory() as session:
        row = session.execute(
            text(
                "SELECT album, disc_number, track_number, title FROM inventory_records "
                "WHERE normalized_path = :key"
            ),
            {"key": normalize_path(Path(local))},
        ).first()
    return None if row is None else _tag_identity(*row)


def inventory_duplicates_near(factory: sessionmaker[Session], parent: str, folder: str) -> bool:
    """0.8.64: whether a file BeatNeat knows inside ``parent`` but outside ``folder`` has
    the same album, disc, track and title as another file it knows: Kodi's scan of ``parent``
    would move that song to it and clear its history. More files there than one read checks
    count as such a copy (T1018: the guard never passes on what it didn't read)."""

    from sqlalchemy import bindparam, text

    inside = normalize_path(Path(parent)).rstrip("\\/") + os.sep
    target = normalize_path(Path(folder)).rstrip("\\/") + os.sep
    with factory() as session:
        near = session.execute(
            text(
                "SELECT normalized_path, album, disc_number, track_number, title "
                "FROM inventory_records WHERE status != 'unavailable' "
                "AND substr(normalized_path, 1, :n) = :inside "
                "AND substr(normalized_path, 1, :m) != :target LIMIT :rows"
            ),
            {
                "n": len(inside),
                "inside": inside,
                "m": len(target),
                "target": target,
                "rows": NEAR_ROWS + 1,
            },
        ).all()
        if len(near) > NEAR_ROWS:
            return True
        wanted = {
            identity: str(row[0])
            for row in near
            if (identity := _tag_identity(row[1], row[2], row[3], row[4])) is not None
        }
        if not wanted:
            return False
        tracks = sorted({int(identity[2]) for identity in wanted})
        query = text(
            "SELECT normalized_path, album, disc_number, track_number, title "
            "FROM inventory_records WHERE status != 'unavailable' "
            "AND track_number IN :tracks"
        ).bindparams(bindparam("tracks", expanding=True))
        for start in range(0, len(tracks), 500):
            rows = session.execute(query, {"tracks": tracks[start : start + 500]})
            for row in rows:
                identity = _tag_identity(row[1], row[2], row[3], row[4])
                if identity in wanted and wanted[identity] != str(row[0]):
                    return True
    return False


def _entry_songid(entry_key: str) -> int | None:
    """The Kodi song id a daily copy's entry names (its ``entry_key``)."""

    return int(entry_key) if entry_key.isdigit() else None


def is_same_song(song: KodiSong | None, songid: object, source: Mapping[str, Any]) -> bool:
    """0.8.64: whether ``song`` is the source song itself, which Kodi moved here (one song for two
    files with the same tags): the same id, still holding at least the source's plays. A new song
    that happens to get a deleted song's id holds no history, so it is never taken for it."""

    if song is None or not isinstance(songid, int) or song.songid != songid:
        return False
    holds = bool(song.plays or song.userrating or song.rating or song.last_played)
    return holds and song.plays >= int(source.get("plays") or 0)


def _same_song_line(local: str, change: Mapping[str, Any]) -> Line:
    """0.8.64: a removed copy that shares the kept copy's one Kodi song."""

    return {
        "action": "report",
        "file": local,
        "from_file": local,
        "reason": "same_song",
        "removed_copy": True,
        "operation_id": change.get("operation_id"),
        "kept": change.get("kept_path"),
    }


def _count(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        return max(0, int(value))
    return 0


def _outcome(follow_up: str, status: str, counts: Mapping[str, int], done: int) -> dict[str, Any]:
    return {"follow_up_id": follow_up, "status": status, **counts, "done_count": done}


def _reason(error: Exception) -> str:
    reason = getattr(error, "reason", "") or ""
    if reason in {"unreachable", "slow"}:
        return "not_answering"
    if getattr(error, "status", None) == 401:
        return "credential_rejected"
    return reason or "failed"


__all__ = [
    "LABEL",
    "SERVER",
    "UNDO_OPERATION",
    "KodiFollowUp",
    "KodiSettings",
    "KodiWaiting",
    "ScanTiming",
    "carry_history",
    "give_back_values",
    "history_from_values",
    "is_same_song",
    "kodi_changes",
    "kodi_devices",
    "kodi_enabled",
    "kodi_rating",
    "kodi_requester",
    "line_carry",
    "song_history",
    "stars_label",
    "summarize",
]
