"""Genres over time: every figure counted from the one read of the Library (``cube``).

Pure over a ``GenreCube``: each function walks its columns once or twice (per track, then per
album, artist or genre) and builds the frozen figure of ``models``. Every mark's ``tracks`` is
the number of tracks its drill-down lists: the same tracks the SQL of
``db/genre_history_expressions`` selects, by the same rules (the family map's weights, the
years and album key the cube read with that SQL, the artist keys of the same functions).

Weights are integers (``families.SCALE`` is one whole track) until a value is reported, so
the split counting rule sums exactly and the decade flows' main family ties the same way here
and in SQL (most weight, then the family order).
"""

from __future__ import annotations

import hashlib
import statistics
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

from beatneat.application.genre_history.cube import GenreCube, paced
from beatneat.application.genre_history.families import (
    SCALE,
    GenrePlace,
    TrackGenres,
    artist_match_key,
    main_key,
)
from beatneat.application.genre_history.models import (
    REST_KEY,
    AlbumMatch,
    ArtistEvolution,
    ArtistMatch,
    EdgeKind,
    EvolutionAlbum,
    EvolutionGroup,
    EvolutionLane,
    EvolutionTrack,
    FamilyTotal,
    FlowLink,
    FlowMember,
    FlowMembers,
    FlowNode,
    GenreCoverage,
    GenreDataVersion,
    GenreFlows,
    GenreGraph,
    GenreNameRow,
    GenreOverview,
    GenreOverviewRow,
    GenreSeries,
    GenreSpelling,
    GenreTaxonomyTree,
    GraphEdge,
    GraphLimits,
    GraphNode,
    MappingSource,
    Measure,
    MixShare,
    PlaysSourceInfo,
    SeriesCell,
    SeriesLevel,
    TaxonomyArtist,
    TaxonomyFamily,
    TaxonomyGenre,
)
from beatneat.application.genre_history.plays import PlaysSource, combine_plays
from beatneat.db.analytics_expressions import VARIOUS_ARTISTS
from beatneat.db.genre_history_expressions import TEMPO_BANDS, UNKNOWN_GROUP
from beatneat.domain.genre_marks import (
    NO_ALBUM_KEY,
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    PLAYED_BASIS,
    UNKNOWN_PERIOD,
    ArtistMatching,
    Counted,
    DateBasis,
    FlowUnit,
    GenreMark,
    Grain,
    LaneGrouping,
    PairScope,
    YearSpan,
    figure_mark,
)

MAX_TOP: Final = 100
# 0.8.64: Played in places plays, not tracks.
PLAYS_ONLY: Final = (
    "Played in counts plays: measure must be plays (each play at the year it was played)."
)
NO_GENRE_LABEL: Final = "No genre"
OTHER_GENRES_LABEL: Final = "Other genres"
OTHER_FAMILIES_LABEL: Final = "Other families"
UNKNOWN_LABEL: Final = "Unknown"
_UPPER_WORDS: Final = frozenset({"r&b", "edm", "idm", "ebm", "aor", "mpb", "uk", "us", "dj"})


# ---- shared -----------------------------------------------------------------------------------
def version_of(cube: GenreCube, from_memory: bool) -> GenreDataVersion:
    if not from_memory:
        return cube.version
    return replace(cube.version, from_memory=True, seconds=0.0)


def with_measured(version: GenreDataVersion, measurements: object) -> GenreDataVersion:
    """``version`` with the identity of the ``measurements`` (their fingerprint, or the readings
    themselves) a figure counted: the same ones give the same text."""

    found = hashlib.sha256(repr(measurements).encode()).hexdigest()[:16]
    return replace(version, key=f"{version.key};measured={found}", measured=found)


def family_key(cube: GenreCube, family: str | None) -> str | None:
    """A family filter as the marks name it (" Rock " is ``rock``), so a figure counts the tracks
    its marks open. An unknown family is refused."""

    if family is None:
        return None
    wanted = family.strip().casefold()
    if wanted not in cube.family_map.by_id:
        raise ValueError(f"Unknown family: {family!r}")
    return wanted


