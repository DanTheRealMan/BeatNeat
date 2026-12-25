"""The list of Sync to Plex: every change, with a tick for its track (0.9.9).

The model holds all rows and the view asks only for the cells it paints, so a comparison of
many thousands of changes needs no pages. A tick belongs to a track: ticking one of its rows
ticks them all, because a sync sends all changes of a track together. An album that the sync
merges stands for all its tracks, so its box is half ticked when only some of them are chosen.
The tracks that give one album another cover are ticked together too.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyleOptionViewItem,
    QTableView,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as msg
from beatneat.ui.design_system import option_tokens
from beatneat.ui.plex_sync_rows import ALL, CHIPS, KEPT, NEEDS, SyncReview, SyncRow
from beatneat.ui.table_fit import CELL_PADDING, TableFit, fit_table
from beatneat.ui.table_widgets import PersistentTableBehavior, SortableHeaderView
from beatneat.ui.tool_changes import LEFT_OUT_ROLE, ChangeCellDelegate

TICK, TRACK, FIELD, IN_FILE, IN_PLEX, AFTER = range(6)
WHERE_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 20
SAME_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 21
_COLUMNS: Final = (
    None,
    msg.PLEX_SYNC_COLUMN_TRACK,
    msg.PLEX_SYNC_COLUMN_FIELD,
    msg.PLEX_SYNC_COLUMN_FILE,
    msg.PLEX_SYNC_COLUMN_PLEX,
    msg.PLEX_SYNC_COLUMN_AFTER,
)
_COLUMN_IDS: Final = ("Tick", "Track", "Field", "In your file", "In Plex now", "After sync")
_WIDTHS: Final = (34, 260, 110, 180, 180, 180)


def _field_width(font: QFont) -> int:
    """Room for the longest name in the Field column, in the person's text size and language."""

    metrics = QFontMetrics(font)
    named = (message for key, message in CHIPS.items() if key not in {ALL, KEPT, NEEDS})
    # A cell of this list has wider margins than CELL_PADDING counts with.
    return max(metrics.horizontalAdvance(message()) for message in named) + CELL_PADDING + 12


_FIT: Final = TableFit(
    elastic={TRACK: 12, IN_FILE: 8, IN_PLEX: 8, AFTER: 8},
    compact={FIELD: _field_width},
    weights={TRACK: 2.2, IN_FILE: 1.3, IN_PLEX: 1.3, AFTER: 1.6},
)
_TICKS: Final = {
    None: Qt.CheckState.PartiallyChecked,
    True: Qt.CheckState.Checked,
    False: Qt.CheckState.Unchecked,
}
type _Index = QModelIndex | QPersistentModelIndex


