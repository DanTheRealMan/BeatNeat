"""The list of playlists on the Playlists page: every program's, with ticks (0.9.11).

It shows what the server listed and nothing else: a playlist that can't be changed stays in the
list with its reason, and one that BeatNeat can only copy can still be opened.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final, cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtWidgets import QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget

from beatneat.application.playlist_contract import Document
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_model import TickTable, notice_text, notice_words
from beatneat.ui.playlist_builder_parts import note
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.wrapping_row import WrappingRowLayout

type Index = QModelIndex | QPersistentModelIndex

ALL: Final = "all"
PLEX: Final = "plex"
FILES: Final = "file"
BLOCKED: Final = "blocked"
COLUMN_PICK, COLUMN_NAME, COLUMN_WHERE, COLUMN_SONGS, COLUMN_NOTE = range(5)
_HEADERS: Final = (
    words.LISTS_COLUMN_PICK,
    words.LISTS_PLAYLIST,
    words.LISTS_COLUMN_WHERE,
    words.LISTS_ASK_SONGS,
    words.LISTS_COLUMN_NOTE,
)
_FIT: Final = TableFit(
    elastic={COLUMN_NAME: 14.0, COLUMN_WHERE: 8.0, COLUMN_NOTE: 14.0},
    compact={COLUMN_PICK: "✓", COLUMN_SONGS: "12,345"},
    weights={COLUMN_NAME: 3.0, COLUMN_WHERE: 2.0, COLUMN_NOTE: 3.0},
    give_way=(COLUMN_WHERE,),
    comfort=12.0,
)


def can_open(row: Mapping[str, Any]) -> bool:
    """Whether the songs can be arranged: in place, or as an ordinary copy."""

    return row["blocked"] is None or bool(row["blocked"]["copy"])


def where_words(row: Mapping[str, Any]) -> str:
    if row["program"] == PLEX:
        return words.LISTS_CHIP_PLEX()
    folder = PureWindowsPath(str(row["place"])).name or str(row["place"])
    return words.LISTS_FILE_IN(folder=folder)


class PlaylistsModel(QAbstractTableModel):
    """``rows`` keeps the order of the answer, ``shown`` is that list as the person sorted it.
    A sorting by Qt asked this model about 20,000 questions for 200 playlists."""

    ticked = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows: list[Document] = []
        self.shown: list[Document] = []
        self.picked: set[str] = set()
        self._by: tuple[int, Qt.SortOrder] = (-1, Qt.SortOrder.AscendingOrder)

    def set_playlists(self, rows: Sequence[Document]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.picked &= {str(row["playlist"]) for row in rows if can_open(row)}
        self.shown = self._sorted()
        self.endResetModel()

    def set_picked(self, playlists: Sequence[str]) -> None:
        self.beginResetModel()
        self.picked = set(playlists) & {str(r["playlist"]) for r in self.rows if can_open(r)}
        self.shown = self._sorted()
        self.endResetModel()

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        self._by = (column, order)
        self.layoutAboutToBeChanged.emit()
        before, self.shown = self.shown, self._sorted()
        places = {id(row): place for place, row in enumerate(self.shown)}
        kept = self.persistentIndexList()
        self.changePersistentIndexList(
            kept, [self.index(places[id(before[i.row()])], i.column()) for i in kept]
        )
        self.layoutChanged.emit()

    def _sorted(self) -> list[Document]:
        column, order = self._by
        rows = list(self.rows)
        if column >= 0:
            if column != COLUMN_NAME:  # Equal ones stand by name.
                rows.sort(key=lambda row: self._key(row, COLUMN_NAME))
            down = order == Qt.SortOrder.DescendingOrder
            rows.sort(key=lambda row: self._key(row, column), reverse=down)
        return rows

    def _key(self, row: Document, column: int) -> Any:
        if column == COLUMN_PICK:
            return str(row["playlist"]) not in self.picked
        if column == COLUMN_SONGS:
            return -1 if row["songs"] is None else int(row["songs"])
        return self._text(row, column).casefold()

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.shown)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]()
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.column() == COLUMN_PICK and can_open(self.shown[index.row()]):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        row, column = self.shown[index.row()], index.column()
        if role == Qt.ItemDataRole.CheckStateRole and column == COLUMN_PICK:
            if not can_open(row):
                return None
            on = str(row["playlist"]) in self.picked
            return Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, column)
        if role == Qt.ItemDataRole.AccessibleTextRole and column == COLUMN_PICK:
            return str(row["name"])
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == COLUMN_NOTE and row["blocked"]:
                return notice_text(row["blocked"])
            return str(row["place"]) if column == COLUMN_WHERE else self._text(row, column)
        if role == Qt.ItemDataRole.TextAlignmentRole and column == COLUMN_SONGS:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def _text(row: Document, column: int) -> str:
        if column == COLUMN_NAME:
            return str(row["name"])
        if column == COLUMN_WHERE:
            return where_words(row)
        if column == COLUMN_SONGS:
            # Not known is not zero: the cell stays empty.
            return "" if row["songs"] is None else display_number(int(row["songs"]))
        if column == COLUMN_NOTE and row["blocked"]:
            return notice_words(row["blocked"])[0]
        return ""

    def setData(self, index: Index, value: object, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or not index.isValid():
            return False
        ref = str(self.shown[index.row()]["playlist"])
        if Qt.CheckState(cast("int", value)) == Qt.CheckState.Checked:
            self.picked.add(ref)
        else:
            self.picked.discard(ref)
        self.dataChanged.emit(index, index, [role])
        if self._by[0] == COLUMN_PICK:
            self.sort(*self._by)
        self.ticked.emit()
        return True


class _Filter(QSortFilterProxyModel):
    def __init__(self, source: PlaylistsModel) -> None:
        super().__init__(source)
        self.kind, self.text = ALL, ""
        self.setSourceModel(source)

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """The list sorts itself, this filter only leaves rows out."""

        self.sourceModel().sort(column, order)

    def narrow(self, kind: str, text: str) -> None:
        self.beginFilterChange()
        self.kind, self.text = kind, text.casefold().strip()
        self.endFilterChange()

    def filterAcceptsRow(self, source_row: int, source_parent: Index) -> bool:
        row = cast("PlaylistsModel", self.sourceModel()).shown[source_row]
        if self.kind == BLOCKED and row["blocked"] is None:
            return False
        if self.kind in {PLEX, FILES} and row["program"] != self.kind:
            return False
        return self.text in f"{row['name']}\n{row['place']}".casefold()


class PlaylistPicker(QWidget):
    """``opened`` asks for one playlist, ``picked_changed`` follows the ticks."""

    opened = Signal(str)
    picked_changed = Signal()

    def __init__(self, factory: SessionFactory | None = None) -> None:
        super().__init__()
        self.setObjectName("playlistPicker")
        self.model = PlaylistsModel(self)
        self.filter = _Filter(self.model)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        top = QWidget()
        row = WrappingRowLayout(top)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.chips = CountChips(
            (
                CountChip(ALL, words.LISTS_SHOW_ALL_PLAYLISTS()),
                CountChip(PLEX, words.LISTS_CHIP_PLEX()),
                CountChip(FILES, words.LISTS_CHIP_FILES()),
                CountChip(BLOCKED, words.LISTS_CHIP_BLOCKED()),
            )
        )
        self.chips.chosen.connect(lambda _value: self._narrow())
        row.addWidget(self.chips)
        self.search = QLineEdit()
        self.search.setObjectName("playlistFind")
        self.search.setPlaceholderText(words.LISTS_FIND())
        self.search.setAccessibleName(words.LISTS_FIND())
        enable_search_clear(self.search)
        self.search.setMinimumWidth(180)
        policy = self.search.sizePolicy()
        policy.setHorizontalStretch(1)
        self.search.setSizePolicy(policy)
        self.search.textChanged.connect(lambda _text: self._narrow())
        row.addWidget(self.search)
        column.addWidget(top)
        self.table = TickTable(words.LISTS_LIST(), COLUMN_PICK)
        self.table.setObjectName("playlistList")
        self.table.setModel(self.filter)
        self.table.setMinimumHeight(220)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COLUMN_NAME, Qt.SortOrder.AscendingOrder)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "playlists")
        column.addWidget(self.table, 1)
        self.empty = words_over(self.table)
        self.detail = note()
        self.detail.hide()
        column.addWidget(self.detail)
        self.table.opened.connect(self._open)
        self.table.selectionModel().currentRowChanged.connect(lambda _new, _old: self._explain())
        self.model.ticked.connect(self.picked_changed)

    # What the page asks and says ------------------------------------------------------------------
    @property
    def picked(self) -> list[Document]:
        """The ticked playlists, in the order of the list."""

        return [row for row in self.model.rows if str(row["playlist"]) in self.model.picked]

    def show_playlists(self, rows: Sequence[Document]) -> None:
        self.model.set_playlists(rows)
        counts = {
            ALL: len(rows),
            PLEX: sum(row["program"] == PLEX for row in rows),
            FILES: sum(row["program"] == FILES for row in rows),
            BLOCKED: sum(row["blocked"] is not None for row in rows),
        }
        self.chips.set_counts(counts)
        self.chips.buttons[BLOCKED].setVisible(bool(counts[BLOCKED]))
        if not counts.get(self.chips.value(), 0):
            self.chips.buttons[ALL].setChecked(True)
        self._narrow()
        self.picked_changed.emit()

    def set_picked(self, playlists: Sequence[str]) -> None:
        self.model.set_picked(playlists)
        self.picked_changed.emit()

    def _narrow(self) -> None:
        self.filter.narrow(self.chips.value(), self.search.text())
        nothing = bool(self.model.rows) and not self.filter.rowCount()
        self.empty.setText(words.LISTS_NO_MATCH() if nothing else "")
        self.empty.setVisible(nothing)
        self._explain()

    def _row(self, row: int) -> Document | None:
        index = self.filter.mapToSource(self.filter.index(row, 0))
        return self.model.shown[index.row()] if index.isValid() else None

    def _open(self, row: int) -> None:
        found = self._row(row)
        if found is not None and can_open(found):
            self.opened.emit(str(found["playlist"]))

    def _explain(self) -> None:
        """The whole reason of the row with the focus: the table cuts long texts."""

        found = self._row(self.table.currentIndex().row())
        blocked = None if found is None else found["blocked"]
        self.detail.setVisible(blocked is not None)
        if found is not None and blocked is not None:
            text = words.LISTS_LINE(name=str(found["name"]), text=notice_text(blocked))
            self.detail.setText(text)
            self.table.setAccessibleDescription(text)
        else:
            self.table.setAccessibleDescription("")


def words_over(table: QTableView) -> QLabel:
    """Words in the middle of an empty table."""

    label = QLabel(table.viewport())
    label.setProperty("typeStyle", "caption")
    label.setProperty("settingsTransparent", True)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    QVBoxLayout(table.viewport()).addWidget(label)
    label.hide()
    return label


__all__ = ["PlaylistPicker", "PlaylistsModel", "can_open", "where_words", "words_over"]
