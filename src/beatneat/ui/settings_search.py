"""Search results can surface the matching sentence from a setting's informational.

0.8.60: a result's line names the row's group, section and sub-group (``LINE_ROLE``); the item's
own text stays "<group>  →  <setting>" for the result's tooltip and for scripts.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QListWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

SNIPPET_ROLE = Qt.ItemDataRole.UserRole + 1
LINE_ROLE = Qt.ItemDataRole.UserRole + 2
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def matching_sentence(query: str, sources: tuple[str, ...]) -> str:
    """Return the first sentence containing the phrase, or best covering its words."""

    terms = query.split()
    best = (0, "")
    for source in sources:
        for line in source.splitlines():
            for text in _SENTENCE_BREAK.split(line):
                sentence = " ".join(text.split())
                folded = sentence.casefold()
                if query in folded:
                    return sentence
                count = sum(term in folded for term in terms)
                if count > best[0]:
                    best = (count, sentence)
    return best[1]


class SettingsSearchResultDelegate(QStyledItemDelegate):
    """A result's line (``LINE_ROLE``: its setting, then its location) and
    the matching sentence under it."""

    def _draw_line(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        line = index.data(LINE_ROLE)
        if not isinstance(line, str) or not line:
            super().paint(painter, option, index)
            return
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        item.text = line
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, item, painter, widget)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        snippet = index.data(SNIPPET_ROLE)
        if not isinstance(snippet, str) or not snippet:
            self._draw_line(painter, option, index)
            return
        title = QStyleOptionViewItem(option)
        line_height = option.fontMetrics.height()
        title.rect.setHeight(line_height + 14)
        self._draw_line(painter, title, index)
        painter.save()
        detail = option.rect.adjusted(10, line_height + 15, -10, -2)
        painter.setFont(option.font)
        painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        if isinstance(option.widget, QListWidget) and option.widget.currentRow() == index.row():
            painter.drawText(detail, int(Qt.TextFlag.TextWordWrap), snippet)
        else:
            text = option.fontMetrics.elidedText(
                snippet, Qt.TextElideMode.ElideRight, detail.width()
            )
            painter.drawText(
                detail, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text
            )
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        snippet = index.data(SNIPPET_ROLE)
        if snippet:
            lines = option.fontMetrics.height()
            if isinstance(option.widget, QListWidget) and option.widget.currentRow() == index.row():
                rect = QRect(0, 0, max(100, option.widget.viewport().width() - 24), 10000)
                lines = option.fontMetrics.boundingRect(
                    rect, int(Qt.TextFlag.TextWordWrap), snippet
                ).height()
            hint.setHeight(max(hint.height(), option.fontMetrics.height() + lines + 22))
        return hint
