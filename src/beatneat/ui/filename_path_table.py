"""A relative path pair with the differing part emphasized, never interpreted as markup."""

from __future__ import annotations

from itertools import takewhile
from math import ceil

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize, Qt
from PySide6.QtGui import QFont, QPainter, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from beatneat.ui import review_messages as words


def changed_part(text: str, other: str) -> tuple[str, str, str]:
    """The matching ends cannot overlap, even when inserting a repeated letter."""

    def common(left: str, right: str) -> int:
        return sum(
            1 for _ in takewhile(lambda pair: pair[0] == pair[1], zip(left, right, strict=False))
        )

    start = common(text, other)
    end = len(text) - common(text[start:][::-1], other[start:][::-1])
    return text[:start], text[start:end], text[end:]


class _PathDelegate(QStyledItemDelegate):
    """Measure and paint with the same wrapping, even in a folder with no spaces."""

    def __init__(self, table: QTableWidget) -> None:
        super().__init__(table)
        self._table = table
        # At most two documents per sampled song. Measuring, painting and refitting
        # after a resize share the same literal text and formatting.
        self._cells: dict[tuple[int, int], tuple[str, int, QTextDocument]] = {}

    def _document(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QTextDocument:
        key = (index.row(), index.column())
        width = max(1, self._table.columnWidth(index.column()) - 18)
        font, palette = option.font.key(), option.palette.cacheKey()
        cached = self._cells.get(key)
        if cached is not None and cached[0] == font and cached[1] == palette:
            if cached[2].textWidth() != width:
                cached[2].setTextWidth(width)
            return cached[2]
        document = QTextDocument()
        document.setDefaultFont(option.font)
        document.setDocumentMargin(0)
        cursor = QTextCursor(document)
        style = QTextCharFormat()
        style.setForeground(option.palette.text())
        before, changed, after = index.data(Qt.ItemDataRole.UserRole)
        cursor.insertText(before, style)
        strong = QTextCharFormat(style)
        strong.setFontWeight(QFont.Weight.Bold)
        cursor.insertText(changed, strong)
        cursor.insertText(after, style)
        document.setTextWidth(width)
        self._cells[key] = font, palette, document
        return document

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        doc = self._document(option, index)
        return QSize(ceil(doc.idealWidth()) + 18, ceil(doc.size().height()) + 14)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        doc = self._document(option, index)
        painter.save()
        try:
            painter.setClipRect(option.rect)
            painter.translate(option.rect.left() + 8, option.rect.top() + 6)
            doc.drawContents(painter)
        finally:
            painter.restore()


def fill_paths(table: QTableWidget, pairs: tuple[tuple[str, str, str], ...]) -> None:
    headers = (words.NOW(), words.AFTER())
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(headers)
    table.setRowCount(len(pairs))
    for row, (before, after, tooltip) in enumerate(pairs):
        for col, (text, other) in enumerate(((before, after), (after, before))):
            item = QTableWidgetItem(text)
            parts = changed_part(text, other)
            item.setData(Qt.ItemDataRole.UserRole, parts)
            description = f"{headers[col]}: {text}"
            if parts[1]:
                description += f". Changed part: {parts[1]}"
            item.setData(Qt.ItemDataRole.AccessibleTextRole, description)
            item.setToolTip(tooltip)
            table.setItem(row, col, item)
    table.setItemDelegate(_PathDelegate(table))
