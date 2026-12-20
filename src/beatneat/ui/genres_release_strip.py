"""Owned & played by original release year: the figure and its strip (0.9.1).

* :class:`OwnedPlayedFigure`: each family's (or style's) tracks and plays, and the same for every
  original release year. The data layer counts it in one read; everything here adds up those
  counts, so selecting years reads nothing.
* :class:`ReleaseStripChart`: "When the music you play was released": a row per family (or one of
  the largest styles) and a field per year, shaded by its tracks owned or its plays. It fits the
  width it has. A few stray early years share one field, the songs without a year have their own,
  and a span above marks the years played most.

A drag across a row's years, or Shift with the arrow keys, selects that range. Its pick carries one
mark (``GenreMark.released``) whose tracks the Library lists: the songs played at least once while
the strip shows plays, every owned song while it shows tracks owned.
"""

from __future__ import annotations

import html
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Final, Literal

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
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

from beatneat.application.genre_history.boards import MOST_PLAYED, ranked_artists
from beatneat.application.genre_history.models import OwnedReleaseYear, PlayedArtist
from beatneat.domain.analytics import FIRST_YEAR
from beatneat.domain.genre_marks import (
    UNKNOWN_PERIOD,
    GenreMark,
    figure_mark,
    released_text,
    released_words,
    released_years,
)
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_time_charts import (
    SELECT_MODIFIER,
    ZOOM_DRAG_PIXELS,
    GenreChart,
    Pick,
    Target,
)
from beatneat.ui.genres_time_models import share_text
from beatneat.ui.genres_time_style import faded, fill_patterned, theme_of, tokens_of
from beatneat.ui.toast import announce

type Drill = dict[str, Any]
# What the strip shades: the tracks owned, or the plays.
type StripMode = Literal["owned", "played"]

# At the Styles level the strip has a row for each of the largest ones.
STRIP_STYLES: Final = 24
# Early years holding at most this share of the tracks between them are strays, gathered in one
# field when that shortens the axis by at least STRAY_YEARS.
STRAY_SHARE: Final = 0.005
STRAY_YEARS: Final = 10
# The span above the strip: the shortest run of years with this share of the tracks or plays.
PEAK_SHARE: Final = 1 / 3
# The shades begin at these places of the sorted amounts, rounded down to an even number.
SHADE_PLACES: Final = (0.4, 0.7, 0.9)
_EVEN: Final = (1, 2, 3, 4, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200, 250, 300, 400, 500)
SHADES: Final = ("chart_seq_1", "chart_seq_2", "chart_seq_3", "chart_seq_4")
# The kinds of pick the strip makes: one year owned, several years owned, and played songs.
RELEASE_KINDS: Final = frozenset({"release_year", "release_range", "release_played"})


# ---- the figure ---------------------------------------------------------------------------------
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
    # The songs played at least once, and the artists played most.
    played_mark: object | None = None
    most_played: tuple[PlayedArtist, ...] = ()

    def totals(self) -> ReleaseTotals:
        """What the family has over every release year."""

        return ReleaseTotals(
            self.track_count,
            self.played_tracks,
            self.plays,
            tuple(artist.name for artist in self.most_played),
            self.played_ids,
        )


@dataclass(frozen=True, slots=True)
class ReleaseTotals:
    """What a family has in a range of release years."""

    tracks: int = 0
    played: int = 0
    plays: float = 0.0
    artists: tuple[str, ...] = ()
    played_ids: tuple[int, ...] = ()

    def lines(self) -> tuple[str, ...]:
        """The counts in words, for the tooltip and the Selection panel."""

        share = share_text(self.played / self.tracks if self.tracks else 0.0)
        return (
            msg.GCARDS_OWNED_COUNT(n=self.tracks),
            msg.GCARDS_HEARD(n=self.played, share=share),
            msg.GCARDS_PLAYS(amount=amount_text(self.plays)),
            *((msg.GCARDS_MOST_PLAYED(names=", ".join(self.artists)),) if self.artists else ()),
        )


