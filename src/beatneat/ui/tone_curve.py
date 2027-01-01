"""The picture of a tone curve (0.9.11): how much louder or quieter each pitch gets.

The curve is worked out with the formulas of the filters that the engine uses
(``audio/sound_filters.py``), so it shows what a song gets and no idealized shape.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Iterable
from typing import Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from beatneat.domain.sound_chain import ToneBand
from beatneat.messages import display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.widget_paint import widget_painter

_RATE: Final = 48_000
_LOWEST: Final = 20.0
_HIGHEST: Final = 20_000.0
# The pitches with a line and a number below the curve.
_LINES: Final = ((100, "100 Hz"), (1_000, "1 kHz"), (10_000, "10 kHz"))


def tone_gain_db(bands: Iterable[ToneBand], hz: float) -> float:
    """What these bends do to a tone of ``hz``."""

    return sum(_bend_db(band, hz) for band in bands)


def _bend_db(band: ToneBand, hz: float) -> float:
    turn = 2 * math.pi * band.hz / _RATE
    cos, alpha = math.cos(turn), math.sin(turn) / (2 * band.width)
    up = 10 ** (band.gain_db / 40)
    if band.shape == "peak":
        over = (1 + alpha * up, -2 * cos, 1 - alpha * up)
        under = (1 + alpha / up, -2 * cos, 1 - alpha / up)
    else:
        # A high shelf is a low one with the pitches turned round.
        side = 1 if band.shape == "low_shelf" else -1
        root, more, less = 2 * math.sqrt(up) * alpha, up + 1, (up - 1) * side
        over = (
            up * (more - less * cos + root),
            2 * up * side * ((up - 1) - side * more * cos),
            up * (more - less * cos - root),
        )
        under = (
            more + less * cos + root,
            -2 * side * ((up - 1) + side * more * cos),
            more + less * cos - root,
        )
    z = cmath.exp(-2j * math.pi * hz / _RATE)
    answer = (over[0] + over[1] * z + over[2] * z * z) / (
        under[0] + under[1] * z + under[2] * z * z
    )
    return 20 * math.log10(max(abs(answer), 1e-9))


class ToneCurve(QWidget):
    """The curve over the pitches, with 0 dB as its middle line."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toneCurve")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._bands: tuple[ToneBand, ...] = ()

    def show_bands(self, bands: tuple[ToneBand, ...]) -> None:
        self._bands = bands
        low, middle, high = (tone_gain_db(bands, hz) for hz in (60, 1_000, 10_000))
        words = labels.SOUND_TONE_CURVE(
            low=_signed(low), middle=_signed(middle), high=_signed(high)
        )
        self.setAccessibleName(words)
        self.setToolTip(words)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(200, 74 + self.fontMetrics().height())

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = painter.fontMetrics()
            plot = QRectF(self.rect()).adjusted(1, 1, -1, -metrics.height() - 3)
            painter.setPen(QPen(QColor(tokens["line"]), 1))
            painter.setBrush(QColor(tokens["surface"]))
            painter.drawRoundedRect(plot, 6, 6)
            points = [
                QPointF(plot.left() + plot.width() * at / 120, tone_gain_db(self._bands, _hz(at)))
                for at in range(121)
            ]
            # A gentle curve still shows: the picture is at least 6 dB high to either side.
            reach = max(6.0, *(abs(point.y()) + 1 for point in points))

            def level(gain: float) -> float:
                return plot.center().y() - gain / reach * plot.height() / 2

            for hz, name in _LINES:
                x = plot.left() + plot.width() * _share(hz)
                painter.setPen(QPen(QColor(tokens["line"]), 1))
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                painter.setPen(QColor(tokens["text2"]))
                left = min(x - metrics.horizontalAdvance(name) / 2, plot.right() - 4)
                painter.drawText(QPointF(left, plot.bottom() + 2 + metrics.ascent()), name)
            painter.setPen(QPen(QColor(tokens["line_strong"]), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot.left(), level(0)), QPointF(plot.right(), level(0)))
            curve = QPainterPath(QPointF(points[0].x(), level(points[0].y())))
            for point in points[1:]:
                curve.lineTo(point.x(), level(point.y()))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens["accent"]), 2))
            painter.setClipRect(plot)
            painter.drawPath(curve)


def _hz(at: int) -> float:
    return float(_LOWEST * (_HIGHEST / _LOWEST) ** (at / 120))


def _share(hz: float) -> float:
    return math.log(hz / _LOWEST) / math.log(_HIGHEST / _LOWEST)


def _signed(gain: float) -> str:
    shown = display_number(round(gain, 1) + 0.0, decimals=1)
    return f"+{shown}" if round(gain, 1) > 0 else shown


__all__ = ["ToneCurve", "tone_gain_db"]
