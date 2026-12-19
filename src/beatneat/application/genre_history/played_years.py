"""Genres over time (0.8.64): what you played each year against what you own, and Played in.

``played_by_year`` places every play at the year it was played (local time) and gives each
family's (or one family's genres') share of that year's plays, beside its share of the tracks
you own. Only Plex keeps dates (its play history, ``plays.PlexPlays.read_dated``): JRiver and
Kodi keep totals, and the owner's Plex plays from before Plex kept history have no date, so
those plays are counted under **No dates** and never spread across years.

The plays per track are the same as Owned and played's (``boards.owned_played``): each source's
plays combined by the ``genres_over_time_plays`` setting. Under ``sum`` (and ``per_source``) a
track's dated Plex plays go to their years and the rest of its plays (the undated Plex plays,
JRiver's and Kodi's) to No dates; under ``highest`` the track counts the source with the most
plays (the first one on a tie): Plex's dated plays and the rest under No dates, or the other
program's plays under No dates. Either way a track's years and No dates add up to its plays in
Owned and played.

**One index.** :func:`played_index` counts each track's plays that way once per figure's
sources (remembered with the shared read): its dated plays by year and its plays without a
date. By year played, the series by the year played (``figures.series`` with the basis
``played``, the Year choice's **Played in**), the years strip and the marks by the year played
all count from it, so their numbers agree.

**One copy.** A source with dates gives its plays in all and by year from one read
(``read_dated``), so a newer Plex read published meanwhile can't mix one read's totals with
another's dates; the sources without dates come from the shared read as before.

**A year range.** A range of years played (``YearSpan`` with the basis ``played``) keeps the
plays of those years only: the plays without a date are in no range, so they are left out (the
note says so). A range of the tracks' own years is the caller's: it counts from the shared read
cut to those tracks (``GenreCube.within``), every year played.

**Marks.** Each year's bar of a family (or genre), and its No dates bar, has a mark of kind
``played`` and the exact tracks it counted (``track_ids``): the Library lists those tracks for
it (the plays live outside the database, so the mark alone can't name them; ``played_tracks``
counts them again for a mark that arrives without them). A mark by the year played (a series'
cell, period, folded cell or row under Played in) has its tracks counted again from the index
(:func:`tracks_played`): the tracks with a dated play in its years; the Library keeps those of
its genre part.

Read-only: it counts from the shared read (``cube``) and the plays copies.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from beatneat.application.genre_history import boards, figures
from beatneat.application.genre_history.cube import GenreCube, not_remembered, paced
from beatneat.application.genre_history.families import SCALE
from beatneat.application.genre_history.models import (
    GenreDataVersion,
    GenreFamily,
    PlaysSourceInfo,
    SeriesLevel,
)
from beatneat.application.genre_history.plays import (
    DatedPlays,
    PlaysSource,
    PlexPlays,
    SourcePlays,
    source_info,
    unread_info,
    unread_note,
    unreadable_key,
)
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import (
    PLAYED_BASIS,
    PLAYS_RULES,
    UNKNOWN_PERIOD,
    GenreMark,
    PlaysRule,
    YearSpan,
    figure_mark,
)


@dataclass(frozen=True, slots=True)
class PlayedYearCell:
    """One family's (or genre's) plays in one year and its share of that year's plays."""

    year: int
    key: str
    plays: float
    share: float
    mark: GenreMark | None = None
    track_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class PlayedYearRow:
    """One family (or genre): its share of the tracks you own, its plays without a date and the
    mark that opens its tracks."""

    key: str
    label: str
    tracks: float
    track_share: float
    track_count: int
    undated: float
    mark: GenreMark | None
    undated_mark: GenreMark | None = None
    undated_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class PlayedByYear:
    """What you played each year (``years``, ascending; ``cells``) against what you own
    (``rows``: each key's share of the tracks), with the plays that have no date per key
    (``rows[].undated``) and in all (``undated``). ``dated_by_source`` and
    ``undated_by_source`` split each source's plays; ``sources`` are their totals as Owned and
    played reports them. ``span``: the year range it was counted in (of years played, or of the
    tracks' own years), else None."""

    level: SeriesLevel
    family: str | None
    years: tuple[int, ...]
    rows: tuple[PlayedYearRow, ...]
    cells: tuple[PlayedYearCell, ...]
    year_totals: Mapping[int, float]
    plays: float
    undated: float
    tracks: float
    sources: tuple[PlaysSourceInfo, ...]
    dated_by_source: Mapping[str, float]
    undated_by_source: Mapping[str, float]
    combine: str
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    note: str = ""
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    span: YearSpan | None = None
    period_note: str = ""


