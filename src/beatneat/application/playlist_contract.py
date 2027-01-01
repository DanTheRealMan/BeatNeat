"""What the parts of the Playlists page agree on (0.9.11).

A **source** reads the playlists of one program, a **writer** changes them, and
``application/playlist_arranger.py`` stands between both and the page. The window and the
interfaces only see the JSON documents made here.

Three rules hold everywhere:

* **An entry, not a song.** A song can stand in a playlist twice. So a pin, an order, a repeat
  that leaves, a mark of the picture and an Undo name the *entry* (:attr:`PlaylistEntry.entry_id`).
  An entry ID is a text without meaning, unique in one reading. It holds as long as the reading's
  ``digest`` does; after a change :attr:`WriteResult.entries` has the new ones.
* **A block says why and what helps** (:class:`PlaylistNotice`), in the words of :data:`BLOCKS`.
* **Every playlist has its own answer**: its own preview, confirmation, change and result.
  Nothing adds them up.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final, Literal, Protocol, runtime_checkable

from sqlalchemy.orm import Session

from beatneat.application.write_space import drive_full, unfinished_copy
from beatneat.domain.playlist_arrange import (
    PictureMark,
    PlaylistPicture,
    PlaylistSong,
    PlaylistSpacing,
)
from beatneat.domain.playlist_files import NO_PLAYBACK, PlaylistPlayback

type Program = Literal["plex", "file"]
type SpreadBy = Literal["artist", "album", "genre", "decade", "mood"]
type Choice = Literal["undo", "continue", "put_back", "keep"]
type Document = dict[str, Any]
# Uses up a confirmation. Call it in the transaction of the change's first record (or in one of
# its own just before the first write). It raises ValueError when it was used or has expired.
type Claim = Callable[[Session], None]

PROGRAMS: Final[tuple[Program, ...]] = ("plex", "file")
SPREAD_BY: Final[tuple[SpreadBy, ...]] = ("artist", "album", "genre", "decade", "mood")
PLAYLIST_PAGE_SIZE: Final = 10_000


# ---- which playlist -----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlaylistRef:
    """One playlist of one program: Plex's rating key, or a playlist file's full path. Its text
    (``plex:41``, ``file:C:\\Music\\Drive.m3u8``) names it in every document and argument."""

    program: Program
    key: str

    def __str__(self) -> str:
        return f"{self.program}:{self.key}"

    @classmethod
    def parse(cls, value: object) -> PlaylistRef:
        program, colon, key = value.partition(":") if isinstance(value, str) else ("", "", "")
        if program not in PROGRAMS or not colon or not key.strip():
            raise ValueError("Name a playlist as plex:NUMBER or file:FULL PATH, as the list does.")
        return cls(program, key)


@dataclass(frozen=True, slots=True)
class PlaylistNotice:
    """Something a person must know about a playlist. ``reason`` is one sentence, ``help`` what
    to do about it. ``copy``: an ordinary copy can be arranged instead. ``change_id``: the open
    change that must be finished first."""

    code: str
    reason: str
    help: str = ""
    copy: bool = False
    change_id: str | None = None

    def document(self) -> Document:
        return asdict(self)


# code: (reason, help, whether an ordinary copy can be arranged instead)
BLOCKS: Final[Mapping[str, tuple[str, str, bool]]] = {
    "smart": (
        "Plex fills this smart playlist by its own rules, so its order can't be changed here.",
        "Arrange an ordinary copy. The smart playlist stays as it is.",
        True,
    ),
    "saved_rule": (
        "The saved recipe {rule} fills this playlist. Its next update would undo a new order.",
        "Change the order in the recipe, or arrange an ordinary copy.",
        True,
    ),
    "open_change": (
        "A change to the playlist {playlist} stopped before it was finished.",
        "Finish it or put the old order back first.",
        False,
    ),
    "unreadable": (
        "BeatNeat could not read this playlist. {detail}",
        "Check the playlist, then read it again.",
        False,
    ),
    "folder_off": (
        "BeatNeat can't reach the folder of this playlist: {folder}",
        "Turn on the drive or the share, then try again.",
        False,
    ),
    "too_long": (
        "BeatNeat could not read all {songs} songs in this playlist.",
        "Split it into smaller playlists first.",
        False,
    ),
    "changed": (
        "This playlist changed after it was read.",
        "Read it again to see its songs as they are now.",
        False,
    ),
    "gone": (
        "This playlist is no longer there.",
        "Read the list of playlists again.",
        False,
    ),
    "not_set_up": (
        "{program} isn't set up in BeatNeat.",
        "Set it up in Settings to see its playlists here.",
        False,
    ),
    "not_checked": (
        "BeatNeat has not finished a check for playlist files yet, so some may be missing here.",
        "Check for new playlists in Settings, then read the list again.",
        False,
    ),
    "outside": (
        "This playlist isn't in one of your music folders, so BeatNeat leaves it alone.",
        "Add its folder in Settings, or move the playlist into a music folder.",
        False,
    ),
    "not_yet": (
        "BeatNeat can't arrange {what} yet.",
        "You can look at the new order, but not apply it.",
        False,
    ),
    "import_only": (
        "This playlist is a {kind} file. The original stays as it is.",
        "Save the new order as M3U8.",
        True,
    ),
    "unsupported_file": (
        "BeatNeat can't read {kind} playlists.",
        "Save a copy as M3U8 in the program that made it.",
        False,
    ),
    "access_refused": (
        "Plex refused access to its playlists.",
        "Check the account and token in Plex settings, then read again.",
        False,
    ),
    "unreachable": (
        "BeatNeat could not reach {program}, so its playlists are missing here.",
        "Check that it is running, then read the list again.",
        False,
    ),
    "name_taken": (
        "There already is a playlist with the name {name}.",
        "Choose another name for the copy.",
        False,
    ),
    "no_recovery_folder": (
        "BeatNeat needs a recovery folder before it can change a playlist file.",
        "Choose one in Settings, then try again.",
        False,
    ),
    "export_inside": (
        "BeatNeat keeps copies for Undo in this folder.",
        "Choose a new name outside the recovery folder.",
        False,
    ),
    "export_undo_limit": (
        "This export is over 8 MB. BeatNeat can't record a replacement this large for Undo.",
        "Choose a new name and preview the export again.",
        False,
    ),
    "export_refused": (
        "{detail}",
        "Choose a new name and preview the export again.",
        False,
    ),
    "recovery_inside": (
        "The recovery folder and the playlist's music folder lie in one another.",
        "Choose a recovery folder outside your music folders in Settings.",
        False,
    ),
    "too_big": (
        "This playlist file would be larger than 8 MB. BeatNeat can't write one that large.",
        "Split it into smaller playlists first.",
        False,
    ),
    "password": (
        "An address in this playlist holds a user name or password, so BeatNeat never copies it.",
        "Take the password out of the playlist first.",
        False,
    ),
    "bad_name": (
        "A file can't have the name {name}.",
        "Choose another name for the copy.",
        False,
    ),
    "no_playlist_folder": (
        "BeatNeat doesn't know where {device} keeps its playlists.",
        "Set the playlist folder of this device in Settings.",
        False,
    ),
    "nothing_to_write": (
        "None of the songs can be written to this file.",
        "Look at the reason of each song, then choose another kind of file or another place.",
        False,
    ),
    "none_listed": (
        "JRiver lists none of these songs.",
        "Import the files in JRiver first. After a Rename, send it the waiting changes.",
        False,
    ),
    "same_file": (
        "This is the playlist itself.",
        "Choose another file.",
        False,
    ),
    "in_order": (
        "The playlist file already has this order.",
        "There is nothing to write.",
        False,
    ),
    "refused": (
        "{detail}",
        "Nothing was written.",
        False,
    ),
    "not_ours": (
        "There already is a file with this name. BeatNeat did not write it for this playlist, or "
        "it changed since then, so BeatNeat never replaces it.",
        "Choose another name for the copy.",
        False,
    ),
    # A copy to a playlist of another program (0.9.12: JRiver).
    "copy_missing": (
        'JRiver has no playlist with the name "{name}".',
        "Make an empty playlist with this name in JRiver, then check again.",
        False,
    ),
    "copy_smart": (
        'JRiver has a Smartlist or a group with the name "{name}". BeatNeat never changes one.',
        "Choose the name of an ordinary playlist.",
        False,
    ),
    "copy_several": (
        'JRiver has more than one playlist with the name "{name}".',
        "Choose another name, or rename one of them in JRiver.",
        False,
    ),
    "copy_not_ours": (
        'The playlist "{name}" in JRiver holds something else than BeatNeat put there for this '
        "playlist, so BeatNeat leaves it alone.",
        "Choose another name, or empty that playlist in JRiver first.",
        False,
    ),
    "copy_same": (
        'The playlist "{name}" in JRiver already has these songs in this order.',
        "There is nothing to write.",
        False,
    ),
    "no_answer": (
        "{program} didn't answer.",
        "Check that it is running, then try again.",
        False,
    ),
    "cannot_fill": (
        "{detail}",
        "Check JRiver in Settings, then try again.",
        False,
    ),
    # A copy that is renewed every night (0.9.12). It stays as it is.
    "source_empty": (
        "The playlist has no songs now, so its copy stays as it was.",
        "BeatNeat renews the copy when the playlist has songs again.",
        False,
    ),
    "songs_away": (
        "{folder} doesn't answer. Songs of this playlist that are there: {count}. The copy stays "
        "as it was.",
        "Turn on the drive or the share. BeatNeat then tries again.",
        False,
    ),
    "songs_missing": (
        "Songs of this playlist that BeatNeat can't find now: {count}. The copy stays as it was.",
        "Check that the files are there. After a Rename, let Plex scan its library. BeatNeat then "
        "tries again. To go without these songs, copy the playlist again yourself.",
        False,
    ),
    "songs_not_listed": (
        "Songs of this playlist that JRiver doesn't list now: {count}. The copy stays as it was.",
        "After a Rename, send JRiver the waiting changes. Import new files there. BeatNeat then "
        "tries again. To go without these songs, copy the playlist again yourself.",
        False,
    ),
    "copy_off": (
        "{program} is switched off in Settings, so BeatNeat doesn't renew this copy.",
        "Turn it on in Settings. BeatNeat then renews the copy again.",
        False,
    ),
    "copy_elsewhere": (
        "{program} now has another address in Settings. This copy is at the old one.",
        "Enter the old address again, or copy the playlist again and renew the new copy.",
        False,
    ),
    "other_playlist": (
        "Plex now has another playlist under this number, so BeatNeat leaves the copy alone.",
        "This happens with another Plex server or a new library. Copy the playlist again there.",
        False,
    ),
    "copy_changed": (
        'Somebody changed the copy "{name}" in {program}, so BeatNeat leaves it alone.',
        "Copy the playlist again under another name to renew that copy instead.",
        False,
    ),
    "copy_gone": (
        'The copy "{name}" is no longer in {program}. BeatNeat does not make it again by itself.',
        "Copy the playlist again if you want it back.",
        False,
    ),
    "copy_moved": (
        "{program} now has another playlist folder in Settings, so BeatNeat leaves this copy "
        "alone.",
        "Copy the playlist again, then renew the new copy.",
        False,
    ),
    "copy_undone": (
        "You undid the last renewal. BeatNeat renews this copy again when the playlist changes.",
        "There is nothing to write.",
        False,
    ),
    "waiting_song": (
        "BeatNeat still has to put a song back into this playlist after its file moved.",
        "Sync with Plex first. Then preview again.",
        False,
    ),
    "song_overdue": (
        "BeatNeat could not put a song back into this playlist after its file moved. This needs "
        "your attention.",
        "Sync with Plex. If that doesn't help, choose what to do with this playlist under Build on "
        "the Playlists page. BeatNeat then renews the copy again.",
        False,
    ),
}


def error_words(error: Exception) -> str:
    """Why a write failed, for a person: a full disk by its name, not by the system's number."""

    from beatneat.application.plex_nfo_transactions import SidecarSpaceError

    if not isinstance(error, SidecarSpaceError) and drive_full(error):
        return " ".join(filter(None, ("The disk is full.", unfinished_copy(error))))
    return str(error)


