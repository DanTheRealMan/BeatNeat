"""The Mood tool's second view: the map, and a table that does all it does (0.9.10).

Both show the same tracks and share one pick. In the table a track's check box says whether it is
picked: Space picks every selected row, so a range or everything (Ctrl+A) is picked at once, and
sorting by energy or feel puts the tracks of a side together. The four moods in the pane pick a
corner in either. The table paints its cells and holds no widget for a row.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from itertools import chain
from typing import Any, Final, cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelectionModel,
    QItemSelectionRange,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    Signal,
)
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.domain.musical_tag_values import MOODS
from beatneat.ui import review_messages as words
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.mood_map import MoodMap
from beatneat.ui.mood_songs import MoodPick, MoodSong, MoodSongs, tag_cell, word
from beatneat.ui.table_fit import fit_table
from beatneat.ui.table_widgets import PersistentTableBehavior, attach_empty_state
from beatneat.ui.tool_changes import (
    CHANGE_ROLE,
    LEFT_OUT_ROLE,
    ROW_KEY_ROLE,
    CellNote,
    ChangeCellDelegate,
    results_fit,
)
from beatneat.ui.tool_model import Change
from beatneat.ui.wrapping_row import WrappingRowLayout

type Index = QModelIndex | QPersistentModelIndex

_NO_INDEX: Final = QModelIndex()
_SPOKEN: Final = Qt.ItemDataRole.AccessibleTextRole
_TEXT_ROLES: Final = frozenset(
    {int(Qt.ItemDataRole.DisplayRole), int(Qt.ItemDataRole.ToolTipRole), int(_SPOKEN)}
)
_PICKED, _TRACK, _ENERGY, _FEEL, _TAG = range(5)
_WIDTHS: Final = (36, 220, 150, 150, 180)
# Qt asks for these for every cell of a selection.
_CELL_FLAGS: Final = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
_BOX_FLAGS: Final = _CELL_FLAGS | Qt.ItemFlag.ItemIsUserCheckable


class MoodSongModel(QAbstractTableModel):
    """The tracks in the order the table shows them, and which of them are picked."""

    pick_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.songs = MoodSongs(())
        self.pick: frozenset[int] = frozenset()
        # The position in ``songs`` of each row.
        self.order: list[int] = []
        self.left_out: dict[str, str] = {}
        self._sorted_by: tuple[int, Qt.SortOrder] = (-1, Qt.SortOrder.AscendingOrder)

    def set_songs(self, songs: MoodSongs) -> None:
        self.beginResetModel()
        self.songs, self.pick = songs, frozenset()
        self._sort()
        self.endResetModel()

    def set_pick(self, pick: frozenset[int]) -> None:
        """Check these tracks. Nothing is emitted to the page."""

        if pick != self.pick:
            self.pick = pick
            self._repaint((_PICKED, _PICKED))

    def set_left_out(self, reasons: Mapping[str, str]) -> None:
        self.left_out = dict(reasons)
        self._repaint((_PICKED, _TAG))

    def _repaint(self, columns: tuple[int, int]) -> None:
        if self.order:
            last = self.index(len(self.order) - 1, columns[1])
            self.dataChanged.emit(self.index(0, columns[0]), last)

    def song_at(self, row: int) -> MoodSong | None:
        return self.songs.songs[self.order[row]] if 0 <= row < len(self.order) else None

    def toggle(self, rows: Iterable[int]) -> None:
        """Pick these rows. When all of them are picked, take them out of the pick."""

        listed = range(len(self.order))
        chosen = frozenset(map(self.order.__getitem__, filter(listed.__contains__, rows)))
        if chosen:
            self.set_pick(self.pick - chosen if chosen <= self.pick else self.pick | chosen)
            self.pick_changed.emit()

    # Qt's questions ---------------------------------------------------------------------------

    def rowCount(self, parent: Index = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(self.order)

    def columnCount(self, parent: Index = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(_WIDTHS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal:
            return None
        if section == _PICKED:
            # A narrow column of boxes: its name is spoken, never drawn.
            return words.TOOL_MOOD_PICKED_COLUMN() if role == _SPOKEN else None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return (
            words.AUDIO_LEVEL_TRACK,
            words.MOOD_ENERGY,
            words.TOOL_MOOD_FEEL,
            words.TOOL_MOOD_TAG,
        )[section - 1]()

    def flags(self, index: Index) -> Qt.ItemFlag:
        return _BOX_FLAGS if index.column() == _PICKED else _CELL_FLAGS

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        song = self.song_at(index.row())
        if song is None:
            return None
        if role == ROW_KEY_ROLE:
            return song.path
        if index.column() == _PICKED:
            if role == LEFT_OUT_ROLE:
                return song.path in self.left_out
            if role == Qt.ItemDataRole.CheckStateRole:
                picked = self.order[index.row()] in self.pick
                return Qt.CheckState.Checked if picked else Qt.CheckState.Unchecked
            return words.TOOL_MOOD_PICK_ROW(name=song.name) if role == _SPOKEN else None
        if role != CHANGE_ROLE and role not in _TEXT_ROLES:
            return None
        cell = self._cell(song, index.column())
        if role == CHANGE_ROLE:
            return None if isinstance(cell, str) else cell
        if isinstance(cell, str):
            return cell
        return cell.spoken() if role == _SPOKEN else cell.text()

    def _cell(self, song: MoodSong, column: int) -> str | Change | CellNote:
        if column == _TAG:
            if (why := self.left_out.get(song.path)) is not None:
                return CellNote("left_out", why)
            return tag_cell(song)
        if column == _TRACK:
            return song.name
        return (song.energy if column == _ENERGY else song.feel).text()

    def setData(self, index: Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != _PICKED:
            return False
        picked = self.order[index.row()] in self.pick
        if (Qt.CheckState(value) == Qt.CheckState.Checked) != picked:
            self.toggle((index.row(),))
        return True

    # Order ------------------------------------------------------------------------------------

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        self._sorted_by = (column, order)
        # A hundred thousand rows change places: a new list is far quicker than moving each.
        self.beginResetModel()
        self._sort()
        self.endResetModel()

    def _sort(self) -> None:
        column, direction = self._sorted_by
        songs, places = self.songs.songs, self.songs.places
        self.order = list(range(len(songs)))
        backwards = direction == Qt.SortOrder.DescendingOrder
        if column == _PICKED:
            # The picked tracks first, the way the arrow points either way round.
            pick = self.pick
            self.order.sort(key=lambda at: at not in pick, reverse=backwards)
        elif column == _TRACK:
            names = [(song.title.casefold(), song.artist.casefold()) for song in songs]
            self.order.sort(key=names.__getitem__, reverse=backwards)
        elif column == _TAG:
            # Suggestions by mood, then what the files have, then the tracks without either.
            moods: dict[str, str] = {mood: word(mood).casefold() for mood in MOODS}
            keys = [
                (0, moods.get(song.mood or "", ""))
                if song.fills
                else (1 if song.group == "tagged" else 2, song.mood_tag.casefold())
                for song in songs
            ]
            self.order.sort(key=keys.__getitem__, reverse=backwards)
        elif column in {_ENERGY, _FEEL}:
            part = 1 if column == _ENERGY else 0
            known = [at for at in self.order if places[at] is not None]
            unread = [at for at in self.order if places[at] is None]
            known.sort(key=lambda at: places[at][part], reverse=backwards)  # type: ignore[index]
            self.order = known + unread


class MoodSongTable(QTableView):
    """The tracks of the map as a table. Space picks the selected rows, Enter plays the track."""

    selected = Signal()
    play = Signal(str)

    def __init__(
        self,
        *,
        empty: Callable[[], str],
        locked: Callable[[], bool],
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("moodSongTable")
        self.setAccessibleName(words.TOOL_MOOD_TABLE_NAME())
        self.setAccessibleDescription(words.TOOL_MOOD_TABLE_KEYS())
        self._locked = locked
        self.tracks = MoodSongModel(self)
        self.setModel(self.tracks)
        self.setItemDelegate(ChangeCellDelegate(self, locked))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        # The header shows no selection. With the table's own it asks for every cell of a column
        # after Ctrl+A, which takes seconds for a large Library.
        header.setSelectionModel(QItemSelectionModel(self.tracks, header))
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setSortingEnabled(True)
        for column, width in enumerate(_WIDTHS):
            self.setColumnWidth(column, width)
        fit = results_fit(_WIDTHS[1:])
        if session_factory is None:
            fit_table(self, fit, default_widths=_WIDTHS)
        else:
            PersistentTableBehavior(
                self,
                session_factory,
                table_id="tool-mood-map",
                default_widths=_WIDTHS,
                default_sort_column=-1,
                sorts_loaded_rows=True,
                remember_order=True,
                column_ids=("picked", "track", "energy", "feel", "tag"),
                fit=fit,
            )
        self.empty_state = attach_empty_state(self, empty)
        self.selectionModel().selectionChanged.connect(lambda *_: self.selected.emit())

    def current_song(self) -> MoodSong | None:
        """The one selected track. None: no row or several are selected."""

        ranges = self.selectionModel().selection()
        if ranges.count() != 1 or ranges.first().height() != 1:
            return None
        return self.tracks.song_at(ranges.first().top())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Space and not event.modifiers():
            if not self._locked() and not event.isAutoRepeat():
                parts = cast("Iterable[QItemSelectionRange]", self.selectionModel().selection())
                self.tracks.toggle(
                    chain.from_iterable(range(part.top(), part.bottom() + 1) for part in parts)
                )
            event.accept()
            return
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and not event.isAutoRepeat():
            if (song := self.tracks.song_at(self.currentIndex().row())) is not None:
                self.play.emit(song.path)
            event.accept()
            return
        super().keyPressEvent(event)


class MoodMapView(QWidget):
    """The map or its table, with the switch between them and what the picture means."""

    # The pick changed: the mood when it is a whole corner, else "".
    picked = Signal()
    # One row of the table was selected.
    selected = Signal()
    play = Signal(str)

    def __init__(
        self,
        *,
        locked: Callable[[], bool],
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("moodMapView")
        self.songs = MoodSongs(())
        self.pick: frozenset[int] = frozenset()
        self.mood = ""
        self._counted = MoodPick(self.songs, self.pick)
        self._message = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        line = WrappingRowLayout()
        line.setSpacing(8)
        self.legend = QLabel()
        self.legend.setObjectName("toolPageNote")
        self.legend.setTextFormat(Qt.TextFormat.PlainText)
        self.legend.setWordWrap(True)
        self.switch = Segmented(
            "moodMapAs",
            words.TOOL_MOOD_MAP_AS(),
            (("map", words.TOOL_MOOD_VIEW_MAP()), ("table", words.TOOL_MOOD_MAP_TABLE())),
        )
        self.switch.changed.connect(self.show_as)
        policy = self.legend.sizePolicy()
        policy.setHorizontalStretch(1)
        self.legend.setSizePolicy(policy)
        line.addWidget(self.legend)
        line.addWidget(self.switch)
        column.addLayout(line)
        self.map = MoodMap()
        self.map.picked.connect(self._map_picked)
        self.table = MoodSongTable(
            empty=lambda: self._message, locked=locked, session_factory=session_factory
        )
        self.table.tracks.pick_changed.connect(self._table_picked)
        self.table.selected.connect(self.selected)
        self.table.play.connect(self.play)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.map)
        self.stack.addWidget(self.table)
        column.addWidget(self.stack, 1)
        self._show_legend()

    # What it shows ----------------------------------------------------------------------------

    @property
    def as_table(self) -> bool:
        return self.stack.currentWidget() is self.table

    def show_as(self, which: str) -> None:
        """Show ``map`` or ``table``. The pick stays."""

        self.switch.set_value(which, quiet=True)
        self.stack.setCurrentWidget(self.table if which == "table" else self.map)
        self._show_legend()

    def set_songs(self, songs: MoodSongs) -> None:
        """Draw these tracks. Nothing is picked: only the person picks."""

        self.songs = songs
        self.map.set_songs(songs)
        self.table.tracks.set_songs(songs)
        self._set_pick(frozenset(), "")
        self._show_legend()

    def replace_songs(self, changed: Mapping[str, MoodSong]) -> None:
        """These tracks have other bands now. The pick and the order stay."""

        pick, mood = self.pick, self.mood
        self.set_songs(self.songs.replace(changed))
        self._set_pick(pick, mood if pick == self.songs.corners.get(mood) else "")

    def set_message(self, message: str) -> None:
        """Say this in place of the tracks ("" shows them)."""

        self._message = message
        self.map.set_message(message)
        self.table.empty_state.refresh()
        self._show_legend()

    def _show_legend(self) -> None:
        if self._message or not len(self.songs):
            text = ""
        elif self.as_table:
            text = words.TOOL_MOOD_TABLE_KEYS()
        elif self.map.shaded:
            text = words.TOOL_MOOD_MAP_SHADED()
        else:
            text = words.TOOL_MOOD_MAP_LEGEND()
        left = len(self.songs) - self.songs.drawn
        if left and not self._message and not self.as_table:
            reasons = ", ".join(
                words.TOOL_MOOD_REASON_COUNT(reason=reason, n=n)
                for reason, n in self.songs.missing.items()
            )
            text = f"{text} {words.TOOL_MOOD_MAP_MISSING(n=left, reasons=reasons)}"
        self.legend.setText(text)

    # The pick ---------------------------------------------------------------------------------

    def pick_corner(self, mood: str) -> None:
        self._set_pick(self.songs.corners[mood], mood)
        self.picked.emit()

    def pick_tracks(self, paths: Collection[str]) -> None:
        """Pick exactly these again. Nothing is emitted to the page."""

        songs = self.songs.songs
        self._set_pick(frozenset(at for at, song in enumerate(songs) if song.path in paths), "")

    def clear_pick(self) -> None:
        self._set_pick(frozenset(), "")
        self.picked.emit()

    def picked_now(self) -> MoodPick:
        """The picked tracks, counted once."""

        if self._counted.songs is not self.songs or self._counted.chosen is not self.pick:
            self._counted = MoodPick(self.songs, self.pick)
        return self._counted

    def picked_songs(self) -> list[MoodSong]:
        """The picked tracks in the order they were read."""

        return [self.songs.songs[at] for at in sorted(self.pick)]

    def _set_pick(self, pick: frozenset[int], mood: str) -> None:
        self.pick, self.mood = pick, mood
        self.map.set_pick(pick, mood)
        self.table.tracks.set_pick(pick)

    def _map_picked(self, pick: object, mood: str) -> None:
        if isinstance(pick, frozenset):
            self._set_pick(pick, mood)
            self.picked.emit()

    def _table_picked(self) -> None:
        self._set_pick(self.table.tracks.pick, "")
        self.picked.emit()


__all__ = ["MoodMapView", "MoodSongModel", "MoodSongTable"]
