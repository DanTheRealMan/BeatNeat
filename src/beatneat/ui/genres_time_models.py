"""What the "Genres over time" views draw, and the layouts worked out for them off the GUI thread.

The section's views (``ui/genres_time_charts.py``, ``ui/genres_band_evolution.py``) take these
frozen figures, never the database: a worker reads the data layer, turns its answer into a figure
(``ui/genres_time_source.py``) and works out the layout here (stack offsets, folds, the swarm,
the band's lanes), so the GUI thread only maps numbers to pixels and paints.

Nothing here imports Qt, so every function runs on a worker.

* :class:`GenreTimeline`: genres (families or subgenres) over ordered periods (release years or
  months added), one value per period in the chosen measure (tracks, albums or artists) and the
  track count behind it (the "Show N tracks" count), each cell with its Library drill-down.
* :func:`stack_layout`: the streamgraph's wiggle-minimising baseline (Byron and Wattenberg's
  weighted wiggle, the series in their fixed colour order so neighbours are the validated
  pairs), the 100 % stack and the plain stack.
* :func:`fold_series`: the largest genres kept, the rest folded into one **Other** series.
* :class:`EveryGenre` and :func:`swarm_layout`: every genre's count on a log scale, packed as a
  beeswarm, with the median and the ten largest.
* :class:`BandEvolution` and :func:`band_layout`: an artist's albums over the years and its songs
  in lanes (genre, Discogs style, mood, tempo band or key), with each album's mix for the
  ribbons between albums.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal

from beatneat.application.gui_yield import pause_for_gui
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg

type Drill = dict[str, Any]
type Measure = Literal["tracks", "albums", "artists"]
type Basis = Literal["release", "added"]
type Level = Literal["families", "subgenres"]
type StackMode = Literal["wiggle", "expand", "zero"]
type LaneDimension = Literal["genre", "style", "mood", "tempo", "key"]

MEASURES: Final[tuple[tuple[str, str], ...]] = (
    ("tracks", "Tracks"),
    ("albums", "Albums"),
    ("artists", "Artists"),
    ("plays", "Plays"),
)
BASES: Final[tuple[tuple[str, str], ...]] = (
    ("original", "Original release"),
    ("release", "Release year"),
    ("added", "Date added"),
    # 0.8.64: each play at the year it was played (Plex's play history).
    ("played", "Played in"),
)
LEVELS: Final[tuple[tuple[str, str], ...]] = (
    ("families", "Families"),
    ("subgenres", "Styles"),
)
LANE_DIMENSIONS: Final[tuple[tuple[str, str], ...]] = (
    ("genre", "Genre"),
    ("family", "Family"),
    ("style", "Style"),
    ("mood", "Mood"),
    ("tempo", "Tempo"),
    ("key", "Key"),
)
EN_DASH: Final = chr(0x2013)  # between the two years of a range, as in 1975-1979
OTHER_KEY: Final = "\x00other"
OTHER_LABEL: Final = "Other"
OTHER_TOO_LONG: Final = msg.GTIME_OTHER_LONG.text
UNKNOWN_LANE: Final = "Not known"
# The families with a colour of their own (``ui/genre_palette.FAMILY_SLOTS``); the rest are grey.
COLOURED_FAMILIES: Final = 10
# Series a time chart shows before it folds the rest into Other.
FAMILY_SERIES: Final = 10
SUBGENRE_SERIES: Final = 12
# Tempo bands (beats per minute) for the band view's lanes, slowest first.
TEMPO_BANDS: Final[tuple[tuple[float, float, str], ...]] = (
    (0.0, 80.0, "Under 80 BPM"),
    (80.0, 100.0, "80-99 BPM"),
    (100.0, 120.0, "100-119 BPM"),
    (120.0, 140.0, "120-139 BPM"),
    (140.0, 1000.0, "140 BPM and over"),
)
# The circle of fifths as the Camelot wheel numbers it: lane n holds its minor (A) and its
# relative major (B) key, so neighbouring lanes mix well.
CAMELOT: Final[tuple[tuple[str, str], ...]] = (
    ("G# minor", "B major"),
    ("D# minor", "F# major"),
    ("A# minor", "C# major"),
    ("F minor", "G# major"),
    ("C minor", "D# major"),
    ("G minor", "A# major"),
    ("D minor", "F major"),
    ("A minor", "C major"),
    ("E minor", "G major"),
    ("B minor", "D major"),
    ("F# minor", "A major"),
    ("C# minor", "E major"),
)
_ENHARMONIC: Final[dict[str, str]] = {
    "ab": "g#",
    "bb": "a#",
    "db": "c#",
    "eb": "d#",
    "gb": "f#",
}


def short_name(name: str) -> str:
    """A genre's name for a label. What it opens always goes by its whole name."""

    return name if len(name) <= 60 else f"{name[:59].rstrip()}…"


def program_names(labels: Sequence[str]) -> str:
    """A list of the programs whose plays were unreadable."""
    if not viewing_draft():
        return " and ".join(f"{label}'s" for label in labels)
    if len(labels) < 2:
        return ", ".join(labels)
    return msg.GTIME_AND(first=", ".join(labels[:-1]), second=labels[-1])