def blocked(code: str, *, change_id: str | None = None, **words: object) -> PlaylistNotice:
    """The notice every part shows for ``code``, with its words filled in."""

    reason, help_text, copy = BLOCKS[code]
    return PlaylistNotice(code, reason.format(**words).strip(), help_text, copy, change_id)


# What helps in one case only; the other cases have the words of the list above.
# A playlist in a file has nothing to do with Plex.
FILES_MISSING_HELP: Final = (
    "Check that the files are there. BeatNeat then tries again. To go without these songs, copy "
    "the playlist again yourself."
)
# The nightly renewal goes on by itself.
SONG_WAITS_HELP: Final = (
    "Sync with Plex. BeatNeat then renews the copy. To copy the playlist as it is now, copy it "
    "again yourself."
)
COPY_WHILE_WAITING: Final = (
    "A song may be missing while BeatNeat puts it back in Plex. A nightly copy waits. "
    "Copying now uses the playlist as it is."
)


# ---- what a source reads ------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlaylistEntry:
    """One entry of a playlist, in the words of the Library when it knows the song.

    ``song`` says which entries are the same song: the Library number, or a text for a song the
    Library doesn't hold. ``key`` is the program's own name for the song: Plex's rating key, or
    the text of the file's line. ``path``: the file as this computer reaches it (None: unknown)."""

    entry_id: str
    song: int | str
    key: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    seconds: float | None = None
    path: str | None = None
    playback: PlaylistPlayback = NO_PLAYBACK

    @property
    def repeat_key(self) -> int | str:
        """Library lookups still use the file's number, even for an excerpt."""

        if self.playback.signature:
            return f"excerpt:{self.playback.signature}:{self.song}"
        return self.song

    @property
    def in_library(self) -> bool:
        return isinstance(self.song, int)