@dataclass(frozen=True, slots=True)
class PlayedTrack:
    """One track's counted plays: its dated plays by year, its plays without a date, and each
    counted source's part (source, dated, without a date)."""

    years: Mapping[int, int]
    undated: int
    parts: tuple[tuple[str, int, int], ...]


@dataclass(frozen=True, slots=True)
class PlayedIndex:
    """Each track's counted plays by its position in the cube (only the tracks with plays; see
    the module), what each source holds, the source the dates come from (Plex), whose Plex
    plays count (None: everyone) and whether a source's dates could not be read. 0.8.64
    (review T1016d): ``plays_key``, the copies it was read from (``GenreCube.plays_key``, the
    same before and after the read; None: a copy was published while it was read, or could
    not be named)."""

    tracks: Mapping[int, PlayedTrack]
    sources: tuple[PlaysSourceInfo, ...]
    dated_source: str | None
    account: str | None
    failed: bool = False
    plays_key: tuple[object, ...] | None = None
    source_values: Mapping[str, list[int]] = field(default_factory=dict, repr=False)

    def years_in(self, position: int, span: YearSpan | None) -> dict[int, int]:
        """A track's dated plays by year (inside ``span`` when given)."""

        found = self.tracks.get(position)
        if found is None:
            return {}
        if span is None:
            return dict(found.years)
        return {year: plays for year, plays in found.years.items() if span.contains(year)}


def _dated(
    cube: GenreCube, sources: Sequence[PlaysSource]
) -> tuple[dict[str, DatedPlays], frozenset[str]]:
    """Each source's plays by year and in all per track id, from one read (only Plex has
    dates), and the sources whose dates could not be read (the figure is then not remembered,
    and their totals come from the shared read)."""

    factory = getattr(cube, "_factory", None)
    found: dict[str, DatedPlays] = {}
    failed: set[str] = set()
    for source in sources:
        reader = getattr(source, "read_dated", None)
        if not callable(reader) or factory is None:
            continue
        try:
            found[source.source] = reader(factory, cube.ids)
        except Exception:  # dates that cannot be read now: counted as no dates, read again
            failed.add(source.source)
    return found, frozenset(failed)


def _source_plays(
    cube: GenreCube,
    sources: Sequence[PlaysSource],
    dated: Mapping[str, DatedPlays],
    undated: Collection[str] = (),
) -> tuple[dict[str, list[int]], tuple[PlaysSourceInfo, ...]]:
    """Each source's plays per track (aligned with ``cube.ids``) and what it holds: a source
    with dates from its dated read, the others from the shared read. 0.8.64 (review T1016g):
    a source whose dates could not be read (``undated``) says its plays could not be read
    (``unreadable``): every figure by the year played counts their dates."""

    plain = [source for source in sources if source.source not in dated]
    shared, shared_infos = cube.plays(plain)
    infos_of = {info.source: info for info in shared_infos}
    found: dict[str, list[int]] = {}
    infos: list[PlaysSourceInfo] = []
    for source in sources:
        read = dated.get(source.source)
        if read is None:
            found[source.source] = shared[source.source]
            info = infos_of[source.source]
            infos.append(unread_info(info) if source.source in undated else info)
            continue
        values = [int(read.plays.get(record, 0)) for record in cube.ids]
        found[source.source] = values
        infos.append(source_info(source, values, SourcePlays(read.plays, read.read_at, read.note)))
    return found, tuple(infos)


def since_of(sources: Sequence[PlaysSource]) -> int | None:
    """The first moment whose plays count (Unix seconds), or None for all time."""

    return next((source.since for source in sources if isinstance(source, PlexPlays)), None)


def account_of(sources: Sequence[PlaysSource]) -> str | None:
    """Whose Plex plays the figure counts (None: everyone)."""

    for source in sources:
        account = getattr(source, "account", None)
        if source.source == "plex" and isinstance(account, str) and account.strip():
            return account.strip()
    return None


def _not_remembered() -> None:
    """The figure being counted is not remembered (a source's dates could not be read)."""

    not_remembered()