def measure_nouns(measure: str) -> tuple[str, str]:
    """``("track", "tracks")`` for a measure."""

    return {
        "albums": ("album", "albums"),
        "artists": ("artist", "artists"),
        "plays": ("play", "plays"),
    }.get(measure, ("track", "tracks"))


def counted_text(value: float, measure: str) -> str:
    if viewing_draft():
        whole, fraction = {
            "albums": (msg.GTIME_N_ALBUMS, msg.GTIME_FRACTION_ALBUMS),
            "artists": (msg.GTIME_N_ARTISTS, msg.GTIME_FRACTION_ARTISTS),
            "plays": (msg.GTIME_N_PLAYS, msg.GTIME_FRACTION_PLAYS),
        }.get(measure, (msg.GTIME_N_TRACKS, msg.GTIME_FRACTION_TRACKS))
        if value >= 0 and float(value) == int(value):
            return whole(n=int(value))
        return fraction(amount=display_number(value, decimals=1))
    one, many = measure_nouns(measure)
    number = f"{value:,.0f}" if float(value) == int(value) else f"{value:,.1f}"
    return f"{number} {one if value == 1 else many}"


def displayed_percent(fraction: float) -> float:
    """Percentage shown on the chart and used for differences between its labels."""

    return round(fraction * 100, 1)


def share_text(fraction: float | None) -> str:
    if fraction is None:
        return ""
    percent = displayed_percent(fraction)
    if viewing_draft():
        return display_number(percent, decimals=0 if percent == int(percent) else 1) + "%"
    return f"{percent:.0f}%" if percent == int(percent) else f"{percent:.1f}%"


# ---- the over-time figures -------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenrePeriod:
    """One column of a time chart: a year (``1994``) or a month added (``2026-03``)."""

    key: str
    label: str
    # The sort key and the coarser group (a year's decade, a month's year) for the decade grid.
    order: int
    group: str = ""
    # 0.8.64: a decade only partly inside the year range says which of its years it counts
    # (its label names them; ``note`` says so in words for a tooltip).
    note: str = ""

    @property
    def display_label(self) -> str:
        """A decade's full name for display. Keys and drills keep the original label."""
        if self.order and self.label == f"{self.order}s" and viewing_draft():
            return msg.GTIME_DECADE(year=str(self.order))
        return self.label

    def years(self, grain: str = "year") -> tuple[int, int] | None:
        """The first and last year this column covers (None: not a year, decade or month)."""

        if not self.order:
            return None
        if self.order > 9999:  # a month added (``2026-03`` orders as 202603)
            return self.order // 100, self.order // 100
        if grain == "decade":
            return self.order, self.order + 9
        return self.order, self.order


@dataclass(frozen=True, slots=True)
class YearCounts:
    """0.8.64: the tracks per year by one year basis (the year range's overview strip), the
    tracks without a year by it, and what of the Analytics filter limits the years."""

    basis: str
    years: tuple[tuple[int, int], ...] = ()
    unknown: int = 0
    filter_note: str = ""
    # 0.8.64 (review T1016g): the years played could not be read (never kept or drawn);
    # review T1016h: whose plays (each program's name).
    unreadable: bool = False
    unreadable_sources: tuple[str, ...] = ()

    @property
    def first(self) -> int | None:
        return self.years[0][0] if self.years else None

    @property
    def last(self) -> int | None:
        return self.years[-1][0] if self.years else None

    def tracks_in(self, first: int, last: int) -> int:
        return sum(tracks for year, tracks in self.years if first <= year <= last)


def filter_note(year_from: int | None, year_to: int | None) -> str:
    """The Analytics filter's release years in words, when it limits them (the year range's
    note): "The Analytics filter keeps release years 1980 to 1999."."""

    if year_from is None and year_to is None:
        return ""
    if year_from is not None and year_to is not None:
        years = (
            msg.GTIME_SPAN(first=str(year_from), last=str(year_to))
            if year_from != year_to
            else f"{year_from}"
        )
    elif year_from is not None:
        years = msg.GTIME_LATER(year=str(year_from))
    else:
        years = msg.GTIME_EARLIER(year=str(year_to))
    return msg.GTIME_FILTER(years=years)


def period_label(decade: int, first: int, last: int) -> tuple[str, str]:
    """A decade's label and note in a year range ``first``-``last``: ``1970s`` when the range
    holds all of it, else the years it holds (``1975-1979``) and a sentence saying so."""

    low, high = max(decade, first), min(decade + 9, last)
    if (low, high) == (decade, decade + 9):
        return f"{decade}s", ""
    words = f"{low}" if low == high else f"{low}{EN_DASH}{high}"
    years = f"{low}" if low == high else msg.GTIME_SPAN(first=str(low), last=str(high))
    return words, msg.GTIME_PARTIAL(years=years, decade=str(decade))


