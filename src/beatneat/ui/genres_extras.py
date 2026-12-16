"""The Genre explorer's extra boards (0.8.62): mood and tempo, fingerprints, owned and played.

* :class:`FactGridChart`: the mood and tempo landscape, moods down and tempo bands
  across, each cell's tracks on the sequential ramp (a heat cell: no family colour) with a chip of
  its largest family.
* :class:`FingerprintsChart`: the largest artists on one fixed set of genre spokes, with nearby
  artists ranked by normalized likeness.
* :class:`OwnedPlayedChart`: each family's share of the tracks you own (left) against its share of
  the plays (right), every plays source counted (Plex, JRiver, Kodi) and named in the tooltip;
  0.8.64: By year played (a :class:`PlayedByYearFigure`) draws one bar per year played, under a
  bar of what you own and above the plays without a date.
* :class:`OwnedPlayedView` (0.8.64): the chart under its own controls: whose plays (Everyone or
  one account), Read plays from Plex now and when Plex's plays were read.

Figures come from the data layer through ``ui/genres_time_data.py`` (``read_fact_grid``,
``read_fingerprints``, ``read_owned_played``, ``read_played_by_year``), read and shaped on a
worker; each mark carries the data layer's mark, so the selection panel's Show N tracks opens
exactly its tracks.
"""

from __future__ import annotations

import html
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import groupby
from typing import Any, Final, Protocol

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QHideEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.genre_history.models import OwnedReleaseYear
from beatneat.domain.genre_fingerprints import (
    FINGERPRINT_SPOKES,
    LIKENESS_EXPLANATION,
    FingerprintSort,
    FingerprintSpoke,
    likeness_note,
    likeness_pct,
)
from beatneat.domain.genre_marks import UNKNOWN_PERIOD
from beatneat.domain.measurement_notes import RETAINED_NOTE
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genre_palette import MIN_PATTERN_SIDE, pattern_brush
from beatneat.ui.genres_time_charts import (
    GenreChart,
    Pick,
    PickKey,
    TableModel,
    Target,
    short_count,
)
from beatneat.ui.genres_time_models import displayed_percent, share_text
from beatneat.ui.genres_time_style import fill_patterned, label_ink, mix, theme_of, tokens_of
from beatneat.ui.job_choices import CancelQuestion, ask_cancel
from beatneat.ui.service_task import TaskRunner

type Drill = dict[str, Any]
FINGERPRINT_SIDE: Final = 98.0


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


@dataclass(frozen=True, slots=True)
class FingerprintView:
    key: str
    name: str
    tracks: int
    families: tuple[tuple[str, str, float], ...]
    genres: tuple[tuple[str, float], ...] = ()
    mark: object | None = None
    drill: Drill | None = None
    spoke_shares: tuple[float, ...] = ()
    outside_share: float = 0.0

    def coverage(self) -> str:
        return f"{self.outside_share * 100:.0f} % of these songs have other or no genres"


@dataclass(frozen=True, slots=True)
class FingerprintsFigure:
    artists: tuple[FingerprintView, ...]
    families: tuple[str, ...] = ()
    spokes: tuple[FingerprintSpoke, ...] = FINGERPRINT_SPOKES
    family_labels: Mapping[str, str] = field(default_factory=dict)
    likeness: Mapping[str, Mapping[str, float]] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.artists


def prepare_fingerprints(
    artists: tuple[FingerprintView, ...],
    families: tuple[str, ...],
    family_labels: Mapping[str, str],
    spokes: tuple[FingerprintSpoke, ...] = FINGERPRINT_SPOKES,
) -> FingerprintsFigure:
    scores: dict[str, dict[str, float]] = {artist.key: {} for artist in artists}
    for index, left in enumerate(artists if len(spokes) >= 3 else ()):
        for right in artists[index + 1 :]:
            score = likeness_pct(left.spoke_shares, right.spoke_shares)
            if score is not None:
                scores[left.key][right.key] = score
                scores[right.key][left.key] = score
    return FingerprintsFigure(artists, families, spokes, family_labels, scores)


@dataclass(frozen=True, slots=True)
class OwnedPlayedRowView:
    key: str
    label: str
    family: str
    tracks: float
    track_share: float
    plays: float
    play_share: float
    by_source: tuple[tuple[str, float], ...] = ()
    track_count: int = 0
    mark: object | None = None
    drill: Drill | None = None
    played_tracks: int = 0
    played_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class _ReleaseLayout:
    """Field positions in year and style units, prepared once on the reader thread."""

    rows: list[list[OwnedReleaseYear]]
    first_year: int
    year_count: int
    has_unknown: bool
    owned_peak: float
    plays_peak: float
    ranges: list[range]
    targets: list[Target]


def _release_fields(figure: OwnedPlayedFigure) -> _ReleaseLayout:
    cells = figure.release_years
    years = [item.year for item in cells if item.year is not None]
    first_year = min(years, default=0)
    year_count = max(years) - first_year + 1 if years else 0
    grouped: dict[str, list[OwnedReleaseYear]] = {row.key: [] for row in figure.rows}
    for item in cells:
        grouped[item.key].append(item)
    ranges: list[range] = []
    targets: list[Target] = []
    for row, items in enumerate(grouped.values()):
        first = len(targets)
        for item in items:
            column = item.year - first_year if item.year is not None else year_count + 1
            pick = figure.release_picks.get((item.year, item.key))
            rect = QRectF(column, row, 1, 1)
            targets.append(Target(pick, rect, row=row, column=column, centre=rect.center()))
        ranges.append(range(first, len(targets)))
    return _ReleaseLayout(
        list(grouped.values()),
        first_year,
        year_count,
        len(years) < len(cells),
        max(item.owned for item in cells) or 1.0,
        max(item.plays for item in cells) or 1.0,
        ranges,
        targets,
    )


@dataclass(frozen=True, slots=True)
class OwnedPlayedFigure:
    rows: tuple[OwnedPlayedRowView, ...]
    # Each plays source: (label, plays, tracks, note).
    sources: tuple[tuple[str, int, int, str], ...] = ()
    combine: str = "sum"
    families: tuple[str, ...] = ()
    note: str = ""
    totals: Mapping[str, float] = field(default_factory=dict)
    # 0.8.64 (review T1016g): its plays could not be read: no rows, the note says so.
    # Review T1016h: whose (each program's name).
    unreadable: bool = False
    unreadable_sources: tuple[str, ...] = ()
    period_note: str = ""
    release_years: tuple[OwnedReleaseYear, ...] = ()
    release_picks: Mapping[tuple[int | None, str], Pick] = field(default_factory=dict)
    release_layout: _ReleaseLayout | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.release_years:
            object.__setattr__(self, "release_layout", _release_fields(self))

    @property
    def empty(self) -> bool:
        return not any(row.tracks or row.plays for row in self.rows)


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
    key: tuple[str, ...], label: str, tracks: int, mark: object | None, drill: Drill | None
) -> Pick | None:
    if not tracks:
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
    )


