"""The Genre explorer's continuous mood map and its mouse and keyboard box.

Every track with a tempo and a mood reading stands on the map: its tempo (or its energy) across,
its mood up, in four shades by how many share a field. A dot marks where each family's tracks
centre, with its name beside it, and a ring the one style asked for. The card beside the map
(``ui/genres_mood_view.py``) describes the selected box.
"""

from __future__ import annotations

import html
import math
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import replace
from typing import Final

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
from beatneat.domain.mood_map import MIDPOINTS, MoodBox
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_extras import FactGridChart, FactGridFigure
from beatneat.ui.genres_time_charts import Pick, PickKey, TableModel, Target
from beatneat.ui.genres_time_data import colour_order, mark_drill
from beatneat.ui.genres_time_models import short_name
from beatneat.ui.genres_time_style import faded, fill_patterned, theme_of
from beatneat.ui.toast import announce

# The four shades, lightest first, and the share of the fullest field above which each starts.
SHADES: Final = ("chart_seq_1", "chart_seq_2", "chart_seq_3", "chart_seq_4")
_SHADE_FROM: Final = (0.0, 0.12, 0.32, 0.6)
# The beats per minute written under the map.
TICKS: Final = (80, 100, 120, 140, 160)


def shade_of(share: float) -> tuple[int, float]:
    """The shade (0 to 3) of a field with ``share`` of the fullest field's tracks, and how
    strongly it is drawn: the lightest fades for the emptiest fields, which still show."""

    step = max(index for index, start in enumerate(_SHADE_FROM) if share > start or not index)
    return step, min(1.0, 0.55 + 3 * share) if step == 0 else 1.0


# What a box says of the tracks whose energy or brightness is too close to call.
NO_MOOD_WORD: Final = msg.GMOOD_UNCLEAR.text
_MOODS: Final = {
    word.text: word
    for word in (
        msg.RECIPE_PREVIEW_UPBEAT,
        msg.RECIPE_PREVIEW_TENSE,
        msg.RECIPE_PREVIEW_CALM,
        msg.RECIPE_PREVIEW_MELANCHOLY,
    )
}
_SIDES: Final = {
    "bright": msg.GMOOD_BRIGHT,
    "dark": msg.GMOOD_DARK,
    "dark to bright": msg.GMOOD_DARK_BRIGHT,
    "intense": msg.GMOOD_INTENSE,
    "calm": msg.GMOOD_CALM,
    "calm to intense": msg.GMOOD_CALM_INTENSE,
}


def map_note(figure: MoodMapFigure) -> str:
    """Explain the measured coverage without changing the figure returned by the worker."""
    if not viewing_draft():
        return figure.note
    if not figure.tracks:
        return {
            "tempo": msg.GMOOD_SHOW_ENERGY,
            "tempo, not energy": msg.GMOOD_MEASURE_TEMPO,
            "a reading": msg.GMOOD_SHOW_TEMPO,
        }.get(figure._lacks, msg.GMOOD_MEASURE)()
    message = msg.GMOOD_TEMPO_NOTE if figure.across == "tempo" else msg.GMOOD_ENERGY_NOTE
    return message(n=figure.tracks, share=f"{figure.tracks / figure.total:.0%}", total=figure.total)


def _bpm(value: float) -> str:
    """Use the same precision as MoodBox. A cell's upper edge can be a float just below it."""
    return display_number(float(f"{value:g}"))


def box_words(box: MoodBox) -> str:
    """Display a selection without changing the encoded limits or Library drill label."""
    if not viewing_draft():
        return box.words()
    if box.across == "energy":
        across = _SIDES[box.across_words().lower()]()
        across = across[:1].upper() + across[1:]
    elif box.bpm_min == 0 and box.bpm_max == 999:
        across = msg.GMOOD_ALL_TEMPOS()
    elif box.bpm_max == 999:
        across = msg.GMOOD_ABOVE(value=_bpm(box.bpm_min))
    elif box.bpm_min == 0:
        across = msg.GMOOD_BELOW(value=_bpm(box.bpm_max))
    else:
        across = msg.GMOOD_SPAN(first=_bpm(box.bpm_min), last=_bpm(box.bpm_max))
    return f"{across}, {_SIDES[box.mood_words()]().lower()}"


