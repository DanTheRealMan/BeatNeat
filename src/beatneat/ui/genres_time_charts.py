"""The change-over-time charts of "Genres over time", painted with QPainter (0.8.62).

Each chart takes a figure prepared on a worker (``prepare_*``: the folds, stack offsets and swarm
come from ``ui/genres_time_models.py``) and only maps it to pixels and paints:

* :class:`StreamChart` (``wiggle``): a streamgraph whose baseline minimises the layers' slopes,
  each genre labelled inside its stream where the label fits (sized by the stream);
* :class:`StreamChart` (``expand``): the same genres as a 100 % stacked area (one axis, 0-100 %);
* :class:`LifecycleChart`: each chosen genre's share of its period as a line (the picker beside
  it chooses families or subgenres), end labels where they fit;
* :class:`DecadeGrid`: decades across, genres down, a bubble per cell (area is the count);
* :class:`FamilyMultiples`: one small area chart per family on one share scale;
* :class:`GenreSwarm`: every genre's count on a log axis as a beeswarm, coloured by its depth in
  the genre tree, with the median and the ten largest.

Common behaviour (:class:`GenreChart`): a crosshair or the hovered mark lifts and a tooltip leads
with the exact count, then the share and what it is; a click emits ``picked`` (the section opens
it or selects it, as the "Clicking a chart" setting says; Ctrl+click adds it); the keyboard moves
between marks (arrows), Enter opens, Space selects, Esc clears; selected marks are hatched and
outlined in the text colour (never colour alone); every chart names itself and summarises its
values to assistive technology, lists its legend (two or more series) and gives its figures as a
table (``table_model``). Text sizes follow the widget's font (the Text size setting).

0.8.64: a chart with a time axis zooms (``set_zoomable``): a drag across its plot or its axis
(past ``ZOOM_DRAG_PIXELS``, so a click stays a click) shades the years dragged over and asks for
them (``zoom_requested(first, last)``); Esc with nothing selected, or a double-click on empty
space, asks to go back one step (``zoom_back_requested``).
"""

from __future__ import annotations

import html
import math
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Final

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QTransform,
)
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.charts import nice_ticks
from beatneat.ui.genre_palette import MIN_PATTERN_RADIUS
from beatneat.ui.genres_time_models import (
    FAMILY_SERIES,
    OTHER_KEY,
    SUBGENRE_SERIES,
    EveryGenre,
    GenreCount,
    GenreSeries,
    GenreTimeline,
    StackLayout,
    SwarmLayout,
    counted_text,
    fold_series,
    log_position,
    measure_nouns,
    share_text,
    stack_layout,
    swarm_layout,
)
from beatneat.ui.genres_time_style import (
    AREA_WASH,
    DIM,
    GEOMETRY,
    FamilyColours,
    depth_colour,
    faded,
    fill_patterned,
    label_ink,
    theme_of,
    tokens_of,
)
from beatneat.ui.widget_paint import widget_painter

type Drill = dict[str, Any]
type PickKey = tuple[str, ...]

SELECT_MODIFIER: Final = "Cmd" if sys.platform == "darwin" else "Ctrl"
# The marks not selected, while something is selected (the genre palette's rule).
DIM_SELECTED: Final = 0.45
DESCRIBED: Final = 10
TOP_LIST: Final = 10
# A press must move this far across a time chart before it is a drag-zoom, not a click.
ZOOM_DRAG_PIXELS: Final = 6

# One time column: its x and the first and last year it covers.
type ZoomColumn = tuple[float, int, int]


@dataclass(frozen=True, slots=True)
class Pick:
    """One thing picked in a view, shared by the section's views: a genre in a period
    (``("cell", genre, period)``), a whole genre (``("genre", genre)``), an album, a lane or a
    song of the band view. ``tracks`` is how many tracks it opens; ``drill`` how."""

    key: PickKey
    label: str
    tracks: int
    drill: Drill | None = None
    # The data layer's marks behind it (``domain/genre_marks.GenreMark``; ``reads.selection``
    # counts and opens them exactly) and, where the view knows them, its tracks' ids.
    marks: tuple[object, ...] = ()
    track_ids: tuple[int, ...] = ()
    # A line about it for the selection panel ("18% of 1984's tracks").
    detail: str = ""
    played_ids: tuple[int, ...] | None = None
    # What it holds, a line each: the selection panel shows them in place of ``detail``.
    facts: tuple[str, ...] = ()
    # Only for presentation. Library openings keep the original label.
    display_label: str = ""

    @property
    def kind(self) -> str:
        return self.key[0] if self.key else ""


@dataclass(frozen=True, slots=True)
class TableModel:
    """A chart's figures as a table: the headings, each row's cells (text and sort key) and the
    pick behind each cell (None: a heading cell, a total)."""

    headings: tuple[str, ...]
    rows: tuple[tuple[tuple[str, float | str], ...], ...]
    picks: tuple[tuple[Pick | None, ...], ...]


@dataclass(slots=True)
class Target:
    """A mark's hit area (at least 24 px), its painted shape and what it stands for."""

    pick: Pick | None
    rect: QRectF
    row: int = 0
    column: int = 0
    centre: QPointF = field(default_factory=QPointF)


def _unit(measure: str) -> str:
    return {
        "albums": msg.GTIME_ALBUMS_WORD,
        "artists": msg.GTIME_ARTISTS_WORD,
        "plays": msg.GTIME_PLAYS_WORD,
    }.get(measure, msg.GTIME_TRACKS_WORD)()


def _series_name(series: GenreSeries) -> str:
    # A real genre can itself be called "Other".
    if viewing_draft() and series.other and series.key == OTHER_KEY:
        return msg.GTIME_OTHER()
    return series.label


def _depth_name(depth: int) -> str:
    labels = (
        msg.GTIME_FAMILY,
        msg.GTIME_SUBGENRE,
        msg.GTIME_STYLE_WITHIN,
        msg.GTIME_DEEPER,
    )
    return labels[min(max(depth, 0), len(labels) - 1)]()


def short_count(value: float) -> str:
    """A count where room is short: in full under 10,000 (``9,405``), else ``12.3K``, ``184K``,
    ``1.2M``."""

    amount = abs(value)
    if viewing_draft():
        if amount < 10_000:
            return display_number(value, decimals=0)
        scale = 1000 if amount < 1_000_000 else 1_000_000
        scaled = value / scale
        digits = 0 if 100_000 <= amount < 1_000_000 or round(scaled, 1).is_integer() else 1
        label = msg.GTIME_THOUSAND if scale == 1000 else msg.GTIME_MILLION
        return label(amount=display_number(scaled, decimals=digits))
    if amount < 10_000:
        return f"{value:,.0f}"
    if amount < 100_000:
        return f"{value / 1000:.1f}K".replace(".0K", "K")
    if amount < 1_000_000:
        return f"{value / 1000:.0f}K"
    return f"{value / 1_000_000:.1f}M".replace(".0M", "M")


def cell_key(series: GenreSeries, timeline: GenreTimeline, period: int) -> PickKey:
    return ("cell", series.key, timeline.periods[period].key, timeline.grain)


def decade_of(period: str) -> str:
    return f"{int(period) // 10 * 10}" if period.isdigit() else period


def cross_grain_selected(target: Target, selected: frozenset[PickKey]) -> bool:
    """A cell picked at the other grain: a year inside a picked decade, or a decade holding a
    picked year (the selection stays visible when the view changes)."""

    pick = target.pick
    if pick is None or pick.kind != "cell" or len(pick.key) < 4:
        return False
    _kind, series, period, grain = pick.key[:4]
    if grain == "year":
        return ("cell", series, decade_of(period), "decade") in selected
    return any(
        key[0] == "cell"
        and len(key) >= 4
        and key[1] == series
        and key[3] == "year"
        and decade_of(key[2]) == period
        for key in selected
    )


def genre_key(series_key: str) -> PickKey:
    return ("genre", series_key)


def cell_pick(timeline: GenreTimeline, series: GenreSeries, period: int) -> Pick | None:
    if not 0 <= period < len(timeline.periods):
        return None
    if series.cell_mark(period) is None and (series.other or series.marks):
        # An unavailable mark has no exact tracks to open.
        return None
    tracks = series.tracks[period] if period < len(series.tracks) else 0
    if not tracks:
        return None
    label = f"{series.label}, {timeline.periods[period].label}"
    drill = series.cell_drill(period)
    if drill is not None:
        drill = {**drill, "label": label}
    mark = series.cell_mark(period)
    share = timeline.share(series.values[period], period)
    detail = (
        ""
        if share is None
        else msg.GTIME_PERIOD_SHARE(
            share=share_text(share),
            period=timeline.periods[period].display_label,
            unit=_unit(timeline.measure),
        )
    )
    return Pick(
        cell_key(series, timeline, period),
        label,
        int(tracks),
        drill,
        marks=() if mark is None else (mark,),
        detail=detail,
        display_label=f"{_series_name(series)}, {timeline.periods[period].display_label}"
        if viewing_draft() and (series.other or timeline.grain == "decade")
        else "",
    )


def series_pick(series: GenreSeries) -> Pick | None:
    if series.other or not series.total_tracks or (series.marks and series.mark is None):
        return None
    drill = None if series.drill is None else {**series.drill, "label": series.label}
    marks = () if series.mark is None else (series.mark,)
    return Pick(genre_key(series.key), series.label, series.total_tracks, drill, marks=marks)


def monotone_segments(
    points: Sequence[QPointF],
) -> list[tuple[QPointF, QPointF, QPointF]]:
    """Cubic segments (control 1, control 2, end) of a monotone curve through ``points`` (x
    ascending; Fritsch-Carlson tangents, so the curve never overshoots a value)."""

    count = len(points)
    if count < 2:
        return []
    xs = [point.x() for point in points]
    ys = [point.y() for point in points]
    widths = [xs[i + 1] - xs[i] or 1e-9 for i in range(count - 1)]
    slopes = [(ys[i + 1] - ys[i]) / widths[i] for i in range(count - 1)]
    tangents = [slopes[0]] + [
        0.0 if slopes[i - 1] * slopes[i] <= 0 else (slopes[i - 1] + slopes[i]) / 2
        for i in range(1, count - 1)
    ]
    tangents.append(slopes[-1])
    for i, slope in enumerate(slopes):
        if slope == 0:
            tangents[i] = tangents[i + 1] = 0.0
            continue
        alpha, beta = tangents[i] / slope, tangents[i + 1] / slope
        size = alpha * alpha + beta * beta
        if size > 9:
            tau = 3 / math.sqrt(size)
            tangents[i] = tau * alpha * slope
            tangents[i + 1] = tau * beta * slope
    segments: list[tuple[QPointF, QPointF, QPointF]] = []
    for i in range(count - 1):
        third = widths[i] / 3
        segments.append(
            (
                QPointF(xs[i] + third, ys[i] + tangents[i] * third),
                QPointF(xs[i + 1] - third, ys[i + 1] - tangents[i + 1] * third),
                QPointF(xs[i + 1], ys[i + 1]),
            )
        )
    return segments


def band_path(upper: Sequence[QPointF], lower: Sequence[QPointF]) -> QPainterPath:
    """The area between two monotone edges (both x ascending)."""

    path = QPainterPath()
    if not upper:
        return path
    path.moveTo(upper[0])
    if len(upper) == 1:
        path.lineTo(lower[0])
        path.closeSubpath()
        return path
    for first, second, end in monotone_segments(upper):
        path.cubicTo(first, second, end)
    path.lineTo(lower[-1])
    back = list(reversed(lower))
    for first, second, end in monotone_segments(back):
        path.cubicTo(first, second, end)
    path.closeSubpath()
    return path


def line_path(points: Sequence[QPointF]) -> QPainterPath:
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(points[0])
    for first, second, end in monotone_segments(points):
        path.cubicTo(first, second, end)
    return path


def _unit_xs(count: int) -> list[float]:
    return [0.5] if count == 1 else [j / (count - 1) for j in range(count)]


def unit_band(upper: Sequence[float], lower: Sequence[float]) -> QPainterPath:
    """``band_path`` in the unit square (x from 0 to 1 across the periods, y from 0 at the top
    to 1 at the bottom). Made on a worker once per figure; a layout only places it
    (:func:`placed`): a Bezier curve maps exactly under the plot's scale and offset, so the
    placed path is the one ``band_path`` makes in pixels, without its Python loop per point."""

    xs = _unit_xs(len(upper))
    return band_path(
        [QPointF(x, y) for x, y in zip(xs, upper, strict=True)],
        [QPointF(x, y) for x, y in zip(xs, lower, strict=True)],
    )


def unit_line(values: Sequence[float]) -> QPainterPath:
    """``line_path`` in the unit square (see :func:`unit_band`)."""

    xs = _unit_xs(len(values))
    return line_path([QPointF(x, y) for x, y in zip(xs, values, strict=True)])


def placed(path: QPainterPath, plot: QRectF) -> QPainterPath:
    """A unit-square path scaled and moved onto ``plot`` (one map in Qt, not per point here)."""

    return QTransform(plot.width(), 0, 0, plot.height(), plot.left(), plot.top()).map(path)


def spread_labels(centres: Sequence[float], gap: float, low: float, high: float) -> list[float]:
    """The labels' centres moved as little as it takes to leave ``gap`` between them, inside
    ``low`` to ``high`` (a smaller gap where they don't all fit), in their own order."""

    count = len(centres)
    if not count:
        return []
    gap = min(gap, max(0.0, high - low) / max(1, count - 1))
    order = sorted(range(count), key=lambda index: centres[index])
    # Runs of labels that touch, each placed around the middle of where its labels belong.
    runs: list[list[float]] = []
    for place, index in enumerate(order):
        runs.append([centres[index] - place * gap, 1.0])
        while len(runs) > 1 and runs[-2][0] >= runs[-1][0]:
            middle, size = runs.pop()
            earlier, held = runs[-1]
            runs[-1] = [(earlier * held + middle * size) / (held + size), held + size]
    last = high - (count - 1) * gap
    found = [0.0] * count
    place = 0
    for middle, size in runs:
        for _ in range(int(size)):
            found[order[place]] = min(max(middle, low), last) + place * gap
            place += 1
    return found