def played_index(cube: GenreCube, sources: Sequence[PlaysSource]) -> PlayedIndex:
    """Each track's counted plays (see the module), remembered with ``cube`` per sources and
    their copies (a newer Plex read, another account or another combine rule is another
    index). 0.8.64 (review T1016d): remembered only under the copies it was read from (named
    the same before and after the read); one read while a copy was published is not kept,
    and the figure counted from it neither. Review T1016e: nor one read while a copy could not
    be named (its version unreadable): that is no identity, so the next figure reads again."""

    return _index_for_copy(cube, sources, cube.plays_key(sources))


def _index_for_copy(
    cube: GenreCube, sources: Sequence[PlaysSource], copies: tuple[object, ...]
) -> PlayedIndex:
    key = ("played index", copies, cube.rules.plays)

    def count() -> PlayedIndex:
        root = cube.root
        if root is not cube:
            whole = _index_for_copy(root, sources, copies)
            values = {
                name: cube._cut_values(column) for name, column in whole.source_values.items()
            }
            infos = tuple(
                replace(
                    info,
                    tracks=sum(n > 0 for n in values[info.source]),
                    plays=sum(values[info.source]),
                )
                for info in whole.sources
            )
            tracks = {
                i: row
                for i, position in enumerate(cube._positions)
                if (row := whole.tracks.get(position)) is not None
            }
            return replace(whole, tracks=tracks, sources=infos, source_values=values)
        index = _count_index(cube, sources)
        if unreadable_key(copies) or cube.plays_key(sources) != copies:
            _not_remembered()
            return replace(index, plays_key=None)
        for source, version, info in zip(sources, copies, index.sources, strict=True):
            if (
                info.source == index.dated_source
                and isinstance(version, tuple)
                and not index.failed
            ):
                cube.keep_totals(
                    source,
                    version[1],
                    index.source_values[info.source],
                    SourcePlays({}, info.read_at, info.note),
                )
        return replace(index, plays_key=copies)

    found: PlayedIndex = cube.remembered(key, count)
    if found.failed or found.plays_key is None:
        _not_remembered()
    return found


def _count_index(cube: GenreCube, sources: Sequence[PlaysSource]) -> PlayedIndex:
    dated, undated = _dated(cube, sources)
    source_plays, infos = _source_plays(cube, sources, dated, undated)
    failed = bool(undated)
    if failed:
        _not_remembered()
    combine = cube.rules.plays
    order = list(source_plays)
    active = sorted(
        {index for values in source_plays.values() for index, value in enumerate(values) if value}
    )
    tracks: dict[int, PlayedTrack] = {}
    for index in paced(active):
        record = cube.ids[index]
        if len(order) == 1:
            # One program needs no choice between sources. Keep its per-year mapping when
            # it fits the total, otherwise use the same bounded allocation as several sources.
            program = order[0]
            total = source_plays[program][index]
            read = dated.get(program)
            dates = read.years.get(record, {}) if read is not None else {}
            placed = sum(dates.values())
            if placed <= total and min(dates.values(), default=1) > 0:
                tracks[index] = PlayedTrack(
                    dates, total - placed, ((program, placed, total - placed),)
                )
                continue
        years: Counter[int] = Counter()
        rest = 0
        parts: list[tuple[str, int, int]] = []
        for source, total in _counted(order, source_plays, index, combine):
            known = dated.get(source)
            per_year = known.years.get(record, {}) if known is not None else {}
            placed = 0
            for year, plays in sorted(per_year.items()):
                take = min(int(plays), total - placed)
                if take <= 0:
                    break
                years[year] += take
                placed += take
            parts.append((source, placed, total - placed))
            rest += total - placed
        if years or rest:
            tracks[index] = PlayedTrack(dict(years), rest, tuple(parts))
    return PlayedIndex(
        tracks,
        infos,
        next((source for source in order if source in dated), None),
        account_of(sources),
        failed or any(info.unreadable for info in infos),
        source_values=source_plays,
    )


def mark_years(mark: GenreMark) -> tuple[frozenset[int] | None, bool]:
    """The years played a mark by the year played stands for (None: every year) and whether
    it is the plays without a date (its period ``unknown``)."""

    if mark.period == UNKNOWN_PERIOD:
        return frozenset(), True
    years: frozenset[int] | None = None
    if mark.period is not None and mark.grain is not None:
        start = int(mark.period)
        years = frozenset(range(start, start + (10 if mark.grain == "decade" else 1)))
    span = mark.span
    if span is not None:
        inside = frozenset(range(span.first, span.last + 1))
        years = inside if years is None else years & inside
    return years, False


