"""Review's queue table: a model over the loaded proposals (0.8.33, part RA).

Before 0.8.33 the queue was a ``QStandardItemModel``: eight ``QStandardItem`` objects for every
proposal, about 160,000 for a production queue, built on the GUI thread on every load (10 s per
Review visit; chunked, 200-450 ms per chunk). :class:`ReviewQueueModel` holds only the order of
the visible rows (each row's index into the loaded queue) and each row's drawn cells
(``review_queue_index.ReviewRowCells``, computed once per load off the GUI thread); the view
asks for the cells of the rows it paints.

It behaves as the standard model did for everything Review relies on:

* the same texts and the row tone (``PIPELINE_ROW_TONE_ROLE``) on every cell, the row's queue
  index (``UserRole``) on the first cell, the same column titles. 0.8.36:
  rows are neutral (no ``BackgroundRole``); the State column paints a StateBadge and the
  Confidence column the confidence bar (``design_system.install_review_row_painting``);
* :meth:`sort` is the standard model's sort: a stable sort of the current row order by the
  column's text compared as Qt compares strings (UTF-16 code units, case-sensitive), descending
  keeping equal rows in their order; the selection follows its rows;
* :meth:`item` gives a read-only cell (``text()``, ``data(role)``, ``toolTip()``) and
  :meth:`removeRows` removes visible rows, as the tests and embedders used them.

Cells are not editable (a standard item was: F2 or typing put a cell into an editor whose text
was never saved anywhere).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from itertools import compress, repeat
from typing import Final

from PySide6.QtCore import (
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
)

from beatneat.application.review_warnings import approval_warnings
from beatneat.domain.source_damage import DAMAGED_SOURCE_BADGE, OUTDATED_LABEL
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import review_state_parts
from beatneat.ui.review_confidence import check_caption, warning_text
from beatneat.ui.review_labels import row_labels
from beatneat.ui.review_queue_index import (
    CELL_KEYS,
    CELL_TEXTS,
    CELL_TONE,
    CHANGES_COLUMN,
    CONFIDENCE_COLUMN,
    DURATION_COLUMN,
    EVIDENCE_COLUMN,
    REVIEW_COLUMNS,
    STATE_COLUMN,
    ReviewQueueIndex,
    ReviewRowCells,
    changed_cell_text,
)
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import PIPELINE_ROW_TONE_ROLE

_HEADERS: Final = (
    words.LIBRARY_FILE,
    words.FIELD_ARTIST,
    words.FIELD_TITLE,
    words.FIELD_ALBUM,
    words.CONFIDENCE,
    words.DETAIL_PROVIDER,
    words.LIBRARY_STATE,
    words.LIBRARY_INTEGRITY,
    words.HOME_CHANGES,
    words.DETAIL_HEADING,
)
# The saved layout uses stable source labels, independent of the displayed headers.
REVIEW_HEADERS: Final = tuple(message.text for message in _HEADERS)
# The columns' order on screen (option D): Title, Artist, Album, Changes, Confidence, Integrity,
# then the ones the Columns menu shows: Evidence, State, File and Provider.
REVIEW_VISUAL_ORDER: Final = (2, 1, 3, 8, 4, 7, 9, 6, 0, 5)
REVIEW_HIDDEN_COLUMNS: Final = frozenset({9, 6, 0, 5})
_DISPLAY: Final = int(Qt.ItemDataRole.DisplayRole)
_EDIT: Final = int(Qt.ItemDataRole.EditRole)
_ACCESSIBLE: Final = int(Qt.ItemDataRole.AccessibleTextRole)
_USER: Final = int(Qt.ItemDataRole.UserRole)
_TONE: Final = int(PIPELINE_ROW_TONE_ROLE)
_FLAGS: Final = (
    Qt.ItemFlag.ItemIsSelectable
    | Qt.ItemFlag.ItemIsEnabled
    | Qt.ItemFlag.ItemIsDragEnabled
    | Qt.ItemFlag.ItemIsDropEnabled
)


class ReviewCell:
    """One cell as ``QStandardItemModel.item(row, column)`` returned it (read-only)."""

    __slots__ = ("_column", "_model", "_row")

    def __init__(self, model: ReviewQueueModel, row: int, column: int) -> None:
        self._model = model
        self._row = row
        self._column = column

    def text(self) -> str:
        return str(self._model.cell_data(self._row, self._column, _DISPLAY) or "")

    def data(self, role: int = _USER + 1) -> object:
        return self._model.cell_data(self._row, self._column, int(role))

    def toolTip(self) -> str:
        return ""

    def row(self) -> int:
        return self._row

    def column(self) -> int:
        return self._column


class ReviewQueueModel(TextTableModel):
    """The visible Review rows over the loaded queue (see the module)."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # The queue index of each visible row, in display order, and each queue row's cells.
        self._rows: list[int] = []
        self._cells: list[ReviewRowCells] = []
        self._row_of: dict[int, int] | None = None
        self.presentation_revision = 0
        # The sort the rows are in, while nothing changed them since (a repeated sort is a no-op).
        self._sorted: tuple[int, Qt.SortOrder] | None = None
        # 0.8.34 (part SA): what the cells were drawn from (the controller's queue index) and,
        # per column and order, every queue row in that sort: a filter of the same rows takes
        # its rows' order from it instead of sorting again (40-60 ms over 81,000 rows).
        self._cells_source: object | None = None
        self._full_orders: dict[tuple[int, Qt.SortOrder], list[int]] = {}
        # 0.8.36 (part RA): the queue index the cells are exactly (its sort ranks and orders,
        # worked out off the GUI thread, sort the rows: ``ReviewQueueIndex.prepare_sort``).
        self._orders_source: ReviewQueueIndex | None = None
        # Live State text invalidates cached sorts, not the evidence for the rows.
        self._warning_source: ReviewQueueIndex | None = None
        self._stale_columns: frozenset[int] = frozenset()
        # The full order (column, descending) the rows are in, when they are one (or its rows
        # of a filter); set by the sort that produced them.
        self._from_full: tuple[int, bool] | None = None
        self._next_from_full: tuple[int, bool] | None = None
        # Asked for a column's ranks the index does not have yet (0.8.36): True when they will
        # be worked out off the GUI thread and the sort asked again (the rows keep their order
        # until then); None or False: sorted here.
        self.request_order: Callable[[ReviewQueueIndex, int, bool], bool] | None = None

    # -- the table -------------------------------------------------------------------------

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return REVIEW_COLUMNS

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = _DISPLAY,
    ) -> object:
        if role != _DISPLAY:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return _HEADERS[section]() if 0 <= section < REVIEW_COLUMNS else None
        return section + 1

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.ItemIsDropEnabled
        return _FLAGS

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = _DISPLAY,
    ) -> object:
        row = index.row()
        if row < 0 or row >= len(self._rows):
            return None
        return self._value(self._rows[row], index.column(), int(role))

    def confidence_warning(self, row: int) -> bool:
        if self._warning_source is None or not 0 <= row < len(self._rows):
            return False
        item = self._warning_source.items[self._rows[row]]
        return not item.apply_undone and bool(approval_warnings(item))

    def text_for_paint(self, row: int, column: int) -> str:
        text = self._cells[self._rows[row]][CELL_TEXTS][column]
        if column == CONFIDENCE_COLUMN and self._warning_source is not None:
            item = self._warning_source.items[self._rows[row]]
            if not item.apply_undone:
                return check_caption(item) or text
        if column in (CHANGES_COLUMN, EVIDENCE_COLUMN) and viewing_draft():
            return row_labels(text)
        return text

    def _value(self, source: int, column: int, role: int) -> object:
        cells = self._cells[source]
        if (
            column == CONFIDENCE_COLUMN
            and role in (_DISPLAY, _ACCESSIBLE, Qt.ItemDataRole.ToolTipRole)
            and self._warning_source is not None
        ):
            item = self._warning_source.items[source]
            reasons = approval_warnings(item)
            if reasons:
                if role == _DISPLAY:
                    return cells[CELL_TEXTS][column] if item.apply_undone else check_caption(item)
                tip = "\n".join(map(warning_text, reasons))
                return tip if role != _ACCESSIBLE else f"{cells[CELL_TEXTS][column]} {tip}"
        if role in (_DISPLAY, _ACCESSIBLE) and viewing_draft():
            text = cells[CELL_TEXTS][column]
            if column in (CHANGES_COLUMN, EVIDENCE_COLUMN):
                return row_labels(text)
            # State and Integrity delegates consume the original text when painting.
            if role == _ACCESSIBLE and column == STATE_COLUMN and text:
                state, word, detail = review_state_parts(text)
                return " · ".join(part for part in (word or state.word, detail) if part)
            if role == _ACCESSIBLE and column == DURATION_COLUMN:
                if text == OUTDATED_LABEL:
                    return words.LIBRARY_INTEGRITY_OUTDATED()
                if text.startswith(DAMAGED_SOURCE_BADGE):
                    return words.LIBRARY_DAMAGE_BADGE() + text.removeprefix(DAMAGED_SOURCE_BADGE)
        if role in (_DISPLAY, _EDIT) or (role == _ACCESSIBLE and column == CHANGES_COLUMN):
            return cells[CELL_TEXTS][column]
        if role == _TONE:
            return cells[CELL_TONE]
        if role == _USER:
            return source if column == 0 else None
        return None

    def cell_data(self, row: int, column: int, role: int) -> object:
        if not 0 <= row < len(self._rows) or not 0 <= column < REVIEW_COLUMNS:
            return None
        return self._value(self._rows[row], column, role)

    def item(self, row: int, column: int = 0) -> ReviewCell | None:
        """A read-only cell (``QStandardItemModel.item``), or None outside the table."""

        if not 0 <= row < len(self._rows) or not 0 <= column < REVIEW_COLUMNS:
            return None
        return ReviewCell(self, row, column)

    # -- the rows --------------------------------------------------------------------------

    @property
    def rows(self) -> list[int]:
        """The queue index of each visible row, in display order (do not change it)."""

        return self._rows

    @property
    def cells(self) -> list[ReviewRowCells]:
        """Each queue row's drawn cells (do not change it)."""

        return self._cells

    def source_index(self, row: int) -> int:
        """The queue index of a visible row (IndexError outside the table)."""

        if not 0 <= row < len(self._rows):
            raise IndexError("Review row no longer maps to a persisted proposal.")
        return self._rows[row]

    def row_of_source(self, source: int) -> int | None:
        """The visible row of a queue index, or None when it is filtered out."""

        if self._row_of is None:
            self._row_of = {value: row for row, value in enumerate(self._rows)}
        return self._row_of.get(source)

    @property
    def sorted_by(self) -> tuple[int, Qt.SortOrder] | None:
        """The column and order the rows are sorted by while nothing changed them since."""

        return self._sorted

    def reset_rows(
        self,
        rows: Sequence[int],
        cells: Sequence[ReviewRowCells],
        *,
        sorted_by: tuple[int, Qt.SortOrder] | None = None,
        cells_source: object | None = None,
        orders: ReviewQueueIndex | None = None,
        stale_columns: frozenset[int] = frozenset(),
        row_positions: dict[int, int] | None = None,
    ) -> None:
        """Show these rows (queue indices, in display order) drawn with ``cells``;
        ``sorted_by``: they are already in that sort's order (sorting again changes nothing);
        ``cells_source``: what the cells were drawn from (the same source draws the same keys,
        so the sorts of every row are kept for the next filter); ``orders`` (0.8.36): the queue
        index ``cells`` were drawn from, row for row: its sort ranks sort the rows, but in the
        ``stale_columns``, whose texts differ from its cells for some rows."""

        self.beginResetModel()
        if cells_source is None or cells_source is not self._cells_source:
            self._full_orders = {}
        self._cells_source = cells_source
        self._orders_source = orders
        self._warning_source = orders
        self._stale_columns = stale_columns
        self._from_full = None
        self._rows = rows if row_positions is not None and isinstance(rows, list) else list(rows)
        self._cells = (
            cells if row_positions is not None and isinstance(cells, list) else list(cells)
        )
        self._row_of = row_positions
        self.presentation_revision += 1
        self._sorted = sorted_by
        self.endResetModel()

    def set_state_text(self, row: int, text: str) -> None:
        """Replace a visible row's State text (the selected row's exact live comparison)."""

        if not 0 <= row < len(self._rows):
            return
        source = self._rows[row]
        current = self._cells[source]
        if current[CELL_TEXTS][STATE_COLUMN] == text:
            return
        self._cells[source] = changed_cell_text(current, STATE_COLUMN, text)
        self.presentation_revision += 1
        self._full_orders, self._cells_source, self._orders_source = {}, None, None
        self._from_full = None
        if self._sorted is not None and self._sorted[0] == STATE_COLUMN:
            self._sorted = None  # sorted by State: a sort may move the row
        changed = self.index(row, STATE_COLUMN)
        self.dataChanged.emit(changed, changed)

    def removeRows(
        self,
        row: int,
        count: int,
        parent: QModelIndex | QPersistentModelIndex | None = None,
    ) -> bool:
        if (parent is not None and parent.isValid()) or count < 0:
            return False
        if count == 0:
            return True
        if row < 0 or row + count > len(self._rows):
            return False
        self.beginRemoveRows(QModelIndex(), row, row + count - 1)
        del self._rows[row : row + count]
        self.presentation_revision += 1
        self._row_of = None
        self.endRemoveRows()
        return True

    # -- sorting ---------------------------------------------------------------------------

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """The standard model's sort (see the module); the selection follows its rows."""

        if not 0 <= column < REVIEW_COLUMNS:
            return
        if self._sorted == (column, order):
            return
        descending = order == Qt.SortOrder.DescendingOrder
        indexed = self._indexed_order(column, descending)
        if indexed is not None:
            self._apply_order(indexed)
            self._sorted = (column, order)
            return
        index = self._orders_source
        if (
            index is not None
            and column not in self._stale_columns
            and self.request_order is not None
            and self.request_order(index, column, descending)
        ):
            return
        cells = self._cells
        rows = self._rows
        full = self._full_orders.get((column, order))
        if full is None and len(rows) * 4 >= len(cells):
            keys = [row_cells[CELL_KEYS][column] for row_cells in cells]
            full = sorted(range(len(cells)), key=keys.__getitem__, reverse=descending)
            if self._cells_source is not None:
                self._full_orders[(column, order)] = full
        if full is not None and rows == sorted(rows):
            # 0.8.34: rows in queue order keep the stable sort's order of every row: the same
            # order a stable sort of these rows alone gives.
            ordered = list(full) if len(rows) == len(cells) else _shown_in(full, rows, len(cells))
        elif len(rows) * 4 < len(cells):
            # 0.8.34: a filtered few rows: their own keys (the whole queue's took ~10 ms).
            ordered = sorted(
                rows, key=lambda source: cells[source][CELL_KEYS][column], reverse=descending
            )
        else:
            keys = [row_cells[CELL_KEYS][column] for row_cells in cells]
            ordered = sorted(rows, key=keys.__getitem__, reverse=descending)
        self._apply_order(ordered)
        self._sorted = (column, order)

    def _indexed_order(self, column: int, descending: bool) -> list[int] | None:
        """The rows in ``column``'s sort from the queue index's ranks and orders (0.8.36: the
        same order as sorting the texts, in a fraction of the time), or None without them."""

        index = self._orders_source
        if index is None or len(index.cells) != len(self._cells) or column in self._stale_columns:
            return None
        ranks = index.sort_ranks(column)
        if ranks is None:
            return None
        rows = self._rows
        full = index.full_order(column, descending)
        # Rows in queue order, or in this column's other full order (whose equal rows are in
        # queue order: a stable sort keeps them so), take the stable sort's order of every row.
        if full is not None and (
            self._from_full == (column, not descending) or rows == sorted(rows)
        ):
            self._next_from_full = (column, descending)
            return list(full) if len(rows) == len(ranks) else _shown_in(full, rows, len(ranks))
        return sorted(rows, key=ranks.__getitem__, reverse=descending)

    def _apply_order(self, ordered: list[int]) -> None:
        from_full, self._next_from_full = self._next_from_full, None
        if ordered == self._rows:
            self._from_full = from_full
            return
        self.layoutAboutToBeChanged.emit()
        old_rows = self._rows
        persistent = self.persistentIndexList()
        if persistent:
            sources = {
                old_rows[index.row()] for index in persistent if 0 <= index.row() < len(old_rows)
            }
            # 0.8.36: a few rows (the selection, the current row) are looked up where they went;
            # a map of every row was built for them (25 ms at 200,000 rows).
            new_row_of = (
                {source: ordered.index(source) for source in sources}
                if len(sources) <= 64
                else {source: row for row, source in enumerate(ordered)}
            )
            moved = []
            for index in persistent:
                old = index.row()
                if 0 <= old < len(old_rows):
                    moved.append(self.index(new_row_of[old_rows[old]], index.column()))
                else:
                    moved.append(QModelIndex())
            self.changePersistentIndexList(persistent, moved)
        self._rows = ordered
        self.presentation_revision += 1
        self._row_of = None  # made when asked (``row_of_source``)
        self._from_full = from_full
        self.layoutChanged.emit()


def _shown_in(order: list[int], rows: Sequence[int], count: int) -> list[int]:
    """The sources of ``rows`` in ``order``'s order (C-level iteration: 0.8.36)."""

    shown = bytearray(count)
    deque(map(shown.__setitem__, rows, repeat(1)), maxlen=0)
    return list(compress(order, map(shown.__getitem__, order)))


__all__ = [
    "REVIEW_HEADERS",
    "REVIEW_HIDDEN_COLUMNS",
    "REVIEW_VISUAL_ORDER",
    "ReviewCell",
    "ReviewQueueModel",
]