@dataclass(frozen=True, slots=True)
class ReleaseLayout:
    """The strip's rows and years, prepared once on the thread that reads the figure."""

    rows: tuple[OwnedPlayedRowView, ...]
    # Each row's counts by release year (None: the songs without one).
    fields: tuple[Mapping[int | None, OwnedReleaseYear], ...]
    first_year: int
    last_year: int
    # Whether earlier years share the first field, and songs without a year have the last.
    before: bool
    unknown: bool
    shades: Mapping[StripMode, tuple[int, ...]]
    peaks: Mapping[StripMode, tuple[int, int] | None]

    def totals(self, row: int, first: int | None, last: int | None) -> ReleaseTotals:
        """A row's counts from ``first`` to ``last`` (None: the songs without a year)."""

        if first is None or last is None:
            chosen = [item for year, item in self.fields[row].items() if year is None]
        else:
            chosen = [
                item
                for year, item in self.fields[row].items()
                if year is not None and first <= year <= last
            ]
        artists = ranked_artists(artist for item in chosen for artist in item._artists)
        return ReleaseTotals(
            sum(item.track_count for item in chosen),
            sum(item.played_tracks for item in chosen),
            sum(item.plays for item in chosen),
            tuple(artist.name for artist in artists[:MOST_PLAYED]),
            tuple(sorted(track for item in chosen for track in item._played_ids)),
        )


def amount_text(amount: float) -> str:
    """Plays in words. A song of several genres shares its plays among them, so a small amount
    keeps a decimal."""

    decimals = 0 if amount >= 10 or round(float(amount), 1).is_integer() else 1
    return display_number(amount, decimals=decimals)


