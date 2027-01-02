"""What stands on a row of the main menu beside its name (0.9.13).

``CountMark`` is a row's number: the exact number at the row's end in the wide menu, a badge on
the picture in the narrow one ("999+" above 999; the tip and the spoken text keep the exact
number). ``StateMark`` is the ring on Activity while a job runs, and in the narrow menu what the
box below the list says in words: something failed or needs you ("! 2"), or this window can only
read (a padlock). Color never stands alone, and nothing here moves by itself.
"""

from __future__ import annotations

import math
from typing import Final, Literal

from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QWidget

from beatneat.messages import display_number
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.menu_layout import MenuSizes
from beatneat.ui.menu_list import menu_font
from beatneat.ui.widget_paint import widget_painter

# The state a row can be in besides its number.
MenuState = Literal["", "failed", "attention", "read_only", "job"]
# The narrow form's badge shows whole numbers up to here.
BADGE_LIMIT: Final = 999
# The number's size against the menu's words, in the wide form and on a badge.
_NUMBER: Final = 0.9
_BADGE: Final = 0.8


def number_font(base: QFont, sizes: MenuSizes) -> QFont:
    return menu_font(base, _BADGE if sizes.narrow else _NUMBER, strong=True)


def draw_lock(painter: QPainter, rect: QRectF, colour: QColor) -> None:
    """A padlock that fills ``rect`` (drawn on a 24 x 24 grid)."""

    painter.save()
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 24, rect.height() / 24)
    painter.setPen(
        QPen(colour, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(5.5, 10.5, 13, 9.5), 2, 2)
    shackle = QPainterPath(QPointF(8.3, 10.5))
    shackle.lineTo(8.3, 8)
    shackle.arcTo(QRectF(8.3, 4.3, 7.4, 7.4), 180, -180)
    shackle.lineTo(15.7, 10.5)
    painter.drawPath(shackle)
    painter.restore()


def draw_exclamation(painter: QPainter, rect: QRectF, colour: QColor, weight: float) -> None:
    """An exclamation mark in ``rect`` (drawn on a 24 x 24 grid)."""

    painter.save()
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / 24, rect.height() / 24)
    painter.setPen(QPen(colour, weight, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QLineF(12, 5.5, 12, 13.5))
    painter.drawLine(QLineF(12, 18.2, 12, 18.3))
    painter.restore()


class CountMark(QLabel):
    """A row's number. Its text is what it shows."""

    def __init__(self, base: QFont, sizes: MenuSizes, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._sizes = sizes
        self._font = number_font(base, sizes)
        self._chosen = False

    def fit(self, base: QFont, sizes: MenuSizes) -> None:
        self._sizes = sizes
        self._font = number_font(base, sizes)
        self.updateGeometry()

    def set_chosen(self, chosen: bool) -> None:
        if chosen != self._chosen:
            self._chosen = chosen
            self.update()

    def sizeHint(self) -> QSize:
        sizes = self._sizes
        wide = QFontMetrics(self._font).horizontalAdvance(self.text())
        if not sizes.narrow:
            return QSize(wide, sizes.badge)
        around = 2 * (1 + round(4 * sizes.scale))
        return QSize(max(sizes.badge, wide + around), sizes.badge)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        colours = theme_tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self._sizes.narrow:
                _pill(painter, self, colours["surface"], colours["line_strong"])
            painter.setFont(self._font)
            chosen = self._chosen and not self._sizes.narrow
            painter.setPen(QColor(colours["accent_ink" if chosen else "text"]))
            side = (
                Qt.AlignmentFlag.AlignHCenter
                if self._sizes.narrow
                else (Qt.AlignmentFlag.AlignRight)
            )
            painter.drawText(
                self.rect(),
                int(side | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextDontClip),
                self.text(),
            )


class StateMark(QWidget):
    """The ring of a running job, and the narrow menu's sign on Home."""

    def __init__(self, base: QFont, sizes: MenuSizes, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("navStateMark")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._sizes = sizes
        self._font = number_font(base, sizes)
        self._chosen = False
        self.state: MenuState = ""
        self.count = 0
        # The share a job has done (0 to 1); None while its size is not known.
        self.share: float | None = None

    def fit(self, base: QFont, sizes: MenuSizes) -> None:
        self._sizes = sizes
        self._font = number_font(base, sizes)
        self.updateGeometry()

    def set_chosen(self, chosen: bool) -> None:
        if chosen != self._chosen:
            self._chosen = chosen
            self.update()

    def show_state(self, state: MenuState, count: int = 0, share: float | None = None) -> bool:
        """Follow the row's state; whether anything changed."""

        if (state, count, share) == (self.state, self.count, self.share):
            return False
        self.state, self.count, self.share = state, count, share
        self.update()
        return True

    @property
    def wanted(self) -> bool:
        """Home's state is said in words by the wide form's box, so only a job shows there."""

        return self.state == "job" or (bool(self.state) and self._sizes.narrow)

    def _words(self) -> str:
        return f"{BADGE_LIMIT}+" if self.count > BADGE_LIMIT else display_number(self.count)

    def sizeHint(self) -> QSize:
        sizes = self._sizes
        if self.state == "job":
            around = 2 if sizes.narrow else 0
            return QSize(sizes.ring + around, sizes.ring + around)
        if self.state == "read_only":
            return QSize(sizes.badge, sizes.badge)
        scale = sizes.scale
        wide = QFontMetrics(self._font).horizontalAdvance(self._words())
        return QSize(2 + round(20 * scale) + wide, sizes.badge)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        colours = theme_tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.state == "job":
                self._ring(painter, colours)
            elif self.state == "read_only":
                _pill(painter, self, colours["raised2"], colours["line_strong"])
                side = 10 * self._sizes.scale
                middle = QRectF(self.rect()).center()
                draw_lock(
                    painter,
                    QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side),
                    QColor(colours["text2"]),
                )
            elif self.state:
                self._sign(painter, colours)

    def _sign(self, painter: QPainter, colours: dict[str, str]) -> None:
        failed = self.state == "failed"
        _pill(painter, self, colours["danger" if failed else "danger_bg"], colours["danger"])
        ink = QColor(colours["surface" if failed else "danger"])
        scale = self._sizes.scale
        side = 12 * scale
        left = 1 + 2 * scale
        draw_exclamation(painter, QRectF(left, (self.height() - side) / 2, side, side), ink, 3.4)
        painter.setFont(self._font)
        painter.setPen(ink)
        left += side + 2 * scale
        painter.drawText(
            QRectF(left, 0, self.width() - left, self.height()),
            int(
                Qt.AlignmentFlag.AlignLeft
                | Qt.AlignmentFlag.AlignVCenter
                | Qt.TextFlag.TextDontClip
            ),
            self._words(),
        )

    def _ring(self, painter: QPainter, colours: dict[str, str]) -> None:
        narrow = self._sizes.narrow
        if narrow:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colours["surface"]))
            painter.drawEllipse(self.rect())
        side = float(self._sizes.ring)
        unit = side / 16
        middle = QRectF(self.rect()).center()
        reach = 5.6 * unit
        circle = QRectF(middle.x() - reach, middle.y() - reach, 2 * reach, 2 * reach)
        colour = QColor(colours["accent_ink" if self._chosen and not narrow else "accent"])
        pale = QColor(colour)
        pale.setAlphaF(0.28)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(pale, 2.4 * unit))
        painter.drawEllipse(circle)
        if self.share is None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawEllipse(middle, 2 * unit, 2 * unit)
        elif self.share > 0:
            painter.setPen(QPen(colour, 2.4 * unit, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(circle, 90 * 16, -math.ceil(min(1.0, self.share) * 360 * 16))


def _pill(painter: QPainter, widget: QWidget, fill: str, line: str) -> None:
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    painter.setPen(QPen(QColor(line), 1))
    painter.setBrush(QColor(fill))
    painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)


__all__ = [
    "BADGE_LIMIT",
    "CountMark",
    "MenuState",
    "StateMark",
    "draw_exclamation",
    "draw_lock",
    "number_font",
]
