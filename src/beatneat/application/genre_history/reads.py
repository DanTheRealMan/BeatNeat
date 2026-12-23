"""Genres over time: the reads the views call (off the GUI thread) and the operations wrap.

Each read takes the application's session factory and returns one frozen figure of
``models``. They share one read of the Library's tracks (``cube.read_cube``), remembered per
database while its change generations and the settings that shape the counts stay the same, so
a view switching measure, grain or basis answers from memory (well under a second). The first
read of a database scans its tracks once (1 to 2 s for 150,000 tracks).

``selection`` turns marks into the Library drill-down (the 0.8.61 mechanism of the Analytics
charts) and counts its tracks with the Library's own count, so "Show N tracks" opens exactly N.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history import boards, figures, played_years
from beatneat.application.genre_history.cube import (
    CubeRules,
    GenreCube,
    check_snapshot,
    configure_store,
    consistent,
    not_remembered,
    read_cube,
    read_rules,
)
from beatneat.application.genre_history.families import (
    bundled_family_map,
    bundled_relations,
)
from beatneat.application.genre_history.models import (
    ArtistComparison,
    ArtistEvolution,
    ArtistFingerprint,
    ArtistFingerprints,
    ArtistMatch,
    FactGrid,
    FlowMembers,
    GenreDataVersion,
    GenreFlows,
    GenreGraph,
    GenreLifecycles,
    GenreMark,
    GenreOverview,
    GenreSelection,
    GenreSeries,
    GenreTaxonomyTree,
    GenreYears,
    GraphLimits,
    Measure,
    MusicMatches,
    OwnedPlayed,
    PlayPeriod,
    PlaysSourceInfo,
    SeriesLevel,
    SongMatch,
)
from beatneat.application.genre_history.played_years import PlayedByYear
from beatneat.application.genre_history.plays import (
    PlaysSource,
    PlaysUnreadable,
    period_note,
    plays_sources,
    recent_plays_sources,
    unread_names,
)
from beatneat.application.library_analytics import _begin_read, junk_genres_in
from beatneat.application.library_statistics import library_filter
from beatneat.application.parallel_work import WorkerPool
from beatneat.db import sqlite_library
from beatneat.db.analytics_expressions import disc_key
from beatneat.db.genre_history_expressions import key_value, mood_value, tempo_value
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.analytics import (
    MAX_FACETS,
    AnalyticsFilters,
    AnalyticsSlice,
    played_from_drill,
)
from beatneat.domain.genre_fingerprints import FingerprintPin, FingerprintSort, likeness_pct
from beatneat.domain.genre_marks import (
    ANY_PERIOD,
    MAX_MARK_ARTISTS,
    PLAYED_BASIS,
    UNKNOWN_PERIOD,
    ArtistMatching,
    DateBasis,
    FlowUnit,
    Grain,
    LaneGrouping,
    PairScope,
    YearSpan,
    released_words,
)
from beatneat.domain.library import InventoryFilter

type Factory = sessionmaker[Session]
_CHUNK: Final = 900
MAX_ARTIST_RESULTS: Final = 200
# How many artists, albums and songs a search of the whole library lists, each.
MUSIC_MATCHES: Final = 8
MAX_PINS: Final = 24


def _cube(
    factory: Factory,
    filters: AnalyticsFilters | None,
    rules: CubeRules | None,
) -> tuple[GenreCube, bool]:
    return read_cube(factory, filters=filters, rules=rules)


def default_plays_sources(
    factory: Factory, data_dir: Path | None, account: str | None = None
) -> tuple[PlaysSource, ...]:
    """The plays sources of this Library: Plex (its plays cache is in the app's ``data_dir``;
    the desktop's ``MainWindow._data_dir``, the service's ``paths.data_dir``) when it is set
    up, and JRiver and Kodi when their daily copies exist. ``account`` (0.8.64): whose Plex
    plays ("" for everyone, else one account's name); None takes the
    ``genres_over_time_plays_account`` setting."""

    with factory() as session:
        try:
            settings: object = UserSettingsRepository(session).load()
        except ValueError:
            # 0.8.63 (T1002): no connection is known, so no media server's copy counts;
            # the figures say so (plays_settings_problem).
            return ()
    return plays_sources(settings, data_dir, account)


def plays_settings_problem(factory: Factory) -> str:
    """A sentence for a plays figure when the saved settings cannot be read (then no
    program's plays are counted, ``default_plays_sources``), else ""."""

    with factory() as session:
        try:
            UserSettingsRepository(session).load()
        except ValueError as error:
            reason = " ".join(str(error).split())[:160]
            return (
                "The saved settings could not be read, so no plays from Plex, JRiver or "
                f"Kodi are counted: {reason}"
            )
    return ""


def _with_settings_problem[Figure](found: Figure, factory: Factory) -> Figure:
    """``found`` with the settings problem in its note, when there is one."""

    problem = plays_settings_problem(factory)
    if not problem:
        return found
    note = str(getattr(found, "note", "") or "")
    return cast(Figure, replace(cast(Any, found), note=f"{note} {problem}".strip()))


def _sources(factory: Factory, given: Sequence[PlaysSource] | None) -> tuple[PlaysSource, ...]:
    return tuple(given) if given is not None else default_plays_sources(factory, None)


def _figure(
    cube: GenreCube, remembered: bool, key: tuple[object, ...], compute: Callable[[], Any]
) -> Any:
    """A figure of ``cube``, remembered with it: the second same read answers from memory."""

    computed: list[bool] = []

    def count() -> Any:
        computed.append(True)
        return compute()

    found = cube.remembered(key, count)
    if remembered or not computed:
        return replace(found, version=figures.version_of(cube, True))
    return found


def _figure_with(
    cube: GenreCube,
    remembered: bool,
    key: tuple[object, ...],
    compute: Callable[[], tuple[Any, Any]],
) -> tuple[Any, Any]:
    """0.8.64 (review T1016d): :func:`_figure` for a figure computed with a value that belongs
    to it (a range's count): both are remembered in one entry, under one rule."""

    computed: list[bool] = []

    def count() -> tuple[Any, Any]:
        computed.append(True)
        return compute()

    found, extra = cube.remembered(key, count)
    if remembered or not computed:
        found = replace(found, version=figures.version_of(cube, True))
    return found, extra


def _basis_of(cube: GenreCube, basis: DateBasis | None, span: YearSpan | None) -> DateBasis:
    """The year a figure places tracks by: its year range's (0.8.64; another ``basis`` beside
    it is refused), else ``basis``, else the settings' year."""

    if span is not None:
        if basis is not None and basis != span.basis:
            raise ValueError("basis must be the year range's own year.")
        return span.basis
    return basis or cube.rules.basis


def _check_span(span: object) -> YearSpan | None:
    if span is not None and not isinstance(span, YearSpan):
        raise TypeError("span must be a YearSpan.")
    return span


def _track_years(what: str, span: object, basis: DateBasis | None = None) -> YearSpan | None:
    """0.8.64: ``span`` for a figure that counts each track by its own year: Played in (the
    year each play was played) is refused with a sentence."""

    checked = _check_span(span)
    if basis == PLAYED_BASIS or (checked is not None and checked.basis == PLAYED_BASIS):
        raise ValueError(
            f"{what} counts each track by its own year, so Played in (the year each play was "
            "played) doesn't apply to it."
        )
    return checked


def played_in_problem(sources: Sequence[PlaysSource]) -> str:
    """0.8.64: why Played in can't place plays at the years they were played with these
    plays sources (only Plex keeps dates), else "". Raises ``PlexPlaysUnreadable`` when the
    Plex plays cache can't be read just now (review T1016e: that is not "not read yet"; the
    Genre explorer says the plays' dates could not be read)."""

    from beatneat.application.genre_history.plays import PlexPlays
    from beatneat.db.plex_plays import PlexPlaysStore

    plex = next((source for source in sources if isinstance(source, PlexPlays)), None)
    if plex is None:
        return "Plex isn't set up, so no plays have a date: JRiver and Kodi keep totals only."
    read = PlexPlaysStore(plex.data_dir).published(plex.configuration)
    if read is None:
        return (
            "Plex plays have not been read yet. Read them from Plex in Owned and played, then "
            "Played in can place each play at its year."
        )
    if not read.history_read:
        return (
            "Plex didn't share its play history at the last read, so plays have no dates "
            "(only the account BeatNeat signs in with is counted, without years)."
        )
    return ""


def plays_identity(factory: Factory, sources: Sequence[PlaysSource]) -> tuple[object, ...]:
    """0.8.64: which copy of its plays each source reads now (a newer Plex read, another
    daily copy), as the figures of those plays are remembered: when it moves, they count the
    plays again."""

    from beatneat.application.genre_history.plays import source_version

    return tuple((source.source, source_version(source, factory)) for source in sources)


@consistent
def read_series(
    factory: Factory,
    *,
    level: SeriesLevel = "family",
    grain: Grain = "decade",
    measure: Measure = "tracks",
    basis: DateBasis | None = None,
    family: str | None = None,
    top: int = 12,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
    plays_source: str | None = None,
    named_families: int = 0,
    span: YearSpan | None = None,
    key_periods: Iterable[str] | None = None,
) -> GenreSeries:
    """Families (``level`` ``family``) or genres (``genre``; one ``family``'s when given, the
    largest ``top`` and the rest folded) per year or decade. With the plays ``measure``, the
    plays of ``plays_sources`` (``default_plays_sources``; JRiver and Kodi only when None),
    combined by the ``genres_over_time_plays`` setting, or one source's (``plays_source``).
    ``named_families`` (when above 0): only the map's first N families, or their genres, get
    series of their own; the others fold into Other (the views name only the coloured ones).
    The folded cells' mark (kind ``rest``) opens exactly the folded genres' tracks.

    0.8.64: ``span`` (the Genre explorer's year range, by its own basis) keeps the figure to
    those years: one period per year (or decade touched) of the range, counted from the
    remembered read without reading the tracks again; the tracks of an unknown year are still
    reported apart.

    0.8.64, Played in: the basis ``played`` (the plays ``measure`` only) places each play at the
    year it was played (``figures.series``); ``span`` is then a range of years played.
    ``key_periods`` (the selection panel's largest styles): the genres are ranked by their
    tracks in those periods first; under Played in each key's tracks (``key_tracks``) count
    the tracks played in them only, each once. The cells are the same."""

    if grain not in {"year", "decade"}:
        raise ValueError("grain must be year or decade.")
    if measure not in {"tracks", "albums", "artists", "plays"}:
        raise ValueError("measure must be tracks, albums, artists or plays.")
    span = _check_span(span)
    cube, remembered = _cube(factory, filters, rules)
    basis = _basis_of(cube, basis, span)
    if basis not in {"release", "original", "added", PLAYED_BASIS}:
        raise ValueError("basis must be release, original, added or played.")
    if basis == PLAYED_BASIS and measure != "plays":
        raise ValueError(figures.PLAYS_ONLY)
    sources = _sources(factory, plays_sources) if measure == "plays" else ()
    counted = None if key_periods is None else frozenset(key_periods)
    plays_key = cube.plays_key(sources)
    key = (
        "series",
        level,
        grain,
        measure,
        basis,
        family,
        top,
        plays_key,
        plays_source,
        named_families,
        span,
        counted,
    )
    picked = [plays_source in (None, item.source) for item in sources]
    chosen = [item for item, keep in zip(sources, picked, strict=True) if keep]
    # The copies of the chosen sources the figure is remembered under (``played_index`` keys
    # its read the same way).
    chosen_key = tuple(entry for entry, keep in zip(plays_key, picked, strict=True) if keep)
    ranged_played = span is not None and span.basis == PLAYED_BASIS

    def compute() -> tuple[GenreSeries, int | None]:
        # 0.8.64 (reviews T1016c, T1016d): under Played in the figure and its range's count
        # come from one read of the plays and are remembered together, or not at all: a copy
        # that could not be read, or a copy other than the one the figure is named after (a
        # newer one published before it was read), is counted for this answer only.
        index = None
        if basis == PLAYED_BASIS and (chosen or plays_source is None):
            index = played_years.played_index(cube, chosen)
            if index.plays_key != chosen_key:
                not_remembered()
        figure = figures.series(
            cube,
            level=level,
            grain=grain,
            measure=measure,
            basis=basis,
            family=family,
            top=top,
            plays_sources=sources,
            plays_source=plays_source,
            named_families=named_families,
            span=span,
            key_periods=counted,
            played=index,
        )
        tracks = None
        if ranged_played and span is not None:
            if index is None:
                index = played_years.played_index(cube, chosen)
            tracks = _played_tracks(index, span)
        return figure, tracks

    found: GenreSeries
    found, tracks = _figure_with(cube, remembered, key, compute)
    if span is not None:
        # The figure counts from the whole read (it reports the tracks of an unknown year
        # apart), but its version names the range and counts the range's tracks: under Played
        # in, those of the figure's own read of the plays (``tracks``, kept with the figure).
        version = _ranged_version(cube, span, found.version.from_memory, tracks)
        found = replace(found, version=version)
    return _with_settings_problem(found, factory) if measure == "plays" else found


def _played_tracks(index: played_years.PlayedIndex, span: YearSpan) -> int:
    """The tracks played in ``span``'s years, each once."""

    return sum(1 for position in index.tracks if index.years_in(position, span))


def _ranged_version(
    cube: GenreCube, span: YearSpan, from_memory: bool, played: int | None = None
) -> GenreDataVersion:
    """0.8.64: a ranged figure's version: the range's own (its key names the range, its
    tracks are the range's); of years played, the tracks played in them (``played``, counted
    from the figure's own read of the plays)."""

    if span.basis != PLAYED_BASIS:
        return figures.version_of(cube.within(span), from_memory)
    tracks = int(played or 0)
    version = replace(
        cube.version,
        key=f"{cube.version.key}|played:{span.first}-{span.last}",
        tracks=tracks,
    )
    return replace(version, from_memory=True, seconds=0.0) if from_memory else version


@consistent
def read_years(
    factory: Factory,
    *,
    basis: DateBasis | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
) -> GenreYears:
    """0.8.64: the tracks per year by ``basis`` (the Genre explorer's overview strip), and the
    tracks without a year by it, from the remembered read. With ``played`` (Played in): the
    tracks played each year (a track counts in every year it was played), from
    ``plays_sources``, and as ``unknown`` the tracks with plays that have no date (so a range
    over every year played is not every year: it leaves those plays out)."""

    cube, remembered = _cube(factory, filters, rules)
    chosen = _basis_of(cube, basis, None)
    if chosen == PLAYED_BASIS:
        sources = _sources(factory, plays_sources)

        def played() -> GenreYears:
            index = played_years.played_index(cube, sources)
            counted: Counter[int] = Counter()
            undated = 0
            for item in index.tracks.values():
                counted.update(item.years.keys())
                undated += 1 if item.undated else 0
            return GenreYears(
                basis=PLAYED_BASIS,
                years=tuple(sorted(counted.items())),
                unknown=undated,
                tracks=len(cube),
                version=figures.version_of(cube, False),
                filters=cube.filters,
                # 0.8.64 (review T1016g): never a strip of empty years for plays (or dates)
                # that could not be read; not remembered either (``played_index``).
                unreadable=index.failed or any(info.unreadable for info in index.sources),
                unreadable_sources=tuple(info.label for info in index.sources if info.unreadable),
            )

        found_played: GenreYears = _figure(
            cube, remembered, ("years", chosen, cube.plays_key(sources)), played
        )
        return found_played
    if chosen not in {"release", "original", "added"}:
        raise ValueError("basis must be release, original, added or played.")

    def count() -> GenreYears:
        counted = Counter(cube.years(chosen))
        unknown = counted.pop(None, 0)
        return GenreYears(
            basis=chosen,
            years=tuple(
                sorted((year, tracks) for year, tracks in counted.items() if year is not None)
            ),
            unknown=unknown,
            tracks=len(cube),
            version=figures.version_of(cube, False),
            filters=cube.filters,
        )

    found: GenreYears = _figure(cube, remembered, ("years", chosen), count)
    return found


@consistent
def read_overview(
    factory: Factory,
    *,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> GenreOverview:
    """Every genre with its family, depth and size; the median and the top ten (0.8.64: of the
    tracks of ``span`` when given)."""

    whole, remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("The genre overview", span))
    found: GenreOverview = _figure(cube, remembered, ("overview",), lambda: figures.overview(cube))
    return found


@consistent
def read_flows(
    factory: Factory,
    *,
    unit: FlowUnit = "artists",
    basis: DateBasis | None = None,
    sample: int = 10,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> GenreFlows:
    """Decade-to-decade flows of the members' main family (a sankey); 0.8.64: of the tracks of
    ``span`` when given (the decades it touches)."""

    whole, remembered = _cube(factory, filters, rules)
    span = _track_years("Flow", span, basis)
    basis = _basis_of(whole, basis, span)
    cube = whole.within(span)
    found: GenreFlows = _figure(
        cube,
        remembered,
        ("flows", unit, basis, sample),
        lambda: figures.flows(cube, unit=unit, basis=basis, sample=sample),
    )
    return found


@consistent
def flow_members(
    factory: Factory,
    mark: GenreMark,
    *,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
) -> FlowMembers:
    """Every member of the flow a ``flow`` mark names (of its year range, when it has one)."""

    whole, _remembered = _cube(factory, filters, rules or _mark_rules(factory, mark))
    return figures.flow_members(whole.within(mark.span), mark)


@consistent
def read_graph(
    factory: Factory,
    *,
    scope: PairScope = "track",
    limits: GraphLimits | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> GenreGraph:
    """Genres as nodes, joined by sharing tracks (or albums) and by the bundled relationships
    (0.8.64: of the tracks of ``span`` when given)."""

    whole, remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("The genre network", span))
    chosen = limits or GraphLimits()
    found: GenreGraph = _figure(
        cube,
        remembered,
        ("graph", scope, chosen),
        lambda: figures.graph(cube, scope=scope, limits=chosen, relations=bundled_relations()),
    )
    return found


@consistent
def read_taxonomy(
    factory: Factory,
    *,
    genres_per_family: int = 12,
    artists_per_genre: int = 5,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> GenreTaxonomyTree:
    """Family, then its genres, then each genre's top artists by tracks (0.8.64: of the tracks
    of ``span`` when given)."""

    whole, remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("The genre tree", span))
    found: GenreTaxonomyTree = _figure(
        cube,
        remembered,
        ("taxonomy", genres_per_family, artists_per_genre),
        lambda: figures.taxonomy(
            cube, genres_per_family=genres_per_family, artists_per_genre=artists_per_genre
        ),
    )
    return found


@consistent
def find_artists(
    factory: Factory,
    text: str,
    *,
    limit: int = 20,
    matching: ArtistMatching | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> tuple[ArtistMatch, ...]:
    """The Library's artists (artist or album artist) whose name contains ``text``, most
    tracks first, spellings grouped by ``matching`` (0.8.64: their tracks of ``span``)."""

    whole, _remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("Finding artists", span))
    return figures.find_artists(
        cube,
        text,
        limit=max(1, min(limit, MAX_ARTIST_RESULTS)),
        matching=matching or cube.rules.matching,
    )


def _track_facts(
    factory: Factory, ids: Sequence[int], cube: GenreCube
) -> dict[int, dict[str, object]]:
    """The chosen tracks' own facts: title, disc, track number, cover, mood, tempo and key,
    from a transaction that checks the cube's snapshot (``StaleCube``)."""

    track = InventoryRecordModel
    title = func.coalesce(func.nullif(func.trim(track.title), ""), track.filename)
    found: dict[int, dict[str, object]] = {}
    with factory() as session:
        _begin_read(session)
        check_snapshot(session, cube)
        for start in range(0, len(ids), _CHUNK):
            batch = list(ids[start : start + _CHUNK])
            rows = session.execute(
                select(
                    track.id,
                    title,
                    disc_key(track),
                    track.track_number,
                    track.artwork_count,
                    mood_value(track),
                    tempo_value(track),
                    key_value(track),
                ).where(track.id.in_(batch))
            )
            for record, name, disc, number, artwork, mood, tempo, key in rows:
                found[int(record)] = {
                    "title": name,
                    "disc": int(disc or 1),
                    "track_number": number,
                    "artwork": int(artwork or 0),
                    "mood": mood,
                    "tempo": tempo,
                    "key": key,
                }
    return found


@consistent
def find_music(
    factory: Factory,
    text: str,
    *,
    limit: int = MUSIC_MATCHES,
    matching: ArtistMatching | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> MusicMatches:
    """The artists, albums and songs that answer ``text``, at most ``limit`` of each: every word
    in the title or the artist's name, with at least one in an album's or song's title."""

    words = figures.search_key(text).split()
    if not words:
        return MusicMatches()
    wanted = max(1, min(limit, MAX_ARTIST_RESULTS))
    whole, _remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("Finding music", span))
    return MusicMatches(
        figures.find_artists(cube, text, limit=wanted, matching=matching or cube.rules.matching),
        figures.find_albums(cube, text, limit=wanted),
        _find_songs(factory, cube, words, wanted),
    )


def _song_titles(factory: Factory, root: GenreCube) -> Mapping[int, tuple[str, str]]:
    """Every song's title and its ``search_key``, by track id. Read once for the library's
    snapshot: a search reads no file and no table after that."""

    def read() -> Mapping[int, tuple[str, str]]:
        track = InventoryRecordModel
        title = func.coalesce(func.nullif(func.trim(track.title), ""), track.filename)
        places = figures.positions_of(root)
        with factory() as session:
            _begin_read(session)
            check_snapshot(session, root)
            return {
                int(record): (name, figures.search_key(name))
                for record, name in session.execute(select(track.id, title))
                if name and int(record) in places
            }

    found: Mapping[int, tuple[str, str]] = root.remembered(("song titles",), read)
    return found


def _find_songs(
    factory: Factory, cube: GenreCube, words: Sequence[str], limit: int
) -> tuple[SongMatch, ...]:
    """The songs whose title answers ``words`` (``figures.search_key``). Copies of a song on
    several albums are one answer, and a song without an artist is none: there is no artist's
    fingerprint to show."""

    titles = _song_titles(factory, cube.root)
    ranked: list[tuple[int, str, str, int, int]] = []
    for index, record in enumerate(cube.ids):
        name, key = titles.get(record, ("", ""))
        if not any(word in key for word in words):
            continue
        by = cube.artist[index] or cube.album_artist[index] or ""
        rank = figures.title_rank(words, key, figures.search_key(by))
        if rank is not None and by.strip():
            ranked.append((rank, name, by, index, int(record)))
    ranked.sort(key=lambda item: (item[0], item[1].casefold(), item[2].casefold(), item[4]))
    labels = figures.labels_of(cube)
    once: dict[tuple[str, str], tuple[int, str, str, int, int]] = {}
    for item in ranked:
        once.setdefault((item[1].casefold(), item[2].casefold()), item)
    return tuple(
        SongMatch(
            record,
            name,
            by,
            cube.album_title[index] or "",
            tuple(labels.label(key) for key, _weight in cube.genres[index].genres),
        )
        for _rank, name, by, index, record in list(once.values())[:limit]
    )


@consistent
def read_artist_evolution(
    factory: Factory,
    artists: Sequence[str],
    *,
    grouping: LaneGrouping = "genre",
    basis: DateBasis | None = None,
    matching: ArtistMatching | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> ArtistEvolution:
    """The chosen artists' albums in release order, mixes and tracks grouped by ``grouping``
    (0.8.64: their tracks of ``span`` when given)."""

    names = [name for name in artists if isinstance(name, str) and name.strip()]
    if not names or len(names) > MAX_MARK_ARTISTS:
        raise ValueError(f"Choose from 1 to {MAX_MARK_ARTISTS} artists.")
    if grouping not in {"family", "genre", "style", "mood", "tempo", "key"}:
        raise ValueError("grouping must be family, genre, style, mood, tempo or key.")
    whole, remembered = _cube(factory, filters, rules)
    span = _track_years("One artist", span, basis)
    basis = _basis_of(whole, basis, span)
    return _evolution(factory, whole.within(span), remembered, names, grouping, basis, matching)


def _evolution(
    factory: Factory,
    cube: GenreCube,
    remembered: bool,
    names: Sequence[str],
    grouping: LaneGrouping,
    basis: DateBasis | None,
    matching: ArtistMatching | None,
) -> ArtistEvolution:
    basis = basis or cube.rules.basis
    matching = matching or cube.rules.matching
    ids = [cube.ids[index] for index in figures.tracks_of_artists(cube, names, matching)]
    facts = _track_facts(factory, ids, cube)
    found = figures.evolution(
        cube,
        names,
        facts,
        from_memory=remembered,
        grouping=grouping,
        basis=basis,
        matching=matching,
    )
    read = [(record, fact["mood"], fact["tempo"], fact["key"]) for record, fact in facts.items()]
    return replace(found, version=figures.with_measured(found.version, sorted(read, key=str)))


# ---- the second set of boards ---------------------------------------------------------------
def _undated_plays(cube: GenreCube, sources: Sequence[PlaysSource]) -> int | None:
    dated = played_years.played_index(cube, sources)
    return None if dated.failed else sum(row.undated for row in dated.tracks.values())


@consistent
def read_owned_played(
    factory: Factory,
    *,
    level: SeriesLevel = "family",
    family: str | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
    span: YearSpan | None = None,
    period: PlayPeriod | None = None,
) -> OwnedPlayed:
    """What you own and what you play: each family's (or genre's) share of the tracks and of
    the plays, per source and combined (0.8.64: of the tracks of ``span`` when given; with a
    range of years played, every track you own and the plays of those years)."""

    whole, remembered = _cube(factory, filters, rules)
    span = _check_span(span)
    played = span is not None and span.basis == PLAYED_BASIS
    cube = whole if played else whole.within(span)
    sources = _sources(factory, plays_sources)
    active = recent_plays_sources(sources) if period == "last_12_months" else sources

    def figure() -> OwnedPlayed:
        owned = boards.owned_played(
            cube,
            level=level,
            family=family,
            plays_sources=active,
            played_span=span if played else None,
            release_details=period is not None,
        )
        if period is None:
            return owned
        note = owned.note
        if (
            period == "last_12_months"
            and not owned.plays
            and not any(info.unreadable for info in owned.sources)
        ):
            note = "No dated plays match the selected period and filters."
        undated = (
            _undated_plays(cube, sources) if period == "last_12_months" else owned.undated_plays
        )
        when = period_note(active) if period == "last_12_months" else ""
        return replace(
            owned,
            period=period,
            undated_plays=undated,
            period_note=when,
            note=f"{when} {note}".strip(),
        )

    key: tuple[Any, ...] = (
        "owned",
        level,
        family,
        cube.plays_key(active),
        span if played else None,
    )
    if period is not None:
        key = (*key, period)
        if period == "last_12_months":
            key = (*key, cube.plays_key(sources))
    found: OwnedPlayed = _figure(cube, remembered, key, figure)
    return _with_settings_problem(found, factory)


@consistent
def read_played_by_year(
    factory: Factory,
    *,
    level: SeriesLevel = "family",
    family: str | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
    span: YearSpan | None = None,
    period: PlayPeriod | None = None,
) -> PlayedByYear:
    """0.8.64: what you played each year against what you own: each family's (or genre's)
    share of each year's plays (Plex's dated plays), the plays without a date, and its share of
    the tracks (``played_years``). ``span``: a range of years played keeps those years' plays; a
    range of the tracks' own years keeps those tracks (every year played)."""

    whole, remembered = _cube(factory, filters, rules)
    span = _check_span(span)
    played = span is not None and span.basis == PLAYED_BASIS
    cube = whole if played else whole.within(span)
    sources = _sources(factory, plays_sources)
    recent = period == "last_12_months"
    active = recent_plays_sources(sources) if recent else sources
    key: tuple[object, ...] = (
        "played_years",
        level,
        family,
        cube.plays_key(active),
        span if played else None,
    )
    if recent:
        key = (*key, period, cube.plays_key(sources))

    def figure() -> PlayedByYear:
        found = played_years.played_by_year(
            cube,
            level=level,
            family=family,
            plays_sources=active,
            span=span if played else None,
        )
        if not recent or any(info.unreadable for info in found.sources):
            return found
        undated = _undated_plays(cube, sources)
        note = found.note
        if not found.plays:
            note = "No dated plays match the selected period and filters."
        if undated:
            note = f"{note} {undated:,} plays in the selected library have no date.".strip()
        when = period_note(active)
        return replace(found, period_note=when, note=f"{when} {note}".strip())

    found: PlayedByYear = _figure(cube, remembered, key, figure)
    return _with_settings_problem(found, factory)


def read_mood_map(factory: Factory, **options: Any) -> Any:
    from beatneat.application.genre_history.mood_map import read_mood_map as read

    return read(factory, **options)


@consistent
def read_fact_grid(
    factory: Factory,
    *,
    rows_by: LaneGrouping = "mood",
    columns_by: LaneGrouping = "tempo",
    family: str | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> FactGrid:
    """The Mood and tempo landscape (``mood`` by ``tempo``) or the Key and tempo wheel (``key``
    by ``tempo``), each cell with its family mix (0.8.64: of the tracks of ``span``)."""

    whole, remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("The mood, tempo and key grid", span))
    cube.facts()  # read, or checked against the mood measurements: its version names the figure
    family, measured = figures.family_key(cube, family), cube.facts_version
    found: FactGrid = _figure(
        cube,
        remembered,
        ("grid", rows_by, columns_by, family, measured),
        lambda: boards.fact_grid(cube, rows_by=rows_by, columns_by=columns_by, family=family),
    )
    return replace(found, version=figures.with_measured(found.version, measured))


@consistent
def read_fingerprints(
    factory: Factory,
    *,
    artists: int = 24,
    genres: int = 8,
    matching: ArtistMatching | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
    similar_to: str | None = None,
    sort: FingerprintSort = "tracks",
    pins: Sequence[FingerprintPin] = (),
) -> ArtistFingerprints:
    """The top artists and their shares on one fixed wheel of styles and families. ``pins``:
    artists, albums or songs whose fingerprints to give too (``pinned``), in their order."""

    whole, remembered = _cube(factory, filters, rules)
    cube = whole.within(_track_years("Fingerprints", span))
    chosen = matching or cube.rules.matching

    if len(pins) > MAX_PINS:
        raise ValueError(f"Ask for at most {MAX_PINS} pinned fingerprints.")

    def library() -> GenreCube:
        if not whole.filters.active:
            return whole
        from beatneat.application.genre_history.cube import StaleCube

        full, _ = _cube(factory, None, whole.rules)
        if (full.instance, full.snapshot) != (whole.instance, whole.snapshot):
            raise StaleCube
        return full

    def fingerprints() -> ArtistFingerprints:
        return boards.fingerprints(
            cube, artists=artists, genres=genres, matching=chosen, library=library()
        )

    found: ArtistFingerprints = _figure(
        cube,
        remembered,
        ("fingerprints", artists, genres, chosen),
        fingerprints,
    )
    if pins:
        pinned = boards.pinned_fingerprints(
            cube, pins, genres=genres, matching=chosen, library=library()
        )
        found = replace(found, pinned=_named_songs(factory, cube, pinned))
    if similar_to is None and sort == "tracks":
        return found
    anchor = next(
        (row for row in (*found.pinned, *found.artists) if row.artist.key == similar_to), None
    )
    if anchor is None:
        raise ValueError("Choose a comparison artist key from the returned fingerprints.")
    shape = anchor.shape

    def scored(row: ArtistFingerprint) -> ArtistFingerprint:
        if row.artist.key == similar_to or len(found.spokes) < 3:
            return row
        return replace(row, likeness_pct=likeness_pct(shape, row.shape))

    artists_scored = tuple(scored(row) for row in found.artists)
    found = replace(found, pinned=tuple(scored(row) for row in found.pinned))
    if sort == "similarity":
        artists_scored = tuple(
            sorted(
                artists_scored,
                key=lambda row: (
                    row.artist.key != similar_to,
                    row.likeness_pct is None,
                    -(row.likeness_pct or 0),
                ),
            )
        )
    return replace(found, artists=artists_scored, selected_artist=similar_to)


def _named_songs(
    factory: Factory, cube: GenreCube, pinned: tuple[ArtistFingerprint, ...]
) -> tuple[ArtistFingerprint, ...]:
    """Pinned songs with their title from the library."""

    ids = [row.song.track_id for row in pinned if row.song is not None and row.song.track_id]
    if not ids:
        return pinned
    facts = _track_facts(factory, ids, cube)
    return tuple(
        replace(row, song=replace(row.song, title=str(facts[row.song.track_id]["title"])))
        if row.song is not None and row.song.track_id in facts
        else row
        for row in pinned
    )


@consistent
def read_lifecycles(
    factory: Factory,
    *,
    level: SeriesLevel = "genre",
    basis: DateBasis | None = None,
    family: str | None = None,
    top: int = 24,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> GenreLifecycles:
    """Each genre's (or family's) years: first, peak and last, and its value per year (0.8.64:
    within ``span`` when given)."""

    whole, remembered = _cube(factory, filters, rules)
    span = _track_years("Lifecycles", span, basis)
    chosen = _basis_of(whole, basis, span)
    cube = whole.within(span)
    found: GenreLifecycles = _figure(
        cube,
        remembered,
        ("lifecycles", level, chosen, family, top),
        lambda: boards.lifecycles(cube, level=level, basis=chosen, family=family, top=top),
    )
    return found


@consistent
def read_artist_comparison(
    factory: Factory,
    left: Sequence[str],
    right: Sequence[str],
    *,
    grouping: LaneGrouping = "genre",
    basis: DateBasis | None = None,
    matching: ArtistMatching | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> ArtistComparison:
    """Two artists (or groups of artists) side by side over the years both span, both from
    one cube (one snapshot); 0.8.64: their tracks of ``span`` when given."""

    sides = []
    for chosen in (left, right):
        names = [name for name in chosen if isinstance(name, str) and name.strip()]
        if not names or len(names) > MAX_MARK_ARTISTS:
            raise ValueError(f"Choose from 1 to {MAX_MARK_ARTISTS} artists.")
        sides.append(names)
    if grouping not in {"family", "genre", "style", "mood", "tempo", "key"}:
        raise ValueError("grouping must be family, genre, style, mood, tempo or key.")
    whole, remembered = _cube(factory, filters, rules)
    span = _track_years("Comparing artists", span, basis)
    basis = _basis_of(whole, basis, span)
    cube = whole.within(span)
    first, second = (
        _evolution(factory, cube, remembered, names, grouping, basis, matching) for names in sides
    )
    return boards.comparison(first, second)


# ---- selection ----------------------------------------------------------------------------------
def mark_label(mark: GenreMark, labels: Mapping[str, str] | None = None) -> str:
    """A mark in plain words, for the Library's chip ("Rock, 1970s"); 0.8.64: with its year
    range when it has one ("Rock, 1975 to 1994"; a decade only partly inside names its years)."""

    words = _mark_words(mark, labels)
    if mark.released is not None or (mark.kind == "played" and mark.period == ANY_PERIOD):
        parts = [words] if mark.released is None else [words, released_words(mark.released)]
        if mark.kind == "played":
            parts.append("played at least once")
        return ", ".join(parts)
    span = mark.span
    if span is None:
        return f"{words}, played" if mark.basis == PLAYED_BASIS and mark.period is None else words
    if mark.basis == PLAYED_BASIS and mark.period is None:
        return f"{words}, played {span.text()}"
    if mark.kind in {"cell", "period", "rest"} and mark.period and mark.grain:
        inside = span.years_of(mark.period, mark.grain)
        if mark.grain == "year" or inside is None:
            return words
        whole = (int(mark.period), int(mark.period) + 9)
        if inside == whole:
            return words
        first, last = inside
        return f"{words} ({first} to {last})" if first != last else f"{words} ({first})"
    return f"{words}, {span.text()}"


def _mark_words(mark: GenreMark, labels: Mapping[str, str] | None = None) -> str:
    family_map = bundled_family_map()
    names = dict(labels or {})

    def family(key: str | None) -> str:
        return family_map.label(key) if key is not None else ""

    def genre(key: str | None) -> str:
        if key is None:
            return ""
        return names.get(key) or figures.smart_title(key)

    def period(value: str | None, grain: str | None) -> str:
        if value is None:
            return ""
        if mark.basis == PLAYED_BASIS:
            # 0.8.64, Played in: the years the plays were played.
            if value == UNKNOWN_PERIOD:
                return "plays without a date"
            return f"played in the {value}s" if grain == "decade" else f"played {value}"
        if value == UNKNOWN_PERIOD:
            return "unknown year"
        return f"{value}s" if grain == "decade" else value

    kind = mark.kind
    if kind == "mood_box":
        from beatneat.domain.mood_map import MoodBox

        label = MoodBox.decode(mark.group or "").words()
        name = genre(mark.genre) if mark.genre else family(mark.family)
        label = f"{name}, {label}" if name else label
        return f"{label}, within {family(mark.within)}" if mark.within else label
    if kind == "group" and mark.grouping and mark.group:
        first = boards.fact_label(mark.grouping, mark.group)
        if mark.grouping == "key":
            from beatneat.application.genre_history.key_wheel import key_name
            from beatneat.domain.playlist_order import CamelotKey

            if (parsed := CamelotKey.parse(mark.group)) is not None:
                first = key_name(parsed)
        parts = [first]
        if mark.by and mark.by_value:
            parts.append(
                mark.by_value if mark.by == "tempo" else boards.fact_label(mark.by, mark.by_value)
            )
        if mark.family:
            parts.append(family(mark.family))
        return ", ".join(parts)
    if kind == "family":
        return family(mark.family)
    if kind == "genre":
        return genre(mark.genre)
    if kind == "cell":
        what = family(mark.family) if mark.family is not None else genre(mark.genre)
        return f"{what}, {period(mark.period, mark.grain)}"
    if kind == "period":
        return period(mark.period, mark.grain).capitalize()
    if kind == "flow":
        return (
            f"{family(mark.family)} in the {period(mark.period, 'decade')} to "
            f"{family(mark.to_family)} in the {period(mark.to_period, 'decade')}"
        )
    if kind == "pair":
        return f"{genre(mark.genre)} with {genre(mark.other_genre)}"
    if kind == "album":
        title = (mark.album or "").split("\x1f")[-1]
        return f"Album: {title}" if title and title != "none" else "Tracks without an album"
    if kind == "played":
        what = genre(mark.genre) if mark.genre is not None else family(mark.family)
        if mark.period == ANY_PERIOD:
            return what
        when = "plays without a date" if mark.period == UNKNOWN_PERIOD else f"played {mark.period}"
        return f"{what}, {when}"
    artists = ", ".join(mark.artists)
    if kind == "artists":
        return artists
    return f"{artists}: {mark.group or ''}"


def _played_rules(factory: Factory, mark: GenreMark) -> CubeRules:
    """The saved rules with a played mark's own: what its figure counted with."""

    with factory() as session:
        base = read_rules(session)
    return replace(base, other=mark.other, counting=mark.counting, plays=mark.plays)


def _whose(
    sources: Sequence[PlaysSource],
    account: str | None,
    program: str | None = None,
    *,
    since: int | None = None,
) -> tuple[PlaysSource, ...]:
    """``sources`` with Plex counting ``account``'s plays (None: everyone's); only
    ``program``'s when given (a figure of one program's plays)."""

    from beatneat.application.genre_history.plays import PlexPlays

    return tuple(
        replace(source, account=account or "", since=since)
        if isinstance(source, PlexPlays)
        else source
        for source in sources
        if (program is None or source.source == program)
        and (since is None or isinstance(source, PlexPlays))
    )


def played_tracks(
    factory: Factory,
    marks: Sequence[GenreMark],
    *,
    filters: AnalyticsFilters | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
) -> dict[str, tuple[int, ...]]:
    """0.8.64: each played mark's tracks (by its facet value), counted again as its figure
    counted them: By year played with the mark's choices (remembered when that figure was just
    read), its bar's tracks. A mark of a year or family the figure no longer has has none.

    A mark by the year played (Played in): the tracks with a dated play in its years (its period
    inside its range; the plays without a date for an unknown period), counted with its own
    choices; the Library keeps those of its genre part.

    Review T1016g: plays (or their dates) that could not be read raise ``PlaysUnreadable``
    rather than give a mark no tracks."""

    found: dict[str, tuple[int, ...]] = {}
    sources = _sources(factory, plays_sources)
    for mark in marks:
        if not mark.needs_plays:
            continue
        if mark.kind != "played":
            cube, _remembered = _cube(factory, filters, _played_rules(factory, mark))
            index = played_years.played_index(
                cube, _whose(sources, mark.account, mark.plays_source)
            )
            _readable(index.sources, index.failed)
            years, undated = played_years.mark_years(mark)
            found[mark.facet().value] = played_years.tracks_played(cube, index, years, undated)
            continue
        level: SeriesLevel = "genre" if mark.genre is not None else "family"
        if mark.period == ANY_PERIOD:
            board = read_owned_played(
                factory,
                level=level,
                family=mark.family if level == "genre" else None,
                filters=filters,
                rules=_played_rules(factory, mark),
                plays_sources=_whose(sources, mark.account, since=mark.plays_since),
                span=mark.span,
                period="all_time",
            )
            _readable(board.sources)
            found[mark.facet().value] = tuple(
                sorted(
                    track
                    for item in board.release_years
                    if item.key == (mark.genre or mark.family)
                    and mark.holds_release_year(item.year)
                    for track in item._played_ids
                )
            )
            continue
        figure = read_played_by_year(
            factory,
            level=level,
            family=mark.family if level == "genre" else None,
            filters=filters,
            rules=_played_rules(factory, mark),
            plays_sources=_whose(sources, mark.account, since=mark.plays_since),
            span=mark.span,
        )
        _readable(figure.sources)
        key = mark.genre if level == "genre" else mark.family
        if mark.period == UNKNOWN_PERIOD:
            tracks = next((row.undated_ids for row in figure.rows if row.key == key), ())
        else:
            tracks = next(
                (
                    cell.track_ids
                    for cell in figure.cells
                    if cell.key == key and str(cell.year) == mark.period
                ),
                (),
            )
        found[mark.facet().value] = tuple(tracks)
    return found


def _readable(sources: Sequence[PlaysSourceInfo], failed: bool = False) -> None:
    """0.8.64 (review T1016g): a played mark's tracks are counted from plays that could be
    read, or not at all (``PlaysUnreadable``): never an empty list in their place."""

    if failed or any(info.unreadable for info in sources):
        names = unread_names(sources) or "The"
        raise PlaysUnreadable(f"{names} plays could not be read just now")


def _mark_rules(factory: Factory, mark: GenreMark) -> CubeRules:
    with factory() as session:
        junk = junk_genres_in(session)
    return CubeRules(junk, mark.other, mark.counting)


def settings_basis(factory: Factory) -> DateBasis:
    """0.8.64: the year the saved settings name (``genres_over_time_year``): a year range asked
    for without its own basis counts by it."""

    with factory() as session:
        return read_rules(session).basis


def selection(
    factory: Factory,
    marks: Sequence[GenreMark],
    *,
    filters: AnalyticsFilters | None = None,
    label: str = "",
    chart: str = "",
    level: str = "tracks",
    labels: Sequence[str] = (),
    played: Mapping[str, Sequence[int]] | None = None,
    plays_sources: Sequence[PlaysSource] | None = None,
) -> GenreSelection:
    """The Library drill-down of one or several marks (Ctrl+click: the tracks of any of
    them), with the exact number of tracks the Library lists for it (its own count).

    0.8.64: a played mark's tracks come with it (``played``: by facet value, as its figure gave
    them) or are counted again (``played_tracks``, with ``plays_sources``); the drill-down
    carries them (``played``) for the Library. So does a mark by the year played (Played
    in)."""

    chosen = tuple(dict.fromkeys(marks))
    if not chosen or len(chosen) > MAX_FACETS:
        raise ValueError(f"Choose from 1 to {MAX_FACETS} marks.")
    if level not in {"tracks", "albums", "artists"}:
        raise ValueError("level must be tracks, albums or artists.")
    shown = filters or AnalyticsFilters()
    if not labels and len(chosen) > 1:
        from beatneat.application.genre_history.key_wheel import wheel_marks

        chosen = wheel_marks(chosen)
    names = [
        labels[index] if index < len(labels) and labels[index] else mark_label(mark)
        for index, mark in enumerate(chosen)
    ]
    facets = [mark.facet() for mark in chosen]
    text = label or ("; ".join(names) if len(names) <= 3 else f"{len(names)} marks")
    given = {
        str(value): tuple(int(track) for track in tracks)
        for value, tracks in (played or {}).items()
    }
    missing = [mark for mark in chosen if mark.needs_plays and mark.facet().value not in given]
    if missing:
        given.update(played_tracks(factory, missing, filters=shown, plays_sources=plays_sources))
    tracks_of = {facet.value: given[facet.value] for facet in facets if facet.value in given}
    drill: dict[str, Any] = {
        "kind": "library",
        "facets": [
            {**facet.document(), "label": name} for facet, name in zip(facets, names, strict=True)
        ],
        "facet": facets[0].document(),
        "label": text,
        "level": level,
        "chart": chart or "Genres over time",
    }
    if tracks_of:
        drill["played"] = {value: list(tracks) for value, tracks in tracks_of.items()}
    with factory() as session:
        inventory_filter = _inventory_filter(session, shown, text, facets, names, drill, level)
        tracks = InventoryRepository(session).count(inventory_filter=inventory_filter)
    return GenreSelection(chosen, drill, shown, text, int(tracks), level)


def _inventory_filter(
    session: Session,
    filters: AnalyticsFilters,
    label: str,
    facets: Sequence[Any],
    names: Sequence[str],
    drill: Mapping[str, Any],
    level: str,
) -> InventoryFilter:
    """The Library's own filter for a drill-down (as ``analytics.tracks`` builds it)."""

    analytics = AnalyticsSlice(
        filters,
        label=label,
        junk_genres=junk_genres_in(session),
        facets=tuple(facets),
        facet_labels=tuple(names),
        chart=str(drill.get("chart", "")),
        level=level,
        played=played_from_drill(drill),
    )
    base = library_filter(session)
    return InventoryFilter(
        scope_roots=base.scope_roots,
        scope_required=base.scope_required,
        include_unavailable=False,
        analytics=analytics,
    )


def selection_page(
    factory: Factory, chosen: GenreSelection, *, limit: int = 100, offset: int = 0
) -> list[Any]:
    """A page of the Library's rows for a selection (the rows the Library lists, in its
    order)."""

    if limit <= 0:
        return []
    facets = [mark.facet() for mark in chosen.marks]
    names = [str(item.get("label", "")) for item in chosen.drill.get("facets", [])]
    with factory() as session:
        inventory_filter = _inventory_filter(
            session, chosen.filters, chosen.label, facets, names, chosen.drill, chosen.level
        )
        return list(
            InventoryRepository(session).list_page(
                limit=limit, offset=offset, inventory_filter=inventory_filter
            )
        )


_LOGGER = logging.getLogger(__name__)


# ---- in a worker process -------------------------------------------------------------------
# One worker process of its own (spawned on first use, kept for the app's life), at normal
# priority: it answers the window's figures.
GENRE_POOL: Final = WorkerPool(below_normal_priority=False)
WORKER_READS: Final = frozenset(
    {
        "read_series",
        "read_years",
        "read_overview",
        "read_flows",
        "flow_members",
        "read_graph",
        "read_taxonomy",
        "find_artists",
        "find_music",
        "read_artist_evolution",
        "read_artist_comparison",
        "read_owned_played",
        "read_played_by_year",
        "read_fact_grid",
        "read_mood_map",
        "read_fingerprints",
        "read_lifecycles",
        "selection",
    }
)


def in_worker(
    name: str, factory: Factory, *args: Any, store: Path | None = None, **keywords: Any
) -> Any:
    """``name(factory, *args, **keywords)`` (one of ``WORKER_READS``) in a worker process of
    its own (``GENRE_POOL``: one long-lived process, so the shared read is made once and every
    later figure answers from its memory), on its own read-only connection. Its Python never
    takes turns with the window on this process's interpreter lock (garbage collections
    included); the figure comes back as one pickle. ``store`` (the cache folder's
    ``genre-history``) lets the worker load the stored read after a restart. A small Library,
    a database only this process can read, or no worker processes: read here instead (the same
    result)."""

    if name not in WORKER_READS:
        raise ValueError(f"Not a Genres over time read: {name!r}")
    from concurrent.futures import CancelledError
    from concurrent.futures.process import BrokenProcessPool

    from beatneat.application.worker_reads import _read_with_factory

    def here() -> Any:
        # The same read in this process, only while the window that asked is open.
        if GENRE_POOL.closed:
            raise GenreReadsClosed("The window closed; the genre figure was not read.")
        return _worker_read(factory, name, args, keywords, store)

    if GENRE_POOL.closed:
        return here()
    database = _database_for_worker(factory)
    if database is None:
        return here()
    executor = GENRE_POOL.acquire(1)
    if executor is None:
        return here()
    broken = False
    try:
        try:
            future = executor.submit(
                _read_with_factory, _worker_read, database, (name, args, keywords, store), {}
            )
        except BrokenProcessPool:  # (a RuntimeError too: retired, never kept)
            broken = True
            return here()
        except RuntimeError:  # the pool was shut down meanwhile (the window closing)
            return here()
        try:
            return future.result()
        except BrokenProcessPool:
            broken = True
            return here()
        except CancelledError:  # the pool closed while the read waited for the worker
            return here()
        except OperationalError as error:
            # The worker cannot open the file this process reads (another account's share, a
            # URI it does not name): the same read here.
            if not sqlite_library.sqlite_error_is(error, sqlite3.SQLITE_CANTOPEN):
                raise
            return here()
    finally:
        GENRE_POOL.release(executor, broken=broken)


def warm_worker(factory: Factory, *, store: Path | None = None) -> bool:
    """Start the genre worker process and make the shared read in it ahead of the first figure
    (the desktop calls it on a background thread when Analytics first opens; never on the GUI
    thread). The default figures' read is then remembered there (or loaded from ``store``).
    False when reads run in this process instead (a small Library, no worker processes)."""

    from concurrent.futures import CancelledError
    from concurrent.futures.process import BrokenProcessPool

    from beatneat.application.worker_reads import _read_with_factory

    if GENRE_POOL.closed:
        return False
    database = _database_for_worker(factory)
    if database is None:
        return False
    # ``acquire`` gives None once the window closed (checked under the pool's lock): a close
    # while the database was found and counted above starts no worker afterwards.
    executor = GENRE_POOL.acquire(1)
    if executor is None:
        return False
    broken = False
    try:
        keywords: dict[str, Any] = {"grain": "decade"}
        executor.submit(
            _read_with_factory, _worker_read, database, ("read_series", (), keywords, store), {}
        ).result()
    except BrokenProcessPool:
        broken = True
        return False
    except (RuntimeError, OperationalError, CancelledError):
        return False  # shut down meanwhile; a file it cannot open; cancelled by the close
    finally:
        GENRE_POOL.release(executor, broken=broken)
    return True


class GenreReadsClosed(RuntimeError):
    """The window that asked for a genre figure closed: nothing is read for it any more."""


# The warm-ups running now (``start_warm_worker``), and the lock a close takes to stop new ones.
_WARM_LOCK: Final = threading.Lock()
_WARMING: list[threading.Thread] = []


def start_warm_worker(factory: Factory, *, store: Path | None = None) -> threading.Thread | None:
    """``warm_worker`` on a thread of its own (starting a process never runs on the GUI
    thread); None once the window closed. ``close_worker`` joins it."""

    def run() -> None:
        try:
            warm_worker(factory, store=store)
        except Exception:  # a warm-up only: the first figure reads as usual
            _LOGGER.debug("The genre worker could not be warmed.", exc_info=True)

    with _WARM_LOCK:
        if GENRE_POOL.closed:
            return None
        _WARMING[:] = [thread for thread in _WARMING if thread.is_alive()]
        thread = threading.Thread(target=run, name="genre-worker-warm", daemon=True)
        _WARMING.append(thread)
        thread.start()
    return thread


def close_worker(*, wait_seconds: float = 2.0) -> None:
    """The window closes: end the genre worker for good (no warm-up or read starts it again
    until ``reopen_worker``) and wait up to ``wait_seconds`` for the warm-ups to finish."""

    with _WARM_LOCK:
        GENRE_POOL.close(wait_seconds=wait_seconds)
        warming, _WARMING[:] = list(_WARMING), []
    for thread in warming:
        thread.join(wait_seconds)


def reopen_worker() -> None:
    """A window opens Analytics again (the tests and an embedder build several windows)."""

    GENRE_POOL.reopen()


def _database_for_worker(factory: Factory) -> str | None:
    """The database file a worker process opens for ``factory``; None when the read belongs in
    this process: a small Library, a database only this process can open, a URI whose options a
    worker's connection cannot keep (``_file_of_uri``), already a worker, or no worker processes.

    A worker always opens the file read-only (``mode=ro`` and ``query_only``), deliberately: it
    only reads. A plain file engine is read that way whatever its own connections do (an engine
    with its own ``creator`` too: its options are not visible here)."""

    from beatneat.application.parallel_work import (
        configured_worker_processes,
        in_worker_process,
    )
    from beatneat.application.worker_reads import (
        MINIMUM_ROWS,
        inventory_rows_estimate,
        worker_database,
    )

    if in_worker_process() or configured_worker_processes() <= 1:
        return None
    database = worker_database(factory)
    if database is not None and not Path(database).is_file():
        # A ``sqlite:///file:...?mode=ro&uri=true`` engine: the file its URI names.
        database = _file_of_uri(factory)
    if database is None or inventory_rows_estimate(factory) < MINIMUM_ROWS:
        return None
    return database


_WORKER_URI_OPTIONS: Final[Mapping[str, frozenset[str] | None]] = {
    "mode": frozenset({"ro", "rw", "rwc"}),
    "cache": frozenset({"private", "shared"}),
    "uri": None,
}


def _uri_options(bind: Any, named: str) -> dict[str, list[str]]:
    from urllib.parse import parse_qs, urlsplit

    options: dict[str, list[str]] = {
        str(key): [str(item) for item in value] if isinstance(value, tuple) else [str(value)]
        for key, value in dict(getattr(getattr(bind, "url", None), "query", {}) or {}).items()
    }
    for key, values in parse_qs(urlsplit(named).query, keep_blank_values=True).items():
        options.setdefault(key, []).extend(values)
    return options


def _worker_keeps(options: Mapping[str, Sequence[str]]) -> bool:
    for key, values in options.items():
        if key not in _WORKER_URI_OPTIONS:
            return False
        allowed = _WORKER_URI_OPTIONS[key]
        if allowed is not None and any(value.lower() not in allowed for value in values):
            return False
    return True


def _file_of_uri(factory: Factory) -> str | None:
    """The file a ``file:`` URI engine names, when a worker's read-only connection reads it
    as the caller's does (``_WORKER_URI_OPTIONS``); None otherwise (read here instead)."""

    from urllib.parse import unquote, urlsplit

    bind = getattr(factory, "kw", {}).get("bind")
    named = getattr(getattr(bind, "url", None), "database", None)
    if not isinstance(named, str) or not named.startswith("file:"):
        return None
    if not _worker_keeps(_uri_options(bind, named)):
        return None
    parts = urlsplit(named)
    path = unquote(parts.path)
    if len(path) > 2 and path[0] == "/" and path[2] == ":":  # file:///C:/x
        path = path[1:]
    if parts.netloc:  # file://server/share/x
        path = f"//{parts.netloc}{path}"
    return path if path and Path(path).is_file() else None


def shutdown_worker(*, wait_seconds: float = 2.0) -> None:
    """End the Genres over time worker process (the window closing, the tests)."""

    GENRE_POOL.shutdown(wait_seconds=wait_seconds)


def _worker_read(
    factory: Factory,
    name: str,
    args: tuple[Any, ...],
    keywords: dict[str, Any],
    store: Path | None,
) -> Any:
    if store is not None:
        configure_store(store)
    read: Callable[..., Any] = globals()[name]
    return read(factory, *args, **keywords)


__all__ = [
    "WORKER_READS",
    "GenreReadsClosed",
    "close_worker",
    "default_plays_sources",
    "find_artists",
    "find_music",
    "flow_members",
    "in_worker",
    "mark_label",
    "played_in_problem",
    "played_tracks",
    "plays_identity",
    "read_artist_comparison",
    "read_artist_evolution",
    "read_fact_grid",
    "read_fingerprints",
    "read_flows",
    "read_graph",
    "read_lifecycles",
    "read_overview",
    "read_owned_played",
    "read_played_by_year",
    "read_series",
    "read_taxonomy",
    "read_years",
    "reopen_worker",
    "selection",
    "selection_page",
    "settings_basis",
    "shutdown_worker",
    "start_warm_worker",
    "warm_worker",
]
