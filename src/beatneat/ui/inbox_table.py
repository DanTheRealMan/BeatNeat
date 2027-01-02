"""The song lists of the Inbox: a cover, a title over a line about it, and what goes with it.

A table keeps the arrow keys and what a screen reader says; only its cells are drawn here. A row
is as tall as its words, and a long list scrolls inside its card.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.inbox_icons import picture
from beatneat.ui.inbox_look import Plain, breakable, scaled
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.window_text import BREAK_MARK

ABOUT: Final = int(Qt.ItemDataRole.UserRole) + 1
COVER: Final = ABOUT + 1  # a picture, or the name of the icon before a run
STYLE: Final = COVER + 1
SIDE: Final = 36
_WRAP: Final = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)


def _wrapped(font: QFont, text: str, width: int) -> int:
    room = QRect(0, 0, max(20, width), 1 << 16)
    return QFontMetrics(font).boundingRect(room, _WRAP, breakable(text)).height()


def _longest(font: QFont, text: str) -> int:
    parts = breakable(text).replace(BREAK_MARK, " ").split()
    metrics = QFontMetrics(font)
    return max((metrics.horizontalAdvance(part) for part in parts), default=0)


def _fonts(widget: QWidget | None, style: str) -> tuple[QFont, QFont]:
    """The font of a cell and the smaller one of the line below it."""

    font = QFont(widget.font()) if widget is not None else QFont()
    small = QFont(font)
    small.setPointSizeF(font.pointSizeF() * 0.9 if font.pointSizeF() > 0 else 9)
    if style in {"song", "strong", "run"}:
        font.setWeight(QFont.Weight.DemiBold)
    if style == "mono":
        from beatneat.ui.theme import MONO_FAMILIES

        small.setFamilies(list(MONO_FAMILIES))
        return small, small
    return font, small


def draw_cover(painter: QPainter, place: QRect, cover: object, tokens: Any, ratio: float) -> None:
    """The cover with round corners; a dashed frame with a note where there is none."""

    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if isinstance(cover, QImage) and not cover.isNull():
        round_ = QPainterPath()
        round_.addRoundedRect(QRectF(place), 4, 4)
        painter.save()
        painter.setClipPath(round_)
        painter.drawImage(place, cover)
        painter.restore()
        return
    painter.setPen(QPen(QColor(tokens["line_strong"]), 1, Qt.PenStyle.DashLine))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(place).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
    size = round(place.width() * 0.62)
    left = place.left() + (place.width() - size) // 2
    top = place.top() + (place.height() - size) // 2
    painter.drawPixmap(left, top, picture("note", size, tokens["text2"], ratio))


class _Cells(QStyledItemDelegate):
    """Draws a cell by its style: "song" (cover, title, line), "run", "strong", "mono", "soft",
    "end" or ""."""

    def __init__(self, table: SongTable) -> None:
        super().__init__(table)
        self._table = table

    def _left(self, style: str) -> int:
        return self._table.pad + {"song": SIDE + 10, "run": 32}.get(style, 0)

    def _room(self, style: str, width: int) -> int:
        """The words' part of a cell; what stands at the end goes to the table's own edge."""

        return width - self._left(style) - (self._table.pad if style == "end" else 8)

    def height(self, index: QModelIndex | QPersistentModelIndex, width: int) -> int:
        style = str(index.data(STYLE) or "")
        font, small = _fonts(self._table, style)
        room = self._room(style, width)
        text = _wrapped(font, str(index.data() or ""), room)
        if about := index.data(ABOUT):
            text += _wrapped(small, str(about), room) + 1
        return max(text, SIDE if style == "song" else 0) + (22 if style == "run" else 10)

    def least(self, index: QModelIndex | QPersistentModelIndex) -> int:
        """The width of the longest word of a cell, which cannot go on in the next line."""

        style = str(index.data(STYLE) or "")
        stands_out = style or ("strong" if index.row() == self._table.marked else "")
        font, small = _fonts(self._table, stands_out)
        words = _longest(font, str(index.data() or ""))
        return self._left(style) + max(words, _longest(small, str(index.data(ABOUT) or ""))) + 8

    def sizeHint(
        self, _option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        width = self._table.columnWidth(index.column())
        return QSize(self.least(index), self.height(index, width))

    def updateEditorGeometry(
        self,
        editor: QWidget,
        option: QStyleOptionViewItem,
        _index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        """A badge or a button has its whole cell, without the margins of a cell's text."""

        editor.setGeometry(option.rect)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        table = self._table
        tokens = tokens_of(table)
        place = QRect(option.rect)
        painter.save()
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        marked = index.row() == table.marked
        if chosen or marked:
            painter.fillRect(place, QColor(tokens["accent_bg"]))
        if table.lines and index.row() != table.top_row():
            painter.setPen(QColor(tokens["line"]))
            painter.drawLine(place.topLeft(), place.topRight())
        style = str(index.data(STYLE) or "")
        if style == "song":
            side = QRect(
                place.left() + table.pad, place.top() + (place.height() - SIDE) // 2, SIDE, SIDE
            )
            draw_cover(painter, side, index.data(COVER), tokens, table.devicePixelRatioF())
        elif style == "run":
            mark = picture(str(index.data(COVER)), 18, tokens["text"], table.devicePixelRatioF())
            painter.drawPixmap(place.left() + table.pad, place.center().y() - 8, mark)
        stands_out = marked and not style and index.column() == table.main
        font, small = _fonts(table, "strong" if stands_out else style)
        text, about = breakable(str(index.data() or "")), breakable(str(index.data(ABOUT) or ""))
        left = place.left() + self._left(style)
        room = self._room(style, place.width())
        first = _wrapped(font, text, room)
        both = first + (_wrapped(small, about, room) + 1 if about else 0)
        top = place.top() + (place.height() - both) // 2
        painter.setFont(font)
        painter.setPen(QColor(tokens["text2" if style in {"end", "soft"} else "text"]))
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignRight)
        flags = flags if style == "end" else _WRAP
        painter.drawText(QRect(left, top, room, first), flags, text)
        if about:
            painter.setFont(small)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(QRect(left, top + first + 1, room, both - first), _WRAP, about)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(place).adjusted(2, 2, -2, -2), 4, 4)
        painter.restore()