def axis_start(tracks: Mapping[int, float]) -> int | None:
    """The first year the strip gives a field of its own. A few stray early years (a wrong tag,
    a lone old recording) never stretch it: the axis starts with the decade in which the music
    does."""

    years = sorted(year for year, count in tracks.items() if count > 0)
    if not years:
        return None
    total = sum(tracks[year] for year in years)
    counted = 0.0
    real = years[-1]
    for year in years:
        counted += tracks[year]
        if counted > total * STRAY_SHARE:
            real = year
            break
    start = next(year for year in years if year >= real // 10 * 10)
    return start if start - years[0] >= STRAY_YEARS else years[0]


def _even(amount: float) -> int:
    """``amount`` rounded down to a number that reads well in a legend."""

    if amount < 500:
        return max((step for step in _EVEN if step <= amount), default=0)
    step = 10 ** (len(str(int(amount))) - 1)
    step = step // 2 if amount >= 1_000 else step
    return int(amount // step * step)


def shade_steps(amounts: Iterable[float]) -> tuple[int, ...]:
    """Where the second, third and strongest shade begin. They follow the amounts there are, so
    a library with a handful of plays per year shows as much as one with thousands."""

    found = sorted(amount for amount in amounts if amount > 0)
    steps: list[int] = []
    for place in SHADE_PLACES if found else ():
        even = _even(found[min(len(found) - 1, int(len(found) * place))])
        below = steps[-1] if steps else found[0]
        if even <= below:  # many equal amounts: the next one up still has its own shade
            even = next((step for step in _EVEN if step > below), 0)
        if below < even <= found[-1]:
            steps.append(even)
    return tuple(steps)


def peak_years(amounts: Mapping[int, float]) -> tuple[int, int] | None:
    """The shortest run of years holding at least a third of the amounts (the fullest such run,
    then the earliest)."""

    years = sorted(year for year, amount in amounts.items() if amount > 0)
    wanted = sum(amounts[year] for year in years) * PEAK_SHARE - 1e-9
    best: tuple[int, float, int, int] | None = None
    held = 0.0
    start = 0
    for year in years:
        held += amounts[year]
        while held - amounts[years[start]] >= wanted:
            held -= amounts[years[start]]
            start += 1
        if held >= wanted:
            run = (year - years[start], -held, years[start], year)
            best = run if best is None else min(best, run)
    return None if best is None else (best[2], best[3])


def _layout(figure: OwnedPlayedFigure) -> ReleaseLayout:
    # Styles come with the families the slope chart draws, the largest style first.
    rows = figure.rows[:STRIP_STYLES] if figure.families_rows else figure.rows
    fields: dict[str, dict[int | None, OwnedReleaseYear]] = {row.key: {} for row in rows}
    owned: dict[int, float] = {}
    played: dict[int, float] = {}
    for item in figure.release_years:
        if item.key not in fields:
            continue
        fields[item.key][item.year] = item
        if item.year is not None:
            owned[item.year] = owned.get(item.year, 0.0) + item.owned
            played[item.year] = played.get(item.year, 0.0) + item.plays
    start = axis_start(owned) or 0
    shown = [
        item
        for row in fields.values()
        for year, item in row.items()
        if year is None or year >= start
    ]
    return ReleaseLayout(
        rows,
        tuple(fields.values()),
        start,
        max(owned, default=0),
        before=any(year < start for year in owned),
        unknown=any(None in row for row in fields.values()),
        shades={
            "owned": shade_steps(item.owned for item in shown),
            "played": shade_steps(item.plays for item in shown),
        },
        peaks={"owned": peak_years(owned), "played": peak_years(played)},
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
    # Each release year's own opening: every owned song, and the songs played at least once.
    release_picks: Mapping[tuple[int | None, str], Pick] = field(default_factory=dict)
    played_picks: Mapping[tuple[int | None, str], Pick] = field(default_factory=dict)
    # When ``rows`` are styles: the families, which the slope chart keeps.
    families_rows: tuple[OwnedPlayedRowView, ...] = ()
    release_layout: ReleaseLayout | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.release_years:
            object.__setattr__(self, "release_layout", _layout(self))

    @property
    def empty(self) -> bool:
        return not any(row.tracks or row.plays for row in self.rows)

    @property
    def slope_rows(self) -> tuple[OwnedPlayedRowView, ...]:
        return self.families_rows or self.rows


# ---- the picks ----------------------------------------------------------------------------------
def _drill(mark: GenreMark, label: str, played: Sequence[int] | None) -> Drill:
    document = mark.facet().document()
    drill: Drill = {
        "kind": "library",
        "facet": document,
        "facets": [{**document, "label": label}],
        "label": label,
        "level": "tracks",
    }
    if played is not None:
        drill["played"] = {mark.facet().value: list(played)}
    return drill


def _selection_label(name: str, first: int | None, last: int | None, heard: bool) -> str:
    """The selection panel and spoken description. Library drills retain released_words."""

    if first is None or last is None:
        label = msg.GSTRIP_NO_RELEASE(name=name)
    elif first == last:
        label = msg.GSTRIP_RELEASED(name=name, year=str(first))
    elif first == FIRST_YEAR:
        label = msg.GSTRIP_RELEASED_BEFORE(name=name, year=str(last + 1))
    else:
        label = msg.GSTRIP_RELEASED_SPAN(name=name, first=str(first), last=str(last))
    return msg.GSTRIP_HEARD(selection=label) if heard else label


def release_pick(
    row: OwnedPlayedRowView, released: str, totals: ReleaseTotals, *, played: bool
) -> Pick | None:
    """The songs of ``row`` first released in ``released`` (``GenreMark.released``): the ones
    played at least once, or (``played`` false, or none was played) every owned one."""

    if not totals.tracks:
        return None
    heard = played and bool(totals.played)
    years = released_years(released)
    first, last = years or (None, None)
    whole = row.played_mark if heard else row.mark
    label = f"{row.label}, {released_words(released)}"
    if heard:
        label += ", played at least once"
    mark = None
    if isinstance(whole, GenreMark):
        mark = figure_mark(whole, released=released)
        if mark is None:
            return None
    elif row.mark is not None or row.drill is None:
        return None
    # A source with its own drill and no Library marks can show details in the map
    # and table. Never turn those details into a substitute selection by track ID.
    ids = totals.played_ids if mark is not None else ()
    if heard:
        key = ("release_played", released, row.key)
    elif years is None or years[0] == years[1]:
        key = ("release_year", UNKNOWN_PERIOD if years is None else str(years[0]), row.key)
    else:
        key = ("release_range", released, row.key)
    return Pick(
        key,
        label,
        totals.played if heard else totals.tracks,
        None if mark is None else _drill(mark, label, ids if heard else None),
        marks=() if mark is None else (mark,),
        track_ids=ids if heard else (),
        detail=msg.GSTRIP_DETAIL(count=totals.played, amount=amount_text(totals.plays)),
        played_ids=ids,
        facts=totals.lines(),
        display_label=_selection_label(row.label, first, last, heard) if viewing_draft() else "",
    )


def picked_years(pick: Pick) -> tuple[int | None, int | None, bool] | None:
    """The first and last release year a pick of the strip stands for, and whether it is the
    played songs."""

    if pick.kind not in RELEASE_KINDS:
        return None
    text = pick.key[1]
    if text.isdigit():
        return int(text), int(text), False
    first, last = released_years(text) or (None, None)
    return first, last, pick.kind == "release_played"


# ---- the strip ----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Column:
    """A field's years (None: no release year), its name and its place across the strip."""

    first: int | None
    last: int | None
    name: str
    left: float
    right: float

    @property
    def early(self) -> bool:
        return self.first is not None and self.first != self.last

    def holds(self, first: int | None, last: int | None) -> bool:
        if self.first is None or self.last is None or first is None or last is None:
            return self.first is None and first is None
        return self.first <= last and self.last >= first


class ReleaseStripChart(GenreChart):
    """Each family's tracks or plays by original release year (see the module)."""

    title = msg.GCARDS_PLAY_TITLE.text
    field_focused = Signal(QPointF)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GCARDS_PLAY_TITLE()
        self._figure: OwnedPlayedFigure | None = None
        self._mode: StripMode = "played"
        self._columns: list[_Column] = []
        self._places: dict[tuple[int, int], int] = {}
        self._left = 0.0
        self._head = 0.0
        self._peak_lines: list[str] = []
        # A press on a year (row, column, where), the fields a drag spans (row, its two ends)
        # and the column the keyboard's range began at.
        self._pressed: tuple[int, int, QPointF] | None = None
        self._span: tuple[int, int, int] | None = None
        self._anchor: int | None = None

    # -- the figure -------------------------------------------------------------------------------
    def set_figure(self, figure: OwnedPlayedFigure | None) -> None:
        self._figure = figure
        self._cancel_drag()
        self._anchor = None
        self._figure_changed()

    def set_mode(self, mode: StripMode) -> None:
        if mode != self._mode:
            self._mode = mode
            self.title = msg.GCARDS_OWN_TITLE() if mode == "owned" else msg.GCARDS_PLAY_TITLE()
            self._figure_changed()

    def mode(self) -> StripMode:
        return self._mode

    def layout_shown(self) -> ReleaseLayout | None:
        return None if self._figure is None else self._figure.release_layout

    def rows(self) -> tuple[OwnedPlayedRowView, ...]:
        layout = self.layout_shown()
        return () if layout is None else layout.rows

    def has_figure(self) -> bool:
        return self.layout_shown() is not None

    def empty_text(self) -> str:
        return msg.GCARDS_EMPTY_STRIP()

    # -- geometry ---------------------------------------------------------------------------------
    def _row(self) -> float:
        rows = max(1, len(self.rows()))
        spare = (self._available - self._head_height() - self._axis_height()) / rows
        return max(24.0, self._line() * 1.5, min(spare, 40.0 * self._scale()))

    def _head_height(self) -> float:
        return self._line() * (max(1, len(self._peak_lines)) + 0.1) + 10

    def _wrap_peak(self, metrics: QFontMetricsF) -> list[str]:
        """Keep the years visible. Reserve another line before shortening a long word."""

        text = self.peak_text()
        width = self.width() - 2
        if not viewing_draft() or metrics.horizontalAdvance(text) <= width:
            return [text]
        lines: list[str] = []
        for word in text.split(" "):
            if lines and metrics.horizontalAdvance(f"{lines[-1]} {word}") <= width:
                lines[-1] += " " + word
            else:
                lines.append(metrics.elidedText(word, Qt.TextElideMode.ElideRight, width))
        return lines

    def _axis_height(self) -> float:
        return QFontMetricsF(self._small_font()).height() * 2 + 8

    def preferred_height(self) -> int:
        rows = max(1, len(self.rows()))
        return round(self._head_height() + rows * self._row() + self._axis_height())

    def _relayout(self) -> None:
        self._targets = []
        self._columns = []
        self._places = {}
        self._peak_lines = []
        layout = self.layout_shown()
        if layout is None or self.width() <= 0:
            return
        metrics = QFontMetricsF(self._small_font())
        self._peak_lines = self._wrap_peak(metrics)
        widest = max((metrics.horizontalAdvance(row.label) for row in layout.rows), default=0.0)
        self._left = round(min(widest + 30, max(96.0, self.width() * 0.3)))
        self._head = round(self._head_height())
        left = self._left
        right = float(self.width() - 2)
        before = msg.GSTRIP_BEFORE(year=str(layout.first_year))
        unknown = msg.GSTRIP_NO_YEAR()
        # The two end captions share a width. Wrap each at the last space, but always
        # leave room for the years between them, even with a large font.
        widest_line = max(
            metrics.horizontalAdvance(line)
            for caption in (before, unknown)
            for line in caption.rsplit(maxsplit=1)
        )
        wide = round(max(24.0, widest_line + 4))
        ends = int(layout.before) + int(layout.unknown)
        if viewing_draft() and ends:
            wide = min(wide, max(24, int((right - left) / (ends + 1)) - 6))
        if layout.before:
            self._columns.append(
                _Column(FIRST_YEAR, layout.first_year - 1, before, left, left + wide)
            )
            left += wide + 6
        if layout.unknown:
            right -= wide + 6
        years = range(layout.first_year, layout.last_year + 1) if layout.first_year else range(0)
        step = max(0.0, right - left) / max(1, len(years))
        edges = [float(round(left + index * step)) for index in range(len(years) + 1)]
        self._columns.extend(
            _Column(year, year, str(year), low, high)
            for year, (low, high) in zip(years, pairwise(edges), strict=True)
        )
        if layout.unknown:
            self._columns.append(_Column(None, None, unknown, right + 6, right + 6 + wide))
        height = self._row()
        for row, fields in enumerate(layout.fields):
            early = any(year is not None and year < layout.first_year for year in fields)
            for index, column in enumerate(self._columns):
                if not (early if column.early else column.first in fields):
                    continue
                top = self._head + row * height
                rect = QRectF(column.left, top, column.right - column.left, height)
                self._places[row, index] = len(self._targets)
                # Its pick is made when the field is first pointed at or asked for.
                self._targets.append(Target(None, rect, row, index, rect.center()))

    def column_names(self) -> list[str]:
        self._ensure_layout()
        return [column.name for column in self._columns]

    def field_rect(self, row: int, column: int) -> QRectF:
        """A field's place, whether or not the family has songs there."""

        self._ensure_layout()
        found = self._columns[column]
        height = self._row()
        return QRectF(found.left, self._head + row * height, found.right - found.left, height)

    def _spot(self, position: QPointF) -> tuple[int, int] | None:
        """The row and column under ``position``."""

        row = int((position.y() - self._head) // self._row())
        if position.y() < self._head or not 0 <= row < len(self.rows()):
            return None
        for index, column in enumerate(self._columns):
            if column.left <= position.x() < column.right:
                return row, index
        return None

    def _ranged(self) -> range:
        """The columns a range can hold: every one but No year."""

        unknown = bool(self._columns) and self._columns[-1].first is None
        return range(len(self._columns) - int(unknown))

    # -- picks ------------------------------------------------------------------------------------
    def range_pick(self, row: int, first: int, last: int) -> Pick | None:
        """The pick of a row's fields from column ``first`` to ``last``."""

        self._ensure_layout()
        low, high = sorted((first, last))
        return self._years_pick(
            row, self._columns[low].first, self._columns[high].last, self._mode == "played"
        )

    def _years_pick(
        self, row: int, first: int | None, last: int | None, played: bool
    ) -> Pick | None:
        layout = self.layout_shown()
        if layout is None:
            return None
        return release_pick(
            layout.rows[row],
            released_text(first, last),
            layout.totals(row, first, last),
            played=played,
        )

    def converted(self, pick: Pick) -> Pick | None:
        """The same years of the same family in what the strip shows now (None: not a pick of
        the strip, or nothing is there any more)."""

        years, row = picked_years(pick), self._row_of(pick)
        if years is None or row is None:
            return None
        return self._years_pick(row, years[0], years[1], self._mode == "played")

    def redrawn_picks(self, wanted: Sequence[Pick]) -> Iterator[Pick]:
        for pick in wanted:
            years, row = picked_years(pick), self._row_of(pick)
            if years is not None and row is not None:
                found = self._years_pick(row, *years)
                if found is not None:
                    yield found

    def _row_of(self, pick: Pick) -> int | None:
        if pick.kind not in RELEASE_KINDS:
            return None
        return next((i for i, row in enumerate(self.rows()) if row.key == pick.key[2]), None)

    def _with_pick(self, index: int) -> Target:
        target = self._targets[index]
        if target.pick is None:
            target.pick = self.range_pick(target.row, target.column, target.column)
        return target

    def targets(self) -> list[Target]:
        self._ensure_layout()
        return [self._with_pick(index) for index in range(len(self._targets))]

    def _target_at(self, position: QPointF) -> int | None:
        spot = self._spot(position)
        index = None if spot is None else self._places.get(spot)
        if index is not None:
            self._with_pick(index)
        return index

    def _choose(self, pick: Pick | None, additive: bool) -> None:
        # The same years again stay selected (a plain pick of them would clear the selection).
        if pick is not None and (additive or self._selected != {pick.key}):
            self.picked.emit(pick, additive)

    # -- the mouse --------------------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._anchor = None
        self._pressed = self._span = None
        if event.button() == Qt.MouseButton.LeftButton:
            spot = self._spot(event.position())
            if spot is not None and spot[1] in self._ranged():
                self._pressed = (*spot, event.position())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pressed is None or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        row, start, origin = self._pressed
        if self._span is None and abs(event.position().x() - origin.x()) < ZOOM_DRAG_PIXELS:
            return
        self._hover = None
        span = (row, start, self._nearest(event.position().x()))
        if span != self._span:
            self._span = span
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self._show_range_tip(event.globalPosition().toPoint())
            self.update()
        event.accept()

    def _nearest(self, x: float) -> int:
        return min(
            self._ranged(),
            key=lambda index: max(
                self._columns[index].left - x, x - self._columns[index].right, 0.0
            ),
        )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        span, self._span, self._pressed = self._span, None, None
        if span is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        self.unsetCursor()
        self._focus = self._places.get((span[0], span[2]), self._focus)
        additive = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self._choose(self.range_pick(*span), additive)
        self.update()
        event.accept()

    def _cancel_drag(self) -> None:
        if self._span is not None or self._pressed is not None:
            self._span = self._pressed = None
            self.unsetCursor()
            QToolTip.hideText()
            self.update()
        super()._cancel_drag()

    # -- the keyboard -----------------------------------------------------------------------------
    def focus_field(self, row: int, column: int) -> None:
        self._ensure_layout()
        self._focus = self._places.get((row, column), self._focus)
        self._anchor = None
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._span is not None:
            self._cancel_drag()
            event.accept()
            return
        if self._targets:
            self._with_pick(self._focus)
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if shift and self._extend(event.key()):
                event.accept()
                return
        if event.key() != Qt.Key.Key_Shift:
            self._anchor = None
        super().keyPressEvent(event)

    def _extend(self, key: int) -> bool:
        """Shift with Left, Right, Home or End: the range from where it began to the next field."""

        if key not in {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End}:
            return False
        current = self._targets[self._focus]
        along = [
            index
            for index, target in enumerate(self._targets)
            if target.row == current.row and target.column in self._ranged()
        ]
        if self._focus not in along:
            return True  # No year stands apart: no range begins there
        place = along.index(self._focus)
        if key == Qt.Key.Key_Home:
            place = 0
        elif key == Qt.Key.Key_End:
            place = len(along) - 1
        else:
            place = max(0, min(len(along) - 1, place + (-1 if key == Qt.Key.Key_Left else 1)))
        if self._anchor is None:
            self._anchor = current.column
        self._focus = along[place]
        self._choose(
            self.range_pick(current.row, self._anchor, self._targets[self._focus].column), False
        )
        self._show_focus_tip()
        self.update()
        return True

    def _show_focus_tip(self) -> None:
        if self._targets and self.isVisible():
            self.field_focused.emit(self._targets[self._focus].rect.center())
            announce(self, ". ".join(self._words(*self._focused_span())))
        super()._show_focus_tip()

    def _focused_span(self) -> tuple[int, int, int]:
        target = self._targets[self._focus]
        anchor = target.column if self._anchor is None else self._anchor
        return target.row, anchor, target.column

    # -- words ------------------------------------------------------------------------------------
    def _words(self, row: int, first: int, last: int) -> list[str]:
        """The family and years, then what it has there."""

        layout = self.layout_shown()
        if layout is None:
            return []
        low, high = (self._columns[index] for index in sorted((first, last)))
        if low == high:
            years = low.name
        elif low.early and high.last is not None:
            years = msg.GSTRIP_BEFORE(year=str(high.last + 1))
        else:
            years = msg.GTIME_SPAN(first=low.name, last=high.name)
        totals = layout.totals(row, low.first, high.last)
        return [f"{layout.rows[row].label} · {years}", *totals.lines()]

    @staticmethod
    def _tip(words: Sequence[str], actions: Sequence[str]) -> str:
        if not words:
            return ""
        lines = (html.escape(line) for line in (*words[1:], *actions))
        return "<br>".join((f"<b>{html.escape(words[0])}</b>", *lines))

    def tooltip_html(self, index: int) -> str:
        if self.layout_shown() is None or not 0 <= index < len(self._targets):
            return ""
        target = self._with_pick(index)
        span = (target.row, target.column, target.column)
        if index == self._focus and self._anchor is not None:
            span = self._focused_span()
        return self._tip(self._words(*span), self._actions_text(target.pick))

    def _actions_text(self, pick: Pick | None) -> list[str]:
        if pick is None:
            return []
        return [
            msg.GSTRIP_SELECT(),
            msg.GSTRIP_ADD(modifier=SELECT_MODIFIER),
        ]

    def _caption_tooltip(self, position: QPointF) -> str:
        if position.y() < self._head:
            return self.peak_text()
        row = int((position.y() - self._head) // self._row())
        if row < len(self.rows()):
            return self.rows()[row].label if position.x() < self._left else ""
        for column in self._columns:
            if column.left <= position.x() < column.right and (
                column.early or column.first is None
            ):
                return column.name
        return ""

    def drag_text(self) -> str:
        """What the years being dragged over hold, as the tooltip shows it."""

        return "" if self._span is None else self._tip(self._words(*self._span), ())

    def _show_range_tip(self, point: QPoint) -> None:
        QToolTip.showText(point, self.drag_text(), self)

    def peak_text(self) -> str:
        layout = self.layout_shown()
        peak = None if layout is None else layout.peaks[self._mode]
        if peak is None:
            return ""
        years = (
            msg.GTIME_SPAN(first=str(peak[0]), last=str(peak[1]))
            if peak[0] != peak[1]
            else str(peak[0])
        )
        caption = msg.GSTRIP_PEAK_PLAYS if self._mode == "played" else msg.GSTRIP_PEAK_TRACKS
        return caption(years=years)

    def describe(self) -> str:
        layout = self.layout_shown()
        if layout is None:
            return self.empty_text()
        if viewing_draft() and not layout.first_year:
            return (
                msg.GSTRIP_UNDATED_PLAYS()
                if self._mode == "played"
                else msg.GSTRIP_UNDATED_TRACKS()
            )
        describe = (
            msg.GSTRIP_DESCRIBE_PLAYS if self._mode == "played" else msg.GSTRIP_DESCRIBE_TRACKS
        )
        years = msg.GTIME_SPAN(first=str(layout.first_year), last=str(layout.last_year))
        if layout.before:
            years = msg.GSTRIP_EARLY_SPAN(years=years, year=str(layout.first_year))
        peak = self.peak_text()
        return f"{describe(years=years)} {peak + '. ' if peak else ''}{msg.GSTRIP_GUIDE()}"

    def _selected_labels(self) -> list[str]:
        found = []
        for key in sorted(self._selected):
            pick = Pick(key, "", 0)
            row, years = self._row_of(pick), picked_years(pick)
            if row is not None and years is not None:
                name = self.rows()[row].label
                if viewing_draft():
                    found.append(_selection_label(name, *years))
                else:
                    words = released_words(released_text(years[0], years[1]))
                    found.append(f"{name}, {words}")
        return found

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        layout = self.layout_shown()
        if layout is None:
            return []
        played = self._mode == "played"
        edges = layout.shades[self._mode]
        if not edges:
            words = [msg.GSTRIP_ANY_PLAYS() if played else msg.GSTRIP_ANY_TRACKS()]
        else:
            under = msg.GSTRIP_UNDER_PLAYS if played else msg.GSTRIP_UNDER_TRACKS
            between = msg.GSTRIP_RANGE_PLAYS if played else msg.GSTRIP_RANGE_TRACKS
            over = msg.GSTRIP_OVER_PLAYS if played else msg.GSTRIP_OVER_TRACKS
            words = [under(count=edges[0])]
            for low, high in pairwise(edges):
                span = display_number(low)
                if high - 1 > low:
                    span = msg.GTIME_SPAN(first=span, last=display_number(high - 1))
                words.append(between(span=span))
            words.append(over(count=edges[-1]))
        return [
            (text, shade, False)
            for text, shade in zip(words, self._shades(tokens_of(self), edges), strict=True)
        ]

    @staticmethod
    def _shades(tokens: Mapping[str, str], edges: Sequence[int]) -> list[QColor]:
        """One shade more than there are steps, the strongest always the last."""

        return [QColor(tokens[name]) for name in SHADES[len(SHADES) - len(edges) - 1 :]]

    # -- painting ---------------------------------------------------------------------------------
    def _amount(self, layout: ReleaseLayout, row: int, column: _Column) -> float:
        fields = layout.fields[row]
        if column.early:
            items = [item for year, item in fields.items() if year and year < layout.first_year]
        else:
            items = [fields[column.first]] if column.first in fields else []
        return sum(item.plays if self._mode == "played" else item.owned for item in items)

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure, layout = self._figure, self.layout_shown()
        if figure is None or layout is None or not self._columns:
            return
        edges = layout.shades[self._mode]
        shades = self._shades(tokens, edges)
        colours = self.colours(figure.families)
        height = self._row()
        small = self._small_font()
        metrics = QFontMetricsF(small)
        painter.setFont(small)
        groups = self._groups()
        for index, row in enumerate(layout.rows):
            top = self._head + index * height
            chip = QPainterPath()
            chip.addRoundedRect(QRectF(self._left - 20, top + height / 2 - 6, 13, 12), 2, 2)
            fill_patterned(
                painter,
                chip,
                colours.family(row.family),
                colours.pattern(row.family),
                theme_of(self),
            )
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(0, top, self._left - 26, height),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(row.label, Qt.TextElideMode.ElideRight, self._left - 26),
            )
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for left, right in groups:
                painter.fillRect(
                    QRectF(left, round(top) + 2, right - left, round(height) - 4),
                    QColor(tokens["sunk"]),
                )
            for place, column in enumerate(self._columns):
                if (index, place) not in self._places:
                    continue
                amount = self._amount(layout, index, column)
                if amount <= 0:
                    continue
                wide = column.right - column.left
                gap = 1 if wide >= 4 and not column.early and column.first is not None else 0
                painter.fillRect(
                    QRectF(column.left, round(top) + 2, wide - gap, round(height) - 4),
                    shades[sum(amount >= edge for edge in edges)],
                )
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_axis(painter, tokens, metrics)
        self._paint_peak(painter, tokens, metrics, layout)
        self._paint_ranges(painter, tokens)

    def _groups(self) -> list[tuple[float, float]]:
        """Where the fields that touch begin and end: Before, the years, No year."""

        apart = [c for c in self._columns if c.early or c.first is None]
        years = [c for c in self._columns if c not in apart]
        found = [(c.left, c.right) for c in apart]
        return [*found, (years[0].left, years[-1].right)] if years else found

    def _paint_axis(
        self, painter: QPainter, tokens: dict[str, str], metrics: QFontMetricsF
    ) -> None:
        top = self._head + len(self.rows()) * self._row() + 4
        painter.setPen(QColor(tokens["muted"]))
        taken: list[tuple[float, float]] = []
        years: list[tuple[int, float]] = []
        for column in self._columns:
            middle = (column.left + column.right) / 2
            if column.first is not None and not column.early:
                years.append((column.first, middle))
                continue
            for row, line in enumerate(column.name.rsplit(maxsplit=1)):
                word = metrics.elidedText(
                    line, Qt.TextElideMode.ElideRight, column.right - column.left - 2
                )
                wide = metrics.horizontalAdvance(word)
                painter.drawText(
                    QPointF(middle - wide / 2, top + metrics.ascent() + row * metrics.height()),
                    word,
                )
            taken.append((column.left, column.right))
        # The decades, then the first and last year where they leave room.
        named = [item for item in years if item[0] % 10 == 0]
        for year, x in (*named, *years[:1], *years[-1:]):
            wide = metrics.horizontalAdvance(str(year))
            left = min(max(x - wide / 2, 0.0), self.width() - wide)
            if any(left < right + 6 and left + wide > low - 6 for low, right in taken):
                continue
            taken.append((left, left + wide))
            painter.drawText(QPointF(left, top + metrics.ascent()), str(year))

    def _paint_peak(
        self,
        painter: QPainter,
        tokens: dict[str, str],
        metrics: QFontMetricsF,
        layout: ReleaseLayout,
    ) -> None:
        peak = layout.peaks[self._mode]
        inside = [c for c in self._columns if peak is not None and c.holds(*peak)]
        if not inside:
            return
        left, right = inside[0].left, inside[-1].right
        bar = QRectF(left, self._head - 7, max(4.0, right - left - 1), 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens["chart_seq_4"]))
        painter.drawRoundedRect(bar, 2, 2)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        wide = max(metrics.horizontalAdvance(line) for line in self._peak_lines)
        at = min(max(bar.center().x() - wide / 2, 0.0), self.width() - wide)
        painter.setPen(QColor(tokens["text"]))
        for index, line in enumerate(self._peak_lines):
            painter.drawText(QPointF(at, metrics.ascent() + index * metrics.height()), line)

    def _range_rect(self, row: int, first: int, last: int) -> QRectF:
        low, high = sorted((first, last))
        height = self._row()
        left, right = self._columns[low].left, self._columns[high].right
        return QRectF(left, self._head + row * height, right - left, height).adjusted(-1, 1, 0, -1)

    def _paint_ranges(self, painter: QPainter, tokens: dict[str, str]) -> None:
        """The selected years outlined, the field under the pointer, and a drag's years."""

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for key in self._selected:
            pick = Pick(key, "", 0)
            row, years = self._row_of(pick), picked_years(pick)
            if row is None or years is None:
                continue
            inside = [i for i, column in enumerate(self._columns) if column.holds(*years[:2])]
            if not inside:
                continue
            rect = self._range_rect(row, inside[0], inside[-1])
            for colour, inset in ((tokens["surface"], 1.5), (tokens["text"], -0.5)):
                painter.setPen(QPen(QColor(colour), 2))
                painter.drawRoundedRect(rect.adjusted(inset, inset, -inset, -inset), 3, 3)
        if self._hover is not None and self._hover < len(self._targets):
            painter.setPen(QPen(QColor(tokens["text2"]), 1))
            painter.drawRect(self._targets[self._hover].rect.adjusted(-0.5, 1.5, -0.5, -1.5))
        if self._span is not None:
            focus = QColor(tokens["focus"])
            rect = self._range_rect(*self._span)
            painter.fillRect(rect, faded(focus, 0.22))
            painter.setPen(QPen(focus, 2))
            painter.drawRoundedRect(rect, 3, 3)


__all__ = [
    "RELEASE_KINDS",
    "OwnedPlayedFigure",
    "OwnedPlayedRowView",
    "ReleaseLayout",
    "ReleaseStripChart",
    "ReleaseTotals",
    "StripMode",
    "amount_text",
    "axis_start",
    "peak_years",
    "picked_years",
    "release_pick",
    "shade_steps",
]
