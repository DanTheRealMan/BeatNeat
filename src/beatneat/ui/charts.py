"""Charts drawn with QPainter from the theme tokens (0.8.6).

One small module draws every chart the desktop shows, from an Analytics figure
(``application/library_analytics.MetricResult``):

* ``ChartView`` paints one figure in its form: ranked horizontal **bars**, **columns** over
  ordered bands or time, **stacked columns** and **stacked bars** (at most three series and the
  rest), a **line** or an **area** over time, and the **segmented** bar of one whole;
* ``ChartTable`` is the same figure as a table (every chart has one);
* ``ChartCard`` frames a chart: its title, a table toggle, the legend, a note, the drill-down
  link and Export (CSV for the figure, PNG for the visible chart);
* ``StatTile`` / ``StatRow`` show headline numbers, ``MeterList`` a few shares on tracks.

The design system's chart rules hold throughout (``docs/ui/design-spec.md`` section 7): series
take ``chart_1``, ``chart_2``, ``chart_3`` in that fixed order and the rest ``chart_other`` (the
trio is validated colour-blind safe in both themes; amber and the state colours never appear);
text wears ``text2`` and ``muted``, never a series colour; one axis; a legend for two or more
series and direct labels on a few points only; hairline gridlines in ``line``; bars at most
24 px thick with a 4 px rounded data end and a 2 px surface gap between touching marks.

Every chart takes keyboard focus (arrows move between its marks, Enter opens a mark's tracks),
shows the exact value of the mark under the pointer or the focus in a tooltip, names itself and
summarises its values to assistive technology, and sizes its text from its font, so it follows
the Text size setting. A click or Enter emits ``activated`` with the mark's drill-down.

0.8.61, several marks at once: Ctrl+click (Cmd+click on a Mac, where Ctrl+click is a right-click)
or Space toggles a mark into the chart's selection, which is outlined and hatched (never colour
alone); Esc clears it. Enter, the card's "Open N selected" button or the right-click menu (also the
Menu key, Shift+F10 and a long press, for a single-button mouse or touch) opens the selected marks
together: the Library lists the tracks of any of them. A plain click opens one mark, as before,
unless the "Clicking a chart" setting makes it select the mark instead. Only marks that open
tracks in Library can be selected.
"""

from __future__ import annotations

import csv
import html
import math
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.library_analytics import MetricResult, MetricRow
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.analytics_labels import display_result, heading, metric_title, note
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.page_parts import show_part
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    fit_table_contents,
    remember_table_layout,
    table_column_ids,
)
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.widget_paint import widget_painter

type Drill = dict[str, Any]

# Mark geometry (device-independent pixels at Medium text; scaled by the font).
BAR_MAX: Final = 24.0
SURFACE_GAP: Final = 2.0
END_RADIUS: Final = 4.0
MIN_TARGET: Final = 24.0
SEGMENT_HEIGHT: Final = 28.0
THIN_SEGMENT_HEIGHT: Final = 8.0
SERIES_TOKENS: Final = ("chart_1", "chart_2", "chart_3")
# 0.8.61: a press held this long without moving opens the chart's menu (touch, one button).
LONG_PRESS_MS: Final = 550
LONG_PRESS_SLOP: Final = 10.0
# The modifier that adds a mark to the selection, as the platform names it: Qt reports the Mac's
# Command key as Control, and a Mac's Control+click is a right-click (the menu).
SELECT_MODIFIER: Final = "Cmd" if sys.platform == "darwin" else "Ctrl"
# Accessible descriptions list at most this many rows; the table view has every one.
DESCRIBED_ROWS: Final = 12
_NOUNS: Final[dict[str, tuple[str, str]]] = {
    "tracks": ("track", "tracks"),
    "albums": ("album", "albums"),
    "artists": ("artist", "artists"),
    "changes": ("change", "changes"),
    "files": ("file", "files"),
    "lookups": ("lookup", "lookups"),
    "requests": ("request", "requests"),
    "entries": ("entry", "entries"),
    "syncs": ("sync", "syncs"),
    "repairs": ("repair", "repairs"),
    "groups": ("group", "groups"),
    "copies": ("copy", "copies"),
    "genres": ("genre", "genres"),
}


_COUNTS = {
    "tracks": words.ANALYTICS_CHART_COUNTS_TRACKS,
    "albums": words.ANALYTICS_CHART_COUNTS_ALBUMS,
    "artists": words.ANALYTICS_CHART_COUNTS_ARTISTS,
    "changes": words.ANALYTICS_CHART_COUNTS_CHANGES,
    "files": words.ANALYTICS_CHART_COUNTS_FILES,
    "lookups": words.ANALYTICS_CHART_COUNTS_LOOKUPS,
    "requests": words.ANALYTICS_CHART_COUNTS_REQUESTS,
    "entries": words.ANALYTICS_CHART_COUNTS_ENTRIES,
    "syncs": words.ANALYTICS_CHART_COUNTS_SYNCS,
    "repairs": words.ANALYTICS_CHART_COUNTS_REPAIRS,
    "groups": words.ANALYTICS_CHART_COUNTS_GROUPS,
    "copies": words.ANALYTICS_CHART_COUNTS_COPIES,
    "genres": words.ANALYTICS_CHART_COUNTS_GENRES,
}


# ---- numbers ------------------------------------------------------------------------------------
def format_bytes(value: float) -> str:
    """``1.21 TB``, ``412 MB``, ``980 KB``, ``512 bytes`` (decimal units, three figures)."""

    return storage_size(value)


def format_duration(value: float) -> str:
    """``3:57``, ``1:02:03``; a total of a hundred hours or more as ``1,203 h``."""

    seconds = max(0, round(float(value)))
    if seconds >= 100 * 3600:
        return f"{display_number(seconds // 3600)} h"
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_percent(value: float) -> str:
    rounded = round(float(value), 1)
    if viewing_draft():
        return display_number(rounded, decimals=0 if rounded.is_integer() else 1) + "%"
    return f"{rounded:.0f}%" if rounded == int(rounded) else f"{rounded:.1f}%"


def format_value(value: float | None, unit: str) -> str:
    """One value in its unit, as the design system writes numbers (``18,402``, ``1.21 TB``)."""

    if value is None:
        return words.ANALYTICS_CHART_NO_VALUE()
    if unit == "bytes":
        return format_bytes(value)
    if unit == "seconds":
        return format_duration(value)
    if unit == "percent":
        return format_percent(value)
    if float(value) != int(value):
        return display_number(value, decimals=1)
    return display_number(int(value))


def counted(value: float | None, unit: str) -> str:
    """A value with its noun: ``1 track``, ``3,000 tracks``, ``1.21 TB``."""

    if value is not None and value >= 0 and value == int(value) and unit in _COUNTS:
        return _COUNTS[unit](n=int(value))
    text = format_value(value, unit)
    nouns = _NOUNS.get(unit)
    if nouns is None or value is None:
        return text
    return f"{text} {nouns[0] if value == 1 else nouns[1]}"


def compact(value: float, unit: str) -> str:
    """An axis tick: in full under 10,000, compact above (``10K``); sizes and times as units."""

    if unit == "bytes":
        return "0" if value == 0 else format_bytes(value)
    if unit == "seconds":
        return format_duration(value)
    if unit == "percent":
        return format_percent(value)
    magnitude = abs(value)
    if viewing_draft():
        if magnitude >= 1_000_000:
            return display_number(value / 1_000_000) + "M"
        if magnitude >= 10_000:
            return display_number(value / 1_000) + "K"
        return display_number(value, decimals=0 if value == int(value) else 1)
    if magnitude >= 1_000_000:
        return f"{value / 1_000_000:g}M"
    if magnitude >= 10_000:
        return f"{value / 1_000:g}K"
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def nice_ticks(maximum: float, count: int = 4) -> list[float]:
    """Round tick values from 0 to at least ``maximum`` (steps of 1, 2, 2.5 or 5 times 10^k)."""

    if maximum <= 0:
        return [0.0, 1.0]
    raw = maximum / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(power * f for f in (1, 2, 2.5, 5, 10) if power * f >= raw)
    ticks = [0.0]
    while ticks[-1] < maximum - 1e-9:
        ticks.append(round(ticks[-1] + step, 10))
    return ticks


# ---- colours ------------------------------------------------------------------------------------
def series_colours(result: MetricResult, tokens: dict[str, str]) -> list[QColor]:
    """Each series' colour: chart_1..3 in order, chart_other for the rest and the Other series."""

    colours: list[QColor] = []
    slot = 0
    for item in result.series:
        if item.other or slot >= len(SERIES_TOKENS):
            colours.append(QColor(tokens["chart_other"]))
        else:
            colours.append(QColor(tokens[SERIES_TOKENS[slot]]))
            slot += 1
    return colours


def part_colours(result: MetricResult, tokens: dict[str, str]) -> list[QColor]:
    """A segmented bar's parts: chart_1..3 in row order, chart_other for the rest."""

    colours: list[QColor] = []
    slot = 0
    for row in result.rows:
        if row.other or slot >= len(SERIES_TOKENS):
            colours.append(QColor(tokens["chart_other"]))
        else:
            colours.append(QColor(tokens[SERIES_TOKENS[slot]]))
            slot += 1
    return colours


def row_colour(result: MetricResult, row: MetricRow, tokens: dict[str, str]) -> QColor:
    """A single-series bar: chart_1, or chart_other for the rest, unknown or missing data."""

    return QColor(tokens["chart_other" if row.other else "chart_1"])


def _luminance(colour: QColor) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(colour.redF())
        + 0.7152 * channel(colour.greenF())
        + 0.0722 * channel(colour.blueF())
    )


def ink_on(colour: QColor) -> QColor:
    """A label inside a fill: near-black on a light fill, white on a dark one (both themes)."""

    light = THEME_TOKENS["light"]
    return QColor(light["text"] if _luminance(colour) > 0.36 else light["accent_ink"])


def drill_for(result: MetricResult, row_index: int, series_index: int) -> Drill | None:
    """Where one mark leads: its row's drill, else its series' drill."""

    if not 0 <= row_index < len(result.rows):
        return None
    row = result.rows[row_index]
    if row.drill is not None and (len(result.series) == 1 or result.form == "segmented"):
        return row.drill
    if 0 <= series_index < len(result.series) and result.series[series_index].drill is not None:
        return result.series[series_index].drill
    return row.drill


def selectable_drill(drill: Drill | None) -> bool:
    """0.8.61: whether a mark can join a multi-selection: it opens tracks in Library for one
    facet (a bar, slice or point of a Library chart; not a whole-library link or a workspace)."""

    if not drill:
        return False
    return drill.get("kind") == "library" and isinstance(drill.get("facet"), dict)


def combined_drill(drills: Sequence[Drill]) -> Drill | None:
    """0.8.61: the drill-down of several selected marks: the tracks of any of them (``facets``,
    each with its label), named by their labels, at the level the chart counted."""

    chosen = [drill for drill in drills if selectable_drill(drill)]
    if not chosen:
        return None
    if len(chosen) == 1:
        return chosen[0]
    labels = [str(drill.get("label", "")) for drill in chosen]
    more = f" and {len(labels) - 3:,} more" if len(labels) > 3 else ""
    return {
        "kind": "library",
        "facet": chosen[0]["facet"],
        "facets": [{**drill["facet"], "label": str(drill.get("label", ""))} for drill in chosen],
        "label": ", ".join(labels[:3]) + more,
        "level": str(chosen[0].get("level", "tracks")),
    }


