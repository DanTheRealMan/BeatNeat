"""How loud the measured songs are: a column of tracks for each loudness band (0.9.10).

The Audio leveling workbench shows it while it measures and beside its settings. The line is the
target, so a person sees which songs get louder and which get quieter. The same numbers are there
as a table.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.application.library_analytics import MetricResult, MetricRow, MetricSeries
from beatneat.ui import review_messages as labels
from beatneat.ui.charts import ChartTable, ChartView
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.widget_paint import widget_painter

# One band for each LUFS. The first and the last one also hold the songs beyond them.
LOWEST: Final = -24
LOUDEST: Final = -6
BANDS: Final = LOUDEST - LOWEST


def loudness_bands(levels: Iterable[float]) -> tuple[int, ...]:
    """How many songs each band holds."""

    counts = [0] * BANDS
    for level in levels:
        counts[min(BANDS - 1, max(0, int(level - LOWEST)))] += 1
    return tuple(counts)


def band_name(band: int) -> str:
    low, high = str(LOWEST + band), str(LOWEST + band + 1)
    if band == 0:
        return labels.TOOL_LEVEL_BAND_FIRST(high=high)
    if band == BANDS - 1:
        return labels.TOOL_LEVEL_BAND_LAST(low=low)
    return labels.TOOL_LEVEL_BAND(low=low, high=high)


def chart_label(band: int) -> str:
    return band_name(band) if band in (0, BANDS - 1) else str(LOWEST + band)


class _SpreadChart(ChartView):
    """The columns, with the target as a line across them."""

    def __init__(self) -> None:
        super().__init__(compact_height=True)
        self.target = LOWEST

    def _axis(self, maximum: float, unit: str) -> tuple[list[float], float]:
        # Tracks are whole: no line at half a track.
        ticks, width = super()._axis(max(4.0, maximum), unit)
        return [tick for tick in ticks if float(tick).is_integer()], width

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        marks = self.marks()
        if len(marks) != BANDS:
            return
        plot = marks[0].target.united(marks[-1].target)
        x = plot.left() + plot.width() * (self.target - LOWEST) / BANDS
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(tokens["text"]), 1.5, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, 2), QPointF(x, plot.bottom()))
            words = labels.TOOL_LEVEL_TARGET_LINE(number=str(self.target))
            metrics = painter.fontMetrics()
            left = x + 5
            if left + metrics.horizontalAdvance(words) > self.width():
                left = x - 5 - metrics.horizontalAdvance(words)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(QPointF(left, metrics.ascent() + 1), words)


class LoudnessSpread(QWidget):
    """The chart, its heading and the switch to the table."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("loudnessSpread")
        self.counts: tuple[int, ...] = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(8)
        title = QLabel(labels.TOOL_LEVEL_SPREAD())
        title.setObjectName("toolPageHeadline")
        row.addWidget(title)
        self.note = QLabel()
        self.note.setObjectName("toolPageNote")
        self.note.setWordWrap(True)
        row.addWidget(self.note, 1)
        self.table_button = QPushButton(labels.TOOL_LEVEL_TABLE())
        self.table_button.setObjectName("loudnessTableButton")
        self.table_button.setProperty("actionIcon", "none")
        self.table_button.setProperty("kind", "quiet")
        self.table_button.setCheckable(True)
        self.table_button.toggled.connect(self._show_table)
        row.addWidget(self.table_button)
        column.addLayout(row)
        self.chart = _SpreadChart()
        column.addWidget(self.chart)
        self.table = ChartTable()
        self.table.hide()
        column.addWidget(self.table)
        self.set_target(-18)

    def set_target(self, target: int) -> None:
        self.chart.target = target
        self.note.setText(labels.TOOL_LEVEL_SPREAD_NOTE(number=str(target)))
        self._show()

    def show_bands(self, counts: tuple[int, ...]) -> None:
        self.counts = counts
        self._show()

    def _show(self) -> None:
        if not any(self.counts):
            return
        self.chart.set_result(self._figure(tuple(chart_label(at) for at in range(BANDS))))
        if self.table_button.isChecked():
            self._fill_table()

    def _figure(self, names: tuple[str, ...]) -> MetricResult:
        return MetricResult(
            metric="tool_loudness",
            title=labels.TOOL_LEVEL_SPREAD(),
            form="columns",
            unit="tracks",
            source="library",
            filtered=False,
            series=(MetricSeries("tracks", labels.ANALYTICS_LABEL_TRACKS()),),
            rows=tuple(
                MetricRow(name, name, (float(count),), detail=band_name(at))
                for at, (name, count) in enumerate(zip(names, self.counts, strict=True))
            ),
            total=float(sum(self.counts)),
            subtitle=self.note.text(),
        )

    def _show_table(self, shown: bool) -> None:
        self.table_button.setText(labels.TOOL_LEVEL_CHART() if shown else labels.TOOL_LEVEL_TABLE())
        if shown:
            self._fill_table()
        self.table.setVisible(shown)
        self.chart.setVisible(not shown)

    def _fill_table(self) -> None:
        self.table.set_result(self._figure(tuple(band_name(at) for at in range(BANDS))))


__all__ = ["BANDS", "LoudnessSpread", "band_name", "loudness_bands"]