# How long after the last step of a window resize a chart draws its picture again in full.
RESIZE_SETTLE_MS: Final = 150
# How many exports or screenshots want every picture whole now (see ``whole_pictures``).
_WHOLE_PICTURES = [0]


@contextmanager
def whole_pictures() -> Iterator[None]:
    """Every chart's picture drawn whole at once (an export or a screenshot), never finished
    over the next turns of the event loop."""

    _WHOLE_PICTURES[0] += 1
    try:
        yield
    finally:
        _WHOLE_PICTURES[0] -= 1


# ---- the base chart -----------------------------------------------------------------------------
class GenreChart(QWidget):
    """What every chart of the section shares: hover, tooltip, keyboard, selection, picks."""

    # (pick, additive): a click (additive: Ctrl+click or Space).
    picked = Signal(object, bool)
    # A pick to open now (Enter, a double-click when a plain click selects).
    opened = Signal(object)
    # Esc with marks selected.
    clear_requested = Signal()
    # Enter with marks selected: open the selection (as Show N tracks does).
    open_selection_requested = Signal()
    # 0.8.64: the years a drag went across (first, last), and "back one step" (Esc with nothing
    # selected, a double-click on empty space).
    zoom_requested = Signal(int, int)
    zoom_back_requested = Signal()

    title = msg.GTIME_GENRES_OVER.text

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresChart")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._targets: list[Target] = []
        self._hover: int | None = None
        self._focus = 0
        self._selected: frozenset[PickKey] = frozenset()
        self._plain_click_selects = False
        self._measure = "tracks"
        self._preferred = 0
        self._available = 0
        self._pick_cache: dict[tuple[str, int], Pick | None] = {}
        self._idle: QPixmap | None = None
        self._idle_key: tuple[object, ...] = ()
        self._held = 0
        self._held_layout = False
        # A resize lays out once, before the next paint, input or turn of the event loop.
        self._resized_pending = False
        # While the window is being resized the idle picture is drawn scaled; it is drawn again
        # once the size has settled (one full paint, not one per step of the drag).
        self._idle_resizing = False
        self._idle_settle: QTimer | None = None
        # The idle picture's drawing still to come (each a later turn of the event loop), and
        # whether the picture being drawn may leave some for later.
        self._rest: list[Callable[[QPainter], None]] = []
        self._splitting = False
        self.relayouts = 0
        self.paints = 0
        # 0.8.64 (review T1016g): why the figure can't be drawn now (its plays couldn't be
        # read), shown in place of the chart's own empty text ("": none).
        self._unavailable = ""
        # The drag-zoom: allowed here, where it started (and the plot and columns under it),
        # where it is now and whether it moved far enough to be one.
        self._zoomable = False
        self._drag_from: QPointF | None = None
        self._drag_frame: tuple[QRectF, list[ZoomColumn]] | None = None
        self._drag_to: QPointF | None = None
        self._dragging = False

    # -- what subclasses give ---------------------------------------------------------------------
    def has_figure(self) -> bool:
        return False

    def empty_text(self) -> str:
        return msg.GTIME_NOTHING()

    def set_unavailable(self, note: str) -> None:
        """0.8.64 (review T1016g): the figure's plays couldn't be read (``note`` says so; ""
        when they could): the empty chart says that rather than its own empty text."""

        if note != self._unavailable:
            self._unavailable = note
            self.update()

    def _relayout(self) -> None:
        self._targets = []

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        return

    def tooltip_html(self, index: int) -> str:
        return ""

    def table_model(self) -> TableModel:
        return TableModel((), (), ())

    def redrawn_picks(self, wanted: Sequence[Pick]) -> Iterator[Pick]:
        """The drawn figure's own picks a selection made before it was redrawn can become
        (``wanted``: the selected ones)."""

        for row in self.table_model().picks:
            for pick in row:
                if pick is not None:
                    yield pick

    @property
    def legend_below(self) -> bool:
        """Whether the legend below the chart shows ``legend_entries`` (no: the chart names its
        marks where they stand, and only its table wears their swatches)."""

        return True

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        return []

    def legend_patterns(self) -> dict[str, str]:
        """Each legend entry's pattern (fills, legends and tables), by its words."""

        return {}

    def describe(self) -> str:
        return ""

    def zoom_columns(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        """The plot under ``position`` and its time columns (x, first and last year), for a
        drag-zoom; None where the chart has no year axis there."""

        return None

    # A chart with years across (0.8.64): a drag across it zooms the year range.
    time_axis = False

    def set_zoomable(self, zoomable: bool) -> None:
        """Let a drag zoom (and Esc or a double-click on empty space go back), on a chart with
        years across."""

        self._zoomable = zoomable and self.time_axis
        if not self._zoomable:
            self._cancel_drag()

    def zoomable(self) -> bool:
        return self._zoomable

    def dragging(self) -> bool:
        return self._dragging

    def _zoom_frame(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        if not self._zoomable or not self.has_figure():
            return None
        found = self.zoom_columns(position)
        if found is None or not found[1]:
            return None
        plot = found[0]
        # The plot and the axis under it (a drag along the axis labels zooms too).
        area = QRectF(plot.left() - 6, plot.top() - 6, plot.width() + 12, self.height())
        return found if area.contains(position) else None

    def zoom_years(self, start_x: float, end_x: float) -> tuple[int, int] | None:
        """The years of the columns between two x positions (the nearest at each end)."""

        frame = self._drag_frame
        if frame is None:
            return None
        columns = frame[1]
        low, high = sorted((start_x, end_x))
        inside = [column for column in columns if low <= column[0] <= high]
        if not inside:
            nearest = min(columns, key=lambda column: abs(column[0] - (low + high) / 2))
            inside = [nearest]
        return min(column[1] for column in inside), max(column[2] for column in inside)

    def _cancel_drag(self) -> None:
        dragging = self._dragging
        self._drag_from = None
        self._drag_frame = None
        self._drag_to = None
        self._dragging = False
        if dragging:
            self.update()

    def _paint_drag(self, painter: QPainter, tokens: dict[str, str]) -> None:
        """The years being dragged over: a shaded band, outlined, with its years written."""

        if not self._dragging or self._drag_from is None or self._drag_to is None:
            return
        frame = self._drag_frame
        if frame is None:
            return
        plot = frame[0]
        low, high = sorted((self._drag_from.x(), self._drag_to.x()))
        low, high = max(low, plot.left()), min(high, plot.right())
        band = QRectF(low, plot.top(), max(1.0, high - low), plot.height())
        focus = QColor(tokens["focus"])
        painter.save()
        painter.fillRect(band, faded(focus, 0.16))
        painter.setPen(QPen(focus, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(band)
        years = self.zoom_years(self._drag_from.x(), self._drag_to.x())
        if years is not None:
            first, last = years
            text = msg.GTIME_SPAN(first=str(first), last=str(last)) if first != last else str(first)
            painter.setFont(self._small_font())
            metrics = QFontMetricsF(painter.font())
            width = metrics.horizontalAdvance(text) + 12
            left = min(max(band.center().x() - width / 2, 0.0), self.width() - width)
            label = QRectF(left, plot.top() + 4, width, metrics.height() + 4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens["surface"]))
            painter.drawRoundedRect(label, 4, 4)
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(label, int(Qt.AlignmentFlag.AlignCenter), text)
        painter.restore()

    def preferred_height(self) -> int:
        return round(self._line() * 3)

    def set_available_height(self, height: int) -> None:
        """The height the view's panel offers (the time charts fill it, up to an aspect)."""

        if height != self._available:
            self._available = max(0, height)
            self._relayout_now()
            self.updateGeometry()

    def _filled(self, base: float, aspect: float = 0.62) -> int:
        """``base`` grown to the panel's free height, never taller than ``aspect`` of the width
        (a tall window does not stretch a chart absurdly), never shorter than ``base``."""

        if self._available <= 0:
            return round(base)
        return round(max(base, min(float(self._available), max(base, self.width() * aspect))))

    # -- shared -----------------------------------------------------------------------------------
    def _metrics(self) -> QFontMetricsF:
        return QFontMetricsF(self.font())

    def _line(self) -> float:
        return self._metrics().height()

    def _scale(self) -> float:
        return max(0.8, self._line() / 16.0)

    def _small_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, self.font().pointSizeF() * 0.9))
        return font

    def colours(self, families: tuple[str, ...]) -> FamilyColours:
        return FamilyColours(families, theme_of(self))

    def sizeHint(self) -> QSize:
        return QSize(640, self.preferred_height())

    def minimumSizeHint(self) -> QSize:
        return QSize(280, self.preferred_height())

    def targets(self) -> list[Target]:
        self._ensure_layout()
        return list(self._targets)

    def set_plain_click_selects(self, selects: bool) -> None:
        self._plain_click_selects = selects

    def set_selected_keys(self, keys: frozenset[PickKey]) -> None:
        if keys != self._selected:
            self._selected = keys
            self._announce()
            self.update()

    def selected_keys(self) -> frozenset[PickKey]:
        return self._selected

    def _cell_pick(self, timeline: GenreTimeline, series: GenreSeries, period: int) -> Pick | None:
        # A figure's picks are made once (a resize lays out again, with the same picks).
        key = (series.key, period)
        if key not in self._pick_cache:
            self._pick_cache[key] = cell_pick(timeline, series, period)
        return self._pick_cache[key]

    def _figure_changed(self) -> None:
        self._pick_cache = {}
        self._hover = None
        self._focus = 0
        self._relayout_now()
        self.updateGeometry()
        self._announce()
        self.update()

    @contextmanager
    def layout_held(self) -> Iterator[None]:
        """Lay out once, at the end, at the size the chart then has. Applying a figure also sets
        its note, legend and the panel's free height: each resized the chart, and each resize
        laid it out again (six layouts of 60 ms for one stream on production)."""

        self._held += 1
        try:
            yield
        finally:
            self._held -= 1
            if not self._held and self._held_layout:
                self._held_layout = False
                self._relayout_now()
                self._announce()
                self.update()

    def _relayout_now(self) -> None:
        if self._held:
            self._held_layout = True
            return
        self._resized_pending = False
        self.relayouts += 1
        self._relayout()
        self._focus = min(self._focus, max(0, len(self._targets) - 1))
        wanted = self.preferred_height()
        if wanted != self._preferred:
            # The height follows the layout (rows that wrap, covers that stagger).
            self._preferred = wanted
            self.updateGeometry()

    def _selected_labels(self) -> list[str]:
        return [
            target.pick.display_label or target.pick.label
            for target in self._targets
            if target.pick is not None and target.pick.key in self._selected
        ]

    def _announce(self) -> None:
        self.setAccessibleName(msg.GTIME_GENRES_OVER() if type(self) is GenreChart else self.title)
        text = self.describe()
        picked = self._selected_labels() if self._selected else []
        if picked:
            text += " " + msg.GTIME_PICKED(count=len(picked), names=", ".join(picked[:DESCRIBED]))
        self.setAccessibleDescription(text)

    def _is_selected(self, target: Target) -> bool:
        return target.pick is not None and target.pick.key in self._selected

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.cache_idle_picture and self._idle is not None and event.oldSize().isValid():
            if self._idle_settle is None:
                self._idle_settle = QTimer(self)
                self._idle_settle.setSingleShot(True)
                self._idle_settle.setInterval(RESIZE_SETTLE_MS)
                self._idle_settle.timeout.connect(self._idle_settled)
            self._idle_resizing = True
            self._idle_settle.start()
        self._resized()

    def _idle_settled(self) -> None:
        self._idle_resizing = False
        self.update()

    def _resized(self) -> None:
        """Lay out at the new size once: Qt's layouts resize a chart two or three times while a
        figure, its note and its legend settle, and each resize laid it out again. The layout
        waits for the next paint, input event or turn of the event loop, whichever comes first."""

        if self._held:
            self._held_layout = True
            return
        if not self._resized_pending:
            self._resized_pending = True
            QTimer.singleShot(0, self, self._ensure_layout)

    def _ensure_layout(self) -> None:
        if self._resized_pending:
            self._relayout_now()
            self.update()

    _LAID_OUT_FIRST: frozenset[QEvent.Type] = frozenset(
        {
            QEvent.Type.Paint,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.KeyPress,
            QEvent.Type.ToolTip,
            QEvent.Type.HoverMove,
        }
    )

    def event(self, event: QEvent) -> bool:
        # (Events come while the base class is set up, before this chart's attributes exist.)
        if getattr(self, "_resized_pending", False) and event.type() in self._LAID_OUT_FIRST:
            self._relayout_now()
        return super().event(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.PaletteChange,
        }:
            self._relayout_now()
            self.updateGeometry()

    def paintEvent(self, event: QPaintEvent) -> None:
        self.paints += 1
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            tokens = tokens_of(self)
            if not self.has_figure():
                painter.setPen(QColor(tokens["muted"]))
                painter.drawText(
                    QRectF(self.rect()).adjusted(4, 0, -4, 0),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                    | int(Qt.TextFlag.TextWordWrap),
                    self._unavailable or self.empty_text(),
                )
                return
            if self.cache_idle_picture:
                self._paint_from_idle_picture(painter, tokens)
            else:
                self._paint(painter, tokens)
            self._paint_drag(painter, tokens)
            if self.hasFocus() and self._targets:
                target = self._targets[self._focus]
                painter.setPen(QPen(QColor(tokens["focus"]), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(self._focus_rect(target), 4, 4)

    def _target_rect(self, target: Target) -> QRectF:
        """A hit area in pixels. Large grids can keep targets in row and column units."""
        return target.rect

    def _focus_rect(self, target: Target) -> QRectF:
        return self._target_rect(target).adjusted(-2, -2, 2, 2)

    # A chart whose hover only adds a crosshair and markers keeps its idle picture (no hover)
    # until its layout, selection, focus or theme changes, and draws the hover over it.
    cache_idle_picture = False

    def _paint_hover(self, painter: QPainter, tokens: dict[str, str]) -> None:
        return

    def _paint_from_idle_picture(self, painter: QPainter, tokens: dict[str, str]) -> None:
        ratio = self.devicePixelRatioF()
        key = (
            self.width(),
            self.height(),
            self._selected,
            tokens["surface"],
            ratio,
            id(getattr(self, "_figure", None)),
            getattr(self, "_chosen", None),
            self.hasFocus(),
            self._focus,
        )
        if self._idle is not None and self._idle_key != key and self._idle_resizing:
            painter.drawPixmap(self.rect(), self._idle)
            return
        if _WHOLE_PICTURES[0] and self._rest and self._idle_key == key:
            self.finish_picture()
        if self._idle is None or self._idle_key != key:
            picture = QPixmap(
                max(1, round(self.width() * ratio)),
                max(1, round(self.height() * ratio)),
            )
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            layer = QPainter(picture)
            layer.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            layer.setFont(self.font())
            hover, crosshair = self._hover, getattr(self, "_crosshair", None)
            self._hover = None
            if hasattr(self, "_crosshair"):
                self._crosshair = None
            self._rest = []
            self._splitting = not _WHOLE_PICTURES[0]
            try:
                self._paint(layer, tokens)
            finally:
                self._splitting = False
                self._hover = hover
                if hasattr(self, "_crosshair"):
                    self._crosshair = crosshair
            layer.end()
            self._idle = picture
            self._idle_key = key
            if self._rest:
                QTimer.singleShot(0, self, self._paint_rest)
        painter.drawPixmap(0, 0, self._idle)
        self._paint_hover(painter, tokens)

    def _later(self, painter: QPainter, step: Callable[[QPainter], None]) -> None:
        """Draw ``step`` onto the idle picture at the next turn of the event loop (each turn
        stays short), or now when the picture must be whole (an export, a direct paint)."""

        if self._splitting:
            self._rest.append(step)
        else:
            step(painter)

    def _paint_rest(self) -> None:
        if not self._rest or self._idle is None:
            return
        step = self._rest.pop(0)
        self._draw_on_idle(step)
        if self._rest:
            QTimer.singleShot(0, self, self._paint_rest)
        self.update()

    def finish_picture(self) -> None:
        """Draw what the idle picture still waits for, now."""

        while self._rest and self._idle is not None:
            self._draw_on_idle(self._rest.pop(0))

    def _draw_on_idle(self, step: Callable[[QPainter], None]) -> None:
        if self._idle is None:
            return
        layer = QPainter(self._idle)
        layer.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        layer.setFont(self.font())
        try:
            step(layer)
        finally:
            layer.end()

    def _paint_selected(self, painter: QPainter, tokens: dict[str, str], rect: QRectF) -> None:
        """A selected mark: a 2 px ``text`` outline with a 2 px ``surface`` gap inside it (never
        a hatch: in these views a hatch is a family's pattern)."""

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(tokens["surface"]), 2))
        painter.drawRect(rect.adjusted(1, 1, -1, -1))
        painter.setPen(QPen(QColor(tokens["text"]), 2))
        painter.drawRect(rect.adjusted(-1, -1, 1, 1))

    def _dimmed(self) -> bool:
        """Something is selected here: the marks not selected drop to 45 %."""

        return any(self._is_selected(target) for target in self._targets)

    def _paint_selected_dot(
        self, painter: QPainter, tokens: dict[str, str], centre: QPointF
    ) -> None:
        ink = QColor(tokens["text"])
        painter.setPen(QPen(ink, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(centre, 8.0, 8.0)

    def _target_at(self, position: QPointF) -> int | None:
        for index, target in enumerate(self._targets):
            if target.rect.contains(position):
                return index
        return None

    def _hover_changed(self, position: QPointF) -> None:
        return

    def _pointer_tooltip(self, index: int, position: QPointF) -> str:
        return self.tooltip_html(index)

    def _actions_text(self, pick: Pick | None) -> list[str]:
        if pick is None:
            return []
        if self._plain_click_selects:
            return [msg.GTIME_SELECT(modifier=SELECT_MODIFIER)]
        return [
            msg.GTIME_OPEN_MARK(tracks=msg.GTIME_N_TRACKS(n=pick.tracks)),
            msg.GTIME_SELECT_MARK(modifier=SELECT_MODIFIER),
        ]

    def _caption_tooltip(self, position: QPointF) -> str:
        """Full text for chart captions that may need elision on narrow screens."""
        return ""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            frame = self._zoom_frame(event.position())
            self._drag_from = event.position() if frame is not None else None
            self._drag_frame = frame
            self._drag_to = None
            self._dragging = False
            # Taken here, so the move and the release come back to this chart.
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if self._drag_from is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if not self._dragging and abs(position.x() - self._drag_from.x()) >= ZOOM_DRAG_PIXELS:
                self._dragging = True
                self._hover = None
                QToolTip.hideText()
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            if self._dragging:
                self._drag_to = position
                self.update()
                event.accept()
                return
        index = self._target_at(position)
        self._hover_changed(position)
        if index != self._hover:
            self._hover = index
            self.update()
        if index is None:
            caption = self._caption_tooltip(position) if viewing_draft() else ""
            if caption:
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    f"<span>{html.escape(caption)}</span>",
                    self,
                )
            else:
                QToolTip.hideText()
            self.unsetCursor()
        else:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                self._pointer_tooltip(index, position),
                self,
            )
            if self._targets[index].pick is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover = None
        self._hover_changed(QPointF(-1, -1))
        QToolTip.hideText()
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            start = self._drag_from
            years = None if start is None else self.zoom_years(start.x(), event.position().x())
            self._cancel_drag()
            self.unsetCursor()
            if years is not None:
                self.zoom_requested.emit(*years)
            event.accept()
            return
        self._cancel_drag()
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._target_at(event.position())
            if index is not None:
                self._focus = index
                pick = self._targets[index].pick
                if pick is not None:
                    additive = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                    self.picked.emit(pick, additive)
                    self.update()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._target_at(event.position())
            pick = None if index is None else self._targets[index].pick
            if pick is not None and self._plain_click_selects:
                self.opened.emit(pick)
                event.accept()
                return
            if index is None and self._zoomable:
                # A double-click on empty space: back one step.
                self.zoom_back_requested.emit()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def _move_focus(self, key: int) -> int | None:
        """The target the arrow ``key`` moves to (rows and columns where the chart has them)."""

        if not self._targets:
            return None
        current = self._targets[self._focus]
        if key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            step = -1 if key == Qt.Key.Key_Left else 1
            same = [i for i, t in enumerate(self._targets) if t.row == current.row]
            position = same.index(self._focus) if self._focus in same else 0
            return same[max(0, min(len(same) - 1, position + step))]
        if key in {Qt.Key.Key_Up, Qt.Key.Key_Down}:
            step = -1 if key == Qt.Key.Key_Up else 1
            rows = sorted({t.row for t in self._targets})
            row_index = rows.index(current.row) + step
            if not 0 <= row_index < len(rows):
                return self._focus
            wanted = rows[row_index]
            candidates = [i for i, t in enumerate(self._targets) if t.row == wanted]
            return min(candidates, key=lambda i: abs(self._targets[i].column - current.column))
        return None

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._dragging:
            self._cancel_drag()
            self.unsetCursor()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and not self._selected and self._zoomable:
            # Nothing selected: Esc goes back one step of the year range.
            QToolTip.hideText()
            self.zoom_back_requested.emit()
            event.accept()
            return
        if not self._targets:
            super().keyPressEvent(event)
            return
        key = event.key()
        moved = self._move_focus(key)
        if moved is not None:
            self._focus = moved
        elif key == Qt.Key.Key_Home:
            self._focus = 0
        elif key == Qt.Key.Key_End:
            self._focus = len(self._targets) - 1
        elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            pick = self._targets[self._focus].pick
            if self._selected:
                self.open_selection_requested.emit()
            elif pick is not None:
                self.opened.emit(pick)
            event.accept()
            return
        elif key == Qt.Key.Key_Space:
            pick = self._targets[self._focus].pick
            if pick is not None:
                self.picked.emit(pick, True)
            self._show_focus_tip()
            event.accept()
            return
        elif key == Qt.Key.Key_Escape and self._selected:
            self.clear_requested.emit()
            event.accept()
            return
        elif key == Qt.Key.Key_Escape and QToolTip.isVisible():
            QToolTip.hideText()
            event.accept()
            return
        else:
            super().keyPressEvent(event)
            return
        self._show_focus_tip()
        self.update()
        event.accept()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self._show_focus_tip()
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        QToolTip.hideText()
        self.update()

    def focus_index(self) -> int:
        return self._focus

    def _show_focus_tip(self) -> None:
        if not self._targets or not self.isVisible():
            return
        target = self._targets[self._focus]
        QToolTip.showText(
            self.mapToGlobal(self._target_rect(target).center().toPoint()),
            self.tooltip_html(self._focus),
            self,
        )

    def _paint_grid_x(
        self,
        painter: QPainter,
        tokens: dict[str, str],
        plot: QRectF,
        positions: Sequence[tuple[float, str]],
    ) -> None:
        """Recessive vertical gridlines at the named periods (under the marks)."""

        painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
        for x, _text in positions:
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

    def _paint_axis_x(
        self,
        painter: QPainter,
        tokens: dict[str, str],
        plot: QRectF,
        positions: Sequence[tuple[float, str]],
        *,
        grid: bool = True,
    ) -> None:
        """Period labels under the plot (and, unless drawn already, their gridlines)."""

        if grid:
            self._paint_grid_x(painter, tokens, plot, positions)
        painter.setFont(self._small_font())
        metrics = QFontMetricsF(painter.font())
        last_right = -1e9
        for x, text in positions:
            width = metrics.horizontalAdvance(text)
            left = min(max(x - width / 2, 0.0), self.width() - width)
            if left <= last_right + 6:
                continue
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(
                QRectF(left, plot.bottom() + 4, width + 2, metrics.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                text,
            )
            last_right = left + width
        painter.setFont(self.font())


def time_columns(timeline: GenreTimeline, xs: Sequence[float]) -> list[ZoomColumn]:
    """Each period's x and the years it covers (a decade: its ten; a month: its year)."""

    found: list[ZoomColumn] = []
    for x, period in zip(xs, timeline.periods, strict=False):
        years = period.years(timeline.grain)
        if years is not None:
            found.append((x, years[0], years[1]))
    return found


def period_ticks(
    timeline: GenreTimeline, xs: Sequence[float], room: float
) -> list[tuple[float, str]]:
    """Which periods name themselves under a time axis: decades for years, else every k-th."""

    periods = timeline.periods
    if not periods:
        return []
    years = all(period.key.isdigit() and len(period.key) == 4 for period in periods)
    if years and len(periods) > 12:
        # A zoomed range (0.8.64) names every fifth year; a long one every tenth or twentieth.
        step_years = 5 if len(periods) <= 30 else 10 if len(periods) <= 90 else 20
        chosen = [i for i, period in enumerate(periods) if period.order % step_years == 0]
        return [(xs[i], periods[i].label) for i in chosen]
    spacing = (xs[-1] - xs[0]) / max(1, len(periods) - 1) if len(periods) > 1 else room
    every = max(1, math.ceil(room / max(1.0, spacing)))
    return [(xs[i], periods[i].label) for i in range(0, len(periods), every)]


# ---- streamgraph and 100 % stacked area ---------------------------------------------------------
@dataclass(frozen=True, slots=True)
class StreamFigure:
    timeline: GenreTimeline
    layout: StackLayout
    # Each series' band in the unit square, and its top edge (the seam between it and the band
    # above it): made on the worker; a layout places them.
    paths: tuple[QPainterPath, ...] = ()
    edges: tuple[QPainterPath, ...] = ()


def prepare_stream(timeline: GenreTimeline, mode: str) -> StreamFigure:
    """The stream (``wiggle``) or 100 % area (``expand``) figure: the largest genres kept, the
    rest in Other, stacked in colour order. Runs on a worker."""

    keep = FAMILY_SERIES if timeline.level == "families" else SUBGENRE_SERIES
    folded = fold_series(timeline, keep)
    layout = stack_layout(folded, "expand" if mode == "expand" else "wiggle")
    span = (layout.high - layout.low) or 1.0
    paths: list[QPainterPath] = []
    edges: list[QPainterPath] = []
    for i in range(0 if folded.empty else len(folded.series)):
        upper = [(layout.high - value) / span for value in layout.upper[i]]
        paths.append(unit_band(upper, [(layout.high - value) / span for value in layout.lower[i]]))
        edges.append(unit_line(upper))
    return StreamFigure(folded, layout, tuple(paths), tuple(edges))


def series_patterns(timeline: GenreTimeline, colours: FamilyColours) -> list[str]:
    """Each series' pattern: its family's (a family's styles share it); Other the hatch."""

    return [colours.pattern("" if item.other else item.family) for item in timeline.series]


def series_colours(timeline: GenreTimeline, colours: FamilyColours) -> list[QColor]:
    """Each series' colour: its family's; a family's subgenres beside one another alternate with
    a tint; Other in ``chart_other``."""

    result: list[QColor] = []
    previous_family = None
    tint = False
    for item in timeline.series:
        if item.other:
            result.append(colours.other())
            previous_family = None
            continue
        if timeline.level == "families" or item.depth == 0:
            result.append(colours.family(item.family))
            previous_family = None
            continue
        tint = not tint if item.family == previous_family else False
        result.append(colours.tinted(item.family, tint))
        previous_family = item.family
    return result


@dataclass(slots=True)
class _StreamLabel:
    series: int
    rect: QRectF
    text: str
    size: float


class StreamChart(GenreChart):
    """A streamgraph (``wiggle``) or a 100 % stacked area (``expand``) of genres over time."""

    time_axis = True

    def __init__(self, mode: str = "wiggle", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = "expand" if mode == "expand" else "wiggle"
        self.title = msg.GTIME_STREAMS_TITLE() if self.mode == "wiggle" else msg.GTIME_SHARE_TITLE()
        self._figure: StreamFigure | None = None
        self._plot = QRectF()
        self._xs: list[float] = []
        self._paths: list[QPainterPath] = []
        self._seams: list[QPainterPath] = []
        self._edges: list[tuple[list[float], list[float]]] = []
        self._labels: list[_StreamLabel] = []
        self._colours: list[QColor] = []
        self._patterns: list[str] = []
        self._inks: list[QColor] = []
        self._crosshair: int | None = None
        self._base: QPixmap | None = None
        self._base_key: tuple[object, ...] = ()
        self._label_metrics: dict[int, QFontMetricsF] = {}
        # Each name's width at each size tried (a resize tries the same ones again).
        self._label_widths: dict[tuple[int, str], float] = {}
        self._resizing = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(150)
        self._settle.timeout.connect(self._settled)

    def _settled(self) -> None:
        self._resizing = False
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        if self._base is not None:
            self._resizing = True
            self._settle.start()
        super().resizeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            # Another font: the names are measured again.
            self._label_metrics = {}
            self._label_widths = {}
        super().changeEvent(event)

    def set_figure(self, figure: StreamFigure | None) -> None:
        self._figure = figure
        self._measure = figure.timeline.measure if figure else "tracks"
        if figure is not None:
            # The figure says which: the stream (Counts) or the 100 % stack (Share).
            self.mode = "expand" if figure.layout.mode == "expand" else "wiggle"
            self.title = (
                msg.GTIME_STREAMS_TITLE() if self.mode == "wiggle" else msg.GTIME_SHARE_TITLE()
            )
        self._figure_changed()

    def _is_selected(self, target: Target) -> bool:
        return super()._is_selected(target) or cross_grain_selected(target, self._selected)

    @property
    def figure(self) -> StreamFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.timeline.empty

    def empty_text(self) -> str:
        figure = self._figure
        if figure is not None and figure.timeline.note:
            return figure.timeline.display_note
        return msg.GTIME_NO_GENRES()

    def preferred_height(self) -> int:
        # At the narrow desktop width the controls need an extra row. Leave room
        # for the legend and year labels while keeping a usable minimum plot.
        base = self._line() * (GEOMETRY.plot_lines + 2) + 12
        if self._available:
            base = min(base, max(self._line() * 8, self._available))
        return self._filled(base)

    def labels(self) -> list[tuple[str, QRectF]]:
        return [(label.text, QRectF(label.rect)) for label in self._labels]

    def _relayout(self) -> None:
        self._targets = []
        self._paths = []
        self._seams = []
        self._edges = []
        self._labels = []
        figure = self._figure
        if figure is None or figure.timeline.empty or self.width() <= 0:
            return
        timeline, layout = figure.timeline, figure.layout
        line = self._line()
        left = 8.0
        if self.mode == "expand":
            left = self._metrics().horizontalAdvance("100%") + 12
        plot = QRectF(
            left,
            6,
            max(10.0, self.width() - left - 10),
            self.height() - line * 1.6 - 12,
        )
        self._plot = plot
        periods = len(timeline.periods)
        if periods == 1:
            xs = [plot.center().x()]
        else:
            xs = [plot.left() + plot.width() * j / (periods - 1) for j in range(periods)]
        self._xs = xs
        span = layout.high - layout.low

        def y_of(value: float) -> float:
            return plot.bottom() - (value - layout.low) / span * plot.height()

        family_colours = self.colours(timeline.families)
        self._colours = series_colours(timeline, family_colours)
        self._patterns = series_patterns(timeline, family_colours)
        self._inks = [
            family_colours.ink("" if item.other else item.family) for item in timeline.series
        ]
        given = len(figure.paths) == len(timeline.series) == len(figure.edges)
        self._seams = []
        for i in range(len(timeline.series)):
            upper = [y_of(value) for value in layout.upper[i]]
            lower = [y_of(value) for value in layout.lower[i]]
            self._edges.append((upper, lower))
            if given:
                self._paths.append(placed(figure.paths[i], plot))
                self._seams.append(placed(figure.edges[i], plot))
                continue
            crest = [QPointF(x, y) for x, y in zip(xs, upper, strict=True)]
            self._paths.append(
                band_path(crest, [QPointF(x, y) for x, y in zip(xs, lower, strict=True)])
            )
            self._seams.append(line_path(crest))
        # Hit targets: each genre in each period, a column of the period's width.
        half = (xs[1] - xs[0]) / 2 if periods > 1 else plot.width() / 2
        for j in range(periods):
            for i, item in enumerate(timeline.series):
                upper, lower = self._edges[i]
                top, bottom = upper[j], lower[j]
                if bottom - top < 0.5 and item.values[j] <= 0:
                    continue
                height = max(bottom - top, 2.0)
                rect = QRectF(xs[j] - half, top, half * 2, height)
                self._targets.append(
                    Target(
                        self._cell_pick(timeline, item, j),
                        rect,
                        row=i,
                        column=j,
                        centre=QPointF(xs[j], (top + bottom) / 2),
                    )
                )
        self._place_labels()

    def _place_labels(self) -> None:
        """Name each genre inside its stream where the name fits: as large as the stream allows
        (between the stream-label bounds), at its thickest stretch, nudged sideways or shrunk
        until it sits inside the stream without touching another name."""

        figure = self._figure
        if figure is None:
            return
        timeline, layout = figure.timeline, figure.layout
        base = QFontMetricsF(self.font()).ascent()
        smallest = base * GEOMETRY.stream_label_min
        placed: list[QRectF] = []
        for i, item in enumerate(timeline.series):
            upper, lower = self._edges[i]
            found = None
            for anchor in layout.anchors[i][:4]:
                thickness = lower[anchor] - upper[anchor]
                pixels = min(base * GEOMETRY.stream_label_max, thickness * 0.55)
                while found is None and pixels >= smallest:
                    found = self._label_at(i, _series_name(item), anchor, pixels, placed)
                    pixels *= 0.85
                if found is not None:
                    break
            if found is not None:
                placed.append(found.rect)
                self._labels.append(found)

    def _label_at(
        self,
        series: int,
        text: str,
        anchor: int,
        pixels: float,
        placed: Sequence[QRectF],
    ) -> _StreamLabel | None:
        size = max(6, round(pixels))
        metrics = self._label_metrics.get(size)
        if metrics is None:
            font = QFont(self.font())
            font.setPixelSize(size)
            metrics = QFontMetricsF(font)
            self._label_metrics[size] = metrics
        width = self._label_widths.get((size, text))
        if width is None:
            width = metrics.horizontalAdvance(text) + 4
            self._label_widths[(size, text)] = width
        height = metrics.ascent() * 0.92 + metrics.descent() * 0.4
        for shift in (0.0, -0.3, 0.3, -0.6, 0.6):
            centre_x = min(
                max(self._xs[anchor] + width * shift, self._plot.left() + width / 2 + 2),
                self._plot.right() - width / 2 - 2,
            )
            if not self._fits(series, centre_x, width, height):
                continue
            centre_y = self._middle_at(series, centre_x)
            rect = QRectF(centre_x - width / 2, centre_y - height / 2, width, height)
            if any(rect.intersects(other) for other in placed):
                continue
            return _StreamLabel(series, rect, text, float(size))
        return None

    def _edge_at(self, edge: Sequence[float], x: float) -> float:
        xs = self._xs
        if len(xs) == 1:
            return edge[0]
        position = (x - xs[0]) / (xs[-1] - xs[0]) * (len(xs) - 1)
        index = max(0, min(len(xs) - 2, int(position)))
        fraction = min(1.0, max(0.0, position - index))
        return edge[index] * (1 - fraction) + edge[index + 1] * fraction

    def _middle_at(self, series: int, x: float) -> float:
        upper, lower = self._edges[series]
        return (self._edge_at(upper, x) + self._edge_at(lower, x)) / 2

    def _fits(self, series: int, centre_x: float, width: float, height: float) -> bool:
        upper, lower = self._edges[series]
        middle = self._middle_at(series, centre_x)
        for step in range(7):
            x = centre_x - width / 2 + width * step / 6
            top, bottom = self._edge_at(upper, x), self._edge_at(lower, x)
            if top > middle - height / 2 + 2 or bottom < middle + height / 2 - 2:
                return False
        return True

    def _hover_changed(self, position: QPointF) -> None:
        if not self._plot.contains(position) or not self._xs:
            crosshair = None
        else:
            crosshair = min(range(len(self._xs)), key=lambda j: abs(self._xs[j] - position.x()))
        if crosshair != self._crosshair:
            self._crosshair = crosshair
            self.update()

    def _target_at(self, position: QPointF) -> int | None:
        if not self._plot.adjusted(-4, -4, 4, 4).contains(position) or not self._xs:
            return None
        # The genre under the pointer at its x (the curves, not the columns' straight tops).
        figure = self._figure
        if figure is None:
            return None
        column = min(range(len(self._xs)), key=lambda j: abs(self._xs[j] - position.x()))
        for index, target in enumerate(self._targets):
            if target.column != column:
                continue
            upper, lower = self._edges[target.row]
            top = self._edge_at(upper, position.x())
            bottom = self._edge_at(lower, position.x())
            if top - 1 <= position.y() <= bottom + 1:
                return index
        return None

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        ratio = self.devicePixelRatioF()
        key = (
            self.width(),
            self.height(),
            self._selected,
            tokens["surface"],
            ratio,
            id(self._figure),
        )
        if self._base is not None and self._base_key != key and self._resizing:
            # While the window is being resized: the last picture, scaled; the streams are drawn
            # again once the size settles (one repaint, not one per step).
            painter.drawPixmap(self.rect(), self._base)
            return
        if self._base is None or self._base_key != key:
            base = QPixmap(
                max(1, round(self.width() * ratio)),
                max(1, round(self.height() * ratio)),
            )
            base.setDevicePixelRatio(ratio)
            base.fill(Qt.GlobalColor.transparent)
            layer = QPainter(base)
            layer.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            layer.setFont(self.font())
            self._paint_base(layer, tokens)
            layer.end()
            self._base = base
            self._base_key = key
        painter.drawPixmap(0, 0, self._base)
        plot = self._plot
        if self._hover is not None:
            # The hovered stream outlined (the picture under it stays as it is).
            row = self._targets[self._hover].row
            painter.strokePath(self._paths[row], QPen(QColor(tokens["text"]), 1.5))
        if self._crosshair is not None or (self.hasFocus() and self._targets):
            column = (
                self._crosshair
                if self._crosshair is not None
                else self._targets[self._focus].column
            )
            x = self._xs[column]
            painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

    def _paint_base(self, painter: QPainter, tokens: dict[str, str]) -> None:
        """The streams, their names, the grid and the selection: kept as a picture until the
        layout, the selection or the theme changes (a hover only draws over it)."""

        figure = self._figure
        if figure is None:
            return
        timeline = figure.timeline
        surface = QColor(tokens["surface"])
        plot = self._plot
        if self.mode == "expand":
            painter.setFont(self._small_font())
            for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
                y = plot.bottom() - tick * plot.height()
                painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
                painter.setPen(QColor(tokens["muted"]))
                painter.drawText(
                    QRectF(0, y - 10, plot.left() - 6, 20),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    f"{tick * 100:.0f}%",
                )
            painter.setFont(self.font())
        ticks = period_ticks(timeline, self._xs, 48)
        self._paint_grid_x(painter, tokens, plot, ticks)
        seam = QPen(surface, GEOMETRY.seam)
        seam.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        selected = [target for target in self._targets if self._is_selected(target)]
        theme, scale = theme_of(self), self._scale()
        painter.setBrushOrigin(self._plot.topLeft())
        if selected:
            painter.setOpacity(DIM_SELECTED)
        for i, path in enumerate(self._paths):
            colour = QColor(self._colours[i])
            fill_patterned(painter, path, colour, self._patterns[i], theme, scale)
        # The seams: each boundary once (a band's top edge), not each band's whole outline (the
        # antialiased strokes were two thirds of the picture's cost).
        for edge in self._seams:
            painter.strokePath(edge, seam)
        painter.setOpacity(1.0)
        for target in selected:
            # The selected slice at full strength over the dimmed streams.
            painter.save()
            painter.setClipRect(target.rect.adjusted(0, -2000, 0, 2000))
            path = self._paths[target.row]
            fill_patterned(
                painter,
                path,
                QColor(self._colours[target.row]),
                self._patterns[target.row],
                theme,
                scale,
            )
            painter.strokePath(path, seam)
            painter.restore()
        for label in self._labels:
            font = QFont(self.font())
            font.setPixelSize(round(label.size))
            painter.setFont(font)
            painter.setPen(self._inks[label.series])
            painter.drawText(label.rect, int(Qt.AlignmentFlag.AlignCenter), label.text)
        painter.setFont(self.font())
        for target in self._targets:
            if self._is_selected(target):
                upper, lower = self._edges[target.row]
                rect = QRectF(
                    target.rect.left(),
                    upper[target.column],
                    target.rect.width(),
                    max(4.0, lower[target.column] - upper[target.column]),
                )
                self._paint_selected(painter, tokens, rect)
        self._paint_axis_x(painter, tokens, plot, ticks, grid=False)

    def _focus_rect(self, target: Target) -> QRectF:
        return QRectF(target.centre.x() - 4, target.rect.top() - 2, 8, target.rect.height() + 4)

    def zoom_columns(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        figure = self._figure
        if figure is None or not self._xs:
            return None
        return self._plot, time_columns(figure.timeline, self._xs)

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        timeline = figure.timeline
        item = timeline.series[target.row]
        period = target.column
        value = item.values[period]
        share = timeline.share(value, period)
        lines = [f"<b>{html.escape(counted_text(value, timeline.measure))}"]
        if share is not None:
            lines[0] += f" · {html.escape(share_text(share))}"
        lines[0] += "</b>"
        lines.append(
            f"{html.escape(_series_name(item))}, "
            f"{html.escape(timeline.periods[period].display_label)}"
        )
        whole = timeline.totals[period] if period < len(timeline.totals) else 0
        lines.append(
            html.escape(
                msg.GTIME_PERIOD_TOTAL(
                    amount=counted_text(whole, timeline.measure),
                    period=timeline.periods[period].display_label,
                )
            )
        )
        if item.other and item.members:
            names = ", ".join(name for name, _total in item.members[:6])
            more = len(item.members) - 6
            lines.append(
                html.escape(
                    msg.GTIME_AND(first=names, second=msg.GTIME_MORE(count=more))
                    if more > 0
                    else names
                )
            )
        if timeline.measure == "plays":
            for source, plays in item.source_plays(period):
                lines.append(
                    html.escape(
                        msg.GTIME_SOURCE_PLAYS(
                            source=source, amount=display_number(plays, decimals=0)
                        )
                    )
                )
        if timeline.measure != "tracks" and target.pick is not None:
            lines.append(html.escape(msg.GTIME_TOOLTIP_TRACKS(count=target.pick.tracks)))
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None or len(figure.timeline.series) < 2:
            return []
        colours = series_colours(figure.timeline, self.colours(figure.timeline.families))
        return [
            (_series_name(item), colours[i], False) for i, item in enumerate(figure.timeline.series)
        ]

    def legend_patterns(self) -> dict[str, str]:
        figure = self._figure
        if figure is None:
            return {}
        patterns = series_patterns(figure.timeline, self.colours(figure.timeline.families))
        return {_series_name(item): patterns[i] for i, item in enumerate(figure.timeline.series)}

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.timeline.empty:
            return self.empty_text()
        timeline = figure.timeline
        first, last = (
            timeline.periods[0].display_label,
            timeline.periods[-1].display_label,
        )
        ranked = sorted(timeline.series, key=lambda item: item.total, reverse=True)
        parts = [msg.GTIME_FROM_TO(count=len(timeline.series), first=first, last=last)]
        for item in ranked[:DESCRIBED]:
            peak = max(range(len(item.values)), key=lambda j: item.values[j])
            parts.append(
                msg.GTIME_MOST(
                    name=_series_name(item),
                    amount=counted_text(item.total, timeline.measure),
                    period=timeline.periods[peak].display_label,
                )
            )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        return timeline_table(figure.timeline, share=self.mode == "expand")


def timeline_table(timeline: GenreTimeline, *, share: bool = False) -> TableModel:
    """Periods down, genres across (each cell its count, or share), and each period's total."""

    headings = ("Period", *(item.label for item in timeline.series), "All genres")
    rows: list[tuple[tuple[str, float | str], ...]] = []
    picks: list[tuple[Pick | None, ...]] = []
    for j, period in enumerate(timeline.periods):
        cells: list[tuple[str, float | str]] = [(period.display_label, float(period.order))]
        row_picks: list[Pick | None] = [None]
        for item in timeline.series:
            value = item.values[j] if j < len(item.values) else 0.0
            if share:
                fraction = timeline.share(value, j) or 0.0
                cells.append((share_text(fraction), fraction))
            else:
                cells.append((display_number(value, decimals=0), float(value)))
            row_picks.append(cell_pick(timeline, item, j))
        total = timeline.totals[j] if j < len(timeline.totals) else 0.0
        cells.append((display_number(total, decimals=0), float(total)))
        row_picks.append(None)
        rows.append(tuple(cells))
        picks.append(tuple(row_picks))
    return TableModel(headings, tuple(rows), tuple(picks))


# ---- lifecycle lines ----------------------------------------------------------------------------
LIFECYCLE_DEFAULT: Final = 6
LIFECYCLE_MAX: Final = 40


# How many lines one turn of the event loop strokes (see ``LifecycleChart._paint``).
LINES_PER_TURN: Final = 3


def line_cap(style: Qt.PenStyle) -> Qt.PenCapStyle:
    """Round ends on a solid line; square-cut dashes (a round cap on every dash made a dashed
    line six times dearer to draw: 190 ms for six lines on production's 127 years)."""

    return Qt.PenCapStyle.RoundCap if style == Qt.PenStyle.SolidLine else Qt.PenCapStyle.FlatCap


_DASHES: Final[tuple[Qt.PenStyle, ...]] = (
    Qt.PenStyle.SolidLine,
    Qt.PenStyle.DashLine,
    Qt.PenStyle.DotLine,
    Qt.PenStyle.DashDotLine,
)


@dataclass(frozen=True, slots=True)
class LifecycleFigure:
    timeline: GenreTimeline
    # Each series' share of its period (0..1).
    shares: tuple[tuple[float, ...], ...]
    # The genres shown until the user picks: the largest few.
    default_keys: tuple[str, ...]
    # Each series' line in the unit square, y = 1 - share (made on the worker; a layout maps
    # it onto the plot's share scale).
    lines: tuple[QPainterPath, ...] = ()


def prepare_lifecycle(timeline: GenreTimeline) -> LifecycleFigure:
    """Each genre's share per period (the largest ``LIFECYCLE_MAX`` genres; Other left out: it
    is not a genre). Runs on a worker."""

    named = [item for item in timeline.series if not item.other]
    named.sort(key=lambda item: item.total, reverse=True)
    kept = named[:LIFECYCLE_MAX]
    order = {item.key: index for index, item in enumerate(timeline.series)}
    kept.sort(key=lambda item: order[item.key])
    trimmed = GenreTimeline(
        timeline.measure,
        timeline.basis,
        timeline.level,
        timeline.periods,
        tuple(kept),
        timeline.totals,
        timeline.families,
        timeline.family_labels,
        timeline.note,
    )
    shares = tuple(
        tuple(trimmed.share(value, j) or 0.0 for j, value in enumerate(item.values))
        for item in kept
    )
    ranked = sorted(kept, key=lambda item: item.total, reverse=True)
    lines = tuple(unit_line([1.0 - share for share in row]) for row in shares)
    return LifecycleFigure(
        trimmed, shares, tuple(item.key for item in ranked[:LIFECYCLE_DEFAULT]), lines
    )


class LifecycleChart(GenreChart):
    """Each chosen genre's share of its period over time, one line each."""

    time_axis = True

    title = msg.GTIME_LINES_TITLE.text
    cache_idle_picture = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GTIME_LINES_TITLE()
        self._figure: LifecycleFigure | None = None
        self._chosen: tuple[str, ...] = ()
        self._plot = QRectF()
        self._xs: list[float] = []
        self._points: dict[int, list[QPointF]] = {}
        self._lines: dict[int, QPainterPath] = {}
        self._ticks: list[float] = []
        self._top = 1.0
        self._crosshair: int | None = None
        self._end_labels: list[tuple[int, QRectF]] = []
        self._styles: dict[int, tuple[QColor, Qt.PenStyle]] = {}

    def set_figure(self, figure: LifecycleFigure | None, chosen: Sequence[str] = ()) -> None:
        self._figure = figure
        self._measure = figure.timeline.measure if figure else "tracks"
        keys = {item.key for item in figure.timeline.series} if figure else set()
        wanted = tuple(key for key in chosen if key in keys)
        self._chosen = wanted or (figure.default_keys if figure else ())
        self._figure_changed()

    def set_chosen(self, keys: Sequence[str]) -> None:
        self._chosen = tuple(keys)
        self._figure_changed()

    def chosen(self) -> tuple[str, ...]:
        return self._chosen

    @property
    def figure(self) -> LifecycleFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.timeline.empty and bool(self._chosen)

    def empty_text(self) -> str:
        if self._figure is not None and not self._chosen:
            return msg.GTIME_SELECT_GENRES()
        return msg.GTIME_NO_GENRES()

    def preferred_height(self) -> int:
        return self._filled(self._line() * (GEOMETRY.plot_lines - 2) + self._line() * 2 + 12)

    def _line_of(self, series: int, points: list[QPointF]) -> QPainterPath:
        found = self._lines.get(series)
        return found if found is not None else line_path(points)

    def _shown(self) -> list[int]:
        figure = self._figure
        if figure is None:
            return []
        wanted = set(self._chosen)
        return [i for i, item in enumerate(figure.timeline.series) if item.key in wanted]

    def _relayout(self) -> None:
        self._targets = []
        self._points = {}
        self._end_labels = []
        figure = self._figure
        shown = self._shown()
        if figure is None or not shown or self.width() <= 0:
            return
        timeline = figure.timeline
        metrics = self._metrics()
        top = max(max(figure.shares[i]) for i in shown) or 0.01
        ticks = nice_ticks(top * 100, 4)
        self._ticks = ticks
        self._top = ticks[-1] / 100 if ticks[-1] else 1.0
        label_room = min(
            self.width() * 0.22,
            max(metrics.horizontalAdvance(_series_name(timeline.series[i])) for i in shown) + 16,
        )
        left = metrics.horizontalAdvance(f"{ticks[-1]:.0f}%") + 12
        plot = QRectF(
            left,
            8,
            max(10.0, self.width() - left - label_room),
            self.height() - self._line() * 1.6 - 14,
        )
        self._plot = plot
        periods = len(timeline.periods)
        xs = (
            [plot.center().x()]
            if periods == 1
            else [plot.left() + plot.width() * j / (periods - 1) for j in range(periods)]
        )
        self._xs = xs
        colours = self.colours(timeline.families)
        seen: dict[str, int] = {}
        self._styles = {}
        self._lines = {}
        # The unit-square lines (y = 1 - share) onto the plot: share 0 at its bottom, the
        # scale's top at its top.
        rise = plot.height() / self._top
        onto = QTransform(plot.width(), 0, 0, rise, plot.left(), plot.bottom() - rise)
        given = len(figure.lines) == len(timeline.series)
        for i in shown:
            item = timeline.series[i]
            nth = seen.get(item.family, 0)
            seen[item.family] = nth + 1
            self._styles[i] = (colours.family(item.family), _DASHES[nth % len(_DASHES)])
            self._points[i] = [
                QPointF(xs[j], plot.bottom() - share / self._top * plot.height())
                for j, share in enumerate(figure.shares[i])
            ]
            self._lines[i] = onto.map(figure.lines[i]) if given else line_path(self._points[i])
        half = (xs[1] - xs[0]) / 2 if periods > 1 else 12.0
        reach = max(GEOMETRY.min_target / 2, half)
        for row, i in enumerate(shown):
            item = timeline.series[i]
            for j, point in enumerate(self._points[i]):
                rect = QRectF(point.x() - reach, point.y() - 8, reach * 2, 16)
                self._targets.append(
                    Target(
                        self._cell_pick(timeline, item, j),
                        rect,
                        row=row,
                        column=j,
                        centre=point,
                    )
                )
        # End labels at each line's last point, nudged apart.
        line = metrics.height()
        ends = sorted((self._points[i][-1].y(), i) for i in shown)
        last_bottom = -1e9
        for y, i in ends:
            top_y = max(y - line / 2, last_bottom + 1)
            rect = QRectF(plot.right() + 8, top_y, label_room - 10, line)
            self._end_labels.append((i, rect))
            last_bottom = rect.bottom()

    def zoom_columns(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        figure = self._figure
        if figure is None or not self._xs:
            return None
        return self._plot, time_columns(figure.timeline, self._xs)

    def _hover_changed(self, position: QPointF) -> None:
        if not self._plot.adjusted(-4, -4, 4, 4).contains(position) or not self._xs:
            crosshair = None
        else:
            crosshair = min(range(len(self._xs)), key=lambda j: abs(self._xs[j] - position.x()))
        if crosshair != self._crosshair:
            self._crosshair = crosshair
            self.update()

    def _target_at(self, position: QPointF) -> int | None:
        if not self._plot.adjusted(-6, -10, 6, 10).contains(position) or not self._xs:
            return None
        column = min(range(len(self._xs)), key=lambda j: abs(self._xs[j] - position.x()))
        best: tuple[float, int] | None = None
        for index, target in enumerate(self._targets):
            if target.column != column:
                continue
            distance = abs(target.centre.y() - position.y())
            if best is None or distance < best[0]:
                best = (distance, index)
        if best is None or best[0] > max(14.0, self._plot.height() * 0.08):
            return None
        return best[1]

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        timeline = figure.timeline
        plot = self._plot
        painter.setFont(self._small_font())
        for tick in self._ticks:
            y = plot.bottom() - (tick / 100) / self._top * plot.height()
            painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(
                QRectF(0, y - 10, plot.left() - 6, 20),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                f"{tick:.0f}%",
            )
        painter.setFont(self.font())
        ticks_x = period_ticks(timeline, self._xs, 48)
        self._paint_grid_x(painter, tokens, plot, ticks_x)
        # The lines: a long jagged line is dear to stroke (about 7 ms each on production's 127
        # years), so a few are drawn now and the rest over the next turns of the event loop,
        # each followed by the marks that sit on top of the lines.
        series = list(self._points)
        self._paint_lines(painter, tokens, series[:LINES_PER_TURN])
        for start in range(LINES_PER_TURN, len(series), LINES_PER_TURN):
            chunk = series[start : start + LINES_PER_TURN]

            def step(layer: QPainter, chunk: list[int] = chunk) -> None:
                self._paint_lines(layer, tokens, chunk)
                self._paint_marks(layer, tokens)

            self._later(painter, step)
        metrics = self._metrics()
        for i, rect in self._end_labels:
            painter.setPen(QColor(tokens["text2"]))
            text = metrics.elidedText(
                _series_name(timeline.series[i]),
                Qt.TextElideMode.ElideRight,
                rect.width(),
            )
            painter.drawText(
                rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
        self._paint_axis_x(painter, tokens, plot, ticks_x, grid=False)
        self._paint_marks(painter, tokens)

    def _paint_lines(self, painter: QPainter, tokens: dict[str, str], series: list[int]) -> None:
        surface = QColor(tokens["surface"])
        hovered = None if self._hover is None else self._targets[self._hover]
        hovered_series = None
        if hovered is not None:
            shown = self._shown()
            hovered_series = shown[hovered.row] if hovered.row < len(shown) else None
        for i in series:
            points = self._points[i]
            colour, style = self._styles[i]
            if hovered_series is not None and i != hovered_series:
                colour = faded(colour, DIM + 0.2)
            pen = QPen(colour, GEOMETRY.line * (1.5 if i == hovered_series else 1.0), style)
            pen.setCapStyle(line_cap(style))
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.strokePath(self._line_of(i, points), pen)
            last = points[-1]
            painter.setPen(QPen(surface, 2))
            painter.setBrush(colour)
            painter.drawEllipse(last, GEOMETRY.marker, GEOMETRY.marker)

    def _paint_marks(self, painter: QPainter, tokens: dict[str, str]) -> None:
        """What sits on the lines: the selected points and the focused period's markers."""

        surface = QColor(tokens["surface"])
        plot = self._plot
        for target in self._targets:
            if self._is_selected(target):
                self._paint_selected_dot(painter, tokens, target.centre)
        column = self._crosshair
        if column is None and self.hasFocus() and self._targets:
            column = self._targets[self._focus].column
        if column is not None:
            x = self._xs[column]
            painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            for i, points in self._points.items():
                colour, _style = self._styles[i]
                painter.setPen(QPen(surface, 2))
                painter.setBrush(colour)
                painter.drawEllipse(points[column], GEOMETRY.marker, GEOMETRY.marker)

    def _paint_hover(self, painter: QPainter, tokens: dict[str, str]) -> None:
        if self._crosshair is None or self._figure is None:
            return
        surface = QColor(tokens["surface"])
        hovered = None if self._hover is None else self._targets[self._hover]
        shown = self._shown()
        if hovered is not None and hovered.row < len(shown):
            colour, style = self._styles[shown[hovered.row]]
            pen = QPen(colour, GEOMETRY.line * 1.6, style)
            pen.setCapStyle(line_cap(style))
            row = shown[hovered.row]
            painter.strokePath(self._line_of(row, self._points[row]), pen)
        x = self._xs[self._crosshair]
        painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
        painter.drawLine(QPointF(x, self._plot.top()), QPointF(x, self._plot.bottom()))
        for i, points in self._points.items():
            colour, _style = self._styles[i]
            painter.setPen(QPen(surface, 2))
            painter.setBrush(colour)
            painter.drawEllipse(points[self._crosshair], GEOMETRY.marker, GEOMETRY.marker)

    def _focus_rect(self, target: Target) -> QRectF:
        return QRectF(target.centre.x() - 7, target.centre.y() - 7, 14, 14)

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        timeline = figure.timeline
        shown = self._shown()
        series_index = shown[target.row]
        period = target.column
        item = timeline.series[series_index]
        value = item.values[period]
        lines = [
            f"<b>{html.escape(share_text(figure.shares[series_index][period]))} · "
            f"{html.escape(counted_text(value, timeline.measure))}</b>",
            f"{html.escape(_series_name(item))}, "
            f"{html.escape(timeline.periods[period].display_label)}",
        ]
        others = sorted(
            (i for i in shown if i != series_index),
            key=lambda i: figure.shares[i][period],
            reverse=True,
        )
        for i in others[:6]:
            lines.append(
                html.escape(
                    f"{share_text(figure.shares[i][period])} · {_series_name(timeline.series[i])}"
                )
            )
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        shown = self._shown()
        if figure is None or len(shown) < 2:
            return []
        colours = self.colours(figure.timeline.families)
        return [
            (
                _series_name(figure.timeline.series[i]),
                colours.family(figure.timeline.series[i].family),
                True,
            )
            for i in shown
        ]

    def describe(self) -> str:
        figure = self._figure
        if figure is None or not self._shown():
            return self.empty_text()
        timeline = figure.timeline
        parts = [msg.GTIME_SHARE_INTRO(unit=_unit(timeline.measure))]
        for i in self._shown()[:DESCRIBED]:
            shares = figure.shares[i]
            peak = max(range(len(shares)), key=lambda j: shares[j])
            parts.append(
                msg.GTIME_PEAKS(
                    name=_series_name(timeline.series[i]),
                    share=share_text(shares[peak]),
                    period=timeline.periods[peak].display_label,
                )
            )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        shown = self._shown()
        timeline = figure.timeline
        trimmed = GenreTimeline(
            timeline.measure,
            timeline.basis,
            timeline.level,
            timeline.periods,
            tuple(timeline.series[i] for i in shown),
            timeline.totals,
            timeline.families,
            timeline.family_labels,
        )
        return timeline_table(trimmed, share=True)


# ---- decade bubble grid -------------------------------------------------------------------------
GRID_ROWS: Final = 12


@dataclass(frozen=True, slots=True)
class GridFigure:
    timeline: GenreTimeline
    largest: float
    # Each row's largest circle, and whether each row scales to its own (Each row).
    row_largest: tuple[float, ...] = ()
    per_row: bool = False


def prepare_grid(timeline: GenreTimeline, per_row: bool = False) -> GridFigure:
    """Decades across, the largest genres down (the rest in Other); ``per_row``: each row on its
    own scale. Runs on a worker."""

    keep = FAMILY_SERIES if timeline.level == "families" else GRID_ROWS - 1
    folded = fold_series(timeline, keep)
    largest = max((value for item in folded.series for value in item.values), default=0.0)
    rows = tuple(max(item.values, default=0.0) for item in folded.series)
    return GridFigure(folded, largest, rows, per_row)


class DecadeGrid(GenreChart):
    """A bubble per genre and decade: area is the count, colour the family."""

    time_axis = True

    title = msg.GTIME_GRID_TITLE.text

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GTIME_GRID_TITLE()
        self._figure: GridFigure | None = None
        self._label_width = 0.0
        self._cell = QSize()
        self._colours: list[QColor] = []
        self._header = 0.0
        self._radius_max = 4.0
        self._largest = 1.0
        self._patterns: list[str] = []

    def set_figure(self, figure: GridFigure | None) -> None:
        self._figure = figure
        self._measure = figure.timeline.measure if figure else "tracks"
        self._figure_changed()

    @property
    def figure(self) -> GridFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.timeline.empty

    def _row_height(self) -> float:
        # Taller rows (larger bubbles) when the decades are wide and the rows few.
        figure = self._figure
        columns = max(1, len(figure.timeline.periods)) if figure else 8
        cell = max(0.0, (self.width() - 200) / columns)
        low = max(GEOMETRY.min_target + 12, self._line() * 2.4)
        rows = max(1, len(figure.timeline.series)) if figure else 8
        if self._available > 0:
            # Rows share the panel's free height (up to six lines each).
            fill = (self._available - self._line() * 2 - 8) / rows
            return min(max(low, fill), self._line() * 6)
        return min(max(low, cell * 0.36), self._line() * 4.6)

    def preferred_height(self) -> int:
        figure = self._figure
        rows = len(figure.timeline.series) if figure else 3
        return round(self._line() * 2 + rows * self._row_height() + 8)

    def _relayout(self) -> None:
        self._targets = []
        figure = self._figure
        if figure is None or figure.timeline.empty or self.width() <= 0:
            return
        timeline = figure.timeline
        metrics = self._metrics()
        self._label_width = min(
            self.width() * 0.3,
            max(metrics.horizontalAdvance(_series_name(item)) for item in timeline.series) + 16,
        )
        self._header = self._line() * 1.8
        columns = max(1, len(timeline.periods))
        cell_w = (self.width() - self._label_width - 8) / columns
        cell_h = self._row_height()
        family_colours = self.colours(timeline.families)
        self._colours = series_colours(timeline, family_colours)
        self._patterns = series_patterns(timeline, family_colours)
        largest = figure.largest or 1.0
        radius_max = max(4.0, min(cell_w, cell_h) / 2 - 2)
        for i, item in enumerate(timeline.series):
            for j in range(columns):
                value = item.values[j] if j < len(item.values) else 0.0
                cx = self._label_width + cell_w * (j + 0.5)
                cy = self._header + cell_h * (i + 0.5)
                rect = QRectF(cx - cell_w / 2, cy - cell_h / 2, cell_w, cell_h)
                if value <= 0:
                    continue
                self._targets.append(
                    Target(
                        self._cell_pick(timeline, item, j),
                        rect,
                        row=i,
                        column=j,
                        centre=QPointF(cx, cy),
                    )
                )
        self._radius_max = radius_max
        self._largest = largest

    def zoom_columns(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        figure = self._figure
        if figure is None or figure.timeline.empty:
            return None
        timeline = figure.timeline
        columns = max(1, len(timeline.periods))
        cell_w = (self.width() - self._label_width - 8) / columns
        xs = [self._label_width + cell_w * (j + 0.5) for j in range(columns)]
        plot = QRectF(self._label_width, 0, cell_w * columns, self.height())
        return plot, time_columns(timeline, xs)

    def _radius(self, value: float, row: int = -1) -> float:
        figure = self._figure
        largest = self._largest
        if figure is not None and figure.per_row and 0 <= row < len(figure.row_largest):
            largest = figure.row_largest[row] or 1.0
        return max(2.0, math.sqrt(max(0.0, value) / largest) * self._radius_max)

    def _is_selected(self, target: Target) -> bool:
        return super()._is_selected(target) or cross_grain_selected(target, self._selected)

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None or (not self._targets and figure.timeline.empty):
            return
        timeline = figure.timeline
        metrics = self._metrics()
        columns = max(1, len(timeline.periods))
        cell_w = (self.width() - self._label_width - 8) / columns
        cell_h = self._row_height()
        painter.setFont(self._small_font())
        small = QFontMetricsF(painter.font())
        for j, period in enumerate(timeline.periods):
            x = self._label_width + cell_w * (j + 0.5)
            painter.setPen(QColor(tokens["muted"]))
            label = period.display_label
            if (
                viewing_draft()
                and period.label == f"{period.order}s"
                and small.horizontalAdvance(label) > cell_w - 2
            ):
                label = str(period.order)
            text = small.elidedText(label, Qt.TextElideMode.ElideRight, cell_w - 2)
            painter.drawText(
                QRectF(x - cell_w / 2, 0, cell_w, self._header),
                int(Qt.AlignmentFlag.AlignCenter),
                text,
            )
        painter.setFont(self.font())
        for i, item in enumerate(timeline.series):
            y = self._header + cell_h * i
            painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
            painter.drawLine(
                QPointF(self._label_width, y + cell_h / 2),
                QPointF(self.width() - 8, y + cell_h / 2),
            )
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(0, y, self._label_width - 10, cell_h),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(
                    _series_name(item),
                    Qt.TextElideMode.ElideRight,
                    self._label_width - 12,
                ),
            )
        dimmed = self._dimmed()
        surface = QColor(tokens["surface"])
        for index, target in enumerate(self._targets):
            item = timeline.series[target.row]
            value = item.values[target.column]
            radius = self._radius(value, target.row)
            colour = QColor(self._colours[target.row])
            if index == self._hover:
                colour = colour.lighter(118) if surface.lightnessF() < 0.5 else colour.darker(112)
            painter.setOpacity(DIM_SELECTED if dimmed and not self._is_selected(target) else 1.0)
            painter.setPen(QPen(surface, 1.5))
            painter.setBrush(colour)
            bubble = QPainterPath()
            bubble.addEllipse(target.centre, radius, radius)
            pattern = self._patterns[target.row] if radius >= MIN_PATTERN_RADIUS else ""
            fill_patterned(painter, bubble, colour, pattern, theme_of(self), self._scale())
            painter.strokePath(bubble, QPen(surface, 1.5))
            text = short_count(value)
            if radius * 2 > metrics.horizontalAdvance(text) + 6 and radius * 2 > metrics.height():
                painter.setPen(label_ink(colour))
                painter.drawText(
                    QRectF(
                        target.centre.x() - radius,
                        target.centre.y() - radius,
                        radius * 2,
                        radius * 2,
                    ),
                    int(Qt.AlignmentFlag.AlignCenter),
                    text,
                )
            painter.setOpacity(1.0)
            if self._is_selected(target):
                self._paint_selected(
                    painter,
                    tokens,
                    QRectF(
                        target.centre.x() - radius - 2,
                        target.centre.y() - radius - 2,
                        radius * 2 + 4,
                        radius * 2 + 4,
                    ),
                )

    def _caption_tooltip(self, position: QPointF) -> str:
        figure = self._figure
        if figure is None or not figure.timeline.periods or position.y() >= self._header:
            return ""
        periods = figure.timeline.periods
        cell_width = (self.width() - self._label_width - 8) / len(periods)
        if cell_width <= 0:
            return ""
        index = math.floor((position.x() - self._label_width) / cell_width)
        if 0 <= index < len(periods):
            return periods[index].display_label
        return ""

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        timeline = figure.timeline
        item = timeline.series[target.row]
        value = item.values[target.column]
        share = timeline.share(value, target.column)
        own = value / item.total if item.total else None
        lines = [
            f"<b>{html.escape(counted_text(value, timeline.measure))}"
            + (f" · {html.escape(share_text(share))}" if share is not None else "")
            + "</b>",
            f"{html.escape(_series_name(item))}, "
            f"{html.escape(timeline.periods[target.column].display_label)}",
        ]
        note = timeline.periods[target.column].note
        if note:
            # A decade only partly inside the year range says so.
            lines.append(html.escape(note))
        if own is not None:
            lines.append(
                html.escape(msg.GTIME_OWN_SHARE(share=share_text(own), name=_series_name(item)))
            )
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None or figure.timeline.level == "families":
            # The rows name the families; the colours repeat them.
            return []
        colours = self.colours(figure.timeline.families)
        seen: list[str] = []
        for item in figure.timeline.series:
            if not item.other and item.family not in seen:
                seen.append(item.family)
        return [(figure.timeline.family_label(f), colours.family(f), False) for f in seen]

    def legend_patterns(self) -> dict[str, str]:
        figure = self._figure
        if figure is None:
            return {}
        colours = self.colours(figure.timeline.families)
        found = {
            figure.timeline.family_label(item.family): colours.pattern(item.family)
            for item in figure.timeline.series
            if not item.other
        }
        found.update(
            {
                _series_name(item): colours.pattern("" if item.other else item.family)
                for item in figure.timeline.series
            }
        )
        return found

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.timeline.empty:
            return self.empty_text()
        timeline = figure.timeline
        parts = [msg.GTIME_DECADES_INTRO(count=len(timeline.series), total=len(timeline.periods))]
        for item in timeline.series[:DESCRIBED]:
            peak = max(range(len(item.values)), key=lambda j: item.values[j])
            parts.append(
                msg.GTIME_MOST_DECADE(
                    name=_series_name(item), period=timeline.periods[peak].display_label
                )
            )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        return timeline_table(figure.timeline)


# ---- small multiples per family -----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class MultiplesFigure:
    timeline: GenreTimeline
    shares: tuple[tuple[float, ...], ...]
    top: float
    # The shared scale's top (a round share) and each tile's area and line in the unit square
    # (made on the worker; a layout places them).
    scale: float = 0.0
    paths: tuple[tuple[QPainterPath, QPainterPath], ...] = ()


def prepare_multiples(timeline: GenreTimeline) -> MultiplesFigure:
    """One panel per family (the coloured ones and Other) on one share scale. Runs on a
    worker."""

    folded = fold_series(timeline, FAMILY_SERIES)
    shares = tuple(
        tuple(folded.share(value, j) or 0.0 for j, value in enumerate(item.values))
        for item in folded.series
    )
    top = max((max(row) for row in shares if row), default=0.0)
    scale = multiples_scale(top)
    paths = []
    for row in shares:
        if len(row) > 1:
            ys = [1.0 - share / scale for share in row]
            paths.append((unit_band(ys, [1.0] * len(ys)), unit_line(ys)))
        else:
            paths.append((QPainterPath(), QPainterPath()))
    return MultiplesFigure(folded, shares, top, scale, tuple(paths))


def multiples_scale(top: float) -> float:
    """The tiles' shared share scale: the largest share rounded up to a tick."""

    ticks = nice_ticks(top * 100, 2)
    return (ticks[-1] / 100) if ticks[-1] else 1.0


class FamilyMultiples(GenreChart):
    """A small area chart per family, every panel on the same share scale."""

    time_axis = True

    title = msg.GTIME_FAMILIES_TITLE.text
    cache_idle_picture = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GTIME_FAMILIES_TITLE()
        self._figure: MultiplesFigure | None = None
        self._panels: list[QRectF] = []
        self._plots: list[QRectF] = []
        self._points: list[list[QPointF]] = []
        self._paths: list[tuple[QPainterPath, QPainterPath]] = []
        self._laid: tuple[int, int] = (0, 0)
        self._crosshair: int | None = None
        self._columns = 1
        self._top = 1.0

    def set_figure(self, figure: MultiplesFigure | None) -> None:
        self._figure = figure
        self._measure = figure.timeline.measure if figure else "tracks"
        self._figure_changed()

    @property
    def figure(self) -> MultiplesFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.timeline.empty

    def _panel_height(self) -> float:
        base = self._line() * (GEOMETRY.multiple_lines + 3.2)
        figure = self._figure
        if self._available <= 0 or figure is None:
            return base
        rows = math.ceil(len(figure.timeline.series) / self._wanted_columns(max(300, self.width())))
        fill = (self._available - GEOMETRY.panel_gap * rows) / max(1, rows)
        return min(max(base, fill), base * 1.8)

    def _wanted_columns(self, width: float) -> int:
        return max(1, min(4, int(width // (260 * self._scale()))))

    def preferred_height(self) -> int:
        figure = self._figure
        count = len(figure.timeline.series) if figure else 1
        columns = self._wanted_columns(max(300, self.width()))
        rows = math.ceil(count / columns)
        return round(rows * (self._panel_height() + GEOMETRY.panel_gap))

    def _relayout(self) -> None:
        self._targets = []
        self._panels = []
        self._plots = []
        self._points = []
        self._paths = []
        self._laid = (self.width(), round(self._panel_height()))
        figure = self._figure
        if figure is None or figure.timeline.empty or self.width() <= 0:
            return
        timeline = figure.timeline
        ticks = nice_ticks(figure.top * 100, 2)
        self._top = figure.scale or multiples_scale(figure.top)
        given = len(figure.paths) == len(timeline.series)
        columns = self._wanted_columns(self.width())
        if columns != self._columns:
            self._columns = columns
            self.updateGeometry()
        gap = GEOMETRY.panel_gap
        width = (self.width() - gap * (columns - 1)) / columns
        height = self._panel_height()
        line = self._line()
        left_room = self._metrics().horizontalAdvance(f"{ticks[-1]:.0f}%") + 8
        periods = len(timeline.periods)
        for index in range(len(timeline.series)):
            row, column = divmod(index, columns)
            panel = QRectF(column * (width + gap), row * (height + gap), width, height)
            plot = QRectF(
                panel.left() + left_room,
                panel.top() + line * 1.6,
                panel.width() - left_room - 6,
                panel.height() - line * 3.0,
            )
            self._panels.append(panel)
            self._plots.append(plot)
            xs = (
                [plot.center().x()]
                if periods == 1
                else [plot.left() + plot.width() * j / (periods - 1) for j in range(periods)]
            )
            points = [
                QPointF(xs[j], plot.bottom() - share / self._top * plot.height())
                for j, share in enumerate(figure.shares[index])
            ]
            self._points.append(points)
            if given:
                area, outline = figure.paths[index]
                self._paths.append((placed(area, plot), placed(outline, plot)))
            elif len(points) > 1:
                self._paths.append(
                    (
                        band_path(points, [QPointF(q.x(), plot.bottom()) for q in points]),
                        line_path(points),
                    )
                )
            else:
                self._paths.append((QPainterPath(), QPainterPath()))
            item = timeline.series[index]
            half = (xs[1] - xs[0]) / 2 if periods > 1 else plot.width() / 2
            for j in range(periods):
                rect = QRectF(xs[j] - half, plot.top(), half * 2, plot.height())
                self._targets.append(
                    Target(
                        self._cell_pick(timeline, item, j),
                        rect,
                        row=index,
                        column=j,
                        centre=points[j],
                    )
                )

    def zoom_columns(self, position: QPointF) -> tuple[QRectF, list[ZoomColumn]] | None:
        figure = self._figure
        if figure is None:
            return None
        periods = len(figure.timeline.periods)
        for panel, plot in zip(self._panels, self._plots, strict=False):
            if not panel.contains(position):
                continue
            xs = (
                [plot.center().x()]
                if periods == 1
                else [plot.left() + plot.width() * j / (periods - 1) for j in range(periods)]
            )
            return plot, time_columns(figure.timeline, xs)
        return None

    def resizeEvent(self, event: QResizeEvent) -> None:
        # The tiles depend on the width and the panel height only: a resize that keeps both (the
        # scroll area settling) lays out nothing and keeps the idle picture.
        if (self.width(), round(self._panel_height())) == self._laid:
            QWidget.resizeEvent(self, event)
            return
        super().resizeEvent(event)

    def _hover_changed(self, position: QPointF) -> None:
        crosshair = None
        for index, plot in enumerate(self._plots):
            if plot.contains(position):
                xs = [point.x() for point in self._points[index]]
                crosshair = min(range(len(xs)), key=lambda j: abs(xs[j] - position.x()))
                break
        if crosshair != self._crosshair:
            self._crosshair = crosshair
            self.update()

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        timeline = figure.timeline
        family_colours = self.colours(timeline.families)
        colours = series_colours(timeline, family_colours)
        patterns = series_patterns(timeline, family_colours)
        surface = QColor(tokens["surface"])
        metrics = self._metrics()
        column = self._crosshair
        if column is None and self.hasFocus() and self._targets:
            column = self._targets[self._focus].column
        hovered_row = None if self._hover is None else self._targets[self._hover].row
        for index, panel in enumerate(self._panels):
            item = timeline.series[index]
            plot = self._plots[index]
            points = self._points[index]
            painter.setPen(QColor(tokens["text"]))
            title_font = QFont(self.font())
            title_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(title_font)
            peak = max(range(len(item.values)), key=lambda j: figure.shares[index][j])
            peak_text = msg.GTIME_PEAK(
                share=share_text(figure.shares[index][peak]),
                period=timeline.periods[peak].display_label,
            )
            name_width = panel.width() * 0.6
            if viewing_draft():
                small_metrics = QFontMetricsF(self._small_font())
                peak_width = min(
                    small_metrics.horizontalAdvance(peak_text) + 2, panel.width() * 0.55
                )
                name_width = max(0.0, panel.width() - peak_width - 14)
                peak_text = small_metrics.elidedText(
                    peak_text, Qt.TextElideMode.ElideRight, peak_width
                )
            painter.drawText(
                QRectF(panel.left(), panel.top(), panel.width(), self._line() * 1.4),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                (QFontMetricsF(title_font) if viewing_draft() else metrics).elidedText(
                    _series_name(item), Qt.TextElideMode.ElideRight, name_width
                ),
            )
            painter.setFont(self._small_font())
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(
                QRectF(panel.left(), panel.top(), panel.width() - 6, self._line() * 1.4),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                peak_text,
            )
            for tick in (0.0, self._top / 2, self._top):
                y = plot.bottom() - tick / self._top * plot.height()
                painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
                painter.setPen(QColor(tokens["muted"]))
                painter.drawText(
                    QRectF(panel.left(), y - 8, plot.left() - panel.left() - 4, 16),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    f"{tick * 100:.0f}%",
                )
            painter.setPen(QColor(tokens["muted"]))
            if timeline.periods:
                painter.drawText(
                    QRectF(plot.left(), plot.bottom() + 2, plot.width() / 2, self._line()),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                    timeline.periods[0].display_label,
                )
                painter.drawText(
                    QRectF(
                        plot.center().x(),
                        plot.bottom() + 2,
                        plot.width() / 2,
                        self._line(),
                    ),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop),
                    timeline.periods[-1].display_label,
                )
            painter.setFont(self.font())
            colour = colours[index]
            if len(points) > 1:
                area, curve = self._paths[index]
                painter.fillPath(
                    area,
                    faded(colour, AREA_WASH * (1.6 if index == hovered_row else 1)),
                )
                if patterns[index] != "plain":
                    # The texture pass needs no antialiasing (its tiles are smooth already).
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                    fill_patterned(
                        painter,
                        area,
                        QColor(0, 0, 0, 0),
                        patterns[index],
                        theme_of(self),
                        self._scale(),
                    )
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                pen = QPen(colour, GEOMETRY.line)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.strokePath(curve, pen)
            if column is not None and column < len(points):
                painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
                painter.drawLine(
                    QPointF(points[column].x(), plot.top()),
                    QPointF(points[column].x(), plot.bottom()),
                )
                painter.setPen(QPen(surface, 2))
                painter.setBrush(colour)
                painter.drawEllipse(points[column], GEOMETRY.marker, GEOMETRY.marker)
        for target in self._targets:
            if self._is_selected(target):
                self._paint_selected_dot(painter, tokens, target.centre)

    def _paint_hover(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        column = self._crosshair
        if figure is None or column is None:
            return
        colours = series_colours(figure.timeline, self.colours(figure.timeline.families))
        surface = QColor(tokens["surface"])
        for index, plot in enumerate(self._plots):
            points = self._points[index]
            if column >= len(points):
                continue
            painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
            painter.drawLine(
                QPointF(points[column].x(), plot.top()),
                QPointF(points[column].x(), plot.bottom()),
            )
            painter.setPen(QPen(surface, 2))
            painter.setBrush(colours[index])
            painter.drawEllipse(points[column], GEOMETRY.marker, GEOMETRY.marker)

    def _focus_rect(self, target: Target) -> QRectF:
        return QRectF(target.centre.x() - 7, target.centre.y() - 7, 14, 14)

    def _caption_tooltip(self, position: QPointF) -> str:
        figure = self._figure
        if figure is None:
            return ""
        for index, panel in enumerate(self._panels):
            if panel.contains(position) and position.y() < panel.top() + self._line() * 1.4:
                shares = figure.shares[index]
                peak = max(range(len(shares)), key=lambda j: shares[j])
                period = figure.timeline.periods[peak].display_label
                return msg.GTIME_PEAKS(
                    name=_series_name(figure.timeline.series[index]),
                    share=share_text(shares[peak]),
                    period=period,
                )
        return ""

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        timeline = figure.timeline
        item = timeline.series[target.row]
        value = item.values[target.column]
        lines = [
            f"<b>{html.escape(share_text(figure.shares[target.row][target.column]))} · "
            f"{html.escape(counted_text(value, timeline.measure))}</b>",
            f"{html.escape(_series_name(item))}, "
            f"{html.escape(timeline.periods[target.column].display_label)}",
        ]
        if item.other and item.members:
            lines.append(html.escape(", ".join(name for name, _t in item.members[:6])))
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        # Each panel names its family; no legend box.
        return []

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.timeline.empty:
            return self.empty_text()
        timeline = figure.timeline
        parts = [msg.GTIME_FAMILIES_INTRO(count=len(timeline.series))]
        for index, item in enumerate(timeline.series[:DESCRIBED]):
            shares = figure.shares[index]
            peak = max(range(len(shares)), key=lambda j: shares[j])
            parts.append(
                msg.GTIME_PEAKS(
                    name=_series_name(item),
                    share=share_text(shares[peak]),
                    period=timeline.periods[peak].display_label,
                )
            )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        return timeline_table(figure.timeline, share=True)


# ---- every genre: the beeswarm ------------------------------------------------------------------
SWARM_MAX_HEIGHT: Final = 520.0
SWARM_DIAMETERS: Final = (11.0, 9.0, 7.0, 5.5, 4.0)


@dataclass(frozen=True, slots=True)
class SwarmFigure:
    every: EveryGenre
    layout: SwarmLayout
    width: float
    diameter: float
    median: float
    largest: tuple[GenreCount, ...]
    # Made on the worker with the layout: each genre's pick and its rank by value (1 = largest).
    picks: tuple[Pick | None, ...] = ()
    ranks: tuple[int, ...] = ()


def prepare_swarm(
    every: EveryGenre, width: float, max_height: float = SWARM_MAX_HEIGHT
) -> SwarmFigure:
    """Pack the swarm for an axis ``width`` pixels wide, with the largest dot that keeps it under
    ``max_height``. Runs on a worker (``swarm_layout`` is the cost that grows with genres)."""

    axis = max(120.0, width)
    chosen: SwarmLayout | None = None
    diameter = SWARM_DIAMETERS[-1]
    for diameter in SWARM_DIAMETERS:
        chosen = swarm_layout(every, diameter / axis)
        if chosen.rows * diameter <= max_height:
            break
    if chosen is None:
        chosen = swarm_layout(every, diameter / axis)
    order = sorted(range(len(every.genres)), key=lambda i: every.genres[i].value, reverse=True)
    ranks = [0] * len(every.genres)
    for rank, index in enumerate(order, start=1):
        ranks[index] = rank
    return SwarmFigure(
        every,
        chosen,
        axis,
        diameter,
        every.median(),
        every.largest(TOP_LIST),
        tuple(swarm_pick(item) for item in every.genres),
        tuple(ranks),
    )


def swarm_pick(item: GenreCount) -> Pick | None:
    """One genre's pick in the swarm (made on the worker for every genre)."""

    if not item.tracks or (item.mark is None and item.drill is None):
        return None
    drill = None if item.drill is None else {**item.drill, "label": item.label}
    marks = () if item.mark is None else (item.mark,)
    return Pick(genre_key(item.key), item.label, int(item.tracks), drill, marks=marks)


class GenreSwarm(GenreChart):
    """Every genre's count on a log axis, one dot each, coloured by its depth in the tree; the
    median as a line and the ten largest beside it."""

    title = msg.GTIME_EVERY_TITLE.text
    # The width the swarm was packed for differs from the shown one: the section packs it again.
    relayout_wanted = Signal(float)
    # A hover rings its dot (and lights its row) over the idle picture of every dot.
    cache_idle_picture = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GTIME_EVERY_TITLE()
        self._figure: SwarmFigure | None = None
        self._plot = QRectF()
        self._list = QRectF()
        self._diameter = 8.0

    def set_figure(self, figure: SwarmFigure | None) -> None:
        self._figure = figure
        self._measure = figure.every.measure if figure else "tracks"
        self._figure_changed()

    @property
    def figure(self) -> SwarmFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.every.empty

    def list_width(self) -> float:
        return min(260.0 * self._scale(), max(180.0, self.width() * 0.24))

    def axis_width(self, width: float | None = None) -> float:
        return max(
            120.0,
            (width if width is not None else self.width()) - self.list_width() - 40,
        )

    def preferred_height(self) -> int:
        figure = self._figure
        line = self._line()
        if figure is None:
            return round(line * 3)
        swarm = figure.layout.rows * figure.diameter + line * 5.2
        listing = (TOP_LIST + 2) * (line + 6)
        return round(max(swarm, listing, line * 14))

    def _axis_title(self, figure: SwarmFigure) -> str:
        unit = _unit(figure.every.measure)
        return msg.GTIME_AXIS(unit=unit[:1].upper() + unit[1:])

    def _median_title(self, figure: SwarmFigure) -> str:
        return msg.GTIME_MEDIAN(amount=counted_text(figure.median, figure.every.measure))

    def _caption_tooltip(self, position: QPointF) -> str:
        figure = self._figure
        if figure is None:
            return ""
        if position.y() < self._plot.top():
            if position.x() >= self._list.left():
                return msg.GTIME_TEN()
            if figure.median > 0:
                return self._median_title(figure)
        if position.y() > self._plot.bottom() and position.x() < self._list.left():
            return self._axis_title(figure)
        return ""

    def _relayout(self) -> None:
        self._targets = []
        figure = self._figure
        if figure is None or figure.every.empty or self.width() <= 0:
            return
        line = self._line()
        list_width = self.list_width()
        self._list = QRectF(self.width() - list_width, 0, list_width, self.height())
        plot = QRectF(12, line * 1.4, self.width() - list_width - 40, self.height() - line * 4.4)
        self._plot = plot
        if abs(self.axis_width() - figure.width) > 24:
            self.relayout_wanted.emit(self.axis_width())
        diameter = figure.diameter * plot.width() / max(1.0, figure.width)
        self._diameter = max(3.0, diameter)
        middle = plot.center().y()
        layout = figure.layout
        picks = figure.picks or tuple(swarm_pick(item) for item in figure.every.genres)
        left, width, step = plot.left(), plot.width(), self._diameter
        reach = max(max(self._diameter / 2, 1.5), 5.0)
        side = reach * 2
        self._targets = [
            Target(
                picks[index],
                QRectF(x - reach, y - reach, side, side),
                row=0,
                column=index,
                centre=QPointF(x, y),
            )
            for index, (x, y) in enumerate(
                (left + layout.xs[i] * width, middle + layout.ys[i] * step)
                for i in range(len(figure.every.genres))
            )
        ]
        row_height = line + 6
        top = line * 1.6
        for rank, item in enumerate(figure.largest):
            rect = QRectF(
                self._list.left() + 4,
                top + rank * row_height,
                list_width - 8,
                row_height,
            )
            self._targets.append(
                Target(self._pick(item), rect, row=1, column=rank, centre=rect.center())
            )

    def _pick(self, item: GenreCount) -> Pick | None:
        return swarm_pick(item)

    def _target_at(self, position: QPointF) -> int | None:
        best: tuple[float, int] | None = None
        for index, target in enumerate(self._targets):
            if not target.rect.contains(position):
                continue
            if target.row == 1:
                return index
            dx = target.centre.x() - position.x()
            dy = target.centre.y() - position.y()
            distance = dx * dx + dy * dy
            if best is None or distance < best[0]:
                best = (distance, index)
        return None if best is None else best[1]

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        plot = self._plot
        layout = figure.layout
        surface = QColor(tokens["surface"])
        # The log axis: a tick per power of ten.
        painter.setFont(self._small_font())
        small = QFontMetricsF(painter.font())
        power = layout.low
        while power <= layout.high * 1.0001:
            x = plot.left() + log_position(power, layout.low, layout.high) * plot.width()
            painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor(tokens["muted"]))
            text = short_count(power)
            width = small.horizontalAdvance(text)
            painter.drawText(
                QRectF(x - width / 2 - 2, plot.bottom() + 4, width + 4, small.height()),
                int(Qt.AlignmentFlag.AlignCenter),
                text,
            )
            power *= 10
        axis = self._axis_title(figure)
        if viewing_draft():
            axis = small.elidedText(axis, Qt.TextElideMode.ElideRight, max(0.0, plot.width() - 4))
        painter.drawText(
            QRectF(
                plot.left(),
                plot.bottom() + small.height() + 6,
                plot.width(),
                small.height(),
            ),
            int(Qt.AlignmentFlag.AlignCenter),
            axis,
        )
        painter.setFont(self.font())
        # The median.
        if figure.median > 0:
            x = plot.left() + log_position(figure.median, layout.low, layout.high) * plot.width()
            pen = QPen(QColor(tokens["text2"]), GEOMETRY.hairline, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor(tokens["text2"]))
            text = self._median_title(figure)
            left = x + 4
            if viewing_draft():
                metrics = self._metrics()
                text = metrics.elidedText(
                    text, Qt.TextElideMode.ElideRight, max(0.0, plot.width() - 4)
                )
                left = max(
                    plot.left(),
                    min(left, plot.right() - metrics.horizontalAdvance(text) - 2),
                )
            painter.drawText(
                QRectF(left, 0, plot.right() - left + 4, self._line() * 1.3),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
        # Every dot, one brush per depth (no hover here: it is drawn over the idle picture).
        radius = max(self._diameter / 2 - 0.5, 1.5)
        painter.setPen(QPen(surface, 1))
        by_depth: dict[int, list[QPointF]] = {}
        for index, item in enumerate(figure.every.genres):
            by_depth.setdefault(item.depth, []).append(self._targets[index].centre)
        for depth, centres in by_depth.items():
            painter.setBrush(depth_colour(depth, tokens))
            for centre in centres:
                painter.drawEllipse(centre, radius, radius)
        if self._selected:
            for target in self._targets[: len(figure.every.genres)]:
                if self._is_selected(target):
                    self._paint_selected_dot(painter, tokens, target.centre)
        # The ten largest.
        painter.setPen(QColor(tokens["text"]))
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        painter.drawText(
            QRectF(self._list.left() + 4, 0, self._list.width() - 8, self._line() * 1.4),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetricsF(bold).elidedText(
                msg.GTIME_TEN(),
                Qt.TextElideMode.ElideRight,
                max(0.0, self._list.width() - 10),
            )
            if viewing_draft()
            else msg.GTIME_TEN(),
        )
        painter.setFont(self.font())
        for target in self._targets[len(figure.every.genres) :]:
            self._paint_row(painter, tokens, target, hovered=False)

    def _paint_row(
        self,
        painter: QPainter,
        tokens: dict[str, str],
        target: Target,
        *,
        hovered: bool,
    ) -> None:
        figure = self._figure
        if figure is None:
            return
        metrics = self._metrics()
        item = figure.largest[target.column]
        rect = target.rect
        if hovered:
            painter.fillRect(rect, QColor(tokens["raised"]))
        if self._is_selected(target):
            self._paint_selected(painter, tokens, rect.adjusted(1, 1, -1, -1))
        painter.setBrush(depth_colour(item.depth, tokens))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(rect.left() + 8, rect.center().y()), 4.0, 4.0)
        value = display_number(item.value, decimals=0)
        value_width = metrics.horizontalAdvance(value) + 6
        painter.setPen(QColor(tokens["text2"]))
        painter.drawText(
            QRectF(
                rect.left() + 18,
                rect.top(),
                rect.width() - 20 - value_width,
                rect.height(),
            ),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(
                f"{target.column + 1}. {item.label}",
                Qt.TextElideMode.ElideRight,
                rect.width() - 22 - value_width,
            ),
        )
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            rect.adjusted(0, 0, -4, 0),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            value,
        )

    def _paint_hover(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        hovered = self._hover
        if figure is None or hovered is None or not 0 <= hovered < len(self._targets):
            return
        target = self._targets[hovered]
        count = len(figure.every.genres)
        if target.row == 1:
            painter.setFont(self.font())
            self._paint_row(painter, tokens, target, hovered=True)
        if target.pick is None:
            return
        # The hovered genre's dot (a row's genre too), ringed in the text colour.
        radius = max(self._diameter / 2 - 0.5, 1.5)
        key = target.pick.key
        for dot in self._targets[:count]:
            if dot.pick is not None and dot.pick.key == key:
                painter.setPen(QPen(QColor(tokens["text"]), 2))
                painter.setBrush(depth_colour(figure.every.genres[dot.column].depth, tokens))
                painter.drawEllipse(dot.centre, radius, radius)

    def _focus_rect(self, target: Target) -> QRectF:
        if target.row == 1:
            return target.rect
        return QRectF(target.centre.x() - 7, target.centre.y() - 7, 14, 14)

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        item = (
            figure.largest[target.column] if target.row == 1 else figure.every.genres[target.column]
        )
        ranked = figure.every.genres
        index_of = target.column if target.row == 0 else figure.every.genres.index(item)
        if figure.ranks:
            rank = figure.ranks[index_of]
        else:
            order = sorted(ranked, key=lambda genre: genre.value, reverse=True)
            rank = next(
                (n for n, genre in enumerate(order, start=1) if genre.key == item.key),
                0,
            )
        family = figure.every.family_labels.get(item.family, item.family)
        kind = _depth_name(item.depth)
        lines = [
            f"<b>{html.escape(counted_text(item.value, figure.every.measure))}</b>",
            html.escape(item.label),
            html.escape(kind if item.depth == 0 else msg.GTIME_PART_OF(kind=kind, family=family)),
            html.escape(msg.GTIME_POSITION(number=rank, count=len(ranked))),
        ]
        if figure.every.measure != "tracks":
            lines.append(html.escape(msg.GTIME_TOOLTIP_TRACKS(count=item.tracks)))
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None:
            return []
        tokens = tokens_of(self)
        depths = sorted({item.depth for item in figure.every.genres})
        if len(depths) < 2:
            return []
        return [(_depth_name(depth), depth_colour(depth, tokens), False) for depth in depths[:4]]

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.every.empty:
            return self.empty_text()
        every = figure.every
        parts = [
            msg.GTIME_EVERY_INTRO(
                count=len(every.genres),
                amount=counted_text(figure.median, every.measure),
            )
        ]
        parts.extend(
            f"{item.label} {counted_text(item.value, every.measure)}." for item in figure.largest
        )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        every = figure.every
        noun = measure_nouns(every.measure)[1].capitalize()
        ranked = sorted(every.genres, key=lambda item: item.value, reverse=True)
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for rank, item in enumerate(ranked, start=1):
            rows.append(
                (
                    (display_number(rank), float(rank)),
                    (item.label, item.label.casefold()),
                    (every.family_labels.get(item.family, item.family), item.family),
                    (_depth_name(item.depth), float(item.depth)),
                    (display_number(item.value, decimals=0), float(item.value)),
                )
            )
            pick = self._pick(item)
            picks.append((pick, pick, None, None, pick))
        return TableModel(("Rank", "Genre", "Family", "Level", noun), tuple(rows), tuple(picks))


VIEW_PREPARERS: Final[dict[str, Callable[..., object]]] = {
    "stream": lambda timeline: prepare_stream(timeline, "wiggle"),
    "share": lambda timeline: prepare_stream(timeline, "expand"),
    "lifecycle": prepare_lifecycle,
    "decades": prepare_grid,
    "families": prepare_multiples,
}


__all__ = [
    "DecadeGrid",
    "FamilyMultiples",
    "GenreChart",
    "GenreSwarm",
    "GridFigure",
    "LifecycleChart",
    "LifecycleFigure",
    "MultiplesFigure",
    "Pick",
    "StreamChart",
    "StreamFigure",
    "SwarmFigure",
    "TableModel",
    "Target",
    "band_path",
    "cell_pick",
    "line_path",
    "monotone_segments",
    "prepare_grid",
    "prepare_lifecycle",
    "prepare_multiples",
    "prepare_stream",
    "prepare_swarm",
    "series_colours",
    "series_pick",
    "timeline_table",
]
