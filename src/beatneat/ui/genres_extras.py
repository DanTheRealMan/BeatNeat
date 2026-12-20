"""The Genre explorer's extra boards (0.8.62): mood and tempo, fingerprints, owned and played.

* :class:`FactGridChart`: the mood and tempo landscape, moods down and tempo bands
  across, each cell's tracks on the sequential ramp (a heat cell: no family colour) with a chip of
  its largest family.
* :class:`FingerprintsChart`: the largest artists on one fixed set of genre spokes, with nearby
  artists ranked by normalized likeness.
* :class:`OwnedPlayedChart`: a line per family from its share of the tracks you own to its share
  of the plays, every plays source counted (Plex, JRiver, Kodi) and named in the tooltip;
  0.8.64: By year played (a :class:`PlayedByYearFigure`) draws one bar per year played, under a
  bar of what you own and above the plays without a date.
* :class:`OwnedPlayedView` (0.8.64): that chart beside the release-year strip
  (``ui/genres_release_strip.py``), under their own controls: whose plays (Everyone or one
  account), Read plays from Plex now and when Plex's plays were read.

Figures come from the data layer through ``ui/genres_time_data.py`` (``read_fact_grid``,
``read_fingerprints``, ``read_owned_played``, ``read_played_by_year``), read and shaped on a
worker; each mark carries the data layer's mark, so the selection panel's Show N tracks opens
exactly its tracks.
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Final, Protocol

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QHideEvent,
    QPainter,
    QPainterPath,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.genre_marks import NO_GENRE_FAMILY, OTHER_FAMILY, UNKNOWN_PERIOD
from beatneat.messages import display_date, display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genre_palette import MIN_PATTERN_SIDE
from beatneat.ui.genres_release_strip import (
    OwnedPlayedFigure,
    OwnedPlayedRowView,
    ReleaseStripChart,
    StripMode,
)
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.genres_time_charts import (
    GenreChart,
    Pick,
    TableModel,
    Target,
    short_count,
    spread_labels,
)
from beatneat.ui.genres_time_models import displayed_percent, share_text
from beatneat.ui.genres_time_style import fill_patterned, label_ink, mix, theme_of, tokens_of
from beatneat.ui.job_choices import CancelQuestion, ask_cancel
from beatneat.ui.service_task import TaskRunner

type Drill = dict[str, Any]
# The families without a colour of their own.
NEUTRAL_FAMILIES: Final = frozenset({NO_GENRE_FAMILY, OTHER_FAMILY})
# Qt's own "no widest width" of a widget (``QWIDGETSIZE_MAX``).
_NO_LIMIT: Final = 16_777_215


_MOODS: Final = {
    word.text: word
    for word in (
        msg.RECIPE_PREVIEW_UPBEAT,
        msg.RECIPE_PREVIEW_TENSE,
        msg.RECIPE_PREVIEW_CALM,
        msg.RECIPE_PREVIEW_MELANCHOLY,
        msg.GPLAYED_HAPPY,
        msg.GPLAYED_ENERGETIC,
        msg.GPLAYED_SAD,
        msg.GPLAYED_DREAMY,
    )
}


def display_mood(label: str) -> str:
    """Translate known mood labels in both the grid and the artist comparison."""
    return _MOODS[label]() if label in _MOODS else label


def display_tempo_band(key: str, label: str = "") -> str:
    """The grid and band comparison also have a five-band demonstration scale."""
    if not viewing_draft():
        return label or key
    if key == "unknown":
        return msg.ANALYTICS_LABEL_UNKNOWN()
    if key == "Under 80 BPM":
        return msg.GMOOD_FIRST_BIN(number=80)
    if key == "140 BPM and over":
        return msg.GMOOD_LAST_BIN(number=140)
    # The wheel imports this module for the grid's figure and colour ramp.
    from beatneat.ui.genre_key_wheel import tempo_band

    return tempo_band(key, label)


def _draw_caption(painter: QPainter, rect: QRectF, alignment: Qt.AlignmentFlag, text: str) -> None:
    """Use up to two lines, then elide. Hovering still gives the full caption."""
    if not viewing_draft():
        painter.drawText(rect, int(alignment), text)
        return
    metrics = QFontMetricsF(painter.font())
    flags = int(alignment) | int(Qt.TextFlag.TextWordWrap)
    needed = metrics.boundingRect(rect, flags, text)
    if needed.width() > rect.width() or needed.height() > rect.height():
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0.0, rect.width()))
        flags = int(alignment)
    painter.drawText(rect, flags, text)


@dataclass(frozen=True, slots=True)
class FactCellView:
    row: str
    column: str
    tracks: int
    # The cell's families, largest first: (family, label, share).
    families: tuple[tuple[str, str, float], ...] = ()
    mark: object | None = None
    drill: Drill | None = None
    retained: int = 0


@dataclass(frozen=True, slots=True)
class FactGridFigure:
    rows_by: str
    columns_by: str
    rows: tuple[str, ...]
    columns: tuple[str, ...]
    labels: Mapping[str, str]
    cells: tuple[FactCellView, ...]
    tracks: int
    unknown: int = 0
    families: tuple[str, ...] = ()
    note: str = ""

    @property
    def empty(self) -> bool:
        return not any(cell.tracks for cell in self.cells)

    def label(self, key: str, axis: str = "row") -> str:
        return self.labels.get(f"{axis}:{key}", self.labels.get(key, key))

    def display_label(self, key: str, axis: str = "row") -> str:
        """Translate known axes alone. A family can have the same name as a mood."""
        label = self.label(key, axis)
        if not viewing_draft():
            return label
        dimension = self.rows_by if axis == "row" else self.columns_by
        if key == "unknown":
            return msg.ANALYTICS_LABEL_UNKNOWN()
        if dimension == "tempo":
            return display_tempo_band(key, label)
        if dimension == "mood":
            return display_mood(label)
        return label

    def cell_label(self, row: str, column: str) -> str:
        return f"{self.display_label(row)}, {self.display_label(column, 'column')}"


@dataclass(frozen=True, slots=True)
class PlayedYearRowView:
    """0.8.64: one family (or genre) of By year played: its share of the tracks you own and
    its plays without a date."""

    key: str
    label: str
    family: str
    track_share: float
    track_count: int = 0
    undated: float = 0.0
    mark: object | None = None
    drill: Drill | None = None
    # Its No dates bar: the played mark, its drill-down (with its tracks) and how many.
    undated_mark: object | None = None
    undated_drill: Drill | None = None
    undated_count: int = 0


@dataclass(frozen=True, slots=True)
class PlayedByYearFigure:
    """0.8.64: what you played each year against what you own. ``years`` newest first;
    ``cells`` (year, key) -> plays; ``year_totals`` each year's plays; ``undated`` the plays
    without a date (JRiver, Kodi, Plex before its history). ``cell_picks`` (year, key) -> (its
    played mark, drill-down with the tracks it counted, how many): each year's bar opens
    exactly its tracks."""

    rows: tuple[PlayedYearRowView, ...]
    years: tuple[int, ...]
    cells: Mapping[tuple[int, str], float]
    year_totals: Mapping[int, float]
    undated: float = 0.0
    families: tuple[str, ...] = ()
    note: str = ""
    cell_picks: Mapping[tuple[int, str], tuple[object | None, Drill | None, int]] = field(
        default_factory=dict
    )
    # 0.8.64 (review T1016g): its plays (or their dates) could not be read: no years, the note
    # says so. Review T1016h: whose (each program's name).
    unreadable: bool = False
    unreadable_sources: tuple[str, ...] = ()
    period_note: str = ""

    @property
    def empty(self) -> bool:
        return not self.years and not self.undated


def _pick(
    key: tuple[str, ...],
    label: str,
    tracks: int,
    mark: object | None,
    drill: Drill | None,
    *,
    display_label: str = "",
) -> Pick | None:
    if not tracks or (mark is None and drill is None):
        return None
    drawn = drill.get("played") if drill else None
    tracks_drawn = tuple(next(iter(drawn.values()))) if drawn else ()
    return Pick(
        key,
        label,
        int(tracks),
        drill,
        marks=() if mark is None else (mark,),
        track_ids=tracks_drawn,
        display_label=display_label if viewing_draft() else "",
    )


def heat(tokens: Mapping[str, str], fraction: float) -> QColor:
    """A heat cell's colour: the sequential ramp's strongest step faded toward the surface."""

    return mix(QColor(tokens["surface"]), QColor(tokens["chart_seq_4"]), 0.12 + 0.88 * fraction)


class FactGridChart(GenreChart):
    """A grid of moods by tempo band."""

    title = msg.GMOOD_MAP_TITLE.text

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GMOOD_MAP_TITLE()
        self.setAccessibleName(self.title)
        self._figure: FactGridFigure | None = None
        self._largest = 1
        self._cells: dict[tuple[str, str], FactCellView] = {}
        self._label_width = 0.0

    def set_figure(self, figure: FactGridFigure | None) -> None:
        self._figure = figure
        self._cells = {} if figure is None else {(c.row, c.column): c for c in figure.cells}
        self._largest = max((c.tracks for c in figure.cells), default=1) if figure else 1
        self._figure_changed()

    @property
    def figure(self) -> FactGridFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.empty

    def preferred_height(self) -> int:
        figure = self._figure
        line = self._line()
        if figure is None:
            return round(line * 4)
        return round(line * 2.4 + len(figure.rows) * self._row_height() + line * 2)

    def _row_height(self) -> float:
        """A mood row's height: at least two and a half lines; 0.8.64: the rows share the
        panel's free height (up to five lines each), so the grid fills it."""

        line = self._line()
        least = max(40.0, line * 2.6)
        figure = self._figure
        if self._available <= 0 or figure is None or not figure.rows:
            return least
        fill = (self._available - line * 4.4) / len(figure.rows)
        return min(max(least, fill), line * 5)

    def _relayout(self) -> None:
        self._targets = []
        figure = self._figure
        if figure is None or figure.empty or self.width() <= 0:
            return
        metrics = self._metrics()
        line = metrics.height()
        self._label_width = min(
            self.width() * 0.25,
            max(
                (metrics.horizontalAdvance(figure.display_label(r)) for r in figure.rows),
                default=60,
            )
            + 16,
        )
        width = (self.width() - self._label_width - 4) / max(1, len(figure.columns))
        height = self._row_height()
        top = line * 2.0
        for i, row in enumerate(figure.rows):
            for j, column in enumerate(figure.columns):
                rect = QRectF(
                    self._label_width + j * width, top + i * height, width - 2, height - 2
                )
                cell = self._cells.get((row, column))
                tracks = cell.tracks if cell else 0
                label = f"{figure.label(row)}, {figure.label(column, 'column')}"
                pick = (
                    None
                    if cell is None
                    else _pick(
                        ("fact", figure.rows_by, row, figure.columns_by, column),
                        label,
                        tracks,
                        cell.mark,
                        cell.drill,
                        display_label=figure.cell_label(row, column),
                    )
                )
                self._targets.append(Target(pick, rect, row=i, column=j, centre=rect.center()))

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        metrics = self._metrics()
        line = metrics.height()
        dimmed = self._dimmed()
        painter.setFont(self._small_font())
        for j, column in enumerate(figure.columns):
            first = self._targets[j] if j < len(self._targets) else None
            if first is not None:
                painter.setPen(QColor(tokens["muted"]))
                rect = QRectF(first.rect.left(), 0, first.rect.width(), line * 1.9)
                caption = figure.display_label(column, "column")
                if viewing_draft():
                    _draw_caption(painter, rect, Qt.AlignmentFlag.AlignCenter, caption)
                else:
                    painter.drawText(
                        rect,
                        int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
                        caption,
                    )
        painter.setFont(self.font())
        for target in self._targets:
            row, column = figure.rows[target.row], figure.columns[target.column]
            if target.column == 0:
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    QRectF(0, target.rect.top(), self._label_width - 10, target.rect.height()),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    metrics.elidedText(
                        figure.display_label(row),
                        Qt.TextElideMode.ElideRight,
                        self._label_width - 12,
                    ),
                )
            cell = self._cells.get((row, column))
            tracks = cell.tracks if cell else 0
            painter.setOpacity(0.45 if dimmed and not self._is_selected(target) else 1.0)
            colour = heat(tokens, tracks / self._largest) if tracks else QColor(tokens["raised"])
            path = QPainterPath()
            path.addRoundedRect(target.rect, 3, 3)
            painter.fillPath(path, colour)
            if tracks:
                painter.setPen(label_ink(colour))
                text = short_count(tracks)
                if viewing_draft():
                    text = metrics.elidedText(
                        text, Qt.TextElideMode.ElideRight, target.rect.width() - 2
                    )
                painter.drawText(target.rect, int(Qt.AlignmentFlag.AlignCenter), text)
            if cell is not None and cell.families:
                family = cell.families[0][0]
                chip = QPainterPath()
                chip_rect = QRectF(target.rect.right() - 16, target.rect.top() + 4, 12, 12)
                chip.addRoundedRect(chip_rect, 2, 2)
                colours = self.colours(figure.families)
                fill_patterned(
                    painter,
                    chip,
                    colours.family(family),
                    colours.pattern(family),
                    theme_of(self),
                    self._scale(),
                )
            painter.setOpacity(1.0)
            if index_hover := (self._hover is not None and self._targets[self._hover] is target):
                painter.setPen(QPen(QColor(tokens["line_strong"]), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(target.rect, 3, 3)
            del index_hover
            if self._is_selected(target):
                self._paint_selected(painter, tokens, target.rect)

    def _caption_tooltip(self, position: QPointF) -> str:
        figure = self._figure
        if figure is None or not self._targets:
            return ""
        if position.y() < self._targets[0].rect.top():
            for target in self._targets[: len(figure.columns)]:
                if target.rect.left() <= position.x() <= target.rect.right():
                    return figure.display_label(figure.columns[target.column], "column")
        elif position.x() < self._label_width:
            for target in self._targets[:: len(figure.columns)]:
                if target.rect.top() <= position.y() <= target.rect.bottom():
                    return figure.display_label(figure.rows[target.row])
        return ""

    def _focus_rect(self, target: Target) -> QRectF:
        return target.rect

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        row, column = figure.rows[target.row], figure.columns[target.column]
        cell = self._cells.get((row, column))
        tracks = cell.tracks if cell else 0
        count = _tracks_text(tracks)
        lines = [
            f"<b>{html.escape(count)} · "
            f"{share_text(tracks / figure.tracks if figure.tracks else 0)}</b>",
            html.escape(figure.cell_label(row, column)),
        ]
        if cell is not None:
            if cell.retained:
                lines.append(
                    html.escape(
                        msg.GPLAYED_RETAINED(
                            count=cell.retained, reason=msg.RECIPE_PREVIEW_RETAINED()
                        )
                    )
                )
            lines.extend(
                html.escape(f"{share_text(share)} {label}")
                for _family, label, share in cell.families[:4]
            )
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        biggest = sorted(figure.cells, key=lambda cell: -cell.tracks)[:6]
        dimensions = {
            "mood": msg.GTIME_MOOD_FACT,
            "key": msg.GTIME_KEY_FACT,
            "tempo": msg.GPLAYED_TEMPO,
        }

        def dimension(key: str) -> str:
            return dimensions[key]() if key in dimensions else key

        summary = msg.GPLAYED_GRID(
            n=figure.tracks, rows=dimension(figure.rows_by), columns=dimension(figure.columns_by)
        )
        return " ".join(
            [summary]
            + [
                f"{figure.cell_label(c.row, c.column)}: {display_number(c.tracks)}."
                for c in biggest
            ]
        )

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for i, row in enumerate(figure.rows):
            cells: list[tuple[str, float | str]] = [(figure.display_label(row), float(i))]
            row_picks: list[Pick | None] = [None]
            for j, column in enumerate(figure.columns):
                cell = self._cells.get((row, column))
                tracks = cell.tracks if cell else 0
                cells.append((display_number(tracks), float(tracks)))
                target = self._targets[i * len(figure.columns) + j] if self._targets else None
                row_picks.append(None if target is None else target.pick)
            rows.append(tuple(cells))
            picks.append(tuple(row_picks))
        headings = (
            msg.GPLAYED_MOOD() if figure.rows_by == "mood" else figure.rows_by.capitalize(),
            *(figure.display_label(c, "column") for c in figure.columns),
        )
        return TableModel(headings, tuple(rows), tuple(picks))


@dataclass(frozen=True, slots=True)
class _Slope:
    """One family's line: its ends and where its two labels stand."""

    row: OwnedPlayedRowView
    start: QPointF
    end: QPointF
    left: QRectF
    right: QRectF


def display_play_period(note: str) -> str:
    """Only adapt the exact calendar sentence produced by genre_history.plays.period_note."""
    if not viewing_draft() or not note.startswith("Plays since "):
        return note
    try:
        start = datetime.strptime(note, "Plays since %d %B %Y.").date()
    except ValueError:
        return note
    if note != f"Plays since {start.day} {start:%B %Y}.":
        return note
    return msg.GPLAYED_SINCE(day=display_date(start))


def _tracks_text(count: int) -> str:
    return msg.GTIME_N_TRACKS(n=count) if viewing_draft() else msg.GTIME_TOOLTIP_TRACKS(count=count)


def _plays_text(plays: float, *, compact: bool = False) -> str:
    if viewing_draft() and (not compact or plays < 10_000):
        return msg.GTIME_N_PLAYS(n=round(plays))
    amount = short_count(plays) if compact else display_number(plays, decimals=0)
    return msg.GTIME_FRACTION_PLAYS(amount=amount)


class OwnedPlayedChart(GenreChart):
    """Each family's share of what you own, joined to its share of what you play."""

    title = msg.GPLAYED_TITLE.text
    # The table gives the shares, or (``years``) the counts of every release year.
    TABLES: Final = (("shares", "Shares"), ("years", "Release years"))

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GPLAYED_TITLE()
        self.setAccessibleName(self.title)
        self._figure: OwnedPlayedFigure | None = None
        # 0.8.64: By year played draws a PlayedByYearFigure instead (``_years_*``).
        self._years: PlayedByYearFigure | None = None
        self._years_left = self._years_right = 0.0
        self._slopes: list[_Slope] = []
        self._table_kind = "shares"

    @staticmethod
    def _difference_points(row: OwnedPlayedRowView) -> float:
        return round(displayed_percent(row.play_share) - displayed_percent(row.track_share), 1)

    @classmethod
    def _difference(cls, row: OwnedPlayedRowView) -> str:
        gap = cls._difference_points(row)
        if not gap:
            return msg.GPLAYED_EQUAL()
        if gap > 0:
            words = msg.GPLAYED_ONE_MORE if gap == 1 else msg.GPLAYED_MORE
        else:
            words = msg.GPLAYED_ONE_LESS if gap == -1 else msg.GPLAYED_LESS
        return words(gap=display_number(abs(gap), decimals=1))

    @classmethod
    def _rises(cls, row: OwnedPlayedRowView) -> bool:
        """Played more than owned, by a point or more: a thicker line and bold words."""

        return cls._difference_points(row) >= 1.0

    def set_table_kind(self, kind: str) -> None:
        self._table_kind = kind

    def set_figure(self, figure: OwnedPlayedFigure | PlayedByYearFigure | None) -> None:
        self._years = figure if isinstance(figure, PlayedByYearFigure) else None
        self._figure = figure if isinstance(figure, OwnedPlayedFigure) else None
        self._figure_changed()

    @property
    def figure(self) -> OwnedPlayedFigure | PlayedByYearFigure | None:
        return self._years if self._years is not None else self._figure

    def slope_rows(self) -> tuple[OwnedPlayedRowView, ...]:
        return () if self._figure is None else self._figure.slope_rows

    def has_figure(self) -> bool:
        if self._years is not None:
            return not self._years.empty
        return self._figure is not None and not self._figure.empty

    def empty_text(self) -> str:
        figure = self.figure
        if figure is not None and figure.unreadable and figure.note:
            return figure.note  # 0.8.64 (review T1016g): the plays couldn't be read
        return super().empty_text()

    def _row(self) -> float:
        return max(30.0, self._line() * 2.0)

    def _label_step(self) -> float:
        return QFontMetricsF(self._small_font()).height() + 4

    def preferred_height(self) -> int:
        if self._years is not None:
            lines = 1 + len(self._years.years) + (1 if self._years.undated else 0)
            return round(self._line() * 2.4 + lines * self._row() + 8)
        rows = max(2, len(self.slope_rows()))
        return max(round(self._line() * 2.2 + rows * self._label_step() + 8), self._available)

    def slope_width(self) -> int:
        """The width its labels and lines want beside the strip."""

        left, right = self._label_widths()
        return round(left + right + 44 + 130 * self._scale())

    def _label_widths(self) -> tuple[float, float]:
        rows = self.slope_rows()
        plain = QFontMetricsF(self._small_font())
        bold = QFontMetricsF(self._bold_font())
        return (
            max((plain.horizontalAdvance(share_text(r.track_share)) for r in rows), default=0.0),
            max((bold.horizontalAdvance(self._value_text(r)) for r in rows), default=0.0),
        )

    @staticmethod
    def _value_text(row: OwnedPlayedRowView) -> str:
        return f"{share_text(row.play_share)} {row.label}"

    def _bold_font(self) -> QFont:
        font = self._small_font()
        font.setWeight(QFont.Weight.DemiBold)
        return font

    def _relayout(self) -> None:
        self._targets = []
        self._slopes = []
        if self._years is not None:
            self._years_relayout(self._years)
            return
        rows = self.slope_rows()
        if not rows or self.width() <= 0:
            return
        left_width, right_width = self._label_widths()
        width = min(float(self.width()), self.slope_width() * 1.8)
        start, end = left_width + 22, max(left_width + 62, width - right_width - 22)
        if viewing_draft():
            # A long family name must not move the label's hit area off the chart.
            right_width = min(right_width, max(0.0, width - end - 22))
        step = self._label_step()
        top, bottom = self._line() * 2.2 + step / 2, self.height() - 8 - step / 2
        highest = max(max(r.track_share, r.play_share) for r in rows) or 1.0

        def place(share: float) -> float:
            # By the square root: one large family leaves the small ones room to be told apart.
            return bottom - math.sqrt(share / highest) * (bottom - top)

        owned = [place(row.track_share) for row in rows]
        played = [place(row.play_share) for row in rows]
        lefts = spread_labels(owned, step, top, bottom)
        rights = spread_labels(played, step, top, bottom)
        # A stepped gap narrower than a label's row keeps the rows apart (a very small window).
        tall = min(step, (bottom - top) / max(1, len(rows) - 1))
        for _y, row, first, last, low, high in sorted(
            zip(rights, rows, owned, played, lefts, rights, strict=True), key=lambda item: item[0]
        ):
            index = len(self._slopes)
            slope = _Slope(
                row,
                QPointF(start, first),
                QPointF(end, last),
                QRectF(0, low - tall / 2, left_width + 4, tall),
                QRectF(end + 18, high - tall / 2, right_width + 4, tall),
            )
            self._slopes.append(slope)
            self._targets.append(
                Target(self._owned_pick(row), slope.right, row=index, centre=slope.right.center())
            )

    def slope_labels(self) -> tuple[list[QRectF], list[QRectF]]:
        """Where the shares of tracks and the shares of plays are written."""

        self._ensure_layout()
        return [slope.left for slope in self._slopes], [slope.right for slope in self._slopes]

    def _owned_pick(self, row: OwnedPlayedRowView) -> Pick | None:
        pick = _pick(("owned", row.key), row.label, row.track_count, row.mark, row.drill)
        if pick is None or self._figure is None or not self._figure.release_years:
            return pick
        return replace(
            pick,
            detail=msg.GPLAYED_ONCE(count=row.played_tracks),
            played_ids=row.played_ids,
            facts=row.totals().lines(),
        )

    def _target_at(self, position: QPointF) -> int | None:
        if self._years is not None or not self._slopes:
            return super()._target_at(position)
        first, last = self._slopes[0].start.x(), self._slopes[0].end.x()
        if not first <= position.x() <= last:
            return next(
                (
                    index
                    for index, slope in enumerate(self._slopes)
                    if slope.right.contains(position) or slope.left.contains(position)
                ),
                None,
            )
        along = (position.x() - first) / max(1.0, last - first)
        away = [
            abs(slope.start.y() + (slope.end.y() - slope.start.y()) * along - position.y())
            for slope in self._slopes
        ]
        nearest = min(range(len(away)), key=lambda index: away[index])
        return nearest if away[nearest] <= 12 else None

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        if self._years is not None:
            self._years_paint(self._years, painter, tokens)
            return
        figure = self._figure
        if figure is None or not self._slopes:
            return
        colours = self.colours(figure.families)
        start, end = self._slopes[0].start.x(), self._slopes[0].end.x()
        painter.setFont(self._small_font())
        metrics = QFontMetricsF(painter.font())
        painter.setPen(QColor(tokens["muted"]))
        heads = ((start, msg.GTIME_TRACK_SHARE()), (end, msg.GTIME_PLAY_SHARE()))
        for index, (x, text) in enumerate(heads):
            first, last = 0.0, float(self.width())
            if viewing_draft():
                middle_x = self._slope_divider()
                first, last = (middle_x + 4, last) if index else (first, middle_x - 4)
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, last - first)
            wide = metrics.horizontalAdvance(text)
            left = min(max(x - wide / 2, first), last - wide)
            painter.drawText(QPointF(left, metrics.ascent() + 2), text)
        painter.setPen(QPen(QColor(tokens["line"]), 1))
        for x, _text in heads:
            painter.drawLine(QPointF(x, self._line() * 1.5), QPointF(x, self.height() - 6))
        dimmed = self._dimmed()
        # Thicker lines over the others, the one pointed at over them all.
        order = sorted(
            range(len(self._slopes)),
            key=lambda index: (index == self._hover, self._rises(self._slopes[index].row)),
        )
        middle = int(Qt.AlignmentFlag.AlignVCenter)
        for index in order:
            slope = self._slopes[index]
            selected = self._is_selected(self._targets[index])
            strong = selected or index == self._hover or self._rises(slope.row)
            colour = (
                QColor(tokens["muted"])
                if slope.row.family in NEUTRAL_FAMILIES
                else colours.family(slope.row.family)
            )
            painter.setOpacity(0.45 if dimmed and not selected else 1.0 if strong else 0.75)
            painter.setPen(QPen(colour, 3.2 if strong else 1.7, c=Qt.PenCapStyle.RoundCap))
            painter.drawLine(slope.start, slope.end)
            painter.setPen(QPen(QColor(tokens["muted"]), 1))
            painter.drawLine(
                QPointF(slope.left.right() + 1, slope.left.center().y()),
                slope.start - QPointF(6, 0),
            )
            painter.drawLine(
                slope.end + QPointF(6, 0),
                QPointF(slope.right.left() - 3, slope.right.center().y()),
            )
            painter.setPen(QPen(QColor(tokens["surface"]), 1.5))
            painter.setBrush(colour)
            for point in (slope.start, slope.end):
                painter.drawEllipse(point, 4.5, 4.5)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(tokens["text2"]))
            painter.setFont(self._small_font())
            painter.drawText(
                slope.left.adjusted(0, 0, -4, 0),
                int(Qt.AlignmentFlag.AlignRight) | middle,
                share_text(slope.row.track_share),
            )
            if strong:
                painter.setPen(QColor(tokens["text"]))
                painter.setFont(self._bold_font())
            label = self._value_text(slope.row)
            if viewing_draft():
                label = QFontMetricsF(painter.font()).elidedText(
                    label, Qt.TextElideMode.ElideRight, slope.right.width()
                )
            painter.drawText(slope.right, int(Qt.AlignmentFlag.AlignLeft) | middle, label)
            painter.setOpacity(1.0)
            if selected:
                self._paint_selected(painter, tokens, slope.right.adjusted(-2, 2, 2, -2))
        painter.setFont(self.font())

    def _slope_divider(self) -> float:
        """Give each heading space near its axis, even when the two axes are close."""
        slope = self._slopes[0]
        centre = (slope.start.x() + slope.end.x()) / 2
        return min(max(centre, self.width() * 0.4), self.width() * 0.6)

    def _caption_tooltip(self, position: QPointF) -> str:
        if self._years is not None:
            offset = position.y() - self._line() * 2
            if offset < 0:
                return msg.GPLAYED_YEARS()
            lines = self._years_lines(self._years)
            line = int(offset / self._row())
            if line < len(lines):
                kind, year = lines[line]
                if position.x() < self._years_left:
                    return self._years_label(kind, year)
                if position.x() >= self.width() - self._years_right and kind != "owned":
                    return _plays_text(self._years_total(self._years, kind, year))
        if self._slopes and position.y() < self._line() * 1.5:
            if position.x() < self._slope_divider():
                return msg.GTIME_TRACK_SHARE()
            return msg.GTIME_PLAY_SHARE()
        return ""

    def tooltip_html(self, index: int) -> str:
        if self._years is not None:
            return self._years_tooltip(self._years, index)
        figure = self._figure
        if figure is None or not 0 <= index < len(self._slopes):
            return ""
        row = self._slopes[index].row
        summary = msg.GPLAYED_SHARES(
            tracks=share_text(row.track_share), plays=share_text(row.play_share)
        )
        lines = [
            f"<b>{html.escape(summary)}</b>",
            html.escape(f"{row.label}: {self._difference(row)}"),
        ]
        if figure.release_years:
            lines.extend(html.escape(text) for text in row.totals().lines())
        else:
            lines.append(html.escape(f"{_tracks_text(row.track_count)}, {_plays_text(row.plays)}"))
        lines.extend(
            html.escape(f"{label}: {_plays_text(plays)}") for label, plays in row.by_source
        )
        lines.extend(html.escape(text) for text in self._actions_text(self._targets[index].pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        if self._years is not None or not any(self._rises(row) for row in self.slope_rows()):
            return []
        return [(msg.GPLAYED_LEGEND(), QColor(tokens_of(self)["text"]), True)]

    def describe(self) -> str:
        if self._years is not None:
            return self._years_describe(self._years)
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        return " ".join(
            msg.GPLAYED_SPOKEN(
                name=r.label, tracks=share_text(r.track_share), plays=share_text(r.play_share)
            )
            for r in figure.slope_rows
        )

    def redrawn_picks(self, wanted: Sequence[Pick]) -> Iterator[Pick]:
        if self._figure is None:
            yield from super().redrawn_picks(wanted)
            return
        for row in {row.key: row for row in (*self._figure.rows, *self.slope_rows())}.values():
            pick = self._owned_pick(row)
            if pick is not None:
                yield pick

    def table_model(self) -> TableModel:
        model = self._amount_table()
        when = self.figure.period_note if self.figure is not None else ""
        if not when or not model.rows:
            return model
        shown = display_play_period(when)
        return TableModel(
            (*model.headings, "Play period"),
            tuple((*row, (shown, when)) for row in model.rows),
            tuple((*picks, None) for picks in model.picks),
        )

    def _amount_table(self) -> TableModel:
        if self._years is not None:
            return self._years_table(self._years)
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        if self._table_kind == "years":
            return self._release_table(figure)
        sources = [label for label, _plays, _tracks, _note in figure.sources]
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for row in figure.rows:
            per = dict(row.by_source)
            pick = self._owned_pick(row)
            rows.append(
                (
                    (row.label, row.label.casefold()),
                    (display_number(row.track_count), float(row.track_count)),
                    (share_text(row.track_share), row.track_share),
                    (display_number(row.plays, decimals=0), row.plays),
                    (share_text(row.play_share), row.play_share),
                    (self._difference(row), self._difference_points(row)),
                    (
                        display_number(row.played_tracks) if figure.release_years else "",
                        float(row.played_tracks),
                    ),
                    *(
                        (display_number(per.get(s, 0), decimals=0), per.get(s, 0.0))
                        for s in sources
                    ),
                )
            )
            picks.append((pick, pick, None, None, None, None, None, *(None for _s in sources)))
        return TableModel(
            (
                "Style" if figure.families_rows else "Family",
                "Tracks",
                "Share of tracks",
                "Plays",
                "Share of plays",
                "Plays minus tracks",
                "Played at least once",
                *sources,
            ),
            tuple(rows),
            tuple(picks),
        )

    def _release_table(self, figure: OwnedPlayedFigure) -> TableModel:
        labels = {row.key: row.label for row in figure.rows}
        rows = tuple(
            (
                (
                    str(item.year) if item.year is not None else msg.GPLAYED_NO_YEAR(),
                    float(item.year or 0),
                ),
                (labels[item.key], labels[item.key].casefold()),
                (display_number(item.track_count), float(item.track_count)),
                (display_number(item.played_tracks), float(item.played_tracks)),
                (display_number(item.plays, decimals=1), item.plays),
                (display_number(item.owned, decimals=1), item.owned),
                (display_number(item.played, decimals=1), item.played),
            )
            for item in figure.release_years
        )
        picks = []
        for item in figure.release_years:
            # The owned counts open every song, the played ones the songs played at least once.
            owned = figure.release_picks.get((item.year, item.key))
            played = figure.played_picks.get((item.year, item.key))
            picks.append((owned, owned, owned, played, played, owned, played))
        return TableModel(
            (
                "Original release year",
                "Style" if figure.families_rows else "Family",
                "Tracks",
                "Played at least once",
                "Plays",
                "Weighted owned",
                "Weighted played",
            ),
            rows,
            tuple(picks),
        )

    # -- 0.8.64: By year played ---------------------------------------------------------------
    # Rows: what you own (each family's share of the tracks), then each year played, newest
    # first (each family's share of that year's plays), then the plays without a date. Each row
    # is one bar across the chart, its families in their fixed order; each part is a target.
    def _years_lines(self, figure: PlayedByYearFigure) -> list[tuple[str, int | None]]:
        lines: list[tuple[str, int | None]] = [("owned", None)]
        lines.extend(("year", year) for year in figure.years)
        if figure.undated:
            lines.append(("undated", None))
        return lines

    def _years_parts(
        self, figure: PlayedByYearFigure, kind: str, year: int | None
    ) -> list[tuple[PlayedYearRowView, float, float]]:
        """Each family's (row, value, share) on one line, in the figure's order."""

        found: list[tuple[PlayedYearRowView, float, float]] = []
        if kind == "owned":
            return [
                (row, row.track_share, row.track_share) for row in figure.rows if row.track_share
            ]
        if kind == "undated":
            total = figure.undated or 1.0
            return [(row, row.undated, row.undated / total) for row in figure.rows if row.undated]
        total = figure.year_totals.get(year or 0, 0.0) or 1.0
        for row in figure.rows:
            plays = figure.cells.get((year or 0, row.key), 0.0)
            if plays:
                found.append((row, plays, plays / total))
        return found

    def _years_label(self, kind: str, year: int | None) -> str:
        if kind == "owned":
            return msg.GPLAYED_OWNED()
        if kind == "undated":
            return msg.GPLAYED_NO_DATES()
        return str(year)

    def _years_pick(
        self, figure: PlayedByYearFigure, kind: str, year: int | None, row: PlayedYearRowView
    ) -> Pick | None:
        """One part's pick: what you own of a family opens its tracks; a year's or No dates'
        part opens exactly the tracks it counted."""

        if kind == "owned":
            return _pick(("owned", row.key), row.label, row.track_count, row.mark, row.drill)
        if kind == "undated":
            return _pick(
                ("played", UNKNOWN_PERIOD, row.key),
                f"{row.label}, plays without a date",
                row.undated_count,
                row.undated_mark,
                row.undated_drill,
                display_label=msg.GPLAYED_UNDATED_PICK(name=row.label),
            )
        mark, drill, count = figure.cell_picks.get((year or 0, row.key), (None, None, 0))
        return _pick(
            ("played", str(year), row.key),
            f"{row.label}, played {year}",
            count,
            mark,
            drill,
            display_label=msg.GPLAYED_YEAR_PICK(name=row.label, year=str(year)),
        )

    @staticmethod
    def _years_total(figure: PlayedByYearFigure, kind: str, year: int | None) -> float:
        if kind == "owned":
            return 0.0
        return figure.undated if kind == "undated" else figure.year_totals.get(year or 0, 0.0)

    def _years_relayout(self, figure: PlayedByYearFigure) -> None:
        if self.width() <= 0:
            return
        lines = self._years_lines(figure)
        label = min(max(self.width() * 0.12, 64.0), 110.0)
        right = 72.0
        if viewing_draft():
            # The left labels and right totals share the width with the plotted bars.
            measure = self._metrics().horizontalAdvance
            labels = (measure(self._years_label(*item)) for item in lines)
            totals = (
                measure(_plays_text(self._years_total(figure, *item), compact=True))
                for item in lines[1:]
            )
            label = min(max(labels) + 10, self.width() * 0.30)
            right = min(max(totals, default=0.0) + 8, self.width() * 0.35)
        self._years_left, self._years_right = label, right
        width = max(40.0, self.width() - label - right)
        top = self._line() * 2.0
        for line, (kind, year) in enumerate(lines):
            y = top + line * self._row()
            x = label
            for column, (row, _value, share) in enumerate(self._years_parts(figure, kind, year)):
                span = width * share
                rect = QRectF(x, y, max(span, 1.0), self._row())
                pick = self._years_pick(figure, kind, year, row)
                self._targets.append(
                    Target(pick, rect, row=line, column=column, centre=rect.center())
                )
                x += span

    def _years_target(
        self, figure: PlayedByYearFigure, index: int
    ) -> tuple[str, int | None, PlayedYearRowView, float, float] | None:
        if not 0 <= index < len(self._targets):
            return None
        target = self._targets[index]
        lines = self._years_lines(figure)
        if not 0 <= target.row < len(lines):
            return None
        kind, year = lines[target.row]
        parts = self._years_parts(figure, kind, year)
        if not 0 <= target.column < len(parts):
            return None
        row, value, share = parts[target.column]
        return kind, year, row, value, share

    def _years_paint(
        self, figure: PlayedByYearFigure, painter: QPainter, tokens: dict[str, str]
    ) -> None:
        colours = self.colours(figure.families)
        label, right = self._years_left, self._years_right
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["muted"]))
        heading = QRectF(0, 0, self.width(), self._line() * 2)
        if not viewing_draft():
            heading = QRectF(label, 0, self.width() - label, self._line() * 1.6)
        _draw_caption(
            painter,
            heading,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            msg.GPLAYED_YEARS(),
        )
        painter.setFont(self.font())
        dimmed = self._dimmed()
        top = self._line() * 2.0
        for line, (kind, year) in enumerate(self._years_lines(figure)):
            y = top + line * self._row()
            painter.setPen(QColor(tokens["text2"]))
            _draw_caption(
                painter,
                QRectF(0, y, label - 8, self._row()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                self._years_label(kind, year),
            )
            if kind != "owned":
                painter.setPen(QColor(tokens["muted"]))
                _draw_caption(
                    painter,
                    QRectF(self.width() - right + 4, y, right - 4, self._row()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    _plays_text(self._years_total(figure, kind, year), compact=True),
                )
        height = max(MIN_PATTERN_SIDE, self._row() * 0.5)
        for index, target in enumerate(self._targets):
            found = self._years_target(figure, index)
            if found is None:
                continue
            row = found[2]
            rect = target.rect
            if index == self._hover:
                painter.fillRect(rect, QColor(tokens["raised"]))
            painter.setOpacity(0.45 if dimmed and not self._is_selected(target) else 1.0)
            bar = QPainterPath()
            bar.addRect(QRectF(rect.left(), rect.center().y() - height / 2, rect.width(), height))
            fill_patterned(
                painter,
                bar,
                colours.family(row.family),
                colours.pattern(row.family),
                theme_of(self),
                self._scale(),
            )
            painter.setOpacity(1.0)
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(1, 2, -1, -2))

    def _years_tooltip(self, figure: PlayedByYearFigure, index: int) -> str:
        found = self._years_target(figure, index)
        if found is None:
            return ""
        kind, year, row, value, share = found
        if kind == "owned":
            head = msg.GPLAYED_OWNED_SHARE(share=share_text(share))
            detail = _tracks_text(row.track_count)
        elif kind == "undated":
            head = msg.GPLAYED_UNDATED_SHARE(share=share_text(share))
            detail = _plays_text(value)
        else:
            head = msg.GPLAYED_YEAR_SHARE(share=share_text(share), year=str(year))
            detail = _plays_text(value)
        lines = [f"<b>{html.escape(head)}</b>", html.escape(row.label), html.escape(detail)]
        lines.extend(html.escape(text) for text in self._actions_text(self._targets[index].pick))
        return "<br>".join(lines)

    def _years_describe(self, figure: PlayedByYearFigure) -> str:
        if figure.empty:
            return self.empty_text()
        parts = []
        for kind, year in self._years_lines(figure):
            shares = ", ".join(
                f"{row.label} {share_text(share)}"
                for row, _value, share in self._years_parts(figure, kind, year)
            )
            parts.append(f"{self._years_label(kind, year)}: {shares}.")
        return " ".join(parts)

    def _years_table(self, figure: PlayedByYearFigure) -> TableModel:
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        keys = [row for row in figure.rows]
        for kind, year in self._years_lines(figure):
            parts = {row.key: share for row, _value, share in self._years_parts(figure, kind, year)}
            shown = {row.key for row, _value, _share in self._years_parts(figure, kind, year)}
            total = self._years_total(figure, kind, year)
            label = self._years_label(kind, year)
            rows.append(
                (
                    (
                        label,
                        float(year) if year is not None else (-1.0 if kind == "owned" else 0.0),
                    ),
                    ("" if kind == "owned" else display_number(total, decimals=0), total),
                    *(
                        (share_text(parts.get(row.key, 0.0)), parts.get(row.key, 0.0))
                        for row in keys
                    ),
                )
            )
            picks.append(
                (
                    None,
                    None,
                    *(
                        self._years_pick(figure, kind, year, row) if row.key in shown else None
                        for row in keys
                    ),
                )
            )
        return TableModel(
            ("Year", "Plays", *(row.label for row in keys)), tuple(rows), tuple(picks)
        )


# ---- 0.8.64: Owned and played's own controls -----------------------------------------------
class PlaysControl(Protocol):
    """What Owned and played asks of the application about Plex plays; each call runs on a
    worker and returns ``plex.plays.status``'s document (``read_now``, ``read_all_again`` and,
    review T1011f, ``cancel``: its ``plays``)."""

    def status(self) -> Mapping[str, Any]: ...

    def read_now(self) -> Mapping[str, Any]: ...

    def read_all_again(self) -> Mapping[str, Any]: ...

    def cancel(self) -> Mapping[str, Any]: ...

    def pause(self) -> Mapping[str, Any]: ...

    def continue_read(self) -> Mapping[str, Any]: ...


EVERYONE_TEXT: Final = "Everyone"
POLL_MS: Final = 3000
# 0.8.64: how a kept Read all plays again's message starts (``application/plex_plays.KEPT_*``);
# the line beside the button keeps only the reason after it.
_KEPT_PREFIX: Final = "Read all plays again kept the plays already read: "
_MONTHS: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
# While shown and no read runs here: a cheap check (the status of the last read is kept per
# read), so a read the schedule or the other process published shows without a click.
IDLE_POLL_MS: Final = 30_000


def _play_age(value: object) -> str:
    """Translate known Plex age_text forms at display time. Preserve other service wording."""
    text = str(value or "")
    if not viewing_draft():
        return text
    if text == "just now":
        return msg.GCARDS_NOW()
    if text == "never":
        return msg.GCARDS_NEVER()
    match = re.fullmatch(r"([0-9]{1,9}) (min|h|days) ago", text)
    if not match:
        return text
    count = int(match[1])
    if match[2] == "days":
        return msg.HOME_DAYS_AGO(n=count)
    return (msg.HOME_MINUTES_AGO if match[2] == "min" else msg.HOME_HOURS_AGO)(count=count)


def read_all_again_text(status: Mapping[str, Any], *, today: date | None = None) -> str:
    """0.8.64: the line beside Read all plays again, from
    ``plex.plays.status``'s ``read_all_again``: when Plex's whole play history was last read
    again and what came of it (the plays replaced, kept and why, could not finish, stopped), and
    when the next one runs (``today``: the local date; "" when the status does not say).

    Review T1011f: one that can't finish on this server says so and why (``cannot_finish``; the
    next one waits a week or a month), one the owner cancelled says so, and a record that can't
    be read says that (``record_unreadable``)."""

    if status.get("paused"):
        return msg.GCARDS_PAUSED()
    if not status.get("schedule"):
        return ""
    if status.get("record_unreadable"):
        words = msg.GCARDS_RECORD()
        return msg.GCARDS_MANUAL(words=words) if status.get("schedule") == "manual" else words
    last = status.get("last")
    retry = False
    if isinstance(last, Mapping) and last.get("result"):
        when = msg.GCARDS_WHEN(ago=_play_age(last.get("ago"))).rstrip()
        result = str(last.get("result"))
        message = str(last.get("message") or "").strip()
        if result == "replaced":
            dropped = int(last.get("dropped") or 0)
            gone = msg.GCARDS_DROPPED(n=dropped) if dropped else msg.GCARDS_NONE_DROP()
            words = msg.GCARDS_REPLACED(when=when, gone=gone)
        elif result == "kept":
            raw_reason = message.removeprefix(_KEPT_PREFIX).strip()
            if raw_reason:
                reason = raw_reason if raw_reason.endswith(".") else raw_reason + "."
            else:
                reason = msg.GCARDS_DIFFERED()
            retry = bool(last.get("cannot_finish"))
            if retry:
                words = msg.GCARDS_CANNOT(when=when, reason=reason)
            else:
                words = msg.GCARDS_KEPT(when=when, reason=reason)
        elif result == "failed":
            words = msg.GCARDS_FAILED(when=when, reason=message.rstrip(".") or msg.GCARDS_SILENT())
        elif result == "cancelled":
            words = msg.GCARDS_CANCELLED(when=when)
        else:
            words = msg.GCARDS_INTERRUPTED(when=when)
    else:
        words = msg.GCARDS_NEVER_READ()
    if status.get("schedule") == "manual":
        return msg.GCARDS_MANUAL(words=words)
    try:
        night = date.fromisoformat(str(status.get("next_night") or ""))
    except ValueError:
        return words
    if night == (today or date.today()):
        next_read = msg.GCARDS_TODAY_RETRY() if retry else msg.GCARDS_TODAY()
    else:
        day = display_date(night) if viewing_draft() else f"{_MONTHS[night.month - 1]} {night.day}"
        next_read = (msg.GCARDS_RETRY_NIGHT if retry else msg.GCARDS_NEXT_NIGHT)(day=day)
    return f"{words} {next_read}"


# 0.8.64 (review T1011g): Cancel of Read all plays again asks first.
def _cancel_question() -> CancelQuestion:
    return CancelQuestion(
        title=msg.GCARDS_CANCEL_ASK(),
        text=msg.GCARDS_CANCEL_KEPT(),
        detail=msg.GCARDS_CANCEL_DETAILS(),
        confirm=msg.GCARDS_CANCEL_ALL(),
        keep=msg.GCARDS_KEEP_READING(),
    )


def _attempt_text(last: object) -> str:
    """What the last read here came to, after the freshness line ("" when nothing to say;
    review T1011g: nothing for a damaged cache set aside, which the line says itself)."""

    if not isinstance(last, Mapping) or last.get("set_aside"):
        return ""
    state = last.get("status")
    message = str(last.get("message") or "").strip()
    if state == "failed":
        return msg.GCARDS_LAST_FAILED(reason=message.rstrip(".") or msg.GCARDS_SILENT())
    if state == "kept":
        return f" {message or msg.GCARDS_UNCHANGED()}"
    if state == "cancelled":
        # 0.8.64 (review T1011f): the owner's Cancel of Read all plays again.
        return f" {message or msg.GCARDS_STOPPED()}"
    return ""


def _bare_row(name: str) -> tuple[QWidget, QHBoxLayout]:
    """A row of Owned and played's controls, without margins of its own."""

    holder = QWidget()
    holder.setObjectName(name)
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    return holder, row


class OwnedPlayedView(QWidget):
    """Owned and played: whose plays to count, Read plays from Plex now, Read all plays again
    (0.8.64, review T1011d) and when Plex's plays were read ("Plex plays read 3 h ago"), above
    the chart (``chart``). ``changed`` tells the section another account was chosen.
    The section owns status reads and applies their results here.
    ``account()`` is None until an account is chosen here (the figure then counts the
    ``genres_over_time_plays_account`` setting's), else "" for everyone or one account's name.
    Without a control (a source without Plex plays) the controls stay hidden.

    0.8.64: beside Read all plays again, the last full
    re-read and the next (:func:`read_all_again_text`).

    0.8.64 (review T1011f): Cancel beside Read all plays again while one runs in this program
    (it ends after the page it is reading; nothing is published). When the plays cache can't be
    read, the line says so rather than that Plex's plays were never read."""

    changed = Signal()
    period_changed = Signal()
    # The strip shows the other of Owned and Played; the table gives the other figure.
    release_changed = Signal()
    table_changed = Signal()

    def __init__(
        self,
        control: PlaysControl | None = None,
        *,
        background: Callable[[], bool] = lambda: True,
        poll: QTimer | None = None,
        keep_polling: Callable[[], bool] = lambda: False,
        request_status: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("genresOwnedPlayedView")
        self.control = control
        self._background = background
        self._chosen: str | None = None
        self._request_status = request_status
        self._unreadable = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        # 0.8.65: whose plays, Read plays from Plex now and the full read's own buttons, which
        # stay together (``controls``) and go to a line of their own where they don't fit beside
        # the rest (Pause and Cancel were cut off in the smallest window); then the two lines.
        self.bar = QWidget()
        self.bar.setObjectName("genresPlaysBar")
        bar = FlowLayout(self.bar, fit_width=True)
        whose, whose_row = _bare_row("genresPlaysWhose")
        self.controls, row = _bare_row("genresPlaysControls")
        self.lines, lines_row = _bare_row("genresPlaysLines")
        caption = QLabel(msg.GCARDS_WHOSE())
        caption.setObjectName("genresTimeControlLabel")
        self.account_box = QComboBox()
        self.account_box.setObjectName("genresPlaysAccount")
        self.account_box.setAccessibleName(msg.GCARDS_WHOSE())
        self.account_box.setToolTip(msg.GCARDS_WHOSE_HELP())
        self.account_box.addItem(msg.GCARDS_EVERYONE(), "")
        caption.setBuddy(self.account_box)
        self.read_button = QPushButton(msg.GCARDS_READ_NOW())
        self.read_button.setObjectName("genresPlexReadButton")
        self.read_button.setAccessibleName(msg.GCARDS_READ_NOW())
        self.read_button.setToolTip(msg.GCARDS_READ_HELP())
        self.read_button.setMinimumHeight(24)
        # 0.8.64 (review T1011d): a read only adds plays; this one may drop plays deleted in
        # Plex, only when two full reads of the history agree.
        self.again_button = QPushButton(msg.GCARDS_REREAD())
        self.again_button.setObjectName("genresPlexReadAllButton")
        self.again_button.setAccessibleName(msg.GCARDS_REREAD())
        self.again_button.setToolTip(msg.GCARDS_REREAD_HELP())
        self.again_button.setMinimumHeight(24)
        # 0.8.64 (review T1011f): Cancel while a Read all plays again runs here.
        self.cancel_button = QPushButton(msg.GCARDS_CANCEL())
        self.cancel_button.setObjectName("genresPlexReadAllCancelButton")
        self.cancel_button.setAccessibleName(msg.GCARDS_CANCEL_ALL())
        self.cancel_button.setToolTip(msg.GCARDS_CANCEL_HELP())
        self.cancel_button.setMinimumHeight(24)
        self.cancel_button.setVisible(False)
        self.pause_button = QPushButton(msg.GCARDS_PAUSE())
        self.pause_button.setObjectName("genresPlexReadAllPauseButton")
        self.pause_button.setAccessibleName(msg.GCARDS_PAUSE_ALL())
        self.pause_button.setToolTip(msg.GCARDS_PAUSE_HELP())
        self.pause_button.setMinimumHeight(24)
        self.pause_button.hide()
        self.continue_button = QPushButton(msg.GCARDS_CONTINUE())
        self.continue_button.setObjectName("genresPlexReadAllContinueButton")
        self.continue_button.setAccessibleName(msg.GCARDS_CONTINUE_ALL())
        self.continue_button.setToolTip(msg.GCARDS_CONTINUE_HELP())
        self.continue_button.setMinimumHeight(24)
        self.continue_button.hide()
        self.again_status = QLabel("")
        self.again_status.setObjectName("genresPlexReadAllStatus")
        self.again_status.setAccessibleName(msg.GCARDS_LAST_FULL())
        self.again_status.setWordWrap(True)
        self.freshness = QLabel("")
        self.freshness.setObjectName("genresPlexFreshness")
        self.freshness.setAccessibleName(msg.GCARDS_WHEN_READ())
        self.freshness.setWordWrap(True)
        whose_row.addWidget(caption)
        whose_row.addWidget(self.account_box)
        row.addWidget(self.again_button)
        row.addWidget(self.pause_button)
        row.addWidget(self.continue_button)
        row.addWidget(self.cancel_button)
        for part in (whose, self.controls, self.read_button):
            bar.addWidget(part)
        lines_row.addWidget(self.again_status, 1, Qt.AlignmentFlag.AlignTop)
        lines_row.addWidget(self.freshness, 1, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.bar)
        layout.addWidget(self.lines)
        choices = QWidget()
        choices.setObjectName("genresPlayedChoices")
        choices.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        choices_layout = FlowLayout(choices, fit_width=True)
        self.period_box = Segmented(
            "genresPlayedPeriod",
            msg.GCARDS_PERIOD(),
            (("all_time", msg.GCARDS_ALL_TIME()), ("last_12_months", msg.GCARDS_RECENT())),
        )
        # The table gives one figure at a time (its switch shows with it).
        self.table_switch = Segmented(
            "genresPlayedTable",
            msg.GCARDS_TABLE_OF(),
            (("shares", msg.GCARDS_SHARES()), ("years", msg.GCARDS_YEARS())),
        )
        choices_layout.addWidget(self.period_box)
        choices_layout.addWidget(self.table_switch)
        self.table_switch.hide()
        self._choices = choices
        layout.addWidget(choices)
        self.chart = OwnedPlayedChart()
        self.strip = ReleaseStripChart()
        self.release_panel = QWidget()
        self.release_panel.setObjectName("genresReleasePanel")
        panel = QVBoxLayout(self.release_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(6)
        self._release_head = QWidget()
        self._release_head.setObjectName("genresReleaseHead")
        head = QHBoxLayout(self._release_head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        self.release_title = QLabel()
        self.release_title.setObjectName("genresReleaseTitle")
        self.release_title.setWordWrap(True)
        self.release_switch = Segmented(
            "genresReleaseStrip",
            msg.GCARDS_RELEASED(),
            (("owned", msg.GCARDS_OWNED()), ("played", msg.GCARDS_PLAYED())),
        )
        head.addWidget(self.release_title, 1)
        head.addWidget(self.release_switch)
        panel.addWidget(self._release_head)
        panel.addWidget(self.strip)
        panel.addStretch(1)
        # The two figures side by side, or one above the other in a narrow window.
        self._figures = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._figures.setSpacing(16)
        self._figures.addWidget(self.chart, 0, Qt.AlignmentFlag.AlignTop)
        self._figures.addWidget(self.release_panel, 1, Qt.AlignmentFlag.AlignTop)
        self.release_switch.set_value("played", quiet=True)
        self._name_release_panel()
        self.period_box.changed.connect(lambda _value: self.period_changed.emit())
        self.release_switch.changed.connect(self._release_switched)
        self.table_switch.changed.connect(self._table_switched)
        self._table_shown = False
        self._charts_hidden = False
        self._room = 0
        layout.addLayout(self._figures, 1)
        self._status_runner = TaskRunner(self)
        self._status_runner.succeeded.connect(self._finished)
        self._status_runner.failed.connect(self._failed)
        self._read_runner = TaskRunner(self)
        self._read_availability = ""
        self._read_runner.succeeded.connect(self._finished)
        self._read_runner.failed.connect(self._failed)
        # 0.8.64 (review T1016h): ``poll`` is the Genre explorer's one status poll (its timeout
        # asks this view for the status); it keeps running while hidden whenever
        # ``keep_polling()`` says a failure shown elsewhere waits for it.
        self._keep = keep_polling
        if poll is None:
            self._poll = QTimer(self)
            self._poll.setInterval(POLL_MS)
            self._poll.timeout.connect(self.refresh_status)
        else:
            self._poll = poll
        self.account_box.currentIndexChanged.connect(self._account_chosen)
        self.read_button.clicked.connect(self.read_now)
        self.again_button.clicked.connect(self.read_all_again)
        self.cancel_button.clicked.connect(self.cancel_read_all_again)
        self.pause_button.clicked.connect(self.pause_read_all_again)
        self.continue_button.clicked.connect(self.continue_read_all_again)
        self.bar.setVisible(control is not None)
        self.lines.setVisible(control is not None)

    def account(self) -> str | None:
        return self._chosen

    def period(self) -> str:
        return str(self.period_box.currentData())

    # -- the two figures --------------------------------------------------------------------------
    @property
    def charts(self) -> tuple[GenreChart, ...]:
        """The figures drawn: the shares and the release-year strip, or Played in's bars."""

        return (self.chart,) if self._by_year_played() else (self.chart, self.strip)

    def _by_year_played(self) -> bool:
        return isinstance(self.chart.figure, PlayedByYearFigure)

    def set_figure(self, figure: OwnedPlayedFigure | PlayedByYearFigure | None) -> None:
        self.chart.set_figure(figure)
        self.strip.set_figure(figure if isinstance(figure, OwnedPlayedFigure) else None)
        self._arrange()

    def set_release_mode(self, mode: str) -> None:
        """Show the strip of the tracks owned, or of the plays."""

        self.release_switch.set_value(mode, quiet=True)
        self._name_release_panel()

    def _name_release_panel(self) -> None:
        mode: StripMode = "owned" if self.release_switch.value() == "owned" else "played"
        title = msg.GCARDS_OWN_TITLE() if mode == "owned" else msg.GCARDS_PLAY_TITLE()
        self.release_title.setText(title)
        self.strip.title = title
        self.strip.set_mode(mode)

    def _release_switched(self, _value: str) -> None:
        self._name_release_panel()
        self.release_changed.emit()

    def _table_switched(self, value: str) -> None:
        self.chart.set_table_kind(value)
        self.table_changed.emit()

    def set_available_height(self, height: int) -> None:
        """The height the view's panel offers: the figures take what the controls leave."""

        self._room = height
        self._fit_height()

    def _fit_height(self) -> None:
        spacing = 8
        bars = [part for part in (self.bar, self.lines, self._choices) if not part.isHidden()]
        room = self._room - sum(part.sizeHint().height() + spacing for part in bars)
        head = self._release_head.sizeHint().height() + 6
        beside = self._figures.direction() == QBoxLayout.Direction.LeftToRight
        self.strip.set_available_height(max(0, room - head) if beside else 0)
        # The lines end with the strip, or with the window when many styles make that longer.
        strip = self.strip.preferred_height() + head
        self.chart.set_available_height(min(strip, max(room, head)) if beside else 0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def minimumSizeHint(self) -> QSize:
        # Side by side the figures ask for more than a narrow window has: it could then never
        # become narrow enough to stack them.
        return QSize(
            max(280, self.bar.minimumSizeHint().width()), super().minimumSizeHint().height()
        )

    def _arrange(self) -> None:
        """Side by side where the strip keeps room for its years, else one above the other."""

        slope = self.chart.slope_width()
        line = QFontMetricsF(self.font()).height()
        both = not self._by_year_played()
        beside = both and self.width() >= slope + 16 + line * 30
        direction = QBoxLayout.Direction.LeftToRight if beside else QBoxLayout.Direction.TopToBottom
        if self._figures.direction() != direction:
            self._figures.setDirection(direction)
        widest = slope if beside else _NO_LIMIT
        if self.chart.maximumWidth() != widest:
            self.chart.setMinimumWidth(slope if beside else 0)
            self.chart.setMaximumWidth(widest)
        self._show_charts()
        self._fit_height()

    def _show_charts(self) -> None:
        shown = not self._table_shown and not self._charts_hidden
        self.chart.setVisible(shown)
        self.release_panel.setVisible(shown and not self._by_year_played())
        self.table_switch.setVisible(
            self._table_shown and not self._charts_hidden and not self._by_year_played()
        )

    def apply_status(self, status: Mapping[str, Any] | None, *, unreadable: bool) -> None:
        self._unreadable = unreadable
        if status is not None:
            self._apply(status)
        elif self.control is not None and unreadable:
            self._read_availability = msg.GCARDS_UNREAD()
            self._set_read_enabled(False)
            self.freshness.setText(msg.GCARDS_UNREAD())

    def _unread_words(self) -> str:
        if self._unreadable:
            return msg.GCARDS_UNREAD()
        return msg.GCARDS_NOT_YET()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh_status()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not self._keep():
            self._poll.stop()

    def set_charts_hidden(self, hidden: bool, like: object = None) -> None:
        """0.8.64 (review T1016h): hide the chart (All time or By year played) while a read
        of the plays fails: an empty figure of its kind (``like``'s, else the one drawn) takes
        its place, so no bar stays to act on; the card's note says why."""

        if hidden:
            kind = like if like is not None else self.chart.figure
            empty: OwnedPlayedFigure | PlayedByYearFigure
            if isinstance(kind, PlayedByYearFigure):
                empty = PlayedByYearFigure((), (), {}, {}, families=kind.families, unreadable=True)
            else:
                empty = OwnedPlayedFigure((), unreadable=True)
            self.set_figure(empty)
        self._charts_hidden = hidden
        self._show_charts()

    def show_table(self, shown: bool) -> None:
        self._table_shown = shown
        self._show_charts()

    def _keep_polling(self, interval: int) -> None:
        """Ask for the status again every ``interval`` ms while shown (or while a failure
        shown elsewhere waits for the poll, review T1016h)."""

        if not self.isVisible() and not self._keep():
            return
        if self._poll.interval() != interval:
            self._poll.setInterval(interval)
        if not self._poll.isActive():
            self._poll.start()

    def _run(self, runner: TaskRunner, phase: str, work: Callable[[], Mapping[str, Any]]) -> None:
        if not self._background():
            try:
                result: object = dict(work())
            except Exception as error:
                self._failed(phase, str(error) or type(error).__name__)
                return
            self._finished(phase, result)
            return
        if (
            runner.start(phase, lambda _progress: dict(work()))
            and runner is self._read_runner
            and phase == "read"
        ):
            self._set_read_enabled(False)
            self.freshness.setText(self._request_blocker())

    def refresh_status(self) -> None:
        control = self.control
        if control is None:
            return
        if self._request_status is not None:
            self._request_status()
        elif not self._status_runner.busy:
            self._run(self._status_runner, "status", control.status)

    def _request_blocker(self) -> str:
        return msg.GCARDS_WAIT_REQUEST() if self._read_runner.busy else ""

    def _read_blocker(self) -> str:
        return self._request_blocker() or self._read_availability

    def read_now(self) -> None:
        control = self.control
        reason = self._read_blocker()
        if control is None and not reason:
            reason = msg.GCARDS_CONNECT()
        if report_blocker(reason, self.freshness.setText) or control is None:
            return
        self._set_read_enabled(False)
        self.freshness.setText(msg.GCARDS_ASKING())
        self._run(self._read_runner, "read", control.read_now)

    def read_all_again(self) -> None:
        """Read all plays again: the whole history twice (see ``application/plex_plays``)."""

        control = self.control
        reason = self._read_blocker()
        if control is None and not reason:
            reason = msg.GCARDS_CONNECT()
        if report_blocker(reason, self.freshness.setText) or control is None:
            return
        self._set_read_enabled(False)
        self.freshness.setText(msg.GCARDS_ASKING())
        self._run(self._read_runner, "read", control.read_all_again)

    def pause_read_all_again(self) -> None:
        self._control_read("pause", msg.GCARDS_PAUSING())

    def continue_read_all_again(self) -> None:
        self._control_read("continue_read", msg.GCARDS_CONTINUING())

    def cancel_read_all_again(self) -> None:
        reason = self._request_blocker()
        if not callable(getattr(self.control, "cancel", None)) and not reason:
            reason = msg.GCARDS_NO_READ()
        if report_blocker(reason, self.freshness.setText):
            return
        if ask_cancel(self, _cancel_question()):
            self._control_read("cancel", msg.GCARDS_CANCELLING())

    def _control_read(self, action: str, message: str) -> None:
        work = getattr(self.control, action, None)
        reason = self._request_blocker()
        if not callable(work) and not reason:
            reason = msg.GCARDS_UNAVAILABLE()
        if report_blocker(reason, self.freshness.setText) or not callable(work):
            return
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            set_action_blocker(button, msg.GCARDS_WAIT_REQUEST())
        self.freshness.setText(message)
        self._run(self._read_runner, action, work)

    def _set_read_enabled(self, enabled: bool) -> None:
        reason = self._read_blocker()
        set_action_blocker(self.read_button, reason, enabled=enabled)
        set_action_blocker(self.again_button, reason, enabled=enabled)

    def _failed(self, _phase: str, message: str) -> None:
        self._set_read_enabled(self.control is not None)
        self.freshness.setText(msg.GCARDS_READ_FAILED(reason=message))

    def _finished(self, phase: str, result: object) -> None:
        document = result if isinstance(result, Mapping) else {}
        if phase in {"cancel", "pause", "continue_read"}:
            status = document.get("plays")
            self._apply(status if isinstance(status, Mapping) else {})
            if document.get("message"):
                self.freshness.setText(str(document["message"]))
            return
        if phase == "read":
            status = document.get("plays")
            self._apply(status if isinstance(status, Mapping) else {})
            state = str(document.get("status") or "")
            if state in {"busy", "not_configured"} and document.get("message"):
                self.freshness.setText(str(document["message"]))
            if state in {"started", "running", "busy"}:
                self._keep_polling(POLL_MS)
            elif self._request_status is not None:
                self._request_status()
            return
        self._apply(document)

    def _apply(self, status: Mapping[str, Any]) -> None:
        self._accounts(status)
        raw_again = status.get("read_all_again")
        again = raw_again if isinstance(raw_again, Mapping) else {}
        self.again_status.setText(read_all_again_text(again))
        paused = bool(again.get("paused"))
        reading = bool(status.get("reading") or status.get("reading_elsewhere"))
        configured = bool(status.get("configured"))
        self._read_availability = (
            msg.GCARDS_WAIT_READ() if reading else "" if configured else msg.GCARDS_CONNECT()
        )
        self._set_read_enabled(configured and not reading)
        progress_here = status.get("progress") or {}
        on_server = bool(status.get("reading_on_server"))
        again_here = bool(
            status.get("reading")
            and isinstance(progress_here, Mapping)
            and progress_here.get("again")
        )
        for button, visible, enabled in (
            (
                self.pause_button,
                again_here and not paused and callable(getattr(self.control, "pause", None)),
                True,
            ),
            (
                self.continue_button,
                paused and callable(getattr(self.control, "continue_read", None)),
                not reading,
            ),
            (self.cancel_button, again_here or paused, again_here or not reading),
        ):
            button.setVisible(visible)
            reason = self._request_blocker()
            if not enabled and not reason:
                reason = msg.GCARDS_WAIT_READ()
            set_action_blocker(button, reason, enabled=enabled)
        self.again_button.setVisible(not paused and not again_here)
        read_at = status.get("read_at")
        if reading:
            progress = status.get("progress") or {}
            progress = progress if isinstance(progress, Mapping) else {}
            tracks = int(progress.get("tracks") or 0)
            what = msg.GCARDS_READING_ALL() if progress.get("again") else msg.GCARDS_READING()
            if on_server:
                what = msg.GCARDS_SERVER_ALL() if progress.get("again") else msg.GCARDS_SERVER()
            if tracks:
                what = msg.GCARDS_SO_FAR(what=what, n=tracks)
            connection = str(status.get("reader_connection_error") or "")
            self.freshness.setText(
                " ".join(filter(None, (what, self._read_availability, connection)))
            )
            self._keep_polling(POLL_MS)
        elif not configured:
            self.freshness.setText(msg.GCARDS_NOT_SETUP())
            self._keep_polling(IDLE_POLL_MS)
        else:
            self._keep_polling(IDLE_POLL_MS)
            if self._unreadable or status.get("cache_unreadable"):
                # Review T1011f: not "not read yet": the plays cache can't be read just now
                # (review T1011g: the played-in figures' wording).
                words = msg.GCARDS_UNREAD()
            elif status.get("cache_set_aside") and not read_at:
                # Review T1011g: a damaged cache was set aside; the next read builds a new one.
                words = msg.GCARDS_SET_ASIDE()
            elif read_at:
                words = msg.GCARDS_FRESH(ago=_play_age(status.get("read_ago") or "just now"))
            else:
                # Review T1016f: the Genre explorer's own check couldn't read them either.
                words = self._unread_words()
            self.freshness.setText(words + _attempt_text(status.get("last_attempt")))

    def _accounts(self, status: Mapping[str, Any]) -> None:
        """The accounts of the last read in the list (Everyone first), the chosen one kept;
        before a choice here, the setting's account."""

        names = [
            str(item.get("name"))
            for item in status.get("accounts") or ()
            if isinstance(item, Mapping) and item.get("name")
        ]
        wanted = self._chosen
        if wanted is None:
            wanted = str(status.get("default_account") or "")
        if wanted and wanted.casefold() not in {name.casefold() for name in names}:
            names.append(wanted)
        current = [self.account_box.itemData(index) for index in range(self.account_box.count())]
        if current[1:] != names:
            self.account_box.blockSignals(True)
            self.account_box.clear()
            self.account_box.addItem(msg.GCARDS_EVERYONE(), "")
            for name in names:
                self.account_box.addItem(name, name)
            self.account_box.blockSignals(False)
        index = next(
            (
                position
                for position in range(self.account_box.count())
                if str(self.account_box.itemData(position)).casefold() == wanted.casefold()
            ),
            0,
        )
        if index != self.account_box.currentIndex():
            self.account_box.blockSignals(True)
            self.account_box.setCurrentIndex(index)
            self.account_box.blockSignals(False)

    def _account_chosen(self, index: int) -> None:
        chosen = str(self.account_box.itemData(index) or "")
        if chosen != self._chosen:
            self._chosen = chosen
            self.changed.emit()

    def shutdown(self) -> None:
        self._poll.stop()
        self._status_runner.discard()
        self._read_runner.discard()


__all__ = [
    "EVERYONE_TEXT",
    "NEUTRAL_FAMILIES",
    "FactCellView",
    "FactGridChart",
    "FactGridFigure",
    "OwnedPlayedChart",
    "OwnedPlayedFigure",
    "OwnedPlayedRowView",
    "OwnedPlayedView",
    "PlayedByYearFigure",
    "PlayedYearRowView",
    "PlaysControl",
    "heat",
    "read_all_again_text",
]