@dataclass(frozen=True, slots=True)
class PlaylistSummary:
    """One line of the list of playlists. ``songs`` None: not counted. ``place``: what tells two
    playlists of one name apart, such as the file's folder."""

    ref: PlaylistRef
    name: str
    songs: int | None = None
    place: str = ""
    blocked: PlaylistNotice | None = None

    def document(self) -> Document:
        return {
            "playlist": str(self.ref),
            "program": self.ref.program,
            "name": self.name,
            "songs": self.songs,
            "place": self.place,
            "blocked": _notice(self.blocked),
        }


@dataclass(frozen=True, slots=True)
class SourceListing:
    """A program's playlists. ``problem``: why some or all of them may be missing."""

    playlists: tuple[PlaylistSummary, ...] = ()
    problem: PlaylistNotice | None = None


@dataclass(frozen=True, slots=True)
class PlaylistReading:
    """One playlist as it is now. ``digest`` covers the program, the name and every entry in its
    order: any change to one of them gives another. ``songs`` counts the entries, also when a
    block kept them from being read. ``notes`` don't stop a change. ``origin`` (0.9.12): the
    program's own lasting name for the playlist, when it has one: a number can come again on
    another server."""

    ref: PlaylistRef
    name: str
    entries: tuple[PlaylistEntry, ...]
    digest: str
    songs: int
    blocked: PlaylistNotice | None = None
    notes: tuple[PlaylistNotice, ...] = ()
    origin: str = ""

    def places(self, entry_ids: Sequence[str]) -> tuple[int, ...]:
        """Where these entries stand, for the engine (which counts places from 0)."""

        place = {entry.entry_id: index for index, entry in enumerate(self.entries)}
        if any(entry_id not in place for entry_id in entry_ids):
            raise ValueError("A song to keep in place is not in the playlist. Read it again.")
        return tuple(place[entry_id] for entry_id in entry_ids)


