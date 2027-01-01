"""Keep JRiver Media Center up to date with BeatNeat's moves (0.8.63, phase 1).

After a verified write renames, moves or rewrites files, JRiver's library is brought up to date
through Media Network, so its ratings, plays and last-played times stay with the files. Every
change to JRiver's library is a **follow-up** in the journal (``db/media_server_follow_up``):

1. **Waiting** (``STARTED``): the write receipts and their changes, recorded at once and without
   contacting JRiver. The file write itself is never held back or undone because JRiver is
   closed: the follow-up waits, and Home shows "JRiver: N changes waiting".
2. **Exact preview** (``PREVIEWED``): JRiver is read and each line says what it will receive:
   the file, the field, its value now and its new value. The preview's confirmation sends it.
   Under **JRiver: Update mode** = With each Apply the follow-up is previewed and sent right
   after the write (a Duplicates removal's only queues: Duplicates never waits for JRiver);
   under On request (the default until the real-install check passes) it is sent from Settings
   or Tools, or through ``media_servers.waiting.send``.
3. **Verified backup and the change**: for each entry, its values are read again just before the
   change; if they differ from the preview's, the entry is refused and a fresh preview is asked
   for. Otherwise they are journaled (``ENTRY_BACKUP``, read back from the journal), the change
   is sent with the "don't touch the file" flag, one field per call, and the entry is read back
   (``ENTRY_APPLIED``). Each entry is its own small step: a Pause, a dropped connection or a
   sign-in JRiver refuses twice pauses the batch (journaled ``STOPPED``; a send JRiver cut off
   pauses its own run, ``paused`` with ``stop_reason`` and a plain ``message``, and the
   waiting preview offers the paused batch), and Continue picks up at the first unfinished
   entry, reading it again
   before it decides (a change is never resent blindly). An entry cut off between two of its
   fields holds each field either as backed up or as sent; Continue sends only the rest.
4. **Undo** writes the stored values back, after checking that the entry still holds what
   BeatNeat wrote, field by field (an entry changed in JRiver since is left alone and reported;
   a field already back at its old value stays) and, for a file name, that the file is at its
   old name again.

What a moved file gets (**JRiver: Moved and renamed files**):

* ``point`` (default): when JRiver has no entry for the new name, the old entry is pointed at
  it, keeping its key, history and playlist places. When Auto-Import already made a new entry,
  the history is carried to it; when the old entry is already gone, the history comes from the
  daily copy (``application/media_server_history``).
* ``import_and_carry``: the new file's folder is imported and the history carried to the new
  entry (the fallback for builds without the flag).
* ``report``: nothing is sent; the lines are only reported.

**One file read again, never a folder (0.8.64, bus 0120 to 0122).** MC 34.0.71's
``Library/Import`` of a folder re-reads every entry JRiver lists there; of one file, only that
file: its Rating always, and each field JRiver saves in tags where the file has that tag. So
JRiver reads a written file again (``import``, ``JRiverClient.import_file``) only where its
write set a field, or to list a file it doesn't list yet, and every field the write did not set
keeps JRiver's value: the entry's Rating and tag fields are read and journaled just before the
import, and each one JRiver then reads differently is put back, one field per call with the
"don't touch the file" flag, and read back. Which fields a write set comes from its receipt,
recorded at commit time (``application/media_fields_set``); a write whose record is unknown
gets a plain reported line, no import and no put-back. A tag field is put back only on a build
in ``VERIFIED_TAG_FIELD_BUILDS``. Undo writes back exactly the values before the import, and
leaves the entry alone when it or the file changed since. A carry to a file JRiver doesn't list
yet waits on the waiting list and goes once JRiver lists it, across restarts.

**Removed duplicate copies (0.8.64, phase 2).** When a duplicate removal moves a copy to managed
recovery (or the Recycle Bin), its write receipt joins the follow-up as a *removed copy*
(``queue`` reads the removal journal, ``duplicate_recovery_events``, for the kept copy). It
follows **Duplicate copies: user data**: under ``off`` nothing is carried; otherwise the copy
that receives it is ``duplicate_copies_user_data_target``'s, and the rating and plays merge by
``duplicate_copies_user_data_rating`` and ``_play_counts``. Its lines:

* ``carry``: the removed copy's entry's Rating, Number Plays and Last Played (and, under
  **JRiver: History to carry** = Also my own JRiver fields, the owner's own fields the library
  allows: ``JRiverClient.own_fields``, filled only where the kept entry has none) go to the
  kept copy's entry, one field per call with the "don't touch the file" flag, read back. When
  JRiver has no entry for the removed copy any more, the daily copy of ratings and plays gives
  the history (only its row for this server path, from a copy taken in this library). T1018:
  the same removal is never carried twice (its carry still standing is checked first, the old
  entry gone or not); a removed copy that is the kept copy's own entry (two folders mapped to
  one JRiver folder) carries nothing; several removed copies of one kept copy chain in one
  preview, each line starting from what the line before leaves; and a carry onto the entry
  this send's import made is planned again against it (the import may read a Rating tag).
* ``playlist``: each static playlist that holds the removed copy's old entry gives those places
  to the kept copy (``duplicate_copies_playlist_target``) at the same positions, never a second
  copy (``application/jriver_playlists``). Just before the change the playlist is read again
  (refused when its digest changed since the preview), its full ordered key list is journaled
  (``media_server_playlist_snapshots``, read back) and it is rebuilt with Clear + AddFiles and
  read back; Undo rebuilds the journaled order the same way. Smartlists are listed, never read
  or edited, and the edits wait until the build is verified for them. T1018: the send also
  checks each kept copy's key still names its file; Undo takes a shorter (or empty) playlist
  for a rebuild cut off part-way only when it journaled that it started rebuilding it (a
  playlist changed in JRiver is left alone).
* ``give_back``: when Duplicates' Undo restores a copy whose carry was sent (the restore
  journal, ``duplicate_recovery_events``, names the removal it undoes), JRiver reads the copy
  again when it no longer lists it (one file; MC 34.0.71 brings the old entry back with its
  plays, last played and own fields; its rating, saved in file tags, comes from the file
  again) and the kept copy's
  entry gives back exactly what the carry moved: the carried plays are taken off its plays
  (plays it gathered since stay), and its rating, last played and own fields go back to their
  values before the carry wherever it still holds the carried value. A field the kept entry
  changed in a way the line can't reverse stays, and the line says why; with no field to give
  back the line is a report. The old entry must hold what it gets back: when JRiver gave the
  copy a new entry, the values the forget backed up are put on it first. Its playlist places
  (0.8.64, bus 0108) go back too: each static playlist a removal's (or a repair's) playlist
  line gave the old entry's places to the kept copy, and that still holds exactly the order
  that line left, is read again, journaled and rebuilt with the restored copy's entry at its
  old places, then read back; a playlist changed since is left, said in ``not_reversed``.
  The restored copy's entry is written and read back before anything leaves the kept one
  (T1018), found by the kept entry's key its carry journaled. Undo of the line restores exactly
  what it changed, playlist order included, and leaves both entries alone when the restored
  copy's entry no longer holds its journaled values (or what the give-back put on it), under
  Keep as under Remove, so the plays are never on both. Each give-back takes off its own
  carry's share of plays, while the kept entry still holds the shares of the other carries
  standing on it, and several onto one kept entry chain in one preview (T1018s). A
  give-back with nothing to write still goes, writing nothing, so its carry counts as taken
  back for a later one (T1018w).
* ``forget``: under **JRiver: Old entries of removed copies** = Remove (opt-in; the default
  keeps them), after the carry is
  verified, the old entry is removed with ``File/Delete`` (never a mode). It is refused unless
  the copy went to managed recovery, its file no longer exists at that path, the entry still
  holds what the preview saw and no static playlist holds it; and it waits (a reported line)
  until the JRiver build is verified for deletes. Its values are the verified backup. Undo,
  once the copy is restored to its folder, imports it again and makes sure the entry JRiver
  lists for it holds the old entry's history (MC 34.0.71 brings the deleted entry back under its
  old key with its plays and last played, its rating read from the file again; what it lost, or
  a new entry, gets it from the journal); while the copy is still in
  recovery, that removed copy's carry is left as it is too, so Undo never loses history.
* Undo of a removed copy's carry (T1018) goes only while JRiver lists the removed copy's old
  entry at its file still holding the history (as many plays, a last played as late, a rating
  where it had one); otherwise the kept copy keeps it. Nor while a newer carry onto the same
  kept entry, still standing, moved one of its fields (bus 0140): that carry is undone or
  given back first, so Undo never takes away a value it set.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PurePath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.jriver_playlists import (
    SMARTLIST_NOTE,
    PlaylistChanged,
    apply_changes,
    is_prefix,
    keys_digest,
    plan_changes,
)
from beatneat.application.media_fields_set import OTHER as OTHER_FIELDS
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
    JRiverConnection,
    NetworkPathMapping,
    absolute_media_server_path,
    map_network_path,
    trusted_certificate_for,
)
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.media_server_follow_up import (
    MAX_CHANGES_PER_FOLLOW_UP,
    MAX_LINES_PER_FOLLOW_UP,
    HistoryCopyStore,
    HistoryRow,
    MediaServerFollowUpJournal,
    PlaylistSnapshotStore,
    latest_preview,
    server_scope,
)
from beatneat.db.plex_repair_journal import JournalEntry, JournalEvent
from beatneat.domain.listener_history import (
    ListenerHistory,
    plan_history_carry,
    points_to_stars,
    stars_to_points,
)
from beatneat.domain.name_lists import split_names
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
from beatneat.providers.media_server_jriver import (
    FILENAME,
    LAST_PLAYED,
    MAX_OWN_FIELD_VALUE,
    PLAYS,
    QUERY_NAMES,
    RATING,
    JRiverClient,
    JRiverEntry,
    JRiverError,
    JRiverLibrary,
    JRiverPlaylist,
    JRiverSupport,
    JRiverTokenRefused,
    RequestPace,
    decode_jriver_credential,
    support_for,
)
from beatneat.providers.server_endpoint import parse_server_endpoint

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.config import UserSettings

type MediaChange = tuple[str, str]
type MediaMove = tuple[str, str]
type Line = dict[str, Any]
SERVER: Final = "jriver"
LABEL: Final = "JRiver"
CONFIRMATION_MINUTES: Final = 60
# The rename carry's choices, as for Plex (automation/rename_user_data.py): the new entry is
# the same recording, so a rating it already has wins and plays are added.
RATING_POLICY: Final = "prefer_kept"
PLAY_POLICY: Final = "add"
UNDO_OPERATION: Final = "media_servers.follow_up.undo"
# 0.8.64: a removed copy can give up to three lines plus its kept copy's file import, so a
# follow-up holds fewer of them and its exact preview still fits one journal event.
MAX_REMOVED_COPIES_PER_FOLLOW_UP: Final = 8
HISTORY_NAMES: Final = (RATING, PLAYS, LAST_PLAYED)
# The own-field text one carry line gives, at most (each field at most MAX_OWN_FIELD_VALUE).
MAX_OWN_CARRY_TEXT: Final = 1_024
_REMOVAL_KINDS: Final = frozenset({"duplicate_remove", "library_delete"})
_REMOVAL_DESTINATIONS: Final = frozenset({"managed_recovery", "windows_recycle_bin"})
# The lines that change a JRiver entry's fields or the library (a tested build only).
_FIELD_ACTIONS: Final = frozenset({"point", "carry", "forget", "playlist", "give_back"})
# 0.8.64 (bus 0122): a refused line whose change waits for JRiver to list its file.
_WAITS_FOR_LISTING: Final = frozenset({"not_imported", "not_listed"})
# 0.8.64: a sent line that still stands: applied, or left as it is by an Undo.
_STANDING: Final = frozenset({"ENTRY_APPLIED", "ENTRY_UNDO_SKIPPED"})
_FIELD_WORDS: Final = {RATING: "rating", PLAYS: "plays", LAST_PLAYED: "last played time"}
# 0.8.64: a follow-up made by Repair JRiver playlists (automation/jriver_playlist_operations):
# its lines are its own, so a waiting-changes preview never plans it again.
PLAYLIST_REPAIR_KIND: Final = "playlist_repair"
# 0.9.12: the kind of a playlist copied to JRiver (``application/playlist_jriver_copies.py``). Its
# line has the whole new list (``order``) instead of single changes. Like a repair it keeps the
# lines its own confirmation bound, and only a person continues it.
PLAYLIST_COPY_KIND: Final = "playlist_copy"
_OWN_CONFIRMATION: Final = frozenset({PLAYLIST_REPAIR_KIND, PLAYLIST_COPY_KIND})
# 0.8.64: how long Home names the removed copies whose history could not be carried.
NOT_CARRIED_DAYS: Final = 14


class FollowUpRefused(ValueError):
    """A follow-up request that cannot go ahead, in plain words."""


@dataclass(frozen=True, slots=True)
class JRiverSettings:
    """The JRiver connection and its behaviour settings."""

    connection: JRiverConnection
    update_mode: str = "on_request"
    moved_files: str = "point"
    pace: int = 20
    pinned_sha256: str | None = None
    pinned_other_name: bool = False
    # 0.8.64 (phase 2): what a carry gives, a removed copy's old entry, and the existing
    # Duplicate copies: user data choices a removed copy's carry follows.
    own_fields: tuple[str, ...] = ()
    old_entries: str = "keep"
    carry_user_data: str = "carry_or_refuse"
    user_data_target: str = "playlist_target"
    rating_policy: str = RATING_POLICY
    play_policy: str = PLAY_POLICY

    @classmethod
    def of(cls, settings: UserSettings) -> JRiverSettings:
        connection = settings.media_server_jriver
        trusted = trusted_certificate_for(
            settings.media_server_trusted_certificates, SERVER, connection.url
        )
        own = (
            tuple(name.strip() for name in split_names(settings.jriver_own_fields) if name.strip())
            if settings.jriver_history_to_carry == "also_own_fields"
            else ()
        )
        return cls(
            connection=connection,
            update_mode=settings.jriver_update_mode,
            moved_files=settings.jriver_moved_files,
            pace=settings.media_server_request_pace,
            pinned_sha256=None if trusted is None else trusted.sha256,
            pinned_other_name=bool(trusted is not None and trusted.other_name),
            own_fields=own,
            old_entries=settings.jriver_old_entries,
            carry_user_data=settings.duplicate_copies_carry_user_data,
            user_data_target=settings.duplicate_copies_user_data_target,
            rating_policy=settings.duplicate_copies_user_data_rating,
            play_policy=settings.duplicate_copies_user_data_play_counts,
        )

    @property
    def configured(self) -> bool:
        connection = self.connection
        return bool(connection.url and connection.mappings)

    @property
    def scope(self) -> str:
        return server_scope(SERVER, self.base_url)

    @property
    def base_url(self) -> str:
        if not self.connection.url:
            return ""
        return parse_server_endpoint(
            self.connection.url, service="Media server", allow_base_path=True
        ).base_url


def jriver_requester(settings: JRiverSettings) -> MediaServerRequester:
    """A requester bound to JRiver's address, its parameter allow-list and any approved
    certificate (``providers/tls_pin``)."""

    return MediaServerRequester(
        settings.connection.url,
        query_names=QUERY_NAMES,
        pinned_sha256=settings.pinned_sha256,
        pinned_other_name=settings.pinned_other_name,
    )


def separator_for(mapping: NetworkPathMapping) -> str:
    path = absolute_media_server_path(mapping.server_root)
    return "\\" if isinstance(path, PureWindowsPath) else "/"


def _mapping_for(local: str, mappings: Sequence[NetworkPathMapping]) -> NetworkPathMapping | None:
    for mapping in sorted(mappings, key=lambda item: len(item.local_root), reverse=True):
        if map_network_path(local, (mapping,)) is not None:
            return mapping
    return None


def _audio(path: str) -> bool:
    return PurePath(path.replace("\\", "/")).suffix.casefold() in SUPPORTED_MEDIA_SUFFIXES


def _server_folder(server_path: str, separator: str) -> str:
    return server_path.rsplit(separator, 1)[0]


def _history(entry: JRiverEntry | None) -> ListenerHistory:
    if entry is None:
        return ListenerHistory()
    return ListenerHistory(
        rating=stars_to_points(entry.rating), plays=entry.plays, last_played=entry.last_played
    )


def _values_history(values: Mapping[str, str]) -> ListenerHistory:
    """The history an entry's values hold (the reverse of :func:`_history_values`)."""

    rating = str(values.get(RATING) or "").strip()
    last = str(values.get(LAST_PLAYED) or "").strip()
    try:
        stars = float(rating) if rating else 0.0
    except ValueError:
        stars = 0.0
    return ListenerHistory(
        rating=stars_to_points(stars) if stars > 0 else None,
        plays=_count(values.get(PLAYS)),
        last_played=int(last) if last.isdigit() else None,
    )


def _copy_in(copied: HistoryRow | None, cache: Mapping[str, Any]) -> HistoryRow | None:
    """0.8.64 (T1018): a daily copy's row, unless that copy was taken in another JRiver library
    than the one loaded now (a copy that names no library, from before 0.8.64, still counts)."""

    if copied is None or copied.library is None or "library" not in cache:
        return copied
    return copied if _same_library(copied.library, cache["library"]) else None


def _history_values(history: ListenerHistory) -> dict[str, str]:
    stars = points_to_stars(history.rating)
    return {
        RATING: "" if stars is None else str(stars),
        PLAYS: str(history.plays),
        LAST_PLAYED: "" if history.last_played is None else str(history.last_played),
    }


def _entry_history_values(entry: JRiverEntry | None, fields: Sequence[str] = ()) -> dict[str, str]:
    """An entry's history and the named own fields; an entry JRiver has not made yet holds
    none of them."""

    empty = {RATING: "", PLAYS: "0", LAST_PLAYED: "", **dict.fromkeys(fields, "")}
    values = entry.values() if entry is not None else empty
    return {name: values.get(name, "") for name in (*HISTORY_NAMES, *fields)}


def _own_carry(
    source: JRiverEntry | None, kept: JRiverEntry | None, allowed: Sequence[str]
) -> dict[str, str]:
    """The owner's own fields a carry gives: a value the old entry has, into a field the kept
    entry leaves empty (a value the kept entry holds always stays)."""

    if source is None:
        return {}
    old = source.values()
    now = kept.values() if kept is not None else {}
    given: dict[str, str] = {}
    size = 0
    for name in allowed:
        value = old.get(name, "")
        if not value or now.get(name) or len(value) > MAX_OWN_FIELD_VALUE:
            continue
        if size + len(value) > MAX_OWN_CARRY_TEXT:
            break  # a line stays small enough for its preview to fit one journal event
        given[name] = value
        size += len(value)
    return given


