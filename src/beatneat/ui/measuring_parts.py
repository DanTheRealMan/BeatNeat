"""What the measuring workbench shows: which tracks it reads, and the table of readings (0.9.10).

``measuring_page.py`` puts these parts together. ``MeasureScope`` asks which tracks to measure.
``MeasureTable`` lists the readings: it paints its cells and holds no widget for a row, so ten
thousand readings cost a screen of them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QDir,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    QStringListModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCompleter,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as labels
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

type Cell = str | Change | CellNote
type Index = QModelIndex | QPersistentModelIndex

_NO_INDEX: Final = QModelIndex()
_RIGHT: Final = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


@dataclass(frozen=True, slots=True)
class MeasureColumn:
    """One column. ``key`` names it in the remembered layout and never changes; ``width`` is its
    share of the room; ``reason`` is the column that says why a track is left out."""

    key: str
    title: str
    width: int = 110
    right: bool = False
    reason: bool = False


@dataclass(frozen=True, slots=True)
class MeasureRow:
    """One measured track. ``key`` is its path, ``group`` the chip that lists it, and ``writes``
    says that it can be ticked. ``sort`` holds a value for each column whose text does not sort
    as it reads (a number); ``data`` is the tool's own reading."""

    key: str
    group: str
    cells: tuple[Cell, ...]
    writes: bool = False
    sort: tuple[Any, ...] = ()
    data: Any = field(default=None, compare=False, repr=False)

    def order(self, column: int) -> tuple[int, Any]:
        """What the column sorts by; a track without a value comes last."""

        value = self.sort[column] if column < len(self.sort) else None
        if isinstance(value, int | float):
            return (0, value)
        text = self.text(column) if value is None else str(value)
        return (1, text.casefold()) if text else (2, "")

    def text(self, column: int) -> str:
        cell = self.cells[column]
        return cell if isinstance(cell, str) else cell.text()


