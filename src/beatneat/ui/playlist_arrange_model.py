"""What the Arrange view of the Playlists page shows: the playlists that were read, the switches,
and the order they give (0.9.11).

The new order is worked out here, off the window's thread, with the rules the server uses
(``domain/playlist_arrange``) and the facts it read. So every move of a switch shows at once,
asks no program, and works in a window that only reads. Before a change the server works the
order out again, and the page compares both.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, Final, cast

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtWidgets import QAbstractItemView, QTableView

from beatneat.application.playlist_contract import (
    Document,
    SpreadBy,
    songs_from_entries,
)
from beatneat.domain.playlist_arrange import (
    DEFAULT_STRENGTH,
    ArrangeOptions,
    PlaylistArrangement,
    PlaylistPicture,
    PlaylistSong,
    PlaylistSpacing,
    arrange_playlist,
    playlist_picture,
    playlist_repeats,
)
from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as words
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.write_space_words import space_words, without_left_file

type Index = QModelIndex | QPersistentModelIndex

ARTIST: Final[SpreadBy] = "artist"
FIELDS: Final[Mapping[SpreadBy, Message]] = {
    "artist": words.LISTS_BY_ARTIST,
    "album": words.LISTS_BY_ALBUM,
    "genre": words.LISTS_BY_GENRE,
    "decade": words.LISTS_BY_DECADE,
    "mood": words.LISTS_BY_MOOD,
}


# ---- the words of a notice -----------------------------------------------------------------------
def notice_words(notice: Mapping[str, Any]) -> tuple[str, str]:
    """A notice's sentence and what helps, in the reader's language. The server writes both in
    English; a sentence it did not take from its list stays as it came."""

    code, reason, helps = str(notice.get("code")), str(notice["reason"]), str(notice["help"])
    if code == "unreadable" and reason.endswith(words.LISTS_BAD_IMPORT.text):
        return words.LISTS_BLOCK_UNREADABLE(
            detail=words.LISTS_BAD_IMPORT()
        ), words.LISTS_HELP_UNREADABLE()
    if code == "refused":
        # Its reason is any sentence of the writer.
        same = helps == words.LISTS_HELP_REFUSED.text
        return playlist_words(reason), words.LISTS_HELP_REFUSED() if same else helps
    known = _NOTICES.get(code)
    if code in {"export_refused", "refused"}:
        return playlist_words(reason), playlist_words(helps)
    if known is None:
        return reason, helps
    for help_words in (known[1], *_OTHER_HELP.get(code, ())):
        if helps == help_words.text:
            helps = help_words()
            break
    fields = _fields(known[0], reason)
    if fields is None:
        return reason, helps
    if code == "too_long" and re.fullmatch(r"[0-9,]{1,16}", fields["songs"]):
        digits = fields["songs"].replace(",", "")
        if digits:
            fields["songs"] = display_number(int(digits))
    if code == "not_yet":
        fields["what"] = playlist_words(fields["what"])
    if code in {"unreadable", "cannot_fill"}:
        fields["detail"] = playlist_words(fields["detail"])
    return known[0](**fields), helps


def playlist_words(text: str) -> str:
    """Translate known writer messages at display time. Preserve any unfamiliar evidence."""
    text, left = without_left_file(text)
    if left:
        return f"{playlist_words(text)} {left}"
    for label in (
        words.LISTS_EXPORT_INSIDE,
        words.LISTS_EXPORT_DESTINATION,
        words.LISTS_EXPORT_AGAIN,
        words.PLEX_SIDECARS_DECLINED,  # "Nothing was written."
        words.LISTS_EXPORT_UNAVAILABLE,
        words.LISTS_EXPORT_UNDO_LIMIT,
        words.LISTS_PLAN_REFILL,
        words.LISTS_WHAT_PLEX,
        words.LISTS_WHAT_FILES,
        words.LISTS_NO_NUMBER,
        words.LISTS_NO_REPLY,
        words.LISTS_AFTER_PREVIEW,
        words.LISTS_PREVIEW_AGAIN,
        words.LISTS_NOT_STARTED,
        words.LISTS_LOST_TRACK,
        words.LISTS_CHANGE_FAILED,
    ):
        if text == label.text:
            return label()
    for label in _COPY_SAYS:
        fields = _fields(label, text)
        if fields is not None:
            return label(**fields)
    copied = _COPIED.fullmatch(text)
    if copied:
        return words.LISTS_JRIVER_COPIED(n=int(copied[1].replace(",", "")), name=copied[2])
    copy = re.fullmatch(
        r"BeatNeat makes the new playlist (.+) in Plex\. (.+) stays as it is\.", text, re.S
    )
    if copy:
        return words.LISTS_PLAN_NEW(copy=copy[1], name=copy[2])
    stopped = re.fullmatch(
        r"The change stopped with ([0-9][0-9,]{0,15}) songs? in the playlist\.", text
    )
    if stopped:
        return words.LISTS_STOP_COUNT(n=int(stopped[1].replace(",", "")))
    moves = re.fullmatch(
        r"(?:BeatNeat takes ([0-9][0-9,]{0,15}) repeats? out\. ?)?"
        r"(?:BeatNeat moves ([0-9][0-9,]{0,15}) songs? one by one\.)?",
        text,
    )
    if moves:
        return " ".join(
            label(n=int(count.replace(",", "")))
            for label, count in zip(
                (words.LISTS_PLAN_REMOVE, words.LISTS_PLAN_MOVE), moves.groups(), strict=True
            )
            if count
        )
    return space_words(text)


_NOTICES: Final[Mapping[str, tuple[Message, Message]]] = {
    "smart": (words.LISTS_BLOCK_SMART, words.LISTS_HELP_SMART),
    "saved_rule": (words.LISTS_BLOCK_RULE, words.LISTS_HELP_RULE),
    "open_change": (words.LISTS_BLOCK_OPEN, words.LISTS_HELP_OPEN),
    "unreadable": (words.LISTS_BLOCK_UNREADABLE, words.LISTS_HELP_UNREADABLE),
    "folder_off": (words.LISTS_BLOCK_FOLDER_OFF, words.LISTS_HELP_FOLDER_OFF),
    "too_long": (words.LISTS_BLOCK_LONG, words.LISTS_HELP_LONG),
    "changed": (words.LISTS_BLOCK_CHANGED, words.LISTS_HELP_CHANGED),
    "gone": (words.LISTS_BLOCK_GONE, words.LISTS_HELP_GONE),
    "not_set_up": (words.LISTS_BLOCK_SETUP, words.LISTS_HELP_SETUP),
    "not_checked": (words.LISTS_BLOCK_UNCHECKED, words.LISTS_HELP_UNCHECKED),
    "outside": (words.LISTS_BLOCK_OUTSIDE, words.LISTS_HELP_OUTSIDE),
    "not_yet": (words.LISTS_BLOCK_NOT_YET, words.LISTS_HELP_NOT_YET),
    "unsupported_file": (words.LISTS_UNSUPPORTED, words.LISTS_OTHER_HELP),
    "import_only": (words.LISTS_IMPORT, words.LISTS_IMPORT_HELP),
    "access_refused": (words.LISTS_DENIED, words.LISTS_DENIED_HELP),
    "unreachable": (words.LISTS_BLOCK_UNREACHABLE, words.LISTS_HELP_UNREACHABLE),
    "name_taken": (words.LISTS_BLOCK_NAME, words.LISTS_HELP_NAME),
    "waiting_song": (words.LISTS_BLOCK_WAITING, words.LISTS_HELP_WAITING),
    "no_recovery_folder": (words.LISTS_BLOCK_RECOVERY, words.LISTS_HELP_RECOVERY),
    "recovery_inside": (words.LISTS_BLOCK_INSIDE, words.LISTS_HELP_INSIDE),
    "export_inside": (words.LISTS_EXPORT_INSIDE, words.LISTS_EXPORT_DESTINATION),
    "export_undo_limit": (words.LISTS_EXPORT_UNDO_LIMIT, words.LISTS_EXPORT_AGAIN),
    "too_big": (words.LISTS_BLOCK_BIG, words.LISTS_HELP_LONG),
    "password": (words.LISTS_BLOCK_PASSWORD, words.LISTS_HELP_PASSWORD),
    "bad_name": (words.LISTS_BLOCK_BAD_NAME, words.LISTS_HELP_NAME),
    "no_playlist_folder": (words.LISTS_BLOCK_FOLDER, words.LISTS_HELP_FOLDER),
    "nothing_to_write": (words.LISTS_BLOCK_NOTHING, words.LISTS_HELP_NOTHING),
    "same_file": (words.LISTS_BLOCK_SAME_FILE, words.LISTS_HELP_SAME_FILE),
    "in_order": (words.LISTS_BLOCK_IN_ORDER, words.LISTS_HELP_IN_ORDER),
    "copy_missing": (words.LISTS_BLOCK_COPY_MISSING, words.LISTS_HELP_COPY_MISSING),
    "copy_smart": (words.LISTS_BLOCK_COPY_SMART, words.LISTS_HELP_COPY_SMART),
    "copy_several": (words.LISTS_BLOCK_COPY_SEVERAL, words.LISTS_HELP_COPY_SEVERAL),
    "copy_not_ours": (words.LISTS_BLOCK_COPY_OTHER, words.LISTS_HELP_COPY_OTHER),
    "copy_same": (words.LISTS_BLOCK_COPY_SAME, words.LISTS_HELP_IN_ORDER),
    "no_answer": (words.LISTS_BLOCK_NO_ANSWER, words.LISTS_HELP_NO_ANSWER),
    "cannot_fill": (words.LISTS_BLOCK_JRIVER, words.LISTS_HELP_JRIVER),
    "not_ours": (words.LISTS_BLOCK_NOT_OURS, words.LISTS_HELP_NOT_OURS),
    "source_empty": (words.LISTS_BLOCK_SOURCE_EMPTY, words.LISTS_HELP_SOURCE_EMPTY),
    "songs_away": (words.LISTS_BLOCK_SONGS_AWAY, words.LISTS_HELP_SONGS_AWAY),
    "copy_changed": (words.LISTS_BLOCK_COPY_CHANGED, words.LISTS_HELP_COPY_CHANGED),
    "copy_gone": (words.LISTS_BLOCK_COPY_GONE, words.LISTS_HELP_COPY_GONE),
    "copy_moved": (words.LISTS_BLOCK_COPY_MOVED, words.LISTS_HELP_COPY_MOVED),
    "copy_undone": (words.LISTS_BLOCK_COPY_UNDONE, words.LISTS_HELP_IN_ORDER),
    "none_listed": (words.LISTS_BLOCK_NONE_LISTED, words.LISTS_HELP_NONE_LISTED),
    "songs_missing": (words.LISTS_BLOCK_SONGS_MISSING, words.LISTS_HELP_SONGS_MISSING),
    "songs_not_listed": (words.LISTS_BLOCK_SONGS_NOT_LISTED, words.LISTS_HELP_SONGS_NOT_LISTED),
    "copy_off": (words.LISTS_BLOCK_COPY_OFF, words.LISTS_HELP_COPY_OFF),
    "copy_elsewhere": (words.LISTS_BLOCK_COPY_ELSEWHERE, words.LISTS_HELP_COPY_ELSEWHERE),
    "other_playlist": (words.LISTS_BLOCK_OTHER_PLAYLIST, words.LISTS_HELP_OTHER_PLAYLIST),
    "song_overdue": (words.LISTS_BLOCK_SONG_OVERDUE, words.LISTS_HELP_SONG_OVERDUE),
}
# What helps in one case only.
_OTHER_HELP: Final[Mapping[str, tuple[Message, ...]]] = {
    "waiting_song": (words.LISTS_HELP_SONG_WAITS,),
    "songs_missing": (words.LISTS_HELP_FILES_MISSING,),
}
# What the server says of a copy: whole sentences, with the playlist's or the file's name in some.
_COPY_SAYS: Final[tuple[Message, ...]] = (
    words.LISTS_BLOCK_COPY_MISSING,
    words.LISTS_BLOCK_NO_ANSWER,
    words.LISTS_HELP_JRIVER,
    words.LISTS_JRIVER_READ_ONLY,
    words.LISTS_JRIVER_NOT_TESTED,
    words.LISTS_JRIVER_SIGN_IN,
    words.LISTS_JRIVER_NO_SIGN_IN,
    words.LISTS_JRIVER_SAME_NAMES,
    words.LISTS_JRIVER_OTHER_LIBRARY,
    words.LISTS_JRIVER_NOTHING,
    words.LISTS_JRIVER_GO_ON,
    words.LISTS_JRIVER_BACK,
    words.LISTS_JRIVER_CHANGED,
    words.LISTS_JRIVER_STOPPED,
    words.LISTS_JRIVER_STOPPED_IN,
    words.LISTS_JRIVER_UNDO_STOPPED,
    words.LISTS_JRIVER_NOT_KEPT,
    words.LISTS_JRIVER_NOT_FILLED,
    words.LISTS_SAYS_GONE_ENTRY,
    words.LISTS_SAYS_COPY_AGAIN,
    words.LISTS_SAYS_FILE_AGAIN,
    words.LISTS_SAYS_NOTHING_DONE,
    words.LISTS_SAYS_DISK_FULL,
    words.LISTS_SAYS_OLD_PREVIEW,
    words.LISTS_SAYS_OTHER_SONGS,
    words.LISTS_SAYS_NO_FOLDER,
    words.LISTS_SAYS_NO_FILE,
    words.LISTS_SAYS_TOO_LARGE,
    words.LISTS_SAYS_NOT_WRITTEN,
    words.LISTS_SAYS_IS_THERE,
    words.LISTS_SAYS_FILE_CHANGED,
    words.LISTS_SAYS_NOT_KEPT,
    words.LISTS_SAYS_UNDO_CHANGED,
)
_COPIED: Final = re.compile(r'Copied ([0-9][0-9,]{0,15}) songs? to "(.+)" in JRiver\.', re.S)


def _fields(label: Message, text: str) -> dict[str, str] | None:
    """What stands in the places of a sentence. None: ``text`` is another sentence."""

    pattern = re.escape(label.text)
    for field in label.fields:
        pattern = pattern.replace(re.escape(f"{{{field}}}"), f"(?P<{field}>.*)")
    found = re.fullmatch(pattern, text, re.DOTALL)
    return None if found is None else found.groupdict()


def notice_text(notice: Mapping[str, Any]) -> str:
    return " ".join(part for part in notice_words(notice) if part)


# ---- the switches and what they give -------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Switches:
    repeats: bool = False
    shuffle: bool = False
    spread: bool = False
    spread_by: SpreadBy = ARTIST
    strength: int = DEFAULT_STRENGTH
    seed: int = 0

    @property
    def on(self) -> bool:
        return self.repeats or self.shuffle or self.spread

    def options(self) -> ArrangeOptions:
        return ArrangeOptions(
            remove_repeats=self.repeats,
            shuffle=self.shuffle,
            spread=self.spread,
            strength=self.strength,
            seed=self.seed,
        )

    def arguments(self) -> Document:
        """The same for the operation."""

        return {
            "remove_repeats": self.repeats,
            "keep": "first",
            "shuffle": self.shuffle,
            "spread": self.spread,
            "spread_by": self.spread_by,
            "strength": self.strength,
            "seed": self.seed,
        }


@dataclass(frozen=True)
class ReadPlaylist:
    """One playlist as the server read it. ``pinned`` are entries that keep their number."""

    document: Document
    pinned: frozenset[str] = frozenset()

    @property
    def ref(self) -> str:
        return str(self.document["playlist"])

    @property
    def name(self) -> str:
        return str(self.document["name"])

    @property
    def program(self) -> str:
        return str(self.document["program"])

    @property
    def digest(self) -> str:
        return str(self.document["digest"])

    @property
    def count(self) -> int:
        return int(self.document["songs"])

    @property
    def blocked(self) -> Document | None:
        return cast("Document | None", self.document.get("blocked"))

    @property
    def copies(self) -> bool:
        """Whether an ordinary copy can be made of it."""

        return bool(self.entries) and (self.blocked is None or bool(self.blocked["copy"]))

    @property
    def entries(self) -> list[Document]:
        return cast("list[Document]", self.document["entries"])

    @property
    def unknown(self) -> int:
        return int(self.document.get("unknown") or 0)

    @property
    def outside(self) -> int:
        return int(self.document.get("outside_library") or 0)

    @cached_property
    def songs(self) -> tuple[PlaylistSong, ...]:
        return songs_from_entries(self.entries)

    @cached_property
    def pins(self) -> frozenset[int]:
        return frozenset(
            place for place, row in enumerate(self.entries) if row["entry"] in self.pinned
        )

    def with_pin(self, entry: str, *, on: bool) -> ReadPlaylist:
        pinned = self.pinned | {entry} if on else self.pinned - {entry}
        # ``replace`` makes a new object: the songs were worked out already.
        other = replace(self, pinned=pinned)
        other.__dict__["songs"] = self.songs
        return other

    def read_again(self, document: Document) -> ReadPlaylist:
        """The same playlist after another read. Its pins hold only for the same entries."""

        same = document.get("digest") == self.document.get("digest")
        return ReadPlaylist(document, self.pinned if same else frozenset())


@dataclass(frozen=True, slots=True)
class ShownPlaylist:
    """A playlist with the order the switches give. ``repeats`` counts them also while the
    switch is off, and ``repeats_kept`` those that stay because they are kept in place."""

    playlist: ReadPlaylist
    arranged: PlaylistArrangement
    picture: PlaylistPicture
    repeats: int
    repeats_kept: int = 0

    @property
    def leaves(self) -> int:
        return len(self.arranged.leaves)

    @property
    def moved(self) -> int:
        return self.arranged.moved

    @property
    def moved_pins(self) -> list[str]:
        pins = self.playlist.pins
        if not pins or not self.leaves:
            return []
        return [
            words.LISTS_SHORTER(
                song=song_name(self.playlist.entries[place]), before=place + 1, after=i + 1
            )
            for i, place in enumerate(self.arranged.order)
            if place in pins and place != i
        ]

    @property
    def before(self) -> PlaylistSpacing:
        return self.arranged.before

    @property
    def after(self) -> PlaylistSpacing:
        return self.arranged.after

    @property
    def order(self) -> list[str]:
        """The entries in their new order, as the operation names them."""

        entries = self.playlist.entries
        return [str(entries[place]["entry"]) for place in self.arranged.order]

    @property
    def changes(self) -> bool:
        return not self.arranged.unchanged


def shown(playlist: ReadPlaylist, switches: Switches) -> ShownPlaylist:
    songs, pins = playlist.songs, playlist.pins
    arranged = arrange_playlist(songs, switches.options(), pins)
    names = [song.song for song in songs]
    repeats = len(playlist_repeats(names, pinned=pins))
    return ShownPlaylist(
        playlist,
        arranged,
        playlist_picture(songs, arranged, pins),
        repeats,
        len(playlist_repeats(names)) - repeats if pins else 0,
    )


def change_words(playlists: Sequence[ShownPlaylist]) -> str:
    """'3 repeats leave, 36 songs move'."""

    leaves = sum(item.leaves for item in playlists)
    moves = sum(item.moved for item in playlists)
    parts = [words.LISTS_LEAVE(n=leaves)] if leaves else []
    if moves:
        parts.append(words.LISTS_MOVE(n=moves))
    return ", ".join(parts) or words.LISTS_STAYS()


# ---- the songs -----------------------------------------------------------------------------------
ALL: Final = "all"
LEAVE: Final = "leave"
KEPT: Final = "kept"
BESIDE: Final = "beside"
COLUMN_AFTER, COLUMN_NOW, COLUMN_SONG, COLUMN_ARTIST, COLUMN_GROUP, COLUMN_KEEP = range(6)
_HEADERS: Final = (
    words.LISTS_AFTER,
    words.LISTS_NOW,
    words.LISTS_COLUMN_SONG,
    words.LISTS_BY_ARTIST,
    words.LISTS_SPREAD_BY,
    words.LISTS_COLUMN_KEEP,
)


@dataclass(frozen=True, slots=True)
class SongRow:
    """One song: its number after (None: it leaves), and its place now, from 0."""

    after: int | None
    place: int
    beside: bool = False


def song_rows(item: ShownPlaylist) -> list[SongRow]:
    """The songs in their new order, then the ones that leave."""

    rows = [
        SongRow(number, place, mark.follows_own)
        for number, (place, mark) in enumerate(
            zip(item.arranged.order, item.picture.after, strict=True), 1
        )
    ]
    return rows + [SongRow(None, place) for place, _stays in item.arranged.leaves]


class SongsModel(QAbstractTableModel):
    """The songs of one playlist. A tick in the last column keeps a song at its number."""

    kept = Signal(str, bool)

    def __init__(self, view: QTableView) -> None:
        super().__init__(view)
        self.item: ShownPlaylist | None = None
        self.locked = False
        self._all: list[SongRow] = []
        self.rows: list[SongRow] = []
        self.counts: dict[str, int] = {}
        self._field: SpreadBy = ARTIST
        # The mark of an artist or kind in the picture, by its place among the largest.
        self.icons: Sequence[QIcon] = ()

    def show_songs(self, item: ShownPlaylist | None, field: SpreadBy, kind: str) -> None:
        self.beginResetModel()
        self.item, self._field = item, field
        self._all = [] if item is None else song_rows(item)
        pins = frozenset() if item is None else item.playlist.pins
        self.counts = {
            ALL: len(self._all),
            LEAVE: sum(row.after is None for row in self._all),
            KEPT: len(pins),
            BESIDE: sum(row.beside for row in self._all),
        }
        self.rows = self._chosen(kind)
        self.endResetModel()

    def show_kind(self, kind: str) -> None:
        self.beginResetModel()
        self.rows = self._chosen(kind)
        self.endResetModel()

    def _chosen(self, kind: str) -> list[SongRow]:
        if kind == LEAVE:
            return [row for row in self._all if row.after is None]
        if kind == BESIDE:
            return [row for row in self._all if row.beside]
        if kind == KEPT and self.item is not None:
            pins = self.item.playlist.pins
            return [row for row in self._all if row.place in pins]
        return self._all

    def entry(self, row: SongRow) -> Document:
        return {} if self.item is None else self.item.playlist.entries[row.place]

    # Qt's side ------------------------------------------------------------------------------------
    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (FIELDS[self._field] if section == COLUMN_GROUP else _HEADERS[section])()
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.column() == COLUMN_KEEP and not self.locked:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or self.item is None:
            return None
        row, column = self.rows[index.row()], index.column()
        entry = self.entry(row)
        if role == Qt.ItemDataRole.CheckStateRole and column == COLUMN_KEEP:
            kept = row.place in self.item.playlist.pins
            return Qt.CheckState.Checked if kept else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, entry, column)
        if role == Qt.ItemDataRole.AccessibleTextRole and column == COLUMN_KEEP:
            return words.LISTS_COLUMN_KEEP()
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == COLUMN_KEEP:
                return words.LISTS_KEEP_TIP()
            text = self._text(row, entry, column)
            path = entry.get("path")
            return f"{text}\n{path}" if column == COLUMN_SONG and path else text
        if role == Qt.ItemDataRole.DecorationRole and column == self._marked:
            largest = self.item.picture.largest
            if self.icons and (group := entry.get("group")):
                place = largest.index(group) if group in largest else len(largest)
                return self.icons[min(place, len(self.icons) - 1)]
        return None

    @property
    def _marked(self) -> int:
        return COLUMN_ARTIST if self._field == ARTIST else COLUMN_GROUP

    def _text(self, row: SongRow, entry: Document, column: int) -> str:
        if column == COLUMN_AFTER:
            return words.LISTS_LEAVES() if row.after is None else display_number(row.after)
        if column == COLUMN_NOW:
            return display_number(row.place + 1)
        if column == COLUMN_SONG:
            return song_name(entry)
        if column == COLUMN_ARTIST:
            return str(entry.get("artist") or "")
        if column == COLUMN_GROUP:
            return str(entry.get("group") or "")
        return ""

    def setData(self, index: Index, value: object, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or not index.isValid() or self.locked:
            return False
        on = Qt.CheckState(cast("int", value)) == Qt.CheckState.Checked
        self.kept.emit(str(self.entry(self.rows[index.row()])["entry"]), on)
        return True


def song_name(entry: Mapping[str, Any]) -> str:
    title = str(entry.get("title") or entry.get("path") or "")
    if stop := entry.get("stop_time"):
        return words.LISTS_RANGE(song=title, start=entry.get("start_time", "0"), stop=stop)
    if start := entry.get("start_time"):
        return words.LISTS_FROM_TIME(song=title, start=start)
    return title


class TickTable(QTableView):
    """A list whose rows can be ticked: Space ticks the row, whichever of its cells has the
    focus, and Enter or a double click opens it."""

    opened = Signal(int)

    def __init__(self, name: str, tick_column: int) -> None:
        super().__init__()
        self._ticks = tick_column
        self.setObjectName("plexPlaylistOrder")
        self.setAccessibleName(name)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.verticalHeader().hide()
        explain_cut_titles(self.horizontalHeader())
        self.doubleClicked.connect(lambda index: self._double_clicked(index))

    def _double_clicked(self, index: QModelIndex) -> None:
        if index.column() != self._ticks:
            self.opened.emit(index.row())

    def tick(self, row: int) -> None:
        index = self.model().index(row, self._ticks)
        if index.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            on = Qt.CheckState(index.data(Qt.ItemDataRole.CheckStateRole))
            other = (
                Qt.CheckState.Unchecked if on == Qt.CheckState.Checked else Qt.CheckState.Checked
            )
            self.model().setData(index, other.value, Qt.ItemDataRole.CheckStateRole)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        row = self.currentIndex().row()
        if row >= 0 and event.key() == Qt.Key.Key_Space and not event.modifiers():
            self.tick(row)
        elif row >= 0 and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.opened.emit(row)
        else:
            super().keyPressEvent(event)


__all__ = [
    "ALL",
    "ARTIST",
    "BESIDE",
    "COLUMN_AFTER",
    "COLUMN_ARTIST",
    "COLUMN_GROUP",
    "COLUMN_KEEP",
    "COLUMN_NOW",
    "COLUMN_SONG",
    "FIELDS",
    "KEPT",
    "LEAVE",
    "ReadPlaylist",
    "ShownPlaylist",
    "SongRow",
    "SongsModel",
    "Switches",
    "TickTable",
    "change_words",
    "notice_text",
    "notice_words",
    "playlist_words",
    "shown",
    "song_name",
    "song_rows",
]
