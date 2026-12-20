"""Render the Settings category rail with theme-aware icons and count annotations."""

from __future__ import annotations

from functools import cache

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem

from beatneat.ui.action_icons import _theme_tokens
from beatneat.ui.documentation_rendering import navigation_icon

_COUNT_ROLE = Qt.ItemDataRole.UserRole + 1
_PENDING_ROLE = Qt.ItemDataRole.UserRole + 2
_ATTENTION_ROLE = Qt.ItemDataRole.UserRole + 3


@cache
def category_icon(name: str, colour: str) -> QIcon:
    """Draw a bundled 24-grid line icon at a density-independent 16 pixels."""

    pixmap = navigation_icon(name).pixmap(QSize(16, 16), 2.0)
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(0, 0, 16, 16, QColor(colour))
    painter.end()
    return QIcon(pixmap)


class CategoryRailDelegate(QStyledItemDelegate):
    """Category labels stay left aligned while counts occupy a fixed right column."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        super().paint(painter, option, index)
        count = index.data(_COUNT_ROLE)
        if not isinstance(count, int):
            return
        painter.save()
        font = painter.font()
        font.setPointSizeF(max(9.0, font.pointSizeF() - 0.5))
        painter.setFont(font)
        tokens = _theme_tokens()
        right = option.rect.adjusted(0, 0, -10, 0)
        align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(tokens["text2"]))
        painter.drawText(right, align, f"{count:,}")
        pending = index.data(_PENDING_ROLE)
        if isinstance(pending, int) and pending:
            right.adjust(0, 0, -30, 0)
            painter.setPen(QColor(tokens["accent"]))
            painter.drawText(right, align, str(pending))
        if index.data(_ATTENTION_ROLE):
            right = right.adjusted(0, 0, -22, 0)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(tokens["danger"]))
            painter.drawText(right, align, "!")
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        size = super().sizeHint(option, index)
        compact_height = max(32, option.fontMetrics.height() + 12)
        return QSize(size.width(), compact_height)