@dataclass(frozen=True, slots=True)
class GenreSeries:
    """One genre over the periods: the measure, the tracks behind it and each cell's drill."""

    key: str
    label: str
    family: str
    values: tuple[float, ...]
    tracks: tuple[int, ...]
    drills: tuple[Drill | None, ...] = ()
    drill: Drill | None = None
    depth: int = 0
    other: bool = False
    # A folded series' members (label, total) for its tooltip, largest first.
    members: tuple[tuple[str, float], ...] = ()
    # The data layer's mark of each cell and of the whole series (``domain/genre_marks``;
    # opaque here): what ``reads.selection`` counts and opens exactly.
    marks: tuple[object | None, ...] = ()
    mark: object | None = None
    # Each period's plays per program (Count = Plays): ((program, plays), ...).
    by_source: tuple[tuple[tuple[str, float], ...], ...] = ()
    # 0.8.64, Played in: the series' tracks, each once (a track played in several years is in
    # several periods' tracks); None: the periods' tracks add up.
    distinct_tracks: int | None = None

    def source_plays(self, period: int) -> tuple[tuple[str, float], ...]:
        return self.by_source[period] if 0 <= period < len(self.by_source) else ()

    @property
    def total(self) -> float:
        return float(sum(self.values))

    @property
    def total_tracks(self) -> int:
        if self.distinct_tracks is not None:
            return int(self.distinct_tracks)
        return int(sum(self.tracks))

    def cell_drill(self, period: int) -> Drill | None:
        return self.drills[period] if 0 <= period < len(self.drills) else None

    def cell_mark(self, period: int) -> object | None:
        return self.marks[period] if 0 <= period < len(self.marks) else None


@dataclass(frozen=True, slots=True)
class GenreTimeline:
    """Genres over periods in one measure, the series in their stacking (colour) order."""

    measure: str
    basis: str
    level: str
    periods: tuple[GenrePeriod, ...]
    series: tuple[GenreSeries, ...]
    # Every genre's value per period (the share's whole; at least the series' sum).
    totals: tuple[float, ...]
    # The whole library's families, largest first: the colour slots (``ui/genre_palette``).
    families: tuple[str, ...] = ()
    family_labels: Mapping[str, str] = field(default_factory=dict)
    note: str = ""
    # Tracks of an unknown year (reported under the chart, not drawn).
    unknown_tracks: int = 0
    # ``year`` or ``decade``: what a period is (a cell's key names it).
    grain: str = "year"
    # 0.8.64 (review T1016g): its plays (or their dates) could not be read: it draws nothing,
    # its note says so, and it is never kept. Review T1016h: whose (each program's name).
    unreadable: bool = False
    unreadable_sources: tuple[str, ...] = ()

    @property
    def display_note(self) -> str:
        """A folded series can inherit the same warning. Deduplicate in source words."""
        return (
            self.note.replace(OTHER_TOO_LONG, msg.GTIME_OTHER_LONG())
            if viewing_draft()
            else self.note
        )

    @property
    def empty(self) -> bool:
        return not self.periods or not any(value for item in self.series for value in item.values)

    def family_label(self, family: str) -> str:
        return self.family_labels.get(family, family)

    def share(self, value: float, period: int) -> float | None:
        if not 0 <= period < len(self.totals):
            return None
        whole = self.totals[period]
        return value / whole if whole else None


def fold_series(timeline: GenreTimeline, keep: int, *, chosen: Sequence[str] = ()) -> GenreTimeline:
    """Keep the ``keep`` largest series (or exactly ``chosen``, when given) in their order and
    fold the rest into one **Other** series (which keeps any Other the figure already had).

    Only the genres of the coloured families are kept (the whole library's first
    ``COLOURED_FAMILIES``, ``ui/genre_palette``): a genre of a later family would wear the grey
    of Other and could not be told from it, so it joins Other.

    Summing is right for tracks and albums (each counted under one period); an artist active in
    two folded genres is counted in each (the data layer folds artists itself when it can)."""

    if not timeline.series:
        return timeline
    coloured = set(timeline.families[:COLOURED_FAMILIES]) if timeline.families else None
    named = [
        item
        for item in timeline.series
        if not item.other and (coloured is None or item.family in coloured)
    ]
    if chosen:
        wanted = set(chosen)
        kept_keys = {item.key for item in named if item.key in wanted}
    else:
        ranked = sorted(named, key=lambda item: item.total, reverse=True)
        kept_keys = {item.key for item in ranked[:keep]}
    kept = [item for item in named if item.key in kept_keys]
    folded = [item for item in timeline.series if item.key not in kept_keys]
    if not folded:
        return timeline
    if len(folded) == 1 and folded[0].other:
        # Only the data layer's own Other: kept with its marks (they open exactly its genres).
        only = folded[0]
        return replace(timeline, series=(*kept, replace(only, key=OTHER_KEY, label=OTHER_LABEL)))
    periods = len(timeline.periods)
    values = [0.0] * periods
    tracks = [0] * periods
    members: list[tuple[str, float]] = []
    for item in folded:
        for index in range(periods):
            values[index] += item.values[index] if index < len(item.values) else 0.0
            tracks[index] += item.tracks[index] if index < len(item.tracks) else 0
        members.extend(item.members if item.other else ((item.label, item.total),))
    members.sort(key=lambda pair: pair[1], reverse=True)
    other = GenreSeries(
        OTHER_KEY,
        OTHER_LABEL,
        OTHER_KEY,
        tuple(values),
        tuple(tracks),
        drills=(None,) * periods,
        other=True,
        members=tuple(members),
        marks=rest_marks(timeline, [item.key for item in kept]),
    )
    note = timeline.note
    if (
        timeline.level == "subgenres"
        and any(item.marks for item in timeline.series)
        and any(n and other.cell_mark(i) is None for i, n in enumerate(tracks))
        and OTHER_TOO_LONG not in note
    ):
        note = f"{note} {OTHER_TOO_LONG}".strip()
    return replace(timeline, series=(*kept, other), note=note)


