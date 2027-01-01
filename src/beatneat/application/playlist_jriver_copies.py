"""A playlist copied to a playlist in JRiver Media Center (0.9.12).

``application/playlist_copies`` reads the playlist, asks and answers; this module knows JRiver.

* The person makes an empty playlist in JRiver, and BeatNeat fills it: no way to make one has been
  proven on a real JRiver. BeatNeat fills only an empty playlist, or one that still holds exactly
  what BeatNeat put there for the same playlist. Smartlists and groups are never touched.
* A song goes along when JRiver lists its file. The others are named in the preview.
* The write is a follow-up of the shared media server journal (kind ``playlist_copy``) and goes
  through :class:`JRiverFollowUp`: the old list is kept first, the new one is read back, and what
  was cut off can continue or be put back. So Undo gives the old list back, and never over a
  playlist that somebody changed since.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Collection, Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final

from beatneat.application.jriver_follow_up import (
    GONE_ENTRY,
    LABEL,
    PLAYLIST_COPY_KIND,
    SERVER,
    FollowUpRefused,
    JRiverFollowUp,
    JRiverSettings,
    separator_for,
)
from beatneat.application.jriver_playlists import keys_digest
from beatneat.application.media_server_follow_up_recovery import (
    RESUMABLE,
    line_backups,
    line_states,
)
from beatneat.application.media_server_settings import (
    NetworkPathMapping,
    _longest_mapping,
    local_path_for_server,
    map_network_path,
)
from beatneat.application.playlist_contract import (
    ArrangeChange,
    ChangeState,
    Choice,
    PlaylistControls,
    PlaylistEntry,
    PlaylistNotice,
    PlaylistReading,
    PlaylistRef,
    WriteResult,
    blocked,
)
from beatneat.application.playlist_copy_memory import (
    CopyMemory,
    Remembered,
    copy_identity,
    song_key,
)
from beatneat.application.playlist_export import LeftOutReason
from beatneat.application.playlist_file_writer import PlaylistFileRefused, refuse
from beatneat.db.media_server_follow_up import OPEN_STATES, STEP_STATES, PlaylistHead
from beatneat.db.plex_repair_journal import JournalEntry, JournalEvent, validate_hex_id
from beatneat.providers.media_server_http import MediaServerRequestError
from beatneat.providers.media_server_jriver import JRiverClient, JRiverListedTwice, JRiverSupport

LONGEST_NAME: Final = 120
# A folder is asked for in one request when this many of the playlist's songs are in it. Only a
# folder this deep in the mapped one: a search also finds what is in the folders inside it.
_SONGS_FOR_FOLDER, _DEPTH_FOR_FOLDER = 3, 2
_CHECK_JRIVER: Final = "Check JRiver in Settings, then try again."
READ_ONLY: Final = "JRiver lets BeatNeat read only. Enter a JRiver user who may change things."
NOT_TESTED: Final = "BeatNeat's playlist copies are not tested with this version of JRiver yet."
SIGN_IN: Final = "JRiver refused the user name or the password."
NO_SIGN_IN: Final = "BeatNeat has no user name and password for JRiver."
SAME_NAMES: Final = "JRiver has two libraries with one name, so BeatNeat can't tell them apart."
OTHER_LIBRARY: Final = "JRiver has another library open now."
WRITTEN_AGAIN: Final = (
    "BeatNeat wrote this copy again since. Undo the newer change first, then this one."
)
CHANGED_SINCE: Final = "This playlist was changed in JRiver since. It was left alone."
NOTHING_DONE: Final = "Stopped. Nothing was changed in JRiver."
GO_ON: Final = "Continue it or put the old list back under History on the Playlists page."
NOTHING_SENT: Final = "Nothing was changed in JRiver."
_OLD_SONGS: Final = "Looking for the old songs in JRiver."
_UNDOING: Final = frozenset({"UNDO_STARTED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"})
# JRiver never took this copy, or its Undo ended: an older one may stand there again.
_NOT_THERE: Final = frozenset({"ENTRY_REFUSED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"})
_OVER: Final = frozenset({"COMPLETED", "CANCELLED", "UNDONE"})


class PlaylistStopped(Exception):
    """The person stopped the search for the songs. Nothing was saved or written."""


@dataclass(frozen=True, slots=True)
class FoundSongs:
    """JRiver's entry of each place in the new order: its key, or why the song stays behind.
    ``proof``: one of the files with its key, so a send can tell that it is the same library.
    ``full_at``: when JRiver was last asked for all of them. ``basis``: the folders and the library
    it was asked with."""

    keys: tuple[int | LeftOutReason, ...]
    proof: Mapping[str, list[str]]
    full_at: str = ""
    basis: str = ""

    def document(self) -> dict[str, Any]:
        return {
            "keys": list(self.keys),
            "proof": dict(self.proof),
            "full_at": self.full_at,
            "basis": self.basis,
        }

    @classmethod
    def from_document(cls, value: Mapping[str, Any]) -> FoundSongs:
        return cls(tuple(value["keys"]), value["proof"], value["full_at"], value["basis"])


@dataclass(frozen=True, slots=True)
class JRiverCopy:
    """One playlist of JRiver as it would be filled now. ``before``: what it holds."""

    reading: PlaylistReading
    places: tuple[int, ...]
    songs: FoundSongs
    name: str
    playlist_id: int
    before: tuple[int, ...]
    scope: str
    library: str | None
    support: JRiverSupport
    # When BeatNeat wrote what is there now (None: the playlist is empty).
    written_at: str | None

    @property
    def copy_id(self) -> str:
        return jriver_copy_id(self.scope, self.library, self.playlist_id, self.reading.ref)

    @property
    def entries(self) -> list[PlaylistEntry]:
        return [self.reading.entries[place] for place in self.places]

    @property
    def order(self) -> list[int]:
        return [key for key in self.songs.keys if isinstance(key, int)]

    def missed(self) -> list[PlaylistEntry]:
        """The songs that JRiver doesn't list, when its playlist would lose one now: it may hold
        them, and know them under another file name."""

        out = self.left_out
        if not out or Counter(self.before) <= Counter(self.order):
            return []
        return [entry for place, entry in enumerate(self.entries) if place in out]

    def look(self, change_id: str, old: Remembered | None, late: Collection[str]) -> Remembered:
        """What the next night needs to know of this one. ``old``: what was known before.
        ``late``: songs that the playlist can hold though JRiver doesn't list them now."""

        songs, stays = tuple(song_key(entry) for entry in self.entries), set(self.order)
        files = {} if old is None else old.files()
        gone = {key: files[key] for key in self.before if key in files and key not in stays}
        if old is not None and (late or self.before == tuple(self.order)):
            gone |= dict(old.gone)  # nothing was written, so the last write is still the last
        found = zip(songs, self.songs.keys, strict=True)
        return Remembered(
            change_id,
            songs,
            tuple(None if song in late else key for song, key in found),
            self.songs.full_at,
            self.songs.basis,
            self.reading.origin,
            tuple(gone.items()),
        )

    @property
    def left_out(self) -> dict[int, LeftOutReason]:
        return {place: key for place, key in enumerate(self.songs.keys) if not isinstance(key, int)}

    @property
    def replaces(self) -> dict[str, Any] | None:
        if self.written_at is None:
            return None
        return {"songs": len(self.before), "changed_at": self.written_at}

    def evidence(self) -> str:
        """Everything the question rests on. Another value at the write refuses it."""

        what = [
            self.reading.digest,
            self.places,
            self.songs.keys,
            self.name,
            self.playlist_id,
            keys_digest(self.before),
            self.scope,
            self.library,
        ]
        return hashlib.sha256(json.dumps(what).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class WrittenCopy:
    """A playlist in JRiver that BeatNeat filled last, as the journal has it."""

    scope: str
    library: str | None
    playlist_id: int
    playlist: PlaylistRef
    playlist_name: str
    name: str
    written_at: str
    change_id: str
    # The change that stopped while it was filling this playlist, if there is one.
    stopped: ArrangeChange | None = None

    @property
    def copy_id(self) -> str:
        return jriver_copy_id(self.scope, self.library, self.playlist_id, self.playlist)


def jriver_copy_id(scope: str, library: str | None, playlist_id: int, playlist: PlaylistRef) -> str:
    return copy_identity(SERVER, scope, library, playlist_id, playlist)


@dataclass(frozen=True, slots=True)
class _Session:
    view: JRiverSettings
    client: JRiverClient
    support: JRiverSupport
    library: str | None


class JRiverCopies:
    """Fills playlists in JRiver, lists what it did, and undoes it. ``memory``: what a copy's last
    look found, which saves JRiver most of the questions."""

    def __init__(self, follow_up: JRiverFollowUp, memory: CopyMemory) -> None:
        self.follow_up, self.memory = follow_up, memory
        # The old songs that ``look_first`` found in JRiver a moment ago.
        self._checked: frozenset[int] = frozenset()

    # ---- where it can go -------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.follow_up.view().connection.enabled

    @property
    def scope(self) -> str | None:
        """What the journal calls the JRiver of Settings. None: it is switched off."""

        view = self.follow_up.view()
        return view.scope if view.connection.enabled and view.configured else None

    def blocked(self) -> PlaylistNotice | None:
        """Why no playlist can go to JRiver, as far as Settings say (no request)."""

        view = self.follow_up.view()
        if view.connection.enabled and view.configured:
            return None
        return replace(blocked("not_set_up", program=LABEL), help="Set it up in Settings first.")

    def _connect(self) -> _Session:
        """JRiver, ready for a write, or :class:`PlaylistFileRefused` with the reason."""

        block = self.blocked()
        if block is not None:
            raise PlaylistFileRefused(block)
        view = self.follow_up.view()
        try:
            client = self.follow_up.client(view)
        except FollowUpRefused as error:
            raise refuse("cannot_fill", detail=NO_SIGN_IN) from error
        support = self.follow_up.support(client)
        client.login()
        if client.read_only:
            raise refuse("cannot_fill", detail=READ_ONLY)
        if not (support.field_changes and support.playlist_edits):
            raise refuse("cannot_fill", detail=NOT_TESTED)
        library = client.library()
        if library.ambiguous is not None:
            raise refuse("cannot_fill", detail=SAME_NAMES)
        return _Session(view, client, support, library.identity)

    # ---- the preview -----------------------------------------------------------------------------
    def make(
        self,
        reading: PlaylistReading,
        places: Sequence[int],
        name: str | None,
        controls: PlaylistControls,
        *,
        songs: FoundSongs | None = None,
        known: Remembered | None = None,
    ) -> JRiverCopy:
        """What the playlist would hold. The playlist comes first, so a wrong name is said before
        a long search. ``songs``: what the preview found, for the write a moment later. ``known``:
        what the last look at this copy found, so that JRiver is only asked for the rest."""

        name = _name(reading.name if name is None else name)
        try:
            session = self._connect()
            playlist_id = self._playlist(session, name)
            before = session.client.playlist_keys(playlist_id)
            written_at = None
            if before:
                written_at = self._written_at(session, playlist_id, reading.ref, before)
                if written_at is None:
                    raise refuse("copy_not_ours", name=name)
            if songs is None:
                songs = _find_songs(
                    session, [reading.entries[place] for place in places], known, before, controls
                )
        except MediaServerRequestError as error:
            raise PlaylistFileRefused(_no_answer(error)) from error
        return JRiverCopy(
            reading,
            tuple(places),
            songs,
            name,
            playlist_id,
            before,
            session.view.scope,
            session.library,
            session.support,
            written_at,
        )

    def _playlist(self, session: _Session, name: str) -> int:
        """The one ordinary playlist of this name that no change left half done."""

        listed = session.client.playlists()
        named = [item for item in listed if item.name == name]
        static = [item for item in named if item.static]
        if not static:
            raise refuse("copy_smart" if named else "copy_missing", name=name)
        if len(static) > 1:
            raise refuse("copy_several", name=name)
        playlist_id = static[0].playlist_id
        for change in self._open_entries():
            if change.started.get("playlist_id") == playlist_id and (
                change.scope == session.view.scope
            ):
                notice = blocked("open_change", playlist=name, change_id=change.entry_id)
                raise PlaylistFileRefused(notice)
        unfinished = self.follow_up.unfinished_playlists(session.client, listed, session.library)
        if playlist_id in unfinished:
            raise refuse("open_change", playlist=name)
        return playlist_id

    def _written_at(
        self, session: _Session, playlist_id: int, ref: PlaylistRef, now: Sequence[int]
    ) -> str | None:
        """When BeatNeat put exactly this list there for this playlist (None: it did not)."""

        scope = session.view.scope
        heads = self.follow_up.journal.playlist_heads(
            PLAYLIST_COPY_KIND, scope, passing=_NOT_THERE, playlist_id=playlist_id
        )
        standing = heads[0].standing if heads else None
        entry = None if standing is None else self.follow_up.journal.entry(standing)
        if entry is None:
            return None
        applied = _applied(self.follow_up.journal.events(entry.entry_id))
        same = (
            entry.started.get("playlist") == str(ref)
            and entry.started.get("library") == session.library
            and applied is not None
            and self._still_ours(scope, playlist_id, applied, keys_digest(now))
        )
        return entry.updated_at.isoformat() if same else None

    def written(self) -> tuple[WrittenCopy, ...]:
        """The copies in the JRiver of Settings, as far as the journal says (no request)."""

        journal, scope = self.follow_up.journal, self.scope
        if scope is None:
            return ()
        heads = [
            (head, head.standing)
            for head in journal.playlist_heads(PLAYLIST_COPY_KIND, scope, passing=_NOT_THERE)
        ]
        began = journal.started([standing for _head, standing in heads if standing is not None])
        found = []
        for head, standing in heads:
            if standing is None or standing not in began:
                continue
            started, moment = began[standing]
            library = started.get("library")
            found.append(
                WrittenCopy(
                    scope,
                    None if library is None else str(library),
                    head.playlist_id,
                    PlaylistRef.parse(started["playlist"]),
                    str(started["name"]),
                    str(started["copy_name"]),
                    moment.isoformat(),
                    standing,
                    self._stopped(head),
                )
            )
        return tuple(found)

    def _stopped(self, head: PlaylistHead) -> ArrangeChange | None:
        if head.state in _OVER and head.line != "ENTRY_BACKUP":
            return None  # it came to its end
        change = self.change(head.newest)
        return change if change is not None and change.state == "open" else None

    def _still_ours(self, scope: str, playlist_id: int, applied: JournalEvent, now: str) -> bool:
        """Whether nobody but BeatNeat changed the playlist since. When a copy of a song leaves
        the library, BeatNeat puts the one it keeps in its place there."""

        written = str(applied.details["after"]["sha256"])
        if now == written:
            return True
        steps = self.follow_up.journal.playlist_steps(scope, playlist_id, after=applied.sequence)
        for before, after in reversed(steps):
            if after == now:
                now = before
            if now == written:
                return True
        return False

    # ---- the write -------------------------------------------------------------------------------
    def write(self, made: JRiverCopy, change_id: str) -> WriteResult:
        """Journal it, fill the playlist and read it back. An error leaves a change that
        :meth:`change` describes, or none."""

        follow_up, order = self.follow_up, made.order
        with follow_up.locked(), follow_up.saving_state():
            follow_up.journal.start(
                made.scope,
                f'{LABEL}: copy a playlist to "{made.name}".',
                {
                    "server": SERVER,
                    "kind": PLAYLIST_COPY_KIND,
                    "playlist": str(made.reading.ref),
                    "name": made.reading.name,
                    "copy_name": made.name,
                    "playlist_id": made.playlist_id,
                    "library": made.library,
                    "songs": len(order),
                    "receipts": [],
                    "changes": [],
                },
                follow_up_id=change_id,
            )
            line = {
                "n": 0,
                "action": "playlist",
                "file": made.name,
                "playlist_id": made.playlist_id,
                "name": made.name,
                "count": len(made.before),
                "sha256": keys_digest(made.before),
                "order": order,
                "targets": dict(made.songs.proof),
            }
            follow_up.journal.append(
                change_id,
                made.scope,
                "PREVIEWED",
                f'{LABEL}: {len(order):,} songs for "{made.name}".',
                {
                    "confirmation_id": change_id,
                    "lines": [line],
                    "version": made.support.document(),
                    "kind": PLAYLIST_COPY_KIND,
                    "library": made.library,
                },
            )
            return self._send(change_id)

    def _send(self, change_id: str) -> WriteResult:
        sent = self.follow_up.send(change_id, continuing=True)
        entry = self.follow_up.journal.entry(change_id)
        if sent["status"] == "waiting" and entry is not None:
            if entry.state == "PREVIEWED":  # nothing was sent, and nothing waits
                self.follow_up.journal.cancel_open(entry)
                return WriteResult("refused", _waiting_words(sent), help=_CHECK_JRIVER)
            choices = self._choices(change_id)
            return WriteResult(
                "interrupted", _waiting_words(sent), change_id, (), choices, _CHECK_JRIVER
            )
        return self._ended(change_id)

    def _ended(self, change_id: str) -> WriteResult:
        change = self.change(change_id)
        if change is None:
            raise ValueError("BeatNeat has no such change of a playlist.")
        if change.state == "closed":
            return WriteResult("refused", change.message)
        applied = _applied(self.follow_up.journal.events(change_id))
        if change.state == "done" and applied is not None:
            count = int(applied.details["after"]["count"])
            words = (
                f'BeatNeat put {_songs(count)} into "{change.copy_name}" in JRiver. It read the '
                "playlist back and compared every song."
            )
            return WriteResult("applied", words, change_id, (), change.choices)
        helps = GO_ON if "put_back" in change.choices else ""
        return WriteResult("interrupted", change.message, change_id, (), change.choices, helps)

    # ---- what was done ---------------------------------------------------------------------------
    def _choices(self, change_id: str) -> tuple[Choice, ...]:
        change = self.change(change_id)
        return () if change is None else change.choices

    def _open_entries(self) -> list[JournalEntry]:
        states = (*OPEN_STATES, *STEP_STATES, *_UNDOING)
        return [
            entry
            for entry in self.follow_up.journal.journal.head_entries(states)
            if entry.started.get("kind") == PLAYLIST_COPY_KIND
        ]

    def changes(self, limit: int) -> tuple[ArrangeChange, ...]:
        """The newest copies first, and every open one. One that never began is none."""

        journal = self.follow_up.journal
        entries = {entry.entry_id: entry for entry in self._open_entries()}
        for entry in journal.entries_of_kind(PLAYLIST_COPY_KIND, limit=limit):
            entries.setdefault(entry.entry_id, entry)
        return tuple(
            self._described(entry) for entry in entries.values() if entry.state != "CANCELLED"
        )

    def change(self, change_id: str) -> ArrangeChange | None:
        try:
            validate_hex_id(change_id, "A change id")
        except ValueError:
            return None
        entry = self.follow_up.journal.entry(change_id)
        if entry is None or entry.started.get("kind") != PLAYLIST_COPY_KIND:
            return None
        return self._described(entry)

    def _described(self, entry: JournalEntry) -> ArrangeChange:
        started = entry.started
        events = self.follow_up.journal.events(entry.entry_id)
        state, message, choices = _state(entry, events, str(started["copy_name"]))
        return ArrangeChange(
            entry.entry_id,
            PlaylistRef.parse(started["playlist"]),
            str(started["name"]),
            state,
            entry.updated_at.isoformat(),
            message,
            choices,
            str(started["copy_name"]),
            SERVER,
        )

    def look_first(
        self, change_id: str, choice: Choice, controls: PlaylistControls
    ) -> WriteResult | None:
        """What an Undo needs to know of JRiver and what takes long, before the right to write is
        taken: whether the playlist still holds the copy, and whether JRiver still has every song
        of the old list. An Undo that can't work raises here and can be tried again later. The
        engine looks at the playlist once more itself."""

        journal = self.follow_up.journal
        entry = journal.entry(change_id)
        if entry is None or choice == "continue":
            return None
        events = journal.events(change_id)
        backup = line_backups(events).get(0)
        if backup is None:
            return None  # nothing was sent
        if choice == "undo" and self._newer(entry):
            raise ValueError(WRITTEN_AGAIN)
        controls.progress(f'Checking "{entry.started["copy_name"]}" in JRiver.')
        try:
            self._checked = self._old_songs(entry, events, backup["values"], choice, controls)
        except PlaylistStopped:
            return WriteResult("stopped", NOTHING_DONE, change_id)
        except MediaServerRequestError as error:
            raise ValueError(_no_answer(error).reason) from error
        return None

    def _newer(self, entry: JournalEntry) -> bool:
        """Whether BeatNeat filled this playlist again since, and that still stands."""

        heads = self.follow_up.journal.playlist_heads(
            PLAYLIST_COPY_KIND,
            entry.scope,
            passing=_NOT_THERE,
            playlist_id=int(entry.started["playlist_id"]),
        )
        return any(head.standing not in {None, entry.entry_id} for head in heads)

    def _old_songs(
        self,
        entry: JournalEntry,
        events: Sequence[JournalEvent],
        old: Mapping[str, Any],
        choice: Choice,
        controls: PlaylistControls,
    ) -> frozenset[int]:
        """The entries that come back into the playlist, each found in JRiver's library."""

        view, applied = self.follow_up.view(), _applied(events)
        client = self.follow_up.client(view)
        client.login()
        listed = {item.playlist_id for item in client.playlists() if item.static}
        playlist_id = int(entry.started["playlist_id"])
        if playlist_id not in listed:
            raise ValueError(blocked("copy_missing", name=entry.started["copy_name"]).reason)
        now = client.playlist_keys(playlist_id)
        if keys_digest(now) == old["sha256"]:
            return frozenset()
        if (
            choice == "undo"
            and applied is not None
            and keys_digest(now) != applied.details["after"]["sha256"]
        ):
            raise ValueError(CHANGED_SINCE)
        before = self.follow_up.snapshots.load(old["snapshot_id"], old["sha256"])
        keys = frozenset(before) - set(now)
        library = entry.started.get("library")
        ref = PlaylistRef.parse(entry.started["playlist"])
        look = self.memory.get(jriver_copy_id(entry.scope, library, playlist_id, ref))
        paths = {} if look is None else look.files()
        if _still_there(client, keys, paths, view.connection.mappings, controls):
            return keys
        if choice == "undo" or "continue" in self._described(entry).choices:
            raise ValueError(GONE_ENTRY)
        return frozenset()  # Put back is all that is left: the engine closes the change

    def settle(self, change_id: str, choice: Choice, controls: PlaylistControls) -> WriteResult:
        """Undo a copy, or continue or put back one that stopped."""

        follow_up = self.follow_up
        entry = follow_up.journal.entry(change_id)
        if entry is None:
            raise ValueError("BeatNeat has no such change of a playlist.")
        if not controls.begin_write(f'Changing "{entry.started["copy_name"]}" in JRiver.'):
            return WriteResult("stopped", NOTHING_DONE, change_id)
        with follow_up.locked(), follow_up.saving_state():
            if choice == "continue":
                return self._send(change_id)
            events = follow_up.journal.events(change_id)
            if not line_backups(events) and entry.state not in _UNDOING:
                follow_up.journal.cancel_open(entry)
                return WriteResult("undone", NOTHING_SENT, change_id)
            try:
                result = follow_up.undo(change_id, listed=self._checked)
            except MediaServerRequestError as error:
                raise ValueError(_no_answer(error).reason) from error
        change = self.change(change_id)
        if change is None or change.state == "open" or result["status"] == "stopped":
            words = "" if change is None else change.message
            return WriteResult("interrupted", words, change_id, (), self._choices(change_id))
        if change.state == "undone":
            return WriteResult("undone", change.message, change_id)
        return WriteResult("kept", change.message, change_id)


# ---- the songs -----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _File:
    """A file as JRiver names it. ``folder``: where one search finds it with its neighbours ("":
    JRiver is asked for the file itself)."""

    server: str
    separator: str
    folder: str = ""


def _file(path: str, mappings: Sequence[NetworkPathMapping]) -> _File | None:
    match = _longest_mapping(path, mappings)
    server = None if match is None else map_network_path(path, (match[0],))
    if match is None or server is None:
        return None
    separator, depth = separator_for(match[0]), len(match[1]) - 1
    pure = PureWindowsPath(server) if separator == "\\" else PurePosixPath(server)
    return _File(server, separator, str(pure.parent) if depth >= _DEPTH_FOR_FOLDER else "")


def _find_songs(
    session: _Session,
    entries: Sequence[PlaylistEntry],
    known: Remembered | None,
    holds: Collection[int],
    controls: PlaylistControls,
) -> FoundSongs:
    """JRiver's entry of every song. What the last look found counts where the playlist is as it
    was then, for the entries that JRiver's playlist holds now (``holds``)."""

    mappings, now = session.view.connection.mappings, datetime.now(UTC)
    basis = hashlib.sha256(
        json.dumps([[(m.local_root, m.server_root) for m in mappings], session.library]).encode()
    ).hexdigest()
    keys: dict[str, int] = {}
    if known is not None:
        songs = [song_key(entry) for entry in entries]
        places, held = known.still_known(songs, basis, now), frozenset(holds)
        keys = {songs[place]: key for place, key in places.items() if key in held}
    files = {path: _file(path, mappings) for path in dict.fromkeys(e.path for e in entries) if path}
    asked = {path: file for path, file in files.items() if file is not None and path not in keys}
    found: dict[str, int | LeftOutReason] = {
        path: "outside" if file is None else keys.get(path, "not_listed")
        for path, file in files.items()
    }
    found |= _keys_of(session.client, asked, controls, "Looking for the songs in JRiver.")
    proof = next(
        (
            {str(key): [file.server, file.separator]}
            for path, file in files.items()
            if file is not None and isinstance(key := found[path], int)
        ),
        {},
    )
    full = known.full_at if keys and known is not None else now.isoformat()
    return FoundSongs(
        tuple(found[entry.path] if entry.path else "no_file" for entry in entries),
        proof,
        full,
        basis,
    )


def _keys_of[Name: Hashable](
    client: JRiverClient, files: Mapping[Name, _File], controls: PlaylistControls, words: str
) -> dict[Name, int | LeftOutReason]:
    """JRiver's entry of every file, asked once for each file or, for an album, for its folder."""

    wanted: dict[tuple[str, str], list[tuple[Name, str]]] = defaultdict(list)
    for name, file in files.items():
        wanted[file.folder, file.separator].append((name, file.server))
    found: dict[Name, int | LeftOutReason] = {}
    for (folder, separator), some in wanted.items():
        listed = None
        if folder and len(some) >= _SONGS_FOR_FOLDER:
            _go_on(controls, len(found), len(files), words)
            listed = _folder(client, folder, separator)
        for name, server in some:
            if listed is None:
                _go_on(controls, len(found), len(files), words)
                found[name] = _entry(client, server, separator)
            else:
                exact = server.casefold() if separator == "\\" else server
                found[name] = listed.get(exact, "not_listed")
    return found


def _go_on(controls: PlaylistControls, done: int, total: int, words: str) -> None:
    """Before each question to JRiver: say how far it is, or stop."""

    if controls.is_cancelled():
        raise PlaylistStopped
    controls.position(done, total, words)


def _entry(client: JRiverClient, server: str, separator: str) -> int | LeftOutReason:
    try:
        entry = client.entry_by_path(server, separator)
    except JRiverListedTwice:
        return "listed_twice"
    except ValueError:
        return "characters"
    return "not_listed" if entry is None else entry.key


def _folder(
    client: JRiverClient, folder: str, separator: str
) -> dict[str, int | LeftOutReason] | None:
    """The entries of one folder by file name. None: ask for each file instead."""

    listed: dict[str, int | LeftOutReason] = {}
    try:
        entries = client.folder_entries(folder, separator)
    except ValueError:
        return None
    except MediaServerRequestError as error:
        if error.reason != "too_large":
            raise
        return None
    for entry in entries:
        name = entry.filename.casefold() if separator == "\\" else entry.filename
        listed[name] = "listed_twice" if name in listed else entry.key
    return listed


def _still_there(
    client: JRiverClient,
    keys: Collection[int],
    paths: Mapping[int, str],
    mappings: Sequence[NetworkPathMapping],
    controls: PlaylistControls,
) -> bool:
    """Whether JRiver's library still has all of these entries. It tells an entry's file name even
    after the entry was removed, so only a search says more. ``paths``: the files they had."""

    files = {key: file for key in keys if (file := _file(paths.get(key, ""), mappings))}
    found = _keys_of(client, files, controls, _OLD_SONGS)
    others: dict[int, _File] = {}
    for key in keys:
        if found.get(key) == key:
            continue
        _go_on(controls, len(others), len(keys), _OLD_SONGS)
        entry = client.entry(key)  # it has another file name now, or never had a known one
        if entry is None or not entry.filename:
            return False
        name = entry.filename
        local = local_path_for_server(name, mappings)
        file = None if local is None else _file(local, mappings)
        if file is None or file.server != name:
            file = _File(name, "\\" if "\\" in name else "/")
        others[key] = file
    found |= _keys_of(client, others, controls, _OLD_SONGS)
    return all(found.get(key) == key for key in keys)


# ---- words and states ----------------------------------------------------------------------------
def _name(value: str) -> str:
    name = value.strip()
    if not name or len(name) > LONGEST_NAME or not name.isprintable():
        raise ValueError("Choose a name of up to 120 characters on one line for the copy.")
    return name


def _songs(count: int) -> str:
    return f"{count:,} song{'' if count == 1 else 's'}"


def _no_answer(error: MediaServerRequestError) -> PlaylistNotice:
    if error.status == 401:
        return blocked("cannot_fill", detail=SIGN_IN)
    if error.reason in {"unreachable", "slow", ""}:
        return blocked("no_answer", program=LABEL)
    return blocked("cannot_fill", detail=str(error))


def _waiting_words(sent: Mapping[str, Any]) -> str:
    """Why JRiver took nothing, in a sentence."""

    known = {
        "connection_read_only": READ_ONLY,
        "library_ambiguous": SAME_NAMES,
        "library_changed": OTHER_LIBRARY,
        "version_not_tested": NOT_TESTED,
        "no_flag": NOT_TESTED,
        "credential_rejected": SIGN_IN,
    }
    return known.get(str(sent.get("reason"))) or blocked("no_answer", program=LABEL).reason


def _applied(events: Sequence[JournalEvent]) -> JournalEvent | None:
    """The end of the write that was read back, unless its Undo ended too."""

    if line_states(events).get(0) in {"ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"}:
        return None
    return next((event for event in reversed(events) if event.event_type == "ENTRY_APPLIED"), None)


def _state(
    entry: JournalEntry, events: Sequence[JournalEvent], name: str
) -> tuple[ChangeState, str, tuple[Choice, ...]]:
    """Where a copy stands, what to say of it, and what can be done about it."""

    line, sent = line_states(events).get(0), bool(line_backups(events))
    said = next(
        (event.message for event in reversed(events) if event.event_type.startswith("ENTRY_")), ""
    )
    if entry.state == "CANCELLED":
        return "closed", NOTHING_SENT, ()
    if entry.state == "UNDONE":
        if line == "ENTRY_UNDONE":
            return "undone", f'The old list of "{name}" in JRiver is back.', ()
        return "closed", said, ()
    if entry.state in _UNDOING:
        words = f'The Undo of "{name}" in JRiver stopped. Songs can be missing there.'
        return "open", words, ("put_back",)
    if entry.state in OPEN_STATES or entry.state in RESUMABLE:
        if entry.state == "STARTED":
            return "open", NOTHING_SENT, ("put_back",)
        words = f'BeatNeat stopped while it was filling "{name}" in JRiver.'
        if sent and line == "ENTRY_BACKUP":
            words += " Songs can be missing there."
        return "open", words, ("continue", "put_back")
    if line == "ENTRY_APPLIED":
        count = int(entry.started.get("songs") or 0)
        return "done", f'Copied {_songs(count)} to "{name}" in JRiver.', ("undo",)
    if line == "ENTRY_BACKUP":
        words = f'BeatNeat stopped while it was filling "{name}" in JRiver. Songs can be missing '
        return "open", words + "there.", ("put_back",)
    if line == "ENTRY_FAILED":
        return "done", f'JRiver did not keep every song in "{name}".', ("undo",)
    return "closed", said or NOTHING_SENT, ()


__all__ = [
    "GO_ON",
    "FoundSongs",
    "JRiverCopies",
    "JRiverCopy",
    "PlaylistStopped",
    "WrittenCopy",
    "jriver_copy_id",
]