def describe(result: MetricResult) -> str:
    """The figure in words for assistive technology (a few rows; the table has them all)."""

    parts: list[str] = []
    if result.subtitle:
        parts.append(result.subtitle)
    if result.empty:
        parts.append(result.note or words.ANALYTICS_CHART_EMPTY())
        return " ".join(parts)
    rows = result.rows[:DESCRIBED_ROWS]
    for row in rows:
        if len(result.series) == 1:
            value = row.values[0]
            share = result.share(value)
            text = f"{row.label}: {counted(value, row.unit or result.unit)}"
            if share is not None:
                text += f" ({format_percent(share * 100)})"
        else:
            values = ", ".join(
                f"{item.label} {format_value(value, result.unit)}"
                for item, value in zip(result.series, row.values, strict=False)
            )
            text = f"{row.label}: {values}"
        parts.append(text + ".")
    if len(result.rows) > DESCRIBED_ROWS:
        parts.append(words.ANALYTICS_CHART_MORE_ROWS(n=len(result.rows) - DESCRIBED_ROWS))
    if result.note:
        parts.append(result.note)
    return " ".join(parts)


# ---- the chart ---------------------------------------------------------------------------------
@dataclass(slots=True)
class _Mark:
    row: int
    series: int
    rect: QRectF
    target: QRectF
    colour: QColor
    value: float | None
    rounded: str = ""  # "right", "top", "all" or "" (which corners are the data end)