def period_of(year: int | None, grain: Grain) -> str:
    if year is None:
        return UNKNOWN_PERIOD
    return str(year if grain == "year" else year // 10 * 10)


def smart_title(name: str) -> str:
    """A MusicBrainz name ("hard rock", "r&b", "hip hop") in the Library's title case."""

    words = []
    for word in name.split(" "):
        if word.casefold() in _UPPER_WORDS:
            words.append(word.upper())
        elif word and word[0].isalpha():
            words.append("-".join(part[:1].upper() + part[1:] for part in word.split("-")))
        else:
            words.append(word)
    return " ".join(words)


def labels_of(cube: GenreCube) -> GenreLabels:
    """The genre labels of a cube (counted once per cube). A year range's cube counts its own
    spellings but names each genre as the whole cube does (0.8.64: a zoom never renames one)."""

    def count() -> GenreLabels:
        own = GenreLabels(cube)
        if cube.root is not cube:
            own.use_names_of(labels_of(cube.root))
        return own

    found: GenreLabels = cube.remembered(("labels",), count)
    return found


class GenreLabels:
    """Each genre's words: its most common Library spelling that names exactly it (several
    genres in one tag aside), else its own name in title case."""

    def __init__(self, cube: GenreCube) -> None:
        spelled: dict[str, Counter[str]] = defaultdict(Counter)
        names: dict[str, str] = {}
        sources: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
        for found in paced(cube.genres):
            for place, spelling in zip(found.places, found.spellings, strict=True):
                names.setdefault(place.key, place.name)
                sources[place.key][(spelling, place.source)] += 1
                if _key(spelling) == place.key:
                    spelled[place.key][spelling] += 1
        self._spelled = spelled
        self._names = names
        self.sources = sources

    def use_names_of(self, other: GenreLabels) -> None:
        """Name every genre as ``other`` does (its spellings stay this one's own)."""

        self._spelled = other._spelled
        self._names = other._names

    def label(self, key: str) -> str:
        found = self._spelled.get(key)
        if found:
            return found.most_common(1)[0][0]
        name = self._names.get(key, key)
        return name if any(character.isupper() for character in name) else smart_title(name)


def _key(text: str) -> str:
    from beatneat.domain.genre_text import genre_key

    return genre_key(text).replace("|", "/")


def _family_label(cube: GenreCube, family: str) -> str:
    return cube.family_map.label(family)


# ---- series -----------------------------------------------------------------------------------
def _contiguous(periods: Iterable[str], grain: Grain) -> tuple[str, ...]:
    known = sorted(int(period) for period in periods if period != UNKNOWN_PERIOD)
    if not known:
        return ()
    step = 1 if grain == "year" else 10
    return tuple(str(value) for value in range(known[0], known[-1] + 1, step))


def span_periods(span: YearSpan, grain: Grain) -> tuple[str, ...]:
    """0.8.64: every period of a year range: its years, or the decades it touches."""

    if grain == "year":
        return tuple(str(year) for year in range(span.first, span.last + 1))
    return tuple(str(decade) for decade in span.decades())


def _genre_weights(
    found: TrackGenres, level: SeriesLevel, family: str | None
) -> tuple[tuple[str, int], ...]:
    if level == "family":
        return found.families
    if not found.places:
        return ((NO_GENRE_FAMILY, SCALE),) if family is None else ()
    if family is None:
        return found.genres
    return tuple(
        weight
        for weight, place in zip(found.genres, found.places, strict=True)
        if place.family == family
    )


def _track_weights(
    cube: GenreCube, index: int, level: SeriesLevel, family: str | None
) -> tuple[tuple[str, int], ...]:
    return _genre_weights(cube.genres[index], level, family)


@dataclass(frozen=True, slots=True)
class _Groups:
    """0.8.64: a cube's tracks grouped by their year by one basis and their placed genres (one
    shared value per distinct stored genre): how many tracks each group holds. A series of
    tracks or plays counts per group, not per track, so a year range never walks the tracks."""

    counts: Mapping[tuple[int | None, int], int]
    genres: Mapping[int, TrackGenres]


def _groups(cube: GenreCube, basis: DateBasis) -> _Groups:
    found: _Groups = cube.remembered(("groups", basis), lambda: _count_groups(cube, basis))
    return found


def _groups_genres(cube: GenreCube) -> Mapping[int, TrackGenres]:
    """Each shared placed-genres value of the cube by its identity."""

    found: Mapping[int, TrackGenres] = cube.remembered(
        ("genre values",), lambda: dict(zip(map(id, cube.genres), cube.genres, strict=True))
    )
    return found


def _count_groups(cube: GenreCube, basis: DateBasis) -> _Groups:
    years = cube.years(basis)
    # One C-level pass: the placed genres are shared per distinct stored value, so their
    # identity groups the tracks exactly.
    counts = Counter(zip(years, map(id, cube.genres), strict=True))
    return _Groups(dict(counts), _groups_genres(cube))


@dataclass(slots=True)
class _YearRow:
    """One year's tracks counted for a series of tracks: each key's weight (``SCALE`` is one
    track) and tracks, the tracks with a weight, every track and those of the chosen family."""

    weights: dict[str, int] = field(default_factory=dict)
    tracks: dict[str, int] = field(default_factory=dict)
    weighted: int = 0
    every: int = 0
    in_family: int = 0


def _year_rows(
    cube: GenreCube, basis: DateBasis, level: SeriesLevel, family: str | None
) -> dict[int | None, _YearRow]:
    found: dict[int | None, _YearRow] = cube.remembered(
        ("year rows", basis, level, family),
        lambda: _count_year_rows(cube, basis, level, family),
    )
    return found


def _count_year_rows(
    cube: GenreCube, basis: DateBasis, level: SeriesLevel, family: str | None
) -> dict[int | None, _YearRow]:
    groups = _groups(cube, basis)
    rows: dict[int | None, _YearRow] = {}
    for (year, gid), count in paced(groups.counts.items()):
        row = rows.get(year)
        if row is None:
            row = rows[year] = _YearRow()
        row.every += count
        found = groups.genres[gid]
        if family is not None and family in found.family_ids:
            row.in_family += count
        weights = _genre_weights(found, level, family)
        if not weights:
            continue
        row.weighted += count
        for key, weight in weights:
            row.weights[key] = row.weights.get(key, 0) + count * weight
            row.tracks[key] = row.tracks.get(key, 0) + count
    return rows


def _in_span(span: YearSpan | None, year: int | None) -> bool:
    """A group's year is counted: any year without a range; inside it, or unknown, with one
    (a series reports the tracks of an unknown year apart, never in a range)."""

    return span is None or year is None or span.first <= year <= span.last


def series(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    level: SeriesLevel = "family",
    grain: Grain = "decade",
    measure: Measure = "tracks",
    basis: DateBasis = "release",
    family: str | None = None,
    top: int = 12,
    plays_sources: Sequence[PlaysSource] = (),
    plays_source: str | None = None,
    named_families: int = 0,
    span: YearSpan | None = None,
    key_periods: Iterable[str] | None = None,
    played: Any = None,
) -> GenreSeries:
    """Families (or genres) per year or decade. 0.8.64: ``span`` keeps the figure to one year
    range by ``basis``: its periods are the range's years (or the decades it touches, a decade
    partly inside counting only its years inside), the genres are ranked within it, every mark
    carries it, and the tracks of an unknown year are still reported apart.

    0.8.64, Played in: with the basis ``played`` each play counts at the year it was played
    (``played_years.played_index``; the plays ``measure`` only): a cell is a family's (or
    genre's) plays of the period, its tracks those played then; the plays without a date are
    reported apart as an unknown period, and every mark is a mark by the year played (with
    whose plays and how the programs combined).

    ``key_periods`` (the selection panel's largest styles of the selected years): the genres
    are ranked by their tracks in these periods first, and under Played in each key's tracks
    (``key_tracks``) count only the tracks played in them, each once; None: every period. The
    cells are the same either way.

    A year range keeps ``total`` to its years (the tracks, or plays, of no year are reported
    apart), and a figure of one family's genres has period marks of that family's tracks.

    ``played`` (0.8.64, review T1016c): the plays index read for this figure
    (``played_years.played_index`` of the chosen sources), so the caller counts the range's
    tracks from the very same read; None: read here."""

    if level not in {"family", "genre"}:
        raise ValueError("level must be family or genre.")
    if span is None and cube.span is not None:
        span = cube.span
    cube = cube.root
    if span is not None and span.basis != basis:
        raise ValueError("A series' year and its year range's year must be the same.")
    if family is not None and family not in cube.family_map.by_id:
        raise ValueError(f"Unknown family: {family!r}")
    top = max(1, min(int(top), MAX_TOP))
    played_in = basis == PLAYED_BASIS
    if played_in and measure != "plays":
        raise ValueError(PLAYS_ONLY)
    years = cube.years(basis) if not played_in else ()
    plays: list[int] = []
    source_plays: dict[str, list[int]] = {}
    infos: tuple[PlaysSourceInfo, ...] = ()
    note = ""
    combine = cube.rules.plays
    # Under Played in: each played track's keys per period (the folded cell's tracks), and what
    # every mark by the year played carries besides the figure's rules.
    played_periods: dict[str, dict[int, tuple[str, ...]]] = defaultdict(dict)
    played_rules: dict[str, Any] = {}
    account: str | None = None
    if played_in:
        from beatneat.application.genre_history import played_years

        chosen = [item for item in plays_sources if plays_source in (None, item.source)]
        if plays_source is not None and not chosen:
            raise ValueError(f"No plays source named {plays_source!r}.")
        index = played if played is not None else played_years.played_index(cube, chosen)
        account = index.account
        infos = played_years.ranged_sources(index, span)
        played_rules = {"account": account, "plays": played_years.plays_rule(cube)}
        if plays_source is not None:
            # One program's plays: its marks count their tracks again from that program alone.
            played_rules["plays_source"] = plays_source
    elif measure == "plays":
        chosen = [item for item in plays_sources if plays_source in (None, item.source)]
        if plays_source is not None and not chosen:
            raise ValueError(f"No plays source named {plays_source!r}.")
        source_plays, infos = cube.plays(chosen)
        plays = combine_plays(list(source_plays.values()), combine) or [0] * len(cube)
        if span is not None:
            # What each program holds inside the range.
            inside = [index for index, year in enumerate(years) if _in_span(span, year)]
            infos = tuple(
                replace(
                    info,
                    tracks=sum(1 for i in inside if source_plays[info.source][i] > 0),
                    plays=sum(source_plays[info.source][i] for i in inside),
                )
                for info in infos
                if info.source in source_plays
            )
        if not any(info.plays for info in infos):
            note = "No plays have been read from Plex, JRiver or Kodi for this Library yet."
    units: Sequence[str | None] | None = None
    if measure == "albums":
        units = cube.album
    elif measure == "artists":
        units = cube.library_artist
    rules = cube.rules
    counted: Counted = (
        "albums" if measure == "albums" else ("artists" if measure == "artists" else "tracks")
    )
    # Weights stay whole numbers (``SCALE`` is one track) until a value is reported.
    weight_of: dict[tuple[str, str], int] = defaultdict(int)
    tracks: Counter[tuple[str, str]] = Counter()
    period_weight: dict[str, int] = defaultdict(int)
    period_tracks: Counter[str] = Counter()
    family_period: Counter[str] = Counter()
    every_period: Counter[str] = Counter()
    by_source: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    unit_value: dict[tuple[str, str], float] = defaultdict(float)
    if played_in:
        note = _count_played(
            cube,
            index,
            level=level,
            grain=grain,
            family=family,
            span=span,
            weight_of=weight_of,
            tracks=tracks,
            period_weight=period_weight,
            period_tracks=period_tracks,
            family_period=family_period,
            every_period=every_period,
            by_source=by_source,
            played_periods=played_periods,
        )
    elif units is not None:
        _count_units(
            cube,
            units,
            years,
            level=level,
            grain=grain,
            family=family,
            span=span,
            value=unit_value,
            tracks=tracks,
            period_tracks=period_tracks,
            every_period=every_period,
            family_period=family_period,
        )
    elif measure == "tracks":
        # Each year's sums (remembered per year, level and family): a range adds its years.
        for year, row in _year_rows(cube, basis, level, family).items():
            if not _in_span(span, year):
                continue
            period = period_of(year, grain)
            every_period[period] += row.every
            if row.in_family:
                family_period[period] += row.in_family
            if row.weighted:
                period_tracks[period] += row.weighted
            for key, weight in row.weights.items():
                weight_of[(period, key)] += weight
                period_weight[period] += weight
            for key, count in row.tracks.items():
                tracks[(period, key)] += count
    else:
        groups = _groups(cube, basis)
        group_plays: dict[tuple[int | None, int], int] = defaultdict(int)
        group_sources: dict[str, dict[tuple[int | None, int], int]] = {}
        if measure == "plays":
            ids = list(map(id, cube.genres))
            for year, gid, count in zip(years, ids, plays, strict=True):
                if count:
                    group_plays[(year, gid)] += count
            for source, counts in source_plays.items():
                summed: dict[tuple[int | None, int], int] = defaultdict(int)
                for year, gid, count in zip(years, ids, counts, strict=True):
                    if count:
                        summed[(year, gid)] += count
                group_sources[source] = summed
        for group, count in paced(groups.counts.items()):
            year = group[0]
            if not _in_span(span, year):
                continue
            period = period_of(year, grain)
            every_period[period] += count
            found = groups.genres[group[1]]
            if family is not None and family in found.family_ids:
                family_period[period] += count
            weights = _genre_weights(found, level, family)
            if not weights:
                continue
            period_tracks[period] += count
            multiplier = group_plays.get(group, 0) if measure == "plays" else count
            for key, weight in weights:
                cell = (period, key)
                tracks[cell] += count
                weight_of[cell] += multiplier * weight
                period_weight[period] += multiplier * weight
                for source, summed in group_sources.items():
                    played = summed.get(group)
                    if played:
                        by_source[cell][source] += played * weight
    if units is not None:
        value: dict[tuple[str, str], float] = unit_value
        period_value: dict[str, float] = defaultdict(float)
        for (period, _key), amount in unit_value.items():
            period_value[period] += amount
    else:
        value = {cell: amount / SCALE for cell, amount in weight_of.items()}
        period_value = {period: amount / SCALE for period, amount in period_weight.items()}
    # Keys: the families in their order, or the genres by size (the rest folded).
    key_value: dict[str, float] = defaultdict(float)
    for (period, key), amount in value.items():
        if period != UNKNOWN_PERIOD:
            key_value[key] += amount
    # 0.8.64: with ``key_periods`` (the selection panel's largest styles of the selected years)
    # the genres are ranked by their tracks in those periods first (each track once under
    # Played in), so a style big only in other years never takes a named place.
    counted_periods = None if key_periods is None else frozenset(key_periods)
    chosen_tracks: Counter[str] = Counter()
    if counted_periods is not None:
        if played_in:
            chosen_members: dict[str, set[int]] = defaultdict(set)
            for period in counted_periods:
                for position, keys_of in played_periods.get(period, {}).items():
                    for key in keys_of:
                        chosen_members[key].add(position)
            chosen_tracks.update({key: len(found) for key, found in chosen_members.items()})
        else:
            for (period, key), count in tracks.items():
                if period in counted_periods:
                    chosen_tracks[key] += count
    labels: dict[str, str] = {}
    # ``named_families``: only the families (or their genres) among the map's first N get a
    # series of their own; the rest fold into Other with the others.
    first = (
        {item.family_id for item in cube.family_map.families[:named_families]}
        if named_families > 0
        else None
    )
    if level == "family":
        present = {key for _period, key in value}
        ordered = [item.family_id for item in cube.family_map.families if item.family_id in present]
        keys = tuple(key for key in ordered if first is None or key in first)
        rest: set[str] = set() if first is None else present - set(keys)
        labels = {key: _family_label(cube, key) for key in keys}
        if rest:
            keys = (*keys, REST_KEY)
            labels[REST_KEY] = OTHER_FAMILIES_LABEL
    else:
        ranked = sorted(key_value, key=lambda key: (-chosen_tracks[key], -key_value[key], key))
        unknown_only = {key for _period, key in value} - set(ranked)
        ranked += sorted(unknown_only)
        if first is not None:
            places = _genre_tracks(cube)[1]
            eligible = [key for key in ranked if key in places and places[key].family in first]
        else:
            eligible = ranked
        keys = tuple(eligible[:top])
        rest = set(ranked) - set(keys)
        names = labels_of(cube)
        labels = {
            key: NO_GENRE_LABEL if key == NO_GENRE_FAMILY else names.label(key) for key in keys
        }
        if rest:
            keys = (*keys, REST_KEY)
            labels[REST_KEY] = OTHER_GENRES_LABEL
    cells: list[SeriesCell] = []
    unknown: list[SeriesCell] = []
    rest_value: dict[str, float] = defaultdict(float)
    rest_tracks: Counter[str] = Counter()
    rest_sources: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for (period, key), amount in sorted(value.items()):
        if key in rest:
            rest_value[period] += amount
            if units is not None:
                # An album or artist counts under one main key: their tracks add up.
                rest_tracks[period] += tracks[(period, key)]
            for source, plays_of in by_source.get((period, key), {}).items():
                rest_sources[period][source] += plays_of / SCALE
            continue
        mark = _cell_mark(cube, level, key, grain, period, basis, counted, span, played_rules)
        whole = period_value.get(period, 0.0)
        shown = SeriesCell(
            period,
            key,
            amount,
            amount / whole if whole else 0.0,
            tracks[(period, key)],
            mark,
            {
                source: plays_of / SCALE
                for source, plays_of in by_source.get((period, key), {}).items()
            },
        )
        (unknown if period == UNKNOWN_PERIOD else cells).append(shown)
    if rest and units is None and played_in:
        # A track played in the period counts once, however many folded keys it has.
        for period, members in played_periods.items():
            rest_tracks[period] = sum(
                1 for keys_of in members.values() if any(key in rest for key in keys_of)
            )
    elif rest and units is None:
        # A track of the folded genres counts once, however many of them it has: the tracks
        # the folded cell's mark opens.
        groups = _groups(cube, basis)
        for group, count in groups.counts.items():
            year = group[0]
            if not _in_span(span, year):
                continue
            weights = _genre_weights(groups.genres[group[1]], level, family)
            if any(key in rest for key, _weight in weights):
                rest_tracks[period_of(year, grain)] += count
    named = tuple(key for key in keys if key != REST_KEY)
    for period, amount in sorted(rest_value.items()):
        whole = period_value.get(period, 0.0)
        own = mark_rules(cube, basis=basis, period=period, span=span)
        mark = figure_mark(
            "rest",
            grouping="family" if level == "family" else "genre",
            family=family if level == "genre" else None,
            keys=named,
            grain=grain,
            period=period,
            counted=counted,
            **own,
            **played_rules,
        )
        opened = rest_tracks[period]
        if measure == "tracks" and rules.counting == "full":
            # Each track counted fully: the folded cell counts each of its tracks once, as
            # Show N tracks opens them (summing would count a track of two folded genres twice).
            amount = float(opened)
        if mark is None and level == "family":
            # Keep the family chart's existing fallback. Other genres always counts just
            # the folded tracks, even if their exclusions are too long to open in Library.
            mark = (
                GenreMark("cell", family=family, grain=grain, period=period, **own, **played_rules)
                if family is not None
                else GenreMark("period", grain=grain, period=period, **own, **played_rules)
            )
            opened = every_period[period] if family is None else family_period[period]
        folded = SeriesCell(
            period,
            REST_KEY,
            amount,
            amount / whole if whole else 0.0,
            opened,
            mark,
            dict(rest_sources.get(period, {})),
        )
        (unknown if period == UNKNOWN_PERIOD else cells).append(folded)
        rest_value[period] = amount
    if rest:
        key_value[REST_KEY] = sum(
            amount for period, amount in rest_value.items() if period != UNKNOWN_PERIOD
        )
    periods = span_periods(span, grain) if span is not None else _contiguous(period_value, grain)
    # Under Played in a track played in several periods counts once in its key's tracks
    # (only those played in ``key_periods`` when given).
    key_tracks: dict[str, int] = {}
    if played_in:
        seen: dict[str, set[int]] = defaultdict(set)
        for period, members in played_periods.items():
            if period == UNKNOWN_PERIOD:
                continue
            if counted_periods is not None and period not in counted_periods:
                continue
            for position, keys_of in members.items():
                for key in keys_of:
                    seen[REST_KEY if key in rest else key].add(position)
        key_tracks = {key: len(seen.get(key, ())) for key in keys}
    total_tracks = sum(period_tracks.values())
    return GenreSeries(
        level=level,
        grain=grain,
        measure=measure,
        basis=basis,
        counting=rules.counting,
        family=family,
        periods=periods,
        keys=keys,
        labels=labels,
        cells=tuple(cells),
        unknown=tuple(unknown),
        period_totals={period: period_value.get(period, 0.0) for period in periods},
        key_totals={key: key_value.get(key, 0.0) for key in keys},
        period_marks={
            period: _period_mark(cube, family, grain, period, basis, span, played_rules)
            for period in (*periods, UNKNOWN_PERIOD)
        },
        # A year range keeps the total to its years: the tracks (or, under Played in, the
        # plays) of no year are reported apart.
        total=sum(
            amount
            for period, amount in period_value.items()
            if span is None or period != UNKNOWN_PERIOD
        ),
        tracks=total_tracks,
        unknown_tracks=period_tracks.get(UNKNOWN_PERIOD, 0),
        families=cube.family_map.families,
        version=version_of(cube, from_memory),
        note=note,
        filters=cube.filters,
        plays_sources=infos,
        plays_combine=combine if measure == "plays" else "",
        plays_source=plays_source,
        span=span,
        plays_account=account,
        key_tracks=key_tracks,
    )


def _count_played(
    cube: GenreCube,
    index: Any,
    *,
    level: SeriesLevel,
    grain: Grain,
    family: str | None,
    span: YearSpan | None,
    weight_of: dict[tuple[str, str], int],
    tracks: Counter[tuple[str, str]],
    period_weight: dict[str, int],
    period_tracks: Counter[str],
    family_period: Counter[str],
    every_period: Counter[str],
    by_source: dict[tuple[str, str], dict[str, int]],
    played_periods: dict[str, dict[int, tuple[str, ...]]],
) -> str:
    """0.8.64, Played in: each played track's plays at the periods they were played (inside
    ``span``), its plays without a date at the unknown period; returns the figure's note."""

    dated_total = undated_total = 0
    for position, item in paced(index.tracks.items()):
        found = cube.genres[position]
        weights = _genre_weights(found, level, family)
        in_family = family is not None and family in found.family_ids
        periods: dict[str, int] = defaultdict(int)
        for year, plays in item.years.items():
            if span is None or span.contains(year):
                periods[period_of(year, grain)] += plays
        if item.undated:
            periods[UNKNOWN_PERIOD] += item.undated
        for period, plays in periods.items():
            if period == UNKNOWN_PERIOD:
                undated_total += plays
            else:
                dated_total += plays
            every_period[period] += 1
            if in_family:
                family_period[period] += 1
            if not weights:
                continue
            period_tracks[period] += 1
            played_periods[period][position] = tuple(key for key, _weight in weights)
            for key, weight in weights:
                cell = (period, key)
                tracks[cell] += 1
                weight_of[cell] += plays * weight
                period_weight[period] += plays * weight
                if period != UNKNOWN_PERIOD and index.dated_source is not None:
                    by_source[cell][index.dated_source] += plays * weight
    words: list[str] = []
    if span is not None:
        words.append(f"Only the plays of {span.text()} are counted.")
    if not dated_total and not undated_total:
        words.append("No plays have been read from Plex, JRiver or Kodi for this Library yet.")
    elif not dated_total:
        words.append("No plays have a date to place them at the year they were played.")
    if undated_total:
        words.append(
            f"{undated_total:,} plays have no date and are not drawn: JRiver and Kodi keep "
            "totals only, and Plex has no date for your plays from before it started keeping "
            "history."
        )
    if index.failed:
        words.append("Plex's dates could not be read just now; they are read again next time.")
    return " ".join(words)


@dataclass(frozen=True, slots=True)
class _UnitYear:
    """One year's albums (or artists): how many under each main key (their main family or genre
    that year) with their tracks; each unit's weights and tracks (a decade only partly inside a
    year range adds them up again); every track of the year and those of each family."""

    units: Counter[str]
    tracks: Counter[str]
    weights: Mapping[str, tuple[Mapping[str, int], int]]
    every: int
    families: Counter[str]


def _unit_years(
    cube: GenreCube,
    units: Sequence[str | None],
    years: Sequence[int | None],
    level: SeriesLevel,
) -> Mapping[int | None, _UnitYear]:
    """Each year's units under their main key (0.8.64: remembered with the cube, so a year
    range only adds up years and does not pass over the tracks again)."""

    def build() -> dict[int | None, _UnitYear]:
        # The tracks grouped by year, unit and placed genres (one C-level pass): an album's
        # tracks of one year mostly share one genre value.
        grouped = Counter(zip(years, units, map(id, cube.genres), strict=True))
        genres = _groups_genres(cube)
        weights: dict[int | None, dict[str, tuple[dict[str, int], int]]] = defaultdict(dict)
        # Most units have just one placed genre value. Share that vote until a
        # second value for the same unit requires a private sum.
        single: dict[int, dict[str, int]] = {}
        every: Counter[int | None] = Counter()
        families: dict[int | None, Counter[str]] = defaultdict(Counter)
        for (year, unit, gid), count in paced(grouped.items()):
            every[year] += count
            found = genres[gid]
            for family_id in found.family_ids:
                families[year][family_id] += count
            if unit is None:
                continue
            own_year = weights[year]
            entry = own_year.get(unit)
            if entry is None and count == 1 and gid in single:
                own_year[unit] = (single[gid], 1)
                continue
            if entry is None:
                cell_weights: dict[str, int] = {}
            else:
                cell_weights = entry[0].copy() if entry[1] == 1 else entry[0]
            if not found.places:
                cell_weights[NO_GENRE_FAMILY] = 0
            else:
                for key, weight in found.families if level == "family" else found.genres:
                    cell_weights[key] = cell_weights.get(key, 0) + weight * count
            if entry is None and count == 1:
                single[gid] = cell_weights
            own_year[unit] = (cell_weights, count if entry is None else entry[1] + count)
        order = cube.family_map.order if level == "family" else None
        found_years: dict[int | None, _UnitYear] = {}
        for year in every:
            own = weights[year]
            counted_units: Counter[str] = Counter()
            counted_tracks: Counter[str] = Counter()
            for unit_weights, unit_tracks_of in own.values():
                main = (
                    next(iter(unit_weights))
                    if len(unit_weights) == 1
                    else main_key(unit_weights, order)
                )
                counted_units[main] += 1
                counted_tracks[main] += unit_tracks_of
            found_years[year] = _UnitYear(
                counted_units, counted_tracks, own, every[year], families[year]
            )
        return found_years

    found: Mapping[int | None, _UnitYear] = cube.remembered(
        ("unit years", id(units), id(years), level), build
    )
    return found


def _merged_mains(
    cube: GenreCube, entries: Sequence[_UnitYear], level: SeriesLevel
) -> tuple[Counter[str], Counter[str]]:
    """The units of several years (a decade) under their main key over those years together."""

    order = cube.family_map.order if level == "family" else None
    counted_units: Counter[str] = Counter()
    counted_tracks: Counter[str] = Counter()
    seen: set[str] = set()
    spanning: set[str] = set()
    for entry in entries:
        counted_units.update(entry.units)
        counted_tracks.update(entry.tracks)
        spanning.update(seen.intersection(entry.weights))
        seen.update(entry.weights)

    # Only replace votes for units present in more than one year of this period.
    for unit in spanning:
        combined: Counter[str] = Counter()
        total = 0
        for entry in entries:
            if unit in entry.weights:
                votes, tracks = entry.weights[unit]
                main = main_key(votes, order)
                counted_units[main] -= 1
                counted_tracks[main] -= tracks
                combined.update(votes)
                total += tracks
        main = main_key(combined, order)
        counted_units[main] += 1
        counted_tracks[main] += total
    return +counted_units, +counted_tracks


def _count_units(
    cube: GenreCube,
    units: Sequence[str | None],
    years: Sequence[int | None],
    *,
    level: SeriesLevel,
    grain: Grain,
    family: str | None,
    span: YearSpan | None,
    value: dict[tuple[str, str], float],
    tracks: Counter[tuple[str, str]],
    period_tracks: Counter[str],
    every_period: Counter[str],
    family_period: Counter[str],
) -> None:
    """Albums or artists: each once per period, under its main family or genre there (the
    most weight among its tracks of the period), with its tracks of the period."""

    per_year = _unit_years(cube, units, years, level)
    families_of = _genre_tracks(cube)[1] if family is not None else {}
    # The periods: each year (or the tracks without one) alone, or each decade's years.
    periods: dict[str, list[int | None]] = defaultdict(list)
    for year in per_year:
        if _in_span(span, year):
            periods[period_of(year, grain)].append(year)
    whole_decades: dict[str, tuple[Counter[str], Counter[str]]] = cube.remembered(
        ("unit decades", id(units), id(years), level), dict
    )
    for period, chosen in periods.items():
        entries = [per_year[year] for year in chosen]
        for entry in entries:
            every_period[period] += entry.every
            if family is not None:
                family_period[period] += entry.families.get(family, 0)
        if len(entries) == 1 and (grain == "year" or chosen[0] is None):
            counted_units, counted_tracks = entries[0].units, entries[0].tracks
        elif span is None or (
            period.isdigit() and span.first <= int(period) and int(period) + 9 <= span.last
        ):
            # A whole decade: its units' mains are worked out once.
            if period not in whole_decades:
                whole_decades[period] = _merged_mains(cube, entries, level)
            counted_units, counted_tracks = whole_decades[period]
        else:
            counted_units, counted_tracks = _merged_mains(cube, entries, level)
        for main, count in counted_units.items():
            if family is not None and (
                main == NO_GENRE_FAMILY or families_of[main].family != family
            ):
                continue
            value[(period, main)] += float(count)
            tracks[(period, main)] += counted_tracks[main]
            period_tracks[period] += counted_tracks[main]


_FROM_CUBE: Final = object()


def mark_rules(
    cube: GenreCube,
    *,
    basis: DateBasis | None = None,
    period: str | None = None,
    span: object = _FROM_CUBE,
) -> dict[str, Any]:
    """What every mark of a figure carries: the rules for a track with several genres and for a
    genre without a family, the figure's ``basis`` when it has one, and (0.8.64) the year range
    it was counted in (``span``, else the cube's), with that range's basis. A mark of an unknown
    year (``period``) never carries the range: it opens the tracks without a year."""

    found: dict[str, Any] = {"counting": cube.rules.counting, "other": cube.rules.other}
    chosen = cube.span if span is _FROM_CUBE else cast(YearSpan | None, span)
    if chosen is not None and period != UNKNOWN_PERIOD:
        if basis is not None and basis != chosen.basis:
            raise ValueError("A figure's year and its year range's year must be the same.")
        found.update(basis=chosen.basis, year_from=chosen.first, year_to=chosen.last)
    elif basis is not None:
        found["basis"] = basis
    return found


def _rules(cube: GenreCube) -> dict[str, Any]:
    return mark_rules(cube)


def _period_mark(
    cube: GenreCube,
    family: str | None,
    grain: Grain,
    period: str,
    basis: DateBasis,
    span: YearSpan | None,
    played_rules: Mapping[str, Any],
) -> GenreMark:
    """A period's mark: its tracks, of ``family`` when the figure is one family's genres
    (0.8.64: a family's styles never open another family's tracks)."""

    own = {**mark_rules(cube, basis=basis, period=period, span=span), **played_rules}
    if family is not None:
        return GenreMark("cell", family=family, grain=grain, period=period, **own)
    return GenreMark("period", grain=grain, period=period, **own)


def _cell_mark(
    cube: GenreCube,
    level: SeriesLevel,
    key: str,
    grain: Grain,
    period: str,
    basis: DateBasis,
    counted: Counted = "tracks",
    span: YearSpan | None = None,
    played_rules: Mapping[str, Any] | None = None,
) -> GenreMark | None:
    own = {**mark_rules(cube, basis=basis, period=period, span=span), **(played_rules or {})}
    if level == "family" or key == NO_GENRE_FAMILY:
        return GenreMark("cell", family=key, grain=grain, period=period, counted=counted, **own)
    return figure_mark("cell", genre=key, grain=grain, period=period, counted=counted, **own)


# ---- every genre ------------------------------------------------------------------------------
def _genre_tracks(cube: GenreCube) -> tuple[Counter[str], dict[str, GenrePlace]]:
    found: tuple[Counter[str], dict[str, GenrePlace]] = cube.remembered(
        ("genre tracks",), lambda: _count_genre_tracks(cube)
    )
    return found


def _count_genre_tracks(cube: GenreCube) -> tuple[Counter[str], dict[str, GenrePlace]]:
    counts: Counter[str] = Counter()
    places: dict[str, GenrePlace] = {}
    for found in paced(cube.genres):
        for place in found.places:
            counts[place.key] += 1
            places.setdefault(place.key, place)
    return counts, places


def overview(cube: GenreCube, *, from_memory: bool = False) -> GenreOverview:
    counts, places = _genre_tracks(cube)
    labels = labels_of(cube)
    with_genre = sum(1 for found in cube.genres if found.places)
    rows: list[GenreOverviewRow] = []
    for key, tracks in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        place = places[key]
        spellings = tuple(
            GenreSpelling(text, number, cast(MappingSource, source))
            for (text, source), number in sorted(
                labels.sources[key].items(), key=lambda item: (-item[1], item[0])
            )
        )
        rows.append(
            GenreOverviewRow(
                genre=key,
                label=labels.label(key),
                family=place.family,
                depth=place.depth,
                tracks=tracks,
                share=tracks / with_genre if with_genre else 0.0,
                spellings=spellings,
                parents=place.parents,
                mark=figure_mark("genre", genre=key, **_rules(cube)),
            )
        )
    family_tracks: Counter[str] = Counter()
    for found in paced(cube.genres):
        for family in found.family_ids:
            family_tracks[family] += 1
    family_genres = Counter(place.family for place in places.values())
    families = tuple(
        FamilyTotal(
            item.family_id,
            item.label,
            family_tracks[item.family_id],
            family_tracks[item.family_id] / len(cube) if len(cube) else 0.0,
            family_genres.get(item.family_id, 0),
            GenreMark("family", family=item.family_id, **_rules(cube)),
        )
        for item in cube.family_map.families
        if family_tracks[item.family_id]
    )
    only_other = sum(1 for found in cube.genres if found.family_ids == (OTHER_FAMILY,))
    stored: dict[str, str] = {}
    for found in paced(cube.genres):
        for place, spelling in zip(found.places, found.spellings, strict=True):
            if stored.get(spelling) != "placed":
                stored[spelling] = "placed" if place.source != "none" else "none"
    names, unplaced = _names(cube)
    coverage = GenreCoverage(
        tracks=len(cube),
        with_genre=with_genre,
        in_family=with_genre - only_other,
        only_other=only_other,
        without_genre=len(cube) - with_genre,
        spellings=len(stored),
        spellings_placed=sum(1 for state in stored.values() if state == "placed"),
        unplaced=unplaced,
    )
    return GenreOverview(
        rows=tuple(rows),
        top_ten=tuple(rows[:10]),
        median_tracks=float(statistics.median(counts.values())) if counts else 0.0,
        families=families,
        coverage=coverage,
        version=version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
        names=names,
    )


def _names(cube: GenreCube) -> tuple[tuple[GenreNameRow, ...], int]:
    """Every stored spelling with its tracks and placing, and the tracks only unplaced names
    give a genre."""

    tracks: Counter[str] = Counter()
    texts: dict[str, Counter[str]] = defaultdict(Counter)
    unplaced = 0
    for found in paced(cube.genres):
        for text in found.stored:
            key = _key(text)
            tracks[key] += 1
            texts[key][text] += 1
        if found.places and all(place.source == "none" for place in found.places):
            unplaced += 1
    order = cube.family_map.order
    rows: list[GenreNameRow] = []
    for key, count in sorted(tracks.items(), key=lambda item: (-item[1], item[0])):
        text = texts[key].most_common(1)[0][0]
        places = cube.family_map.spelling_places(text, cube.rules.junk)
        families = sorted({place.family for place in places}, key=lambda f: order.get(f, 999))
        rows.append(
            GenreNameRow(
                text=text,
                tracks=count,
                genres=tuple(dict.fromkeys(place.key for place in places)),
                families=tuple(families),
                source=places[0].source if places else "none",
                mark=figure_mark("spelling", genre=key, **_rules(cube)),
            )
        )
    return tuple(rows), unplaced


# ---- decade flows -----------------------------------------------------------------------------
def _members(cube: GenreCube, unit: FlowUnit) -> Sequence[str | None]:
    return cube.owner_key if unit == "album_artists" else cube.artist_key


def _member_names(cube: GenreCube, unit: FlowUnit) -> Sequence[str | None]:
    return cube.owner if unit == "album_artists" else cube.artist


class _FlowState:
    def __init__(self, cube: GenreCube, unit: FlowUnit, basis: DateBasis) -> None:
        members = _members(cube, unit)
        names = _member_names(cube, unit)
        years = cube.years(basis)
        order = cube.family_map.order
        self.weights: dict[tuple[str, int], dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.tracks: dict[tuple[str, int], list[int]] = defaultdict(list)
        self.spellings: dict[str, Counter[str]] = defaultdict(Counter)
        for index, member in paced(enumerate(members)):
            year = years[index]
            if member is None or year is None:
                continue
            decade = year // 10 * 10
            self.tracks[(member, decade)].append(index)
            name = names[index]
            if name:
                self.spellings[member][name] += 1
            for family, weight in cube.genres[index].families:
                if family != NO_GENRE_FAMILY:
                    self.weights[(member, decade)][family] += weight
        self.main: dict[tuple[str, int], str] = {
            cell: min(found, key=lambda family: (-found[family], order.get(family, 999)))
            for cell, found in self.weights.items()
            if found
        }
        self.links: dict[tuple[int, str, str], list[str]] = defaultdict(list)
        self.left_out: set[str] = set()
        for member, decade in sorted(self.tracks):
            following = (member, decade + 10)
            if following not in self.tracks:
                continue
            first, second = self.main.get((member, decade)), self.main.get(following)
            if first is None or second is None:
                self.left_out.add(member)
                continue
            self.links[(decade, first, second)].append(member)

    def name(self, member: str) -> str:
        found = self.spellings.get(member)
        return found.most_common(1)[0][0] if found else member

    def member(self, member: str, decade: int) -> FlowMember:
        return FlowMember(
            self.name(member),
            member,
            len(self.tracks[(member, decade)]),
            len(self.tracks[(member, decade + 10)]),
        )


def _flow_mark(
    cube: GenreCube, unit: FlowUnit, basis: DateBasis, key: tuple[int, str, str]
) -> GenreMark:
    decade, first, second = key
    return GenreMark(
        "flow",
        unit=unit,
        family=first,
        period=str(decade),
        to_family=second,
        to_period=str(decade + 10),
        **mark_rules(cube, basis=basis),
    )


def _link(
    cube: GenreCube,
    state: _FlowState,
    unit: FlowUnit,
    basis: DateBasis,
    key: tuple[int, str, str],
    sample: int,
) -> tuple[FlowLink, list[FlowMember]]:
    decade, first, second = key
    members = [state.member(member, decade) for member in state.links[key]]
    members.sort(key=lambda item: (-(item.tracks_from + item.tracks_to), item.name.casefold()))
    indexes = [
        index
        for member in state.links[key]
        for when in (decade, decade + 10)
        for index in state.tracks[(member, when)]
    ]
    albums = {cube.album[index] for index in indexes} - {None}
    link = FlowLink(
        from_decade=str(decade),
        from_family=first,
        to_decade=str(decade + 10),
        to_family=second,
        members=len(members),
        albums=len(albums),
        tracks=len(set(indexes)),
        sample=tuple(members[: max(0, sample)]),
        mark=_flow_mark(cube, unit, basis, key),
    )
    return link, members


def flows(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    unit: FlowUnit = "artists",
    basis: DateBasis = "release",
    sample: int = 10,
) -> GenreFlows:
    if unit not in {"artists", "album_artists"}:
        raise ValueError("unit must be artists or album_artists.")
    state = _FlowState(cube, unit, basis)
    links = [
        _link(cube, state, unit, basis, key, sample)[0]
        for key in sorted(
            state.links,
            key=lambda key: (
                key[0],
                cube.family_map.order.get(key[1], 999),
                cube.family_map.order.get(key[2], 999),
            ),
        )
    ]
    in_flow: dict[tuple[int, str], set[str]] = defaultdict(set)
    for (decade, first, second), members in state.links.items():
        in_flow[(decade, first)].update(members)
        in_flow[(decade + 10, second)].update(members)
    nodes = tuple(
        FlowNode(
            str(decade),
            family,
            _family_label(cube, family),
            len(members),
            sum(len(state.tracks[(member, decade)]) for member in members),
            GenreMark(
                "node",
                unit=unit,
                family=family,
                period=str(decade),
                **mark_rules(cube, basis=basis),
            ),
        )
        for (decade, family), members in sorted(
            in_flow.items(),
            key=lambda item: (item[0][0], cube.family_map.order.get(item[0][1], 999)),
        )
    )
    decades = tuple(sorted({node.decade for node in nodes}))
    every = {member for members in state.links.values() for member in members}
    return GenreFlows(
        unit=unit,
        basis=basis,
        counting=cube.rules.counting,
        decades=decades,
        nodes=nodes,
        links=tuple(links),
        members=len(every),
        left_out=len(state.left_out - every),
        families=cube.family_map.families,
        version=version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
    )


def flow_members(cube: GenreCube, mark: GenreMark) -> FlowMembers:
    if mark.kind != "flow" or mark.unit is None or mark.period is None:
        raise ValueError("flow_members takes a flow mark.")
    state = _FlowState(cube, mark.unit, mark.basis)
    if mark.family is None or mark.to_family is None:
        raise ValueError("A genre mark is missing a field its kind needs.")
    key = (int(mark.period), mark.family, mark.to_family)
    link, members = _link(cube, state, mark.unit, mark.basis, key, 10)
    return FlowMembers(link, tuple(members))


# ---- genre graph ------------------------------------------------------------------------------
def graph(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    scope: PairScope = "track",
    limits: GraphLimits | None = None,
    relations: Mapping[str, Sequence[tuple[str, str]]] | None = None,
) -> GenreGraph:
    chosen = limits or GraphLimits()
    if scope not in {"track", "album"}:
        raise ValueError("scope must be track or album.")
    counts, places = _genre_tracks(cube)
    labels = labels_of(cube)
    together_counts = _together(cube, scope)
    size, pairs, whole = together_counts.size, together_counts.pairs, together_counts.whole
    eligible = [
        key
        for key, tracks in counts.items()
        if tracks >= chosen.min_tracks
        and (chosen.family is None or places[key].family == chosen.family)
    ]
    eligible.sort(key=lambda key: (-counts[key], key))
    kept = eligible[: max(1, chosen.max_nodes)]
    kept_set = set(kept)
    candidates: list[tuple[str, str, int, float]] = []
    for (first, second), together in pairs.items():
        if first not in kept_set or second not in kept_set or together < chosen.min_together:
            continue
        lift = together * whole / (size[first] * size[second])
        if lift >= chosen.min_lift:
            candidates.append((first, second, together, lift))
    candidates.sort(key=lambda item: (-item[2], -item[3], item[0], item[1]))
    shown = candidates[: max(0, chosen.max_edges)]
    most = max((item[2] for item in shown), default=1)
    album_tracks = _pair_album_tracks(together_counts, shown) if scope == "album" else {}
    edges: list[GraphEdge] = []
    for first, second, together, lift in shown:
        mark = figure_mark("pair", genre=first, other_genre=second, scope=scope, **_rules(cube))
        tracks = together if scope == "track" else album_tracks.get((first, second), 0)
        edges.append(
            GraphEdge(
                first, second, "together", together, round(lift, 4), together / most, mark, tracks
            )
        )
    if chosen.relations and relations:
        seen: set[tuple[str, str, str]] = set()
        related: list[GraphEdge] = []
        kinds: tuple[EdgeKind, ...] = ("subgenre", "influence", "fusion")
        for kind in kinds:
            for source, target in relations.get(kind, ()):
                if source in kept_set and target in kept_set and (kind, source, target) not in seen:
                    seen.add((kind, source, target))
                    related.append(GraphEdge(source, target, kind, 0, None, 1.0, None, 0))
        edges.extend(related[: max(0, chosen.max_edges)])
    degree: Counter[str] = Counter()
    for edge in edges:
        degree[edge.source] += 1
        degree[edge.target] += 1
    nodes = tuple(
        GraphNode(
            key,
            labels.label(key),
            places[key].family,
            counts[key],
            degree[key],
            figure_mark("genre", genre=key, **_rules(cube)),
        )
        for key in kept
    )
    return GenreGraph(
        nodes=nodes,
        edges=tuple(edges),
        scope=scope,
        limits=chosen,
        genres_dropped=len(counts) - len(kept),
        edges_dropped=len(pairs) - len(shown),
        families=cube.family_map.families,
        version=version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
    )


@dataclass(frozen=True, slots=True)
class _Together:
    """What a scope's genre pairs are counted from: each genre's units (tracks or albums),
    each pair's, the units with a genre, and for albums each album's tracks' genres."""

    size: Counter[str]
    pairs: Counter[tuple[str, str]]
    whole: int
    album_genres: Mapping[str, frozenset[str]]
    album_tracks: Mapping[str, tuple[frozenset[str], ...]]
    by_genre: Mapping[str, frozenset[str]]


def _together(cube: GenreCube, scope: PairScope) -> _Together:
    found: _Together = cube.remembered(("together", scope), lambda: _count_together(cube, scope))
    return found


def _count_together(cube: GenreCube, scope: PairScope) -> _Together:
    album_tracks: dict[str, list[frozenset[str]]] = defaultdict(list)
    units: list[frozenset[str]]
    # One set per distinct stored value (a few thousand), shared by its tracks.
    sets: dict[int, frozenset[str]] = {}
    track_keys = [
        sets.get(id(found)) or sets.setdefault(id(found), frozenset(p.key for p in found.places))
        for found in cube.genres
    ]
    if scope == "track":
        units = [keys for keys in track_keys if keys]
    else:
        for index, keys in enumerate(track_keys):
            album = cube.album[index]
            if album is not None:
                album_tracks[album].append(keys)
        units = []
    album_genres = {album: frozenset().union(*tracks) for album, tracks in album_tracks.items()}
    if scope == "album":
        units = [keys for keys in album_genres.values() if keys]
    size: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    for keys in paced(units):
        size.update(keys)
        if len(keys) > 1:
            ordered = sorted(keys)
            for first_index, first in enumerate(ordered):
                for second in ordered[first_index + 1 :]:
                    pairs[(first, second)] += 1
    by_genre: dict[str, set[str]] = defaultdict(set)
    for album, keys in album_genres.items():
        for key in keys:
            by_genre[key].add(album)
    return _Together(
        size,
        pairs,
        len(units),
        album_genres,
        {album: tuple(tracks) for album, tracks in album_tracks.items()},
        {key: frozenset(albums) for key, albums in by_genre.items()},
    )


def _pair_album_tracks(
    counts: _Together, shown: Sequence[tuple[str, str, int, float]]
) -> dict[tuple[str, str], int]:
    """For an album-scope pair: the tracks of the albums with both genres that have either."""

    found: dict[tuple[str, str], int] = {}
    for first, second, _together_count, _lift in shown:
        albums = counts.by_genre.get(first, frozenset()) & counts.by_genre.get(second, frozenset())
        found[(first, second)] = sum(
            1
            for album in albums
            for keys in counts.album_tracks[album]
            if first in keys or second in keys
        )
    return found


# ---- taxonomy tree ----------------------------------------------------------------------------
def taxonomy(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    genres_per_family: int = 12,
    artists_per_genre: int = 5,
) -> GenreTaxonomyTree:
    counts, places = _genre_tracks(cube)
    labels = labels_of(cube)
    family_tracks: Counter[str] = Counter()
    for found in paced(cube.genres):
        for family in found.family_ids:
            family_tracks[family] += 1
    with_genre = sum(1 for found in cube.genres if found.places)
    artist_tracks: dict[str, Counter[str]] = defaultdict(Counter)
    spelled: dict[str, Counter[str]] = defaultdict(Counter)
    various = set(VARIOUS_ARTISTS)
    for index, found in paced(enumerate(cube.genres)):
        names = {}
        for key, name in (
            (cube.artist_key[index], cube.artist[index]),
            (cube.album_artist_key[index], cube.album_artist[index]),
        ):
            if key is not None and key not in various and name:
                names[key] = name
                spelled[key][name] += 1
        for place in found.places:
            for key in names:
                artist_tracks[place.key][key] += 1
    families: list[TaxonomyFamily] = []
    for item in cube.family_map.families:
        family = item.family_id
        if family == NO_GENRE_FAMILY or not family_tracks[family]:
            continue
        genres = sorted(
            (key for key, place in places.items() if place.family == family),
            key=lambda key: (-counts[key], key),
        )
        shown: list[TaxonomyGenre] = []
        for key in genres[: max(0, genres_per_family)]:
            artists = tuple(
                TaxonomyArtist(
                    spelled[artist].most_common(1)[0][0],
                    artist,
                    tracks,
                    figure_mark(
                        "lane",
                        artists=(spelled[artist].most_common(1)[0][0],),
                        matching="exact",
                        grouping="genre",
                        group=key,
                        **_rules(cube),
                    ),
                )
                for artist, tracks in sorted(
                    artist_tracks[key].items(), key=lambda item: (-item[1], item[0])
                )[: max(0, artists_per_genre)]
            )
            shown.append(
                TaxonomyGenre(
                    key,
                    labels.label(key),
                    counts[key],
                    counts[key] / family_tracks[family],
                    places[key].depth,
                    artists,
                    figure_mark("genre", genre=key, **_rules(cube)),
                )
            )
        families.append(
            TaxonomyFamily(
                family,
                item.label,
                family_tracks[family],
                family_tracks[family] / with_genre if with_genre else 0.0,
                tuple(shown),
                max(0, len(genres) - len(shown)),
                GenreMark("family", family=family, **_rules(cube)),
                item.order,
            )
        )
    return GenreTaxonomyTree(
        families=tuple(families),
        version=version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
        genre_families=cube.family_map.families,
    )


# ---- artists ----------------------------------------------------------------------------------
type _ArtistIndex = tuple[dict[str, Sequence[int]], dict[str, Counter[str]], dict[str, list[int]]]


def _artist_index(cube: GenreCube, matching: ArtistMatching) -> _ArtistIndex:
    found: _ArtistIndex = cube.remembered(
        ("artist index", matching), lambda: _index_artists(cube, matching)
    )
    return found


def tracks_of_artists(cube: GenreCube, names: Sequence[str], matching: ArtistMatching) -> list[int]:
    """The cube indexes of the tracks naming any of ``names`` (artist or album artist)."""

    tracks, _spellings, _roles = _artist_index(cube, matching)
    keys = {key for name in names if (key := artist_match_key(name, matching)) is not None}
    return sorted({index for key in keys for index in tracks.get(key, ())})


def _index_artists(cube: GenreCube, matching: ArtistMatching) -> _ArtistIndex:
    """Per artist key: the tracks naming it (artist or album artist, each track once), its
    spellings, and per key [as artist, as album artist]."""

    tracks: dict[str, list[int]] = defaultdict(list)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    roles: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for index in paced(range(len(cube))):
        found: set[str] = set()
        for role, name in enumerate((cube.artist[index], cube.album_artist[index])):
            key = artist_match_key(name, matching)
            if key is None:
                continue
            spellings[key][name or ""] += 1
            roles[key][role] += 1
            found.add(key)
        for key in found:
            tracks[key].append(index)
    # Tuples: the garbage collector stops walking them after its first look.
    return {key: tuple(found) for key, found in tracks.items()}, spellings, roles


def _artist_of(
    cube: GenreCube,
    key: str,
    indexes: Sequence[int],
    names: Counter[str],
    roles: Sequence[int],
    matching: ArtistMatching,
) -> ArtistMatch:
    name = names.most_common(1)[0][0]
    return ArtistMatch(
        key=key,
        name=name,
        spellings=tuple(spelling for spelling, _count in names.most_common()),
        tracks=len(indexes),
        albums=len({cube.album[index] for index in indexes} - {None}),
        as_artist=roles[0],
        as_album_artist=roles[1],
        mark=GenreMark("artists", artists=(name,), matching=matching, **_rules(cube)),
    )


def match_of(cube: GenreCube, name: str, matching: ArtistMatching) -> ArtistMatch | None:
    """The artist of this name (any spelling ``matching`` joins), or None."""

    key = artist_match_key(name, matching)
    tracks, spellings, roles = _artist_index(cube, matching)
    if key is None or key not in tracks:
        return None
    return _artist_of(cube, key, tracks[key], spellings[key], roles[key], matching)


def positions_of(cube: GenreCube) -> Mapping[int, int]:
    """Where each track id stands in the cube."""

    found: Mapping[int, int] = cube.remembered(
        ("track positions",), lambda: {track: index for index, track in enumerate(cube.ids)}
    )
    return found


def albums_of(cube: GenreCube) -> Mapping[str, tuple[int, ...]]:
    """The cube indexes of each album's tracks, by album key."""

    def build() -> Mapping[str, tuple[int, ...]]:
        albums: dict[str, list[int]] = defaultdict(list)
        for index, key in enumerate(cube.album):
            if key is not None:
                albums[key].append(index)
        return {key: tuple(indexes) for key, indexes in albums.items()}

    found: Mapping[str, tuple[int, ...]] = cube.remembered(("album tracks",), build)
    return found


# Quotes say nothing in a search, and the dashes and colons are written in several ways.
_SEARCH_MARKS: Final = str.maketrans(
    {
        **dict.fromkeys("'\"\u2018\u2019\u201b\u201c\u201d\u02bc\u00b4`"),
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"),
        "\u2236": ":",
    }
)


def search_key(text: str) -> str:
    """``text`` as a search compares it: without case, accents and quotes, one kind of dash."""

    low = text.translate(_SEARCH_MARKS).casefold()
    if low.isascii():
        return low
    parts = unicodedata.normalize("NFKD", low)
    return "".join(char for char in parts if not unicodedata.combining(char))


def title_rank(words: Sequence[str], title: str, by: str) -> int | None:
    """How well a title (of an album or song, ``by`` an artist) answers the words of a search,
    0 the best, or None. Every word is in the title or the artist's name, and at least one in the
    title: an artist's name alone does not list all the artist's music. All of them as
    ``search_key`` writes them."""

    low, artist = title, by
    if not words or not any(word in low for word in words):
        return None
    if not all(word in low or word in artist for word in words):
        return None
    text = " ".join(words)
    return 0 if low == text else 1 if low.startswith(text) else 2 if text in low else 3


def find_albums(cube: GenreCube, text: str, *, limit: int = 8) -> tuple[AlbumMatch, ...]:
    """The albums whose title answers ``text`` (``title_rank``), the closest titles first."""

    words = search_key(text).split()
    ranked: list[tuple[int, int, str, str, str]] = []
    for key, indexes in albums_of(cube).items():
        title = cube.album_title[indexes[0]] or ""
        by = cube.owner[indexes[0]] or ""
        rank = title_rank(words, search_key(title), search_key(by))
        if rank is not None:
            ranked.append((rank, -len(indexes), title, by, key))
    ranked.sort()
    return tuple(
        AlbumMatch(key, title, by, -count, GenreMark("album", album=key, **_rules(cube)))
        for _rank, count, title, by, key in ranked[: max(1, limit)]
    )


def find_artists(
    cube: GenreCube, text: str, *, limit: int = 20, matching: ArtistMatching = "variants"
) -> tuple[ArtistMatch, ...]:
    wanted = " ".join(text.split()).casefold()
    folded = " ".join(search_key(text).split())
    loose = artist_match_key(text, "variants") or ""
    tracks, spellings, roles = _artist_index(cube, matching)
    found: list[ArtistMatch] = []
    for key, indexes in tracks.items():
        names = spellings[key]
        if wanted and not (
            any(wanted in name.casefold() for name in names)
            or (loose and loose in key)
            or (folded and any(folded in search_key(name) for name in names))
        ):
            continue
        found.append(_artist_of(cube, key, indexes, names, roles[key], matching))
    found.sort(key=lambda item: (-item.tracks, item.name.casefold()))
    return tuple(found[: max(1, limit)])


def tempo_label(value: str) -> str:
    for key, label, _below in TEMPO_BANDS:
        if key == value:
            return label
    return UNKNOWN_LABEL


def _group_values(
    cube: GenreCube, index: int, grouping: LaneGrouping, facts: Mapping[str, str]
) -> tuple[str, ...]:
    found = cube.genres[index]
    if grouping == "family":
        return found.family_ids
    if grouping == "genre":
        return tuple(key for key, _weight in found.genres) or (UNKNOWN_GROUP,)
    if grouping == "style":
        styles = sorted({place.style for place in found.places if place.style is not None})
        return tuple(styles) or (UNKNOWN_GROUP,)
    return (facts.get(grouping, UNKNOWN_GROUP),)


def _group_label(cube: GenreCube, grouping: LaneGrouping, value: str, labels: GenreLabels) -> str:
    if value == UNKNOWN_GROUP and grouping != "family":
        return UNKNOWN_LABEL
    if grouping == "family":
        return _family_label(cube, value)
    if grouping in {"genre", "style"}:
        if grouping == "style":
            style = cube.family_map.styles.get(value)
            if style is not None:
                return style[0]
        return labels.label(value)
    if grouping == "tempo":
        return tempo_label(value)
    if grouping == "key":
        return value.upper() if len(value) <= 3 else smart_title(value)
    return value[:1].upper() + value[1:]


def _mix(
    weights: Mapping[str, float], tracks: Mapping[str, int], label: Mapping[str, str]
) -> tuple[MixShare, ...]:
    whole = sum(weights.values())
    return tuple(
        MixShare(key, label.get(key, key), amount, amount / whole if whole else 0.0, tracks[key])
        for key, amount in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    )


def evolution(
    cube: GenreCube,
    artists: Sequence[str],
    facts: Mapping[int, Mapping[str, object]],
    *,
    from_memory: bool = False,
    grouping: LaneGrouping = "genre",
    basis: DateBasis = "release",
    matching: ArtistMatching = "variants",
) -> ArtistEvolution:
    """The chosen artists' albums in release order. ``facts`` are the matched tracks' own facts
    (``reads``: title, disc, track number, cover, mood, tempo and key, by record id)."""

    names = tuple(dict.fromkeys(name.strip() for name in artists if name and name.strip()))
    keys = {key for name in names if (key := artist_match_key(name, matching)) is not None}
    tracks_of, spellings, roles = _artist_index(cube, matching)
    indexes = sorted({index for key in keys for index in tracks_of.get(key, ())})
    labels = labels_of(cube)
    if cube.span is not None and cube.span.basis != basis:
        raise ValueError("A figure's year and its year range's year must be the same.")
    years = cube.years(basis)
    rules = _rules(cube)
    matches = tuple(
        ArtistMatch(
            key=key,
            name=spellings[key].most_common(1)[0][0],
            spellings=tuple(spelling for spelling, _count in spellings[key].most_common()),
            tracks=len(tracks_of[key]),
            albums=len({cube.album[index] for index in tracks_of[key]} - {None}),
            as_artist=roles[key][0],
            as_album_artist=roles[key][1],
            mark=GenreMark(
                "artists",
                artists=(spellings[key].most_common(1)[0][0],),
                matching=matching,
                **rules,
            ),
        )
        for key in sorted(keys)
        if key in tracks_of
    )
    by_album: dict[str, list[int]] = defaultdict(list)
    loose: list[int] = []
    for index in indexes:
        album = cube.album[index]
        (loose if album is None else by_album[album]).append(index)

    def track(index: int, value: str) -> EvolutionTrack:
        own = facts.get(cube.ids[index], {})
        found = cube.genres[index]
        number = own.get("track_number")
        return EvolutionTrack(
            record_id=cube.ids[index],
            title=str(own.get("title") or ""),
            disc=int(own.get("disc") or 1),  # type: ignore[call-overload]
            track_number=int(number) if isinstance(number, int) else None,
            year=years[index],
            genres=tuple(found.spellings),
            family=found.family_ids[0] if found.family_ids else NO_GENRE_FAMILY,
            group=value,
        )

    def ordered(group: Sequence[int]) -> list[int]:
        def sort_key(index: int) -> tuple[int, int, int]:
            own = facts.get(cube.ids[index], {})
            number = own.get("track_number")
            disc = own.get("disc")
            return (
                int(disc) if isinstance(disc, int) else 1,
                int(number) if isinstance(number, int) else 1_000_000,
                cube.ids[index],
            )

        return sorted(group, key=sort_key)

    def groups_of(group: Sequence[int], album: str) -> tuple[EvolutionGroup, ...]:
        found: dict[str, list[int]] = defaultdict(list)
        for index in ordered(group):
            own = {name: str(value) for name, value in facts.get(cube.ids[index], {}).items()}
            for value in _group_values(cube, index, grouping, own):
                found[value].append(index)
        return tuple(
            EvolutionGroup(
                value,
                _group_label(cube, grouping, value, labels),
                tuple(track(index, value) for index in members),
                figure_mark(
                    "lane",
                    artists=names,
                    matching=matching,
                    grouping=grouping,
                    group=value,
                    album=album,
                    **rules,
                ),
            )
            for value, members in sorted(found.items(), key=lambda item: (-len(item[1]), item[0]))
        )

    albums: list[EvolutionAlbum] = []
    lane_albums: dict[str, Counter[str]] = defaultdict(Counter)
    lane_tracks: dict[str, set[int]] = defaultdict(set)
    for album, members in by_album.items():
        album_years = [year for index in members if (year := years[index]) is not None]
        family_weights: dict[str, float] = defaultdict(float)
        family_count: Counter[str] = Counter()
        genre_weights: dict[str, float] = defaultdict(float)
        genre_count: Counter[str] = Counter()
        moods: Counter[str] = Counter()
        for index in members:
            found = cube.genres[index]
            for family, weight in found.families:
                family_weights[family] += weight / SCALE
                family_count[family] += 1
            for key, weight in found.genres:
                genre_weights[key] += weight / SCALE
                genre_count[key] += 1
            moods[str(facts.get(cube.ids[index], {}).get("mood") or UNKNOWN_GROUP)] += 1
        cover = next(
            (
                cube.ids[index]
                for index in ordered(members)
                if int(facts.get(cube.ids[index], {}).get("artwork") or 0) > 0  # type: ignore[call-overload]
            ),
            None,
        )
        titles = Counter(title for index in members if (title := cube.album_title[index]))
        owners = Counter(owner for index in members if (owner := cube.owner[index]))
        groups = groups_of(members, album)
        for group in groups:
            lane_albums[group.value][album] += len(group.tracks)
            lane_tracks[group.value].update(item.record_id for item in group.tracks)
        family_labels = {family: _family_label(cube, family) for family in family_weights}
        genre_labels = {key: labels.label(key) for key in genre_weights}
        albums.append(
            EvolutionAlbum(
                album_key=album,
                title=titles.most_common(1)[0][0] if titles else "",
                owner=owners.most_common(1)[0][0] if owners else "",
                year=min(album_years) if album_years else None,
                cover_record_id=cover,
                tracks=len(members),
                families=_mix(family_weights, family_count, family_labels),
                genres=_mix(genre_weights, genre_count, genre_labels),
                moods=_mix(
                    {mood: float(count) for mood, count in moods.items()},
                    moods,
                    {mood: _group_label(cube, "mood", mood, labels) for mood in moods},
                ),
                groups=groups,
                mark=GenreMark("album", album=album, artists=names, matching=matching, **rules),
            )
        )
    albums.sort(
        key=lambda item: (item.year is None, item.year or 0, item.title.casefold(), item.album_key)
    )
    loose_groups = groups_of(loose, NO_ALBUM_KEY) if loose else ()
    for group in loose_groups:
        lane_tracks[group.value].update(item.record_id for item in group.tracks)
    lanes = tuple(
        EvolutionLane(
            value,
            _group_label(cube, grouping, value, labels),
            dict(lane_albums.get(value, {})),
            len(found),
            figure_mark(
                "lane", artists=names, matching=matching, grouping=grouping, group=value, **rules
            ),
        )
        for value, found in sorted(lane_tracks.items(), key=lambda item: (-len(item[1]), item[0]))
    )
    return ArtistEvolution(
        artists=matches,
        grouping=grouping,
        basis=basis,
        matching=matching,
        albums=tuple(albums),
        loose_tracks=loose_groups,
        lanes=lanes,
        tracks=len(indexes),
        mark=GenreMark("artists", artists=names, matching=matching, **rules) if names else None,
        families=cube.family_map.families,
        version=version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
    )


__all__ = [
    "GenreLabels",
    "evolution",
    "family_key",
    "find_artists",
    "flow_members",
    "flows",
    "graph",
    "mark_rules",
    "overview",
    "period_of",
    "series",
    "smart_title",
    "span_periods",
    "taxonomy",
    "tempo_label",
    "version_of",
    "with_measured",
]