def _nothing(*_values: object) -> None:
    pass


def _always(_message: str) -> bool:
    return True


def _never() -> bool:
    return False


@dataclass(frozen=True, slots=True)
class PlaylistControls:
    """A run's callbacks. ``begin_write`` comes just before the first write of a playlist; False
    means Stop came first, and nothing may be written. ``position``: done, total, a sentence."""

    progress: Callable[[str], None] = _nothing
    begin_write: Callable[[str], bool] = _always
    position: Callable[[int, int, str], None] = _nothing
    is_cancelled: Callable[[], bool] = _never
    # Local desktop only. Stream remaining pages from this reading without reopening the file.
    read_page: Callable[[list[Document]], None] | None = None


class PlaylistSource(Protocol):
    """Reads one program's playlists. It never writes. It never raises for a playlist or a program
    that can't be read: a block or a problem says so. The page size only limits one reply."""

    @property
    def program(self) -> Program: ...

    def listing(self, controls: PlaylistControls) -> SourceListing: ...

    def read(self, key: str, controls: PlaylistControls) -> PlaylistReading: ...


@dataclass(frozen=True, slots=True)
class SongFacts:
    """What each entry is spread by, one per entry in the reading's order. ``unknown`` counts the
    entries without that fact: they are never kept apart, and the page must say so."""

    songs: tuple[PlaylistSong, ...]
    unknown: int = 0