class ChartView(QWidget):
    """One figure, painted in its form, focusable and hoverable; ``activated`` opens a mark.

    0.8.61: ``selection_changed`` follows the multi-selection (``selected_marks``),
    ``selection_opened`` asks to open it (Enter with marks selected) and ``menu_requested``
    (global position, mark index or -1) asks for the chart's menu (a right-click, the Menu key,
    Shift+F10 or a long press)."""

    activated = Signal(int, int)
    selection_changed = Signal()
    selection_opened = Signal()
    menu_requested = Signal(QPoint, int)

    def __init__(
        self,
        result: MetricResult | None = None,
        parent: QWidget | None = None,
        *,
        compact_height: bool = False,
        thin: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("chartView")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._compact = compact_height
        self._thin = thin
        self._result: MetricResult | None = None
        self._source: MetricResult | None = None
        self._marks: list[_Mark] = []
        self._hover: int | None = None
        self._focus_mark = 0
        self._crosshair_x: float | None = None
        self._labels: list[tuple[QRectF, str, str, Qt.AlignmentFlag]] = []
        self._grid: list[tuple[float, str]] = []
        self._plot = QRectF()
        self._points: list[list[QPointF | None]] = []
        # 0.8.61: the selected marks as (row, series), in the order chosen.
        self._selection: list[tuple[int, int]] = []
        self._plain_click_selects = False
        self._press: QPointF | None = None
        self._long_pressed = False
        self._press_timer = QTimer(self)
        self._press_timer.setSingleShot(True)
        self._press_timer.setInterval(LONG_PRESS_MS)
        self._press_timer.timeout.connect(self._long_press)
        self._menu_at = 0.0
        if result is not None:
            self.set_result(result)

    # -- data ----------------------------------------------------------------------------------
    @property
    def result(self) -> MetricResult | None:
        return self._result

    def set_result(self, result: MetricResult) -> None:
        changed = self._result is not None and (
            [row.drill for row in self._result.rows] != [row.drill for row in result.rows]
        )
        self._source = result
        self._result = result = display_result(result)
        self._hover = None
        self._focus_mark = 0
        if changed and self._selection:
            # New figures: their marks may stand for other tracks.
            self._selection = []
            self.selection_changed.emit()
        self.setAccessibleName(result.title)
        self._describe()
        self.setToolTip("")
        self._relayout()
        self.updateGeometry()
        self.update()

    # -- the selection (0.8.61) ------------------------------------------------------------
    def set_plain_click_selects(self, selects: bool) -> None:
        """The "Clicking a chart" setting: a plain click selects a mark (True) or opens it."""

        self._plain_click_selects = selects

    @property
    def plain_click_selects(self) -> bool:
        return self._plain_click_selects

    def mark_drill(self, index: int) -> Drill | None:
        result = self._result
        if result is None or not 0 <= index < len(self._marks):
            return None
        mark = self._marks[index]
        return drill_for(result, mark.row, mark.series)

    def drill_caption(self, row: int, series: int) -> str:
        """Describe the mark without passing a translated label back as a drill."""

        source = self._source
        shown = self._result
        if source is None or shown is None:
            return ""
        drill = drill_for(source, row, series)
        name = str((drill or {}).get("label", ""))
        if not viewing_draft():
            return name
        if name == source.rows[row].label:
            return shown.rows[row].label
        return note(name)

    def selectable(self, index: int) -> bool:
        return selectable_drill(self.mark_drill(index))

    def selected_marks(self) -> list[tuple[int, int]]:
        """The selected marks as (row, series), in the order chosen."""

        return list(self._selection)

    def selected_drills(self) -> list[Drill]:
        result = self._result
        if result is None:
            return []
        found = (drill_for(result, row, series) for row, series in self._selection)
        return [drill for drill in found if drill is not None]

    def is_selected(self, index: int) -> bool:
        if not 0 <= index < len(self._marks):
            return False
        mark = self._marks[index]
        return (mark.row, mark.series) in self._selection

    def toggle_mark(self, index: int) -> bool:
        """Add the mark to the selection or take it out; False when it cannot be selected."""

        if not self.selectable(index):
            return False
        mark = self._marks[index]
        key = (mark.row, mark.series)
        if key in self._selection:
            self._selection.remove(key)
        else:
            self._selection.append(key)
        self._selection_changed()
        return True

    def select_only(self, index: int) -> bool:
        if not self.selectable(index):
            return False
        mark = self._marks[index]
        self._selection = [(mark.row, mark.series)]
        self._selection_changed()
        return True

    def set_selection(self, marks: Sequence[tuple[int, int]]) -> None:
        """Select exactly ``marks`` (row, series) that can be selected (the table's rows)."""

        result = self._result
        chosen: list[tuple[int, int]] = []
        for row, series in marks:
            drill = None if result is None else drill_for(result, row, series)
            if selectable_drill(drill) and (row, series) not in chosen:
                chosen.append((row, series))
        if chosen != self._selection:
            self._selection = chosen
            self._selection_changed()

    def clear_selection(self) -> None:
        if self._selection:
            self._selection = []
            self._selection_changed()

    def _selection_changed(self) -> None:
        self._describe()
        self.update()
        self.selection_changed.emit()

    def _describe(self) -> None:
        result = self._result
        if result is None:
            return
        text = describe(result)
        if self._selection:
            names = [
                result.rows[row].label for row, _series in self._selection if row < len(result.rows)
            ]
            text += (
                " "
                + words.ANALYTICS_CHART_SELECTION(
                    n=len(names), names=", ".join(names[:DESCRIBED_ROWS])
                )
                + "."
            )
        self.setAccessibleDescription(text)

    def _request_menu(self, position: QPoint, index: int) -> None:
        # One menu per gesture: the Menu key's own context-menu event, or a long press's
        # release, does not open a second one.
        now = time.monotonic()
        if now - self._menu_at < 0.4:
            return
        self._menu_at = now
        self.menu_requested.emit(position, index)

    def _focus_point(self) -> QPoint:
        if not self._marks:
            return self.mapToGlobal(self.rect().center())
        return self.mapToGlobal(self._marks[self._focus_mark].rect.center().toPoint())

    def _long_press(self) -> None:
        if self._press is None:
            return
        self._long_pressed = True
        index = self._mark_at(self._press)
        self._request_menu(self.mapToGlobal(self._press.toPoint()), -1 if index is None else index)

    def marks(self) -> list[_Mark]:
        """The painted marks (for tests and the keyboard)."""

        return list(self._marks)

    # -- sizes ---------------------------------------------------------------------------------
    def _metrics(self) -> QFontMetricsF:
        return QFontMetricsF(self.font())

    def _scale(self) -> float:
        return max(0.8, self._metrics().height() / 16.0)

    def _row_height(self) -> float:
        return max(MIN_TARGET, self._metrics().height() + 10)

    def _plot_height(self) -> float:
        lines = 4.5 if self._compact else 8.0
        return self._metrics().height() * lines

    def sizeHint(self) -> QSize:
        return QSize(360, self._preferred_height())

    def minimumSizeHint(self) -> QSize:
        return QSize(200, self._preferred_height())

    def _preferred_height(self) -> int:
        result = self._result
        line = self._metrics().height()
        if result is None or result.empty:
            if viewing_draft() and result is not None and result.note:
                height = _wrapped_height(self._metrics(), result.note, self.width() - 4)
                return max(round(line * 3), math.ceil(height) + 4)
            return round(line * 3)
        form = result.form
        if form in {"bars", "stacked_bars"}:
            return round(len(result.rows) * self._row_height() + 8)
        if form == "segmented":
            height = THIN_SEGMENT_HEIGHT if self._thin else SEGMENT_HEIGHT * self._scale()
            return round(height + 8)
        return round(self._plot_height() + line * 2.4 + 12)

    # -- layout --------------------------------------------------------------------------------
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._relayout()
        if (
            viewing_draft()
            and event.size().width() != event.oldSize().width()
            and self._result is not None
            and self._result.empty
        ):
            self.updateGeometry()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._relayout()
            self.updateGeometry()

    def _tokens(self) -> dict[str, str]:
        return theme_tokens(self)

    def _relayout(self) -> None:
        self._marks = []
        self._labels = []
        self._grid = []
        self._points = []
        self._plot = QRectF()
        result = self._result
        if result is None or result.empty or self.width() <= 0:
            return
        tokens = self._tokens()
        form = result.form
        if form == "bars":
            self._layout_bars(result, tokens)
        elif form == "stacked_bars":
            self._layout_stacked_bars(result, tokens)
        elif form == "segmented":
            self._layout_segmented(result, tokens)
        elif form in {"line", "area"}:
            self._layout_line(result, tokens)
        else:
            self._layout_columns(result, tokens, stacked=form == "stacked_columns")
        self._focus_mark = min(self._focus_mark, max(0, len(self._marks) - 1))

    def _label_width(self, result: MetricResult) -> float:
        metrics = self._metrics()
        widest = max((metrics.horizontalAdvance(row.label) for row in result.rows), default=0)
        return min(widest + 12, self.width() * 0.4)

    def _tip_text(self, result: MetricResult, row: MetricRow) -> str:
        value = row.values[0] if row.values else None
        share = result.share(value) if len(result.series) == 1 else None
        if share is not None and result.unit not in {"seconds"}:
            return format_percent(share * 100)
        if len(row.values) > 1:
            return format_value(sum(item or 0 for item in row.values), result.unit)
        return format_value(value, row.unit or result.unit)

    def _layout_bars(self, result: MetricResult, tokens: dict[str, str]) -> None:
        metrics = self._metrics()
        row_height = self._row_height()
        label_width = self._label_width(result)
        tips = [self._tip_text(result, row) for row in result.rows]
        tip_width = max((metrics.horizontalAdvance(text) for text in tips), default=0) + 10
        left = label_width
        right = self.width() - tip_width - 8
        span = max(10.0, right - left)
        largest = max((row.values[0] or 0 for row in result.rows), default=0) or 1
        thickness = min(BAR_MAX * self._scale() * 0.75, row_height - 8)
        for index, row in enumerate(result.rows):
            top = 4 + index * row_height
            value = row.values[0] or 0
            length = max(0.0, span * value / largest)
            rect = QRectF(left, top + (row_height - thickness) / 2, max(length, 1.5), thickness)
            target = QRectF(0, top, self.width(), row_height)
            self._marks.append(
                _Mark(index, 0, rect, target, row_colour(result, row, tokens), value, "right")
            )
            label_rect = QRectF(0, top, label_width - 8, row_height)
            self._labels.append((label_rect, row.label, "text2", Qt.AlignmentFlag.AlignLeft))
            tip_rect = QRectF(rect.right() + 6, top, tip_width, row_height)
            self._labels.append((tip_rect, tips[index], "text2", Qt.AlignmentFlag.AlignLeft))

    def _layout_stacked_bars(self, result: MetricResult, tokens: dict[str, str]) -> None:
        metrics = self._metrics()
        row_height = self._row_height()
        label_width = self._label_width(result)
        totals = [sum(value or 0 for value in row.values) for row in result.rows]
        tips = [format_value(total, result.unit) for total in totals]
        tip_width = max((metrics.horizontalAdvance(text) for text in tips), default=0) + 10
        left = label_width
        span = max(10.0, self.width() - tip_width - 8 - left)
        largest = max(totals, default=0) or 1
        thickness = min(BAR_MAX * self._scale() * 0.75, row_height - 8)
        colours = series_colours(result, tokens)
        for index, row in enumerate(result.rows):
            top = 4 + index * row_height
            x = left
            nonzero = [position for position, value in enumerate(row.values) if (value or 0) > 0]
            for series_index, value in enumerate(row.values):
                if not value:
                    continue
                width = span * value / largest
                last = series_index == nonzero[-1]
                drawn = max(1.0, width - (0 if last else SURFACE_GAP))
                rect = QRectF(x, top + (row_height - thickness) / 2, drawn, thickness)
                self._marks.append(
                    _Mark(
                        index,
                        series_index,
                        rect,
                        QRectF(x, top, max(width, 2.0), row_height),
                        colours[series_index],
                        value,
                        "right" if last else "",
                    )
                )
                x += width
            self._labels.append(
                (
                    QRectF(0, top, label_width - 8, row_height),
                    row.label,
                    "text2",
                    Qt.AlignmentFlag.AlignLeft,
                )
            )
            self._labels.append(
                (
                    QRectF(x + 6, top, tip_width, row_height),
                    tips[index],
                    "text2",
                    Qt.AlignmentFlag.AlignLeft,
                )
            )

    def _layout_segmented(self, result: MetricResult, tokens: dict[str, str]) -> None:
        total = sum(row.values[0] or 0 for row in result.rows) or 1
        height = THIN_SEGMENT_HEIGHT if self._thin else SEGMENT_HEIGHT * self._scale()
        top = 4.0
        width = self.width() - 2.0
        colours = part_colours(result, tokens)
        visible = [index for index, row in enumerate(result.rows) if (row.values[0] or 0) > 0]
        x = 1.0
        metrics = self._metrics()
        for index in visible:
            row = result.rows[index]
            value = row.values[0] or 0
            span = width * value / total
            last = index == visible[-1]
            drawn = max(1.0, span - (0 if last else SURFACE_GAP))
            rect = QRectF(x, top, drawn, height)
            self._marks.append(
                _Mark(
                    index,
                    0,
                    rect,
                    QRectF(x, 0, max(span, 2.0), height + 8),
                    colours[index],
                    value,
                    "all",
                )
            )
            if not self._thin:
                text = format_percent(value / total * 100)
                if metrics.horizontalAdvance(text) + 12 <= drawn:
                    self._labels.append(
                        (rect.adjusted(6, 0, -4, 0), text, "ink", Qt.AlignmentFlag.AlignLeft)
                    )
            x += span

    def _axis(self, maximum: float, unit: str) -> tuple[list[float], float]:
        metrics = self._metrics()
        ticks = nice_ticks(maximum)
        width = max(metrics.horizontalAdvance(compact(tick, unit)) for tick in ticks) + 10
        return ticks, width

    def _layout_columns(
        self, result: MetricResult, tokens: dict[str, str], *, stacked: bool
    ) -> None:
        metrics = self._metrics()
        rows = result.rows
        totals = [
            sum(value or 0 for value in row.values) if stacked else (row.values[0] or 0)
            for row in rows
        ]
        largest = max(totals, default=0)
        ticks, axis_width = self._axis(largest, result.unit)
        top_value = ticks[-1] or 1
        line = metrics.height()
        # The top margin holds the direct label of the tallest column.
        plot = QRectF(axis_width, line * 1.3, self.width() - axis_width - 2, self._plot_height())
        self._plot = plot
        for tick in ticks:
            y = plot.bottom() - plot.height() * tick / top_value
            self._grid.append((y, compact(tick, result.unit)))
        band = plot.width() / max(1, len(rows))
        width = max(2.0, min(BAR_MAX * self._scale(), band - SURFACE_GAP))
        colours = series_colours(result, tokens)
        for index, row in enumerate(rows):
            x = plot.left() + band * index + (band - width) / 2
            target = QRectF(plot.left() + band * index, plot.top(), band, plot.height())
            if stacked:
                bottom = plot.bottom()
                nonzero = [
                    position for position, value in enumerate(row.values) if (value or 0) > 0
                ]
                for series_index, value in enumerate(row.values):
                    if not value:
                        continue
                    height = plot.height() * value / top_value
                    last = series_index == nonzero[-1]
                    drawn = max(1.0, height - (0 if last else SURFACE_GAP))
                    rect = QRectF(x, bottom - drawn, width, drawn)
                    segment_target = QRectF(target.left(), bottom - height, band, max(height, 6))
                    self._marks.append(
                        _Mark(
                            index,
                            series_index,
                            rect,
                            segment_target,
                            colours[series_index],
                            value,
                            "top" if last else "",
                        )
                    )
                    bottom -= height
                if not nonzero:
                    self._marks.append(
                        _Mark(
                            index,
                            0,
                            QRectF(x, plot.bottom(), width, 0),
                            target,
                            colours[0],
                            0.0,
                            "",
                        )
                    )
            else:
                value = row.values[0] or 0
                height = plot.height() * value / top_value
                rect = QRectF(x, plot.bottom() - height, width, height)
                self._marks.append(
                    _Mark(index, 0, rect, target, row_colour(result, row, tokens), value, "top")
                )
        self._x_labels(result, plot, band)
        # Direct labels: the largest column and the latest (never a number on every column).
        if rows and largest > 0:
            chosen = {totals.index(largest), len(rows) - 1}
            for index in sorted(chosen):
                if totals[index] <= 0:
                    continue
                y = plot.bottom() - plot.height() * totals[index] / top_value
                text = format_value(totals[index], result.unit)
                width = metrics.horizontalAdvance(text) + 8
                center = plot.left() + band * index + band / 2
                left = min(max(0.0, center - width / 2), self.width() - width)
                rect = QRectF(left, max(0.0, y - line - 2), width, line)
                self._labels.append((rect, text, "text2", Qt.AlignmentFlag.AlignHCenter))

    def _x_labels(self, result: MetricResult, plot: QRectF, band: float) -> None:
        metrics = self._metrics()
        rows = result.rows
        if not rows:
            return
        widest = max(metrics.horizontalAdvance(row.label) for row in rows) + 8
        step = max(1, math.ceil(widest / max(band, 1)))
        line = metrics.height()
        chosen = list(range(0, len(rows), step))
        last = len(rows) - 1
        if chosen[-1] != last:
            # The latest label always shows; it replaces a neighbour it would overlap.
            if (last - chosen[-1]) * band < widest and len(chosen) > 1:
                chosen.pop()
            chosen.append(last)
        kept: list[tuple[QRectF, str]] = []
        for index in chosen:
            center = plot.left() + band * index + band / 2
            text = rows[index].label
            width = min(widest, metrics.horizontalAdvance(text) + 8)
            left = min(max(0.0, center - width / 2), self.width() - width)
            rect = QRectF(left, plot.bottom() + 4, width, line)
            if kept and rect.left() < kept[-1][0].right() + 6:
                # Labels never overlap: the latest one wins over its neighbour.
                if index != last:
                    continue
                kept.pop()
            kept.append((rect, text))
        for rect, text in kept:
            self._labels.append((rect, text, "muted", Qt.AlignmentFlag.AlignHCenter))

    def _layout_line(self, result: MetricResult, tokens: dict[str, str]) -> None:
        metrics = self._metrics()
        rows = result.rows
        values = [value for row in rows for value in row.values if value is not None]
        largest = max(values, default=0)
        ticks, axis_width = self._axis(largest, result.unit)
        top_value = ticks[-1] or 1
        line = metrics.height()
        end_label = (
            format_value(rows[-1].values[0], result.unit)
            if rows and len(result.series) == 1
            else ""
        )
        right_pad = metrics.horizontalAdvance(end_label) + 12 if end_label else 8
        plot = QRectF(
            axis_width, line * 0.6, self.width() - axis_width - right_pad, self._plot_height()
        )
        self._plot = plot
        for tick in ticks:
            y = plot.bottom() - plot.height() * tick / top_value
            self._grid.append((y, compact(tick, result.unit)))
        count = len(rows)
        step = plot.width() / max(1, count - 1) if count > 1 else 0.0
        colours = series_colours(result, tokens)
        self._points = []
        for series_index in range(len(result.series)):
            points: list[QPointF | None] = []
            for index, row in enumerate(rows):
                value = row.values[series_index] if series_index < len(row.values) else None
                if value is None:
                    points.append(None)
                    continue
                x = plot.left() + step * index if count > 1 else plot.center().x()
                y = plot.bottom() - plot.height() * value / top_value
                points.append(QPointF(x, y))
            self._points.append(points)
        band = step if count > 1 else plot.width()
        for index, row in enumerate(rows):
            x = plot.left() + step * index if count > 1 else plot.center().x()
            target = QRectF(
                x - max(band / 2, MIN_TARGET / 2), plot.top(), max(band, MIN_TARGET), plot.height()
            )
            first = next(
                (position for position, value in enumerate(row.values) if value is not None),
                0,
            )
            point = self._points[first][index] if self._points else None
            rect = QRectF(x - 4, (point.y() if point else plot.bottom()) - 4, 8, 8)
            self._marks.append(
                _Mark(
                    index,
                    first,
                    rect,
                    target,
                    colours[first],
                    row.values[first] if row.values else None,
                )
            )
        self._x_labels(result, plot, band if count > 1 else plot.width())
        last_point = self._points[0][-1] if self._points and self._points[0] else None
        if end_label and last_point is not None:
            point = last_point
            self._labels.append(
                (
                    QRectF(point.x() + 8, max(0.0, point.y() - line / 2), right_pad - 8, line),
                    end_label,
                    "text2",
                    Qt.AlignmentFlag.AlignLeft,
                )
            )

    # -- painting ------------------------------------------------------------------------------
    def paintEvent(self, event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            tokens = self._tokens()
            result = self._result
            surface = QColor(tokens["surface"])
            if result is None or result.empty:
                painter.setPen(QColor(tokens["muted"]))
                text = (
                    words.ANALYTICS_CHART_EMPTY()
                    if result is None
                    else (result.note or words.ANALYTICS_CHART_EMPTY())
                )
                painter.drawText(
                    QRectF(self.rect()).adjusted(0, 0, -4, 0),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                    | int(Qt.TextFlag.TextWordWrap),
                    text,
                )
                return
            grid = QPen(QColor(tokens["line"]), 1)
            if self._grid:
                label_font = QFont(self.font())
                label_font.setPointSizeF(max(6.0, self.font().pointSizeF() * 0.9))
                painter.setFont(label_font)
                for y, text in self._grid:
                    painter.setPen(grid)
                    painter.drawLine(QPointF(self._plot.left(), y), QPointF(self._plot.right(), y))
                    painter.setPen(QColor(tokens["muted"]))
                    painter.drawText(
                        QRectF(0, y - 10, self._plot.left() - 6, 20),
                        int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                        text,
                    )
                painter.setFont(self.font())
            if result.form in {"line", "area"}:
                self._paint_lines(painter, result, tokens, surface)
            else:
                for index, mark in enumerate(self._marks):
                    colour = QColor(mark.colour)
                    if index == self._hover:
                        colour = (
                            colour.lighter(118)
                            if surface.lightnessF() < 0.5
                            else colour.darker(112)
                        )
                    self._paint_mark(painter, mark, colour)
            self._paint_selection(painter, result, tokens)
            self._paint_labels(painter, tokens)
            if self.hasFocus() and self._marks:
                mark = self._marks[self._focus_mark]
                painter.setPen(QPen(QColor(tokens["focus"]), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                focus_rect = (
                    mark.rect.adjusted(-3, -3, 3, 3)
                    if result.form not in {"line", "area"}
                    else QRectF(
                        mark.rect.center().x() - 1, self._plot.top(), 2, self._plot.height()
                    )
                )
                painter.drawRoundedRect(focus_rect, 4, 4)

    def _paint_selection(
        self, painter: QPainter, result: MetricResult, tokens: dict[str, str]
    ) -> None:
        """0.8.61: each selected mark hatched and outlined in the text colour, so a selection
        reads without colour (and apart from the focus ring, which is wider and rounder)."""

        if not self._selection:
            return
        ink = QColor(tokens["text"])
        hatch = QColor(ink)
        hatch.setAlphaF(0.55)
        line = result.form in {"line", "area"}
        for mark in self._marks:
            if (mark.row, mark.series) not in self._selection:
                continue
            if line:
                band = QRectF(mark.target)
                band.setWidth(max(6.0, min(band.width(), 14.0)))
                band.moveCenter(QPointF(mark.rect.center().x(), mark.target.center().y()))
                wash = QColor(hatch)
                wash.setAlphaF(0.25)
                painter.fillRect(band, QBrush(wash, Qt.BrushStyle.BDiagPattern))
                painter.setPen(QPen(ink, 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(mark.rect.center(), 7.0, 7.0)
                continue
            rect = QRectF(mark.rect)
            if rect.height() < 4:
                # A zero (or tiny) mark: a short bar at its foot stands for it.
                rect = QRectF(rect.left(), rect.bottom() - 4, max(rect.width(), 6.0), 4)
            if rect.width() < 4:
                rect = QRectF(rect.left(), rect.top(), 4, rect.height())
            painter.fillRect(rect, QBrush(hatch, Qt.BrushStyle.BDiagPattern))
            painter.setPen(QPen(ink, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-1, -1, 1, 1))

    def _paint_mark(self, painter: QPainter, mark: _Mark, colour: QColor) -> None:
        rect = mark.rect
        if rect.width() <= 0 or rect.height() <= 0:
            return
        radius = min(END_RADIUS, rect.width() / 2, rect.height() / 2)
        path = QPainterPath()
        if mark.rounded == "all":
            path.addRoundedRect(rect, radius, radius)
        elif mark.rounded == "right":
            path.moveTo(rect.left(), rect.top())
            path.lineTo(rect.right() - radius, rect.top())
            path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + radius)
            path.lineTo(rect.right(), rect.bottom() - radius)
            path.quadTo(rect.right(), rect.bottom(), rect.right() - radius, rect.bottom())
            path.lineTo(rect.left(), rect.bottom())
            path.closeSubpath()
        elif mark.rounded == "top":
            path.moveTo(rect.left(), rect.bottom())
            path.lineTo(rect.left(), rect.top() + radius)
            path.quadTo(rect.left(), rect.top(), rect.left() + radius, rect.top())
            path.lineTo(rect.right() - radius, rect.top())
            path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + radius)
            path.lineTo(rect.right(), rect.bottom())
            path.closeSubpath()
        else:
            path.addRect(rect)
        painter.fillPath(path, colour)

    def _paint_lines(
        self, painter: QPainter, result: MetricResult, tokens: dict[str, str], surface: QColor
    ) -> None:
        colours = series_colours(result, tokens)
        for series_index, points in enumerate(self._points):
            colour = colours[series_index]
            segments: list[list[QPointF]] = [[]]
            for point in points:
                if point is None:
                    if segments[-1]:
                        segments.append([])
                else:
                    segments[-1].append(point)
            for segment in segments:
                if not segment:
                    continue
                if result.form == "area" and len(segment) > 1:
                    area = QPainterPath(QPointF(segment[0].x(), self._plot.bottom()))
                    for point in segment:
                        area.lineTo(point)
                    area.lineTo(QPointF(segment[-1].x(), self._plot.bottom()))
                    area.closeSubpath()
                    wash = QColor(colour)
                    wash.setAlphaF(0.12)
                    painter.fillPath(area, wash)
                if len(segment) > 1:
                    path = QPainterPath(segment[0])
                    for point in segment[1:]:
                        path.lineTo(point)
                    pen = QPen(colour, 2)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                    painter.strokePath(path, pen)
            # The end marker, with a surface ring.
            last = next((point for point in reversed(points) if point is not None), None)
            if last is not None:
                painter.setPen(QPen(surface, 2))
                painter.setBrush(colour)
                painter.drawEllipse(last, 4.5, 4.5)
        if self._crosshair_x is not None or (self.hasFocus() and self._marks):
            x = (
                self._crosshair_x
                if self._crosshair_x is not None
                else self._marks[self._focus_mark].rect.center().x()
            )
            painter.setPen(QPen(QColor(tokens["line_strong"]), 1))
            painter.drawLine(QPointF(x, self._plot.top()), QPointF(x, self._plot.bottom()))
            index = self._hover if self._hover is not None else self._focus_mark
            for series_index, points in enumerate(self._points):
                point = points[index] if 0 <= index < len(points) else None
                if point is not None:
                    painter.setPen(QPen(surface, 2))
                    painter.setBrush(colours[series_index])
                    painter.drawEllipse(point, 4.5, 4.5)

    def _paint_labels(self, painter: QPainter, tokens: dict[str, str]) -> None:
        metrics = self._metrics()
        for rect, text, role, alignment in self._labels:
            if role == "ink":
                mark = next((m for m in self._marks if m.rect.contains(rect.center())), None)
                painter.setPen(ink_on(mark.colour) if mark is not None else QColor(tokens["text"]))
            else:
                painter.setPen(QColor(tokens[role]))
            elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
            painter.drawText(rect, int(alignment | Qt.AlignmentFlag.AlignVCenter), elided)

    # -- interaction ---------------------------------------------------------------------------
    def _mark_at(self, position: QPointF) -> int | None:
        for index, mark in enumerate(self._marks):
            if mark.target.contains(position):
                return index
        return None

    def tooltip_html(self, index: int) -> str:
        """The value first (strong), then what it is: the tooltip of one mark."""

        result = self._result
        if result is None or not 0 <= index < len(self._marks):
            return ""
        mark = self._marks[index]
        row = result.rows[mark.row]
        unit = row.unit or result.unit
        lines: list[str] = []
        if (
            result.form in {"line", "area", "stacked_columns", "stacked_bars"}
            and len(result.series) > 1
        ):
            lines.append(f"<b>{html.escape(row.label)}</b>")
            for item, value in zip(result.series, row.values, strict=False):
                lines.append(f"{html.escape(counted(value, unit))} · {html.escape(item.label)}")
        else:
            value = row.values[mark.series] if mark.series < len(row.values) else None
            strong = counted(value, unit)
            share = result.share(value) if len(result.series) == 1 else None
            if share is not None:
                strong += f" · {format_percent(share * 100)}"
            label = row.label
            if len(result.series) > 1:
                label = f"{result.series[mark.series].label}, {label}"
            lines.append(f"<b>{html.escape(strong)}</b>")
            lines.append(html.escape(label))
        if row.detail:
            lines.append(html.escape(row.detail))
        drill = drill_for(result, mark.row, mark.series)
        if (mark.row, mark.series) in self._selection:
            lines.append(html.escape(words.ANALYTICS_CHART_TOTAL(n=len(self._selection))))
        if drill is not None:
            name = self.drill_caption(mark.row, mark.series)
            if not selectable_drill(drill):
                lines.append(html.escape(words.ANALYTICS_CHART_CLICK(name=name)))
            elif self._plain_click_selects:
                lines.append(
                    html.escape(
                        words.ANALYTICS_CHART_SELECT_TIP(modifier=SELECT_MODIFIER, name=name)
                    )
                )
            else:
                lines.append(html.escape(words.ANALYTICS_CHART_CLICK(name=name)))
                lines.append(html.escape(words.ANALYTICS_CHART_SPACE(modifier=SELECT_MODIFIER)))
        return "<br>".join(lines)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
            self._long_pressed = False
            self._press_timer.start()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if self._press is not None and (position - self._press).manhattanLength() > LONG_PRESS_SLOP:
            self._press_timer.stop()
        index = self._mark_at(position)
        result = self._result
        if result is not None and result.form in {"line", "area"} and self._plot.contains(position):
            self._crosshair_x = self._marks[index].rect.center().x() if index is not None else None
        else:
            self._crosshair_x = None
        if index != self._hover:
            self._hover = index
            self.update()
        if index is None:
            QToolTip.hideText()
            self.unsetCursor()
        else:
            QToolTip.showText(event.globalPosition().toPoint(), self.tooltip_html(index), self)
            has_drill = (
                result is not None
                and drill_for(result, self._marks[index].row, self._marks[index].series) is not None
            )
            if has_drill:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover = None
        self._crosshair_x = None
        QToolTip.hideText()
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_timer.stop()
            self._press = None
            if self._long_pressed:
                # The long press opened the menu; its release is not a click.
                self._long_pressed = False
                event.accept()
                return
            index = self._mark_at(event.position())
            if index is not None:
                self._focus_mark = index
                adding = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                if adding or (self._plain_click_selects and self.selectable(index)):
                    if adding:
                        self.toggle_mark(index)
                    elif self._selection == [self._mark_key(index)]:
                        self.clear_selection()
                    else:
                        self.select_only(index)
                    self.update()
                    event.accept()
                    return
                mark = self._marks[index]
                self.activated.emit(mark.row, mark.series)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        # With "Clicking a chart" on select, a double-click opens the mark's tracks.
        if event.button() == Qt.MouseButton.LeftButton and self._plain_click_selects:
            index = self._mark_at(event.position())
            if index is not None and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                mark = self._marks[index]
                self.activated.emit(mark.row, mark.series)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if event.reason() == QContextMenuEvent.Reason.Mouse:
            index = self._mark_at(QPointF(event.pos()))
            position = event.globalPos()
        else:
            index = self._focus_mark if self._marks else None
            position = self._focus_point()
        self._request_menu(position, -1 if index is None else index)
        event.accept()

    def _mark_key(self, index: int) -> tuple[int, int]:
        mark = self._marks[index]
        return mark.row, mark.series

    def focus_mark(self) -> int:
        return self._focus_mark

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._marks:
            super().keyPressEvent(event)
            return
        key = event.key()
        index = self._focus_mark
        if key in {Qt.Key.Key_Right, Qt.Key.Key_Down}:
            index = min(len(self._marks) - 1, index + 1)
        elif key in {Qt.Key.Key_Left, Qt.Key.Key_Up}:
            index = max(0, index - 1)
        elif key == Qt.Key.Key_Home:
            index = 0
        elif key == Qt.Key.Key_End:
            index = len(self._marks) - 1
        elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            # 0.8.61: Enter opens the selected marks together, else the focused one.
            if self._selection:
                self.selection_opened.emit()
            else:
                mark = self._marks[index]
                self.activated.emit(mark.row, mark.series)
            event.accept()
            return
        elif key == Qt.Key.Key_Space:
            # 0.8.61: Space selects the focused mark (or takes it out); a mark that cannot be
            # selected opens, as Space did before.
            if not self.toggle_mark(index):
                mark = self._marks[index]
                self.activated.emit(mark.row, mark.series)
            else:
                self._show_focus_tip()
            event.accept()
            return
        elif key == Qt.Key.Key_Menu or (
            key == Qt.Key.Key_F10 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._request_menu(self._focus_point(), index)
            event.accept()
            return
        elif key == Qt.Key.Key_Escape and self._selection:
            # 0.8.61: Esc clears the selection first.
            self.clear_selection()
            event.accept()
            return
        elif key == Qt.Key.Key_Escape and QToolTip.isVisible():
            # Esc hides the value; with no value shown it reaches Help and the window.
            QToolTip.hideText()
            event.accept()
            return
        else:
            super().keyPressEvent(event)
            return
        self._focus_mark = index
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

    def _show_focus_tip(self) -> None:
        if not self._marks or not self.isVisible():
            return
        mark = self._marks[self._focus_mark]
        anchor = mark.rect.center().toPoint()
        QToolTip.showText(self.mapToGlobal(anchor), self.tooltip_html(self._focus_mark), self)


# ---- the table view ----------------------------------------------------------------------------
_SORT_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 1
_ROW_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 2


class SortItem(QTableWidgetItem):
    """A table cell that sorts by its value (a number, or text without regard to case)."""

    def __init__(self, text: str, key: float | str | None = None, row: int | None = None):
        super().__init__(text)
        self.setData(_SORT_ROLE, text.casefold() if key is None else key)
        if row is not None:
            self.setData(_ROW_ROLE, row)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        mine = self.data(_SORT_ROLE)
        theirs = other.data(_SORT_ROLE)
        if isinstance(mine, int | float) and isinstance(theirs, int | float):
            return bool(mine < theirs)
        return str(mine) < str(theirs)


# 0.8.35 (part QA): the Row height the window gives its tables, on the window (a table built
# later, a chart card's on first show, takes it; ``SettingsForm.apply_display_scale`` sets it).
TABLE_ROW_HEIGHT_PROPERTY = "tableRowHeight"


def prepare_table(table: QTableWidget) -> None:
    """Every table's contract (``docs/ui/design-spec.md`` section 10): every header sorts and
    every column resizes by dragging its edge; the last one takes the rest of the width."""

    header = table.horizontalHeader()
    header.setSectionsClickable(True)
    header.setSortIndicatorShown(True)
    header.setStretchLastSection(True)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    explain_cut_titles(header)


class ChartTable(QTableWidget):
    """A figure as a table: one row per bar, one column per series, and each row's share.

    Enter (or a double-click) opens the focused row's drill-down, as a click on its bar does.
    0.8.61: Ctrl+click (Cmd+click on a Mac) and Shift+click select several rows, which follow
    the chart's selection; Enter with several rows selected opens them together
    (``selection_opened``), and the Menu key or Shift+F10 asks for the chart's menu.
    """

    activated_row = Signal(int)
    selected_rows_changed = Signal()
    selection_opened = Signal()
    menu_requested = Signal(QPoint, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chartTable")
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.doubleClicked.connect(lambda index: self._activate(index.row()))
        prepare_table(self)
        self._result: MetricResult | None = None
        self._list_layout: PersistentTableBehavior | None = None
        self._layout_schema: tuple[str, ...] = ()
        self.itemSelectionChanged.connect(self.selected_rows_changed)

    def set_result(self, result: MetricResult) -> None:
        self._result = result
        share = result.total is not None and len(result.series) == 1
        headers = [_first_column(result)]
        if len(result.series) == 1:
            headers.append(_value_heading(result))
        else:
            headers.extend(item.label for item in result.series)
        if share:
            headers.append("Share")
        schema = (result.metric, *headers)
        if schema != self._layout_schema and self._list_layout is not None:
            self._list_layout.release()
            self._list_layout = None
        self._layout_schema = schema
        self.setSortingEnabled(False)
        self.clear()
        self.setColumnCount(len(headers))
        self.setRowCount(len(result.rows))
        self.setHorizontalHeaderLabels(headers)
        # The saved column IDs still come from the original English schema.
        column_ids = table_column_ids(self.model()) if viewing_draft() else None
        if viewing_draft():
            self.setHorizontalHeaderLabels([heading(label) for label in headers])
            result = display_result(result)
        self.setAccessibleName(words.ANALYTICS_CHART_TABLE_ACCESS(title=result.title))
        numbers = QFont(self.font())
        tabular = QFont.Tag.fromString("tnum")
        if tabular is not None:
            numbers.setFeature(tabular, 1)
        for row_index, row in enumerate(result.rows):
            # Rows keep the figure's order until a header sorts them; the first cell
            # remembers the row, so Enter opens the right drill-down after a sort.
            label = SortItem(row.label, row_index, row=row_index)
            label.setToolTip(row.detail or row.label)
            self.setItem(row_index, 0, label)
            for column, value in enumerate(row.values, start=1):
                cell = SortItem(
                    format_value(value, row.unit or result.unit),
                    -1.0 if value is None else float(value),
                )
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cell.setFont(numbers)
                self.setItem(row_index, column, cell)
            if share:
                fraction = result.share(row.values[0])
                cell = SortItem(
                    "" if fraction is None else format_percent(fraction * 100),
                    -1.0 if fraction is None else fraction,
                )
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cell.setFont(numbers)
                self.setItem(row_index, len(headers) - 1, cell)
        header = self.horizontalHeader()
        if self._list_layout is None:
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
            header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setSortingEnabled(True)
        fit_table_contents(self, minimums={0: 160})
        if self._list_layout is None:
            self._list_layout = remember_table_layout(
                self,
                getattr(self.window(), "_session_factory", None),
                f"analytics-{result.metric.replace('.', '-')}",
                column_ids=column_ids,
            )
        self._fit_height()

    def figure_row(self, table_row: int) -> int:
        """The figure's row shown at ``table_row`` (after a sort)."""

        item = self.item(table_row, 0)
        value = None if item is None else item.data(_ROW_ROLE)
        return int(value) if isinstance(value, int) else table_row

    def _activate(self, table_row: int) -> None:
        self.activated_row.emit(self.figure_row(table_row))

    def selected_figure_rows(self) -> list[int]:
        """The figure's rows selected in the table (0.8.61)."""

        rows = sorted({index.row() for index in self.selectionModel().selectedRows()})
        return [self.figure_row(row) for row in rows]

    def select_figure_rows(self, rows: Sequence[int]) -> None:
        """Select the table rows of these figure rows (the chart's selection), quietly."""

        wanted = set(rows)
        selection = self.selectionModel()
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        self.blockSignals(True)
        try:
            self.clearSelection()
            for table_row in range(self.rowCount()):
                if self.figure_row(table_row) in wanted:
                    selection.select(self.model().index(table_row, 0), flags)
        finally:
            self.blockSignals(False)

    def _fit_height(self) -> None:
        rows = self.rowCount()
        visible = min(rows, 12)
        height = self.horizontalHeader().sizeHint().height() + 4
        height += sum(self.rowHeight(index) for index in range(visible)) if rows else 24
        self.setFixedHeight(height)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self.currentRow() >= 0:
            if len(self.selected_figure_rows()) > 1:
                self.selection_opened.emit()
            else:
                self._activate(self.currentRow())
            event.accept()
            return
        if key == Qt.Key.Key_Menu or (
            key == Qt.Key.Key_F10 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._request_menu()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if event.reason() == QContextMenuEvent.Reason.Mouse:
            row = self.rowAt(event.pos().y())
            figure = self.figure_row(row) if row >= 0 else -1
            self.menu_requested.emit(event.globalPos(), figure)
        else:
            self._request_menu()
        event.accept()

    def _request_menu(self) -> None:
        row = self.currentRow()
        rect = self.visualRect(self.model().index(max(row, 0), 0))
        figure = self.figure_row(row) if row >= 0 else -1
        self.menu_requested.emit(self.viewport().mapToGlobal(rect.center()), figure)


def _first_column(result: MetricResult) -> str:
    if result.form in {"line", "area"}:
        return "Day"
    if result.form in {"stacked_columns"} or result.metric.endswith("_by_month"):
        return "Month"
    return "Item"


def _value_heading(result: MetricResult) -> str:
    unit = result.unit
    return {
        "bytes": "Size",
        "seconds": "Length",
        "percent": "Percent",
    }.get(unit, result.series[0].label if result.series else unit.capitalize())


def csv_rows(result: MetricResult) -> list[list[str]]:
    """The figure as CSV rows: raw numbers (bytes, seconds), each row's share."""

    share = result.total is not None and len(result.series) == 1
    header = [_first_column(result), "Key", *(item.label for item in result.series)]
    if share:
        header.append("Share")
    rows = [header]
    for row in result.rows:
        values = ["" if value is None else f"{value:g}" for value in row.values]
        line = [row.label, row.key, *values]
        if share:
            fraction = result.share(row.values[0])
            line.append("" if fraction is None else f"{fraction:.4f}")
        rows.append(line)
    return rows


def write_csv(result: MetricResult, path: Path) -> None:
    """Save the figure as CSV (UTF-8 with a byte-order mark, which Excel reads)."""

    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([result.title])
        if result.subtitle:
            writer.writerow([result.subtitle])
        writer.writerows(csv_rows(result))


# ---- the legend ---------------------------------------------------------------------------------
def _wrapped_height(metrics: QFontMetricsF, text: str, width: float) -> float:
    return metrics.boundingRect(
        QRectF(0, 0, max(width, 1), 10000), int(Qt.TextFlag.TextWordWrap), text
    ).height()


class ChartLegend(QWidget):
    """Swatches and names (text in ``text2``), a rectangle for bars and a line for lines."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chartLegend")
        self._entries: list[tuple[str, str, bool]] = []  # (label, token, line)
        self._height_timer = deferred_layout_timer(self, self._fit_height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_entries(self, entries: Sequence[tuple[str, str, bool]]) -> None:
        self._entries = list(entries)
        self.setVisible(bool(self._entries))
        self.setAccessibleName(
            words.ANALYTICS_CHART_LEGEND(
                labels=", ".join(label for label, _token, _line in self._entries)
            )
        )
        self.updateGeometry()
        self.update()
        self._height_timer.start()

    def entries(self) -> list[tuple[str, str, bool]]:
        return list(self._entries)

    def _rows(self, width: float) -> list[list[tuple[str, str, bool, float]]]:
        metrics = QFontMetricsF(self.font())
        rows: list[list[tuple[str, str, bool, float]]] = [[]]
        x = 0.0
        for label, token, line in self._entries:
            item_width = 18 + metrics.horizontalAdvance(label) + 16
            if viewing_draft():
                item_width = min(item_width, width)
            if rows[-1] and x + item_width > width:
                rows.append([])
                x = 0.0
            rows[-1].append((label, token, line, item_width))
            x += item_width
        return rows

    def _line_height(
        self, metrics: QFontMetricsF, row: list[tuple[str, str, bool, float]]
    ) -> float:
        if viewing_draft() and len(row) == 1:
            label, _token, _line, width = row[0]
            return max(metrics.height(), _wrapped_height(metrics, label, width - 18)) + 6
        return metrics.height() + 6

    def sizeHint(self) -> QSize:
        return QSize(300, self.heightForWidth(max(200, self.width())))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        metrics = QFontMetricsF(self.font())
        return round(sum(self._line_height(metrics, row) for row in self._rows(width)))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._height_timer.start()

    def _fit_height(self) -> None:
        height = self.heightForWidth(self.width())
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._height_timer.start()

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = QFontMetricsF(self.font())
            y = 0.0
            flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if viewing_draft():
                flags |= int(Qt.TextFlag.TextWordWrap)
            for row in self._rows(self.width()):
                line_height = self._line_height(metrics, row)
                x = 0.0
                middle = y + line_height / 2
                for label, token, line, item_width in row:
                    colour = QColor(tokens[token])
                    if line:
                        painter.setPen(
                            QPen(colour, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                        )
                        painter.drawLine(QPointF(x + 1, middle), QPointF(x + 13, middle))
                    else:
                        path = QPainterPath()
                        path.addRoundedRect(QRectF(x + 1, middle - 5, 12, 10), 2, 2)
                        painter.fillPath(path, colour)
                    painter.setPen(QColor(tokens["text2"]))
                    painter.drawText(
                        QRectF(x + 18, y, item_width - 18, line_height),
                        flags,
                        label,
                    )
                    x += item_width
                y += line_height


def legend_entries(result: MetricResult) -> list[tuple[str, str, bool]]:
    """The legend of a figure: its series (two or more), or a segmented bar's parts."""

    line = result.form in {"line", "area"}
    if result.form == "segmented":
        entries: list[tuple[str, str, bool]] = []
        slot = 0
        for row in result.rows:
            if not row.values[0]:
                continue
            if row.other or slot >= len(SERIES_TOKENS):
                entries.append((row.label, "chart_other", False))
            else:
                entries.append((row.label, SERIES_TOKENS[slot], False))
                slot += 1
        return entries
    if len(result.series) < 2:
        return []
    entries = []
    slot = 0
    for item in result.series:
        if item.other or slot >= len(SERIES_TOKENS):
            entries.append((item.label, "chart_other", line))
        else:
            entries.append((item.label, SERIES_TOKENS[slot], line))
            slot += 1
    return entries


# ---- the loading veil ---------------------------------------------------------------------------
# A figure that reloads keeps its previous render at this opacity.
LOADING_OPACITY: Final = 0.45


class LoadingVeil(QWidget):
    """Laid over a figure while it reloads: the colour behind the figure (``token``) at
    1 - ``opacity``, which is what the figure drawn at ``opacity`` over that colour gives.

    0.8.35 (part QA): a ``QGraphicsOpacityEffect`` dimmed the figures. Drawing an effect renders
    its widget into a pixmap, and before every such render Qt delivers the pending move and resize
    events of the whole window, every page not shown yet among them: on the production copy the
    first open of Analytics held the window 0.3-0.75 s in the turn its first card was painted.
    """

    def __init__(self, parent: QWidget, token: str, opacity: float = LOADING_OPACITY) -> None:
        super().__init__(parent)
        self.setObjectName("loadingVeil")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._token = token
        self._opacity = opacity
        self._covered = parent
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.hide()

    def cover(self, covered: bool) -> None:
        if covered:
            self.setGeometry(self._covered.rect())
            self.raise_()
        self.setVisible(covered)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self._covered:
            self.setGeometry(self._covered.rect())
        return False

    def paintEvent(self, event: QPaintEvent) -> None:
        colour = QColor(theme_tokens(self)[self._token])
        colour.setAlphaF(1.0 - self._opacity)
        with widget_painter(self) as painter:
            painter.fillRect(self.rect(), colour)


# ---- the card -----------------------------------------------------------------------------------
def _scope_label(owner: QWidget) -> QLabel:
    label = QLabel(words.ANALYTICS_WHOLE_LIBRARY(), owner)
    label.setObjectName("chartScope")
    label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    label.hide()
    return label


class ChartCard(QFrame):
    """A chart in its frame: title, subtitle, Table toggle, Export, legend, note and drill link.

    ``drill_requested(drill)`` carries a mark's (or the card link's) drill-down.

    0.8.61: while marks are selected (``ChartView``'s multi-selection, or several table rows) a
    bar under the chart says how many and offers "Open N selected in Library" and "Clear
    selection" (the way in for a single-button mouse or touch, with the long press); the menu
    (``context_menu``) selects or deselects the mark under the pointer and opens or clears the
    selection. Opening the selection emits one drill-down with every selected mark's facet.
    """

    drill_requested = Signal(object)

    def __init__(
        self,
        metric: str,
        title: str,
        parent: QWidget | None = None,
        *,
        save_path: Callable[[str, str], Path | None] | None = None,
        tiles: StatRow | None = None,
    ) -> None:
        super().__init__(parent)
        self.metric_id = metric
        title = metric_title(metric, title)
        self.setObjectName("chartCard")
        self.setProperty("metric", metric)
        self.setAccessibleName(title)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._save_path = save_path or _ask_save_path(self)
        self._result: MetricResult | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("chartCardTitle")
        self.title_label.setWordWrap(True)
        header.addWidget(self.title_label, 1)
        self.table_button = QPushButton(words.ANALYTICS_CHART_TABLE())
        self.table_button.setObjectName("chartTableButton")
        self.table_button.setProperty("kind", "quiet")
        self.table_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.table_button.setCheckable(True)
        self.table_button.setAccessibleName(words.ANALYTICS_CHART_SHOW_TABLE(title=title))
        self.table_button.setToolTip(words.ANALYTICS_CHART_TABLE_TIP())
        self.table_button.toggled.connect(self.show_table)
        header.addWidget(self.table_button)
        self.export_button = QToolButton()
        self.export_button.setObjectName("chartExportButton")
        self.export_button.setText(words.ANALYTICS_EXPORT())
        self.export_button.setProperty("menuButton", True)
        self.export_button.setProperty("actionIcon", "export")
        set_action_icon(self.export_button, "export")
        self.export_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.export_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.export_button.setAccessibleName(words.ANALYTICS_CHART_EXPORT_ACCESS(title=title))
        self.export_button.setToolTip(words.ANALYTICS_CHART_EXPORT_TIP())
        menu = QMenu(self.export_button)
        menu.addAction(words.ANALYTICS_CHART_CSV(), lambda: self.export_csv())
        menu.addAction(words.ANALYTICS_CHART_PNG(), lambda: self.export_png())
        self.export_button.setMenu(menu)
        header.addWidget(self.export_button)
        layout.addLayout(header)
        description = QHBoxLayout()
        description.setSpacing(8)
        self.scope_label = _scope_label(self)
        description.addWidget(self.scope_label)
        self.subtitle_label = QLabel(self)
        self.subtitle_label.setObjectName("chartCardSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.hide()
        description.addWidget(self.subtitle_label, 1)
        description.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(description)
        # The chart and its table; only the one shown takes height.
        self.stack = QWidget()
        self.stack.setObjectName("chartCardBody")
        body = QVBoxLayout(self.stack)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.view = ChartView()
        self.view.activated.connect(self._mark_activated)
        self.view.selection_changed.connect(self._selection_changed)
        self.view.selection_opened.connect(self.open_selection)
        self.view.menu_requested.connect(self.show_menu)
        body.addWidget(self.view)
        self._tiles = tiles
        if tiles is not None:
            self.view.hide()
            body.addWidget(tiles)
            tiles.drill_requested.connect(self.drill_requested)
        # 0.8.35 (part QA): the table is built and filled when it is first shown (``table``):
        # a card built a table widget and an item per row of every figure it was given, hidden
        # behind its chart (the larger part of opening Analytics).
        self._table: ChartTable | None = None
        layout.addWidget(self.stack)
        # 0.8.61: the selection's bar (shown while marks are selected).
        self.selection_bar = QFrame()
        self.selection_bar.setObjectName("chartSelectionBar")
        self.selection_bar.setAccessibleName(words.ANALYTICS_CHART_MARKS(title=title))
        selection = QHBoxLayout(self.selection_bar)
        selection.setContentsMargins(0, 0, 0, 0)
        selection.setSpacing(8)
        self.selection_label = QLabel()
        self.selection_label.setObjectName("chartSelectionLabel")
        self.selection_label.setWordWrap(True)
        selection.addWidget(self.selection_label, 1)
        self.open_selection_button = QPushButton()
        self.open_selection_button.setObjectName("chartOpenSelectionButton")
        self.open_selection_button.setProperty("kind", "quiet")
        self.open_selection_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.open_selection_button.setMinimumHeight(24)
        self.open_selection_button.clicked.connect(self.open_selection)
        selection.addWidget(self.open_selection_button)
        self.clear_selection_button = QPushButton(words.ANALYTICS_CHART_CLEAR())
        self.clear_selection_button.setObjectName("chartClearSelectionButton")
        self.clear_selection_button.setProperty("kind", "quiet")
        self.clear_selection_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.clear_selection_button.setMinimumHeight(24)
        self.clear_selection_button.setAccessibleName(
            words.ANALYTICS_CHART_CLEAR_ACCESS(title=title)
        )
        self.clear_selection_button.clicked.connect(self.clear_selection)
        selection.addWidget(self.clear_selection_button)
        self.selection_bar.hide()
        layout.addWidget(self.selection_bar)
        self.context_menu: QMenu | None = None
        self.legend = ChartLegend()
        self.legend.hide()
        layout.addWidget(self.legend)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.note_label = QLabel()
        self.note_label.setObjectName("chartCardNote")
        self.note_label.setWordWrap(True)
        footer.addWidget(self.note_label, 1)
        self.drill_button = QPushButton()
        self.drill_button.setObjectName("chartDrillButton")
        self.drill_button.setProperty("kind", "quiet")
        self.drill_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.drill_button.clicked.connect(self._card_drill)
        self.drill_button.hide()
        footer.addWidget(self.drill_button, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(footer)
        self._loading = False
        self._veil: LoadingVeil | None = None

    @property
    def result(self) -> MetricResult | None:
        return self._result

    @property
    def table(self) -> ChartTable:
        """The figures as a table (built, with the current figures, on first use)."""

        if self._table is None:
            table = ChartTable()
            table.activated_row.connect(lambda row: self._mark_activated(row, 0))
            table.selected_rows_changed.connect(self._table_selection_changed)
            table.selection_opened.connect(self.open_selection)
            table.menu_requested.connect(self._table_menu)
            table.hide()
            # The Row height the window gives its tables (``TABLE_ROW_HEIGHT_PROPERTY``).
            row_height = self.window().property(TABLE_ROW_HEIGHT_PROPERTY)
            if isinstance(row_height, int) and row_height > 0:
                header = table.verticalHeader()
                header.setMinimumSectionSize(row_height)
                header.setDefaultSectionSize(row_height)
            body = self.stack.layout()
            if body is not None:
                body.addWidget(table)
            if self._result is not None:
                table.set_result(self._result)
            self._table = table
            self._sync_table()
        return self._table

    def set_scope(self, whole_library: bool) -> None:
        show_part(self.scope_label, whole_library)
        self.setAccessibleDescription(self.scope_label.text() if whole_library else "")
        if self._tiles is not None:
            self._tiles.set_scope(whole_library)

    def set_result(self, result: MetricResult) -> None:
        self._result = result
        self.view.set_result(result)
        if self._tiles is not None:
            self._tiles.set_result(result)
        result = self.view.result or result
        self.title_label.setText(result.title)
        self.setAccessibleName(result.title)
        self.subtitle_label.setText(result.subtitle)
        if self._tiles is not None:
            self.title_label.setToolTip(result.subtitle)
        show_part(self.subtitle_label, bool(result.subtitle) and self._tiles is None)
        if self._table is not None:
            self._table.set_result(self._result)
            self._sync_table()
        self.legend.set_entries([] if result.empty else legend_entries(result))
        self.note_label.setText(result.note)
        # An empty chart says its note in its own place; the foot does not repeat it.
        self.note_label.setVisible(bool(result.note) and not result.empty)
        label = result.drill_label or note(str((result.drill or {}).get("label", "")))
        self.drill_button.setText(label)
        self.drill_button.setAccessibleName(label)
        self.drill_button.setToolTip(
            words.ANALYTICS_CHART_MATCHING()
            if (result.drill or {}).get("kind") == "library"
            else words.ANALYTICS_CHART_OPEN(label=label)
        )
        self.drill_button.setVisible(bool(label) and result.drill is not None)
        self.set_loading(False)

    def show_table(self, table: bool) -> None:
        show_part(self._tiles if self._tiles is not None else self.view, not table)
        if table or self._table is not None:
            self.table.setVisible(table)
        self.table_button.setText(
            words.ANALYTICS_CHART_CHART() if table else words.ANALYTICS_CHART_TABLE()
        )
        if self.table_button.isChecked() != table:
            self.table_button.setChecked(table)

    def showing_table(self) -> bool:
        return self._table is not None and not self._table.isHidden()

    def set_loading(self, loading: bool) -> None:
        """Hold the previous render at reduced opacity while the figures reload."""

        if loading == self._loading:
            return
        self._loading = loading
        if loading and self._veil is None:
            # 0.8.35 (part QA): a veil, not an opacity effect (``LoadingVeil``); the card's
            # surface is behind the chart and its table.
            self._veil = LoadingVeil(self.stack, "surface")
        if self._veil is not None:
            self._veil.cover(loading)

    def loading(self) -> bool:
        return self._loading

    def _mark_activated(self, row: int, series: int) -> None:
        result = self._result
        if result is None:
            return
        drill = drill_for(result, row, series)
        if drill is not None:
            self.drill_requested.emit(drill)

    def _card_drill(self) -> None:
        if self._result is not None and self._result.drill is not None:
            self.drill_requested.emit(self._result.drill)

    # -- the multi-selection (0.8.61) -------------------------------------------------------
    def set_plain_click_selects(self, selects: bool) -> None:
        """The "Clicking a chart" setting (a plain click selects a mark, else opens it)."""

        self.view.set_plain_click_selects(selects)

    def selection_count(self) -> int:
        return len(self.view.selected_marks())

    def clear_selection(self) -> None:
        self.view.clear_selection()

    def selection_drill(self) -> Drill | None:
        """The selected marks' drill-down: the tracks of any of them."""

        return combined_drill(self.view.selected_drills())

    def open_selection(self) -> None:
        drill = self.selection_drill()
        if drill is not None:
            self.drill_requested.emit(drill)

    def _target_name(self) -> str:
        return words.NAV_LIBRARY()

    def _selection_changed(self) -> None:
        self._update_selection_bar()
        self._sync_table()

    def _update_selection_bar(self) -> None:
        count = self.selection_count()
        self.selection_bar.setVisible(count > 0)
        if count:
            names = [
                self.view.drill_caption(row, series) for row, series in self.view.selected_marks()
            ]
            more = words.ANALYTICS_CHART_MORE(n=len(names) - 3) if len(names) > 3 else ""
            self.selection_label.setText(
                words.ANALYTICS_CHART_SELECTION(n=count, names=", ".join(names[:3]) + more)
            )
            text = words.ANALYTICS_CHART_OPEN_SELECTION(n=count, target=self._target_name())
            self.open_selection_button.setText(text)
            self.open_selection_button.setAccessibleName(text)
            self.open_selection_button.setToolTip(words.ANALYTICS_CHART_SELECTION_TIP())

    def _sync_table(self) -> None:
        table = self._table
        result = self._result
        if table is None or result is None:
            return
        if len(result.series) == 1 or result.form == "segmented":
            table.select_figure_rows([row for row, _series in self.view.selected_marks()])

    def _table_selection_changed(self) -> None:
        table = self._table
        result = self._result
        if table is None or result is None:
            return
        rows = table.selected_figure_rows()
        # One selected row is the table's cursor, not a selection (its Enter opens it).
        marks = [(row, 0) for row in rows] if len(rows) > 1 else []
        # The table's own selection stands (no echo back into it).
        self.view.blockSignals(True)
        try:
            self.view.set_selection(marks)
        finally:
            self.view.blockSignals(False)
        self._update_selection_bar()

    def _table_menu(self, position: QPoint, row: int) -> None:
        index = next(
            (
                position_index
                for position_index, mark in enumerate(self.view.marks())
                if mark.row == row
            ),
            -1,
        )
        self.show_menu(position, index)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Esc clears the selection from anywhere in the card (its buttons, its table).
        if event.key() == Qt.Key.Key_Escape and self.selection_count():
            self.clear_selection()
            event.accept()
            return
        super().keyPressEvent(event)

    def show_menu(self, position: QPoint, index: int) -> None:
        """The chart's menu at ``position`` for the mark ``index`` (-1: none): select or
        deselect it (or open it, when it cannot be selected), open the selection, clear it."""

        result = self._result
        if result is None:
            return
        menu = QMenu(self)
        menu.setObjectName("chartContextMenu")
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        drill = self.view.mark_drill(index) if index >= 0 else None
        if drill is not None:
            mark = self.view.marks()[index]
            name = self.view.drill_caption(mark.row, mark.series)
            if self.view.selectable(index):
                selected = self.view.is_selected(index)
                menu.addAction(
                    words.ANALYTICS_CHART_DESELECT(name=name)
                    if selected
                    else words.ANALYTICS_CHART_SELECT(name=name),
                    lambda: self.view.toggle_mark(index),
                )
            else:
                menu.addAction(
                    words.ANALYTICS_CHART_OPEN_MARK(name=name),
                    lambda: self._mark_activated(mark.row, mark.series),
                )
        count = self.selection_count()
        target = self._target_name()
        opening = menu.addAction(
            words.ANALYTICS_CHART_OPEN_SELECTION(n=count, target=target)
            if count
            else words.ANALYTICS_CHART_OPEN_EMPTY(target=target),
            self.open_selection,
        )
        opening.setEnabled(count > 0)
        clearing = menu.addAction(words.ANALYTICS_CHART_CLEAR(), self.clear_selection)
        clearing.setEnabled(count > 0)
        self.context_menu = menu
        menu.popup(position)

    def export_csv(self, path: Path | None = None) -> Path | None:
        if self._result is None:
            return None
        target = path or self._save_path(f"{self._result.metric}.csv", words.ANALYTICS_FILTER_CSV())
        if target is None:
            return None
        write_csv(self._result, target)
        return target

    def export_png(self, path: Path | None = None) -> Path | None:
        if self._result is None:
            return None
        target = path or self._save_path(f"{self._result.metric}.png", words.ANALYTICS_FILTER_PNG())
        if target is None:
            return None
        if not self.grab().save(str(target), "PNG"):
            raise OSError(words.ANALYTICS_CHART_PNG_ERROR(path=str(target)))
        return target


def _ask_save_path(parent: QWidget) -> Callable[[str, str], Path | None]:
    def ask(suggested: str, file_filter: str) -> Path | None:
        name, _selected = QFileDialog.getSaveFileName(
            parent, words.ANALYTICS_CHART_EXPORT_CHART(), suggested, file_filter
        )
        return Path(name) if name else None

    return ask


# ---- stat tiles ---------------------------------------------------------------------------------
# A tile is at least this wide (scaled by the font) before its row adds a column.
TILE_MIN_WIDTH: Final = 150
# Leave room for labels and values in a pair of charts and two rows of library totals
# until the page itself is wide enough for three charts and six totals across.
WIDE_CHARTS_WIDTH: Final = 1280
MAX_TILE_COLUMNS: Final = 6


class _ValueLabel(QLabel):
    """A tile's value on one line. When the tile is narrower than the value, it ends in an
    ellipsis (the full value stays its text and its tooltip) instead of widening the tile."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def elided(self) -> bool:
        return self.fontMetrics().horizontalAdvance(self.text()) > self.contentsRect().width()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.setToolTip(self.text() if self.elided() else "")

    def paintEvent(self, event: QPaintEvent) -> None:
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        with widget_painter(self) as painter:
            self.style().drawItemText(
                painter,
                rect,
                int(self.alignment()),
                self.palette(),
                self.isEnabled(),
                text,
                self.foregroundRole(),
            )


class StatTile(QFrame):
    """A headline number: its label, value and an optional detail; Enter or a click opens it.
    A long label or detail wraps and a long value ends in an ellipsis; the text sits at the top
    when the row makes the tile taller."""

    activated = Signal()

    def __init__(self, label: str, value: str, detail: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("statTile")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self.label = QLabel(label)
        self.label.setObjectName("statTileLabel")
        self.label.setWordWrap(True)
        layout.addWidget(self.label)
        self.scope_label = _scope_label(self)
        layout.addWidget(self.scope_label, 0, Qt.AlignmentFlag.AlignLeft)
        self.value = _ValueLabel(value)
        self.value.setObjectName("statTileValue")
        layout.addWidget(self.value)
        # Parented at once (0.8.61): shown without a parent, the detail was a window for a moment.
        self.detail = QLabel(detail, self)
        self.detail.setObjectName("statTileDetail")
        self.detail.setWordWrap(True)
        self.detail.setVisible(bool(detail))
        layout.addWidget(self.detail)
        # A taller neighbour's height goes below the text.
        layout.addStretch(1)
        self.setAccessibleName(f"{label}: {value}")
        self.setAccessibleDescription(detail)
        self._clickable = False

    def set_clickable(self, clickable: bool, tooltip: str = "") -> None:
        self._clickable = clickable
        self.setProperty("clickable", clickable)
        self.setToolTip(tooltip)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._clickable and event.key() in {
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        }:
            self.activated.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class StatRow(QWidget):
    """The tiles of one "stats" figure, in as many columns as fit (two to six, balanced so a
    second line is as full as the first), every tile as tall as the tallest: a long label or
    detail wraps and a long value ends in an ellipsis, and no tile grows on its own (0.8.21)."""

    drill_requested = Signal(object)

    def __init__(
        self, metric: str, parent: QWidget | None = None, *, compact: bool = False
    ) -> None:
        super().__init__(parent)
        self.metric_id = metric
        self._compact = compact
        self.setObjectName("statRow")
        self.setProperty("metric", metric)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setHorizontalSpacing(10)
        self._layout.setVerticalSpacing(10)
        # Spare height stays below the lines instead of being spread over them.
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.tiles: list[StatTile] = []
        self._columns = 0
        self._width_timer = deferred_layout_timer(self, self._relayout)
        self._result: MetricResult | None = None
        self._loading = False
        self._veil: LoadingVeil | None = None

    @property
    def result(self) -> MetricResult | None:
        return self._result

    def columns(self) -> int:
        return self._columns

    def set_scope(self, whole_library: bool) -> None:
        for tile in self.tiles:
            show_part(tile.scope_label, whole_library)
            tile.setAccessibleDescription(
                " ".join(
                    filter(
                        None, (tile.scope_label.text() if whole_library else "", tile.detail.text())
                    )
                )
            )
        self._even_heights()

    def set_result(self, result: MetricResult) -> None:
        self._result = result
        result = display_result(result)
        self.setAccessibleName(result.title)
        for tile in self.tiles:
            self._layout.removeWidget(tile)
            tile.hide()
            tile.deleteLater()
        self.tiles = []
        for row in result.rows:
            tile = StatTile(
                row.label, format_value(row.values[0], row.unit or result.unit), row.detail, self
            )
            if self._compact:
                tile_layout = tile.layout()
                if tile_layout is not None:
                    tile_layout.setContentsMargins(2, 2, 2, 2)
            if row.drill is not None:
                drill = row.drill
                tile.set_clickable(
                    True, words.ANALYTICS_CHART_OPEN(label=note(str(drill.get("label", ""))))
                )
                tile.activated.connect(lambda drill=drill: self.drill_requested.emit(drill))
            self.tiles.append(tile)
        self._relayout(force=True)
        self.set_loading(False)

    def _wanted_columns(self) -> int:
        count = len(self.tiles)
        if count < 2:
            return count
        scale = max(0.8, self.fontMetrics().height() / 16.0)
        spacing = self._layout.horizontalSpacing()
        minimum_width = 100 if self._compact else TILE_MIN_WIDTH
        fit = int((max(1, self.width()) + spacing) // (minimum_width * scale + spacing))
        fit = max(2, min(MAX_TILE_COLUMNS, count, fit))
        if self.metric_id == "library_kpis" and self.width() < WIDE_CHARTS_WIDTH:
            fit = min(fit, 3)
        minimum = max(tile.minimumSizeHint().width() for tile in self.tiles)
        while fit > 1 and minimum * fit + spacing * (fit - 1) > self.width():
            fit -= 1
        lines = math.ceil(count / fit)
        return math.ceil(count / lines)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._width_timer.start()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._width_timer.start()

    def _relayout(self, *, force: bool = False) -> None:
        columns = self._wanted_columns()
        if force or columns != self._columns:
            self._columns = columns
            for tile in self.tiles:
                self._layout.removeWidget(tile)
            for index, tile in enumerate(self.tiles):
                # No alignment: every tile fills its cell, so a line's tiles share its height.
                self._layout.addWidget(tile, index // columns, index % columns)
            for column in range(MAX_TILE_COLUMNS):
                self._layout.setColumnStretch(column, 1 if column < columns else 0)
        self._even_heights()

    def tile_height(self) -> int:
        """The height of the tallest tile at the column width: every tile takes it."""

        if not self.tiles or not self._columns:
            return 0
        spacing = self._layout.horizontalSpacing()
        # A little narrower than the cell, so rounding never leaves a wrapped line short.
        width = max(1, (self.width() - spacing * (self._columns - 1)) // self._columns - 2)
        heights = []
        for tile in self.tiles:
            wanted = tile.heightForWidth(width)
            heights.append(wanted if wanted > 0 else tile.sizeHint().height())
        return max(heights)

    def _even_heights(self) -> None:
        if self.width() <= 1:
            return
        height = self.tile_height()
        for tile in self.tiles:
            # Fixed, not a minimum: a row taller than its lines must never stretch one line's
            # tiles a pixel more than another's (Linux CI: 127/126 px at 330 px wide).
            if tile.minimumHeight() != height or tile.maximumHeight() != height:
                tile.setFixedHeight(height)

    def set_loading(self, loading: bool) -> None:
        """Hold the previous tiles at reduced opacity while the figures reload."""

        if loading == self._loading:
            return
        self._loading = loading
        if loading and self._veil is None:
            # 0.8.35 (part QA): a veil, not an opacity effect (``LoadingVeil``); the page's
            # background is behind the row.
            self._veil = LoadingVeil(self, "bg")
        if self._veil is not None:
            self._veil.cover(loading)

    def loading(self) -> bool:
        return self._loading


# ---- meters (Home) ------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Meter:
    key: str
    label: str
    percent: float | None
    detail: str = ""


class MeterList(QWidget):
    """A few shares as meters: label, a ``chart_1`` fill on a ``sunk`` track, the value beside it
    and a caption below. Focusable; arrows move between meters; Enter opens one."""

    activated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("meterList")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._meters: list[Meter] = []
        self._focus = 0

    def meters(self) -> list[Meter]:
        return list(self._meters)

    def set_meters(self, meters: Sequence[Meter]) -> None:
        self._meters = list(meters)
        self._focus = min(self._focus, max(0, len(self._meters) - 1))
        self.setAccessibleDescription(
            " ".join(
                f"{meter.label}: "
                f"{'no value' if meter.percent is None else format_percent(meter.percent)}."
                + (f" {meter.detail}." if meter.detail else "")
                for meter in self._meters
            )
        )
        self.updateGeometry()
        self.update()

    def _row_height(self) -> float:
        metrics = QFontMetricsF(self.font())
        return max(MIN_TARGET, metrics.height() * 2.3 + 6)

    def sizeHint(self) -> QSize:
        return QSize(300, round(len(self._meters) * self._row_height()))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _geometry(self) -> tuple[float, float, float]:
        metrics = QFontMetricsF(self.font())
        label_width = (
            max((metrics.horizontalAdvance(meter.label) for meter in self._meters), default=0) + 12
        )
        label_width = min(label_width, self.width() * 0.4)
        value_width = metrics.horizontalAdvance("100.0%") + 8
        return label_width, value_width, metrics.height()

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = QFontMetricsF(self.font())
            label_width, value_width, line = self._geometry()
            row_height = self._row_height()
            caption = QFont(self.font())
            caption.setPointSizeF(max(6.0, self.font().pointSizeF() * 0.85))
            for index, meter in enumerate(self._meters):
                top = index * row_height
                bar = QRectF(
                    label_width, top + line / 2 - 4 + 2, self.width() - label_width - value_width, 8
                )
                painter.setPen(QColor(tokens["text"]))
                painter.setFont(self.font())
                painter.drawText(
                    QRectF(0, top, label_width - 8, line + 4),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    metrics.elidedText(meter.label, Qt.TextElideMode.ElideRight, label_width - 8),
                )
                track = QPainterPath()
                track.addRoundedRect(bar, 4, 4)
                painter.fillPath(track, QColor(tokens["sunk"]))
                if meter.percent:
                    fill = QRectF(
                        bar.left(), bar.top(), bar.width() * min(100.0, meter.percent) / 100, 8
                    )
                    path = QPainterPath()
                    path.addRoundedRect(fill, 4, 4)
                    painter.fillPath(path, QColor(tokens["chart_1"]))
                value = "" if meter.percent is None else format_percent(meter.percent)
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    QRectF(self.width() - value_width + 8, top, value_width - 8, line + 4),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    value,
                )
                if meter.detail:
                    painter.setFont(caption)
                    painter.setPen(QColor(tokens["muted"]))
                    painter.drawText(
                        QRectF(label_width, top + line + 4, self.width() - label_width, line),
                        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                        QFontMetricsF(caption).elidedText(
                            meter.detail, Qt.TextElideMode.ElideRight, self.width() - label_width
                        ),
                    )
                if self.hasFocus() and index == self._focus:
                    painter.setPen(QPen(QColor(tokens["focus"]), 2))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(
                        QRectF(1, top + 1, self.width() - 2, row_height - 2), 4, 4
                    )

    def _index_at(self, position: QPointF) -> int | None:
        index = int(position.y() // self._row_height())
        return index if 0 <= index < len(self._meters) else None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        index = self._index_at(event.position())
        if index is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(), self.tooltip_html(index), self)
        super().mouseMoveEvent(event)

    def tooltip_html(self, index: int) -> str:
        meter = self._meters[index]
        value = "No value yet" if meter.percent is None else format_percent(meter.percent)
        lines = [f"<b>{html.escape(value)}</b>", html.escape(meter.label)]
        if meter.detail:
            lines.append(html.escape(meter.detail))
        lines.append("Click or press Enter to open the tracks in Library.")
        return "<br>".join(lines)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        index = self._index_at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and index is not None:
            self._focus = index
            self.activated.emit(self._meters[index].key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._meters:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in {Qt.Key.Key_Down, Qt.Key.Key_Right}:
            self._focus = min(len(self._meters) - 1, self._focus + 1)
        elif key in {Qt.Key.Key_Up, Qt.Key.Key_Left}:
            self._focus = max(0, self._focus - 1)
        elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space}:
            self.activated.emit(self._meters[self._focus].key)
            event.accept()
            return
        else:
            super().keyPressEvent(event)
            return
        top = round(self._focus * self._row_height())
        QToolTip.showText(self.mapToGlobal(QPoint(8, top)), self.tooltip_html(self._focus), self)
        self.update()
        event.accept()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        QToolTip.hideText()
        self.update()

    def visual_rect(self, index: int) -> QRect:
        height = round(self._row_height())
        return QRect(0, index * height, self.width(), height)


__all__ = [
    "MAX_TILE_COLUMNS",
    "TILE_MIN_WIDTH",
    "WIDE_CHARTS_WIDTH",
    "ChartCard",
    "ChartLegend",
    "ChartTable",
    "ChartView",
    "Meter",
    "MeterList",
    "SortItem",
    "StatRow",
    "StatTile",
    "compact",
    "counted",
    "csv_rows",
    "describe",
    "drill_for",
    "format_bytes",
    "format_duration",
    "format_percent",
    "format_value",
    "ink_on",
    "legend_entries",
    "nice_ticks",
    "part_colours",
    "prepare_table",
    "series_colours",
    "write_csv",
]