def percent(share: float) -> str:
    """A share as a whole percent ("34%"), and "<1%" for less than half of one."""

    return "<1%" if 0 < share < 0.005 else f"{share:.0%}"


def box_key(box: MoodBox, family: str | None = None) -> PickKey:
    """The pick key of a box, or of one family's tracks in it."""

    return ("mood_box", box.encoded()) if family is None else ("mood_box", box.encoded(), family)


def box_facts(selection: MoodMapSelection) -> str:
    """The box's artists, and the years the middle half of its tracks is from."""

    words = msg.GMOOD_ARTISTS(n=selection.artists)
    if selection.middle_years:
        first, last = selection.middle_years
        words += " · " + (
            msg.GMOOD_YEARS(first=str(first), last=str(last))
            if last != first
            else msg.GMOOD_YEAR(year=str(first))
        )
    return words


def mood_shares(selection: MoodMapSelection) -> list[tuple[str, float]]:
    """Each mood word's share of the box's tracks, the most frequent first, then the tracks
    whose readings are too close to the middle for a word."""

    shares = [
        (_MOODS[label]() if label in _MOODS else label, count / selection.tracks)
        for label, count in selection.moods
    ]
    unnamed = selection.tracks - sum(count for _label, count in selection.moods)
    return [*shares, (msg.GMOOD_UNCLEAR(), unnamed / selection.tracks)] if unnamed > 0 else shares


def box_mix(selection: MoodMapSelection) -> str:
    """The box's largest families and its moods, in one line."""

    families = ", ".join(f"{label} {percent(s)}" for _key, label, s in selection.families[:4])
    moods = ", ".join(f"{label} {percent(share)}" for label, share in mood_shares(selection)[:4])
    return " · ".join(filter(None, (families, msg.GMOOD_MIX(moods=moods) if moods else "")))


def selection_pick(selection: MoodMapSelection) -> Pick:
    title = selection.box.words()
    return Pick(
        box_key(selection.box),
        title,
        selection.tracks,
        mark_drill(selection.mark, title),
        marks=(selection.mark,),
        detail=box_facts(selection),
        display_label=box_words(selection.box) if viewing_draft() else "",
    )


def family_picks(selection: MoodMapSelection) -> list[Pick]:
    """One pick for each family of the box, in the order of ``selection.families``."""

    picks = []
    for (family, label, share), tracks in zip(
        selection.families, selection.family_tracks, strict=True
    ):
        title = f"{label}, {selection.box.words()}"
        mark = replace(selection.mark, family=family)
        picks.append(
            Pick(
                box_key(selection.box, family),
                title,
                tracks,
                mark_drill(mark, title),
                marks=(mark,),
                detail=msg.GMOOD_PART(share=percent(share)),
                display_label=f"{label}, {box_words(selection.box)}" if viewing_draft() else "",
            )
        )
    return picks


def centre_words(centre: MoodFamilyCentre) -> str:
    """Where a dot stands ("centre at 121.7 BPM")."""

    if centre.bpm is None:
        return msg.GMOOD_BY_ENERGY()
    return msg.GMOOD_BY_TEMPO(bpm=display_number(centre.bpm, decimals=1))


def haloed(
    painter: QPainter, tokens: dict[str, str], at: QPointF, text: str, ink: str = "text"
) -> None:
    """``text`` from its baseline ``at``, on a rim of the surface colour that keeps it readable
    over any shade."""

    path = QPainterPath()
    path.addText(at, painter.font(), text)
    rim = QPen(QColor(tokens["surface"]), 3.5)
    rim.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.strokePath(path, rim)
    painter.setPen(QColor(tokens[ink]))
    painter.drawText(at, text)