def tracks_played(
    cube: GenreCube, index: PlayedIndex, years: Collection[int] | None, undated: bool = False
) -> tuple[int, ...]:
    """The tracks (record ids) with a dated play in ``years`` (None: any year), or with plays
    without a date (``undated``)."""

    if undated:
        found = [cube.ids[position] for position, item in index.tracks.items() if item.undated]
    else:
        wanted = None if years is None else set(years)
        found = [
            cube.ids[position]
            for position, item in index.tracks.items()
            if item.years and (wanted is None or not wanted.isdisjoint(item.years))
        ]
    return tuple(sorted(found))


def ranged_sources(index: PlayedIndex, span: YearSpan | None) -> tuple[PlaysSourceInfo, ...]:
    """What each source holds inside a range of years played (only the source with dates has
    plays in one)."""

    if span is None or span.basis != PLAYED_BASIS:
        return index.sources
    plays = tracks = 0
    for position in index.tracks:
        inside = sum(index.years_in(position, span).values())
        plays += inside
        tracks += 1 if inside else 0
    return tuple(
        replace(
            info,
            tracks=tracks if info.source == index.dated_source else 0,
            plays=plays if info.source == index.dated_source else 0,
        )
        for info in index.sources
    )


def plays_rule(cube: GenreCube) -> PlaysRule:
    found: PlaysRule = next((rule for rule in PLAYS_RULES if rule == cube.rules.plays), "sum")
    return found


def played_mark(
    cube: GenreCube,
    level: SeriesLevel,
    family: str | None,
    key: str,
    period: str,
    account: str | None,
    since: int | None = None,
) -> GenreMark | None:
    """The mark of one bar: ``key``'s plays in ``period`` (a year, or ``UNKNOWN_PERIOD``
    for the plays without a date); with the range of the tracks' own years the figure was
    counted in (the plays without a date too: their tracks are of that range)."""

    rules = figures.mark_rules(cube)
    if since is not None:
        rules["plays_since"] = since
    if level == "family":
        return GenreMark(
            "played",
            family=key,
            grain="year",
            period=period,
            account=account,
            plays=plays_rule(cube),
            **rules,
        )
    return figure_mark(
        "played",
        family=family,
        genre=key,
        grain="year",
        period=period,
        account=account,
        plays=plays_rule(cube),
        **rules,
    )