type FactReader = Callable[[PlaylistReading, SpreadBy], SongFacts]


# ---- what a writer does -------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ArrangeOrder:
    """The exact change a person confirms. ``change_id`` (32 hex) is the change's ID in the
    writer's journal, so an answer that got lost can be looked up. ``before``: every entry with
    its ``key``, as read. ``after``: the entries that stay, in their new order. ``leaves``: (the
    entry that leaves, the entry of the same song that stays). ``copy_name``: leave the playlist
    alone and make a new ordinary one with this name."""

    change_id: str
    ref: PlaylistRef
    name: str
    digest: str
    before: tuple[tuple[str, str], ...]
    after: tuple[str, ...]
    leaves: tuple[tuple[str, str], ...] = ()
    copy_name: str | None = None

    def __post_init__(self) -> None:
        entries = {entry_id for entry_id, _key in self.before}
        gone = {entry_id for entry_id, _stays in self.leaves}
        stay = set(self.after)
        if (
            len(entries) != len(self.before)
            or len(stay) != len(self.after)
            or stay & gone
            or stay | gone != entries
            or any(kept not in stay for _entry_id, kept in self.leaves)
        ):
            raise ValueError("A new order must hold every entry of the playlist once.")

    def document(self) -> Document:
        return {
            "change_id": self.change_id,
            "playlist": str(self.ref),
            "name": self.name,
            "digest": self.digest,
            "before": [list(row) for row in self.before],
            "after": list(self.after),
            "leaves": [list(row) for row in self.leaves],
            "copy_name": self.copy_name,
        }

    @classmethod
    def from_document(cls, value: Mapping[str, Any]) -> ArrangeOrder:
        return cls(
            value["change_id"],
            PlaylistRef.parse(value["playlist"]),
            value["name"],
            value["digest"],
            tuple((entry_id, key) for entry_id, key in value["before"]),
            tuple(value["after"]),
            tuple((entry_id, stays) for entry_id, stays in value["leaves"]),
            value["copy_name"],
        )


@dataclass(frozen=True, slots=True)
class WritePlan:
    """How a writer would make the change. ``method``: ``moves`` (single moves), ``refill``
    (empty and fill again), ``file`` (replace the playlist file) or ``new`` (a new playlist).
    ``steps``: what the progress will count. ``message`` stands in the question before Apply.
    ``evidence``: a digest of what else the plan rests on, such as the server and its trial. The
    confirmation holds the whole plan: when it differs at Apply, nothing is written."""

    method: Literal["moves", "refill", "file", "new"]
    steps: int
    message: str
    evidence: str = ""
    blocked: PlaylistNotice | None = None

    def document(self) -> Document:
        return {
            "method": self.method,
            "steps": self.steps,
            "message": self.message,
            "evidence": self.evidence,
        }