def rest_marks(timeline: GenreTimeline, kept: Sequence[str]) -> tuple[object | None, ...]:
    """Each period's mark of everything but ``kept`` (a folded Other of the views' own): the
    data layer's ``rest`` mark leaving out the kept keys, made from a cell mark of that period
    (its date basis, grain and rules). None where no series has a data-layer mark."""

    from beatneat.domain.genre_marks import GenreMark, figure_mark

    found: list[object | None] = []
    for index in range(len(timeline.periods)):
        template = next(
            (
                mark
                for item in timeline.series
                for mark in (item.cell_mark(index),)
                if isinstance(mark, GenreMark) and mark.kind in {"cell", "rest"}
            ),
            None,
        )
        if template is None:
            found.append(None)
            continue
        if template.kind == "rest":
            grouping, family = template.grouping, template.family
        elif template.genre is None:
            grouping, family = "family", None
        else:
            grouping, family = "genre", None
        try:
            found.append(
                figure_mark(
                    "rest",
                    grouping=grouping,
                    family=family,
                    keys=tuple(kept),
                    grain=template.grain,
                    period=template.period,
                    basis=template.basis,
                    counting=template.counting,
                    other=template.other,
                    counted=template.counted,
                    # 0.8.64: the folded genres of that period, within the same year range.
                    year_from=template.year_from,
                    year_to=template.year_to,
                )
            )
        except ValueError:
            found.append(None)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class StackLayout:
    """Each series' lower and upper edge per period, in value units (``expand``: shares)."""

    mode: str
    lower: tuple[tuple[float, ...], ...]
    upper: tuple[tuple[float, ...], ...]
    low: float
    high: float
    # Per series, the periods where it is thickest (the best places for its label), best first.
    anchors: tuple[tuple[int, ...], ...]


def stack_layout(timeline: GenreTimeline, mode: StackMode) -> StackLayout:
    """Stack the series in their given order.

    ``wiggle``: a streamgraph whose baseline minimises the weighted slope of every layer (each
    layer's wiggle weighted by its thickness), then centred; ``expand``: each period's shares of
    its series' sum, 0 to 1; ``zero``: stacked from 0."""

    series = timeline.series
    periods = len(timeline.periods)
    count = len(series)
    values = [
        [max(0.0, float(item.values[j])) if j < len(item.values) else 0.0 for j in range(periods)]
        for item in series
    ]
    sums = [sum(values[i][j] for i in range(count)) for j in range(periods)]
    if mode == "expand":
        values = [
            [values[i][j] / sums[j] if sums[j] else 0.0 for j in range(periods)]
            for i in range(count)
        ]
        sums = [1.0 if sums[j] else 0.0 for j in range(periods)]
    baseline = [0.0] * periods
    if mode == "wiggle" and periods > 1 and count:
        level = 0.0
        for j in range(1, periods):
            weight = 0.0
            slope = 0.0
            below = 0.0
            for i in range(count):
                now, before = values[i][j], values[i][j - 1]
                change = now - before
                slope += (below + change / 2) * now
                below += change
                weight += now
            if weight:
                level -= slope / weight
            baseline[j] = level
        # Centre the stream on the middle of its extent.
        middles = [baseline[j] + sums[j] / 2 for j in range(periods)]
        shift = statistics.fmean(middles) if middles else 0.0
        baseline = [value - shift for value in baseline]
    lower: list[tuple[float, ...]] = []
    upper: list[tuple[float, ...]] = []
    running = list(baseline)
    for i in range(count):
        low_edge = tuple(running)
        running = [running[j] + values[i][j] for j in range(periods)]
        lower.append(low_edge)
        upper.append(tuple(running))
    low = min((min(edge) for edge in lower), default=0.0) if lower else 0.0
    high = max((max(edge) for edge in upper), default=1.0) if upper else 1.0
    if high <= low:
        high = low + 1.0
    anchors = tuple(_anchors(values[i]) for i in range(count))
    return StackLayout(mode, tuple(lower), tuple(upper), low, high, anchors)


def _anchors(row: Sequence[float]) -> tuple[int, ...]:
    def weight(index: int) -> float:
        return _smoothed(row, index)

    return tuple(sorted((j for j in range(len(row)) if row[j] > 0), key=weight, reverse=True)[:6])