def played_by_year(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    level: SeriesLevel = "family",
    family: str | None = None,
    plays_sources: Sequence[PlaysSource] = (),
    span: YearSpan | None = None,
) -> PlayedByYear:
    """See the module. ``span``: a range of years played (the basis ``played``); a range of the
    tracks' own years comes as ``cube`` (``GenreCube.within``)."""

    if span is not None and span.basis != PLAYED_BASIS:
        raise ValueError("A range of the tracks' own years comes as their cube.")
    index = played_index(cube, plays_sources)
    account = index.account
    since = since_of(plays_sources)
    combine = cube.rules.plays
    owned: dict[str, float] = defaultdict(float)
    counts: Counter[str] = Counter()
    by_year: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    undated: dict[str, float] = defaultdict(float)
    played_ids: dict[tuple[int, str], list[int]] = defaultdict(list)
    undated_ids: dict[str, list[int]] = defaultdict(list)
    dated_by_source: dict[str, float] = defaultdict(float)
    undated_by_source: dict[str, float] = defaultdict(float)
    for position in paced(range(len(cube))):
        weights = boards._weights(cube, position, level, family)
        if not weights:
            continue
        record = cube.ids[position]
        item = index.tracks.get(position)
        years = index.years_in(position, span)
        rest = 0 if item is None or span is not None else item.undated
        if item is not None:
            for source, placed, without in item.parts:
                if span is None:
                    if placed:
                        dated_by_source[source] += placed
                    if without:
                        undated_by_source[source] += without
                elif placed and years:
                    dated_by_source[source] += sum(years.values())
        for key, weight in weights:
            share = weight / SCALE
            owned[key] += share
            counts[key] += 1
            for year, plays in years.items():
                by_year[year][key] += plays * share
                played_ids[(year, key)].append(record)
            if rest:
                undated[key] += rest * share
                undated_ids[key].append(record)
    tracks_total = sum(owned.values())
    family_order = cube.family_map.order
    keys = sorted(
        owned,
        key=lambda key: (
            (family_order.get(key, 999), key) if level == "family" else (-owned[key], key)
        ),
    )
    year_totals = {year: sum(values.values()) for year, values in by_year.items()}
    cells = tuple(
        PlayedYearCell(
            year,
            key,
            by_year[year][key],
            by_year[year][key] / year_totals[year] if year_totals[year] else 0.0,
            played_mark(cube, level, family, key, str(year), account, since),
            tuple(sorted(played_ids[(year, key)])),
        )
        for year in sorted(by_year)
        for key in keys
        if by_year[year].get(key)
    )
    rows = tuple(
        PlayedYearRow(
            key=key,
            label=boards._label(cube, level, key),
            tracks=owned[key],
            track_share=owned[key] / tracks_total if tracks_total else 0.0,
            track_count=counts[key],
            undated=undated.get(key, 0.0),
            mark=boards._key_mark(cube, level, key),
            undated_mark=(
                played_mark(cube, level, family, key, UNKNOWN_PERIOD, account)
                if undated_ids.get(key)
                else None
            ),
            undated_ids=tuple(sorted(undated_ids.get(key, ()))),
        )
        for key in keys
    )
    dated_total = sum(year_totals.values())
    undated_total = sum(undated.values())
    infos = ranged_sources(index, span)
    return PlayedByYear(
        level=level,
        family=family,
        years=tuple(sorted(by_year)),
        rows=rows,
        cells=cells,
        year_totals=year_totals,
        plays=dated_total + undated_total,
        undated=undated_total,
        tracks=tracks_total,
        sources=infos,
        dated_by_source=dict(dated_by_source),
        undated_by_source=dict(undated_by_source),
        combine=combine,
        families=cube.family_map.families,
        version=figures.version_of(cube, from_memory),
        note=_note(dated_total, undated_total, infos, undated_by_source, index.failed, span),
        filters=cube.filters,
        span=span if span is not None else cube.span,
    )


def _counted(
    order: Sequence[str], source_plays: Mapping[str, Sequence[int]], index: int, combine: str
) -> list[tuple[str, int]]:
    """The sources whose plays a track counts, with their plays (see the module)."""

    values = [(source, int(source_plays[source][index])) for source in order]
    if combine == "highest":
        best = max((plays for _source, plays in values), default=0)
        winner = next((item for item in values if item[1] == best and best > 0), None)
        return [winner] if winner is not None else []
    return [item for item in values if item[1] > 0]


def range_note(span: YearSpan) -> str:
    """What a range of years played leaves out."""

    return (
        f"Only the plays of {span.text()} are counted; plays without a date are in no year range."
    )


def _note(
    dated: float,
    undated: float,
    infos: Sequence[PlaysSourceInfo],
    undated_by_source: Mapping[str, float],
    failed: bool,
    span: YearSpan | None = None,
) -> str:
    words: list[str] = []
    if span is not None:
        words.append(range_note(span))
    # 0.8.64 (reviews T1016f, T1016g): plays (or dates) that could not be read are said so,
    # never "none read" nor "no plays have a date".
    unread = unread_note(infos)
    if unread:
        words.append(unread)
        return " ".join(words)
    if not dated and not undated:
        if span is not None:
            words.append(f"No plays have a date in {span.text()}.")
            return " ".join(words)
        return "No plays have been read from Plex, JRiver or Kodi for this Library yet."
    if undated:
        labels = {info.source: info.label for info in infos}
        parts = [
            f"{labels.get(source, source)} {plays:,.0f}"
            for source, plays in undated_by_source.items()
            if plays
        ]
        words.append(
            f"{undated:,.0f} plays have no date ({', '.join(parts)}) and are shown under No "
            "dates: JRiver and Kodi keep totals only, and Plex has no date for your plays from "
            "before it started keeping history."
        )
    if failed:
        words.append("Plex's dates could not be read just now; they are read again next time.")
    return " ".join(words)


__all__ = [
    "PlayedByYear",
    "PlayedIndex",
    "PlayedTrack",
    "PlayedYearCell",
    "PlayedYearRow",
    "mark_years",
    "played_by_year",
    "played_index",
    "played_mark",
    "plays_rule",
    "range_note",
    "ranged_sources",
    "tracks_played",
]