class SongTable(QTableWidget):
    """Songs in rows. ``shares``: the columns' parts of the width; 0: as wide as its buttons,
    a negative number: that many pixels at the text size "Medium".
    ``rows``: how many rows stand on the page before the list scrolls."""

    def __init__(
        self,
        title: str,
        headers: Sequence[str],
        shares: Sequence[float],
        *,
        head: bool = True,
        lines: bool = True,
        rows: int = 8,
        pad: int = 10,
    ) -> None:
        super().__init__(0, len(headers))
        self.shares, self.lines, self.pad, self._rows = tuple(shares), lines, pad, rows
        self.marked = -1
        self.main = max(range(len(self.shares)), key=lambda column: self.shares[column])
        self.setProperty("inboxList", True)
        self.setAccessibleName(title)
        self.setHorizontalHeaderLabels(list(headers))
        self.horizontalHeader().setVisible(head)
        self._widths: dict[int, int] = {}
        self._fitting = False
        header = self.horizontalHeader()
        explain_cut_titles(header)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionsClickable(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSortIndicatorShown(True)
        self.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.horizontalHeader().setMinimumSectionSize(20)
        self.horizontalHeader().setHighlightSections(False)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(20)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.setShowGrid(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setTabKeyNavigation(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setAutoFillBackground(False)
        self._cells = _Cells(self)
        self.setItemDelegate(self._cells)
        header.sectionResized.connect(self._resized)
        header.sortIndicatorChanged.connect(self._order)

    def _resized(self, column: int, _old: int, width: int) -> None:
        if not self._fitting and width > 0:
            self._widths[column] = width
            self.fit()

    def _order(self, column: int, order: Qt.SortOrder) -> None:
        # Only the visual order changes. Buttons, keyboard activation and Undo still
        # address the same logical row in the original page of results.
        rows = self.verticalHeader()
        indices = list(range(self.rowCount()))
        if column >= 0:

            def key(row: int) -> str:
                item = self.item(row, column)
                return "" if item is None else item.text().casefold()

            indices.sort(key=key, reverse=order == Qt.SortOrder.DescendingOrder)
        for position, row in enumerate(indices):
            current = rows.visualIndex(row)
            if position != current:
                rows.moveSection(current, position)

    def add(self, cells: Sequence[tuple[str, str, str]], cover: object = None) -> int:
        """A row of (text, the line below it, style)."""

        row = self.rowCount()
        if not row and self.horizontalHeader().sortIndicatorSection() >= 0:
            self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.insertRow(row)
        for column, (text, about, style) in enumerate(cells):
            item = QTableWidgetItem(text)
            words = ", ".join(part for part in (text, about) if part)
            item.setToolTip(words)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, words)
            item.setData(ABOUT, about)
            item.setData(STYLE, style)
            if style in {"song", "run"} and cover is not None:
                item.setData(COVER, cover)
            self.setItem(row, column, item)
        return row

    def keep(self, row: int, column: int, role: int, value: object) -> None:
        """Keep ``value`` with a cell."""

        if (item := self.item(row, column)) is not None:
            item.setData(role, value)

    def kept(self, row: int, column: int, role: int) -> Any:
        item = self.item(row, column)
        return None if item is None else item.data(role)

    def set_button(self, row: int, column: int, button: QPushButton) -> None:
        """A button at the right end of the row."""

        self.set_widget(row, column, button, right=True)

    def set_widget(
        self, row: int, column: int, widget: QWidget | None, *, right: bool = False
    ) -> None:
        """A badge or a button in the middle of the row's height."""

        box = QHBoxLayout()
        box.setContentsMargins(8 if right else self.pad, 2, self.pad, 2)
        if widget is not None:
            side = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
            box.addWidget(widget, 0, side | Qt.AlignmentFlag.AlignVCenter)
        self.setCellWidget(row, column, Plain(box))

    def _widget(self, row: int, column: int) -> QWidget | None:
        return self.cellWidget(row, column)

    def _button(self, row: int, column: int) -> QPushButton | None:
        frame = self._widget(row, column) if 0 <= row < self.rowCount() else None
        return frame.findChild(QPushButton) if frame is not None else None

    def _least(self, column: int) -> int:
        """The width of the widest button, badge or word of a column."""

        head = self.horizontalHeader()
        wide = 0 if head.isHidden() else head.sectionSizeHint(column)
        model = self.model()
        for row in range(self.rowCount()):
            widget = self._widget(row, column)
            if widget is None:
                wide = max(wide, self._cells.least(model.index(row, column)))
            else:
                wide = max(wide, _room(widget).width())
        return wide

    def top_row(self) -> int:
        """The first row that is not hidden: without a header it has no line above it."""

        if not self.horizontalHeader().isHidden():
            return -1
        shown = (row for row in range(self.rowCount()) if not self.isRowHidden(row))
        return next(shown, 0)

    def focus_row(self) -> int:
        """The row whose button has the keys, or -1."""

        column = self.columnCount() - 1
        for row in range(self.rowCount()):
            button = self._button(row, column)
            if button is not None and button.hasFocus():
                return row
        return -1

    def focus_button(self, row: int, column: int) -> None:
        button = self._button(row, column)
        if button is not None:
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def fit(self) -> None:
        """Share the width out, make every row as tall as its words, and show what fits."""

        if self._fitting:
            return
        self._fitting = True
        try:
            self._fit_rows()
        finally:
            self._fitting = False

    def _fit_rows(self) -> None:
        width = self.viewport().width()
        least = [self._least(column) for column in range(len(self.shares))]
        fixed = {
            column: scaled(self, -round(share)) if share < 0 else least[column]
            for column, share in enumerate(self.shares)
            if share <= 0
        }
        # A part of the width that is too narrow for its badges is as wide as they are.
        fixed.update(self._widths)
        parts = {column: share for column, share in enumerate(self.shares) if column not in fixed}
        # A wide badge can take space from a heading we have already measured.
        # Redistribute until every remaining column fits at its weighted share.
        while parts:
            room = max(0, width - sum(fixed.values()))
            total = sum(parts.values())
            tight = [i for i, share in parts.items() if room * share < least[i] * total]
            if not tight:
                break
            for i in tight:
                fixed[i] = least[i]
                del parts[i]
        rest = max(0, width - sum(fixed.values()))
        total = sum(parts.values()) or 1
        left = width
        for column, share in enumerate(self.shares):
            wide = fixed.get(column, int(rest * share / total))
            if column == len(self.shares) - 1 and column not in self._widths:
                wide = max(wide, left)
            left -= wide
            self.setColumnWidth(column, wide)
        model = self.model()
        for row in range(self.rowCount()):
            tall = 34
            for column in range(self.columnCount()):
                widget = self._widget(row, column)
                if widget is not None:
                    tall = max(tall, _room(widget).height())
                else:
                    index = model.index(row, column)
                    tall = max(tall, self._cells.height(index, self.columnWidth(column)))
            if self.rowHeight(row) != tall:
                self.setRowHeight(row, tall)
        self.updateGeometry()

    def _tall(self) -> int:
        head = self.horizontalHeader()
        top = head.sizeHint().height() if not head.isHidden() else 0
        if self.horizontalHeader().length() > self.viewport().width():
            top += self.horizontalScrollBar().sizeHint().height()
        return top + sum(self.rowHeight(row) for row in range(min(self._rows, self.rowCount())))

    def sizeHint(self) -> QSize:
        return QSize(320, self._tall() + 2 * self.frameWidth())

    def minimumSizeHint(self) -> QSize:
        return QSize(200, self.sizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit()

    def event(self, event: QEvent) -> bool:
        result = super().event(event)
        # The last one: a button of a row has got its style or other words.
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        }:
            self.fit()
        return result


def _room(cell: QWidget) -> QSize:
    """What the button or badge of a cell needs. It is measured itself: to make the cell's layout
    forget its old size would ask the table to fit once more, and that without an end."""

    children = Qt.FindChildOption.FindDirectChildrenOnly
    size = QSize(0, 0)
    for widget in cell.findChildren(QWidget, options=children):
        widget.ensurePolished()
        size = size.expandedTo(widget.sizeHint())
    layout = cell.layout()
    edges = cell.contentsMargins() if layout is None else layout.contentsMargins()
    return size.grownBy(edges)


__all__ = ["ABOUT", "COVER", "SIDE", "STYLE", "SongTable", "draw_cover"]