def _smoothed(row: Sequence[float], index: int) -> float:
    # A label sits where the stream is thick for a while, not on a one-year spike.
    window = row[max(0, index - 2) : index + 3]
    return sum(window) / max(1, len(window)) + row[index] * 0.25


# ---- every genre ----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenreCount:
    key: str
    label: str
    family: str
    depth: int
    value: float
    tracks: int
    drill: Drill | None = None
    mark: object | None = None


@dataclass(frozen=True, slots=True)
class EveryGenre:
    """Every genre's count in one measure (the beeswarm overview)."""

    measure: str
    genres: tuple[GenreCount, ...]
    families: tuple[str, ...] = ()
    family_labels: Mapping[str, str] = field(default_factory=dict)
    note: str = ""

    @property
    def empty(self) -> bool:
        return not any(item.value > 0 for item in self.genres)

    def median(self) -> float:
        values = [item.value for item in self.genres if item.value > 0]
        return float(statistics.median(values)) if values else 0.0

    def largest(self, count: int = 10) -> tuple[GenreCount, ...]:
        return tuple(sorted(self.genres, key=lambda item: item.value, reverse=True)[:count])


@dataclass(frozen=True, slots=True)
class SwarmLayout:
    """Each genre's dot: x in 0..1 along the log axis, y in dot diameters from the centre line."""

    xs: tuple[float, ...]
    ys: tuple[float, ...]
    low: float
    high: float
    # The dot diameter, as a share of the axis width, the swarm was packed for.
    diameter: float
    rows: float


def log_position(value: float, low: float, high: float) -> float:
    """``value`` on a log axis from ``low`` to ``high`` (powers of ten), 0..1."""

    if value <= 0:
        return 0.0
    span = math.log10(high) - math.log10(low)
    return min(1.0, max(0.0, (math.log10(value) - math.log10(low)) / span)) if span else 0.0


def log_bounds(values: Iterable[float]) -> tuple[float, float]:
    positive = [value for value in values if value > 0]
    if not positive:
        return 1.0, 10.0
    low = 10 ** math.floor(math.log10(min(positive)))
    high = 10 ** math.ceil(math.log10(max(positive)))
    if high <= low:
        high = low * 10
    return float(low), float(high)


def swarm_layout(figure: EveryGenre, diameter: float) -> SwarmLayout:
    """Pack every genre's dot along the log axis without overlaps (a greedy beeswarm: dots in
    order of x, each placed at the free offset nearest the centre line). ``diameter`` is the dot's
    diameter as a share of the axis width; y comes back in diameters."""

    low, high = log_bounds(item.value for item in figure.genres)
    xs = [log_position(item.value, low, high) for item in figure.genres]
    order = sorted(range(len(xs)), key=lambda index: (xs[index], -figure.genres[index].value))
    ys = [0.0] * len(xs)
    placed: list[tuple[float, float]] = []  # (x, y) in diameters
    start = 0
    width = max(diameter, 1e-6)
    for count, index in enumerate(order):
        if count % 256 == 0:
            # A long tail of genres: give way to a busy GUI thread now and then.
            pause_for_gui()
        x = xs[index] / width
        while start < len(placed) and placed[start][0] < x - 1.0:
            start += 1
        near = placed[start:]
        y = 0.0
        if near:
            blocked: list[tuple[float, float]] = []
            for px, py in near:
                dx = x - px
                if abs(dx) < 1.0:
                    reach = math.sqrt(max(0.0, 1.0 - dx * dx))
                    blocked.append((py - reach, py + reach))
            if blocked:
                y = _free_offset(blocked)
        ys[index] = y
        placed.append((x, y))
    rows = max((abs(value) for value in ys), default=0.0) * 2 + 1
    return SwarmLayout(tuple(xs), tuple(ys), low, high, diameter, rows)


def _free_offset(blocked: list[tuple[float, float]]) -> float:
    """The offset nearest 0 outside every (low, high) interval."""

    candidates = [0.0]
    for low, high in blocked:
        candidates.extend((low - 1e-6, high + 1e-6))
    candidates.sort(key=abs)
    for candidate in candidates:
        if all(not (low < candidate < high) for low, high in blocked):
            return candidate
    return max(high for _low, high in blocked) + 1e-6


# ---- band evolution -------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ArtistChoice:
    key: str
    name: str
    tracks: int = 0


