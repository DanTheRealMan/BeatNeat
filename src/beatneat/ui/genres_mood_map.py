"""The Genre explorer's continuous mood map and its mouse and keyboard box."""

from __future__ import annotations

import html
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QToolTip, QWidget

from beatneat.application.genre_history.mood_map import (
    COLUMNS,
    ROWS,
    MoodFamilyCentre,
    MoodMapFigure,
    MoodMapSelection,
)
from beatneat.domain.mood_map import MoodBox
from beatneat.ui.genres_extras import FactGridChart, FactGridFigure, heat
from beatneat.ui.genres_time_charts import Pick, TableModel, Target
from beatneat.ui.genres_time_data import colour_order, mark_drill
from beatneat.ui.genres_time_style import fill_patterned, theme_of, tokens_of
from beatneat.ui.toast import announce


def selection_pick(selection: MoodMapSelection) -> Pick:
    box = selection.box
    title = f"{box.tempo_words()}, {box.mood_words()}"
    summary = f"{selection.artists:,} " + ("artist" if selection.artists == 1 else "artists")
    if selection.middle_years:
        start, end = selection.middle_years
        summary += (
            f" · middle years {start} to {end}" if start != end else f" · middle year {start}"
        )
    if selection.families:
        summary += " · " + ", ".join(
            f"{label} {share:.0%}" for _, label, share in selection.families[:4]
        )
    if selection.moods:
        mood = ", ".join(f"{label} {count:,}" for label, count in selection.moods[:4])
        summary += f" · Most frequent moods {mood}"
    return Pick(
        ("mood_box", box.encoded()),
        title,
        selection.tracks,
        mark_drill(selection.mark, title),
        marks=(selection.mark,),
        detail=summary,
    )