class MoodTempoChart(FactGridChart):
    """A continuous colour-density map, with the existing banded grid as a mode."""

    box_requested = Signal(object)
    # The box or the dot shown as selected changed, for the card beside the map.
    shown_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.map_figure: MoodMapFigure | None = None
        self._family_order: tuple[str, ...] = ()
        self._style: str | None = None
        self._dots: tuple[MoodFamilyCentre, ...] = ()
        self._plot = QRectF()
        self._centre_labels: list[QRectF] = []
        self._brush_start: QPointF | None = None
        self._brush_end: QPointF | None = None
        self._keyboard_start: tuple[int, int] | None = None
        self._cursor_cell = (0, 0)
        self._on_dot = False
        self._counts: dict[tuple[int, int], int] = {}
        self.title = msg.GMOOD_MAP_TITLE()
        self.setAccessibleName(self.title)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_figure(self, figure: FactGridFigure | MoodMapFigure | None) -> None:
        self._brush_start = self._brush_end = None
        self._keyboard_start = None
        self._on_dot = False
        if isinstance(figure, MoodMapFigure):
            self.map_figure = figure
            self._family_order = colour_order(figure._families)
            self._figure = None
            self._counts = {(item.column, item.row): item.tracks for item in figure.cells}
            self._gather_dots()
            self._figure_changed()
        else:
            self.map_figure = None
            self._gather_dots()
            super().set_figure(figure)
        self.shown_changed.emit()

    # -- what is shown ----------------------------------------------------------------------------
    def set_style(self, genre: str | None) -> None:
        """Ring the centre of one style (its genre key; None: no style)."""

        if genre != self._style:
            self._style = genre
            if self.map_figure is not None:
                self._gather_dots()
                self._on_dot = False
                self._figure_changed()

    def style_centre(self) -> MoodFamilyCentre | None:
        """The marked style's centre, or None when none of its tracks are on this map."""

        figure = self.map_figure
        if figure is None or self._style is None:
            return None
        return next((item for item in figure._styles if item.genre == self._style), None)

    def _gather_dots(self) -> None:
        figure, style = self.map_figure, self.style_centre()
        centres = () if figure is None else figure.centres
        self._dots = centres if style is None else (*centres, style)

    @property
    def legend_below(self) -> bool:
        """The map names its dots where they stand and has its key above it."""

        return self.map_figure is None

    def shown_box(self) -> MoodMapSelection | None:
        """The box outlined now: the selected one (or a family of it), or an empty one."""

        selection = None if self.map_figure is None else self.map_figure.selection
        if selection is None or not selection.tracks:
            return selection
        own = box_key(selection.box)
        return selection if any(key[:2] == own for key in self.selected_keys()) else None

    def shown_centre(self) -> MoodFamilyCentre | None:
        """The one selected dot, if exactly one is selected."""

        found = [dot for dot in self._dots if self._centre_key(dot) in self.selected_keys()]
        return found[0] if len(found) == 1 else None

    def set_selected_keys(self, keys: frozenset[PickKey]) -> None:
        super().set_selected_keys(keys)
        self.shown_changed.emit()

    def has_figure(self) -> bool:
        figure = self.map_figure
        return super().has_figure() if figure is None else bool(figure.tracks)

    def empty_text(self) -> str:
        if self.map_figure is None:
            return super().empty_text()
        if self.map_figure.across == "energy":
            return msg.GMOOD_NO_ENERGY()
        return msg.GMOOD_NO_TEMPO()

    def preferred_height(self) -> int:
        if self.map_figure is None:
            return super().preferred_height()
        return self._filled(304, 0.73)

    # -- layout -----------------------------------------------------------------------------------
    def _ends(self) -> tuple[str, str]:
        """The words at the top and the foot of the map."""

        figure = self.map_figure
        bright = figure is None or figure.axis == "brightness"
        return (
            (msg.GMOOD_BRIGHT(), msg.GMOOD_DARK())
            if bright
            else (msg.GMOOD_INTENSE(), msg.GMOOD_CALM())
        )

    def _sides(self) -> tuple[str, str]:
        """The words for its left and its right half."""

        energy = self.map_figure is not None and self.map_figure.across == "energy"
        return (
            (msg.GMOOD_CALM(), msg.GMOOD_INTENSE())
            if energy
            else (msg.GMOOD_SLOW(), msg.GMOOD_FAST())
        )

    def _position(self, extent: MoodBox, across: float, value: float) -> QPointF:
        def fraction(value: float, low: float, high: float, count: int) -> float:
            if value < low:
                return 0.0
            if value >= high:
                return 1.0
            return (1 + (count - 2) * (value - low) / (high - low)) / count

        x = fraction(across, *extent.across_limits, COLUMNS)
        y = fraction(value, extent.mood_min, extent.mood_max, ROWS)
        return QPointF(
            self._plot.left() + x * self._plot.width(),
            self._plot.bottom() - y * self._plot.height(),
        )

    @staticmethod
    def _centre_key(centre: MoodFamilyCentre) -> PickKey:
        key = ("mood_centre", centre.family)
        return key if centre.genre is None else (*key, centre.genre)

    def _centre_pick(self, centre: MoodFamilyCentre) -> Pick | None:
        """What a dot selects, or None for a style whose name is too long to open."""

        if centre.mark is None:
            return None
        label = short_name(centre.label)
        return Pick(
            self._centre_key(centre),
            label,
            centre.tracks,
            mark_drill(centre.mark, label),
            marks=(centre.mark,),
            detail=centre_words(centre),
        )

    def _target_at(self, position: QPointF) -> int | None:
        """The dot nearest to ``position``; of dots in one place, the one painted on top. (The
        keyboard reaches every dot.)"""

        if self.map_figure is None:
            return super()._target_at(position)
        near = {
            index: math.hypot(target.centre.x() - position.x(), target.centre.y() - position.y())
            for index, target in enumerate(self._targets)
            if target.centre is not None and target.rect.contains(position)
        }
        least = min(near.values(), default=0.0)
        return max((index for index, away in near.items() if away <= least + 0.5), default=None)

    def _relayout(self) -> None:
        figure = self.map_figure
        self._centre_labels = []
        if figure is None:
            super()._relayout()
            return
        line = self._metrics().height()
        small = QFontMetricsF(self._small_font())
        left = max(small.horizontalAdvance(word) for word in self._ends()) + 12
        self._plot = QRectF(
            round(left),
            round(line * 0.3),
            max(1.0, round(self.width() - left - 4)),
            max(1.0, round(self.height() - line * 0.3 - 2 * small.height() - 12)),
        )
        self._targets = []
        for index, centre in enumerate(self._dots):
            point = self._position(figure.extent, centre.across, centre.value)
            self._targets.append(
                Target(
                    self._centre_pick(centre),
                    QRectF(point.x() - 12, point.y() - 12, 24, 24),
                    row=0,
                    column=index,
                    centre=point,
                )
            )
        self._layout_centre_labels()

    def corners(self) -> list[tuple[str, QRectF]]:
        """What each corner of the map stands for, and where it is written. A map too small for
        them has none."""

        metrics = QFontMetricsF(self._small_font())
        left, right = self._sides()
        top, foot = (word.lower() for word in self._ends())
        plot = self._plot
        found = []
        for across, side in ((left, 0), (right, 1)):
            for up, below in ((top, 0), (foot, 1)):
                words = msg.GMOOD_CORNER(across=across, up=up)
                width = metrics.horizontalAdvance(words) + 2
                if width * 2 + 40 > plot.width() or metrics.height() * 8 > plot.height():
                    return []
                x = plot.right() - 8 - width if side else plot.left() + 8
                y = plot.bottom() - 6 - metrics.height() if below else plot.top() + 6
                found.append((words, QRectF(x, y, width, metrics.height())))
        return found

    def _places(self, point: QPointF, width: float, line: float) -> Iterator[QRectF]:
        """Where a dot's name can stand, the nearest first: beside it, then ever further up or
        down on either side."""

        plot = self._plot
        for step in range(2 * math.ceil(plot.height() / line) + 1):
            for way in (1, -1) if step else (1,):
                top = point.y() - line / 2 + way * step * line / 2
                for x in (point.x() + 11, point.x() - 11 - width):
                    box = QRectF(x, top, width, line)
                    if plot.contains(box):
                        yield box

    def _layout_centre_labels(self) -> None:
        """Each name beside its dot, never over another name, and off the other dots and the
        corners' words while there is room."""

        plot = self._plot
        metrics = QFontMetricsF(self._small_font())
        line = min(metrics.height(), plot.height() / max(1, len(self._targets)))
        dots = [QRectF(t.centre.x() - 8, t.centre.y() - 8, 16, 16) for t in self._targets]
        corners = [box for _words, box in self.corners()]
        labels = [QRectF() for _ in self._targets]
        placed: list[QRectF] = []
        order = sorted(
            range(len(dots)), key=lambda i: (self._targets[i].centre.y(), self._targets[i].column)
        )
        for index in order:
            name = short_name(self._dots[index].label)
            width = min(metrics.horizontalAdvance(name) + 2, plot.width() / 2)
            places = [
                box
                for box in self._places(self._targets[index].centre, width, line)
                if not any(box.intersects(other) for other in placed)
            ]
            others = [*corners, *(dot for i, dot in enumerate(dots) if i != index)]
            free = (box for box in places if not any(box.intersects(other) for other in others))
            fallback = places[0] if places else QRectF(plot.left(), plot.top(), width, line)
            labels[index] = next(free, fallback)
            placed.append(labels[index])
        self._centre_labels = labels

    # -- painting ---------------------------------------------------------------------------------
    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self.map_figure
        if figure is None:
            super()._paint(painter, tokens)
            return
        self._paint_fields(painter, tokens, figure)
        self._paint_axes(painter, tokens, figure)
        painter.setFont(self._small_font())
        ascent = QFontMetricsF(painter.font()).ascent()
        for words, box in self.corners():
            haloed(painter, tokens, box.topLeft() + QPointF(1, ascent), words, "text2")
        if self.shown_box() is not None:
            self._outline(painter, tokens, self.box_outline())
        if self._brush_start is not None and self._brush_end is not None:
            start, end = self._cell_of(self._brush_start), self._cell_of(self._brush_end)
            self._outline(painter, tokens, QRectF(*self._cell_box(start, end)).normalized())
        if self.hasFocus() and self._keyboard_start is not None:
            first, last = self._cell_box(self._keyboard_start, self._cursor_cell)
            self._outline(painter, tokens, QRectF(first, last).normalized())
        self._paint_dots(painter, tokens)

    def box_outline(self) -> QRectF:
        """Where the shown box is: its fields' edges, as while it was dragged. (The limits of a
        box in the outer fields reach far beyond the map.)"""

        figure, shown = self.map_figure, self.shown_box()
        if figure is None or shown is None:
            return QRectF()
        columns, rows = figure.extent.divisions()
        (left, right), box = shown.box.across_limits, shown.box
        return QRectF(
            *self._cell_box(
                (bisect_right(columns, left), bisect_right(rows, box.mood_min)),
                (bisect_right(columns, right), bisect_right(rows, box.mood_max)),
            )
        ).normalized()

    def _paint_fields(
        self, painter: QPainter, tokens: dict[str, str], figure: MoodMapFigure
    ) -> None:
        """The shaded fields on whole pixels, a pixel apart."""

        plot = self._plot
        painter.fillRect(plot, QColor(tokens["sunk"]))
        biggest = max((cell.tracks for cell in figure.cells), default=1)
        colours = [QColor(tokens[name]) for name in SHADES]
        across = [round(plot.left() + i * plot.width() / COLUMNS) for i in range(COLUMNS + 1)]
        up = [round(plot.bottom() - i * plot.height() / ROWS) for i in range(ROWS + 1)]
        for cell in figure.cells:
            step, strength = shade_of(cell.tracks / biggest)
            left, top = across[cell.column], up[cell.row + 1]
            field = QRectF(left, top, across[cell.column + 1] - left - 1, up[cell.row] - top - 1)
            colour = colours[step]
            painter.fillRect(field, colour if strength >= 1 else faded(colour, strength))

    def _paint_dots(self, painter: QPainter, tokens: dict[str, str]) -> None:
        colours = self.colours(self._family_order)
        painter.setFont(self._small_font())
        metrics = QFontMetricsF(painter.font())
        surface = QColor(tokens["surface"])
        for centre, target, label in zip(
            self._dots, self._targets, self._centre_labels, strict=True
        ):
            # A name that had to move keeps a line to its dot.
            if abs(label.center().y() - target.centre.y()) > metrics.height() * 0.8:
                anchor = label.topLeft() if target.centre.x() < label.left() else label.topRight()
                anchor.setY(label.center().y())
                painter.setPen(QPen(surface, 3.5))
                painter.drawLine(target.centre, anchor)
                painter.setPen(QPen(colours.family(centre.family), 1.4))
                painter.drawLine(target.centre, anchor)
        for centre, target in zip(self._dots, self._targets, strict=True):
            colour = colours.family(centre.family)
            chosen = self._is_selected(target)
            rim = 10.0 if chosen else 8.5
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens["text"]) if chosen else surface)
            painter.drawEllipse(target.centre, rim, rim)
            if centre.genre is not None:  # a style: an outlined centre
                painter.setPen(QPen(colour, 3))
                painter.setBrush(surface)
                painter.drawEllipse(target.centre, 5.5, 5.5)
                continue
            dot = QPainterPath()
            dot.addEllipse(target.centre, 7, 7)
            fill_patterned(
                painter,
                dot,
                colour,
                colours.pattern(centre.family),
                theme_of(self),
                dpr=self.devicePixelRatioF(),
            )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for centre, label in zip(self._dots, self._centre_labels, strict=True):
            baseline = label.center().y() + (metrics.ascent() - metrics.descent()) / 2
            name = metrics.elidedText(
                short_name(centre.label), Qt.TextElideMode.ElideRight, label.width() + 1
            )
            haloed(painter, tokens, QPointF(label.left() + 1, baseline), name)
        painter.setFont(self.font())

    def _focus_rect(self, target: Target) -> QRectF:
        if self.map_figure is None or self._on_dot:
            return super()._focus_rect(target)
        return QRectF(*self._cell_box(self._cursor_cell, self._cursor_cell)).normalized()

    def ticks(self) -> list[tuple[str, QRectF]]:
        """What is written under the map, and where: round tempos between the two ends, which
        hold the tempos beyond too. A tick without room beside its neighbour is left out."""

        figure = self.map_figure
        if figure is None:
            return []
        metrics = QFontMetricsF(self._small_font())
        plot, line = self._plot, metrics.height()
        top = plot.bottom() + 4
        low, high = figure.extent.across_limits
        tempo = figure.across == "tempo"
        first, last = (msg.GMOOD_UNDER(number=low), f"{high:g}+") if tempo else self._sides()
        width = metrics.horizontalAdvance(last) + 2
        if viewing_draft() and metrics.horizontalAdvance(first) + width + 8 > plot.width():
            if tempo:
                first = f"<{low:g}"
            room = max(0.0, plot.width() / 2 - 4)
            first = metrics.elidedText(first, Qt.TextElideMode.ElideRight, room)
            last = metrics.elidedText(last, Qt.TextElideMode.ElideRight, room)
            width = metrics.horizontalAdvance(last) + 2
        found = [
            (first, QRectF(plot.left(), top, metrics.horizontalAdvance(first) + 2, line)),
            (last, QRectF(plot.right() - width, top, width, line)),
        ]
        for bpm in TICKS if tempo else ():
            width = metrics.horizontalAdvance(str(bpm)) + 2
            x = self._position(figure.extent, bpm, 0).x()
            box = QRectF(x - width / 2, top, width, line)
            if not any(box.adjusted(-12, 0, 12, 0).intersects(other) for _words, other in found):
                found.append((str(bpm), box))
        return found

    @staticmethod
    def _axis_caption(figure: MoodMapFigure) -> str:
        return msg.GMOOD_TEMPO_AXIS() if figure.across == "tempo" else msg.GMOOD_ENERGY_AXIS()

    def _paint_axes(self, painter: QPainter, tokens: dict[str, str], figure: MoodMapFigure) -> None:
        plot = self._plot
        painter.setFont(self._small_font())
        line = QFontMetricsF(painter.font()).height()
        if figure.across == "tempo":
            painter.setPen(QPen(faded(QColor(tokens["line_strong"]), 0.5), 1))
            for bpm in TICKS:
                x = round(self._position(figure.extent, bpm, 0).x()) - 0.5
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        # Thin dashed lines where calm meets intense, or dark meets bright.
        painter.setPen(QPen(QColor(tokens["muted"]), 1, Qt.PenStyle.DashLine))
        y = self._position(figure.extent, 0, MIDPOINTS[figure.axis]).y()
        painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        if figure.across == "energy":
            x = self._position(figure.extent, MIDPOINTS["intensity"], 0).x()
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        painter.setPen(QColor(tokens["muted"]))
        for words, box in self.ticks():
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), words)
        right = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        caption = self._axis_caption(figure)
        if (
            viewing_draft()
            and QFontMetricsF(painter.font()).horizontalAdvance(caption) > plot.width()
        ):
            caption = (
                msg.GMOOD_TEMPO_SHORT() if figure.across == "tempo" else msg.RECIPE_FIELD_ENERGY()
            )
            caption = QFontMetricsF(painter.font()).elidedText(
                caption, Qt.TextElideMode.ElideRight, plot.width()
            )
        painter.drawText(
            QRectF(plot.left(), plot.bottom() + line + 6, plot.width(), line),
            right,
            caption,
        )
        high, low = self._ends()
        painter.drawText(QRectF(0, plot.top(), plot.left() - 8, line), right, high)
        painter.drawText(QRectF(0, plot.bottom() - line, plot.left() - 8, line), right, low)

    def _outline(self, painter: QPainter, tokens: dict[str, str], rect: QRectF) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tokens["surface"]), 4))
        painter.drawRoundedRect(rect, 2, 2)
        pen = QPen(QColor(tokens["text"]), 2)
        pen.setDashPattern([2.5, 1.5])
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 2, 2)

    # -- words ------------------------------------------------------------------------------------
    def _cell_words(self, cell: tuple[int, int]) -> str:
        if self.map_figure is None:
            return ""
        n = self._counts.get(cell, 0)
        words = box_words(self.map_figure.extent.cells(cell, cell))
        return f"{words}, {msg.GMOOD_TRACKS(n=n)}"

    def _location(self) -> str:
        if self._on_dot and self._focus < len(self._dots):
            centre = self._dots[self._focus]
            name = short_name(centre.label)
            return f"{name}, {centre_words(centre)}, {msg.GMOOD_TRACKS(n=centre.tracks)}"
        return self._cell_words(self._cursor_cell)

    def _show_focus_tip(self) -> None:
        if self.map_figure is None or self._on_dot:
            super()._show_focus_tip()
        elif self.isVisible() and self.map_figure.tracks:
            where = self._cell_point(self._cursor_cell)
            QToolTip.showText(self.mapToGlobal(where.toPoint()), self._location(), self)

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

    # -- mouse and keyboard ----------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self.map_figure is not None
            and self.map_figure.tracks
            and event.button() == Qt.MouseButton.LeftButton
            and self._plot.contains(event.position())
        ):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._brush_start = event.position()
            # The keyboard goes on from where the pointer was.
            self._cursor_cell = self._cell_of(event.position())
            self._on_dot = self._target_at(event.position()) is not None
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
        elif viewing_draft() and self.map_figure and event.position().y() > self._plot.bottom():
            words = self._axis_caption(self.map_figure)
            QToolTip.showText(event.globalPosition().toPoint(), words, self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._brush_start is not None and event.button() == Qt.MouseButton.LeftButton:
            start, end = self._brush_start, event.position()
            self._brush_start = self._brush_end = None
            if (end - start).manhattanLength() >= 5:
                self._cursor_cell, self._on_dot = self._cell_of(end), False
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
        left, right = self._sides()
        high, low = self._ends()
        axes = msg.GMOOD_AXES(left=left, right=right.lower(), high=high.lower(), low=low.lower())
        return f"{map_note(self.map_figure)} {axes} {msg.GMOOD_KEYS()} {self._location()}."

    def tooltip_html(self, index: int) -> str:
        if self.map_figure is None:
            return super().tooltip_html(index)
        centre = self._dots[index]
        where = centre_words(centre)
        lines = [
            f"<b>{html.escape(short_name(centre.label))}</b>",
            html.escape(f"{msg.GMOOD_TRACKS(n=centre.tracks)} · {where}"),
            *map(html.escape, self._actions_text(self._targets[index].pick)),
            *([] if centre.mark else [html.escape(msg.GMOOD_STYLE_TOO_LONG())]),
        ]
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        if self.map_figure is None:
            return super().legend_entries()
        colours = self.colours(self._family_order)
        centres = self.map_figure.centres
        return [(centre.label, colours.family(centre.family), False) for centre in centres]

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
            selection = figure.selection
            selected = selection_pick(selection)
            facts = " · ".join(filter(None, (selected.detail, box_mix(selection))))
            boxed = [(msg.GMOOD_SELECTED(), selected, facts)]
            boxed += [
                (msg.GMOOD_IN_BOX(name=label), pick, pick.detail)
                for (_key, label, _share), pick in zip(
                    selection.families, family_picks(selection), strict=True
                )
            ]
            for name, pick, words in boxed:
                tracks = (display_number(pick.tracks), float(pick.tracks))
                label = selected.display_label or selected.label
                rows.append(((name, ""), (label, ""), (words, ""), tracks))
                picks.append((pick,) * 4)
        tempo = figure.across == "tempo"
        for centre in self._dots:
            rows.append(
                (
                    (short_name(centre.label), centre.label),
                    (display_number(centre.across, decimals=1 if tempo else 2), centre.across),
                    (display_number(centre.value, decimals=2), centre.value),
                    (display_number(centre.tracks), float(centre.tracks)),
                )
            )
            picks.append((self._centre_pick(centre),) * 4)
        label = "Brightness" if figure.axis == "brightness" else "Intensity"
        across = "Tempo · BPM" if tempo else "Energy"
        return TableModel(("Family", across, label, "Tracks"), tuple(rows), tuple(picks))


__all__ = [
    "SHADES",
    "MoodTempoChart",
    "box_facts",
    "box_key",
    "box_mix",
    "box_words",
    "centre_words",
    "family_picks",
    "map_note",
    "mood_shares",
    "percent",
    "selection_pick",
    "shade_of",
    "short_name",
]