type ChangeState = Literal["open", "done", "undone", "closed"]


@dataclass(frozen=True, slots=True)
class ArrangeChange:
    """One change of one playlist, as its writer's journal knows it. ``open``: it stopped before
    it was finished. ``closed``: it changed nothing, or a person kept the playlist as it was.
    ``choices``: what can be done about it now."""

    change_id: str
    ref: PlaylistRef
    name: str
    state: ChangeState
    changed_at: str
    message: str
    choices: tuple[Choice, ...] = ()
    copy_name: str | None = None
    # 0.9.12: "jriver" for a copy that is a playlist in JRiver. Its Undo gives the old list back.
    copy_program: str | None = None

    def document(self) -> Document:
        return {
            "change_id": self.change_id,
            "playlist": str(self.ref),
            "program": self.ref.program,
            "name": self.name,
            "copy_name": self.copy_name,
            "copy_program": self.copy_program,
            "state": self.state,
            "changed_at": self.changed_at,
            "message": self.message,
            "choices": list(self.choices),
        }


type WriteStatus = Literal["applied", "undone", "kept", "interrupted", "stopped", "refused"]


@dataclass(frozen=True, slots=True)
class WriteResult:
    """How one playlist ended.

    * ``applied``, ``undone``: done, and read back from the program;
    * ``kept``: the playlist stays as it is now and the change is closed;
    * ``interrupted``: it may be changed in part; ``choices`` say how to go on;
    * ``stopped``, ``refused``: nothing was written.

    ``entries``: the playlist's entry IDs now, in its order. They stand where ``after`` (after an
    Undo: ``before``) had the old ones. Empty when that isn't known."""

    status: WriteStatus
    message: str
    change_id: str | None = None
    entries: tuple[str, ...] = ()
    choices: tuple[Choice, ...] = ()
    help: str = ""

    def document(self) -> Document:
        return {
            "status": self.status,
            "message": self.message,
            "help": self.help,
            "change_id": self.change_id,
            "entries": list(self.entries),
            "choices": list(self.choices),
        }


class PlaylistChanges(Protocol):
    """What was done to playlists, and what can still be done about it. The arranger holds the right
    to write while it calls ``settle``."""

    def settle(self, change_id: str, choice: Choice, controls: PlaylistControls) -> WriteResult:
        """Undo a finished change, or continue, put back or keep one that stopped."""
        ...

    def changes(self, limit: int) -> tuple[ArrangeChange, ...]:
        """The newest changes first, and every open one however old it is."""
        ...

    def change(self, change_id: str) -> ArrangeChange | None: ...


@runtime_checkable
class LooksFirst(Protocol):
    """0.9.12: a program where the look before an Undo takes long. The arranger calls it before it
    takes the right to write, so other work goes on meanwhile."""

    def look_first(
        self, change_id: str, choice: Choice, controls: PlaylistControls
    ) -> WriteResult | None:
        """None: go on with ``settle``. A ValueError says why it can't be done."""
        ...


class PlaylistWriter(PlaylistChanges, Protocol):
    """Changes the playlists of one program, each change journaled before it is made. The arranger
    holds the right to write while it calls ``execute`` or ``settle``."""

    @property
    def program(self) -> Program: ...

    def plan(self, order: ArrangeOrder) -> WritePlan:
        """How it would be done. Writes nothing. ``blocked`` when it can't be done now. A preview
        asks before the change has its ID, so the plan must not depend on ``change_id``."""
        ...

    def execute(
        self, order: ArrangeOrder, plan: WritePlan, claim: Claim, controls: PlaylistControls
    ) -> WriteResult:
        """Make the confirmed change. Check the playlist against ``order`` once more, call
        ``controls.begin_write`` (False: end as ``stopped``), then ``claim`` with the first
        record. From then on finish this playlist: Stop counts again before the next one.
        Record what comes next before every write. After an error the arranger asks
        :meth:`change`: without a record nothing was written, else the change is open."""
        ...