def _values_digest(values: Mapping[str, str]) -> str:
    """An entry's values as one digest: a forget line's preview names the old entry by it."""

    return hashlib.sha256(
        json.dumps(dict(values), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _changes_entries(line: Mapping[str, Any]) -> bool:
    """Whether a line changes JRiver entries (a tested build only): a field line, or (0.8.64,
    bus 0120) the import of a file JRiver lists, whose values are put back after it."""

    return line["action"] in _FIELD_ACTIONS or (
        line["action"] == "import" and line.get("key") is not None
    )


def _line_fields(line: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(name) for name in line.get("fields") or ())


def _same_file(actual: str, expected: str) -> bool:
    path = absolute_media_server_path(actual)
    return path is not None and path == absolute_media_server_path(expected)


def _expected_after(line: Mapping[str, Any], before: Mapping[str, str]) -> dict[str, str]:
    if line["action"] == "point":
        return {**before, FILENAME: str(line["new"])}
    return {**before, **line["new"]}


def _between(
    values: Mapping[str, str],
    before: Mapping[str, str],
    after: Mapping[str, str],
    names: Sequence[str],
) -> bool:
    """Whether each field holds its value from before or from after a change.

    A change goes one field per JRiver call, so one cut off part-way leaves some fields sent
    and the rest as they were; any other value means the entry changed in JRiver itself."""

    return all(
        name in values
        and name in before
        and name in after
        and values[name] in (before[name], after[name])
        for name in names
    )


def _listed(client: JRiverClient, key: int, server_path: str, separator: str) -> bool:
    """Whether JRiver's library still lists entry ``key`` under ``server_path``: a search
    (``Files/Search``), because ``File/GetInfo`` still answers for a removed entry."""

    found = client.entry_by_path(server_path, separator)
    return found is not None and found.key == key


# 0.9.12: why the old list of a copied playlist can't come back.
GONE_ENTRY: Final = (
    "A song of the old list is gone from JRiver, so the list can't come back as it was. The "
    "playlist was left alone."
)


def _is_copy(line: Mapping[str, Any]) -> bool:
    """0.9.12: whether a playlist line gives the whole list of a copied playlist."""

    return isinstance(line.get("order"), list)


def _wanted_order(before: Sequence[int], line: Mapping[str, Any]) -> list[int]:
    """The keys a playlist line gives its playlist."""

    if _is_copy(line):
        return [int(key) for key in line["order"]]
    return apply_changes(before, line["changes"])


def gone_from_jriver(client: JRiverClient, keys: Iterable[int]) -> bool:
    """0.9.12: whether one of these entries is no longer in the library: JRiver can't put it into a
    playlist. An entry still tells its file name after it was removed; only a search says more."""

    for key in keys:
        entry = client.entry(key)
        name = "" if entry is None else entry.filename
        if not name or not _listed(client, key, name, "\\" if "\\" in name else "/"):
            return True
    return False


def _line_matches_mappings(line: Mapping[str, Any], mappings: Sequence[NetworkPathMapping]) -> bool:
    action = line["action"]
    if action == "playlist":
        return True  # a playlist is named by its ID and the digest of its order
    actual = map_network_path(str(line["file"]), mappings) or ""
    if action == "import" and "folder" in line:
        return _same_file(actual, str(line["folder"]))  # journaled before 0.8.64: never sent
    if action == "point":
        original = map_network_path(str(line["from_file"]), mappings) or ""
        return _same_file(actual, str(line["new"])) and _same_file(original, str(line["now"]))
    return _same_file(actual, str(line["server_path"]))


@dataclass(frozen=True, slots=True)
class _ShortPlaylist:
    """0.9.9: a playlist that BeatNeat cleared and didn't fill to the end. ``order`` is what it
    was getting (None: the journal's copy can't be read)."""

    playlist_id: int
    name: str
    held: int
    order: tuple[int, ...] | None


@dataclass(frozen=True, slots=True)
class _LeftShort:
    """0.9.9: a playlist that a journaled line began to rebuild and didn't finish, and the JRiver
    library it is in (None: JRiver didn't say)."""

    playlist_id: int
    name: str
    line: Mapping[str, Any]
    library: object


@dataclass
class _SendContext:
    """0.8.64: one send's shared reads: the own fields this session allows, each line's state,
    and the static playlists' keys (read once, again after a playlist edit)."""

    client: JRiverClient
    allowed: frozenset[str]
    states: dict[int, str] = field(default_factory=dict)
    follow_up_id: str = ""
    scope: str = ""
    _playlists: dict[int, tuple[str, frozenset[int]]] | None = None
    # 0.8.64 (bus 0120): the fields JRiver saves in file tags, read once for a send.
    _tag_fields: tuple[str, ...] | None = None

    def tag_fields(self) -> tuple[str, ...]:
        if self._tag_fields is None:
            self._tag_fields = self.client.tag_fields()
        return self._tag_fields

    def places(self, key: int) -> list[str]:
        """The names of the static playlists that hold ``key`` (Smartlists are never read)."""

        if self._playlists is None:
            self._playlists = {
                playlist.playlist_id: (
                    playlist.name,
                    frozenset(self.client.playlist_keys(playlist.playlist_id)),
                )
                for playlist in self.client.playlists()
                if playlist.static
            }
        return sorted(name for name, keys in self._playlists.values() if key in keys)

    def playlists_changed(self) -> None:
        self._playlists = None


@dataclass
class _Plan:
    lines: list[Line] = field(default_factory=list)
    # 0.8.64: each removed copy's old key -> [server path, separator].
    paths: dict[int, list[str]] = field(default_factory=dict)

    def add(self, line: Line) -> None:
        line["n"] = len(self.lines)
        self.lines.append(line)


def summarize(lines: Sequence[Line]) -> dict[str, Any]:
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
    if counts.get("point"):
        words.append(f"point {counts['point']:,} {_entries(counts['point'])} at new file names")
    if counts.get("carry"):
        words.append(
            f"give {counts['carry']:,} {_entries(counts['carry'])} their ratings and plays"
        )
    if counts.get("import"):
        # 0.8.64 (bus 0120): one file each, never a folder.
        noun = "file" if counts["import"] == 1 else "files"
        words.append(f"read {counts['import']:,} {noun} again")
    if counts.get("playlist"):
        noun = "playlist" if counts["playlist"] == 1 else "playlists"
        words.append(f"give removed copies' places in {counts['playlist']:,} {noun} to kept copies")
    if counts.get("forget"):
        noun = "old entry" if counts["forget"] == 1 else "old entries"
        words.append(f"remove {counts['forget']:,} {noun} of removed copies")
    taken = counts.get("taken_back", 0)
    if counts.get("give_back"):
        noun = "restored copy" if counts["give_back"] == 1 else "restored copies"
        given = f"give back the history carried from {counts['give_back']:,} {noun}"
        words.append(given + (f", and {_taken_back_words(taken, more=True)}" if taken else ""))
    elif taken:
        words.append(_taken_back_words(taken, more=False))
    waiting = sum(
        1 for line in lines if line.get("reason") in {"delete_not_verified", "edit_not_verified"}
    )
    if waiting:
        words.append(
            f"{waiting:,} {'step waits' if waiting == 1 else 'steps wait'} for a verified build"
        )
    headline = f"{LABEL}: " + ("; ".join(words) if words else "nothing to change") + "."
    return {"counts": counts, "headline": headline[0:1].upper() + headline[1:]}


def _taken_back_words(taken: int, *, more: bool) -> str:
    """0.8.64 (T1018x): the carries a preview only takes back (nothing changes)."""

    if more:
        return f"take back {taken:,} more {'carry' if taken == 1 else 'carries'} (nothing changes)"
    copies = "restored copy's carry" if taken == 1 else "restored copies' carries"
    return f"take back {taken:,} {copies} (nothing changes)"


def _entries(count: int) -> str:
    return "entry" if count == 1 else "entries"


class JRiverFollowUp:
    """Queue, preview, send, continue and undo JRiver follow-ups (see the module)."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Callable[[], UserSettings],
        *,
        credentials: CredentialResolver | None = None,
        requester: Callable[[JRiverSettings], MediaServerRequester] = jriver_requester,
        pace: Callable[[int], RequestPace | None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        file_exists: Callable[[str], bool] = os.path.exists,
        removal: Callable[[str, str], Mapping[str, Any] | None] | None = None,
        restore: Callable[[str, str], str | None] | None = None,
        fields_set: Callable[[str], Mapping[str, frozenset[str]]] | None = None,
        writer: Callable[[str], str | None] | None = None,
        file_identity: Callable[[str], tuple[int, int] | None] | None = None,
        is_folder: Callable[[str], bool] = os.path.isdir,
    ) -> None:
        self._factory = factory
        # 0.8.64 (T1018): whether a file's local path is a folder now (never imported then).
        self._is_folder = is_folder
        self._settings = settings
        self._credentials = credentials or SecureCredentialResolver()
        self._requester = requester
        self._pace = pace or (lambda per_second: RequestPace(per_second))
        self._clock = clock
        self._file_exists = file_exists
        # 0.8.64: the journaled duplicate removal behind a receipt's deleted file, if any.
        self._removal = removal or (lambda receipt, path: duplicate_removal(factory, receipt, path))
        # 0.8.64: the duplicate removal a receipt's Duplicates restore undid, if any.
        self._restore = restore or (lambda receipt, path: duplicate_restore(factory, receipt, path))
        # 0.8.64 (bus 0120, 0121): the tag fields each receipt's write set, path by path, as it
        # recorded them at commit time (a path left out: unknown), and its kind of writer.
        self._fields_set = fields_set or (lambda receipt: _receipt_fields(factory, receipt))
        self._writer = writer or (lambda receipt: _receipt_writer(factory, receipt))
        # 0.8.64 (bus 0120): a written file's size and modification time, so an Undo can tell
        # that a newer write changed it since.
        self._file_identity = file_identity or _file_identity
        self.journal = MediaServerFollowUpJournal(factory)
        self.history = HistoryCopyStore(factory)
        # 0.8.64: each changed playlist's full order, journaled before the change.
        self.snapshots = PlaylistSnapshotStore(factory)
        # One follow-up step at a time in this process: the desktop, an operation run and the
        # hourly retry never interleave events of one follow-up.
        self._lock = threading.RLock()
        # 0.9.9: around each playlist repair and its Undo (JRiverOperations: what Home shows).
        self.saving_state: Callable[[], AbstractContextManager[None]] = nullcontext

    # ---- the connection ---------------------------------------------------------------------
    def view(self) -> JRiverSettings:
        return JRiverSettings.of(self._settings())

    def locked(self) -> threading.RLock:
        """The follow-up lock, for a caller that journals and sends in one step (the playlist
        repair)."""

        return self._lock

    def now(self) -> datetime:
        return self._clock()

    @staticmethod
    def support(client: JRiverClient) -> JRiverSupport:
        alive = client.alive()
        return support_for(alive.version, alive.version_text)

    def client(self, view: JRiverSettings | None = None) -> JRiverClient:
        view = view or self.view()
        if not view.connection.enabled:
            raise FollowUpRefused("JRiver Media Center is off in Settings.")
        if not view.configured:
            raise FollowUpRefused("Set JRiver's address and folders.")
        try:
            stored = self._credentials.resolve(
                media_server_credential_reference(SERVER, view.connection.url)
            )
        except CredentialResolutionError:
            stored = None
        credential = decode_jriver_credential(stored)
        if credential is None:
            raise FollowUpRefused("Store the JRiver Media Network user and password in Settings.")
        username, password = credential
        return JRiverClient(
            self._requester(view),
            username=username,
            password=password,
            pace=self._pace(view.pace),
        )

    # ---- 1. waiting ------------------------------------------------------------------------
    def queue(
        self,
        receipts: Mapping[str, tuple[Sequence[MediaChange], Sequence[MediaMove]]],
    ) -> dict[str, Any]:
        """Record the receipts' mapped changes as a waiting follow-up (no network)."""

        view = self.view()
        if not view.connection.enabled:
            return {"status": "disabled"}
        if not view.configured:
            return {"status": "not_configured"}
        with self._lock:
            open_receipts = self._open_receipts(view.scope)
            changes: list[tuple[str, dict[str, Any]]] = []
            removed: list[tuple[str, dict[str, Any]]] = []
            for receipt, (receipt_changes, moves) in receipts.items():
                if receipt in open_receipts:
                    continue
                fields_by_path: Mapping[str, frozenset[str]] | None = None
                writer: str | None = None
                for item in _changes(receipt_changes, moves, view.connection.mappings):
                    if item["kind"] != "deleted":
                        # 0.8.64 (bus 0120): what the write set in this file, from its
                        # receipt (no network).
                        if fields_by_path is None:
                            fields_by_path = self._fields_set(receipt)
                            writer = self._writer(receipt)
                        recorded = fields_by_path.get(str(item["path"]))
                        item["fields_set"] = None if recorded is None else sorted(recorded)
                        item["writer"] = writer
                    copy = (
                        self._removed_copy(view, receipt, item)
                        if item["kind"] == "deleted"
                        else None
                    )
                    if copy is not None:
                        removed.append((receipt, copy))
                    else:
                        changes.append((receipt, self._restored_copy(receipt, item)))
            if not changes and not removed:
                if receipts and all(receipt in open_receipts for receipt in receipts):
                    return {"status": "already_waiting"}
                return {"status": "unmapped" if receipts else "no_changes"}
            # One follow-up holds at most MAX_CHANGES_PER_FOLLOW_UP changes (fewer removed
            # copies), so its exact preview fits one journal event; a large write waits as
            # several follow-ups.
            chunks = [
                changes[start : start + MAX_CHANGES_PER_FOLLOW_UP]
                for start in range(0, len(changes), MAX_CHANGES_PER_FOLLOW_UP)
            ] + [
                removed[start : start + MAX_REMOVED_COPIES_PER_FOLLOW_UP]
                for start in range(0, len(removed), MAX_REMOVED_COPIES_PER_FOLLOW_UP)
            ]
            started = []
            for chunk in chunks:
                count = len(chunk)
                started.append(
                    self.journal.start(
                        view.scope,
                        f"{LABEL}: {count:,} {'change' if count == 1 else 'changes'} waiting.",
                        {
                            "server": SERVER,
                            "receipts": list(dict.fromkeys(receipt for receipt, _ in chunk)),
                            "changes": [item for _receipt, item in chunk],
                        },
                    )
                )
        return {
            "status": "waiting",
            "follow_up_id": started[0].entry_id,
            "follow_up_ids": [event.entry_id for event in started],
            "change_count": len(changes) + len(removed),
        }

    def _removed_copy(
        self, view: JRiverSettings, receipt: str, item: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """0.8.64: a receipt's deleted file that a duplicate removal took away, with the kept
        copy it gives its history to (no network: the removal journal says)."""

        path = str(item["path"])
        removal = self._removal(receipt, path)
        if removal is None:
            return None
        kept = removal.get("kept_path")
        target = removal.get("playlist_target") or kept
        history_target = kept if view.user_data_target == "same_class" else target
        if not isinstance(history_target, str) or not history_target:
            return None
        return {
            "kind": "removed_copy",
            "path": path,
            "kept_path": history_target,
            "target_reason": view.user_data_target,
            "playlist_target": target if isinstance(target, str) else None,
            "destination": removal.get("destination"),
            "operation_id": receipt,
            "carry": view.carry_user_data != "off",
        }

    def _restored_copy(self, receipt: str, item: dict[str, Any]) -> dict[str, Any]:
        """0.8.64: a receipt's file that a Duplicates restore brought back, with the removal it
        undid (no network: the restore journal says); any other change as it is."""

        if item["kind"] != "created":
            return item
        removal = self._restore(receipt, str(item["path"]))
        if not removal:
            return item
        return {
            "kind": "restored_copy",
            "path": item["path"],
            "operation_id": receipt,
            "removal_id": removal,
            "fields_set": item.get("fields_set"),
            "writer": item.get("writer"),
        }

    def _open_receipts(self, scope: str) -> set[str]:
        found: set[str] = set()
        for entry in self.journal.open_entries(scope):
            found.update(str(item) for item in entry.started.get("receipts") or ())
        return found

    def waiting(self) -> dict[str, Any]:
        """The follow-ups still to send, with their state and change counts (no network)."""

        view = self.view()
        if not view.connection.url:
            return {
                "server": SERVER,
                "status": "not_configured",
                "items": [],
                "change_count": 0,
                "unfinished_playlists": self.short_playlists(),
            }
        items: list[dict[str, Any]] = []
        open_entries = self.journal.open_entries(view.scope)
        for entry in open_entries:
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            items.append(
                {
                    "follow_up_id": entry.entry_id,
                    "state": {"STARTED": "waiting", "PREVIEWED": "previewed"}.get(
                        entry.state, "paused"
                    ),
                    "since": entry.started_at.isoformat(),
                    "change_count": len(entry.started.get("changes") or ()),
                    "receipt_count": len(entry.started.get("receipts") or ()),
                    "line_count": 0 if preview is None else len(preview.details.get("lines") or ()),
                    "done_count": done_count(events),
                    "message": entry.message,
                }
            )
        total = sum(len(entry.started.get("changes") or ()) for entry in open_entries)
        return {
            "server": SERVER,
            "status": "waiting" if items else "clear",
            "items": items,
            "change_count": total,
            # 0.9.9: playlists that BeatNeat left without some of their songs, at any address.
            "unfinished_playlists": self.short_playlists(),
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
        """Read JRiver and journal each open follow-up's exact lines (no change is sent).
        ``confirmation_id`` (0.8.63): one confirmation shared with Kodi's waiting changes."""

        view = self.view()
        entries = [
            entry
            for entry in self.journal.open_entries(view.scope)
            if (follow_up_ids is None or entry.entry_id in follow_up_ids)
            # 0.8.64: a playlist repair keeps the lines its own confirmation bound.
            and entry.started.get("kind") not in _OWN_CONFIRMATION
        ]
        if not entries:
            return {"status": "no_changes", "lines": [], "follow_up_ids": []}
        # 0.8.64 (bus 0108): a paused batch comes first, with its own confirmation, so Continue
        # sends the rest of it; the other waiting changes are previewed once it is done.
        paused = self._paused_offer([entry for entry in entries if entry.state in RESUMABLE])
        if paused is not None:
            return paused
        client = self.client(view)
        alive = client.alive()
        support = support_for(alive.version, alive.version_text)
        # 0.8.64: the owner's own fields a carry may give, checked against JRiver's field list.
        own = client.own_fields(view.own_fields)
        # 0.8.64 (bus 0109): keys are a JRiver library's own, so each line names the library.
        library = client.library_identity()
        confirmation = confirmation_id or uuid4().hex
        expires = self._clock() + timedelta(minutes=CONFIRMATION_MINUTES)
        all_lines: list[Line] = []
        previewed: list[str] = []
        # 0.8.64: one read of the playlists and of the journal's carries for every follow-up.
        cache: dict[str, Any] = {"library": library}
        for entry in entries:
            if entry.state in RESUMABLE:
                # A stopped batch keeps its own lines and confirmation: Continue sends it.
                continue
            plan = self._plan(client, view, support, entry, own.allowed, cache)
            if len(plan.lines) > MAX_LINES_PER_FOLLOW_UP:
                raise FollowUpRefused("A JRiver follow-up has more lines than one preview holds.")
            lines = plan.lines
            self.journal.append(
                entry.entry_id,
                view.scope,
                "PREVIEWED",
                summarize(lines)["headline"],
                {
                    "confirmation_id": confirmation,
                    "expires_at": expires.isoformat(),
                    "lines": lines,
                    "version": support.document(),
                    "library": library,
                },
            )
            previewed.append(entry.entry_id)
            all_lines.extend({**line, "follow_up_id": entry.entry_id} for line in lines)
        summary = summarize(all_lines)
        return {
            "status": "ready" if previewed else "no_changes",
            "confirmation_id": confirmation if previewed else None,
            "expires_at": expires.isoformat() if previewed else None,
            "follow_up_ids": previewed,
            "lines": all_lines,
            "line_count": len(all_lines),
            "headline": summary["headline"],
            "counts": summary["counts"],
            "version": support.document(),
            "own_fields": own.document(),
            "sends": support.field_changes or not any(_changes_entries(line) for line in all_lines),
        }

    def _paused_offer(self, entries: Sequence[JournalEntry]) -> dict[str, Any] | None:
        """0.8.64 (bus 0108): the oldest paused batch (a Pause, or JRiver cut it off) and its
        unfinished lines, offered under its own confirmation (no network: the journal says)."""

        batches = []
        for entry in sorted(entries, key=lambda value: value.sequence):
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is not None and isinstance(preview.details.get("confirmation_id"), str):
                batches.append((entry, events, preview))
        if not batches:
            return None
        confirmation = str(batches[0][2].details["confirmation_id"])
        lines: list[Line] = []
        ids: list[str] = []
        for entry, events, preview in batches:
            if preview.details.get("confirmation_id") != confirmation:
                continue
            states = line_states(events)
            ids.append(entry.entry_id)
            lines.extend(
                {**line, "follow_up_id": entry.entry_id}
                for line in preview.details.get("lines") or ()
                if line["action"] != "report" and states.get(int(line["n"])) not in FINISHED_STEPS
            )
        count = len(lines)
        summary = summarize(lines)
        return {
            "status": "paused",
            "confirmation_id": confirmation,
            "expires_at": None,
            "follow_up_ids": ids,
            "paused_follow_up_ids": ids,
            "lines": lines,
            "line_count": count,
            "headline": f"{LABEL}: {count:,} {'change' if count == 1 else 'changes'} paused. "
            f"Continue sends {'it' if count == 1 else 'the rest'}.",
            "counts": summary["counts"],
            "sends": True,
        }

    def _plan(
        self,
        client: JRiverClient,
        view: JRiverSettings,
        support: JRiverSupport,
        entry: JournalEntry,
        own: Sequence[str] = (),
        cache: dict[str, Any] | None = None,
    ) -> _Plan:
        plan = _Plan()
        # 0.8.64 (bus 0120): the files JRiver reads again, one import each (never a folder), by
        # their server path; planned after the changes' own lines and before every carry.
        imports: dict[str, dict[str, Any]] = {}
        later: list[Line] = []
        forgets: list[Line] = []
        # 0.8.64: each removed copy's old key -> the playlist target's key (None: not in JRiver).
        moves: dict[int, int | None] = {}
        cache = {} if cache is None else cache
        mappings = view.connection.mappings
        restored: list[tuple[Mapping[str, Any], tuple[str, str]]] = []
        for change in entry.started.get("changes") or ():
            kind = str(change.get("kind"))
            local = str(change.get("path"))
            mapping = _mapping_for(local, mappings)
            server = None if mapping is None else map_network_path(local, (mapping,))
            if mapping is None or server is None:
                plan.add({"action": "report", "file": local, "reason": "unmapped"})
                continue
            separator = separator_for(mapping)
            if kind == "removed_copy":
                self._plan_removed_copy(
                    client,
                    view,
                    support,
                    change,
                    (server, separator),
                    own,
                    plan=plan,
                    imports=imports,
                    later=later,
                    forgets=forgets,
                    moves=moves,
                    cache=cache,
                )
                continue
            if kind == "restored_copy":
                # The original back byte for byte: JRiver reads it only to list it again.
                if client.entry_by_path(server, separator) is None:
                    _want_import(plan, imports, change, local, (server, separator))
                restored.append((change, (server, separator)))
                continue
            if kind in {"modified", "created"}:
                _want_import(plan, imports, change, local, (server, separator))
                continue
            if kind == "deleted":
                plan.add({"action": "report", "file": local, "reason": "removed"})
                continue
            old_local = str(change.get("from_path"))
            old_server = map_network_path(old_local, mappings)
            if old_server is None:
                # Moved in from outside JRiver's folders: a file JRiver reads afresh.
                _want_import(plan, imports, change, local, (server, separator))
                continue
            if view.moved_files == "report":
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "report_only",
                    }
                )
                continue
            old_entry = client.entry_by_path(old_server, separator, own)
            new_entry = client.entry_by_path(server, separator, own)
            if (
                view.moved_files == "point"
                and support.state != "too_old"
                and old_entry is not None
                and new_entry is None
            ):
                plan.add(
                    {
                        "action": "point",
                        "file": local,
                        "from_file": old_local,
                        "key": old_entry.key,
                        "field": FILENAME,
                        "now": old_entry.filename,
                        "new": server,
                    }
                )
                # The pointed entry reads the file again only where the write set a field.
                _want_import(
                    plan, imports, change, local, (server, separator), pointed=old_entry.key
                )
                continue
            if old_entry is not None and new_entry is not None:
                # Auto-Import got there first: the history goes to the new entry; the old
                # entry is removed in phase 2.
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "old_entry_kept",
                        "key": old_entry.key,
                    }
                )
            # The new file: read again where the write set a field, and imported when JRiver
            # doesn't list it yet, so its carry finds it (bus 0122: or the carry waits).
            _want_import(plan, imports, change, local, (server, separator))
            source = _history(old_entry)
            origin = "entry"
            if old_entry is None:
                # Only the copy of this server path: a remapped folder's old history is
                # not this entry's (0.8.63, T1002).
                copied = _copy_in(self.history.lookup(view.scope, old_local, old_server), cache)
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
                source = ListenerHistory(copied.rating, copied.plays, copied.last_played)
                origin = "copy"
            given = _own_carry(old_entry, new_entry, own)
            if source.empty and not given:
                continue
            if support.state == "too_old":
                # A build without the flag gets no field change: the history is reported. (A
                # newer, untested version keeps its lines; they wait until it is tested.)
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "from_file": old_local,
                        "reason": "no_flag",
                    }
                )
                continue
            carry = plan_history_carry(
                _history(new_entry),
                [source],
                rating_policy=RATING_POLICY,
                play_count_policy=PLAY_POLICY,
            )
            if carry.empty and not given:
                continue
            line: Line = {
                "action": "carry",
                "file": local,
                "from_file": old_local,
                "key": None if new_entry is None else new_entry.key,
                "server_path": server,
                "separator": separator,
                "source": origin,
                "source_key": None if old_entry is None else old_entry.key,
                "now": _entry_history_values(new_entry, tuple(given)),
                "new": {**_history_values(carry.after), **given},
                **({"fields": list(given)} if given else {}),
            }
            later.append(line)
        # T1018t: the give-backs onto one kept entry go newest carry first, each taking back what
        # its own carry put on it.
        for change, where in self._newest_carry_first(view.scope, restored, cache):
            self._plan_restored_copy(
                client, view, support, change, where, own, later=later, cache=cache
            )
        for wanted in imports.values():
            imported = self._import_line(client, wanted, cache)
            if imported is not None:
                plan.add(imported)
        for line in later:
            plan.add(line)
        # 0.8.64: a removed copy's playlist places go to the kept copy before its old entry can
        # go; an old entry goes only after its own carry (the line it names).
        self._plan_playlists(client, support, moves, plan, cache)
        for line in forgets:
            carried = [
                int(other["n"])
                for other in plan.lines
                if other["action"] == "carry"
                and other.get("from_file") == line["file"]
                and other.get("removed_copy")
            ]
            line["carry_n"] = carried[0] if carried else None
            # 0.8.64 (bus 0109): an old entry goes only after its history was carried (a carry
            # line here, or this removal's carry before that moved exactly what it holds), or
            # when it holds none.
            if line["carry_n"] is None and not line.get("carried") and not line.get("empty"):
                plan.add(
                    {
                        "action": "report",
                        "file": line["file"],
                        "key": line["key"],
                        "reason": "history_not_carried",
                    }
                )
                continue
            plan.add(line)
        return plan

    def _import_line(
        self, client: JRiverClient, wanted: Mapping[str, Any], cache: dict[str, Any]
    ) -> Line | None:
        """0.8.64 (bus 0120): one file JRiver reads again, with the values its entry holds now
        (Rating and every field JRiver saves in file tags) and the fields the write set; a file
        JRiver doesn't list yet is added. ``None``: a listed file whose write set no field (its
        tags are as JRiver read them). Bus 0124: a value of a field the write didn't set that
        BeatNeat couldn't put back (``JRiverClient.can_put_back``: a character it can't
        send, or too long for one request) makes it a reported line instead, so the preview
        says so."""

        server, separator = str(wanted["server"]), str(wanted["separator"])
        fields = sorted(wanted["fields"])
        extra = _tag_extra(_tag_fields(client, cache))
        pointed = wanted.get("pointed")
        found = (
            client.entry(int(pointed))
            if pointed is not None
            else client.entry_by_path(server, separator)
        )
        line: Line = {
            "action": "import",
            "file": str(wanted["local"]),
            "server_path": server,
            "separator": separator,
            "fields_set": fields,
            "key": None,
            "now": None,
        }
        if found is None:
            return line  # JRiver adds it
        if not fields:
            return None
        values, unsafe = _held_values(client, found.key, (RATING, *extra), frozenset(fields))
        if unsafe:
            return {
                "action": "report",
                "file": str(wanted["local"]),
                "key": found.key,
                "reason": "put_back_unsafe",
                "fields": unsafe,
            }
        line["key"] = found.key
        line["now"] = values
        return line

    def _plan_removed_copy(
        self,
        client: JRiverClient,
        view: JRiverSettings,
        support: JRiverSupport,
        change: Mapping[str, Any],
        removed: tuple[str, str],
        own: Sequence[str],
        *,
        plan: _Plan,
        imports: dict[str, dict[str, Any]],
        later: list[Line],
        forgets: list[Line],
        moves: dict[int, int | None] | None = None,
        cache: dict[str, Any] | None = None,
    ) -> None:
        """0.8.64: a removed duplicate copy's history goes to the kept copy's entry, its
        playlist places to the playlist target, then its old entry goes (see the module)."""

        local = str(change["path"])
        kept_local = str(change["kept_path"])
        removed_server, separator = removed
        cache = {} if cache is None else cache
        if self._file_exists(local):
            plan.add({"action": "report", "file": local, "reason": "copy_back"})
            return
        mapping = _mapping_for(kept_local, view.connection.mappings)
        kept_server = None if mapping is None else map_network_path(kept_local, (mapping,))
        if kept_server is not None and _path_key(kept_server) == _path_key(removed_server):
            # 0.8.64 (T1018): two local folders map to one JRiver folder, so the removed and the
            # kept copy are one entry: nothing to carry, and the entry never goes.
            plan.add(
                {"action": "report", "file": local, "kept": kept_local, "reason": "same_entry"}
            )
            return
        old_entry = client.entry_by_path(removed_server, separator, own)
        if old_entry is not None and moves is not None:
            target = str(change.get("playlist_target") or kept_local)
            moves[old_entry.key] = self._key_of(client, view, target, cache)
            plan.paths[old_entry.key] = [removed_server, separator]
        if not change.get("carry"):
            plan.add({"action": "report", "file": local, "reason": "carry_off"})
            return
        if mapping is None or kept_server is None:
            plan.add(
                {"action": "report", "file": local, "kept": kept_local, "reason": "kept_unmapped"}
            )
            return
        kept_separator = separator_for(mapping)
        kept_entry = client.entry_by_path(kept_server, kept_separator, own)
        recorded = self._recorded_carry(
            view.scope, str(change.get("operation_id") or ""), removed_server, cache
        )
        if old_entry is None and recorded is not None:
            # 0.8.64 (T1018): this removal's carry went already and its old entry is gone (a
            # receipt sent again): never carried a second time from the copy of ratings and plays.
            plan.add({"action": "report", "file": local, "reason": "carried_already"})
            return
        if old_entry is not None and recorded is not None:
            # This removal's carry went in an earlier follow-up (same receipt, path and JRiver
            # library): never carried twice. Its old entry goes only while it holds exactly
            # what that carry moved.
            if _moved_exactly(recorded["line"], old_entry.values(), own):
                self._plan_forget(
                    view,
                    support,
                    change,
                    old_entry,
                    (removed_server, separator),
                    own,
                    plan,
                    forgets,
                    carried={"follow_up_id": recorded["follow_up_id"], "n": recorded["n"]},
                    library=cache.get("library"),
                )
            else:
                plan.add(
                    {
                        "action": "report",
                        "file": local,
                        "key": old_entry.key,
                        "reason": "changed_since_carry",
                    }
                )
            return
        if kept_entry is None:
            # 0.8.64 (bus 0120): JRiver adds the kept copy (one file); the removal wrote nothing
            # in it.
            _want_import(
                plan, imports, {"fields_set": []}, kept_local, (kept_server, kept_separator)
            )
        source = _history(old_entry)
        origin = "removed_copy"
        if old_entry is None:
            # Only the copy of this server path, taken in this library (0.8.64, T1018).
            copied = _copy_in(self.history.lookup(view.scope, local, removed_server), cache)
            if copied is None:
                plan.add({"action": "report", "file": local, "reason": "no_history"})
                return
            source = ListenerHistory(copied.rating, copied.plays, copied.last_played)
            origin = "copy"
        if support.state == "too_old":
            plan.add({"action": "report", "file": local, "reason": "no_flag"})
            return
        given = _own_carry(old_entry, kept_entry, own)
        # 0.8.64 (T1018): several removed copies of one kept copy chain in one preview: each
        # line starts from what the line before leaves on the kept entry.
        projected: dict[str, dict[str, str]] = cache.setdefault("projected", {})
        prior = projected.get(_path_key(kept_server))
        if prior is not None:
            given = {name: value for name, value in given.items() if not prior.get(name)}
        kept_now = _entry_history_values(kept_entry, tuple(given))
        if prior is not None:
            kept_now = {name: str(prior.get(name, value)) for name, value in kept_now.items()}
        carry = plan_history_carry(
            _values_history(kept_now),
            [source],
            rating_policy=view.rating_policy,
            play_count_policy=view.play_policy,
        )
        if not carry.empty or given:
            line: Line = {
                "action": "carry",
                "file": kept_local,
                "from_file": local,
                "key": None if kept_entry is None else kept_entry.key,
                "server_path": kept_server,
                "separator": kept_separator,
                "source": origin,
                "source_key": None if old_entry is None else old_entry.key,
                "now": kept_now,
                "new": {**_history_values(carry.after), **given},
                # 0.8.64 (T1018): the history carried and its policies, so a kept entry this
                # send's import makes (which may read a Rating tag) gets the carry planned again.
                "history": _history_values(source),
                "rating_policy": view.rating_policy,
                "play_policy": view.play_policy,
                "removed_copy": True,
                "operation_id": change.get("operation_id"),
                # 0.8.64 (bus 0109): what the removed copy's entry held, where, in which
                # library: a later forget of this removal checks the entry against it.
                "source_path": removed_server,
                "source_now": None
                if old_entry is None
                else _entry_history_values(old_entry, tuple(own)),
                "library": cache.get("library"),
                **({"fields": list(given)} if given else {}),
            }
            projected[_path_key(kept_server)] = {**kept_now, **line["new"]}
            later.append(line)  # after the imports (0.8.64, bus 0120)
        if old_entry is not None:
            self._plan_forget(
                view,
                support,
                change,
                old_entry,
                (removed_server, separator),
                own,
                plan,
                forgets,
                library=cache.get("library"),
            )

    def _plan_forget(
        self,
        view: JRiverSettings,
        support: JRiverSupport,
        change: Mapping[str, Any],
        old_entry: JRiverEntry,
        removed: tuple[str, str],
        own: Sequence[str],
        plan: _Plan,
        forgets: list[Line],
        *,
        carried: Mapping[str, Any] | None = None,
        library: str | None = None,
    ) -> None:
        """The removed copy's old entry goes, under Remove only, after every check (opt-in;
        it waits until the build is verified for deletes)."""

        local = str(change["path"])
        removed_server, separator = removed
        if view.old_entries != "remove" or change.get("destination") != "managed_recovery":
            return
        if not support.entry_deletes:
            plan.add(
                {
                    "action": "report",
                    "file": local,
                    "key": old_entry.key,
                    "reason": "delete_not_verified",
                }
            )
            return
        forgets.append(
            {
                "action": "forget",
                "file": local,
                "key": old_entry.key,
                "server_path": removed_server,
                "separator": separator,
                "now_digest": _values_digest(old_entry.values()),
                "operation_id": change.get("operation_id"),
                # 0.8.64 (bus 0109): why it may go without a carry line of its own.
                "carried": dict(carried) if carried is not None else None,
                "empty": _history_empty(old_entry.values(), own),
                "library": library,
                **({"fields": list(own)} if own else {}),
            }
        )

    def _key_of(
        self, client: JRiverClient, view: JRiverSettings, local: str, cache: dict[str, Any]
    ) -> int | None:
        """A local file's JRiver key (``None``: unmapped or not in JRiver), read once."""

        keys: dict[str, int | None] = cache.setdefault("target_keys", {})
        if local not in keys:
            mapping = _mapping_for(local, view.connection.mappings)
            server = None if mapping is None else map_network_path(local, (mapping,))
            entry = (
                None
                if mapping is None or server is None
                else client.entry_by_path(server, separator_for(mapping))
            )
            keys[local] = None if entry is None else entry.key
            if entry is not None and mapping is not None and server is not None:
                # 0.8.64 (T1018): where the key's file is, so the send checks it still is.
                paths: dict[int, list[str]] = cache.setdefault("target_paths", {})
                paths[entry.key] = [server, separator_for(mapping)]
        return keys[local]

    def _carried_removals(
        self, scope: str, cache: dict[str, Any]
    ) -> dict[tuple[str, str], list[dict[str, Any]]]:
        """0.8.64 (bus 0109): the removed-copy carries that still stand (applied, or left by an
        Undo) and no give-back took back, by removal receipt, the removed copy's server path and
        the JRiver library they were sent to. A key alone never says a copy was carried: JRiver
        gives a path's deleted key back, and a new library starts its keys again."""

        if "carried" not in cache:
            given = self._given_back(scope, cache)
            found: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for entry in self.journal.recent(limit=2_000):
                if entry.scope != scope or entry.state == "CANCELLED":
                    continue
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                if preview is None:
                    continue
                states = line_states(events)
                for line in preview.details.get("lines") or ():
                    number = int(line["n"])
                    source = line.get("source_path")
                    if (
                        line.get("action") != "carry"
                        or not line.get("removed_copy")
                        or not isinstance(source, str)
                        or not line.get("operation_id")
                        or states.get(number) not in _STANDING
                        or (entry.entry_id, number) in given
                    ):
                        continue
                    key = (str(line["operation_id"]), _path_key(source))
                    found.setdefault(key, []).append(
                        {"follow_up_id": entry.entry_id, "n": number, "line": line}
                    )
            cache["carried"] = found
        return dict(cache["carried"])

    def _carry_records(self, scope: str, cache: dict[str, Any]) -> list[dict[str, Any]]:
        """0.8.64 (T1018s/t): every removed-copy carry still applied in this library (applied,
        or left by an Undo), given back or not: its follow-up and line, the kept file's key, the
        plays it added, the kept entry's values just before and after it, when it was sent (the
        journal's sequence) and whether a give-back took it back. Read once per preview."""

        if "carry_records" not in cache:
            given = self._given_back(scope, cache)
            records: list[dict[str, Any]] = []
            for entry in self.journal.recent(limit=2_000):
                if entry.scope != scope or entry.state == "CANCELLED":
                    continue
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                if preview is None:
                    continue
                states = line_states(events)
                backups = line_backups(events)
                for line in preview.details.get("lines") or ():
                    number = int(line["n"])
                    if (
                        line.get("action") != "carry"
                        or not line.get("removed_copy")
                        or states.get(number) not in _STANDING
                        or number not in backups
                        or (
                            "library" in cache
                            and not _same_library(line.get("library"), cache["library"])
                        )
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
                    before = dict(backups[number]["values"])
                    replanned = backups[number].get("new")
                    after = (applied[-1].get("after") if applied else None) or (
                        {**before, **replanned}
                        if isinstance(replanned, Mapping)
                        else _expected_after(line, before)
                    )
                    records.append(
                        {
                            "id": (entry.entry_id, number),
                            "key": _path_key(str(line.get("server_path") or "")),
                            "moved": max(0, _count(after.get(PLAYS)) - _count(before.get(PLAYS))),
                            "before": {name: str(value) for name, value in before.items()},
                            "after": {name: str(value) for name, value in dict(after).items()},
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

    def _recorded_carry(
        self, scope: str, removal: str, server_path: str, cache: dict[str, Any]
    ) -> dict[str, Any] | None:
        """This removal's earlier carry for ``server_path`` in the loaded library, if any (a line
        that names only the library's name is compared by its name)."""

        if not removal:
            return None
        found = self._carried_removals(scope, cache).get((removal, _path_key(server_path)))
        return next(
            (
                item
                for item in found or ()
                if _same_library(item["line"].get("library"), cache.get("library"))
            ),
            None,
        )

    def _given_back(self, scope: str, cache: dict[str, Any]) -> frozenset[tuple[str, int]]:
        """0.8.64: the carries (follow-up, line) a restore's ``give_back`` took back, still
        standing, and (T1018u, ``cache["given_at"]``) when each give-back was sent."""

        if "given_back" not in cache:
            found: set[tuple[str, int]] = set()
            given_at: dict[tuple[str, int], int] = {}
            for entry in self.journal.recent(limit=2_000):
                if entry.scope != scope or entry.state == "CANCELLED":
                    continue
                events = self.journal.events(entry.entry_id)
                preview = latest_preview(events)
                if preview is None:
                    continue
                states = line_states(events)
                for line in preview.details.get("lines") or ():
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
                        # 0.8.64 (bus 0108): and the playlist lines whose places it gave back.
                        found.update(
                            (str(source.get("follow_up_id")), int(source["n"]))
                            for place in line.get("playlists") or ()
                            if isinstance(source := place.get("source"), Mapping)
                            and isinstance(source.get("n"), int)
                        )
            cache["given_back"] = frozenset(found)
            cache["given_at"] = given_at
        return frozenset(cache["given_back"])

    def _standing_places(
        self,
        scope: str,
        old_key: int,
        server_path: str,
        carry: Mapping[str, Any],
        local: str,
        cache: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """0.8.64 (bus 0108): the sent playlist lines of this removal (its own follow-up's, or a
        later playlist repair's for this copy) that gave the places of old entry ``old_key``
        (listed under ``server_path``) to a kept copy and still stand, the newest per playlist,
        each with the journaled order before it. JRiver can give a path's deleted key back, so a
        line of an earlier removal of the same file never counts."""

        given = self._given_back(scope, cache)
        own = self.journal.entry(str(carry["follow_up_id"]))
        found: list[dict[str, Any]] = []
        playlists: set[int] = set()
        for entry in self.journal.recent(limit=2_000):
            if entry.scope != scope or entry.state == "CANCELLED":
                continue
            if (
                entry.entry_id != carry["follow_up_id"]
                and entry.started.get("kind") != PLAYLIST_REPAIR_KIND
            ):
                continue
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            repair = (
                own is not None
                and entry.started.get("kind") == PLAYLIST_REPAIR_KIND
                and entry.sequence > own.sequence
                and any(
                    isinstance(copy, Mapping) and copy.get("path") == local
                    for copy in preview.details.get(
                        "removed_copies", entry.started.get("removed_copies")
                    )
                    or ()
                )
            )
            if entry.entry_id != carry["follow_up_id"] and not repair:
                continue
            states = line_states(events)
            backups = line_backups(events)
            for line in preview.details.get("lines") or ():
                number = int(line["n"])
                if (
                    line.get("action") != "playlist"
                    or states.get(number) not in _STANDING
                    or number not in backups
                    or (entry.entry_id, number) in given
                    or not any(int(change[1]) == old_key for change in line.get("changes") or ())
                ):
                    continue
                where = (line.get("paths") or {}).get(str(old_key))
                if not where or not _same_file(str(where[0]), server_path):
                    continue
                if int(line["playlist_id"]) in playlists:
                    continue  # an older line for this playlist: the newest one counts
                playlists.add(int(line["playlist_id"]))
                values = backups[number]["values"]
                found.append(
                    {
                        "follow_up_id": entry.entry_id,
                        "n": number,
                        "line": line,
                        "snapshot_id": str(values.get("snapshot_id") or ""),
                        "snapshot_sha256": str(values.get("sha256") or ""),
                    }
                )
        return found

    def _give_back_places(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        scope: str,
        carry: Mapping[str, Any],
        server_path: str,
        local: str,
        cache: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """0.8.64 (bus 0108): the playlists whose places the removal gave the kept copy and that
        still hold exactly what it left, and why any other keeps the kept copy."""

        old_key = carry["line"].get("source_key")
        if not isinstance(old_key, int):
            return [], []
        found = self._standing_places(scope, old_key, server_path, carry, local, cache)
        if not found:
            return [], []
        if not support.playlist_edits:
            return [], [
                {
                    "field": f"Playlist {item['line'].get('name')}",
                    "message": "Playlist edits wait until this JRiver build is verified, so the "
                    f'kept copy keeps its places in "{item["line"].get("name")}".',
                }
                for item in found
            ]
        listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
        places: list[dict[str, Any]] = []
        notes: list[dict[str, str]] = []
        for item in found:
            playlist_line = item["line"]
            name = str(playlist_line.get("name") or "")
            playlist_id = int(playlist_line["playlist_id"])

            def note(message: str, name: str = name) -> None:
                notes.append({"field": f"Playlist {name}", "message": message})

            playlist = listed.get(playlist_id)
            if playlist is None or not playlist.static:
                note(
                    f'"{name}" is gone from JRiver or is no longer a static playlist, so its '
                    "places stay."
                )
                continue
            try:
                before = self.snapshots.load(item["snapshot_id"], item["snapshot_sha256"])
                after = apply_changes(before, playlist_line["changes"])
            except (KeyError, ValueError):
                note(f'The journal\'s copy of "{name}" could not be read back, so its places stay.')
                continue
            if list(client.playlist_keys(playlist_id)) != after:
                note(
                    f'"{name}" changed in JRiver since the carry, so the kept copy keeps its '
                    "places there."
                )
                continue
            if len(places) >= MAX_GIVE_BACK_PLAYLISTS:
                note(
                    f"Too many playlists for one change, so the kept copy keeps its places in "
                    f'"{name}".'
                )
                continue
            places.append(
                {
                    "playlist_id": playlist_id,
                    "name": name,
                    "count": len(after),
                    "sha256": keys_digest(after),
                    "snapshot_id": item["snapshot_id"],
                    "snapshot_sha256": item["snapshot_sha256"],
                    "changes": [list(change) for change in playlist_line["changes"]],
                    "old_key": old_key,
                    "places": sum(
                        1 for change in playlist_line["changes"] if int(change[1]) == old_key
                    ),
                    "source": {"follow_up_id": item["follow_up_id"], "n": item["n"]},
                }
            )
        return places, notes

    def _sent_carry(
        self, scope: str, removal: str, local: str, cache: dict[str, Any]
    ) -> dict[str, Any] | None:
        """0.8.64: the sent carry of the removal ``removal`` for the removed copy ``local``
        that still stands (applied, or left by an Undo) and no give-back took back: its line,
        the kept entry's values just before and after it, and the old entry's values its
        forget backed up (``None`` when the old entry never went)."""

        given = self._given_back(scope, cache)
        for entry in self.journal.recent(limit=2_000):
            if entry.scope != scope or entry.state == "CANCELLED":
                continue
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            states = line_states(events)
            backups = line_backups(events)
            lines = list(preview.details.get("lines") or ())
            for line in lines:
                number = int(line["n"])
                if (
                    line.get("action") != "carry"
                    or not line.get("removed_copy")
                    or line.get("from_file") != local
                    or line.get("operation_id") != removal
                    or states.get(number) not in _STANDING
                    or number not in backups
                    or (entry.entry_id, number) in given
                    # 0.8.64 (bus 0109): a carry sent to another JRiver library gives nothing
                    # back here (its keys name other entries).
                    or (
                        "library" in cache
                        and not _same_library(line.get("library"), cache["library"])
                    )
                ):
                    continue
                before = dict(backups[number]["values"])
                applied = [
                    event.details
                    for event in events
                    if event.event_type == "ENTRY_APPLIED" and event.details.get("n") == number
                ]
                replanned = backups[number].get("new")
                after = (applied[-1].get("after") if applied else None) or (
                    {**before, **replanned}
                    if isinstance(replanned, Mapping)
                    else _expected_after(line, before)
                )
                forgets = [
                    backups[int(other["n"])]["values"]
                    for other in lines
                    if other.get("action") == "forget"
                    and other.get("file") == local
                    and states.get(int(other["n"])) in _STANDING
                    and int(other["n"]) in backups
                ]
                return {
                    "follow_up_id": entry.entry_id,
                    "n": number,
                    "line": line,
                    # 0.8.64 (T1018): the kept entry's key as the carry journaled it (a kept copy
                    # its own follow-up imported had none at the preview).
                    "key": backups[number].get("key"),
                    "before": before,
                    "after": dict(after),
                    "forget": dict(forgets[0]) if forgets else None,
                }
        return None

    def _plan_restored_copy(
        self,
        client: JRiverClient,
        view: JRiverSettings,
        support: JRiverSupport,
        change: Mapping[str, Any],
        restored: tuple[str, str],
        own: Sequence[str],
        *,
        later: list[Line],
        cache: dict[str, Any],
    ) -> None:
        """0.8.64: a copy Duplicates restored gives back the history its removal carried (see
        the module); planned after the copy is read again, when JRiver no longer lists it."""

        local = str(change["path"])
        server, separator = restored
        carry = self._sent_carry(view.scope, str(change.get("removal_id") or ""), local, cache)
        if carry is None:
            return  # nothing was carried from it, or it was taken back already
        line = carry["line"]
        kept_local = str(line["file"])
        carried_fields = _line_fields(line)
        fields = tuple(name for name in carried_fields if name in own)
        kept_back: list[dict[str, str]] = [
            {
                "field": name,
                "message": f"JRiver saves {name} in file tags now (or no longer lists it), so "
                "BeatNeat doesn't write it.",
            }
            for name in carried_fields
            if name not in fields
        ]
        kept_server, kept_separator = str(line["server_path"]), str(line["separator"])
        kept_entry = client.entry_by_path(kept_server, kept_separator, fields)
        kept_key = carry.get("key") if carry.get("key") is not None else line.get("key")
        if kept_entry is None or kept_entry.key != kept_key:
            later.append(
                {"action": "report", "file": kept_local, "from_file": local, "reason": "kept_gone"}
            )
            return
        names = (*HISTORY_NAMES, *fields)
        fresh = _entry_history_values(None, fields)
        before = {name: str(carry["before"].get(name, fresh[name])) for name in names}
        after = {name: str(carry["after"].get(name, fresh[name])) for name in names}
        now = _entry_history_values(kept_entry, fields)
        # T1018s: give-backs onto one kept entry chain in one preview, as carries do (each starts
        # from what the line before leaves), and this carry's own share comes off while the entry
        # still holds the shares of the other carries standing on it.
        projected: dict[str, dict[str, str]] = cache.setdefault("projected", {})
        kept_path = _path_key(kept_server)
        prior = projected.get(kept_path)
        if prior is not None:
            now = {name: str(prior.get(name, value)) for name, value in now.items()}
        giving: set[tuple[str, int]] = cache.setdefault("giving_back", set())
        chain = _carry_chain(
            self._carry_records(view.scope, cache),
            kept_path,
            (str(carry["follow_up_id"]), int(carry["n"])),
            giving,
        )
        # T1018t: the kept entry's own plays from before any carry count too, and a value an
        # earlier carry put there and that was taken back goes back to what it replaced.
        own_plays = max(0, _count(before.get(PLAYS)) - chain.earlier_plays)
        new, reasons = _give_back(
            before,
            after,
            now,
            fields,
            others=own_plays + chain.standing_plays,
            walk=chain.walk,
            standing=chain.standing,
            newer=chain.newer,
        )
        kept_back.extend(reasons)
        forget = carry["forget"]
        # What the old entry held, to put back what it lost: the forget's backup when it went;
        # else (Keep) what it held at the carry (0.8.64, bus 0110: an import may read a field
        # saved in file tags from the file again).
        source = carry["line"].get("source_now")
        held = forget if forget is not None else source if isinstance(source, Mapping) else None
        put_back = (
            None if held is None else {name: str(held.get(name, fresh[name])) for name in names}
        )
        targets = (
            put_back
            if put_back is not None
            else {
                **after,
                PLAYS: str(max(0, _count(after[PLAYS]) - _count(before[PLAYS]))),
            }
        )
        old_entry = client.entry_by_path(server, separator, fields)
        if old_entry is None and put_back is None:
            later.append(
                {
                    "action": "report",
                    "file": kept_local,
                    "from_file": local,
                    "reason": "old_entry_gone",
                }
            )
            return
        if old_entry is not None:
            # The old entry must hold what it gets back (a new entry gets it put back first).
            old_now = _entry_history_values(old_entry, fields)
            for name in names:
                if new[name] == now[name] or _holds(name, old_now[name], targets[name]):
                    continue
                if put_back is not None and old_now[name] == fresh[name]:
                    continue
                new[name] = now[name]
                kept_back.append(
                    {
                        "field": name,
                        "message": "The restored copy's JRiver entry no longer holds its "
                        f"{_FIELD_WORDS.get(name, name)}, so the kept copy keeps it.",
                    }
                )
        order = {name: index for index, name in enumerate(names)}
        kept_back.sort(key=lambda item: order.get(item["field"], len(order)))
        # 0.8.64 (bus 0108): its playlist places go back too, where the playlist still holds
        # exactly what the removal left it.
        places, place_notes = self._give_back_places(
            client, support, view.scope, carry, server, local, cache
        )
        kept_back.extend(place_notes)
        # T1018w: with nothing to write on the kept entry, the line still goes (and is
        # journaled), so the carry counts as taken back for a later give-back; it writes nothing.
        nothing = new == now and not places
        later.append(
            {
                "action": "give_back",
                "file": kept_local,
                "from_file": local,
                "key": kept_entry.key,
                "server_path": kept_server,
                "separator": kept_separator,
                "old_server_path": server,
                "old_separator": separator,
                "carry": {"follow_up_id": carry["follow_up_id"], "n": carry["n"]},
                "now": now,
                "new": new,
                "old_values": put_back,
                "old_targets": targets,
                "playlists": places,
                "not_reversed": kept_back,
                "operation_id": change.get("operation_id"),
                **({"fields": list(fields)} if fields else {}),
                **({"nothing_to_change": True} if nothing else {}),
            }
        )
        projected[kept_path] = {**now, **new}
        giving.add((str(carry["follow_up_id"]), int(carry["n"])))

    def _left_short(self, entry: JournalEntry, *, every: bool = False) -> list[_LeftShort]:
        """0.9.9: the playlists that this send or its Undo began to rebuild and didn't finish
        (``every``: all that it names)."""

        found: list[_LeftShort] = []
        if entry.started.get("server") != SERVER:
            return found
        events = self.journal.events(entry.entry_id)
        preview = latest_preview(events)
        if preview is None or (entry.state in {"UNDONE", "CANCELLED"} and not every):
            return found
        states = line_states(events)
        undoing = {
            (event.details.get("rebuilding"), event.details.get("playlist_id"))
            for event in events
            if event.event_type == "UNDO_STARTED"
        }
        for line in preview.details.get("lines") or ():
            number = int(line["n"])
            state = states.get(number)
            playlists = [line] if line.get("action") == "playlist" else line.get("playlists")
            for item in playlists or ():
                playlist_id = int(item["playlist_id"])
                if (
                    every
                    or state == "ENTRY_BACKUP"
                    or (
                        (number, playlist_id) in undoing
                        and state not in {"ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"}
                    )
                ):
                    name = str(item.get("name") or "")
                    found.append(
                        _LeftShort(playlist_id, name, line, preview.details.get("library"))
                    )
        return found

    def short_playlists(self) -> list[str]:
        """0.9.9: the names of the playlists that BeatNeat left short, whatever address JRiver had
        then (no network)."""

        names = [
            short.name
            for entry in self.journal.interrupted_entries()
            for short in self._left_short(entry)
        ]
        return list(dict.fromkeys(names))

    def short_lines(self) -> dict[str, frozenset[int]]:
        """0.9.9: the journaled lines that left a playlist short, by follow-up."""

        return {
            entry.entry_id: frozenset(int(short.line["n"]) for short in self._left_short(entry))
            for entry in self.journal.interrupted_entries()
        }

    def former_repairs(self) -> frozenset[str]:
        """0.9.9: the playlist repairs under another JRiver address that left a playlist short, or
        that went on or were undone under this one: their Undo belongs here too."""

        scope = self.view().scope
        short = [entry for entry in self.journal.interrupted_entries() if self._left_short(entry)]
        return frozenset(
            str(entry.started.get("repair_id") or "")
            for entry in (*short, *self.journal.entries_at(scope))
            if entry.scope != scope and entry.started.get("kind") == PLAYLIST_REPAIR_KIND
        )

    def _crosses_over(self, entry: JournalEntry, scope: str) -> bool:
        """0.9.9: whether an Undo of another address may run here, once it is proven that this is
        the same library."""

        return (
            bool(self._left_short(entry))
            or entry.started.get("repair_id") in self.former_repairs()
            or any(item.entry_id == entry.entry_id for item in self.journal.entries_at(scope))
        )

    def unfinished_playlists(
        self, client: JRiverClient, listed: Sequence[JRiverPlaylist], library: str | None
    ) -> dict[int, str]:
        """0.9.9: which of the ``listed`` playlists a send or an Undo began to rebuild and didn't
        finish. Songs can be missing there, and only the journal of that change has them: a new
        change would keep the short list as the old order. Continue or Undo of that change fills
        them. JRiver's address may have changed since: then the playlist's id and name, or the
        files that the journal names, say whether it is this one. In doubt the playlist
        counts."""

        scope = self.view().scope
        found: dict[int, str] = {}
        for entry in self.journal.interrupted_entries():
            for short in self._left_short(entry):
                if entry.scope == scope:
                    found[short.playlist_id] = short.name
                    continue
                same = _known_library(short.library, library)
                for item in listed:
                    by_id, by_name = item.playlist_id == short.playlist_id, item.name == short.name
                    if not item.static or not (by_id or by_name) or (same and not by_id):
                        continue
                    if (same is not False and by_id and by_name) or _names_files(
                        client, short.line
                    ):
                        found[item.playlist_id] = item.name
        return found

    def _moved_refusal(self, client: JRiverClient, entries: Iterable[JournalEntry]) -> str:
        """0.9.9: why a change of another address can't go on or be undone here ("" when it can):
        this JRiver has to list the playlist by its id and name, and a file that the journal
        names under its key. Its library's name and path prove nothing: two computers with the
        same Windows account name have the same ones. Every playlist that is short has to match;
        when none is, one of the same repair is enough."""

        scope = self.view().scope
        moved = [entry for entry in entries if entry.scope != scope]
        if not moved:
            return ""
        short = [item for entry in moved for item in self._left_short(entry)]
        named = short or [
            item
            for entry in moved
            for sent in self._sent_together(entry)
            for item in self._left_short(sent, every=True)
        ]
        listed = {item.playlist_id: item.name for item in client.playlists() if item.static}
        said = "JRiver had another address when this was sent"
        for item in named:
            same = listed.get(item.playlist_id) == item.name and _names_files(client, item.line)
            if same and not short:
                return ""
            if not same and short:
                said = (
                    f'BeatNeat left "{item.name}" without some of its songs when JRiver had '
                    "another address"
                )
                break
        else:
            if short:
                return ""
        return (
            f"{said}, and BeatNeat can't tell whether this is the same JRiver library. Nothing was "
            "changed. Load that library, or set JRiver's former address in Settings, then try "
            "again."
        )

    def _sent_together(self, entry: JournalEntry) -> list[JournalEntry]:
        """0.9.9: the follow-ups of the entry's repair; any other change stands alone."""

        repair = entry.started.get("repair_id")
        if entry.started.get("kind") != PLAYLIST_REPAIR_KIND or not repair:
            return [entry]
        return [
            item
            for item in self.journal.entries_of_kind(PLAYLIST_REPAIR_KIND, scope=entry.scope)
            if item.started.get("repair_id") == repair
        ]

    def _plan_playlists(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        moves: Mapping[int, int | None],
        plan: _Plan,
        cache: dict[str, Any],
    ) -> None:
        """0.8.64: each static playlist that holds a removed copy's old entry gives those places
        to the kept copy at the same positions (never a second copy). A Smartlist is a rule: it
        is listed and never read or edited."""

        if not moves:
            return
        if "playlists" not in cache:
            cache["playlists"] = client.playlists()
            cache["playlist_keys"] = {}
            cache["unfinished"] = self.unfinished_playlists(
                client, cache["playlists"], cache.get("library")
            )
        listed: Sequence[JRiverPlaylist] = cache["playlists"]
        keys_by_playlist: dict[int, tuple[int, ...] | None] = cache["playlist_keys"]
        full = False
        for playlist in listed:
            if not playlist.static:
                continue
            if playlist.playlist_id in cache["unfinished"]:
                plan.add(
                    {
                        "action": "report",
                        "file": playlist.name,
                        "playlist_id": playlist.playlist_id,
                        "reason": "playlist_unfinished",
                    }
                )
                continue
            if playlist.playlist_id not in keys_by_playlist:
                try:
                    keys_by_playlist[playlist.playlist_id] = client.playlist_keys(
                        playlist.playlist_id
                    )
                except JRiverError:
                    keys_by_playlist[playlist.playlist_id] = None
            keys = keys_by_playlist[playlist.playlist_id]
            if keys is None:
                plan.add(
                    {
                        "action": "report",
                        "file": playlist.name,
                        "playlist_id": playlist.playlist_id,
                        "reason": "playlist_unreadable",
                    }
                )
                continue
            held = set(keys)
            targets = {old: target for old, target in moves.items() if old in held}
            if not targets:
                continue
            if any(target is None for target in targets.values()):
                plan.add(
                    {
                        "action": "report",
                        "file": playlist.name,
                        "playlist_id": playlist.playlist_id,
                        "reason": "target_not_in_jriver",
                    }
                )
            changes = plan_changes(keys, targets)
            if not changes:
                continue
            report = {
                "action": "report",
                "file": playlist.name,
                "playlist_id": playlist.playlist_id,
                "places": len(changes),
            }
            if not support.playlist_edits:
                plan.add({**report, "reason": "edit_not_verified"})
                continue
            line: Line = {
                "action": "playlist",
                "file": playlist.name,
                "playlist_id": playlist.playlist_id,
                "name": playlist.name,
                "count": len(keys),
                "sha256": keys_digest(keys),
                "changes": [list(change) for change in changes],
                # Where each removed copy's old entry is listed: its Undo checks the entry is
                # in the library by a search of that file name.
                "paths": {
                    str(change[1]): plan.paths[change[1]]
                    for change in changes
                    if change[1] in plan.paths
                },
                # 0.8.64 (T1018): each kept copy's key and its file, checked again at the send.
                "targets": {
                    str(change[2]): cache.get("target_paths", {})[change[2]]
                    for change in changes
                    if change[2] is not None and change[2] in cache.get("target_paths", {})
                },
            }
            if full or len(plan.lines) >= (MAX_LINES_PER_FOLLOW_UP - 10):
                # Too much for one exact preview: Repair JRiver playlists takes the rest.
                full = True
                plan.add({**report, "reason": "too_many_playlists"})
                continue
            plan.add(line)
        smartlists = [playlist.name for playlist in listed if playlist.kind == "Smartlist"]
        if smartlists:
            plan.add(
                {
                    "action": "report",
                    "file": "",
                    "reason": "smartlists_not_edited",
                    "playlists": smartlists[:50],
                    "note": SMARTLIST_NOTE,
                }
            )

    def queue_removed_copies(self, copies: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """0.8.64: put removed copies back on the waiting list (after a playlist repair moved
        their places, so the same previewed, separately confirmed step can remove their old
        entries). Each copy is ``{"path", "kept_path", "playlist_target", "destination",
        "operation_id"}``; a copy whose removal already waits is left out. No network."""

        view = self.view()
        if not view.connection.enabled or not view.configured or view.old_entries != "remove":
            return {"status": "not_queued", "follow_up_ids": [], "change_count": 0}
        with self._lock:
            open_receipts = self._open_receipts(view.scope)
            changes = []
            for copy in copies:
                receipt = str(copy.get("operation_id") or "")
                if receipt in open_receipts:
                    continue
                history_target = (
                    copy.get("kept_path")
                    if view.user_data_target == "same_class"
                    else copy.get("playlist_target") or copy.get("kept_path")
                )
                if not isinstance(history_target, str) or not history_target:
                    continue
                changes.append(
                    (
                        receipt,
                        {
                            "kind": "removed_copy",
                            "path": str(copy["path"]),
                            "kept_path": history_target,
                            "target_reason": view.user_data_target,
                            "playlist_target": copy.get("playlist_target") or copy.get("kept_path"),
                            "destination": copy.get("destination"),
                            "operation_id": receipt,
                            "carry": view.carry_user_data != "off",
                            "after_repair": True,
                        },
                    )
                )
                open_receipts.add(receipt)
            started = []
            for start in range(0, len(changes), MAX_REMOVED_COPIES_PER_FOLLOW_UP):
                chunk = changes[start : start + MAX_REMOVED_COPIES_PER_FOLLOW_UP]
                count = len(chunk)
                started.append(
                    self.journal.start(
                        view.scope,
                        f"{LABEL}: {count:,} {'change' if count == 1 else 'changes'} waiting.",
                        {
                            "server": SERVER,
                            "receipts": [receipt for receipt, _item in chunk if receipt],
                            "changes": [item for _receipt, item in chunk],
                        },
                    )
                )
        return {
            "status": "waiting" if started else "no_changes",
            "follow_up_ids": [event.entry_id for event in started],
            "change_count": len(changes),
        }

    # ---- 3. send, with the verified backup ----------------------------------------------------
    def _unlocked_send(
        self,
        confirmation_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        automatic: bool = False,
        continuing: bool = False,
    ) -> dict[str, Any]:
        """Send the previewed follow-ups of one confirmation; a stopped one continues at its
        first unfinished entry (an operation run's Continue sends the same confirmation)."""

        view = self.view()
        entries = self._with_confirmations({confirmation_id}, moved=not automatic)
        if not entries:
            raise FollowUpRefused("Preview the JRiver changes again: that preview is not current.")
        return self._run(
            view,
            entries,
            is_cancelled=is_cancelled,
            progress=progress,
            automatic=automatic,
            continuing=continuing,
        )

    def _with_confirmations(
        self, confirmations: AbstractSet[str], *, moved: bool
    ) -> list[JournalEntry]:
        """The open follow-ups of these confirmations. 0.9.9: also under another address
        (``moved``) when they left a playlist short there; ``_run`` makes sure that this is the
        same library. BeatNeat never continues those on its own."""

        scope = self.view().scope
        found = [
            entry
            for entry in self.journal.open_entries()
            if entry.started.get("server") == SERVER
            and (preview := latest_preview(self.journal.events(entry.entry_id))) is not None
            and preview.details.get("confirmation_id") in confirmations
        ]
        here = [entry for entry in found if entry.scope == scope]
        former = [entry for entry in found if entry.scope != scope]
        return [
            *here,
            *(former if moved and any(self._left_short(entry) for entry in former) else ()),
        ]

    def _unlocked_continue_stopped(
        self,
        follow_up_ids: Sequence[str] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        automatic: bool = False,
    ) -> dict[str, Any]:
        """Continue stopped batches at their first unfinished entry."""

        view = self.view()
        confirmations: set[str] = set()
        for entry in self.journal.open_entries(None if follow_up_ids else view.scope):
            if (
                entry.state not in RESUMABLE
                or entry.started.get("server") != SERVER
                or (follow_up_ids is not None and entry.entry_id not in follow_up_ids)
            ):
                continue
            if automatic and entry.started.get("kind") in _OWN_CONFIRMATION:
                continue  # a stopped playlist repair or copy continues from its own run only
            preview = latest_preview(self.journal.events(entry.entry_id))
            if preview is not None and isinstance(preview.details.get("confirmation_id"), str):
                confirmations.add(preview.details["confirmation_id"])
        if not confirmations:
            return {"status": "no_changes", "follow_ups": []}
        # The stopped batch and the follow-ups previewed with it go on together.
        entries = self._with_confirmations(confirmations, moved=bool(follow_up_ids))
        if not entries:
            return {"status": "no_changes", "follow_ups": []}
        return self._run(
            view,
            entries,
            is_cancelled=is_cancelled,
            progress=progress,
            automatic=automatic,
            continuing=True,
        )

    def _run(
        self,
        view: JRiverSettings,
        entries: Sequence[JournalEntry],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        automatic: bool,
        continuing: bool,
    ) -> dict[str, Any]:
        plans = []
        total = 0
        for entry in entries:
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
                raise FollowUpRefused("That JRiver preview expired. Preview the changes again.")
            lines = [
                line for line in preview.details.get("lines") or () if line["action"] != "report"
            ]
            plans.append((entry, events, lines))
            total += len(lines)
        try:
            client = self.client(view)
            alive = client.alive()
            if (
                automatic
                and total
                and not support_for(alive.version, alive.version_text).field_changes
            ):
                return {"status": "on_request", "reason": "build_not_verified"}
            if total:
                client.login()
        except MediaServerRequestError as error:
            if any(entry.state in RESUMABLE for entry in entries):
                # Continue of a paused batch while JRiver still doesn't answer: it stays paused.
                return {"status": "paused", "follow_ups": [], **_self_pause(_reason(error))}
            return {"status": "waiting", "reason": _reason(error), "follow_ups": []}
        if total and client.read_only:
            return {"status": "waiting", "reason": "connection_read_only", "follow_ups": []}
        # 0.8.64 (bus 0109, 0110): keys are a library's own: changes previewed in one JRiver
        # library are never sent to another, nor while two libraries can't be told apart.
        try:
            library = client.library() if total else JRiverLibrary(None)
        except MediaServerRequestError as error:
            if any(entry.state in RESUMABLE for entry in entries):
                return {"status": "paused", "follow_ups": [], **_self_pause(_reason(error))}
            return {"status": "waiting", "reason": _reason(error), "follow_ups": []}
        if total and library.ambiguous is not None:
            return {
                "status": "waiting",
                "reason": "library_ambiguous",
                "message": _ambiguous(library.ambiguous),
                "follow_ups": [],
            }
        # 0.9.9: a change of another address needs a proof that this is still the same library.
        try:
            refusal = self._moved_refusal(client, [plan[0] for plan in plans])
        except MediaServerRequestError as error:
            return {"status": "paused", "follow_ups": [], **_self_pause(_reason(error))}
        if refusal:
            return {
                "status": "waiting",
                "reason": "library_changed",
                "message": refusal,
                "follow_ups": [],
            }
        for entry, _events, _lines in plans:
            if entry.scope != view.scope and entry.state in RESUMABLE:
                self.journal.append(
                    entry.entry_id,
                    entry.scope,
                    "STOPPED",
                    "JRiver has another address now, and it is the same library.",
                    {"reason": "address_changed", "address": view.scope},
                )
        if total and any(
            (preview := latest_preview(events)) is not None
            and "library" in preview.details
            and not _same_library(preview.details.get("library"), library.identity)
            for entry, events, _lines in plans
            if entry.scope == view.scope
        ):
            return {
                "status": "waiting",
                "reason": "library_changed",
                "message": "JRiver has another library loaded than when these changes were "
                "previewed. Load that library, or preview them again.",
                "follow_ups": [],
            }
        support = support_for(alive.version, alive.version_text)
        if not support.field_changes and any(
            _changes_entries(line) for _entry, _events, lines in plans for line in lines
        ):
            # A newer version than tested, or a build without the flag: the changes wait.
            return {
                "status": "waiting",
                "reason": "version_not_tested" if support.state == "untested" else "no_flag",
                "version": support.document(),
                "follow_ups": [],
            }
        # 0.8.64: the own fields the preview's lines give, checked against JRiver's field list
        # again for this session (a field JRiver now saves in tags is refused).
        named = sorted(
            {name for _e, _v, lines in plans for line in lines for name in _line_fields(line)}
        )
        try:
            allowed = frozenset(client.own_fields(named).allowed) if named else frozenset()
        except MediaServerRequestError as error:
            return {"status": "waiting", "reason": _reason(error), "follow_ups": []}
        context = _SendContext(client, allowed)
        done = 0
        results = []
        paused: Mapping[str, Any] | None = None
        for entry, events, lines in plans:
            base = done
            outcome = self._run_one(
                view,
                client,
                support,
                entry,
                events,
                lines,
                is_cancelled=is_cancelled,
                progress=_offset_progress(progress, base, total),
                context=context,
            )
            done += outcome["done_count"]
            results.append(outcome)
            if outcome["status"] == "paused":
                paused = outcome
                break
        statuses = {item["status"] for item in results}
        status = (
            "paused"
            if paused is not None
            else "completed"
            if statuses <= {"completed"}
            else "partial"
        )
        result: dict[str, Any] = {
            "status": status,
            "follow_ups": results,
            "done_count": done,
            "line_count": total,
            "version": support.document(),
            "undo": {
                "operation": UNDO_OPERATION,
                "follow_up_ids": [item["follow_up_id"] for item in results],
            },
        }
        if paused is not None and paused.get("reason") != "paused":
            # JRiver cut the send off: the run pauses itself, with the reason in plain words.
            result.update(
                _self_pause(str(paused.get("reason") or ""), str(paused.get("message") or ""))
            )
            if progress is not None:
                progress(done, total, str(result["message"]))
        return result

    def _run_one(
        self,
        view: JRiverSettings,
        client: JRiverClient,
        support: JRiverSupport,
        entry: JournalEntry,
        events: Sequence[JournalEvent],
        lines: Sequence[Line],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int], None] | None,
        context: _SendContext | None = None,
    ) -> dict[str, Any]:
        scope = entry.scope  # 0.9.9: its own journal, also when JRiver's address changed since
        follow_up = entry.entry_id
        state = line_states(events)
        backups = line_backups(events)
        context = context or _SendContext(client, frozenset())
        context.states = state
        context.follow_up_id = follow_up
        context.scope = scope
        counts = {"applied": 0, "refused": 0, "failed": 0}
        done = 0
        # 0.8.64 (bus 0122): the changes put back on the waiting list in this send.
        waiting: list[str] = []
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
                    "Paused before the next JRiver entry. Continue picks up here.",
                    {"at": number, "reason": "stopped"},
                )
                return _outcome(follow_up, "paused", counts, done, reason="paused")

            def pause(
                message: str, reason: str, number: int = number, done: int = done
            ) -> dict[str, Any]:
                self.journal.append(
                    follow_up, scope, "STOPPED", message, {"at": number, "reason": reason}
                )
                return _outcome(follow_up, "paused", counts, done, reason=reason)

            def backup(
                values: Mapping[str, str],
                key: int,
                extra: Mapping[str, Any] | None = None,
                number: int = number,
            ) -> None:
                # The verified backup: journaled and read back before the change is sent.
                if number in backups:
                    return
                stored = self.journal.append(
                    follow_up,
                    scope,
                    "ENTRY_BACKUP",
                    "Read just before the change.",
                    {"n": number, "key": key, "values": dict(values), **(extra or {})},
                )
                backups[number] = stored.details
                state[number] = "ENTRY_BACKUP"

            try:
                if _line_matches_mappings(line, view.connection.mappings):
                    try:
                        result, details = self._send_line(
                            client, support, line, backup, backups.get(number), context
                        )
                    except JRiverTokenRefused:
                        # JRiver asked for a new log-in (an expired token, or a log-in without
                        # credentials from this computer turned its one token anonymous): the
                        # change was not applied and the client logged in again. Read the
                        # entry again and decide, once.
                        result, details = self._send_line(
                            client, support, line, backup, backups.get(number), context
                        )
                else:
                    result, details = (
                        "refused",
                        {
                            "message": "The folder mapping changed. Preview again.",
                            "reason": "changed",
                        },
                    )
            except JRiverTokenRefused:
                # Refused for a new log-in again: nothing more of this entry was applied, and its
                # backup stays. Continue reads it again and sends the rest.
                return pause(
                    "JRiver refused the sign-in twice during this entry (another program on "
                    "this computer may have signed in to JRiver without a password). Paused; "
                    "Continue picks up at this entry.",
                    "token_refused",
                )
            except ValueError:
                # 0.8.64 (bus 0124): a value the client refuses before sending it: the line
                # fails in plain words, and its journaled backup stays for Undo.
                result, details = (
                    "failed",
                    {"message": "BeatNeat couldn't send one of the values to JRiver."},
                )
            except MediaServerRequestError as error:
                if isinstance(error, JRiverError) and not error.reason and error.status != 401:
                    result, details = "failed", {"message": str(error)}
                else:
                    return pause(_NO_ANSWER, _reason(error))
            if result != "applied" and number in backups:
                # 0.9.9: a playlist that BeatNeat cleared itself is filled before its line ends.
                try:
                    short = self._fill_short(client, support, line, backups[number])
                except MediaServerRequestError as error:
                    if not isinstance(error, JRiverError) or error.reason or error.status == 401:
                        return pause(_NO_ANSWER, _reason(error))
                    short = [str(line.get("name") or "")]
                context.playlists_changed()
                if short:
                    outcome = pause(_short_words(short[0]), "playlist_short")
                    return {**outcome, "message": _short_words(short[0])}
            event = {"applied": "ENTRY_APPLIED", "refused": "ENTRY_REFUSED"}.get(
                result, "ENTRY_FAILED"
            )
            # 0.8.64 (bus 0122): JRiver doesn't list the file yet: the change goes back on the
            # waiting list (journaled, so it survives a restart) and goes once it does.
            if (
                result == "refused"
                and details.get("reason") in _WAITS_FOR_LISTING
                and self._wait_again(entry, line, waiting)
            ):
                details["message"] = (
                    "JRiver doesn't list the new file yet. The change waits and goes once JRiver "
                    "lists it."
                )
                details["reason"] = "waiting"
            message = str(details.pop("message", event))
            self.journal.append(follow_up, scope, event, message, {**details, "n": number})
            state[number] = event
            counts[result if result in counts else "failed"] += 1
            done += 1
            if progress is not None:
                progress(done)
        self.journal.append(
            follow_up,
            scope,
            "COMPLETED",
            f"{LABEL}: {counts['applied']:,} done, {counts['refused']:,} refused, "
            f"{counts['failed']:,} failed.",
            counts,
        )
        status = "completed" if not counts["refused"] and not counts["failed"] else "partial"
        return _outcome(
            follow_up, status, counts, done, extra={"waiting": waiting} if waiting else None
        )

    def _wait_again(self, entry: JournalEntry, line: Mapping[str, Any], waiting: list[str]) -> bool:
        """0.8.64 (bus 0122): put the change behind ``line`` back on the waiting list, as a new
        follow-up with the same change (its recorded fields included, so a put-back the import
        needs isn't lost), so the next preview plans it again (reusing the removed copies'
        waiting list, ``queue_removed_copies``). Once per change and send."""

        names = {str(line.get("file")), str(line.get("from_file"))}
        changes = [
            dict(change)
            for change in entry.started.get("changes") or ()
            if str(change.get("path")) in names or str(change.get("kept_path")) in names
        ]
        fresh = [change for change in changes if str(change.get("path")) not in waiting]
        if not fresh:
            return bool(changes)
        waiting.extend(str(change.get("path")) for change in fresh)
        count = len(fresh)
        self.journal.start(
            entry.scope,
            f"{LABEL}: {count:,} {'change' if count == 1 else 'changes'} waiting for JRiver to "
            "list the file.",
            {
                "server": SERVER,
                "receipts": list(entry.started.get("receipts") or ()),
                "changes": fresh,
                "waits_since": {"follow_up_id": entry.entry_id, "n": int(line["n"])},
            },
        )
        return True

    def _send_line(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Line,
        backup: Callable[..., None],
        saved: Mapping[str, Any] | None,
        context: _SendContext | None = None,
    ) -> tuple[str, dict[str, Any]]:
        action = line["action"]
        context = context or _SendContext(client, frozenset())
        if action == "import":
            return self._send_import(client, support, line, backup, saved, context)
        if action == "playlist":
            return self._send_playlist(client, support, line, backup, saved, context)
        fields = _line_fields(line)
        if not set(fields) <= context.allowed:
            return "refused", {
                "message": "One of your own JRiver fields can no longer be written (JRiver "
                "saves it in file tags now, or no longer lists it). Preview again.",
                "reason": "field_not_allowed",
            }
        if action == "forget":
            return self._send_forget(client, support, line, backup, saved, context)
        if action == "give_back":
            return self._send_give_back(client, support, line, backup, saved, context)

        key = saved["key"] if saved is not None else line.get("key")
        if key is None:
            found = client.entry_by_path(str(line["server_path"]), str(line["separator"]))
            if found is None:
                return "refused", {
                    "message": "JRiver has no entry for the new file yet.",
                    "reason": "not_imported",
                }
            key = found.key
        current = client.entry(int(key), fields)
        if current is None or current.key != key:
            return "refused", {"message": "The entry is gone from JRiver.", "reason": "gone"}
        if action == "carry" and not _listed(
            client, int(key), str(line["server_path"]), str(line["separator"])
        ):
            # File/GetInfo still answers for a removed entry: only a search says it is listed.
            return "refused", {"message": "The entry is gone from JRiver.", "reason": "gone"}
        replanned = saved.get("new") if saved is not None else None
        if saved is not None:
            before = saved["values"]
            after_values = (
                {**before, **replanned}
                if isinstance(replanned, Mapping)
                else _expected_after(line, before)
            )
            if current.values() == after_values:
                return "applied", {
                    "message": "Verified the change already sent to JRiver.",
                    "key": current.key,
                    "after": after_values,
                }
            # Cut off between two fields: the rest is sent below. Anything else is a change
            # made in JRiver meanwhile.
            if not _between(current.values(), before, after_values, tuple(before)):
                return "refused", {
                    "message": "The entry changed during the interrupted send. Preview again.",
                    "reason": "changed",
                    "key": current.key,
                }

        if action == "point":
            if _same_file(current.filename, str(line["new"])):
                return "applied", {
                    "message": "The entry already names the new file.",
                    "key": current.key,
                    "after": current.values(),
                }
            if not _same_file(current.filename, str(line["now"])):
                return "refused", {
                    "message": "The entry changed since the preview. Preview again.",
                    "reason": "changed",
                    "key": current.key,
                }
            separator = "\\" if "\\" in str(line["new"]) else "/"
            source = client.entry_by_path(current.filename, separator)
            if source is None or source.key != current.key:
                return "refused", {
                    "message": "JRiver could not confirm the original file. Preview again.",
                    "reason": "changed",
                    "key": current.key,
                }
            if client.entry_by_path(str(line["new"]), separator) is not None:
                return "refused", {
                    "message": "JRiver already lists the new file. Preview again.",
                    "reason": "changed",
                    "key": current.key,
                }
            backup(current.values(), current.key)
            client.set_fields(current.key, {FILENAME: str(line["new"])}, support)
            after = client.entry(current.key)
            if (
                after is None
                or after.key != key
                or not _same_file(after.filename, str(line["new"]))
            ):
                return "failed", {
                    "message": "JRiver did not keep the new file name.",
                    "key": current.key,
                }
            return "applied", {
                "message": "Pointed at the new file name.",
                "key": current.key,
                "after": after.values(),
            }
        server_path = str(line["server_path"])
        if not _same_file(current.filename, server_path):
            return "refused", {
                "message": "The entry no longer names the previewed file. Preview again.",
                "reason": "changed",
                "key": current.key,
            }
        now = _entry_history_values(current, fields)
        wanted = {
            name: str(value)
            for name, value in (
                replanned if isinstance(replanned, Mapping) else line["new"]
            ).items()
        }
        if (
            saved is None
            and action == "carry"
            and line.get("key") is None
            and now != line["now"]
            and isinstance(line.get("history"), Mapping)
        ):
            # 0.8.64 (T1018): the kept entry is the one this send's import made, which may have
            # read a rating from the file: the carry is planned again against it.
            replanned = _replanned_carry(line, now, fields)
            wanted = dict(replanned)
        if now == wanted:
            return "applied", {
                "message": "The entry already has its history.",
                "key": current.key,
                "after": current.values(),
            }
        # A send cut off part-way was checked against its backup above.
        if saved is None and now != line["now"] and replanned is None:
            return "refused", {
                "message": "The entry changed since the preview. Preview again.",
                "reason": "changed",
                "key": current.key,
            }
        backup(
            current.values(),
            current.key,
            {"new": dict(replanned)} if isinstance(replanned, Mapping) else None,
        )
        remaining = {name: value for name, value in wanted.items() if now[name] != value}
        client.set_fields(current.key, remaining, support)
        after = client.entry(current.key, fields)
        if after is None or after.key != key or not _same_file(after.filename, server_path):
            return "failed", {"message": "JRiver did not answer after the change.", "key": key}
        kept = _entry_history_values(after, fields)
        missing = sorted(name for name in wanted if kept[name] != wanted[name])
        if missing and set(missing) <= {LAST_PLAYED}:
            # Whether Last Played can be set is to confirm on a real install.
            return "applied", {
                "message": "Rating and plays carried; JRiver kept its own last played time.",
                "key": current.key,
                "after": after.values(),
                "not_set": missing,
            }
        if missing:
            return "failed", {
                "message": "JRiver did not keep the history.",
                "key": current.key,
                "after": after.values(),
                "not_set": missing,
            }
        return "applied", {
            "message": "Ratings and plays carried.",
            "key": current.key,
            "after": after.values(),
        }

    def _send_import(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Line,
        backup: Callable[..., None],
        saved: Mapping[str, Any] | None,
        context: _SendContext,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64 (bus 0120): JRiver reads one file again (never its folder). MC 34.0.71 then
        reads the file's Rating, and every field it saves in tags where the file has that tag;
        nothing else in the folder changes. So the entry's Rating and tag fields are read and
        journaled just before the import, and after it each one the write did not set
        (``fields_set``) is put back where JRiver now reads another value, one field per call
        with the "don't touch the file" flag, and read back. A tag field is put back only on a
        build in ``VERIFIED_TAG_FIELD_BUILDS``: on another, the file isn't read again. Bus
        0124: nor is it where a value of a field the write didn't set couldn't be put back. A
        file JRiver doesn't list yet is added (there is nothing to put back)."""

        server, separator = str(line["server_path"]), str(line["separator"])
        if self._is_folder(str(line["file"])):
            # 0.8.64 (T1018): JRiver reads one file, never a folder that took its name since.
            return "refused", {
                "message": "That file is a folder now. Nothing was imported; preview again.",
                "reason": "changed",
            }
        fields_set = frozenset(str(name) for name in line.get("fields_set") or ())
        extra = _tag_extra(context.tag_fields())
        names = (RATING, *extra)
        current = client.entry_by_path(server, separator)
        if current is None and saved is None:
            if line.get("key") is not None:
                return "refused", {
                    "message": "JRiver no longer lists the entry for this file. Preview again.",
                    "reason": "gone",
                }
            client.import_file(server)
            added = client.entry_by_path(server, separator)
            if added is None:
                return "refused", {
                    "message": "JRiver doesn't list the file yet. It waits and goes once JRiver "
                    "lists it.",
                    "reason": "not_listed",
                }
            return "applied", {
                "message": "JRiver added the file.",
                "key": added.key,
                "added": True,
            }
        if saved is None and current is not None and line.get("key") is None:
            # JRiver's own Auto-Import listed the new file meanwhile: it read the file itself,
            # and there is nothing of JRiver's to put back on a new entry.
            return "applied", {
                "message": "JRiver already lists the file (its Auto-Import read it).",
                "key": current.key,
                "added": True,
            }
        if current is None or (line.get("key") is not None and current.key != line["key"]):
            return "refused", {
                "message": "JRiver's entry for this file changed since the preview. Preview again.",
                "reason": "changed",
            }
        if saved is None:
            before, unsafe = _held_values(client, current.key, names, fields_set)
            if unsafe:
                return "refused", {
                    "message": _unsafe_message(unsafe),
                    "reason": "put_back_unsafe",
                    "fields": unsafe,
                    "key": current.key,
                }
            shown = line.get("now")
            if isinstance(shown, Mapping) and any(
                before.get(name, "") != str(value) for name, value in shown.items()
            ):
                return "refused", {
                    "message": "The entry changed in JRiver since the preview. Preview again.",
                    "reason": "changed",
                    "key": current.key,
                }
            if not support.tag_field_put_backs and any(
                not _set_by_write(name, fields_set) for name in extra
            ):
                return "refused", {
                    "message": "This JRiver build isn't verified for putting back its own tag "
                    "values, so BeatNeat doesn't ask it to read the file again.",
                    "reason": "tag_fields_not_verified",
                    "key": current.key,
                }
            backup(
                before,
                current.key,
                {"file_identity": _identity_document(self._file_identity(str(line["file"])))},
            )
        else:
            # Cut off after the backup: read again, and put back from the journaled values,
            # unless the file changed since (0.8.64, T1018: its values may be newer than the
            # backup's).
            before = {str(name): str(value) for name, value in saved["values"].items()}
            then = saved.get("file_identity")
            if then is not None and (
                _identity_document(self._file_identity(str(line["file"]))) != then
            ):
                return "refused", {
                    "message": "The file changed since the import was cut off. Nothing was "
                    "imported again; preview again.",
                    "reason": "changed",
                    "key": current.key,
                }
        client.import_file(server)
        now, _unreadable = client.tag_values(current.key, names)
        if not now:
            return "failed", {
                "message": "JRiver did not keep the file's entry after reading it again.",
                "key": current.key,
            }
        wanted = {
            name: before[name]
            for name in names
            if name in before
            and not _set_by_write(name, fields_set)
            and now.get(name, "") != before[name]
        }
        identity = _identity_document(self._file_identity(str(line["file"])))
        try:
            if RATING in wanted:
                client.set_fields(current.key, {RATING: wanted[RATING]}, support)
            tags = {name: value for name, value in wanted.items() if name != RATING}
            if tags:
                client.put_back_tag_fields(current.key, tags, support)
        except ValueError:
            # Never out of the send: the line fails, and its journaled values stay for Undo.
            held, _unreadable = client.tag_values(current.key, names)
            return "failed", {
                "message": "JRiver read the file again, but BeatNeat couldn't put back "
                "JRiver's own values. Undo writes the journaled values back.",
                "key": current.key,
                "after": held,
                "file_identity": identity,
            }
        held, _unreadable = client.tag_values(current.key, names) if wanted else (now, ())
        if not held or any(held.get(name, "") != value for name, value in wanted.items()):
            return "failed", {
                "message": "JRiver did not keep a value BeatNeat put back. Undo writes the "
                "journaled values back.",
                "key": current.key,
                "after": held,
                "file_identity": identity,
            }
        put = sorted(wanted, key=names.index)
        return "applied", {
            "message": (
                "JRiver read the file again; BeatNeat put back its own values of the fields "
                f"this write didn't set: {', '.join(put)}."
                if put
                else "JRiver read the file again; it kept every value this write didn't set."
            ),
            "key": current.key,
            "after": {name: held.get(name, "") for name in names},
            "put_back": put,
            "file_identity": identity,
        }

    def _send_playlist(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Line,
        backup: Callable[[Mapping[str, str], int], None],
        saved: Mapping[str, Any] | None,
        context: _SendContext,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64: give a static playlist's removed-copy places to the kept copies: read it
        again (refused when it changed since the preview), journal its full order and read it
        back, rebuild it with Clear + AddFiles in the new order and read it back."""

        playlist_id = int(line["playlist_id"])
        name, copied = str(line.get("name") or ""), _is_copy(line)
        if not support.playlist_edits:
            return "refused", {
                "message": "Playlist edits wait until this JRiver build is verified.",
                "reason": "edit_not_verified",
                "key": playlist_id,
            }
        listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
        found = listed.get(playlist_id)
        if found is None or not found.static:
            return "refused", {
                "message": f'"{name}" is gone from JRiver or is no longer a static playlist. '
                "Preview again.",
                "reason": "changed",
                "key": playlist_id,
            }
        current = list(client.playlist_keys(playlist_id))
        if saved is None:
            if len(current) != int(line["count"]) or keys_digest(current) != line["sha256"]:
                return "refused", {
                    "message": f'"{name}" changed in JRiver since the preview. Preview again.',
                    "reason": "changed",
                    "key": playlist_id,
                }
            for target, (target_path, target_separator) in (line.get("targets") or {}).items():
                if not _listed(client, int(target), str(target_path), str(target_separator)):
                    # 0.8.64 (T1018): a kept copy's key names another file (or none) now.
                    return "refused", {
                        "message": f'A song for "{name}" has another entry in JRiver now. '
                        "Preview again."
                        if copied
                        else f'A kept copy\'s JRiver entry for "{name}" no longer names its '
                        "file. Preview again.",
                        "reason": "changed",
                        "key": playlist_id,
                    }
            before = current
            snapshot = self.snapshots.save(
                context.follow_up_id, context.scope, playlist_id, name, before
            )
            backup(
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "sha256": snapshot.sha256,
                    "count": str(snapshot.count),
                },
                playlist_id,
            )
        else:
            values = saved["values"]
            before = self.snapshots.load(str(values["snapshot_id"]), str(values["sha256"]))
        try:
            after = _wanted_order(before, line)
        except PlaylistChanged:
            return "refused", {
                "message": f'"{name}" no longer matches the preview. Preview again.',
                "reason": "changed",
                "key": playlist_id,
            }
        if current == after:
            return "applied", {
                "message": f'Verified "{name}": every song is in its place.'
                if copied
                else f'Verified "{name}": the kept copies hold the places.',
                "key": playlist_id,
                "after": {"sha256": keys_digest(after), "count": str(len(after))},
            }
        if current == before:
            client.rebuild_playlist(playlist_id, after, support)
        elif saved is not None and is_prefix(current, after):
            # Cut off after its Clear: the rest of the new order goes after what is there.
            client.rebuild_playlist(playlist_id, after[len(current) :], support, clear=False)
        else:
            return "refused", {
                "message": f'"{name}" was changed in JRiver before the change was finished. It '
                "was left alone."
                if copied
                else f'"{name}" was changed in JRiver during the interrupted repair. It '
                "was left alone.",
                "reason": "changed",
                "key": playlist_id,
            }
        context.playlists_changed()
        readback = list(client.playlist_keys(playlist_id))
        if readback != after:
            return "failed", {
                "message": f'JRiver did not keep the new order of "{name}". Undo rebuilds it '
                "from the journal.",
                "key": playlist_id,
                # 0.9.9: what the repair left, so Undo can tell it from a change made in JRiver.
                "left": {"sha256": keys_digest(readback), "count": len(readback)},
            }
        return "applied", {
            "message": f'"{name}": every song is in its place.'
            if copied
            else f'"{name}": the kept copies took the removed copies\' places.',
            "key": playlist_id,
            "after": {"sha256": keys_digest(after), "count": str(len(after))},
        }

    def _short_playlists(
        self,
        client: JRiverClient,
        line: Mapping[str, Any],
        backup: Mapping[str, Any],
        *,
        sent: bool,
        rebuilding: set[tuple[int, int]],
        key_map: Mapping[int, int],
    ) -> list[_ShortPlaylist]:
        """0.9.9: the playlists of ``line`` that hold only the start (or nothing) of the order
        BeatNeat's own rebuild was giving them. The journal says so: the line's backup is there
        and its end isn't (``sent``), or its Undo started rebuilding the playlist. Any other
        short playlist was changed in JRiver."""

        action = line.get("action")
        if action == "playlist":
            parts = [(line, backup["values"])]
        elif action == "give_back":
            journaled = {int(item["playlist_id"]): item for item in backup.get("playlists") or ()}
            parts = [
                (part, journaled[int(part["playlist_id"])])
                for part in line.get("playlists") or ()
                if int(part["playlist_id"]) in journaled
            ]
        else:
            return []
        static = {playlist.playlist_id for playlist in client.playlists() if playlist.static}
        found = []
        for part, saved in parts:
            playlist_id, name = int(part["playlist_id"]), str(part.get("name") or "")
            undoing = (int(line["n"]), playlist_id) in rebuilding
            if playlist_id not in static or (sent and not undoing):
                continue
            current = client.playlist_keys(playlist_id)
            try:
                before = self.snapshots.load(str(saved["snapshot_id"]), str(saved["sha256"]))
                given = (
                    _wanted_order(before, line)
                    if action == "playlist"
                    else _places_order(self.snapshots, part, int(backup["old"]["key"]))
                )
            except (KeyError, ValueError):
                if not current:
                    found.append(_ShortPlaylist(playlist_id, name, 0, None))
                continue
            old = [key_map.get(key, key) for key in before]
            orders = [*([old] if undoing else ()), *(() if sent else (given,))]
            if list(current) in (old, given):
                continue
            for order in orders:
                if len(current) < len(order) and is_prefix(current, order):
                    found.append(_ShortPlaylist(playlist_id, name, len(current), tuple(order)))
                    break
        return found

    def _fill_short(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        backup: Mapping[str, Any],
        *,
        sent: bool = False,
        rebuilding: set[tuple[int, int]] | None = None,
        key_map: Mapping[int, int] | None = None,
    ) -> list[str]:
        """0.9.9: whatever keeps ``line`` from being sent or undone, a playlist that BeatNeat
        cleared gets the rest of the order it was getting. The names of those that are still
        short: their line stays open."""

        names = []
        for short in self._short_playlists(
            client,
            line,
            backup,
            sent=sent,
            rebuilding=rebuilding or set(),
            key_map=key_map or {},
        ):
            if short.order is not None and support.playlist_edits:
                rest = short.order[short.held :]
                client.rebuild_playlist(short.playlist_id, rest, support, clear=False)
                if tuple(client.playlist_keys(short.playlist_id)) == short.order:
                    continue
            names.append(short.name)
        return names

    def _send_forget(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Line,
        backup: Callable[[Mapping[str, str], int], None],
        saved: Mapping[str, Any] | None,
        context: _SendContext,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64: remove a removed copy's old entry (see the module), after every check."""

        key = int(line["key"])
        fields = _line_fields(line)
        local = str(line["file"])
        server_path = str(line["server_path"])
        if not support.entry_deletes:
            return "refused", {
                "message": "Removing JRiver entries waits until this JRiver build is verified.",
                "reason": "delete_not_verified",
                "key": key,
            }
        # File/GetInfo still answers for a removed entry (MC 34.0.71), so only a search of the
        # library by its file name says whether the entry is still there.
        found = client.entry_by_path(server_path, str(line["separator"]), fields)
        current = found if found is not None and found.key == key else None
        if current is None:
            if saved is not None:
                return "applied", {
                    "message": "Verified: the old entry is gone from JRiver's library.",
                    "key": key,
                    "after": None,
                }
            return "refused", {
                "message": "The old entry is already gone from JRiver.",
                "reason": "gone",
                "key": key,
            }
        values = current.values()
        unchanged = (
            values == saved["values"]
            if saved is not None
            else _values_digest(values) == line.get("now_digest")
        )
        if not _same_file(current.filename, server_path) or not unchanged:
            return "refused", {
                "message": "The old entry changed in JRiver since the preview. It stays; "
                "preview again.",
                "reason": "changed",
                "key": key,
            }
        carry_n = line.get("carry_n")
        if isinstance(carry_n, int) and context.states.get(carry_n) != "ENTRY_APPLIED":
            return "refused", {
                "message": "Its history was not carried to the kept copy, so the old entry stays.",
                "reason": "history_not_carried",
                "key": key,
            }
        # 0.8.64 (bus 0109): with no carry line here, this removal's earlier carry must have
        # moved exactly what the entry holds now; an entry with history is never removed with it.
        if (
            not isinstance(carry_n, int)
            and not _history_empty(values, fields)
            and not self._carried_exactly(context.scope, line, values, fields)
        ):
            return "refused", {
                "message": "Its history wasn't carried to the kept copy (or it changed since it "
                "was), so the old entry stays.",
                "reason": "history_not_carried",
                "key": key,
            }
        if self._file_exists(local):
            return "refused", {
                "message": "The removed copy is at its old name again, so its entry stays.",
                "reason": "file_present",
                "key": key,
            }
        places = context.places(key)
        if places:
            return "refused", {
                "message": f"The old entry still holds places in {len(places):,} "
                f"{'playlist' if len(places) == 1 else 'playlists'}. Repair JRiver's "
                "playlists first; the entry stays.",
                "reason": "in_playlists",
                "key": key,
                "playlists": places[:20],
            }
        backup(current.values(), key)
        client.delete_entry(
            key,
            current.filename,
            support,
            file_gone=lambda name: _same_file(name, server_path) and not self._file_exists(local),
        )
        if _listed(client, key, server_path, str(line["separator"])):
            return "failed", {"message": "JRiver kept the old entry.", "key": key}
        return "applied", {
            "message": "Removed the old entry from JRiver's library.",
            "key": key,
            "after": None,
        }

    def _carried_exactly(
        self,
        scope: str,
        forget: Mapping[str, Any],
        values: Mapping[str, str],
        fields: Sequence[str],
    ) -> bool:
        """0.8.64 (bus 0109): whether the carry ``forget`` names (this removal's, for this path,
        in this library) still stands and moved exactly the values the entry holds now."""

        carried = forget.get("carried")
        if not isinstance(carried, Mapping) or not isinstance(carried.get("n"), int):
            return False
        entry = self.journal.entry(str(carried.get("follow_up_id")))
        if entry is None or entry.scope != scope or entry.state == "CANCELLED":
            return False
        events = self.journal.events(entry.entry_id)
        preview = latest_preview(events)
        number = int(carried["n"])
        line = next(
            (
                item
                for item in (preview.details.get("lines") if preview else ()) or ()
                if int(item["n"]) == number
            ),
            None,
        )
        if (
            line is None
            or line_states(events).get(number) not in _STANDING
            or (entry.entry_id, number) in self._given_back(scope, {})
            or line.get("operation_id") != forget.get("operation_id")
            or not isinstance(line.get("source_path"), str)
            or _path_key(str(line["source_path"])) != _path_key(str(forget["server_path"]))
            or not _same_library(line.get("library"), forget.get("library"))
        ):
            return False
        return _moved_exactly(line, values, fields)

    def _send_give_back(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Line,
        backup: Callable[..., None],
        saved: Mapping[str, Any] | None,
        context: _SendContext | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """0.8.64: give a restored copy's carried history back (see the module): both entries
        read again, the kept one refused when it changed since the preview, the old one when it
        no longer holds what it gets back; a new entry is given it first, then the kept entry
        gives it back, each read back. Then (bus 0108) each playlist whose places go back is
        read again (refused when it changed since the preview), its order journaled, rebuilt with
        the restored copy's entry at its old places and read back."""

        fields = _line_fields(line)
        names = (*HISTORY_NAMES, *fields)
        key = int(line["key"])
        server_path, separator = str(line["server_path"]), str(line["separator"])
        kept = client.entry(key, fields)
        if (
            kept is None
            or kept.key != key
            or not _same_file(kept.filename, server_path)
            or not _listed(client, key, server_path, separator)
        ):
            return "refused", {
                "message": "The kept copy's entry is gone from JRiver or names another file. "
                "Preview again.",
                "reason": "gone",
                "key": key,
            }
        old = client.entry_by_path(str(line["old_server_path"]), str(line["old_separator"]), fields)
        if old is None:
            return "refused", {
                "message": "JRiver doesn't list the restored copy yet, so the kept copy keeps "
                "the history. Nothing was changed.",
                "reason": "not_imported",
                "key": key,
            }
        now = _entry_history_values(kept, fields)
        shown = {name: str(line["now"].get(name, "")) for name in names}
        wanted = {name: str(line["new"].get(name, shown[name])) for name in names}
        if saved is None:
            if now != shown:
                return "refused", {
                    "message": "The kept copy's history changed since the preview. Preview again.",
                    "reason": "changed",
                    "key": key,
                }
        elif now != wanted and not _between(
            now, {name: str(saved["values"].get(name, "")) for name in names}, wanted, names
        ):
            return "refused", {
                "message": "The kept copy changed during the interrupted send. Preview again.",
                "reason": "changed",
                "key": key,
            }
        targets = line.get("old_targets") or {}
        put_back = line.get("old_values") or {}
        fresh = _entry_history_values(None, fields)
        old_now = _entry_history_values(old, fields)
        old_wanted: dict[str, str] = {}
        for name in names:
            if shown[name] == wanted[name] or name not in targets:
                continue
            if _holds(name, old_now[name], str(targets[name])):
                continue
            if name in put_back and old_now[name] == fresh[name]:
                old_wanted[name] = str(put_back[name])
                continue
            return "refused", {
                "message": "The restored copy's JRiver entry no longer holds what it would get "
                "back. Nothing was changed; preview again.",
                "reason": "changed",
                "key": key,
            }
        places = self._places_now(client, support, line, old.key, saved)
        if isinstance(places, str):
            return "refused", {"message": places, "reason": "changed", "key": key}
        context = context or _SendContext(client, frozenset())
        journaled: list[dict[str, Any]] = []
        if saved is None:
            # Each playlist's order now, journaled and read back before anything changes.
            for part, current, _order in places:
                snapshot = self.snapshots.save(
                    context.follow_up_id,
                    context.scope,
                    int(part["playlist_id"]),
                    str(part.get("name") or ""),
                    current,
                )
                journaled.append(
                    {
                        "playlist_id": int(part["playlist_id"]),
                        "snapshot_id": snapshot.snapshot_id,
                        "sha256": snapshot.sha256,
                        "count": snapshot.count,
                    }
                )
        backup(
            kept.values(),
            key,
            {
                "old": {"key": old.key, "values": old.values(), "wanted": old_wanted},
                "playlists": journaled,
            },
        )
        # The old entry first, read back before anything leaves the kept one (0.8.64, T1018):
        # cut off or refused between the two, the history is on both, never neither.
        if old_wanted:
            client.set_fields(old.key, old_wanted, support)
            old_after = client.entry(old.key, fields)
            held = _entry_history_values(old_after, fields) if old_after is not None else {}
            if any(held.get(name) != value for name, value in old_wanted.items()):
                return "failed", {
                    "message": "JRiver did not keep the restored copy's history, so the kept "
                    "copy keeps it.",
                    "key": key,
                }
        remaining = {name: wanted[name] for name in names if now[name] != wanted[name]}
        if remaining:
            client.set_fields(key, remaining, support)
        after = client.entry(key, fields)
        if after is None or after.key != key or _entry_history_values(after, fields) != wanted:
            return "failed", {"message": "JRiver did not keep the history given back.", "key": key}
        for part, current, order in places:
            playlist_id = int(part["playlist_id"])
            if current == order:
                continue
            if current and is_prefix(current, order):
                # Cut off after its Clear: the rest of the order goes after what is there.
                client.rebuild_playlist(playlist_id, order[len(current) :], support, clear=False)
            else:
                client.rebuild_playlist(playlist_id, order, support)
            context.playlists_changed()
            if list(client.playlist_keys(playlist_id)) != order:
                return "failed", {
                    "message": f'JRiver did not keep the order of "{part.get("name")}". Undo '
                    "rebuilds it from the journal.",
                    "key": key,
                }
        return "applied", {
            # T1018x: a line with nothing to write only took its carry back.
            "message": "Nothing changed on the kept copy; the carry is taken back."
            if line.get("nothing_to_change") and not places
            else "Gave the carried history back; the restored copy holds it."
            if not places
            else "Gave the carried history and the playlist places back to the restored copy.",
            "key": key,
            "after": after.values(),
            "old_key": old.key,
            "old_written": sorted(old_wanted),
            "playlists": [
                {"playlist_id": int(part["playlist_id"]), "sha256": keys_digest(order)}
                for part, _current, order in places
            ],
        }

    def _places_now(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        restored_key: int,
        saved: Mapping[str, Any] | None,
    ) -> list[tuple[Mapping[str, Any], list[int], list[int]]] | str:
        """0.8.64 (bus 0108): each playlist of a give-back line with its order now and the order
        it gets (the restored copy's entry at its old places), or why the line is refused: the
        playlist changed since the preview (or, cut off, holds neither order)."""

        parts = list(line.get("playlists") or ())
        if not parts:
            return []
        if not support.playlist_edits:
            return "Playlist edits wait until this JRiver build is verified. Preview again."
        listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
        found: list[tuple[Mapping[str, Any], list[int], list[int]]] = []
        for part in parts:
            playlist_id = int(part["playlist_id"])
            name = str(part.get("name") or "")
            playlist = listed.get(playlist_id)
            if playlist is None or not playlist.static:
                return f'"{name}" is gone from JRiver or is no longer static. Preview again.'
            try:
                order = _places_order(self.snapshots, part, restored_key)
            except (KeyError, ValueError):
                return f'The journal\'s copy of "{name}" could not be read back. Preview again.'
            current = list(client.playlist_keys(playlist_id))
            if saved is None:
                if len(current) != int(part["count"]) or keys_digest(current) != part["sha256"]:
                    return f'"{name}" changed in JRiver since the preview. Preview again.'
            elif (
                current != order
                and keys_digest(current) != part["sha256"]
                and not is_prefix(current, order)  # empty: cut off right after its Clear
            ):
                return f'"{name}" changed during the interrupted send. Preview again.'
            found.append((part, current, order))
        return found

    # ---- automatic mode and the retry ---------------------------------------------------------
    def _unlocked_send_waiting_automatically(self) -> dict[str, Any]:
        """Under With each Apply: preview and send what waits (also the periodic retry)."""

        view = self.view()
        if not view.connection.enabled or view.update_mode != "with_apply":
            return {"status": "on_request"}
        try:
            stopped = self._unlocked_continue_stopped(automatic=True)
            if stopped.get("status") in {"paused", "on_request"}:
                return stopped
            preview = self.preview()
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
    def _unlocked_undo(
        self, follow_up_id: str, listed: Collection[int] = frozenset()
    ) -> dict[str, Any]:
        """Write back what each changed entry held, after checking it before restoring."""

        view = self.view()
        entry = self.journal.entry(follow_up_id)
        if entry is None or entry.started.get("server") != SERVER:
            raise FollowUpRefused("BeatNeat could not find this JRiver change in Activity.")
        if entry.state not in UNDOABLE_HEADS:
            raise FollowUpRefused("Only a sent JRiver follow-up can be undone.")
        # 0.9.9: what it left short is filled again, whatever address JRiver has now, and what
        # went on under this address is undone here too.
        moved = entry.scope != view.scope
        if moved and not self._crosses_over(entry, view.scope):
            raise FollowUpRefused("That follow-up belongs to another JRiver address.")
        events = self.journal.events(follow_up_id)
        client = self.client(view)
        alive = client.alive()
        support = support_for(alive.version, alive.version_text)
        if not support.field_changes:
            raise FollowUpRefused("This JRiver version gets no library changes, Undo included.")
        client.login()
        if client.read_only:
            raise FollowUpRefused("This JRiver connection is read-only. Use a write user for Undo.")
        preview = latest_preview(events)
        library = client.library()
        if library.ambiguous is not None:
            raise FollowUpRefused(_ambiguous(library.ambiguous))
        if moved and (refusal := self._moved_refusal(client, (entry,))):
            raise FollowUpRefused(refusal)
        if (
            not moved
            and preview is not None
            and "library" in preview.details
            and not _same_library(preview.details.get("library"), library.identity)
        ):
            # 0.8.64 (bus 0109): its keys name the entries of the library it was sent to.
            raise FollowUpRefused(
                "JRiver has another library loaded than when these changes were sent. Load "
                "that library to undo them."
            )
        named = sorted(
            {
                name
                for line in (preview.details.get("lines") if preview else ()) or ()
                for name in _line_fields(line)
            }
        )
        allowed = frozenset(client.own_fields(named).allowed) if named else frozenset()
        # 0.8.64: the removed copies whose old entry cannot come back yet: their carry stays,
        # so an Undo never leaves their history nowhere. An old entry comes back under its old
        # key (MC 34.0.71 revives a deleted entry on re-import) or a new one; a playlist's
        # rebuilt order uses whichever key it has.
        held: set[str] = set()
        key_map: dict[int, int] = {}
        # 0.8.64 (bus 0124): what a failed import line left, read back after its failure.
        failed = {
            int(event.details["n"]): event.details
            for event in events
            if event.event_type == "ENTRY_FAILED"
            and isinstance(event.details.get("n"), int)
            and isinstance(event.details.get("after"), Mapping)
        }
        # 0.8.64 (T1018): the playlists this follow-up's Undo started rebuilding (line, playlist):
        # only those may be found cut off part-way (a shorter or empty playlist is otherwise a
        # change made in JRiver, and is left alone).
        # 0.9.9: what a playlist's failed repair left (the list that JRiver kept instead).
        kept_instead = {
            int(event.details["n"]): event.details["left"]
            for event in events
            if event.event_type == "ENTRY_FAILED"
            and isinstance(event.details.get("n"), int)
            and isinstance(event.details.get("left"), Mapping)
        }
        rebuilding = {
            (int(event.details["rebuilding"]), int(event.details.get("playlist_id") or 0))
            for event in events
            if event.event_type == "UNDO_STARTED"
            and isinstance(event.details.get("rebuilding"), int)
        }

        def rebuild_mark(number: int, playlist_id: int, name: str) -> None:
            if (number, playlist_id) in rebuilding:
                return
            self.journal.append(
                follow_up_id,
                entry.scope,
                "UNDO_STARTED",
                f'Rebuilding "{name}" from the journal.' if name else "Rebuilding a playlist.",
                {"rebuilding": number, "playlist_id": playlist_id},
            )
            rebuilding.add((number, playlist_id))

        # 0.8.64 (bus 0141): the carries still standing, read once when the first removed-copy
        # carry line needs them, and the lines this Undo has undone so far.
        carries: list[dict[str, Any]] | None = None
        undone: set[tuple[str, int]] = set()

        def restore(
            line: Mapping[str, Any], backup: Mapping[str, Any], sent: Mapping[str, Any] | None
        ) -> tuple[bool, str] | tuple[bool, str, Mapping[str, Any]]:
            nonlocal carries
            if not _line_matches_mappings(line, view.connection.mappings):
                return False, "The folder mapping changed. The entry was left alone."
            if not set(_line_fields(line)) <= allowed:
                return False, (
                    "One of your own JRiver fields can no longer be written (JRiver saves it in "
                    "file tags now, or no longer lists it). The entry was left alone."
                )
            values = backup["values"]
            if line.get("action") == "give_back":
                return self._undo_give_back(
                    client, support, line, backup, sent, rebuilding, rebuild_mark
                )
            if line.get("action") == "playlist":
                return self._undo_playlist(
                    client,
                    support,
                    line,
                    values,
                    key_map,
                    rebuilding,
                    rebuild_mark,
                    interrupted=sent is None,
                    left=kept_instead.get(int(line["n"])),
                    known=listed,
                )
            if line.get("action") == "import":
                # 0.8.64 (bus 0120): exactly the values before the import, or left alone.
                left = sent if sent is not None else failed.get(int(line["n"]))
                return self._undo_import(client, support, line, backup, left)
            if line.get("action") == "forget":
                ok, reason, gone = self._undo_forget(
                    client, support, line, int(backup["key"]), values, key_map
                )
                if not ok and gone:
                    held.add(str(line["file"]))
                return ok, reason
            if line.get("removed_copy") and str(line.get("from_file")) in held:
                return False, (
                    "The removed copy's old entry can't come back until the copy is restored, "
                    "so the kept copy keeps the history it was given."
                )
            if (
                line.get("removed_copy")
                and line.get("action") == "carry"
                and not _history_held(client, line)
            ):
                # 0.8.64 (T1018): undoing the carry would leave the history nowhere.
                return False, (
                    "JRiver doesn't list the removed copy's old entry holding its history, so "
                    "the kept copy keeps the history it was given."
                )
            if line.get("removed_copy") and line.get("action") == "carry":
                if carries is None:
                    carries = self._carry_records(entry.scope, {"library": library.identity})
                newer = _newer_carry_fields(
                    carries, (follow_up_id, int(line["n"])), undone, _line_fields(line)
                )
                if newer:
                    words = " and ".join(_FIELD_WORDS.get(name, name) for name in newer)
                    return False, (
                        f"A newer removed copy's carry is still on the kept copy and set its "
                        f"{words}, so this carry stays until Duplicates restores the copy (undo "
                        "the newer one first)."
                    )
            replanned = backup.get("new")
            after = (
                (
                    {**values, **replanned}
                    if isinstance(replanned, Mapping)
                    else _expected_after(line, values)
                )
                if sent is None
                else sent.get("after") or {}
            )
            return self._undo_line(
                client, support, line, int(backup["key"]), values, after, interrupted=sent is None
            )

        def restore_safely(
            line: Mapping[str, Any], backup: Mapping[str, Any], sent: Mapping[str, Any] | None
        ) -> tuple[bool, str] | tuple[bool, str, Mapping[str, Any]]:
            # 0.8.64 (bus 0124): a value the client refuses before sending never escapes.
            try:
                result = restore(line, backup, sent)
            except ValueError:
                result = (
                    False,
                    "BeatNeat couldn't send one of the old values to JRiver. It was left alone.",
                )
            if not result[0] and (
                short := self._fill_short(
                    client,
                    support,
                    line,
                    backup,
                    sent=sent is not None,
                    rebuilding=rebuilding,
                    key_map=key_map,
                )
            ):
                return False, result[1], {"unfinished": short[0]}
            if result[0] and line.get("action") == "carry":
                undone.add((follow_up_id, int(line["n"])))
            return result

        return undo_follow_up(
            self.journal,
            entry,
            events,
            label=LABEL,
            identity_field="key",
            restore=restore_safely,
            request_reason=_reason,
            started={"address": view.scope} if moved else None,
        )

    def _undo_line(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        key: int,
        backup: Mapping[str, str],
        after: Mapping[str, str],
        *,
        interrupted: bool,
    ) -> tuple[bool, str]:
        fields = _line_fields(line)
        current = client.entry(key, fields)
        if current is None or current.key != key:
            return False, "The entry is gone from JRiver."
        if line.get("action") == "carry" and not _listed(
            client, key, str(line["server_path"]), str(line["separator"])
        ):
            # File/GetInfo still answers for a removed entry: only a search says it is listed.
            return False, "The entry is gone from JRiver."
        if interrupted and not _between(current.values(), backup, after, tuple(backup)):
            return False, "The entry differs from both saved states. It was left alone."
        if line.get("action") == "point":
            previous_file = backup[FILENAME]
            sent_file = after.get(FILENAME, "")
            if not _same_file(previous_file, str(line["now"])) or not _same_file(
                sent_file, str(line["new"])
            ):
                return False, "The saved file no longer matches the preview. It was left alone."
            if _same_file(current.filename, previous_file):
                return True, ""
            if not _same_file(current.filename, sent_file):
                return False, "The entry was changed in JRiver since. It was left alone."
            old_local = line.get("from_file")
            if not isinstance(old_local, str) or not self._file_exists(old_local):
                return False, (
                    "The file is still at its new name. Undo the file change instead: JRiver "
                    "follows it there."
                )
            separator = "\\" if "\\" in previous_file else "/"
            source = client.entry_by_path(current.filename, separator)
            if (
                source is None
                or source.key != key
                or client.entry_by_path(previous_file, separator)
            ):
                return (
                    False,
                    "JRiver could not confirm a unique entry to restore. It was left alone.",
                )
            client.set_fields(key, {FILENAME: previous_file}, support)
            restored = client.entry(key)
            ok = (
                restored is not None
                and restored.key == key
                and _same_file(restored.filename, previous_file)
            )
            return ok, "JRiver did not take the old file name back."
        server_path = str(line["server_path"])
        if not all(
            _same_file(file, server_path)
            for file in (current.filename, backup.get(FILENAME, ""), after.get(FILENAME, ""))
        ):
            return False, "The entry no longer names the previewed file. It was left alone."
        values = current.values()
        names = (*HISTORY_NAMES, *fields)
        if not all(name in backup and name in after for name in names):
            return False, "JRiver did not verify the previous change. The entry was left alone."
        if values == backup:
            return True, ""
        # An Undo cut off part-way left some fields restored: those stay, the rest go back.
        if not _between(values, backup, after, names):
            return False, "The entry's history was changed in JRiver since. It was left alone."
        wanted = {name: backup[name] for name in names if values[name] != backup[name]}
        if not wanted:
            return True, ""
        client.set_fields(key, wanted, support)
        restored = client.entry(key, fields)
        ok = (
            restored is not None
            and restored.key == key
            and _same_file(restored.filename, server_path)
            and _entry_history_values(restored, fields) == {name: backup[name] for name in names}
        )
        return ok, "JRiver did not take the old history back."

    def _undo_give_back(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        backup: Mapping[str, Any],
        sent: Mapping[str, Any] | None,
        rebuilding: set[tuple[int, int]] | None = None,
        rebuild_mark: Callable[[int, int, str], None] | None = None,
    ) -> tuple[bool, str]:
        """0.8.64: the kept entry takes the carried history again, then the old entry gives back
        only what the give-back put on it, if it still holds it (history never nowhere). T1018:
        when the restored copy's entry no longer holds what the give-back put on it (played or
        changed since), both entries are left alone, so the plays are never on both."""

        fields = _line_fields(line)
        names = (*HISTORY_NAMES, *fields)
        key = int(backup["key"])
        server_path, separator = str(line["server_path"]), str(line["separator"])
        kept = client.entry(key, fields)
        if kept is None or kept.key != key or not _listed(client, key, server_path, separator):
            return False, "The kept copy's entry is gone from JRiver."
        stored = backup["values"]
        before = {name: str(stored.get(name, "")) for name in names}
        sent_after = (sent or {}).get("after") or {**before, **line["new"]}
        after = {name: str(sent_after.get(name, before[name])) for name in names}
        now = _entry_history_values(kept, fields)
        if now != before and not _between(now, before, after, names):
            return False, "The kept copy's history was changed in JRiver since. It was left alone."
        old = backup.get("old") or {}
        written = {str(name): str(value) for name, value in (old.get("wanted") or {}).items()}
        # T1018s: the restored copy's entry must still hold its journaled values (or what the
        # give-back wrote on it), under Keep as under Remove; one played or changed since leaves
        # both entries alone. One JRiver no longer lists holds nothing.
        restored_entry = (
            None
            if old.get("key") is None
            else client.entry_by_path(
                str(line["old_server_path"]), str(line["old_separator"]), fields
            )
        )
        if restored_entry is not None and restored_entry.key == old.get("key"):
            previous = old.get("values") or {}
            holds = restored_entry.values()
            if any(
                str(holds.get(name, ""))
                not in {str(previous.get(name, "")), written.get(name, str(previous.get(name, "")))}
                for name in names
            ):
                return False, (
                    "The restored copy's entry was played or changed in JRiver since. Both "
                    "entries were left alone."
                )
        number = int(line["n"])
        rebuilding = set() if rebuilding is None else rebuilding
        # 0.8.64 (bus 0108): every playlist it changed must hold what it left (or its journaled
        # order, or a prefix of it from a rebuild this Undo started) before anything is
        # restored.
        restored_key = int((backup.get("old") or {}).get("key") or 0)
        orders: list[tuple[int, list[int]]] = []
        journaled = {int(item["playlist_id"]): item for item in backup.get("playlists") or ()}
        for part in line.get("playlists") or ():
            playlist_id = int(part["playlist_id"])
            name = str(part.get("name") or "")
            item = journaled.get(playlist_id)
            if item is None:
                continue
            if not support.playlist_edits:
                return False, (
                    "Playlist edits wait until this JRiver build is verified. It was left alone."
                )
            try:
                journaled_order = self.snapshots.load(str(item["snapshot_id"]), str(item["sha256"]))
                given = _places_order(self.snapshots, part, restored_key)
            except (KeyError, ValueError):
                return False, f'The journal\'s copy of "{name}" could not be read back.'
            listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
            shown = listed.get(playlist_id)
            if shown is None or not shown.static:
                return False, f'"{name}" is gone from JRiver. The give-back was left alone.'
            current = list(client.playlist_keys(playlist_id))
            # 0.9.9: the give-back itself was cut off after its Clear (``sent`` is None).
            cut_off = (
                (number, playlist_id) in rebuilding and is_prefix(current, journaled_order)
            ) or (sent is None and is_prefix(current, given))
            if current != journaled_order and current != given and not cut_off:
                return False, f'"{name}" was changed in JRiver since. The give-back was left alone.'
            orders.append(
                (playlist_id, journaled_order) if current != journaled_order else (playlist_id, [])
            )
        if now != before:
            client.set_fields(
                key, {name: before[name] for name in names if now[name] != before[name]}, support
            )
            back = client.entry(key, fields)
            if back is None or _entry_history_values(back, fields) != before:
                return False, "JRiver did not take the kept copy's history back."
        for playlist_id, journaled_order in orders:
            if not journaled_order:
                continue  # it holds its journaled order already
            current = list(client.playlist_keys(playlist_id))
            cut_off = (number, playlist_id) in rebuilding and is_prefix(current, journaled_order)
            if rebuild_mark is not None:
                rebuild_mark(number, playlist_id, "")
            if current and cut_off:
                client.rebuild_playlist(
                    playlist_id, journaled_order[len(current) :], support, clear=False
                )
            else:
                client.rebuild_playlist(playlist_id, journaled_order, support)
            if list(client.playlist_keys(playlist_id)) != journaled_order:
                return False, "JRiver did not take a playlist's order back."
        if not written:
            return True, ""
        found = client.entry_by_path(
            str(line["old_server_path"]), str(line["old_separator"]), fields
        )
        if found is None or found.key != old.get("key"):
            return True, ""  # the restored copy's entry is gone: nothing of it to take back
        previous = old.get("values") or {}
        holds = found.values()
        take = {
            name: str(previous.get(name, ""))
            for name, value in written.items()
            if holds.get(name, "") == value
        }
        if take:
            client.set_fields(found.key, take, support)
        return True, ""

    def _undo_import(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        backup: Mapping[str, Any],
        sent: Mapping[str, Any] | None,
    ) -> tuple[bool, str] | tuple[bool, str, Mapping[str, Any]]:
        """0.8.64 (bus 0120): the entry gets back exactly the values it held just before the
        import (the journal's backup), only while it still holds what the send left (its
        ``ENTRY_APPLIED``, or a failed send's read-back) and the file is as the send found it:
        anything newer, in JRiver or in the file, and it is left alone. An entry JRiver added
        for a new file stays."""

        if sent is not None and sent.get("added"):
            return True, "JRiver added the file's entry; it stays.", {"unchanged": True}
        server, separator = str(line["server_path"]), str(line["separator"])
        key = int(backup["key"])
        before = {str(name): str(value) for name, value in backup["values"].items()}
        if any(name != RATING for name in before):
            client.tag_fields()  # this session's tag fields, the only ones put back
        listed = client.entry_by_path(server, separator)
        if listed is None or listed.key != key:
            return False, "JRiver no longer lists the entry. It was left alone."
        held, unreadable = client.tag_values(key, tuple(before))
        if unreadable or not held:
            return (
                False,
                "JRiver's values for the entry can't be read back exactly. It was left alone.",
            )
        now = {name: held.get(name, "") for name in before}
        if sent is None:
            # Cut off during the send: the entry is left as it is unless it holds the backup.
            if now == before:
                return True, ""
            return (
                False,
                "The send was cut off and the entry differs from its backup. It was left alone.",
            )
        after = {str(name): str(value) for name, value in (sent.get("after") or {}).items()}
        if now != {name: after.get(name, now[name]) for name in now}:
            return False, "The entry was changed in JRiver since. It was left alone."
        recorded = sent.get("file_identity")
        if recorded is not None and self._file_identity(str(line["file"])) != tuple(recorded):
            return False, "The file changed since (a newer write). The entry was left alone."
        wanted = {name: value for name, value in before.items() if now[name] != value}
        if not wanted:
            # It holds the values before the import already: nothing to restore, not counted.
            return True, "The entry holds the values it had before the import.", {"unchanged": True}
        tags = {name: value for name, value in wanted.items() if name != RATING}
        if tags and not support.tag_field_put_backs:
            return False, (
                "This JRiver build isn't verified for writing back its own tag values. It was "
                "left alone."
            )
        unsafe = [
            name for name, value in wanted.items() if not client.can_put_back(key, name, value)
        ]
        if unsafe:
            return False, (
                f"JRiver's old {', '.join(unsafe)} can't be written back by BeatNeat (a "
                "character it can't send, or too long for one request). The entry was left "
                "alone."
            )
        if RATING in wanted:
            client.set_fields(key, {RATING: wanted[RATING]}, support)
        if tags:
            client.put_back_tag_fields(key, tags, support)
        back, _unreadable = client.tag_values(key, tuple(before))
        ok = bool(back) and all(back.get(name, "") == value for name, value in before.items())
        return ok, "JRiver did not take the old values back."

    def _undo_forget(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        key: int,
        backup: Mapping[str, str],
        key_map: dict[int, int] | None = None,
    ) -> tuple[bool, str, bool]:
        """0.8.64: an old entry comes back once its copy is restored: JRiver imports the copy
        again (one file, bus 0120; the folder's other entries stay) and the entry it lists for
        the copy holds the old entry's history (``(ok, reason, gone)``). MC 34.0.71 brings the
        deleted entry back under its old key with its plays, last played and own fields, but
        reads its rating (saved in file tags) from the file again; a field it lost, or a new
        entry, is given it from the journal."""

        fields = _line_fields(line)
        server_path, separator = str(line["server_path"]), str(line["separator"])
        # A search, never File/GetInfo (which still answers for a removed entry), says whether
        # the old entry is still in the library.
        if _listed(client, key, server_path, separator):
            # JRiver took the entry back already (an import of the restored copy revives it
            # under its key, with its plays and last played; MC 34.0.71 reads a field saved in
            # file tags, its rating, from the file again). Only what it lost comes back: a
            # field it reads empty that the old entry had; anything it holds now stays.
            revived = client.entry_by_path(server_path, separator, fields)
            if revived is None or revived.key != key:
                return True, "", False
            fresh = _entry_history_values(None, fields)
            names = (*HISTORY_NAMES, *fields)
            now = revived.values()
            lost = {
                name: backup[name]
                for name in names
                if name in backup
                and now.get(name, "") == fresh[name]
                and backup[name] != fresh[name]
            }
            if lost:
                client.set_fields(key, lost, support)
                back = client.entry(key, fields)
                if back is None or any(
                    back.values().get(name, "") != value for name, value in lost.items()
                ):
                    return False, "JRiver did not take the old entry's history back.", False
            return True, "", False
        local = str(line["file"])
        if not self._file_exists(local):
            return (
                False,
                "The removed copy is still in recovery. Restore it to its folder, then JRiver "
                "can take it back with its history (kept in the journal).",
                True,
            )
        found = client.entry_by_path(server_path, separator, fields)
        if found is None:
            client.import_file(server_path)
            found = client.entry_by_path(server_path, separator, fields)
        if found is None:
            return False, "JRiver did not take the restored copy back. It was left alone.", True
        names = (*HISTORY_NAMES, *fields)
        fresh = _entry_history_values(None, fields)
        now = found.values()
        if any(now.get(name, "") not in {fresh[name], backup.get(name, "")} for name in names):
            return (
                False,
                "JRiver's entry for the restored copy has history of its own now. It was left "
                "alone.",
                True,
            )
        wanted = {name: backup[name] for name in names if now.get(name, "") != backup[name]}
        if wanted:
            client.set_fields(found.key, wanted, support)
        restored = client.entry(found.key, fields)
        ok = restored is not None and all(
            restored.values().get(name, "") == backup[name] for name in names
        )
        if ok and key_map is not None:
            key_map[key] = found.key
        return ok, "JRiver did not take the old entry's history back.", not ok

    def _undo_playlist(
        self,
        client: JRiverClient,
        support: JRiverSupport,
        line: Mapping[str, Any],
        values: Mapping[str, str],
        key_map: Mapping[int, int],
        rebuilding: set[tuple[int, int]] | None = None,
        rebuild_mark: Callable[[int, int, str], None] | None = None,
        *,
        interrupted: bool = False,
        left: Mapping[str, Any] | None = None,
        known: Collection[int] = frozenset(),
    ) -> tuple[bool, str]:
        """0.8.64: rebuild a playlist exactly from its journaled order with Clear + AddFiles
        and read it back, unless it changed in JRiver since (then it is left alone). T1018: a
        shorter (or empty) playlist counts as a rebuild cut off part-way only when this Undo
        journaled that it started rebuilding it, or (0.9.9) when the send journaled its backup
        and never its end (``interrupted``): then the start of the new order is the send's own.
        ``left`` is the order a failed send read back. ``known``: entries the caller just found in
        JRiver's library, which are not asked for again."""

        if not support.playlist_edits:
            return False, (
                "Playlist edits wait until this JRiver build is verified. The playlist was left "
                "alone."
            )
        playlist_id = int(line["playlist_id"])
        try:
            before = self.snapshots.load(str(values["snapshot_id"]), str(values["sha256"]))
            after = _wanted_order(before, line)
        except (KeyError, ValueError):
            return False, "The journal's copy of the playlist could not be read back."
        listed = {playlist.playlist_id: playlist for playlist in client.playlists()}
        found = listed.get(playlist_id)
        if found is None or not found.static:
            return (
                False,
                "The playlist is gone from JRiver or is no longer static. It was left alone.",
            )
        wanted = [key_map.get(key, key) for key in before]
        current = list(client.playlist_keys(playlist_id))
        if current == wanted:
            return True, ""
        number = int(line["n"])
        cut_off = (number, playlist_id) in (rebuilding or set()) and is_prefix(current, wanted)
        own = (
            cut_off
            or (interrupted and is_prefix(current, after))
            or (
                left is not None
                and len(current) == left.get("count")
                and keys_digest(current) == left.get("sha256")
            )
        )
        if current not in (after, before) and not own:
            return False, "The playlist was changed in JRiver since. It was left alone."
        # A removed copy's old entry comes back only once the copy is restored. Whether an
        # entry is in the library is a search by its file name: File/GetInfo still answers for
        # a removed entry.
        present = set(current)
        if _is_copy(line) and gone_from_jriver(client, set(before) - present - set(known)):
            return False, GONE_ENTRY
        paths = line.get("paths") or {}
        for change in line.get("changes") or ():
            old = int(change[1])
            key = key_map.get(old, old)
            if key in present:
                continue
            where = paths.get(str(old))
            if not where or not _listed(client, key, str(where[0]), str(where[1])):
                return False, (
                    "An entry the playlist held is gone from JRiver (restore the removed copy "
                    "first). The playlist was left alone."
                )
        if rebuild_mark is not None:
            rebuild_mark(number, playlist_id, str(line.get("name") or ""))
        if current and cut_off:
            client.rebuild_playlist(playlist_id, wanted[len(current) :], support, clear=False)
        else:
            client.rebuild_playlist(playlist_id, wanted, support)
        readback = list(client.playlist_keys(playlist_id))
        return readback == wanted, "JRiver did not take the playlist's old order back."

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
        progress: Callable[[int, int, str], None] | None = None,
        continuing: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_send(
                confirmation_id, is_cancelled=is_cancelled, progress=progress, continuing=continuing
            )

    def continue_stopped(
        self,
        follow_up_ids: Sequence[str] | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_continue_stopped(
                follow_up_ids, is_cancelled=is_cancelled, progress=progress
            )

    def undo(self, follow_up_id: str, *, listed: Collection[int] = frozenset()) -> dict[str, Any]:
        """``listed`` (0.9.12): entries of a copied playlist's old list that the caller just found
        in JRiver's library."""

        with self._lock:
            return self._unlocked_undo(follow_up_id, listed)

    def send_waiting_automatically(self) -> dict[str, Any]:
        with self._lock:
            return self._unlocked_send_waiting_automatically()

    # ---- 0.8.64: removed copies whose history could not be carried --------------------------
    def not_carried(self, *, days: int = NOT_CARRIED_DAYS) -> list[str]:
        """The removed copies whose JRiver history a sent follow-up could not carry: the old
        entry was gone and the copy of ratings and plays had none (``no_history``), or the
        carry was refused or failed, and no later carry gave it. Home names them in a Needs you
        notice (a warning) for ``days`` after their follow-up started. No network."""

        view = self.view()
        cutoff = self._clock() - timedelta(days=days)
        missed: dict[str, datetime] = {}
        carried: dict[str, datetime] = {}
        for entry in self.journal.recent(limit=500):
            if entry.scope != view.scope or entry.state != "COMPLETED":
                continue
            if entry.started_at < cutoff:
                continue
            events = self.journal.events(entry.entry_id)
            preview = latest_preview(events)
            if preview is None:
                continue
            states = line_states(events)
            for line in preview.details.get("lines") or ():
                if line.get("action") == "report" and line.get("reason") == "no_history":
                    if any(
                        change.get("kind") == "removed_copy" and change.get("path") == line["file"]
                        for change in entry.started.get("changes") or ()
                    ):
                        missed[str(line["file"])] = entry.started_at
                elif line.get("action") == "carry" and line.get("removed_copy"):
                    removed = str(line.get("from_file"))
                    state = states.get(int(line["n"]), "")
                    if state == "ENTRY_APPLIED":
                        carried[removed] = max(
                            carried.get(removed, entry.started_at), entry.started_at
                        )
                    elif state in {"ENTRY_REFUSED", "ENTRY_FAILED"}:
                        missed[removed] = entry.started_at
        return sorted(
            (
                path
                for path, when in missed.items()
                if not (path in carried and carried[path] >= when)
            ),
            key=str.casefold,
        )

    # ---- listing -----------------------------------------------------------------------------
    def recent(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return [entry.document() for entry in self.journal.recent(limit=limit)]

    def cancel(self, follow_up_id: str) -> None:
        with self._lock:
            entry = self.journal.entry(follow_up_id)
            if entry is None or entry.scope != self.view().scope:
                raise FollowUpRefused("That JRiver follow-up is not in this connection's journal.")
            self.journal.cancel_open(entry)


# 0.8.64 (bus 0108): one give-back line gives back the places of at most this many playlists.
MAX_GIVE_BACK_PLAYLISTS: Final = 20


def _places_order(
    snapshots: PlaylistSnapshotStore, part: Mapping[str, Any], restored_key: int
) -> list[int]:
    """The order a give-back gives a playlist: the order before the removal's playlist line,
    with that line's other changes, and the restored copy's entry at its old places."""

    before = snapshots.load(str(part["snapshot_id"]), str(part["snapshot_sha256"]))
    old_key = int(part["old_key"])
    others = [change for change in part["changes"] if int(change[1]) != old_key]
    return [restored_key if key == old_key else key for key in apply_changes(before, others)]


def _known_library(recorded: object, current: object) -> bool | None:
    """0.9.9: whether JRiver itself says that it is the same library; None: it doesn't say."""

    return None if recorded is None or current is None else _same_library(recorded, current)


def _names_files(client: JRiverClient, line: Mapping[str, Any]) -> bool:
    """0.9.9: whether JRiver lists a file of a journaled line under the entry the line names: the
    keys are a library's own, so another library doesn't."""

    named = [*(line.get("targets") or {}).items(), *(line.get("paths") or {}).items()]
    files = [(int(key), str(where[0]), str(where[1])) for key, where in named]
    if line.get("key") is not None and line.get("server_path") and line.get("separator"):
        files.append((int(line["key"]), str(line["server_path"]), str(line["separator"])))
    return any(_listed(client, *file) for file in files)


def _same_library(recorded: object, current: object) -> bool:
    """0.8.64 (bus 0110): whether two JRiver library identities name one library: name and
    path, or the name alone when either holds no path (a line journaled before the path was
    read)."""

    if recorded is None or current is None:
        return recorded is None and current is None
    first, second = str(recorded).split("\n", 1), str(current).split("\n", 1)
    if len(first) == 2 and len(second) == 2:
        return first[0] == second[0] and first[1].casefold() == second[1].casefold()
    return first[0] == second[0]


def _receipt_fields(factory: sessionmaker[Session], receipt: str) -> dict[str, frozenset[str]]:
    from beatneat.db.media_server_receipts import media_fields_set_for_operation

    return media_fields_set_for_operation(factory, receipt)


def _receipt_writer(factory: sessionmaker[Session], receipt: str) -> str | None:
    from beatneat.db.media_server_receipts import media_writer_for_operation

    return media_writer_for_operation(factory, receipt)


def _identity_document(identity: tuple[int, int] | None) -> list[int] | None:
    """A file identity as the journal stores it (JSON has no tuples)."""

    return None if identity is None else [int(identity[0]), int(identity[1])]


def _file_identity(path: str) -> tuple[int, int] | None:
    """A file's size and modification time, or ``None`` when it can't be read."""

    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def _held_values(
    client: JRiverClient, key: int, names: Sequence[str], fields_set: frozenset[str]
) -> tuple[dict[str, str], list[str]]:
    """0.8.64 (bus 0124): the values entry ``key`` holds for ``names``, and the fields the write
    didn't set whose value BeatNeat couldn't put back after an import (it can't read it back
    exactly, or ``JRiverClient.can_put_back`` refuses it). A field the write set takes the
    file's value, so its own value never stops the import."""

    values, unreadable = client.tag_values(key, names)
    unsafe = [
        name
        for name in names
        if not _set_by_write(name, fields_set)
        and (
            name in unreadable
            or (values.get(name) and not client.can_put_back(key, name, values[name]))
        )
    ]
    return values, unsafe


def _unsafe_message(fields: Sequence[str]) -> str:
    """0.8.64 (bus 0124): why a file isn't read again, in plain words."""

    names = ", ".join(fields)
    return (
        f"JRiver's own {names} can't be put back by BeatNeat (a character it can't send, "
        "or too long for one request), so it doesn't ask JRiver to read this file again."
    )


def _fields_of(change: Mapping[str, Any]) -> frozenset[str] | None:
    """0.8.64 (bus 0120): the tag fields a change's write set, as its receipt recorded them at
    commit time (``application/media_fields_set``); ``None``: unknown."""

    recorded = change.get("fields_set")
    if not isinstance(recorded, list):
        return None
    return frozenset(str(name) for name in recorded)


def _want_import(
    plan: _Plan,
    imports: dict[str, dict[str, Any]],
    change: Mapping[str, Any],
    local: str,
    where: tuple[str, str],
    *,
    pointed: int | None = None,
) -> None:
    """0.8.64 (bus 0120): JRiver is to read ``local`` again (one file, never its folder): where
    the write set fields, or to list a file it doesn't list yet. A write whose fields are
    unknown gets a plain reported line instead: JRiver isn't asked to read the file again and
    nothing is put back (bus 0121)."""

    fields = _fields_of(change)
    if fields is None:
        reason = "converted" if change.get("writer") == "conversion" else "fields_unknown"
        if not any(
            line.get("reason") == reason and line.get("file") == local for line in plan.lines
        ):
            plan.add({"action": "report", "file": local, "reason": reason})
        return
    server, separator = where
    item = imports.setdefault(
        _path_key(server),
        {"local": local, "server": server, "separator": separator, "fields": set()},
    )
    item["fields"].update(fields)
    if pointed is not None:
        item["pointed"] = pointed


def _tag_fields(client: JRiverClient, cache: dict[str, Any]) -> tuple[str, ...]:
    """The fields JRiver saves in file tags, read once for a preview."""

    if "tag_fields" not in cache:
        cache["tag_fields"] = client.tag_fields()
    return tuple(cache["tag_fields"])


def _tag_extra(tag_fields: Sequence[str]) -> tuple[str, ...]:
    """The tag fields an entry read asks for besides the ones every read gives (Rating)."""

    return tuple(name for name in tag_fields if name not in {RATING, FILENAME, PLAYS, LAST_PLAYED})


# 0.8.64 (bus 0120): each name of ``application/media_fields_set`` as JRiver's field.
_JRIVER_FIELD_OF: Final = {
    "title": "Name",
    "artist": "Artist",
    "album_artist": "Album Artist",
    "album": "Album",
    "track": "Track #",
    "disc": "Disc #",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "publisher": "Publisher",
    "comment": "Comment",
    "lyrics": "Lyrics",
    "rating": RATING,
}
_NAME_OF_JRIVER_FIELD: Final = {field.casefold(): name for name, field in _JRIVER_FIELD_OF.items()}


def _set_by_write(field: str, fields_set: frozenset[str]) -> bool:
    """Whether the write set JRiver's ``field`` (so the file's value stands): its name is in the
    set, or it has no name there and the write set fields without one (``other``)."""

    name = _NAME_OF_JRIVER_FIELD.get(field.casefold())
    if name is None:
        return OTHER_FIELDS in fields_set
    return name in fields_set


def _ambiguous(name: str) -> str:
    return (
        f"Two JRiver libraries are named {name}; rename one in JRiver so BeatNeat can tell "
        "them apart."
    )


def _path_key(server_path: str) -> str:
    """A server path as one comparable text (a Windows path without case)."""

    path = absolute_media_server_path(server_path)
    if path is None:
        return server_path
    return str(path).casefold() if isinstance(path, PureWindowsPath) else str(path)


def _history_empty(values: Mapping[str, str], fields: Sequence[str]) -> bool:
    """0.8.64 (bus 0109): whether an entry holds no history and none of the named own fields:
    removing it loses nothing."""

    empty = _entry_history_values(None, fields)
    return all(str(values.get(name, "")) in {empty[name], ""} for name in (*HISTORY_NAMES, *fields))


def _moved_exactly(
    carry: Mapping[str, Any], values: Mapping[str, str], fields: Sequence[str]
) -> bool:
    """0.8.64 (bus 0109): whether ``carry`` (a removed-copy carry line) moved exactly the history
    and own fields an entry holds now (``source_now``, what the entry held at its preview)."""

    source = carry.get("source_now")
    if not isinstance(source, Mapping):
        return False
    empty = _entry_history_values(None, fields)
    names = (*HISTORY_NAMES, *fields)
    return all(
        str(source.get(name, empty[name])) == str(values.get(name, empty[name])) for name in names
    )


def _count(text: object) -> int:
    """A history number's text as a count (anything else counts as none)."""

    value = str(text or "").strip()
    return int(value) if value.isdigit() else 0


def _replanned_carry(
    line: Mapping[str, Any], now: Mapping[str, str], fields: Sequence[str]
) -> dict[str, str]:
    """0.8.64 (T1018): a removed copy's carry planned again against the kept entry as it is
    (one this send's import made), with the history and policies its preview journaled."""

    carry = plan_history_carry(
        _values_history(now),
        [_values_history(line["history"])],
        rating_policy=str(line.get("rating_policy") or RATING_POLICY),
        play_count_policy=str(line.get("play_policy") or PLAY_POLICY),
    )
    given = {
        name: str(line["new"][name]) for name in fields if name in line["new"] and not now.get(name)
    }
    return {**_history_values(carry.after), **given}


def _history_held(client: JRiverClient, line: Mapping[str, Any]) -> bool:
    """0.8.64 (T1018): whether JRiver lists the removed copy's old entry at its file, still
    holding the history its carry gave (as many plays or more, a last played as late, and a
    rating where it had one: a rating set in JRiver since is its own): undoing the carry then
    leaves the history somewhere."""

    source, held = line.get("source_path"), line.get("source_now")
    if not isinstance(source, str) or not isinstance(held, Mapping):
        return False
    separator = "\\" if "\\" in source else "/"
    entry = client.entry_by_path(source, separator)
    if entry is None:
        return False
    have = entry.values()
    return all(
        bool(str(have.get(name, "")).strip("0 "))
        if name == RATING
        else _holds(name, str(have.get(name, "")), str(held.get(name, "")))
        for name in HISTORY_NAMES
        if str(held.get(name, "")).strip("0 ")
    )


def _holds(name: str, have: str, target: str) -> bool:
    """Whether an entry holding ``have`` holds what ``target`` gives: as many plays or more, a
    last played time as late or later, any other field exactly."""

    if name in {PLAYS, LAST_PLAYED}:
        return _count(have) >= _count(target)
    return have == target


def _give_back(
    before: Mapping[str, str],
    after: Mapping[str, str],
    now: Mapping[str, str],
    fields: Sequence[str],
    *,
    others: int = 0,
    walk: Callable[[str, object], object] | None = None,
    standing: Sequence[Mapping[str, Any]] = (),
    newer: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]] = (),
) -> tuple[dict[str, str], list[dict[str, str]]]:
    """0.8.64: what the kept entry holds after giving back exactly what a carry moved
    (``before`` and ``after`` it; ``now``), and why a field it can't reverse stays. T1018s/t:
    the plays that come off are the carry's own share, while the entry still holds it and
    ``others`` (its own plays from before any carry, and the shares of the other carries
    standing on it); a value it goes back to that an earlier carry in its chain put there, taken
    back since, goes back to what that carry replaced (``walk``, ``_carry_chain``); and a value
    another carry standing on it gave (``standing``) stays, said so, as does one a newer carry
    still standing on it moved (``newer``: before and after; T1018v). A missing value is never
    written as text: it stays empty."""

    new = dict(now)
    kept: list[dict[str, str]] = []
    for name in (RATING, PLAYS, LAST_PLAYED, *fields):
        was, carried, has = before.get(name, ""), after.get(name, ""), now.get(name, "")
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
                new[name] = str(_count(has) - moved)
            continue
        if carried == was:
            continue  # the carry didn't move it
        movers = [
            after
            for before, after in newer
            if str(before.get(name, "")) != str(after.get(name, ""))
        ]
        if movers:
            word = _FIELD_WORDS.get(name, name)
            kept.append(
                {
                    "field": name,
                    "message": f"A newer removed copy's carry still on the kept copy set its "
                    f"{word}, so it stays."
                    if any(str(after.get(name, "")) == has for after in movers)
                    else f"The kept copy's {word} changed since the carry, so it stays.",
                }
            )
            continue
        walked = walk(name, was) if walk is not None else was
        was = "" if walked is None else str(walked)
        if has == carried:
            new[name] = was
        elif any(str(after.get(name, "")) == has for after in standing):
            kept.append(
                {
                    "field": name,
                    "message": "Another removed copy's carry still on the kept copy gave its "
                    f"{_FIELD_WORDS.get(name, name)}, so it stays.",
                }
            )
        elif name == LAST_PLAYED and _count(has) > _count(carried):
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
                    "message": f"The kept copy's {_FIELD_WORDS.get(name, name)} changed since "
                    "the carry, so it stays.",
                }
            )
    return new, kept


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
    fields: Sequence[str],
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
        for name in (*HISTORY_NAMES, *fields)
        if str(me["before"].get(name, "")) != str(me["after"].get(name, ""))
        and any(
            str(record["before"].get(name, "")) != str(record["after"].get(name, ""))
            for record in newer
        )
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


def duplicate_restore(factory: sessionmaker[Session], receipt: str, path: str) -> str | None:
    """0.8.64: the duplicate removal (its operation id) a completed Duplicates restore under
    ``receipt`` brought ``path`` back from, or ``None`` for any other receipt."""

    try:
        events = DuplicateRecoveryEventStore(factory).load_operation(receipt)
    except ValueError:
        return None
    if len(events) != 2:
        return None
    head = events[-1]
    details = head.payload.get("details")
    parent = details.get("parent_operation_id") if isinstance(details, dict) else None
    if (
        head.event_type != "COMPLETED"
        or head.transaction_kind != "duplicate_restore"
        or head.payload.get("source_path") != path
        or not isinstance(parent, str)
        or not parent
    ):
        return None
    return parent


def duplicate_removal(
    factory: sessionmaker[Session], receipt: str, path: str
) -> dict[str, Any] | None:
    """0.8.64: the completed duplicate removal journaled under ``receipt`` for ``path`` (its
    kept copy, playlist target and destination), or ``None`` for any other receipt."""

    try:
        events = DuplicateRecoveryEventStore(factory).load_operation(receipt)
    except ValueError:
        return None
    if len(events) != 2:
        return None
    head = events[-1]
    details = head.payload.get("details")
    if (
        head.event_type != "COMPLETED"
        or head.transaction_kind not in _REMOVAL_KINDS
        or head.payload.get("source_path") != path
        or not isinstance(details, dict)
        or details.get("path") != path
        or not isinstance(details.get("duplicate_run_id"), str)
        or details.get("destination") not in _REMOVAL_DESTINATIONS
    ):
        return None
    kept = details.get("duplicate_kept_path")
    target = details.get("duplicate_playlist_target")
    if not isinstance(kept, str) or not kept:
        return None
    return {
        "kept_path": kept,
        "playlist_target": target if isinstance(target, str) and target else kept,
        "destination": details["destination"],
        "run_id": details["duplicate_run_id"],
        "group_id": details.get("duplicate_group_id"),
    }


def _changes(
    changes: Sequence[MediaChange],
    moves: Sequence[MediaMove],
    mappings: Sequence[NetworkPathMapping],
) -> list[dict[str, Any]]:
    """The receipt's changes JRiver cares about: audio files under a mapped folder."""

    moved_from = {new: old for old, new in moves}
    moved_old = {old for old, _new in moves}
    items: list[dict[str, Any]] = []
    for path, kind in changes:
        if not _audio(path):
            continue
        if kind == "created" and path in moved_from:
            old = moved_from[path]
            if map_network_path(path, mappings) or map_network_path(old, mappings):
                items.append({"kind": "move", "path": path, "from_path": old})
            continue
        if kind == "deleted" and path in moved_old:
            continue
        if map_network_path(path, mappings) is not None:
            items.append({"kind": kind, "path": path})
    return items


def _offset_progress(
    progress: Callable[[int, int, str], None] | None, base: int, total: int
) -> Callable[[int], None] | None:
    if progress is None:
        return None

    def report(step: int) -> None:
        progress(base + step, total, "Updating JRiver")

    return report


def _outcome(
    follow_up: str,
    status: str,
    counts: Mapping[str, int],
    done: int,
    *,
    reason: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "follow_up_id": follow_up,
        "status": status,
        **counts,
        "done_count": done,
        **({"reason": reason} if reason else {}),
        **(extra or {}),
    }


# 0.8.64 (bus 0108): the reasons a JRiver send pauses its own run (``runs.SELF_PAUSE_REASONS``).
PAUSE_SIGN_IN_REFUSED: Final = "jriver_sign_in_refused"
PAUSE_NOT_ANSWERING: Final = "jriver_not_answering"
PAUSE_PLAYLIST_SHORT: Final = "jriver_playlist_short"
_NO_ANSWER: Final = "JRiver didn't answer. Paused; Continue picks up at this entry."


def _short_words(name: str) -> str:
    return (
        f'JRiver holds only a part of "{name}" now. Continue adds the rest, or Undo puts the old '
        "list back."
    )


def _self_pause(reason: str, message: str = "") -> dict[str, Any]:
    """A send JRiver cut off: its run pauses itself, with the reason in plain words."""

    if reason == "playlist_short":
        stop_reason = PAUSE_PLAYLIST_SHORT
    elif reason == "token_refused":
        stop_reason, message = (
            PAUSE_SIGN_IN_REFUSED,
            "JRiver refused the sign-in twice; Continue tries again.",
        )
    elif reason == "credential_rejected":
        stop_reason, message = (
            PAUSE_SIGN_IN_REFUSED,
            "JRiver refused the sign-in; check JRiver's user and password in Settings, then "
            "Continue.",
        )
    elif reason.startswith("certificate"):
        stop_reason, message = (
            PAUSE_NOT_ANSWERING,
            "JRiver's certificate changed; check it in Settings, then Continue.",
        )
    else:
        stop_reason, message = PAUSE_NOT_ANSWERING, "JRiver didn't answer; Continue tries again."
    return {"paused": True, "stop_reason": stop_reason, "message": message, "reason": reason}


def _reason(error: Exception) -> str:
    reason = getattr(error, "reason", "") or ""
    if reason in {"unreachable", "slow"}:
        return "not_answering"
    if isinstance(error, JRiverError) and getattr(error, "status", None) == 401:
        return "credential_rejected"
    return reason or "failed"


__all__ = [
    "GONE_ENTRY",
    "LABEL",
    "PLAYLIST_COPY_KIND",
    "SERVER",
    "UNDO_OPERATION",
    "FollowUpRefused",
    "JRiverFollowUp",
    "JRiverSettings",
    "gone_from_jriver",
    "jriver_requester",
    "separator_for",
    "summarize",
]