def heat(tokens: Mapping[str, str], fraction: float) -> QColor:
    """A heat cell's colour: the sequential ramp's strongest step faded toward the surface."""

    return mix(QColor(tokens["surface"]), QColor(tokens["chart_seq_4"]), 0.12 + 0.88 * fraction)


class FactGridChart(GenreChart):
    """A grid of moods by tempo band."""

    title = "Mood and tempo"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
            max((metrics.horizontalAdvance(figure.label(r)) for r in figure.rows), default=60) + 16,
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
                painter.drawText(
                    QRectF(first.rect.left(), 0, first.rect.width(), line * 1.8),
                    int(Qt.AlignmentFlag.AlignCenter),
                    figure.label(column, "column"),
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
                        figure.label(row), Qt.TextElideMode.ElideRight, self._label_width - 12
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
                painter.drawText(
                    target.rect, int(Qt.AlignmentFlag.AlignCenter), short_count(tracks)
                )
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
        lines = [
            f"<b>{tracks:,} tracks · "
            f"{share_text(tracks / figure.tracks if figure.tracks else 0)}</b>",
            html.escape(f"{figure.label(row)}, {figure.label(column, 'column')}"),
        ]
        if cell is not None:
            if cell.retained:
                lines.append(f"Unconfirmed on {cell.retained:,}. {html.escape(RETAINED_NOTE)}")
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
        return " ".join(
            [f"{figure.tracks:,} tracks by {figure.rows_by} and {figure.columns_by}."]
            + [
                f"{figure.label(c.row)}, {figure.label(c.column, 'column')}: {c.tracks:,}."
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
            cells: list[tuple[str, float | str]] = [(figure.label(row), float(i))]
            row_picks: list[Pick | None] = [None]
            for j, column in enumerate(figure.columns):
                cell = self._cells.get((row, column))
                tracks = cell.tracks if cell else 0
                cells.append((f"{tracks:,}", float(tracks)))
                target = self._targets[i * len(figure.columns) + j] if self._targets else None
                row_picks.append(None if target is None else target.pick)
            rows.append(tuple(cells))
            picks.append(tuple(row_picks))
        headings = (
            figure.rows_by.capitalize(),
            *(figure.label(c, "column") for c in figure.columns),
        )
        return TableModel(headings, tuple(rows), tuple(picks))


class FingerprintsChart(GenreChart):
    """The largest artists' genre fingerprints (see the module)."""

    title = "Genre fingerprints"
    likeness_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._figure: FingerprintsFigure | None = None
        self._diameter = 0.0
        self._artists: tuple[FingerprintView, ...] = ()
        self._sort: FingerprintSort = "tracks"
        self._anchor: FingerprintView | None = None
        self._scores: Mapping[str, float] = {}

    def set_figure(self, figure: FingerprintsFigure | None) -> None:
        self._figure = figure
        self._reorder(new_figure=True)

    def set_sort(self, sort: FingerprintSort) -> None:
        if sort != self._sort:
            self._sort = sort
            self._reorder()

    def set_selected_keys(self, keys: frozenset[PickKey]) -> None:
        if keys != self.selected_keys():
            super().set_selected_keys(keys)
            self._reorder()

    def _reorder(self, *, new_figure: bool = False) -> None:
        previous = self._artists
        focus = previous[self._focus].key if self._focus < len(previous) else None
        figure = self._figure
        artists = figure.artists if figure else ()
        selected = [artist for artist in artists if ("artist", artist.key) in self.selected_keys()]
        self._anchor = selected[0] if len(selected) == 1 else None
        self._scores = figure.likeness.get(self._anchor.key, {}) if figure and self._anchor else {}
        self._artists = artists
        if self._sort == "similarity" and self._anchor is not None:
            self._artists = tuple(
                sorted(
                    artists,
                    key=lambda artist: (
                        artist is not self._anchor,
                        artist.key not in self._scores,
                        -self._scores.get(artist.key, 0.0),
                    ),
                )
            )
        if new_figure or self._artists != previous:
            self._figure_changed()
            if focus is not None:
                self._focus = next(
                    (i for i, item in enumerate(self._artists) if item.key == focus), 0
                )
        else:
            self.update()
        self.likeness_changed.emit()

    def likeness_text(self) -> str:
        if self._anchor is None:
            return "Select one artist to compare shapes."
        related = sorted(
            (artist for artist in self._artists if artist.key in self._scores),
            key=lambda artist: -self._scores[artist.key],
        )[:5]
        if not related:
            return f"No comparable shapes for {self._anchor.name} in this view."
        names = " · ".join(f"{artist.name} {self._scores[artist.key]:.0f}%" for artist in related)
        return f"Most like {self._anchor.name}\n{names}"

    @property
    def figure(self) -> FingerprintsFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.empty

    def _grid(self) -> tuple[int, float]:
        minimum = max(136.0, FINGERPRINT_SIDE * self._scale())
        # Use the room for two rows before scrolling for the rest of the artists.
        free_per_row = self._available / 2 - self._line() * 3.2 - 12
        preferred = min(minimum * 1.85, max(minimum, free_per_row))
        columns = max(1, min(len(self._artists), int(self.width() // (preferred + 16))))
        side = min(preferred, max(1.0, self.width() / columns - 16))
        return columns, side

    def preferred_height(self) -> int:
        figure = self._figure
        if figure is None:
            return round(self._line() * 4)
        columns, side = self._grid()
        rows = math.ceil(len(self._artists) / columns)
        return round(rows * (side + self._line() * 5.2 + 12))

    def _relayout(self) -> None:
        self._targets = []
        figure = self._figure
        if figure is None or self.width() <= 0:
            return
        columns, side = self._grid()
        self._diameter = side * 0.84
        cell_height = side + self._line() * 5.2 + 12
        width = self.width() / columns
        for index, artist in enumerate(self._artists):
            row, column = divmod(index, columns)
            rect = QRectF(column * width, row * cell_height, width, cell_height)
            pick = _pick(
                ("artist", artist.key), artist.name, artist.tracks, artist.mark, artist.drill
            )
            self._targets.append(
                Target(
                    pick,
                    rect.adjusted(4, 4, -4, -4),
                    row=row,
                    column=index,
                    centre=QPointF(rect.center().x(), rect.top() + side / 2 + 6),
                )
            )

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        colours = self.colours(figure.families)
        outer = self._diameter / 2
        spokes = figure.spokes
        step = 360 / max(1, len(spokes))
        axis = QColor(tokens["muted"])
        axis.setAlpha(92)
        groups = [
            (family, sum(1 for _ in group))
            for family, group in groupby(spokes, key=lambda spoke: spoke.family)
        ]
        dimmed = self._dimmed()
        metrics = self._metrics()
        for index, target in enumerate(self._targets):
            artist = self._artists[target.column]
            painter.setOpacity(0.45 if dimmed and not self._is_selected(target) else 1.0)
            if index == self._hover:
                painter.fillRect(target.rect, QColor(tokens["raised"]))
            centre = target.centre
            box = QRectF(centre.x() - outer, centre.y() - outer, outer * 2, outer * 2)
            start = 90.0 + step / 2
            if len(spokes) < 3:
                self._paint_bars(painter, artist, spokes, box, tokens)
            for family, count in groups if len(spokes) >= 3 else ():
                painter.setPen(QPen(colours.family(family), 2))
                painter.drawArc(box, round((start - 2) * 16), round((4 - step * count) * 16))
                start -= step * count
            for spoke_index, spoke in enumerate(spokes if len(spokes) >= 3 else ()):
                start = 90.0 - step * spoke_index
                radians = math.radians(start)
                painter.setPen(QPen(axis, 1))
                painter.drawLine(
                    centre,
                    centre + QPointF(math.cos(radians), -math.sin(radians)) * (outer - 5),
                )
                share = (
                    artist.spoke_shares[spoke_index]
                    if spoke_index < len(artist.spoke_shares)
                    else 0.0
                )
                if share <= 0:
                    continue
                radius = (outer - 5) * share
                area = QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2)
                wedge = QPainterPath(centre)
                wedge.arcTo(area, start + step * 0.42, -step * 0.84)
                wedge.closeSubpath()
                fill_patterned(
                    painter,
                    wedge,
                    colours.family(spoke.family),
                    colours.pattern(spoke.family),
                    theme_of(self),
                    self._scale(),
                )
            painter.setOpacity(1.0)
            top = centre.y() + outer + 6
            bold = QFont(self.font())
            bold.setWeight(QFont.Weight.DemiBold)
            painter.setFont(bold)
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(
                QRectF(target.rect.left(), top, target.rect.width(), self._line()),
                int(Qt.AlignmentFlag.AlignHCenter),
                metrics.elidedText(
                    artist.name, Qt.TextElideMode.ElideRight, target.rect.width() - 4
                ),
            )
            painter.setFont(self._small_font())
            painter.setPen(QColor(tokens["muted"]))
            genres = ", ".join(label for label, _share in artist.genres[:2])
            caption = (
                f"{artist.tracks:,} tracks · {genres}" if genres else f"{artist.tracks:,} tracks"
            )
            if not any(artist.spoke_shares):
                caption = self._empty_caption()
            painter.drawText(
                QRectF(
                    target.rect.left(), top + self._line(), target.rect.width(), self._line() * 4
                ),
                int(Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap),
                f"{caption}\n{artist.coverage()}" if artist.outside_share else caption,
            )
            painter.setFont(self.font())
            if self._is_selected(target):
                self._paint_selected(painter, tokens, target.rect)

    def _empty_caption(self) -> str:
        count = len(self._figure.spokes) if self._figure else 0
        if count == 0:
            return "No styles to compare"
        return f"None of these {count} styles" if count != 1 else "No songs in this style"

    def _paint_bars(
        self,
        painter: QPainter,
        artist: FingerprintView,
        spokes: tuple[FingerprintSpoke, ...],
        box: QRectF,
        tokens: dict[str, str],
    ) -> None:
        if self._figure is None:
            return
        colours = self.colours(self._figure.families)
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["text"]))
        for i, spoke in enumerate(spokes):
            share = artist.spoke_shares[i]
            y = box.top() + i * box.height() / 2
            painter.drawText(
                QRectF(box.left(), y, box.width(), self._line() * 2),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                f"{spoke.label} {share_text(share)}",
            )
            bar = QRectF(box.left(), y + self._line() * 2, box.width(), 10)
            painter.fillRect(bar, QColor(tokens["raised"]))
            bar.setWidth(bar.width() * share)
            painter.fillRect(bar, colours.family(spoke.family))

    def _pointer_tooltip(self, index: int, position: QPointF) -> str:
        figure = self._figure
        target = self._targets[index]
        offset = position - target.centre
        radius = math.hypot(offset.x(), offset.y())
        if figure is None or len(figure.spokes) < 3 or not 12 <= radius <= self._diameter / 2 + 2:
            return self.tooltip_html(index)
        spokes = figure.spokes
        angle = math.atan2(offset.x(), -offset.y())
        spoke_index = round(angle / math.tau * len(spokes)) % len(spokes)
        artist = self._artists[target.column]
        shares = artist.spoke_shares
        share = shares[spoke_index] if spoke_index < len(shares) else 0.0
        label = html.escape(f"{spokes[spoke_index].label} {share_text(share)}")
        return f"<b>{label}</b><br>{html.escape(artist.name)}"

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        artist = self._artists[self._targets[index].column]
        lines = [f"<b>{artist.tracks:,} tracks</b>", html.escape(artist.name)]
        if artist.key in self._scores:
            lines.append(f"Likeness {self._scores[artist.key]:.0f}%")
        lines.extend(html.escape(line) for line in self._spoke_labels(artist))
        lines.append(artist.coverage())
        lines.extend(
            html.escape(f"{share_text(share)} {label}") for _f, label, share in artist.families[:5]
        )
        if artist.genres:
            lines.append(
                html.escape("Genres: " + ", ".join(label for label, _s in artist.genres[:5]))
            )
        lines.extend(html.escape(text) for text in self._actions_text(self._targets[index].pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None:
            return []
        colours = self.colours(figure.families)
        return [
            (label, colours.family(family), False) for family, label in self._spoke_families(figure)
        ]

    def legend_patterns(self) -> dict[str, str]:
        figure = self._figure
        if figure is None:
            return {}
        colours = self.colours(figure.families)
        return {label: colours.pattern(family) for family, label in self._spoke_families(figure)}

    @staticmethod
    def _spoke_families(figure: FingerprintsFigure) -> list[tuple[str, str]]:
        return [
            (family, figure.family_labels.get(family, family.capitalize()))
            for family in dict.fromkeys(spoke.family for spoke in figure.spokes)
        ]

    def _spoke_labels(self, artist: FingerprintView) -> tuple[str, ...]:
        if self._figure is None:
            return ()
        return tuple(
            f"{spoke.label} {share_text(share)}"
            for spoke, share in zip(self._figure.spokes, artist.spoke_shares, strict=False)
            if share
        ) or (self._empty_caption(),)

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        return " ".join(
            f"{a.name}: "
            + (", ".join(self._spoke_labels(a)) or "no tracks on the displayed spokes")
            + "."
            for a in self._artists[:10]
        )

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for target, artist in zip(self._targets, self._artists, strict=False):
            mix_text = ", ".join(
                f"{label} {share_text(share)}" for _f, label, share in artist.families
            )
            rows.append(
                (
                    (artist.name, artist.name.casefold()),
                    (f"{artist.tracks:,}", float(artist.tracks)),
                    (mix_text, mix_text),
                    (", ".join(label for label, _s in artist.genres[:5]), ""),
                    (", ".join(self._spoke_labels(artist)), ""),
                    (f"{self._scores[artist.key]:.0f}%", self._scores[artist.key])
                    if artist.key in self._scores
                    else ("", -1.0),
                )
            )
            picks.append((target.pick, target.pick, None, None, None, None))
        headings = ("Artist", "Tracks", "Families", "Genres", "Spokes", "Likeness")
        return TableModel(headings, tuple(rows), tuple(picks))


class FingerprintsView(QWidget):
    """The artist fingerprints, with controls that reuse the loaded figure."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Sort", self))
        self.sort = QComboBox(self)
        self.sort.setObjectName("genreFingerprintSort")
        self.sort.setAccessibleName("Sort artist fingerprints")
        self.sort.addItem("Most tracks", "tracks")
        self.sort.addItem("Most like the selected", "similarity")
        row.addWidget(self.sort)
        row.addStretch(1)
        layout.addLayout(row)
        self.explanation = QLabel(LIKENESS_EXPLANATION, self)
        self.explanation.setWordWrap(True)
        layout.addWidget(self.explanation)
        self.closest = QLabel(self)
        self.closest.setObjectName("genreFingerprintClosest")
        self.closest.setTextFormat(Qt.TextFormat.PlainText)
        self.closest.setWordWrap(True)
        layout.addWidget(self.closest)
        self.chart = FingerprintsChart(self)
        layout.addWidget(self.chart)
        self.sort.currentIndexChanged.connect(self._sort_changed)
        self.chart.likeness_changed.connect(self._refresh_closest)
        self._refresh_closest()

    def _sort_changed(self, _index: int) -> None:
        self.chart.set_sort("similarity" if self.sort.currentData() == "similarity" else "tracks")

    def _refresh_closest(self) -> None:
        figure = self.chart.figure
        count = len(figure.spokes) if figure is not None else 0
        self.explanation.setText(likeness_note(count))
        self.sort.setEnabled(count >= 3)
        self.sort.setToolTip("" if count >= 3 else self.explanation.text())
        self.closest.setText(self.chart.likeness_text() if count >= 3 else "")


class OwnedPlayedChart(GenreChart):
    """Each family's share of what you own against its share of what you play."""

    title = "What you own and what you play"
    field_focused = Signal(QPointF)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._figure: OwnedPlayedFigure | None = None
        # 0.8.64: By year played draws a PlayedByYearFigure instead (``_years_*``).
        self._years: PlayedByYearFigure | None = None
        self._release_mode = "shares"
        self._release_rows: list[list[OwnedReleaseYear]] = []
        self._target_ranges: list[range] = []
        self._paint_area: QRectF | None = None
        self._middle = 0.0
        self._half = 0.0
        self._top = 1.0

    @staticmethod
    def _difference_points(row: OwnedPlayedRowView) -> float:
        return round(displayed_percent(row.play_share) - displayed_percent(row.track_share), 1)

    @classmethod
    def _difference(cls, row: OwnedPlayedRowView) -> str:
        gap = cls._difference_points(row)
        if not gap:
            return "Equal shares"
        direction = "more" if gap > 0 else "less"
        point = "point" if abs(gap) == 1 else "points"
        return f"{abs(gap):.1f} {point} {direction} played"

    def _value_text(self, row: OwnedPlayedRowView) -> str:
        return f"{share_text(row.play_share)}  {self._difference(row)}"

    def set_release_view(self, mode: str) -> None:
        if self._release_mode == mode:
            return
        self._release_mode = mode
        self._figure_changed()

    def set_figure(self, figure: OwnedPlayedFigure | PlayedByYearFigure | None) -> None:
        self._years = figure if isinstance(figure, PlayedByYearFigure) else None
        self._figure = figure if isinstance(figure, OwnedPlayedFigure) else None
        self._release_rows = []
        if self._figure is not None:
            fields = self._figure.release_layout
            if fields is not None:
                self._first_year = fields.first_year
                self._year_count = fields.year_count
                self._has_unknown = fields.has_unknown
                self._owned_peak = fields.owned_peak
                self._plays_peak = fields.plays_peak
                self._release_rows = fields.rows
            self._top = (
                max((max(r.track_share, r.play_share) for r in self._figure.rows), default=1.0)
                or 1.0
            )
        self._figure_changed()

    @property
    def figure(self) -> OwnedPlayedFigure | PlayedByYearFigure | None:
        return self._years if self._years is not None else self._figure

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

    def preferred_height(self) -> int:
        if self._years is not None:
            lines = 1 + len(self._years.years) + (1 if self._years.undated else 0)
            return round(self._line() * 2.4 + lines * self._row() + 8)
        figure = self._figure
        rows = len(figure.rows) if figure else 2
        return round(self._line() * 2.4 + rows * self._row() + 8)

    def _relayout(self) -> None:
        self._targets = []
        self._target_ranges = []
        if self._figure is not None and self._release_rows and self._release_mode != "shares":
            self._release_layout(self._figure)
            return
        self.setMinimumWidth(0)
        if self._years is not None:
            self._years_relayout(self._years)
            return
        figure = self._figure
        if figure is None or self.width() <= 0:
            return
        label_half = min(self.width() * 0.12, 90.0)
        metrics = QFontMetricsF(self.font())
        value_width = max(
            (metrics.horizontalAdvance(self._value_text(row)) for row in figure.rows), default=0.0
        )
        left_width = max(
            (metrics.horizontalAdvance(share_text(row.track_share)) for row in figure.rows),
            default=0.0,
        )
        self._middle = (self.width() + left_width - value_width) / 2
        self._half = max(12.0, self._middle - label_half - left_width - 10)
        top = self._line() * 2.0
        for index, row in enumerate(figure.rows):
            rect = QRectF(0, top + index * self._row(), self.width(), self._row())
            pick = _pick(("owned", row.key), row.label, row.track_count, row.mark, row.drill)
            if pick is not None and figure.release_years:
                pick = replace(
                    pick,
                    detail=f"{row.played_tracks:,} played at least once",
                    played_ids=row.played_ids,
                )
            self._targets.append(Target(pick, rect, row=index, column=0, centre=rect.center()))

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        if self._years is not None:
            self._years_paint(self._years, painter, tokens)
            return
        figure = self._figure
        if figure is None:
            return
        if self._release_mode != "shares" and figure.release_years:
            self._paint_release_years(figure, painter, tokens)
            return
        colours = self.colours(figure.families)
        label_half = min(self.width() * 0.12, 90.0)
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["muted"]))
        painter.drawText(
            QRectF(0, 0, self._middle - label_half, self._line() * 1.6),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            "Share of the tracks you own",
        )
        painter.drawText(
            QRectF(self._middle + label_half, 0, self._middle, self._line() * 1.6),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Share of the plays",
        )
        painter.setFont(self.font())
        dimmed = self._dimmed()
        for index, target in enumerate(self._targets):
            row = figure.rows[target.row]
            rect = target.rect
            if index == self._hover:
                painter.fillRect(rect, QColor(tokens["raised"]))
            painter.setOpacity(0.45 if dimmed and not self._is_selected(target) else 1.0)
            colour, pattern = colours.family(row.family), colours.pattern(row.family)
            height = max(MIN_PATTERN_SIDE, rect.height() * 0.42)
            owned = self._half * row.track_share / self._top
            played = self._half * row.play_share / self._top
            left = QPainterPath()
            left.addRoundedRect(
                QRectF(
                    self._middle - label_half - owned, rect.center().y() - height / 2, owned, height
                ),
                2,
                2,
            )
            right = QPainterPath()
            right.addRoundedRect(
                QRectF(self._middle + label_half, rect.center().y() - height / 2, played, height),
                2,
                2,
            )
            fill_patterned(painter, left, colour, pattern, theme_of(self), self._scale())
            fill_patterned(painter, right, colour, pattern, theme_of(self), self._scale())
            painter.setOpacity(1.0)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(self._middle - label_half, rect.top(), label_half * 2, rect.height()),
                int(Qt.AlignmentFlag.AlignCenter),
                row.label,
            )
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(
                QRectF(0, rect.top(), self._middle - label_half - owned - 6, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                share_text(row.track_share),
            )
            painter.drawText(
                QRectF(
                    self._middle + label_half + played + 6,
                    rect.top(),
                    self.width() - self._middle - label_half - played - 6,
                    rect.height(),
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                self._value_text(row),
            )
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(2, 2, -2, -2))

    def _release_layout(self, figure: OwnedPlayedFigure) -> None:
        self._release_left = int(min(max(126, self._line() * 8), 205))
        no_year = (
            max(self.fontMetrics().horizontalAdvance("No year") + 22, 80)
            if self._has_unknown
            else 0
        )
        years = self._year_count
        self.setMinimumWidth(self._release_left + 24 * years + no_year + 12)
        width = max(24.0, (self.width() - self._release_left - no_year - 12) / max(1, years))
        self._field_width = width
        self._field_height = self._row()
        self._field_top = 2 * self._line()
        self._unknown_width = no_year - 14
        layout = figure.release_layout
        if layout is not None:
            self._targets = layout.targets
            self._target_ranges = layout.ranges

    def _target_rect(self, target: Target) -> QRectF:
        if not self._target_ranges:
            return target.rect
        width = self._field_width
        left = self._release_left + min(target.column, self._year_count) * width
        if target.column > self._year_count:
            left += 14
            width = self._unknown_width
        return QRectF(
            left, self._field_top + target.row * self._field_height, width, self._field_height
        )

    def targets(self) -> list[Target]:
        self._ensure_layout()
        if not self._target_ranges:
            return super().targets()
        # Public callers get pixel positions. Painting and keyboard use project just the
        # fields in sight or under the cursor, regardless of the number of styles.
        return [
            replace(target, rect=rect, centre=rect.center())
            for target in self._targets
            for rect in (self._target_rect(target),)
        ]

    def _show_focus_tip(self) -> None:
        if self._target_ranges and self._targets and self.isVisible():
            self.field_focused.emit(self._target_rect(self._targets[self._focus]).center())
        super()._show_focus_tip()

    def _move_focus(self, key: int) -> int | None:
        if not self._target_ranges:
            return super()._move_focus(key)
        current = self._targets[self._focus]
        if key in {Qt.Key.Key_Left, Qt.Key.Key_Right}:
            span = self._target_ranges[current.row]
            step = -1 if key == Qt.Key.Key_Left else 1
            return max(span.start, min(span.stop - 1, self._focus + step))
        if key in {Qt.Key.Key_Up, Qt.Key.Key_Down}:
            step = -1 if key == Qt.Key.Key_Up else 1
            row = current.row + step
            while 0 <= row < len(self._target_ranges):
                span = self._target_ranges[row]
                if span:
                    return min(span, key=lambda i: abs(self._targets[i].column - current.column))
                row += step
            return self._focus
        return None

    def _target_at(self, position: QPointF) -> int | None:
        if not self._target_ranges:
            return super()._target_at(position)
        row = math.floor((position.y() - self._line() * 2) / self._row())
        if 0 <= row < len(self._target_ranges):
            for i in self._target_ranges[row]:
                if self._target_rect(self._targets[i]).contains(position):
                    return i
        return None

    def _release_item(self, index: int) -> OwnedReleaseYear:
        row = self._targets[index].row
        return self._release_rows[row][index - self._target_ranges[row].start]

    def paintEvent(self, event: QPaintEvent) -> None:
        self._paint_area = QRectF(event.rect())
        try:
            super().paintEvent(event)
        finally:
            self._paint_area = None

    def _paint_release_years(
        self, figure: OwnedPlayedFigure, painter: QPainter, tokens: dict[str, str]
    ) -> None:
        area = (
            painter.clipBoundingRect()
            if painter.hasClipping()
            else self._paint_area or QRectF(self.visibleRegion().boundingRect())
        )
        if area.isEmpty():
            return
        owned = self._release_mode == "owned"
        peak = self._owned_peak if owned else self._plays_peak
        line = self._line()
        label = self._release_left
        width = self._field_width
        colours = self.colours(figure.families)
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["text2"]))
        align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if area.top() < 2 * line:
            painter.drawText(
                QRectF(label, 0, self.width() - label, line),
                align,
                "Tracks owned by original release year"
                if owned
                else "Plays by original release year",
            )
            step = max(1, math.ceil((self.fontMetrics().horizontalAdvance("2000") + 8) / width))
            for offset in range(0, self._year_count, step):
                x = label + offset * width
                if area.left() - width * step <= x <= area.right():
                    painter.drawText(
                        QRectF(x, line, width * step, line), align, str(self._first_year + offset)
                    )
            if self._has_unknown:
                x = label + self._year_count * width + 14
                painter.drawText(QRectF(x, line, self.width() - x, line), align, "No year")
        first = max(0, math.floor((area.top() - 2 * line) / self._row()))
        last = min(len(figure.rows), math.ceil((area.bottom() - 2 * line) / self._row()))
        scale = self._scale()
        dpr = self.devicePixelRatioF()
        first_column = max(0, math.floor((area.left() - label) / width))
        last_column = math.ceil((area.right() - label) / width)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for index in range(first, last):
            row = figure.rows[index]
            colour = colours.family(row.family)
            brush = pattern_brush(colours.pattern(row.family), colours.ink(row.family), scale, dpr)
            y = 2 * line + index * self._row()
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(4, y, label - 8, self._row()),
                align,
                self.fontMetrics().elidedText(row.label, Qt.TextElideMode.ElideRight, label - 8),
            )
            span = self._target_ranges[index]
            for i, item in zip(span, self._release_rows[index], strict=True):
                target = self._targets[i]
                if item.year is not None and not first_column <= target.column < last_column:
                    continue
                amount = item.owned if owned else item.plays
                rect = self._target_rect(target).adjusted(1, 3, -1, -3)
                if amount:
                    painter.setOpacity(0.18 + 0.82 * math.sqrt(amount / peak))
                    painter.fillRect(rect, colour)
                    if brush is not None and min(rect.width(), rect.height()) >= MIN_PATTERN_SIDE:
                        painter.fillRect(rect, brush)
                else:
                    painter.setOpacity(1.0)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(QPen(QColor(tokens["muted"]), 1, Qt.PenStyle.DotLine))
                    painter.drawRect(rect)
                if self._is_selected(target):
                    painter.setOpacity(1.0)
                    self._paint_selected(painter, tokens, rect)
            painter.setOpacity(1.0)
        painter.restore()

    def tooltip_html(self, index: int) -> str:
        if self._years is not None:
            return self._years_tooltip(self._years, index)
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        row = figure.rows[self._targets[index].row]
        if self._target_ranges:
            item = self._release_item(index)
            when = str(item.year) if item.year is not None else "No year"
            plays = f"{item.plays:,.1f}".removesuffix(".0")
            return "<br>".join(
                (
                    f"<b>{html.escape(row.label)} · {when}</b>",
                    f"{item.track_count:,} tracks · {item.played_tracks:,} played at least once",
                    f"{plays} plays",
                    *self._actions_text(self._targets[index].pick),
                )
            )
        lines = [
            f"<b>{share_text(row.track_share)} of the tracks · "
            f"{share_text(row.play_share)} of the plays</b>",
            html.escape(row.label),
            html.escape(f"{row.track_count:,} tracks, {row.plays:,.0f} plays"),
        ]
        if figure.release_years:
            lines.append(
                html.escape(f"Played at least once: {row.played_tracks:,} of {row.track_count:,}")
            )
        lines.append(html.escape(self._difference(row)))
        lines.extend(html.escape(f"{label}: {plays:,.0f} plays") for label, plays in row.by_source)
        lines.extend(html.escape(text) for text in self._actions_text(self._targets[index].pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        if self._release_mode != "shares" and self._release_rows:
            tokens = tokens_of(self)
            unit = "tracks" if self._release_mode == "owned" else "plays"
            return [
                (f"Fewer {unit}", heat(tokens, 0.15), False),
                (f"More {unit}", heat(tokens, 1.0), False),
            ]
        return []

    def describe(self) -> str:
        if self._release_mode != "shares" and self._release_rows:
            unit = "tracks owned" if self._release_mode == "owned" else "plays"
            return (
                f"By original release year. Stronger colours show more {unit}. "
                "Use the arrow keys to move between fields."
            )
        if self._years is not None:
            return self._years_describe(self._years)
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        return " ".join(
            f"{r.label}: {share_text(r.track_share)} of the tracks, "
            f"{share_text(r.play_share)} of the plays."
            for r in figure.rows
        )

    def table_model(self) -> TableModel:
        model = self._amount_table()
        when = self.figure.period_note if self.figure is not None else ""
        if not when or not model.rows:
            return model
        return TableModel(
            (*model.headings, "Play period"),
            tuple((*row, (when, when)) for row in model.rows),
            tuple((*picks, None) for picks in model.picks),
        )

    def _amount_table(self) -> TableModel:
        if self._years is not None:
            return self._years_table(self._years)
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        if self._release_mode != "shares" and figure.release_years:
            return self._release_table(figure)
        sources = [label for label, _plays, _tracks, _note in figure.sources]
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for target, row in zip(self._targets, figure.rows, strict=False):
            per = dict(row.by_source)
            rows.append(
                (
                    (row.label, row.label.casefold()),
                    (f"{row.track_count:,}", float(row.track_count)),
                    (share_text(row.track_share), row.track_share),
                    (f"{row.plays:,.0f}", row.plays),
                    (share_text(row.play_share), row.play_share),
                    (
                        self._difference(row),
                        self._difference_points(row),
                    ),
                    (
                        f"{row.played_tracks:,}" if figure.release_years else "",
                        float(row.played_tracks),
                    ),
                    *((f"{per.get(s, 0):,.0f}", per.get(s, 0.0)) for s in sources),
                )
            )
            picks.append(
                (target.pick, target.pick, None, None, None, None, None, *(None for _s in sources))
            )
        return TableModel(
            (
                "Family",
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
                (str(item.year) if item.year is not None else "No year", float(item.year or 0)),
                (labels[item.key], labels[item.key].casefold()),
                (f"{item.track_count:,}", float(item.track_count)),
                (f"{item.played_tracks:,}", float(item.played_tracks)),
                (f"{item.plays:,.1f}", item.plays),
                (f"{item.owned:,.1f}", item.owned),
                (f"{item.played:,.1f}", item.played),
            )
            for item in figure.release_years
        )
        return TableModel(
            (
                "Original release year",
                "Family",
                "Tracks",
                "Played at least once",
                "Plays",
                "Weighted owned",
                "Weighted played",
            ),
            rows,
            tuple(
                (figure.release_picks.get((item.year, item.key)),) * 7
                for item in figure.release_years
            ),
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
            return "You own"
        if kind == "undated":
            return "No dates"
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
            )
        mark, drill, count = figure.cell_picks.get((year or 0, row.key), (None, None, 0))
        return _pick(
            ("played", str(year), row.key), f"{row.label}, played {year}", count, mark, drill
        )

    def _years_relayout(self, figure: PlayedByYearFigure) -> None:
        if self.width() <= 0:
            return
        label = min(max(self.width() * 0.12, 64.0), 110.0)
        right = 72.0
        width = max(40.0, self.width() - label - right)
        top = self._line() * 2.0
        for line, (kind, year) in enumerate(self._years_lines(figure)):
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
        label = min(max(self.width() * 0.12, 64.0), 110.0)
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["muted"]))
        painter.drawText(
            QRectF(label, 0, self.width() - label, self._line() * 1.6),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Share of the tracks you own, then of each year's plays",
        )
        painter.setFont(self.font())
        dimmed = self._dimmed()
        top = self._line() * 2.0
        for line, (kind, year) in enumerate(self._years_lines(figure)):
            y = top + line * self._row()
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(0, y, label - 8, self._row()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                self._years_label(kind, year),
            )
            plays = figure.undated if kind == "undated" else figure.year_totals.get(year or 0, 0.0)
            total = "" if kind == "owned" else f"{short_count(plays)} plays"
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(
                QRectF(self.width() - 68, y, 68, self._row()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                total,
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
            head = f"{share_text(share)} of the tracks you own"
            detail = f"{row.track_count:,} tracks"
        elif kind == "undated":
            head = f"{share_text(share)} of the plays without a date"
            detail = f"{value:,.0f} plays"
        else:
            head = f"{share_text(share)} of the plays in {year}"
            detail = f"{value:,.0f} plays"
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
            total = (
                0.0
                if kind == "owned"
                else figure.undated
                if kind == "undated"
                else figure.year_totals.get(year or 0, 0.0)
            )
            label = self._years_label(kind, year)
            rows.append(
                (
                    (
                        label,
                        float(year) if year is not None else (-1.0 if kind == "owned" else 0.0),
                    ),
                    ("" if kind == "owned" else f"{total:,.0f}", total),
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


def read_all_again_text(status: Mapping[str, Any], *, today: date | None = None) -> str:
    """0.8.64: the line beside Read all plays again, from
    ``plex.plays.status``'s ``read_all_again``: when Plex's whole play history was last read
    again and what came of it (the plays replaced, kept and why, could not finish, stopped), and
    when the next one runs (``today``: the local date; "" when the status does not say).

    Review T1011f: one that can't finish on this server says so and why (``cannot_finish``; the
    next one waits a week or a month), one the owner cancelled says so, and a record that can't
    be read says that (``record_unreadable``)."""

    if status.get("paused"):
        return "Full re-read paused. Continue starts from the beginning."
    if not status.get("schedule"):
        return ""
    if status.get("record_unreadable"):
        words = "The record of full re-reads couldn't be read."
        return f"{words} Only when you choose it." if status.get("schedule") == "manual" else words
    last = status.get("last")
    retry = False
    if isinstance(last, Mapping) and last.get("result"):
        when = f"Full re-read {last.get('ago') or ''}".rstrip()
        result = str(last.get("result"))
        message = str(last.get("message") or "").strip()
        if result == "replaced":
            dropped = int(last.get("dropped") or 0)
            gone = f"{dropped:,} deleted in Plex dropped" if dropped else "none to drop"
            words = f"{when}: plays replaced, {gone}."
        elif result == "kept":
            reason = message.removeprefix(_KEPT_PREFIX).strip() or "the two reads differed."
            retry = bool(last.get("cannot_finish"))
            if retry:
                words = f"{when} can't finish on this server: {reason}"
            else:
                words = f"{when} kept the plays already read: {reason}"
            words += "" if words.endswith(".") else "."
        elif result == "failed":
            words = f"{when} could not finish: {message.rstrip('.') or 'Plex did not answer'}."
        elif result == "cancelled":
            words = f"{when} was cancelled."
        else:
            words = f"{when} was interrupted."
    else:
        words = "No full re-read yet."
    if status.get("schedule") == "manual":
        return f"{words} Only when you choose it."
    try:
        night = date.fromisoformat(str(status.get("next_night") or ""))
    except ValueError:
        return words
    lead = "It tries again early" if retry else "Next: early"
    if night == (today or date.today()):
        return f"{words} {lead} today."
    return f"{words} {lead} on {_MONTHS[night.month - 1]} {night.day}."


# 0.8.64 (review T1011g): Cancel of Read all plays again asks first.
CANCEL_READ_ALL_AGAIN_QUESTION: Final = CancelQuestion(
    title="Cancel Read all plays again?",
    text="The published plays stay.",
    detail="A read in progress ends after the current page. The next full re-read begins with "
    "the first page.",
    confirm="Cancel Read all plays again",
    keep="Keep reading",
)
# Review T1011g: the one wording for a plays cache that can't be read just now (as the
# played-in figures say it), and for a damaged cache set aside.
UNREAD_WORDS: Final = "Plex's plays couldn't be read just now."
SET_ASIDE_WORDS: Final = (
    "The Plex plays cache was damaged, so it was set aside. Plex's plays will be read again at "
    "the next read."
)


def _attempt_text(last: object) -> str:
    """What the last read here came to, after the freshness line ("" when nothing to say;
    review T1011g: nothing for a damaged cache set aside, which the line says itself)."""

    if not isinstance(last, Mapping) or last.get("set_aside"):
        return ""
    state = last.get("status")
    message = str(last.get("message") or "").strip()
    if state == "failed":
        return f" The last read failed: {message.rstrip('.') or 'Plex did not answer'}."
    if state == "kept":
        return f" {message or 'Read all plays again changed nothing.'}"
    if state == "cancelled":
        # 0.8.64 (review T1011f): the owner's Cancel of Read all plays again.
        return f" {message or 'Read all plays again was cancelled.'}"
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
        caption = QLabel("Whose plays")
        caption.setObjectName("genresTimeControlLabel")
        self.account_box = QComboBox()
        self.account_box.setObjectName("genresPlaysAccount")
        self.account_box.setAccessibleName("Whose plays")
        self.account_box.setToolTip(
            "Count everyone's Plex plays, or one account's. JRiver's and Kodi's plays are not "
            "per account and always count."
        )
        self.account_box.addItem(EVERYONE_TEXT, "")
        caption.setBuddy(self.account_box)
        self.read_button = QPushButton("Read plays from Plex now")
        self.read_button.setObjectName("genresPlexReadButton")
        self.read_button.setAccessibleName("Read plays from Plex now")
        self.read_button.setToolTip(
            "Read every track's plays from Plex again (Plex is only read). BeatNeat also "
            "reads them once a day."
        )
        self.read_button.setMinimumHeight(24)
        # 0.8.64 (review T1011d): a read only adds plays; this one may drop plays deleted in
        # Plex, only when two full reads of the history agree.
        self.again_button = QPushButton("Read all plays again")
        self.again_button.setObjectName("genresPlexReadAllButton")
        self.again_button.setAccessibleName("Read all plays again")
        self.again_button.setToolTip(
            "Read Plex's whole play history twice and replace the plays read so far only when "
            "both reads agree. A play you delete in Plex stays counted until you do this. "
            "BeatNeat also does it early in the morning, every month unless you change "
            "Read all Plex plays again in Settings."
        )
        self.again_button.setMinimumHeight(24)
        # 0.8.64 (review T1011f): Cancel while a Read all plays again runs here.
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("genresPlexReadAllCancelButton")
        self.cancel_button.setAccessibleName("Cancel Read all plays again")
        self.cancel_button.setToolTip(
            "Cancel Read all plays again. It ends after the page it is reading; nothing "
            "changes, and the plays already read stay."
        )
        self.cancel_button.setMinimumHeight(24)
        self.cancel_button.setVisible(False)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setObjectName("genresPlexReadAllPauseButton")
        self.pause_button.setAccessibleName("Pause Read all plays again")
        self.pause_button.setToolTip(
            "Pause after the current page. Published plays stay available."
        )
        self.pause_button.setMinimumHeight(24)
        self.pause_button.hide()
        self.continue_button = QPushButton("Continue")
        self.continue_button.setObjectName("genresPlexReadAllContinueButton")
        self.continue_button.setAccessibleName("Continue Read all plays again")
        self.continue_button.setToolTip("Read all plays again from the first page.")
        self.continue_button.setMinimumHeight(24)
        self.continue_button.hide()
        self.again_status = QLabel("")
        self.again_status.setObjectName("genresPlexReadAllStatus")
        self.again_status.setAccessibleName("Last full re-read of Plex's plays")
        self.again_status.setWordWrap(True)
        self.freshness = QLabel("")
        self.freshness.setObjectName("genresPlexFreshness")
        self.freshness.setAccessibleName("When Plex plays were read")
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
        self.period_box = QComboBox()
        self.period_box.setMinimumHeight(24)
        self.period_box.setAccessibleName("Play history period")
        self.period_box.addItem("All time", "all_time")
        self.period_box.addItem("Last 12 months", "last_12_months")
        self.release_box = QComboBox()
        self.release_box.setMinimumHeight(24)
        self.release_box.setAccessibleName("Owned and played figure")
        self.release_box.addItem("Compare shares", "shares")
        self.release_box.addItem("Owned by original release year", "owned")
        self.release_box.addItem("Plays by original release year", "plays")
        choices_layout.addWidget(self.period_box)
        choices_layout.addWidget(self.release_box)
        layout.addWidget(choices)
        self.chart = OwnedPlayedChart()
        self.period_box.currentIndexChanged.connect(lambda _index: self.period_changed.emit())
        self._table_shown = False
        self._charts_hidden = False
        layout.addWidget(self.chart, 1)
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

    def apply_status(self, status: Mapping[str, Any] | None, *, unreadable: bool) -> None:
        self._unreadable = unreadable
        if status is not None:
            self._apply(status)
        elif self.control is not None and unreadable:
            self._read_availability = UNREAD_WORDS
            self._set_read_enabled(False)
            self.freshness.setText(UNREAD_WORDS)

    def _unread_words(self) -> str:
        if self._unreadable:
            return "Plex's plays couldn't be read just now."
        return "Plex plays have not been read yet."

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
            self.chart.set_figure(empty)
        self._charts_hidden = hidden
        self.chart.setVisible(not hidden and not self._table_shown)

    def show_table(self, shown: bool) -> None:
        self._table_shown = shown
        self.chart.setVisible(not shown and not self._charts_hidden)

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
        return waits_for("the Plex plays request") if self._read_runner.busy else ""

    def _read_blocker(self) -> str:
        return self._request_blocker() or self._read_availability

    def read_now(self) -> None:
        control = self.control
        reason = self._read_blocker()
        if control is None and not reason:
            reason = "Connect Plex before reading plays."
        if report_blocker(reason, self.freshness.setText) or control is None:
            return
        self._set_read_enabled(False)
        self.freshness.setText("Asking Plex…")
        self._run(self._read_runner, "read", control.read_now)

    def read_all_again(self) -> None:
        """Read all plays again: the whole history twice (see ``application/plex_plays``)."""

        control = self.control
        reason = self._read_blocker()
        if control is None and not reason:
            reason = "Connect Plex before reading plays."
        if report_blocker(reason, self.freshness.setText) or control is None:
            return
        self._set_read_enabled(False)
        self.freshness.setText("Asking Plex…")
        self._run(self._read_runner, "read", control.read_all_again)

    def pause_read_all_again(self) -> None:
        self._control_read("pause", "Pausing Read all plays again…")

    def continue_read_all_again(self) -> None:
        self._control_read("continue_read", "Continuing Read all plays again…")

    def cancel_read_all_again(self) -> None:
        reason = self._request_blocker()
        if not callable(getattr(self.control, "cancel", None)) and not reason:
            reason = "There is no Plex play read to cancel."
        if report_blocker(reason, self.freshness.setText):
            return
        if ask_cancel(self, CANCEL_READ_ALL_AGAIN_QUESTION):
            self._control_read("cancel", "Cancelling Read all plays again…")

    def _control_read(self, action: str, message: str) -> None:
        work = getattr(self.control, action, None)
        reason = self._request_blocker()
        if not callable(work) and not reason:
            reason = "This control is unavailable for the current Plex play read."
        if report_blocker(reason, self.freshness.setText) or not callable(work):
            return
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            set_action_blocker(button, waits_for("the Plex plays request"))
        self.freshness.setText(message)
        self._run(self._read_runner, action, work)

    def _set_read_enabled(self, enabled: bool) -> None:
        reason = self._read_blocker()
        set_action_blocker(self.read_button, reason, enabled=enabled)
        set_action_blocker(self.again_button, reason, enabled=enabled)

    def _failed(self, _phase: str, message: str) -> None:
        self._set_read_enabled(self.control is not None)
        self.freshness.setText(f"Plex plays could not be read: {message}")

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
            waits_for("the current Plex plays read")
            if reading
            else ""
            if configured
            else "Connect Plex before reading plays."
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
                reason = waits_for("the current Plex plays read")
            set_action_blocker(button, reason, enabled=enabled)
        self.again_button.setVisible(not paused and not again_here)
        read_at = status.get("read_at")
        if reading:
            progress = status.get("progress") or {}
            progress = progress if isinstance(progress, Mapping) else {}
            tracks = int(progress.get("tracks") or 0)
            what = (
                "Reading all plays from Plex again…"
                if progress.get("again")
                else "Reading plays from Plex…"
            )
            if on_server:
                what = f"The automation server is {what[0].lower()}{what[1:]}"
            if tracks:
                what = f"{what} {tracks:,} tracks so far."
            connection = str(status.get("reader_connection_error") or "")
            self.freshness.setText(
                " ".join(filter(None, (what, self._read_availability, connection)))
            )
            self._keep_polling(POLL_MS)
        elif not configured:
            self.freshness.setText("Plex is not set up, so no Plex plays are read.")
            self._keep_polling(IDLE_POLL_MS)
        else:
            self._keep_polling(IDLE_POLL_MS)
            if self._unreadable or status.get("cache_unreadable"):
                # Review T1011f: not "not read yet": the plays cache can't be read just now
                # (review T1011g: the played-in figures' wording).
                words = UNREAD_WORDS
            elif status.get("cache_set_aside") and not read_at:
                # Review T1011g: a damaged cache was set aside; the next read builds a new one.
                words = SET_ASIDE_WORDS
            elif read_at:
                words = f"Plex plays read {status.get('read_ago') or 'just now'}."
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
            self.account_box.addItem(EVERYONE_TEXT, "")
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
    "FactCellView",
    "FactGridChart",
    "FactGridFigure",
    "FingerprintView",
    "FingerprintsChart",
    "FingerprintsFigure",
    "FingerprintsView",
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