class MoodTempoChart(FactGridChart):
    """A continuous colour-density map, with the existing banded grid as a mode."""

    box_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.map_figure: MoodMapFigure | None = None
        self._family_order: tuple[str, ...] = ()
        self._plot = QRectF()
        self._centre_labels: list[QRectF] = []
        self._brush_start: QPointF | None = None
        self._brush_end: QPointF | None = None
        self._keyboard_start: tuple[int, int] | None = None
        self._cursor_cell = (0, 0)
        self._on_dot = False
        self._counts: dict[tuple[int, int], int] = {}
        self.setAccessibleName("Mood and tempo")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_figure(self, figure: FactGridFigure | MoodMapFigure | None) -> None:
        self._brush_start = self._brush_end = None
        self._keyboard_start = None
        if not isinstance(figure, MoodMapFigure):
            self.map_figure = None
            super().set_figure(figure)
            return
        self.map_figure = figure
        self._family_order = colour_order(figure._families)
        self._figure = None
        self._on_dot = False
        self._counts = {(item.column, item.row): item.tracks for item in figure.cells}
        self._figure_changed()

    def has_figure(self) -> bool:
        figure = self.map_figure
        return super().has_figure() if figure is None else bool(figure.tracks)

    def empty_text(self) -> str:
        if self.map_figure is None:
            return super().empty_text()
        return "No tracks here have both tempo and a numeric mood reading."

    def preferred_height(self) -> int:
        if self.map_figure is None:
            return super().preferred_height()
        return self._filled(304, 0.73)

    def _position(self, extent: MoodBox, bpm: float, value: float) -> QPointF:
        def fraction(value: float, low: float, high: float, count: int) -> float:
            if value < low:
                return 0.0
            if value >= high:
                return 1.0
            return (1 + (count - 2) * (value - low) / (high - low)) / count

        x = fraction(bpm, extent.bpm_min, extent.bpm_max, COLUMNS)
        y = fraction(value, extent.mood_min, extent.mood_max, ROWS)
        return QPointF(
            self._plot.left() + x * self._plot.width(),
            self._plot.bottom() - y * self._plot.height(),
        )

    @staticmethod
    def _centre_pick(centre: MoodFamilyCentre) -> Pick:
        return Pick(
            ("mood_centre", centre.family),
            centre.label,
            centre.tracks,
            mark_drill(centre.mark, centre.label),
            marks=(centre.mark,),
        )

    def _relayout(self) -> None:
        figure = self.map_figure
        self._centre_labels.clear()
        if figure is None:
            super()._relayout()
            return
        line = self._metrics().height()
        self._plot = QRectF(
            line * 4.2,
            line * 0.6,
            max(1.0, self.width() - line * 4.8),
            max(1.0, self.height() - line * 3.6),
        )
        self._targets = []
        for index, centre in enumerate(figure.centres):
            point = self._position(figure.extent, centre.bpm, centre.value)
            self._targets.append(
                Target(
                    self._centre_pick(centre),
                    QRectF(point.x() - 12, point.y() - 12, 24, 24),
                    row=0,
                    column=index,
                    centre=point,
                )
            )

        self._layout_centre_labels(figure)

    def _layout_centre_labels(self, figure: MoodMapFigure) -> None:
        order = sorted(range(len(self._targets)), key=lambda index: self._targets[index].centre.y())
        if not order:
            return
        plot = self._plot
        metrics = QFontMetricsF(self._small_font())
        line = min(metrics.height() + 4, plot.height() / len(order))
        labels = [QRectF() for _ in order]
        next_top = plot.top()
        # Each label gets a line near its dot, with enough room for the labels below it.
        for rank, index in enumerate(order):
            point = self._targets[index].centre
            width = min(metrics.horizontalAdvance(figure.centres[index].label) + 8, plot.width())
            right = point.x() + 10
            left = (
                right if right + width <= plot.right() else max(plot.left(), point.x() - width - 10)
            )
            last_top = plot.bottom() - (len(order) - rank) * line
            top = min(last_top, max(next_top, point.y() - line / 2))
            labels[index] = QRectF(left, top, width, line)
            next_top = top + line
        self._centre_labels = labels

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self.map_figure
        if figure is None:
            super()._paint(painter, tokens)
            return
        painter.fillRect(self._plot, QColor(tokens["surface"]))
        plot = self._plot
        dx, dy = plot.width() / COLUMNS, plot.height() / ROWS
        biggest = max((cell.tracks for cell in figure.cells), default=1)
        for cell in figure.cells:
            painter.fillRect(
                QRectF(plot.left() + cell.column * dx, plot.bottom() - (cell.row + 1) * dy, dx, dy),
                heat(tokens, math.sqrt(cell.tracks / biggest)),
            )
        self._paint_axes(painter, tokens, figure)
        colours = self.colours(self._family_order)
        for centre, target, label in zip(
            figure.centres, self._targets, self._centre_labels, strict=True
        ):
            anchor = label.topLeft() if target.centre.x() < label.left() else label.topRight()
            anchor.setY(label.center().y())
            painter.setPen(QPen(colours.family(centre.family), 1.4))
            painter.drawLine(target.centre, anchor)
        for centre, target in zip(figure.centres, self._targets, strict=True):
            p = target.centre
            dot = QPainterPath()
            dot.addEllipse(p, 7, 7)
            fill_patterned(
                painter,
                dot,
                colours.family(centre.family),
                colours.pattern(centre.family),
                theme_of(self),
                dpr=self.devicePixelRatioF(),
            )
            chosen = target.pick is not None and target.pick.key in self.selected_keys()
            painter.setPen(QPen(QColor(tokens["text"]), 2.5 if chosen else 1.2))
            painter.drawPath(dot)
        painter.setFont(self._small_font())
        backing = QColor(tokens["surface"])
        backing.setAlpha(232)
        painter.setPen(QColor(tokens["text"]))
        for centre, label in zip(figure.centres, self._centre_labels, strict=True):
            painter.fillRect(label.adjusted(0, 1, 0, -1), backing)
            painter.drawText(
                label.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, centre.label
            )
        painter.setFont(self.font())
        if figure.selection and (
            not figure.selection.tracks
            or ("mood_box", figure.selection.box.encoded()) in self.selected_keys()
        ):
            box = figure.selection.box
            self._outline(
                painter,
                tokens,
                self._position(figure.extent, box.bpm_min, box.mood_min),
                self._position(figure.extent, box.bpm_max, box.mood_max),
            )
        if self._brush_start is not None and self._brush_end is not None:
            first, last = self._cell_box(
                self._cell_of(self._brush_start), self._cell_of(self._brush_end)
            )
            self._outline(painter, tokens, first, last)
        if self.hasFocus() and self._keyboard_start is not None:
            first, last = self._cell_box(self._keyboard_start, self._cursor_cell)
            self._outline(painter, tokens, first, last)

    def _focus_rect(self, target: Target) -> QRectF:
        if self.map_figure is None or self._on_dot:
            return super()._focus_rect(target)
        return QRectF(*self._cell_box(self._cursor_cell, self._cursor_cell)).normalized()

    def _cell_words(self, cell: tuple[int, int]) -> str:
        if self.map_figure is None:
            return ""
        box = self.map_figure.extent.cells(cell, cell)
        n = self._counts.get(cell, 0)
        return f"{box.tempo_words()}, {box.mood_words()}, {n:,} " + (
            "track" if n == 1 else "tracks"
        )

    def _location(self) -> str:
        if self._on_dot and self.map_figure and self._focus < len(self.map_figure.centres):
            centre = self.map_figure.centres[self._focus]
            return f"{centre.label}, {centre.bpm:.1f} BPM, {centre.tracks:,} tracks"
        return self._cell_words(self._cursor_cell)

    def _show_focus_tip(self) -> None:
        if self.map_figure is None or self._on_dot:
            super()._show_focus_tip()
        elif self.isVisible() and self.map_figure.tracks:
            where = self._cell_point(self._cursor_cell)
            QToolTip.showText(self.mapToGlobal(where.toPoint()), self._location(), self)

    def _paint_axes(self, painter: QPainter, tokens: dict[str, str], figure: MoodMapFigure) -> None:
        plot, extent = self._plot, figure.extent
        line = self._metrics().height()
        painter.setFont(self._small_font())
        painter.setPen(QPen(QColor(tokens["muted"]), 1))
        painter.drawRect(plot)
        for percent in (0, 0.25, 0.5, 0.75, 1):
            x = plot.left() + plot.width() * (1 + (COLUMNS - 2) * percent) / COLUMNS
            bpm = extent.bpm_min + percent * (extent.bpm_max - extent.bpm_min)
            painter.drawText(
                QRectF(
                    x - (100 if percent == 1 else 16 if not percent else 58),
                    plot.bottom() + 3,
                    116,
                    line + 2,
                ),
                Qt.AlignmentFlag.AlignRight
                if percent == 1
                else Qt.AlignmentFlag.AlignLeft
                if not percent
                else Qt.AlignmentFlag.AlignHCenter,
                f"{bpm:.0f} and more"
                if percent == 1
                else f"Below {bpm:.0f}"
                if not percent
                else f"{bpm:.0f}",
            )
        painter.drawText(
            QRectF(plot.left(), plot.bottom() + line + 6, plot.width(), line + 2),
            Qt.AlignmentFlag.AlignHCenter,
            "Tempo · BPM",
        )
        high, low = ("Bright", "Dark") if figure.axis == "brightness" else ("Intense", "Calm")
        painter.drawText(
            QRectF(0, plot.top(), plot.left() - 7, line + 3), Qt.AlignmentFlag.AlignRight, high
        )
        painter.drawText(
            QRectF(0, plot.bottom() - line, plot.left() - 7, line + 3),
            Qt.AlignmentFlag.AlignRight,
            low,
        )

    def _outline(
        self, painter: QPainter, tokens: dict[str, str], first: QPointF, last: QPointF
    ) -> None:
        rect = QRectF(first, last).normalized().intersected(self._plot)
        painter.setPen(QPen(QColor(tokens["text"]), 2, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)

    def _cell_point(self, cell: tuple[int, int], *, far: bool = False) -> QPointF:
        x, y = cell
        edge = int(far)
        return QPointF(
            self._plot.left() + (x + edge) * self._plot.width() / COLUMNS,
            self._plot.bottom() - (y + edge) * self._plot.height() / ROWS,
        )

    def _cell_of(self, position: QPointF) -> tuple[int, int]:
        plot = self._plot
        column = int((position.x() - plot.left()) / plot.width() * COLUMNS)
        row = int((plot.bottom() - position.y()) / plot.height() * ROWS)
        return min(COLUMNS - 1, max(0, column)), min(ROWS - 1, max(0, row))

    def _cell_box(self, first: tuple[int, int], last: tuple[int, int]) -> tuple[QPointF, QPointF]:
        x, y = first
        a, b = last
        return (
            self._cell_point((min(x, a), min(y, b))),
            self._cell_point((max(x, a), max(y, b)), far=True),
        )

    def _send(self, first: tuple[int, int], last: tuple[int, int]) -> None:
        figure = self.map_figure
        if figure is None:
            return
        self.box_requested.emit(figure.extent.cells(first, last))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self.map_figure is not None
            and self.map_figure.tracks
            and event.button() == Qt.MouseButton.LeftButton
            and self._plot.contains(event.position())
        ):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._brush_start = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._brush_start is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._brush_end = event.position()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)
        if self.map_figure and self._plot.contains(event.position()) and self._hover is None:
            words = self._cell_words(self._cell_of(event.position()))
            QToolTip.showText(event.globalPosition().toPoint(), words, self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._brush_start is not None and event.button() == Qt.MouseButton.LeftButton:
            start, end = self._brush_start, event.position()
            self._brush_start = self._brush_end = None
            if (end - start).manhattanLength() >= 5:
                self._send(self._cell_of(start), self._cell_of(end))
                self.update()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.map_figure is None or not self.map_figure.tracks:
            super().keyPressEvent(event)
            return
        key = event.key()
        steps = {
            Qt.Key.Key_Left.value: (-1, 0),
            Qt.Key.Key_Right.value: (1, 0),
            Qt.Key.Key_Down.value: (0, -1),
            Qt.Key.Key_Up.value: (0, 1),
        }
        if self._targets and (
            key in (Qt.Key.Key_Home, Qt.Key.Key_End)
            or (key in steps and event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        ):
            self._on_dot = True
            self._keyboard_start = None
            if key == Qt.Key.Key_Home:
                self._focus = 0
            elif key == Qt.Key.Key_End:
                self._focus = len(self._targets) - 1
            else:
                dx, dy = steps[key]
                self._focus = (self._focus + dx + dy) % len(self._targets)
        elif key in steps:
            self._on_dot = False
            dx, dy = steps[key]
            x, y = self._cursor_cell
            self._cursor_cell = (min(COLUMNS - 1, max(0, x + dx)), min(ROWS - 1, max(0, y + dy)))
        elif self._on_dot:
            super().keyPressEvent(event)
            return
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._keyboard_start is None:
            event.accept()
            return
        elif key == Qt.Key.Key_Space or (
            key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._keyboard_start is not None
        ):
            previous = self._keyboard_start
            if previous is None:
                self._keyboard_start = self._cursor_cell
            else:
                self._keyboard_start = None
                self._send(previous, self._cursor_cell)
        elif key == Qt.Key.Key_Escape and self._keyboard_start is not None:
            self._keyboard_start = None
        else:
            super().keyPressEvent(event)
            return
        self._announce()
        self._show_focus_tip()
        announce(self, self._location())
        self.update()
        event.accept()

    def describe(self) -> str:
        if self.map_figure is None:
            return super().describe()
        return (
            f"{self.map_figure.note} Use arrow keys to move, Space to start or finish a box, "
            "and Escape to cancel. Home reaches the first family dot. Use Ctrl and an arrow "
            f"to visit another dot. {self._location()}."
        )

    def tooltip_html(self, index: int) -> str:
        if self.map_figure is None:
            return super().tooltip_html(index)
        centre = self.map_figure.centres[index]
        return (
            f"<b>{html.escape(centre.label)}</b><br>{centre.bpm:.1f} BPM · {centre.tracks:,} tracks"
        )

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        if self.map_figure is None:
            return super().legend_entries()
        centres = self.map_figure.centres
        colours = self.colours(self._family_order)
        tokens = tokens_of(self)
        return [
            ("Fewer tracks", heat(tokens, 0.2), False),
            ("More tracks", heat(tokens, 1), False),
            *((centre.label, colours.family(centre.family), False) for centre in centres),
        ]

    def legend_patterns(self) -> dict[str, str]:
        if self.map_figure is None:
            return super().legend_patterns()
        centres = self.map_figure.centres
        colours = self.colours(self._family_order)
        return {centre.label: colours.pattern(centre.family) for centre in centres}

    def table_model(self) -> TableModel:
        if self.map_figure is None:
            return super().table_model()
        figure = self.map_figure
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        if figure.selection:
            selected = selection_pick(figure.selection)
            rows.append(
                (
                    ("Selected box", ""),
                    (selected.label, ""),
                    (selected.detail, ""),
                    (f"{selected.tracks:,}", float(selected.tracks)),
                )
            )
            picks.append((selected,) * 4)
        for centre in figure.centres:
            rows.append(
                (
                    (centre.label, centre.label),
                    (f"{centre.bpm:.1f}", centre.bpm),
                    (f"{centre.value:.2f}", centre.value),
                    (f"{centre.tracks:,}", float(centre.tracks)),
                )
            )
            picks.append((self._centre_pick(centre),) * 4)
        label = "Brightness" if figure.axis == "brightness" else "Intensity"
        return TableModel(("Family", "Tempo · BPM", label, "Tracks"), tuple(rows), tuple(picks))