class MeasureModel(QAbstractTableModel):
    """The listed readings, with their ticks in the first column."""

    ticks_changed = Signal()

    def __init__(self, columns: Sequence[MeasureColumn], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.columns = tuple(columns)
        self.rows: list[MeasureRow] = []
        # The ticked tracks, listed now or not (another chip is chosen). Read it anywhere, change
        # it only here: a count of the ticks holds as long as ``tick_changes`` stays.
        self.ticked: set[str] = set()
        self.tick_changes = 0
        # Why a track was left out of the last Apply.
        self.left_out: dict[str, str] = {}
        self._ticking = False
        self._sorted_by: tuple[int, Qt.SortOrder] = (-1, Qt.SortOrder.AscendingOrder)
        self._reason = next((at for at, column in enumerate(columns) if column.reason), -1)

    # The rows ---------------------------------------------------------------------------------

    def replace(self, rows: Iterable[MeasureRow]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self._sort_rows()
        self.endResetModel()

    def extend(self, rows: Sequence[MeasureRow]) -> None:
        """Add the next readings. They take their places when a column sorts the list."""

        if not rows:
            return
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(rows) - 1)
        self.rows.extend(rows)
        self.endInsertRows()
        if self._sorted_by[0] >= 1:
            self.sort(*self._sorted_by)

    def row_at(self, row: int) -> MeasureRow | None:
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def set_ticks(self, keys: Iterable[str]) -> None:
        self.ticked = set(keys)
        self.tick_changes += 1
        self.repaint_rows()
        self.ticks_changed.emit()

    def add_ticks(self, keys: Iterable[str]) -> None:
        """Tick these too, before the page shows them. Nothing is emitted."""

        self.ticked.update(keys)
        self.tick_changes += 1

    def clear_ticks(self) -> None:
        self.ticked = set()
        self.tick_changes += 1

    def drop_ticks(self, *keys: Iterable[str]) -> None:
        """Take the tick from these, listed or not. Nothing is emitted."""

        self.ticked.difference_update(*keys)
        self.tick_changes += 1

    def set_ticking(self, ticking: bool) -> None:
        """Show the check boxes: not while the measurement runs, when nothing can be applied."""

        if ticking != self._ticking:
            self._ticking = ticking
            self.repaint_rows()

    def set_left_out(self, reasons: Mapping[str, str]) -> None:
        self.left_out = dict(reasons)
        self.repaint_rows()

    def repaint_rows(self) -> None:
        if self.rows:
            last = self.index(len(self.rows) - 1, self.columnCount() - 1)
            self.dataChanged.emit(self.index(0, 0), last)

    def toggle(self, row: int) -> None:
        found = self.row_at(row)
        if found is None or not self._can_tick(found):
            return
        self.ticked.symmetric_difference_update({found.key})
        self.tick_changes += 1
        self.dataChanged.emit(self.index(row, 0), self.index(row, 0))
        self.ticks_changed.emit()

    def _can_tick(self, row: MeasureRow) -> bool:
        return self._ticking and row.writes

    # Qt's questions ---------------------------------------------------------------------------

    def rowCount(self, parent: Index = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: Index = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(self.columns) + 1

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal or not 0 <= section <= len(self.columns):
            return None
        if section == 0:
            # A narrow column of boxes: its name is spoken, never drawn.
            return labels.TOOL_MEASURE_TICKED() if role == _SPOKEN else None
        column = self.columns[section - 1]
        if role == Qt.ItemDataRole.DisplayRole:
            return column.title
        if role == Qt.ItemDataRole.TextAlignmentRole and column.right:
            return _RIGHT
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        row = self.row_at(index.row()) if index.column() == 0 else None
        if row is not None and self._can_tick(row):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        row = self.row_at(index.row())
        if row is None:
            return None
        if role == ROW_KEY_ROLE:
            return row.key
        if index.column() == 0:
            return self._tick_data(row, role)
        if role not in _CELL_ROLES:
            return None
        column = index.column() - 1
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _RIGHT if self.columns[column].right else None
        cell: Cell = row.cells[column]
        # A refused Undo leaves the write in place. Its reason belongs in the details.
        if (
            column == self._reason
            and row.group != "written"
            and (why := self.left_out.get(row.key))
        ):
            cell = CellNote("left_out", why)
        if role == CHANGE_ROLE:
            return None if isinstance(cell, str) else cell
        if role == _SPOKEN:
            return cell if isinstance(cell, str) else cell.spoken()
        if role == Qt.ItemDataRole.ToolTipRole and column == 0:
            return row.key  # The list shows the file name; this says where the song is.
        return cell if isinstance(cell, str) else cell.text()

    def _tick_data(self, row: MeasureRow, role: int) -> Any:
        if role == LEFT_OUT_ROLE:
            return row.group != "written" and row.key in self.left_out
        if not self._can_tick(row):
            return None
        ticked = row.key in self.ticked
        if role == Qt.ItemDataRole.CheckStateRole:
            return Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked
        if role == _SPOKEN:
            return labels.TOOL_MEASURE_TICK_NAME(name=row.text(0))
        return None

    def setData(self, index: Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0:
            return False
        row = self.row_at(index.row())
        if row is None or not self._can_tick(row):
            return False
        if (Qt.CheckState(value) == Qt.CheckState.Checked) != (row.key in self.ticked):
            self.toggle(index.row())
        return True

    # Order ------------------------------------------------------------------------------------

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        self._sorted_by = (column, order)
        if column < 1 or not self.rows:
            return
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        kept = [(index, self.rows[index.row()].key) for index in old]
        self._sort_rows()
        places = {row.key: place for place, row in enumerate(self.rows)} if kept else {}
        self.changePersistentIndexList(
            [index for index, _key in kept],
            [self.index(places[key], index.column()) for index, key in kept],
        )
        self.layoutChanged.emit()

    def _sort_rows(self) -> None:
        column, order = self._sorted_by
        if column < 1:
            return
        # Tracks without a value stay at the end in either order, and equal ones are listed by
        # their folder: two songs can have the same file name.
        ranked = [
            (row.order(column - 1), row) for row in sorted(self.rows, key=lambda row: row.key)
        ]
        known = [item for item in ranked if item[0][0] < 2]
        known.sort(key=lambda item: item[0], reverse=order == Qt.SortOrder.DescendingOrder)
        self.rows = [row for _key, row in known] + [row for key, row in ranked if key[0] == 2]


_SPOKEN: Final = Qt.ItemDataRole.AccessibleTextRole
_CELL_ROLES: Final = frozenset(
    {
        int(Qt.ItemDataRole.DisplayRole),
        int(Qt.ItemDataRole.ToolTipRole),
        int(_SPOKEN),
        int(Qt.ItemDataRole.TextAlignmentRole),
        CHANGE_ROLE,
    }
)


class MeasureTable(QTableView):
    """The table of readings. Space ticks the current row, whichever cell has the focus."""

    selected = Signal()

    def __init__(
        self,
        columns: Sequence[MeasureColumn],
        *,
        name: str,
        layout_key: str,
        empty: Callable[[], str],
        locked: Callable[[], bool],
        session_factory: SessionFactory | None = None,
    ) -> None:
        """``layout_key`` names the remembered widths and order; ``locked`` keeps the ticks as
        they are while a change is planned or written."""

        super().__init__()
        self.setObjectName("measureTable")
        self.setAccessibleName(name)
        self._locked = locked
        self.readings = MeasureModel(columns, self)
        self.setModel(self.readings)
        self.setItemDelegate(ChangeCellDelegate(self, locked))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setSortingEnabled(True)
        widths = (36, *(column.width for column in columns))
        for column, width in enumerate(widths):
            self.setColumnWidth(column, width)
        fit = results_fit(widths[1:])
        if session_factory is None:
            fit_table(self, fit, default_widths=widths)
        else:
            PersistentTableBehavior(
                self,
                session_factory,
                table_id=layout_key,
                default_widths=widths,
                default_sort_column=-1,
                sorts_loaded_rows=True,
                remember_order=True,
                column_ids=("ticked", *(column.key for column in columns)),
                fit=fit,
            )
        self.empty_state = attach_empty_state(self, empty)
        self.selectionModel().selectionChanged.connect(lambda *_: self.selected.emit())

    def selected_row(self) -> MeasureRow | None:
        rows = self.selectionModel().selectedRows()
        return self.readings.row_at(rows[0].row()) if rows else None

    def select(self, key: str) -> None:
        """Select a listed track again (after the list was read anew), else the first one."""

        rows = self.readings.rows
        place = next((at for at, row in enumerate(rows) if row.key == key), 0) if key else 0
        if rows:
            self.selectRow(place)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.modifiers():
            if not self._locked() and not event.isAutoRepeat():
                self.readings.toggle(self.currentIndex().row())
            event.accept()
            return
        super().keyPressEvent(event)


class MeasureScope(QWidget):
    """Which tracks to measure: Library's selection, an album, a folder or the whole Library."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("measureScope")
        self._selected: tuple[Path, ...] = ()
        self._count = 0
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.kind = QComboBox()
        self.kind.setObjectName("measureScopeKind")
        self.kind.setAccessibleName(labels.TOOL_MEASURE_WHICH())
        for value, words in (
            ("paths", labels.TOOL_MEASURE_SELECTED),
            ("album", labels.TOOL_MEASURE_ALBUM),
            ("folder", labels.TOOL_MEASURE_FOLDER),
            ("library", labels.TOOL_MEASURE_LIBRARY),
        ):
            self.kind.addItem(words(), value)
        column.addWidget(self.kind)
        self.note = QLabel()
        self.note.setObjectName("toolPageNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        column.addWidget(self.note)
        self.album = self._field("measureScopeAlbum", labels.AUDIO_LEVEL_ALBUM_TITLE())
        self.album_names = QStringListModel(self)
        self.suggestions = QCompleter(self.album_names, self.album)
        self.suggestions.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.suggestions.setFilterMode(Qt.MatchFlag.MatchContains)
        self.album.setCompleter(self.suggestions)
        self.album_artist = self._field("measureScopeArtist", labels.AUDIO_LEVEL_ARTIST_OPTIONAL())
        column.addWidget(self.album)
        column.addWidget(self.album_artist)
        self.folder_row = QWidget()
        row = QHBoxLayout(self.folder_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.folder = self._field("measureScopeFolder", labels.AUDIO_LEVEL_FOLDER())
        row.addWidget(self.folder, 1)
        self.browse_button = QPushButton(labels.TOOL_PAGE_BROWSE())
        self.browse_button.setObjectName("measureScopeBrowse")
        self.browse_button.setProperty("actionIcon", "none")
        self.browse_button.setAccessibleName(labels.TOOL_PAGE_BROWSE_TITLE())
        self.browse_button.clicked.connect(self._browse)
        row.addWidget(self.browse_button)
        column.addWidget(self.folder_row)
        self.kind.currentIndexChanged.connect(self._kind_chosen)
        self._show_fields()

    def _field(self, name: str, words: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setObjectName(name)
        edit.setPlaceholderText(words)
        edit.setAccessibleName(words)
        edit.setClearButtonEnabled(True)
        edit.textChanged.connect(lambda _text: self.changed.emit())
        return edit

    def open_with(self, paths: Sequence[Path], count: int, folder: str) -> None:
        """Offer Library's selection (``count`` tracks, which may be more than ``paths`` can
        name) or, without one, the folder. Nothing is emitted."""

        self._selected, self._count = tuple(paths), count
        with QSignalBlocker(self), QSignalBlocker(self.kind):
            if not self.folder.text():
                self.folder.setText(folder)
            self.choose("paths" if count else "folder")
        self._show_fields()

    def choose(self, kind: str) -> None:
        self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))

    @property
    def value(self) -> str:
        return str(self.kind.currentData())

    @property
    def selected(self) -> tuple[Path, ...]:
        return self._selected

    @property
    def selected_count(self) -> int:
        return self._count

    def scope(self) -> dict[str, object]:
        """The scope as the service takes it. ``ValueError`` says what is missing."""

        if self.value == "paths":
            if self._selected and len(self._selected) == self._count:
                return {"paths": [str(path) for path in self._selected]}
            raise ValueError(labels.TOOL_MEASURE_NO_SELECTION())
        if self.value == "album" and (album := self.album.text().strip()):
            artist = self.album_artist.text().strip()
            return {"album": album, **({"album_artist": artist} if artist else {})}
        if self.value == "folder" and (folder := self.folder.text().strip()):
            return {"folder": folder}
        if self.value == "library":
            return {"library": True}
        raise ValueError(labels.AUDIO_TEMPO_CHOOSE())

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, labels.TOOL_PAGE_BROWSE_TITLE(), self.folder.text().strip()
        )
        if folder:
            self.folder.setText(QDir.toNativeSeparators(folder))

    def _kind_chosen(self, _index: int) -> None:
        self._show_fields()
        self.changed.emit()

    def _show_fields(self) -> None:
        kind = self.value
        self.note.setText(labels.AUDIO_LEVEL_SELECTED(n=self._count) if kind == "paths" else "")
        self.note.setVisible(kind == "paths")
        self.album.setVisible(kind == "album")
        self.album_artist.setVisible(kind == "album")
        self.folder_row.setVisible(kind == "folder")


def scope_words(scope: Mapping[str, Any]) -> str:
    """What a measurement covered, in a few words, from the scope it was started with."""

    if paths := scope.get("paths"):
        return labels.TOOL_MEASURE_SCOPE_SELECTED(n=len(paths))
    if album := scope.get("album"):
        return labels.TOOL_MEASURE_SCOPE_ALBUM(name=str(album))
    if folder := scope.get("folder"):
        return str(folder)
    return labels.TOOL_MEASURE_LIBRARY() if scope.get("library") else ""


__all__ = [
    "Cell",
    "MeasureColumn",
    "MeasureModel",
    "MeasureRow",
    "MeasureScope",
    "MeasureTable",
    "scope_words",
]