# ---- the documents of a reading and a picture ---------------------------------------------------
def _notice(value: PlaylistNotice | None) -> Document | None:
    return None if value is None else value.document()


def entry_document(place: int, entry: PlaylistEntry, song: PlaylistSong) -> Document:
    """One entry for the page's list. ``place`` counts from 1, as people do."""

    return {
        "entry": entry.entry_id,
        "place": place,
        "title": entry.title,
        **entry.playback.range_fields(),
        "artist": entry.artist,
        "album": entry.album,
        "seconds": entry.seconds,
        "path": entry.path,
        "in_library": entry.in_library,
        "song": song.song,
        "group": song.group,
        "also": list(song.also),
        "within": song.within,
    }


def songs_from_entries(entries: Sequence[Mapping[str, Any]]) -> tuple[PlaylistSong, ...]:
    """What the engine needs, from the ``entries`` of a read document. So the page can draw the
    picture for every move of the slider without asking the server, with the server's result."""

    return tuple(
        PlaylistSong(row["song"], row["group"], tuple(row["also"]), row["within"])
        for row in entries
    )


def spacing_document(value: PlaylistSpacing) -> Document:
    return asdict(value)


_FOLLOWS, _LEAVES, _PINNED = 8, 16, 32


def picture_document(picture: PlaylistPicture) -> Document:
    """A mark is one number, as a picture can have 20,000: the group's place in ``largest`` plus
    1 (0: any other), plus 8 when it follows its own group, 16 when it leaves, 32 when pinned."""

    def numbers(marks: Sequence[PictureMark]) -> list[int]:
        return [
            mark.group
            + 1
            + _FOLLOWS * mark.follows_own
            + _LEAVES * mark.leaves
            + _PINNED * mark.pinned
            for mark in marks
        ]

    return {
        "largest": list(picture.largest),
        "now": numbers(picture.now),
        "after": numbers(picture.after),
    }


def picture_from_document(value: Mapping[str, Any]) -> PlaylistPicture:
    def marks(numbers: Sequence[int]) -> tuple[PictureMark, ...]:
        return tuple(
            PictureMark(
                number % _FOLLOWS - 1,
                bool(number & _FOLLOWS),
                bool(number & _LEAVES),
                bool(number & _PINNED),
            )
            for number in numbers
        )

    return PlaylistPicture(tuple(value["largest"]), marks(value["now"]), marks(value["after"]))


@dataclass(frozen=True, slots=True)
class ArrangeRequest:
    """One playlist of a preview. ``digest``: the reading a person looks at (None: whatever the
    playlist is now). ``pinned``: the entries of that reading that keep their place, so they need
    its digest. ``copy_name``: make an ordinary copy and leave the playlist itself as it is."""

    ref: PlaylistRef
    digest: str | None = None
    pinned: tuple[str, ...] = ()
    copy_name: str | None = None


__all__ = [
    "BLOCKS",
    "PLAYLIST_PAGE_SIZE",
    "PROGRAMS",
    "SPREAD_BY",
    "ArrangeChange",
    "ArrangeOrder",
    "ArrangeRequest",
    "Choice",
    "Claim",
    "Document",
    "FactReader",
    "PlaylistControls",
    "PlaylistEntry",
    "PlaylistNotice",
    "PlaylistReading",
    "PlaylistRef",
    "PlaylistSource",
    "PlaylistSummary",
    "PlaylistWriter",
    "Program",
    "SongFacts",
    "SourceListing",
    "SpreadBy",
    "WritePlan",
    "WriteResult",
    "blocked",
    "entry_document",
    "error_words",
    "picture_document",
    "picture_from_document",
    "songs_from_entries",
    "spacing_document",
]