class SyncRowsModel(QAbstractTableModel):
    """The rows a chip and the search let through, in the chosen order, and the ticked tracks."""

    ticks_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.review = SyncReview()
        self.chosen: set[int] = set()
        self.left: dict[int, str] = {}  # tracks whose tick Sync took off, with the reason
        self._shown: tuple[int, ...] = ()
        self._chip, self._words = ALL, ""
        self._sort: tuple[int, bool] = (-1, False)

    # What is listed -------------------------------------------------------------------------

    def set_review(self, review: SyncReview) -> None:
        """List another comparison, with every track that would change ticked, but not those of
        a split album: a merge has no Undo."""

        self.review = review
        self.chosen = set(review.starts)
        self.left = {}
        self._chip = ALL
        self._list()

    def set_filter(self, chip: str, words: str) -> None:
        words = words.strip().casefold()
        if (chip, words) != (self._chip, self._words):
            self._chip, self._words = chip, words
            self._list()

    @property
    def searching(self) -> bool:
        return self._words != ""

    def sort_by(self, column: int, descending: bool) -> None:
        self._sort = (column, descending)
        self._list()

    def _list(self) -> None:
        rows = self.review.rows
        shown = self.review.chips.get(self._chip, ())
        if self._words:
            shown = tuple(
                index
                for index in shown
                if self._words in rows[index].title.casefold()
                or self._words in rows[index].where.casefold()
            )
        column, descending = self._sort
        if column >= 0:
            shown = tuple(
                sorted(shown, key=lambda index: self._key(rows[index], column), reverse=descending)
            )
        self.beginResetModel()
        self._shown = shown
        self.endResetModel()

    def _key(self, row: SyncRow, column: int) -> tuple[Any, ...]:
        if column == TICK:
            return (self.ticked(row) is False, row.title.casefold())
        if column == TRACK:
            return (row.title.casefold(), row.where.casefold(), row.tracks)
        return (self._value(row, column).casefold(),)

    def row_at(self, index: _Index) -> SyncRow | None:
        return (
            self.review.rows[self._shown[index.row()]]
            if index.isValid() and index.row() < len(self._shown)
            else None
        )

    # Ticks ----------------------------------------------------------------------------------

    def ticked(self, row: SyncRow) -> bool | None:
        """Whether the row's tracks are chosen; None: some of them."""

        chosen = sum(track in self.chosen for track in row.tracks)
        return chosen == len(row.tracks) if chosen in {0, len(row.tracks)} else None

    def tick(self, row: SyncRow, chosen: bool) -> None:
        """Choose the row's tracks, or leave them out, with the ones that go with them."""

        if row.left_out or not self.review.changing.issuperset(row.tracks):
            return
        self.choose(self.review.together(row.tracks), chosen)

    def choose(self, tracks: Collection[int], chosen: bool) -> None:
        if chosen:
            self.chosen.update(tracks)
        else:
            self.chosen.difference_update(tracks)
        self._ticked()

    def leave_out(self, tracks: Collection[int], why: str) -> None:
        """Untick these tracks; their rows say why, until they are ticked again."""

        self.left.update(dict.fromkeys(tracks, why))
        self.choose(tracks, False)

    def why_left(self, row: SyncRow) -> str:
        """Why Sync took the row's tick off ("": it did not, or you ticked it again)."""

        if not self.left or self.ticked(row) is not False:
            return ""
        return next((self.left[track] for track in row.tracks if track in self.left), "")

    def tick_all(self, chosen: bool) -> None:
        self.chosen = set(self.review.changing) if chosen else set()
        self._ticked()

    def _ticked(self) -> None:
        if self._shown:
            self.dataChanged.emit(
                self.index(0, TICK),
                self.index(len(self._shown) - 1, TICK),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self.ticks_changed.emit()

    # The model's cells ----------------------------------------------------------------------

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._shown)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(_COLUMNS):
            return None
        column = _COLUMNS[section]
        if column is None:
            return (
                msg.PLEX_SYNC_CHOOSE_TRACKS() if role == Qt.ItemDataRole.AccessibleTextRole else ""
            )
        if section == AFTER and self._needs():
            column = msg.PLEX_SYNC_COLUMN_REASON
        return column() if role == Qt.ItemDataRole.DisplayRole else None

    def _needs(self) -> bool:
        return bool(self.review.rows) and self.review.rows[0].kind == "needs"

    def flags(self, index: _Index) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        row = self.row_at(index)
        if index.column() == TICK and row is not None and not (row.left_out or row.kind == "needs"):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    @staticmethod
    def _value(row: SyncRow, column: int) -> str:
        return {
            TRACK: row.title,
            FIELD: row.label,
            IN_FILE: row.file_value,
            IN_PLEX: row.plex_value,
            AFTER: row.left_out or row.result,
        }.get(column, "")

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        row = self.row_at(index)
        if row is None:
            return None
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._value(row, column)
        if role == Qt.ItemDataRole.CheckStateRole:
            if column != TICK or row.left_out or row.kind == "needs":
                return None
            return _TICKS[self.ticked(row)]
        if role == LEFT_OUT_ROLE:
            return bool(row.left_out) if column == TICK else None
        if role in {Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole}:
            if column == TICK:
                why = self.why_left(row)
                if role == Qt.ItemDataRole.AccessibleTextRole:
                    return f"{row.title}. {why}" if why else row.title
                return why or None
            if column == TRACK and row.where:
                return f"{row.title} · {row.where}"
            return self._value(row, column)
        if column == TRACK and role == WHERE_ROLE:
            return row.where
        if column == TRACK and role == SAME_ROLE:
            above = self.review.rows[self._shown[index.row() - 1]] if index.row() else None
            return above is not None and above.tracks == row.tracks and above.kind != "split"
        return None

    def setData(self, index: _Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        row = self.row_at(index)
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != TICK or row is None:
            return False
        self.tick(row, Qt.CheckState(value) == Qt.CheckState.Checked)
        return True


class _SyncDelegate(ChangeCellDelegate):
    """The track with its artist and album in one line, the value now struck through and the
    value after in bold."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: _Index) -> None:
        super().initStyleOption(option, index)
        column = index.column()
        model = index.model()
        row = model.row_at(index) if isinstance(model, SyncRowsModel) else None
        if row is None or row.left_out or row.kind == "needs":
            return
        if column == AFTER:
            option.font.setWeight(QFont.Weight.DemiBold)
        elif column == IN_PLEX and row.kind == "field":
            option.font.setStrikeOut(True)
            muted = QColor(option_tokens(option, option.widget).get("text2", "#808080"))
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText):
                option.palette.setColor(role, muted)

    def _paint_cell(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        if index.column() != TRACK:
            super()._paint_cell(painter, option, index)
            return
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        title, shown.text = shown.text, ""
        widget = shown.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, shown, painter, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, shown, widget) + 1
        area = shown.rect.adjusted(margin, 0, -margin, 0)
        if area.width() <= 0:
            return
        tokens = option_tokens(shown, widget)
        muted = QColor(tokens.get("text2", "#808080"))
        same = bool(index.data(SAME_ROLE))
        where = str(index.data(WHERE_ROLE) or "")
        captioned = same or where != ""
        caption = msg.PLEX_SYNC_SAME_TRACK() if same else where
        title_font = QFont(shown.font)
        if not same:
            title_font.setWeight(QFont.Weight.DemiBold)
        text = shown.palette.color(QPalette.ColorRole.Text)
        bold, plain = QFontMetrics(title_font), QFontMetrics(shown.font)
        title_width = bold.horizontalAdvance(title) + 1
        gap = 8
        if captioned:
            # The title keeps at least three fifths of the cell.
            wanted = plain.horizontalAdvance(caption) + 1
            title_width = min(title_width, max(area.width() - gap - wanted, area.width() * 3 // 5))
        title_width = min(title_width, area.width())
        align = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        elide = Qt.TextElideMode.ElideRight
        painter.save()
        try:
            painter.setFont(title_font)
            painter.setPen(muted if same else text)
            box = QRect(area.left(), area.top(), title_width, area.height())
            painter.drawText(box, align, bold.elidedText(title, elide, title_width))
            left = area.left() + title_width + gap
            if captioned and area.right() - left > 2 * plain.averageCharWidth():
                painter.setFont(shown.font)
                painter.setPen(muted)
                box = QRect(left, area.top(), area.right() - left, area.height())
                painter.drawText(box, align, plain.elidedText(caption, elide, box.width()))
        finally:
            painter.restore()


class SyncTable(QTableView):
    """The list itself; Space ticks the selected row from any column."""

    def __init__(
        self,
        locked: Callable[[], bool],
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("plexSyncReviewTable")
        self.setAccessibleName(msg.PLEX_SYNC_TABLE())
        self._locked = locked
        self.rows = SyncRowsModel(self)
        self.setModel(self.rows)
        self.setHorizontalHeader(SortableHeaderView(self))
        self.setItemDelegate(_SyncDelegate(self, locked))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        self.layout_state: PersistentTableBehavior | None = None
        if session_factory is not None:
            self.layout_state = PersistentTableBehavior(
                self,
                session_factory,
                table_id="plex-sync-review",
                column_ids=_COLUMN_IDS,
                default_widths=_WIDTHS,
                default_sort_column=-1,
                remember_order=True,
                server_sort=self.rows.sort_by,
                fit=_FIT,
            )
        else:
            fit_table(self, _FIT, default_widths=_WIDTHS)
            self.setColumnWidth(TICK, _WIDTHS[TICK])

    def show_review(self, review: SyncReview) -> None:
        """List a comparison, or what an update left: then only the track and the reason."""

        self.rows.set_review(review)
        needs = any(row.kind == "needs" for row in review.rows[:1])
        for column in (TICK, FIELD, IN_FILE, IN_PLEX):
            self.setColumnHidden(column, needs)
        if review.rows:
            self.selectRow(0)

    def selected(self) -> SyncRow | None:
        current = self.selectionModel().currentIndex()
        return self.rows.row_at(current)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        row = self.selected()
        if event.key() == Qt.Key.Key_Space and row is not None and not self._locked():
            self.rows.tick(row, self.rows.ticked(row) is not True)
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["AFTER", "FIELD", "IN_FILE", "IN_PLEX", "TICK", "TRACK", "SyncRowsModel", "SyncTable"]
