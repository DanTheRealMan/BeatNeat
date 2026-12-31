"""Ranked bars: a name, a bar and a count per row (0.8.37; its own module in 0.8.65).

The Genre explorer's selection panel shows its top styles with them, and the Apply Changes
window's summary its ranked charts (``ui/apply_summary_view.RankedBars``). They live apart from
the Genre explorer so the Apply window, which nearly every page imports, does not import it.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import ceil

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.widget_paint import widget_painter


class StyleBars(QWidget):
    """The selection panel's short list: a name, a bar and a count per row (text in text colours,
    the bar in its family's colour)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresStyleBars")
        self._rows: list[tuple[str, int, QColor]] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_rows(self, rows: Sequence[tuple[str, int, QColor]]) -> None:
        self._rows = list(rows)
        self._fit_height()
        self.setAccessibleDescription(
            ", ".join(f"{name}: {count:,} tracks" for name, count, _colour in self._rows)
        )
        self.setVisible(bool(self._rows))
        self.update()

    def rows(self) -> list[tuple[str, int, QColor]]:
        return list(self._rows)

    def _fit_height(self) -> None:
        self.setFixedHeight(ceil(len(self._rows) * (QFontMetricsF(self.font()).height() + 12)))

    def changeEvent(self, event: QEvent) -> None:
        # 0.9.10: the style sets the font after the rows came, so the last row was cut in half.
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._fit_height()

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = QFontMetricsF(self.font())
            line = metrics.height()
            most = max((count for _name, count, _colour in self._rows), default=1) or 1
            for index, (name, count, colour) in enumerate(self._rows):
                top = index * (line + 12)
                value = f"{count:,}"
                value_width = metrics.horizontalAdvance(value)
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    QRectF(0, top, self.width() - value_width - 8, line),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    metrics.elidedText(
                        name, Qt.TextElideMode.ElideRight, self.width() - value_width - 8
                    ),
                )
                painter.setPen(QColor(tokens["text"]))
                painter.drawText(
                    QRectF(0, top, self.width(), line),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    value,
                )
                track = QRectF(0, top + line + 3, self.width(), 5)
                painter.fillRect(track, QColor(tokens["sunk"]))
                bar = QRectF(
                    track.left(), track.top(), track.width() * count / most, track.height()
                )
                path = QPainterPath()
                path.addRoundedRect(bar, 2, 2)
                painter.fillPath(path, colour)
