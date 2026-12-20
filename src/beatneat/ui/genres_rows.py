"""Rows to choose from beside a Genre explorer chart: a name, why it is there and a figure.

The key wheel lists the keys that mix well with the selected one; the fingerprints list the artists
most like the selected one, each with a bar; the mood map lists the families of the selected box,
each with its swatch. A row is a button: a click, Space or Enter chooses it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QVBoxLayout, QWidget

from beatneat.ui import review_messages as msg
from beatneat.ui.genres_time_style import fill_patterned, theme_of, tokens_of
from beatneat.ui.widget_paint import widget_painter


@dataclass(frozen=True, slots=True)
class RowFacts:
    """One row: its name, the muted words after it, its figure and what a screen reader says.
    ``share`` (0 to 1) draws a bar under it; ``chosen`` is what choosing it selects. A row with
    nothing to select is muted and does nothing, but keeps its place for the keyboard.
    ``colour`` and ``pattern`` are a genre family's swatch before the name, and colour the bar;
    ``selected`` outlines the row whose choice is selected now."""

    name: str
    detail: str
    value: str
    spoken: str
    share: float | None = None
    chosen: Any = None
    colour: QColor | None = None
    pattern: str = ""
    selected: bool = False


class RowButton(QAbstractButton):
    """One row of a :class:`RowList`."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresRowButton")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._facts = RowFacts("", "", "", "")

    def set_facts(self, facts: RowFacts) -> None:
        self._facts = facts
        self.setAccessibleName(facts.spoken)
        self.setAccessibleDescription(msg.GCARDS_SELECTED() if facts.selected else "")
        self.setToolTip(facts.spoken)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if facts.chosen is not None
            else Qt.CursorShape.ArrowCursor
        )
        self.updateGeometry()
        self.update()

    @property
    def name(self) -> str:
        return self._facts.name

    @property
    def detail(self) -> str:
        return self._facts.detail

    @property
    def value(self) -> str:
        return self._facts.value

    def chosen(self) -> Any:
        return self._facts.chosen

    @property
    def selected(self) -> bool:
        return self._facts.selected

    def sizeHint(self) -> QSize:
        line = QFontMetricsF(self.font()).height()
        height = max(24.0, line + 8) + (6 if self._facts.share is not None else 0)
        return QSize(200, round(height))

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.sizeHint().height())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        facts = self._facts
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            whole = QRectF(self.rect())
            if facts.chosen is not None and (self.underMouse() or self.isDown()):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(tokens["raised"]))
                painter.drawRoundedRect(whole, 4, 4)
            bar = 6.0 if facts.share is not None else 0.0
            text = whole.adjusted(4, 0, -4, -bar)
            if facts.colour is not None:
                swatch = QPainterPath()
                swatch.addRoundedRect(QRectF(text.left(), text.center().y() - 6, 12, 12), 2, 2)
                fill_patterned(painter, swatch, facts.colour, facts.pattern, theme_of(self))
                text.setLeft(text.left() + 18)
            metrics = QFontMetricsF(self.font())
            middle = int(Qt.AlignmentFlag.AlignVCenter)
            value = metrics.horizontalAdvance(facts.value)
            painter.setPen(QColor(tokens["muted" if facts.chosen is None else "text"]))
            painter.drawText(text, int(Qt.AlignmentFlag.AlignRight) | middle, facts.value)
            room = text.width() - value - 10
            name = metrics.elidedText(facts.name, Qt.TextElideMode.ElideRight, room)
            painter.drawText(text, int(Qt.AlignmentFlag.AlignLeft) | middle, name)
            used = metrics.horizontalAdvance(name) + 8
            if facts.detail and room - used > 24:
                painter.setPen(QColor(tokens["muted"]))
                small = QFont(self.font())
                small.setPointSizeF(max(6.0, small.pointSizeF() * 0.9))
                painter.setFont(small)
                metrics = QFontMetricsF(small)
                painter.drawText(
                    QRectF(text.left() + used, text.top(), room - used, text.height()),
                    int(Qt.AlignmentFlag.AlignLeft) | middle,
                    metrics.elidedText(facts.detail, Qt.TextElideMode.ElideRight, room - used),
                )
            if facts.share is not None:
                track = QRectF(4, whole.bottom() - 6, whole.width() - 8, 4)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(tokens["sunk"]))
                painter.drawRoundedRect(track, 2, 2)
                track.setWidth(max(2.0, track.width() * min(1.0, max(0.0, facts.share))))
                painter.setBrush(facts.colour or QColor(tokens["chart_seq_3"]))
                painter.drawRoundedRect(track, 2, 2)
            if facts.selected:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(tokens["text"]), 1.5))
                painter.drawRoundedRect(whole.adjusted(1, 1, -1, -1), 4, 4)
            if self.hasFocus():
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(tokens["focus"]), 2))
                painter.drawRoundedRect(whole.adjusted(1, 1, -1, -1), 4, 4)


class RowList(QWidget):
    """Rows one under another. Their buttons stay when the rows change, so the keyboard keeps
    its place in the list."""

    def __init__(
        self, choose: Callable[[Any], None], name: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self._choose = choose
        self._buttons: list[RowButton] = []
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(2)

    def set_rows(self, rows: Sequence[RowFacts]) -> None:
        while len(self._buttons) < len(rows):
            button = RowButton(self)
            button.clicked.connect(lambda _checked=False, row=button: self._clicked(row))
            self._buttons.append(button)
            self._rows.addWidget(button)
        for button, facts in zip(self._buttons, rows, strict=False):
            button.set_facts(facts)
            button.show()
        for button in self._buttons[len(rows) :]:
            button.hide()
        self.setAccessibleName(self.text())

    def _clicked(self, row: RowButton) -> None:
        if row.chosen() is not None:
            self._choose(row.chosen())

    def text(self) -> str:
        """The rows as lines of words."""

        return "\n".join(
            button.accessibleName() for button in self._buttons if not button.isHidden()
        )


__all__ = ["RowButton", "RowFacts", "RowList"]