@dataclass(frozen=True, slots=True)
class BandAlbum:
    key: str
    title: str
    year: int | None
    tracks: int
    cover_record_id: int | None = None
    drill: Drill | None = None
    mark: object | None = None
    # The album's genre mix from the data layer (key, label, tracks), largest first; empty:
    # worked out from its songs.
    genre_mix: tuple[tuple[str, str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class BandSong:
    track_id: int
    title: str
    album_key: str
    year: int | None
    genre: str = ""
    family: str = ""
    style: str = ""
    mood: str = ""
    bpm: float | None = None
    key: str = ""
    drill: Drill | None = None
    # The song's lane under the figure's grouping, as the data layer grouped it ("" : work it
    # out from the fields above).
    group: str = ""
    # Every genre of the song (``genre`` is the first), for the ribbons' segments.
    genres: tuple[str, ...] = ()

    def has_genre(self, value: str) -> bool:
        wanted = value.casefold()
        return any(item.casefold() == wanted for item in (self.genres or (self.genre,)))


@dataclass(frozen=True, slots=True)
class BandLaneInfo:
    """A lane the data layer gave: its value, words and the mark of its tracks."""

    value: str
    label: str
    mark: object | None = None


@dataclass(frozen=True, slots=True)
class BandEvolution:
    """One artist's albums and songs (the band view)."""

    artist: ArtistChoice
    albums: tuple[BandAlbum, ...]
    songs: tuple[BandSong, ...]
    families: tuple[str, ...] = ()
    family_labels: Mapping[str, str] = field(default_factory=dict)
    # Each genre's family (for the genre and style lanes' colours), by the genre's casefold.
    genre_families: Mapping[str, str] = field(default_factory=dict)
    note: str = ""
    # The grouping the songs' ``group`` follows, and the data layer's lanes in its order.
    grouping: str = ""
    lanes: tuple[BandLaneInfo, ...] = ()
    # The mark of a lane on one album: ``lane_mark(album key, grouping, value)`` (the data
    # layer's adapter builds it); None without one.
    lane_marks: Mapping[tuple[str, str], object] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.songs and not self.albums


def tempo_band(bpm: float | None) -> str:
    if bpm is None or bpm <= 0:
        return UNKNOWN_LANE
    return next(label for low, high, label in TEMPO_BANDS if low <= bpm < high)


def camelot_lane(key: str) -> tuple[str, bool] | None:
    """The Camelot lane (``"8"``) of a key (``"A minor"``, ``"Am"``, ``"C"``) and whether it is
    major; None for an unknown key."""

    text = key.strip().casefold().replace("♯", "#").replace("♭", "b")
    if not text:
        return None
    minor = text.endswith(("minor", "min", "m")) and not text.endswith(("major", "maj"))
    note = text.split()[0] if " " in text else text.rstrip("m")
    note = note.removesuffix("min").removesuffix("maj")
    note = _ENHARMONIC.get(note, note)
    for index, (minor_key, major_key) in enumerate(CAMELOT):
        wanted = minor_key if minor else major_key
        if wanted.split()[0].casefold() == note:
            return str(index + 1), not minor
    return None


def lane_value(song: BandSong, dimension: str, grouping: str = "") -> str:
    """The lane a song sits in for one grouping (its ``group`` when the figure was grouped that
    way)."""

    if song.group and dimension == grouping:
        return song.group
    if dimension == "family":
        return song.family or UNKNOWN_LANE
    if dimension == "style":
        return song.style or UNKNOWN_LANE
    if dimension == "mood":
        return song.mood or UNKNOWN_LANE
    if dimension == "tempo":
        return tempo_band(song.bpm)
    if dimension == "key":
        lane = camelot_lane(song.key)
        return UNKNOWN_LANE if lane is None else lane[0]
    return song.genre or UNKNOWN_LANE


def lane_label(value: str, dimension: str) -> str:
    if dimension == "key" and value.isdigit():
        minor, major = CAMELOT[int(value) - 1]
        return f"{value} · {minor} / {major}"
    return value


@dataclass(frozen=True, slots=True)
class BandLane:
    value: str
    label: str
    # The family colouring the lane's label swatch (genre and style lanes), else "".
    family: str
    songs: tuple[int, ...]  # indexes into BandEvolution.songs
    # Each song's place in its year's block (column, row offsets in dot diameters from the
    # block's middle): the songs of one lane and year sit in a small square block.
    offsets: tuple[tuple[float, float], ...]
    rows: int


@dataclass(frozen=True, slots=True)
class MixLane:
    """One genre of the ribbons (the albums' genre mix), in the ribbons' order."""

    value: str
    label: str
    family: str
    other: bool = False


@dataclass(frozen=True, slots=True)
class AlbumMix:
    """One album's songs per ribbon genre (the ribbon's segments), in ``BandLayout.mix_lanes``
    order."""

    album: str
    counts: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class BandLayout:
    dimension: str
    lanes: tuple[BandLane, ...]
    mix_lanes: tuple[MixLane, ...]
    mixes: tuple[AlbumMix, ...]
    first_year: int
    last_year: int
    # Each album's songs (indexes into BandEvolution.songs), by album key.
    album_songs: Mapping[str, tuple[int, ...]] = field(default_factory=dict)


MAX_LANES: Final = 10
MAX_MIX: Final = 8


def _lane_order(
    values: Sequence[str], dimension: str, limit: int, given: Sequence[str] = ()
) -> tuple[list[str], set[str]]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    if given:
        # The data layer's lanes, in its order (then any value it did not name).
        order = [value for value in given if value in counts and value != UNKNOWN_LANE]
        order += sorted(
            (v for v in counts if v not in order and v != UNKNOWN_LANE), key=lambda v: -counts[v]
        )
    elif dimension == "tempo":
        order = [label for _low, _high, label in TEMPO_BANDS if label in counts]
    elif dimension == "key":
        order = sorted((value for value in counts if value.isdigit()), key=int)
    else:
        order = sorted(
            (value for value in counts if value != UNKNOWN_LANE),
            key=lambda value: (-counts[value], value.casefold()),
        )
    folded: set[str] = set()
    if len(order) > limit and dimension not in {"tempo", "key"}:
        folded = set(order[limit - 1 :])
        order = [*order[: limit - 1], OTHER_LABEL]
    if UNKNOWN_LANE in counts:
        order.append(UNKNOWN_LANE)
    return order, folded


def band_layout(
    band: BandEvolution,
    dimension: str,
    *,
    years: tuple[int, int] | None = None,
    max_lanes: int = MAX_LANES,
) -> BandLayout:
    """The band view's lanes for ``dimension`` (largest first, the rest in one Other lane;
    tempo and key lanes in their own order) with each song's place, and each album's genre mix
    for the ribbons (always by genre: the ribbons show how the genre changes album to album)."""

    values = [lane_value(song, dimension, band.grouping) for song in band.songs]
    given = [lane.value for lane in band.lanes] if band.grouping == dimension else []
    labels = {lane.value: lane.label for lane in band.lanes} if given else {}
    order, folded = _lane_order(values, dimension, max_lanes, given)
    members: dict[str, list[int]] = {value: [] for value in order}
    for index, value in enumerate(values):
        members.setdefault(OTHER_LABEL if value in folded else value, []).append(index)
    lanes: list[BandLane] = []
    for value in order:
        indexes = members.get(value, [])
        offsets, rows = _lane_offsets(band.songs, indexes)
        family = ""
        if dimension == "family" and value not in {OTHER_LABEL, UNKNOWN_LANE}:
            family = value
        elif dimension in {"genre", "style"} and value not in {OTHER_LABEL, UNKNOWN_LANE}:
            family = _family_of(band, indexes)
        label = labels.get(value) or lane_label(value, dimension)
        lanes.append(BandLane(value, label, family, tuple(indexes), offsets, rows))
    if any(album.genre_mix for album in band.albums):
        mix_lanes, mixes = _given_mixes(band)
    else:
        mix_lanes, mixes = _song_mixes(band)
    known = [item.year for item in band.albums if item.year] + [
        song.year for song in band.songs if song.year
    ]
    first, last = years or ((min(known), max(known)) if known else (2000, 2001))
    if last <= first:
        last = first + 1
    album_songs: dict[str, list[int]] = {}
    for index, song in enumerate(band.songs):
        album_songs.setdefault(song.album_key, []).append(index)
    return BandLayout(
        dimension,
        tuple(lanes),
        mix_lanes,
        tuple(mixes),
        first,
        last,
        {key: tuple(found) for key, found in album_songs.items()},
    )


def _song_mixes(band: BandEvolution) -> tuple[tuple[MixLane, ...], list[AlbumMix]]:
    """The ribbons' genres and each album's counts, from the songs' first genres."""

    genres = [lane_value(song, "genre") for song in band.songs]
    mix_order, mix_folded = _lane_order(genres, "genre", MAX_MIX)
    mix_members: dict[str, list[int]] = {value: [] for value in mix_order}
    for index, value in enumerate(genres):
        mix_members[OTHER_LABEL if value in mix_folded else value].append(index)
    mix_lanes = tuple(
        MixLane(
            value,
            value,
            "" if value in {OTHER_LABEL, UNKNOWN_LANE} else _family_of(band, mix_members[value]),
            other=value in {OTHER_LABEL, UNKNOWN_LANE},
        )
        for value in mix_order
    )
    position = {value: index for index, value in enumerate(mix_order)}
    by_album: dict[str, list[int]] = {}
    for index, song in enumerate(band.songs):
        by_album.setdefault(song.album_key, []).append(index)
    mixes: list[AlbumMix] = []
    for album in band.albums:
        row = [0] * len(mix_order)
        for index in by_album.get(album.key, []):
            value = genres[index]
            row[position[OTHER_LABEL if value in mix_folded else value]] += 1
        mixes.append(AlbumMix(album.key, tuple(row)))
    return mix_lanes, mixes


def _given_mixes(band: BandEvolution) -> tuple[tuple[MixLane, ...], list[AlbumMix]]:
    """The ribbons' genres and each album's tracks per genre, from the data layer's mixes (the
    largest ``MAX_MIX - 1`` genres across the albums, the rest in Other)."""

    totals: dict[str, int] = {}
    labels: dict[str, str] = {}
    for album in band.albums:
        for key, label, tracks in album.genre_mix:
            totals[key] = totals.get(key, 0) + tracks
            labels.setdefault(key, label)
    ranked = sorted(totals, key=lambda key: (-totals[key], labels[key].casefold()))
    kept = ranked if len(ranked) <= MAX_MIX else ranked[: MAX_MIX - 1]
    folded = len(kept) < len(ranked)
    mix_lanes = [
        MixLane(
            key,
            labels[key],
            band.genre_families.get(key.casefold(), "")
            or band.genre_families.get(labels[key].casefold(), ""),
        )
        for key in kept
    ]
    if folded:
        mix_lanes.append(MixLane(OTHER_LABEL, OTHER_LABEL, "", other=True))
    position = {key: index for index, key in enumerate(kept)}
    mixes: list[AlbumMix] = []
    for album in band.albums:
        row = [0] * len(mix_lanes)
        for key, _label, tracks in album.genre_mix:
            row[position.get(key, len(mix_lanes) - 1)] += tracks
        mixes.append(AlbumMix(album.key, tuple(row)))
    return tuple(mix_lanes), mixes


def _family_of(band: BandEvolution, indexes: Sequence[int]) -> str:
    for index in indexes:
        song = band.songs[index]
        family = song.family or band.genre_families.get(song.genre.casefold(), "")
        if family:
            return family
    return ""


def _lane_offsets(
    songs: Sequence[BandSong], indexes: Sequence[int]
) -> tuple[tuple[tuple[float, float], ...], int]:
    # The songs of one year form a square block around the year's x and the lane's middle.
    groups: dict[int, list[int]] = {}
    for position, index in enumerate(indexes):
        groups.setdefault(songs[index].year or 0, []).append(position)
    offsets: list[tuple[float, float]] = [(0.0, 0.0)] * len(indexes)
    rows = 1
    for members in groups.values():
        count = len(members)
        columns = max(1, math.ceil(math.sqrt(count)))
        block_rows = math.ceil(count / columns)
        rows = max(rows, block_rows)
        for nth, position in enumerate(members):
            column, row = nth % columns, nth // columns
            offsets[position] = (column - (columns - 1) / 2, row - (block_rows - 1) / 2)
    return tuple(offsets), rows


# ---- names to families (the family map) -------------------------------------------------------
# How the family map placed a genre name, strongest first (the board's bars, an ordinal ramp).
PLACEMENTS: Final[tuple[tuple[str, str], ...]] = (
    ("exact", "Exact match in the family map"),
    ("folded", "Spelling folded (“Hip-Hop”, “hip hop”)"),
    ("word", "Placed by a word in the name"),
    ("none", "Not in the family map yet"),
)
PLACEMENT_OF_SOURCE: Final[dict[str, str]] = {
    "vocabulary": "exact",
    "musicbrainz": "exact",
    "discogs": "exact",
    "alias": "folded",
    "keyword": "word",
    "descriptor": "word",
    "none": "none",
}


@dataclass(frozen=True, slots=True)
class NameFamily:
    """Where the placed names go: one family's genres (styles), spellings (names) and tracks."""

    family: str
    label: str
    styles: int
    names: int
    tracks: int
    mark: object | None = None
    drill: Drill | None = None


@dataclass(frozen=True, slots=True)
class LooseName:
    """A spelling in the tags the family map does not place yet (it counts in Other)."""

    text: str
    tracks: int
    counts_in: str
    mark: object | None = None
    drill: Drill | None = None
    # The full spelling distinguishes two equally shortened labels.
    key: str = ""


@dataclass(frozen=True, slots=True)
class NamesFigure:
    """How the Library's genre names become families: names and tracks per placement
    (``PLACEMENTS`` order), each family's styles and names, and the largest names not placed."""

    names: tuple[int, ...]
    tracks: tuple[int, ...]
    families: tuple[NameFamily, ...]
    loose: tuple[LooseName, ...]
    family_order: tuple[str, ...] = ()
    note: str = ""

    @property
    def empty(self) -> bool:
        return not sum(self.names)

    @property
    def total_names(self) -> int:
        return sum(self.names)

    @property
    def total_tracks(self) -> int:
        return sum(self.tracks)


__all__ = [
    "BASES",
    "CAMELOT",
    "COLOURED_FAMILIES",
    "EN_DASH",
    "FAMILY_SERIES",
    "LANE_DIMENSIONS",
    "LEVELS",
    "MAX_LANES",
    "MAX_MIX",
    "MEASURES",
    "OTHER_KEY",
    "OTHER_LABEL",
    "PLACEMENTS",
    "PLACEMENT_OF_SOURCE",
    "SUBGENRE_SERIES",
    "TEMPO_BANDS",
    "UNKNOWN_LANE",
    "AlbumMix",
    "ArtistChoice",
    "BandAlbum",
    "BandEvolution",
    "BandLane",
    "BandLaneInfo",
    "BandLayout",
    "BandSong",
    "EveryGenre",
    "GenreCount",
    "GenrePeriod",
    "GenreSeries",
    "GenreTimeline",
    "LooseName",
    "MixLane",
    "NameFamily",
    "NamesFigure",
    "StackLayout",
    "SwarmLayout",
    "YearCounts",
    "band_layout",
    "camelot_lane",
    "counted_text",
    "displayed_percent",
    "filter_note",
    "fold_series",
    "lane_label",
    "lane_value",
    "log_bounds",
    "log_position",
    "measure_nouns",
    "period_label",
    "program_names",
    "share_text",
    "stack_layout",
    "swarm_layout",
    "tempo_band",
]
