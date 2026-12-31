"""A tool's results table: the key each row carries, its column widths and the change cell.

0.9.9: ``ROW_KEY_ROLE`` and the widths (``results_fit``) moved out of ``tool_run.py``.
``ChangeCellDelegate`` paints the results of a redesigned page: the change cell shows the value
now (struck through) and after (bold), a row that waits for a choice or is left out shows a badge
with its reason, and a row that is left out is dimmed. Nothing is a widget, so a page of results
costs what its text costs.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Final, Literal

from PySide6.QtCore import QEvent, QModelIndex, QPersistentModelIndex, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.design_system import StatePresentation, option_tokens, paint_state_badge
from beatneat.ui.table_fit import TableFit
from beatneat.ui.tool_model import Change, ToolRow

ROW_KEY_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 10
# 0.9.9: what the change cell paints (a ``Change`` or a ``CellNote``), and on the first cell of a
# row whether the row is left out.
CHANGE_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 11
LEFT_OUT_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 12
# The usual width of a tool's name and change columns, and of every other one.
_WIDE: Final = 220
_NARROW: Final = 110


def result_widths(columns: int, change_at: int, own: Sequence[int] = ()) -> tuple[int, ...]:
    """The usual width of each result column. The widths a tool gives itself (``own``, from its
    first column on) win; the names and what changes are twice as wide as the rest.

    ``change_at`` is the change column of a redesigned page. Without one (0) the first two
    columns are the names."""

    wide = {1, change_at or 2}
    return tuple(
        own[column - 1] if column <= len(own) else _WIDE if column in wide else _NARROW
        for column in range(1, columns)
    )


@lru_cache(maxsize=64)
def results_fit(widths: tuple[int, ...]) -> TableFit:
    """0.8.15: a tool's results fit the step's width (``ui/table_fit.py``): every column after the
    check box is at least six characters wide and shares the rest as its usual width says.

    0.9.9: every column's share is given, so a table that remembers its layout (every one in the
    app) and one that does not share alike."""

    return TableFit(
        elastic={column: 6 for column in range(1, 32)},
        weights={column: float(width) for column, width in enumerate(widths, 1)},
    )


_ARROW: Final = "→"
_GAP: Final = 6
_BADGES: Final = {
    "choice": StatePresentation("choice", "", "accent", "solid", "", ""),
    "left_out": StatePresentation("left_out", "", "neutral", "outline", "", ""),
}
_RIGHT: Final = StatePresentation("right", "", "ok", "solid", "\u2713", "")


@dataclass(frozen=True, slots=True)
class CellNote:
    """A change cell without a change: the row waits for a choice, or is left out, and why; or
    all is right (0.9.10: a green check mark with the tool's own words in ``why``)."""

    kind: Literal["choice", "left_out", "right"]
    why: str = ""

    def badge(self) -> str:
        if self.kind == "right":
            return self.why or labels.TOOL_ANSWERS_RIGHT()
        return (
            labels.TOOL_PAGE_NEEDS_CHOICE()
            if self.kind == "choice"
            else labels.TOOL_PAGE_LEFT_OUT()
        )

    def text(self) -> str:
        if not self.why or self.kind == "right":
            return self.badge()
        return labels.TOOL_PAGE_BADGE_WHY(badge=self.badge(), why=self.why)

    spoken = text


def change_item(content: Change | CellNote) -> QTableWidgetItem:
    """The change cell of one row. Its text sorts, copies and is spoken; the delegate paints.
    Hovering it gives the whole of a shortened change."""

    text = content.text()
    item = QTableWidgetItem(text)
    item.setData(CHANGE_ROLE, content)
    item.setData(Qt.ItemDataRole.AccessibleTextRole, content.spoken())
    item.setToolTip((content.whole if isinstance(content, Change) else "") or text)
    return item


def change_cell(row: ToolRow, text: str, why: str) -> QTableWidgetItem:
    """A row's change cell: that it is left out or waits for a choice (with the reason), else its
    ``change``, else the words the tool gave for the column."""

    if row.left_out:
        return change_item(CellNote("left_out", row.left_out))
    if row.needs_choice:
        return change_item(CellNote("choice", why))
    if row.change is not None:
        return change_item(row.change)
    item = QTableWidgetItem(text)
    item.setToolTip(text)
    return item


def mark_left_out(table: QTableWidget, row: int) -> None:
    """Dim a row that this Apply leaves out."""

    if (first := table.item(row, 0)) is not None:
        first.setData(LEFT_OUT_ROLE, True)


def badge_width(font: QFont, *badges: str) -> int:
    """The column width in which the widest of ``badges`` stays whole."""

    bold = QFont(font)
    bold.setWeight(QFont.Weight.DemiBold)
    # The pill's own room (``paint_state_badge``) and the cell's margins.
    return max(QFontMetrics(bold).horizontalAdvance(badge) for badge in badges) + 20 + 12


class ChangeCellDelegate(QStyledItemDelegate):
    """Paints a tool's results. ``locked`` keeps the ticks as they are while it answers True
    (while the change is planned or written)."""

    def __init__(
        self,
        view: QAbstractItemView,
        locked: Callable[[], bool] | None = None,
        single: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(view)
        self._locked = locked
        self._single = single

    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        super().initStyleOption(option, index)
        # The style frames only the text: beside a tick that has none, a second, empty box.
        # ``paint`` draws the frame round the whole cell instead.
        option.state &= ~QStyle.StateFlag.State_HasFocus
        if index.sibling(index.row(), 0).data(LEFT_OUT_ROLE):
            muted = QColor(option_tokens(option, option.widget).get("muted", "#808080"))
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText):
                option.palette.setColor(role, muted)

    def editorEvent(
        self,
        event: QEvent,
        model: object,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if self._locked is not None and self._locked():
            return False
        return bool(super().editorEvent(event, model, option, index))  # type: ignore[arg-type]

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        self._paint_cell(painter, option, index)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.save()
            painter.setPen(QColor(option_tokens(option, option.widget).get("focus", "#7C8CF8")))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()

    def _paint_cell(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if (
            index.column() == 0
            and self._single
            and self._single()
            and index.flags() & Qt.ItemFlag.ItemIsUserCheckable
        ):
            radio = QStyleOptionViewItem(option)
            self.initStyleOption(radio, index)
            style = option.widget.style() if option.widget else QApplication.style()
            rect = style.subElementRect(
                QStyle.SubElement.SE_ItemViewItemCheckIndicator, radio, option.widget
            )
            radio.features &= ~QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, radio, painter, option.widget)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink = option.palette.color(QPalette.ColorRole.Text)
            painter.setPen(ink)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.adjusted(1, 1, -1, -1))
            if radio.checkState == Qt.CheckState.Checked:
                painter.setBrush(ink)
                painter.drawEllipse(rect.adjusted(5, 5, -5, -5))
            painter.restore()
            return
        content = index.data(CHANGE_ROLE)
        if not isinstance(content, Change | CellNote):
            super().paint(painter, option, index)
            return
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        shown.text = ""
        widget = shown.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, shown, painter, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, shown, widget) + 1
        area = shown.rect.adjusted(margin, 0, -margin, 0)
        if area.width() <= 0:
            return
        tokens = option_tokens(shown, widget)
        painter.save()
        try:
            if isinstance(content, Change):
                self._paint_change(painter, area, shown.font, tokens, content)
            else:
                self._paint_note(painter, area, shown.font, tokens, content)
        finally:
            painter.restore()

    @staticmethod
    def _paint_change(
        painter: QPainter, area: QRect, font: QFont, tokens: dict[str, str], change: Change
    ) -> None:
        old_font, new_font = QFont(font), QFont(font)
        old_font.setStrikeOut(bool(change.now))
        new_font.setWeight(QFont.Weight.DemiBold)
        old, new = change.shown_now(), change.shown_after()
        plain, bold = QFontMetrics(old_font), QFontMetrics(new_font)
        arrow = plain.horizontalAdvance(_ARROW) + 2 * _GAP
        old_width, new_width = plain.horizontalAdvance(old) + 1, bold.horizontalAdvance(new) + 1
        room = max(0, area.width() - arrow)
        if old_width + new_width > room:
            # The value after the change keeps the larger part.
            new_width = min(new_width, max(room * 3 // 5, room - old_width))
            old_width = room - new_width
        align = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        elide = Qt.TextElideMode.ElideRight
        muted, text = QColor(tokens["text2"]), QColor(tokens["text"])
        x = area.left()
        for font_used, metrics, words, width, color in (
            (old_font, plain, old, old_width, muted),
            (font, plain, _ARROW, arrow, muted),
            (new_font, bold, new, new_width, text),
        ):
            painter.setFont(font_used)
            painter.setPen(color)
            box = QRect(x, area.top(), width, area.height())
            if words == _ARROW and width == arrow:
                painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), words)
            else:
                painter.drawText(box, align, metrics.elidedText(words, elide, width))
            x += width

    @staticmethod
    def _paint_note(
        painter: QPainter, area: QRect, font: QFont, tokens: dict[str, str], note: CellNote
    ) -> None:
        if note.kind == "right":
            paint_state_badge(
                painter, QRectF(area), replace(_RIGHT, word=note.badge()), tokens, font
            )
            return
        metrics = QFontMetrics(font)
        line = metrics.height()
        beside = area.width() - badge_width(font, note.badge())
        two = 2 * line + 10
        if note.why and metrics.horizontalAdvance(note.why) > beside and area.height() >= two:
            # A row tall enough for two lines: the reason has the second one to itself.
            top = area.top() + (area.height() - two) // 2
            badge, reason = QRect(area), QRect(area)
            badge.setTop(top)
            badge.setHeight(line + 8)
            reason.setTop(top + line + 9)
            reason.setHeight(line + 1)
        else:
            badge, reason = area, QRect()
        pill = paint_state_badge(
            painter, QRectF(badge), _BADGES[note.kind], tokens, font, word=note.badge()
        )
        left = int(pill.right()) + 8
        if note.why and (reason.isValid() or left < area.right()):
            painter.setFont(font)
            painter.setPen(QColor(tokens["text2"]))
            box = reason
            if not reason.isValid():
                box = QRect(left, area.top(), area.right() - left, area.height())
            words = metrics.elidedText(note.why, Qt.TextElideMode.ElideRight, box.width())
            painter.drawText(
                box, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), words
            )


__all__ = [
    "CHANGE_ROLE",
    "LEFT_OUT_ROLE",
    "ROW_KEY_ROLE",
    "CellNote",
    "ChangeCellDelegate",
    "change_item",
]
