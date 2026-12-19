"""Genres over time: the one read of the Library's tracks every figure is counted from.

``read_cube`` reads each Library track once (the rows the Library lists: under the saved roots,
available, not hidden, inside the Analytics filters) with the SQL the drill-downs compare (the
release and added years, the album key) and the stored genres, placed by the family map
(``families``). The figures (``figures``) are counted from it in memory.

**Remembered.** A cube is kept per database (its path and ``store.database_instance``: the
file's own identity and the one migration 0160 stores in it, so another database put at the same
path is never answered from this one's read) while the change generations it depends on
(``inventory`` and ``identification``: tracks, saved folders, matches) and the rules that shape
it (the junk genres, the Other rule, the counting rule, the filters) stay the same; the next read
of the same Library answers from memory.

**One snapshot per figure.** The read of the tracks notes the change generations inside its own
read transaction (``GenreCube.snapshot``), and reads the original release years there too when
the settings' year is the original one. A column read later (the original years of another
year setting, the mood, tempo and key facts) checks, in its own transaction, that the
generations are still the cube's; when they moved, ``StaleCube`` is raised and the figure is
read again (``consistent``) with every column in one transaction. A figure therefore never mixes
two states of the database, and its ``version.generations`` names the state it counts.

**Copies that move no generation.** The plays (Plex's published snapshot, JRiver's and Kodi's
daily copies) are kept per source *and* copy (``plays.source_version``), and the facts per mood
measurement fingerprint (``_facts_version``): a new copy or measurement is read at the next
figure. A source that could not be read is not kept, and neither is a figure counted from it.

**A year range (0.8.64).** ``GenreCube.within`` is the same cube kept to the tracks of one year
range (``domain.genre_marks.YearSpan``): its columns are the range's rows of the cube's, made in
memory (never a database read), and its plays, facts and original years are the cube's own,
cut to those rows. The last few ranges are kept with the cube (``SPANS_KEPT``); each keeps its
own figures.

Costs that grow with the Library: one scan of its tracks (about 1 s per 150,000 tracks when the
database file is cached; the genre placing is per distinct stored value, a few thousand), and
memory of about 1 KB per track for the remembered cube. Everything runs on the caller's thread:
the views call it from a worker, never the GUI thread.
"""

from __future__ import annotations

import functools
import json
import operator
import threading
import time
import weakref
from array import array
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, overload

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history.families import (
    GenreFamilyMap,
    TrackGenres,
    artist_match_key,
    bundled_family_map,
)
from beatneat.application.genre_history.models import (
    DEFAULT_BASIS,
    DEFAULT_COUNTING,
    DEFAULT_MATCHING,
    DEFAULT_OTHER,
    GenreDataVersion,
    PlaysSourceInfo,
)
from beatneat.application.genre_history.plays import (
    DEFAULT_PLAYS_COMBINE,
    PlaysSource,
    SourcePlays,
    source_info,
    source_version,
    unreadable_plays,
    unreadable_version,
)
from beatneat.application.genre_history.store import (
    CubeStore,
    database_identity,
    database_instance,
    library_marker,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_analytics import _begin_read, _mapped
from beatneat.application.library_statistics import library_filter
from beatneat.db.analytics_expressions import (
    album_key,
    artist_key,
    filters_expressions,
    known_year,
)
from beatneat.db.data_generations import Generations
from beatneat.db.genre_history_expressions import (
    CANDIDATES as _CANDIDATES,
)
from beatneat.db.genre_history_expressions import (
    added_year,
    applied_original_year,
    key_value,
    measured_facts,
    mood_value,
    tempo_band,
    tempo_bpm,
)
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY
from beatneat.domain.analytics import AnalyticsFilters, junk_genres_of
from beatneat.domain.genre_marks import (
    ArtistMatching,
    Counting,
    DateBasis,
    OtherRule,
    YearSpan,
)

CUBE_GENERATIONS: Final = ("inventory", "identification")
CUBES_KEPT: Final = 4
# Figures remembered per cube (each a few hundred KB at most).
FIGURES_KEPT: Final = 64
# 0.8.64: the year ranges kept per cube (each up to the cube's own size in references).
SPANS_KEPT: Final = 4
# Rows per batch: the GUI thread can take the interpreter lock between two (a few ms each).
FETCH_ROWS: Final = 1_024

type Factory = sessionmaker[Session]


class StaleCube(Exception):
    """A column read after the cube (the original years, the facts) found the change
    generations moved since the cube's own snapshot: the figure would mix two states of the
    database. ``consistent`` reads it again, every column in one snapshot."""


# Set while a read is made again after ``StaleCube``: the cube is read anew with every column in
# one read transaction, and its columns are not checked again during that read.
_ATOMIC: Final[ContextVar[bool]] = ContextVar("genre_history_atomic", default=False)
# Set while a figure is counted (``GenreCube.remembered``): a plays copy that could not be read
# marks it, so that figure is not remembered (the next one reads the copy again).
_UNCACHED: Final[ContextVar[list[bool] | None]] = ContextVar("genre_history_uncached", default=None)


def not_remembered() -> None:
    """The figure being counted (``GenreCube.remembered``) is not remembered: the next same
    read counts it again (a plays copy that could not be read, or one other than the copy the
    figure is named after)."""

    marks = _UNCACHED.get()
    if marks is not None:
        marks.append(True)


def consistent[**P, R](read: Callable[P, R]) -> Callable[P, R]:
    """``read``, made again with every column in one snapshot when a later column found the
    database changed under the first cube (``StaleCube``). The second read cannot be stale: it
    reads the tracks, the original years and the facts in one transaction."""

    @functools.wraps(read)
    def wrapper(*args: P.args, **keywords: P.kwargs) -> R:
        try:
            return read(*args, **keywords)
        except StaleCube:
            token = _ATOMIC.set(True)
            try:
                return read(*args, **keywords)
            finally:
                _ATOMIC.reset(token)

    return wrapper


_SNAPSHOT_SQL: Final = "SELECT name, generation FROM data_generations"


def _snapshot(session: Session) -> Generations | None:
    """The cube's change generations as this session's read transaction sees them (a first
    read fixes a transaction's snapshot); None for a copy without them."""

    connection = session.connection()
    driver = getattr(connection.connection, "driver_connection", None)
    try:
        if driver is None:  # pragma: no cover - every supported engine has one
            rows = list(connection.exec_driver_sql(_SNAPSHOT_SQL))
        else:
            cursor = driver.cursor()
            try:
                cursor.execute(_SNAPSHOT_SQL)
                rows = list(cursor.fetchall())
            finally:
                cursor.close()
    except Exception:  # an older copy without the counters: nothing is remembered
        return None
    found = {str(name): int(value) for name, value in rows}
    if any(name not in found for name in CUBE_GENERATIONS):
        return None
    return tuple((name, found[name]) for name in CUBE_GENERATIONS)


def _current(factory: Factory) -> tuple[str, Generations | None]:
    """The database's identity and its change generations now (read before the data)."""

    try:
        with factory() as session:
            return database_instance(session), _snapshot(session)
    except Exception:  # a locked or closed database: nothing is remembered
        return "", None


def check_snapshot(session: Session, cube: GenreCube) -> None:
    """Raise ``StaleCube`` when this transaction's generations are not the cube's own."""

    if cube.snapshot is not None and _snapshot(session) != cube.snapshot:
        raise StaleCube


# The mood measurements move no change generation: a cheap fingerprint of them (one pass of
# their table) tells when the facts must be read again. Weighted by track, so two tracks
# trading moods still change it; a new measurement rewrites its confidence too.
_MOODS_VERSION: Final = (
    "SELECT COUNT(*), MAX(track_id), TOTAL(track_id * LENGTH(COALESCE(mood, ''))), "
    "TOTAL(track_id * COALESCE(mood_confidence, 0)), "
    "TOTAL(COALESCE(energy_raw, 0) + COALESCE(valence_raw, 0)), "
    "GROUP_CONCAT(DISTINCT profile) FROM track_mood_observations"
)


# 0.8.64: the measured tempo and key (migration 0170) fill a track without such tags. Their
# change counter (``data_generations`` ``measurements``, bumped by trigger in the writer's own
# transaction on every insert, update and delete, an invalidation included) tells when the facts
# must be read again.
_MEASURED_VERSION: Final = "SELECT generation FROM data_generations WHERE name = 'measurements'"


def _facts_version(session: Session) -> object:
    try:
        row = session.connection().exec_driver_sql(_MOODS_VERSION).first()
    except Exception:  # an older copy without measurements: the facts' tags alone
        return None
    try:
        measured = session.connection().exec_driver_sql(_MEASURED_VERSION).first()
    except Exception:  # a copy from before 0.8.64: the mood measurements alone
        measured = None
    if row is None:
        return None
    return tuple(row) if measured is None else (*tuple(row), *tuple(measured))


@dataclass(frozen=True, slots=True)
class CubeRules:
    """What shapes the counts: the junk genres and the rules for Other and several genres
    (the settings), and the settings' default year and artist matching (a read's own choice
    wins; they never change the cube)."""

    junk: tuple[str, ...]
    other: OtherRule
    counting: Counting
    basis: DateBasis = DEFAULT_BASIS
    matching: ArtistMatching = DEFAULT_MATCHING
    plays: str = DEFAULT_PLAYS_COMBINE


def rules_from_settings(settings: object, junk: Sequence[str]) -> CubeRules:
    other = getattr(settings, "genres_over_time_other", DEFAULT_OTHER)
    counting = getattr(settings, "genres_over_time_counting", DEFAULT_COUNTING)
    chosen = getattr(settings, "genres_over_time_year", DEFAULT_BASIS)
    basis: DateBasis = (
        "release" if chosen == "release" else ("added" if chosen == "added" else DEFAULT_BASIS)
    )
    matching = getattr(settings, "genres_over_time_artist_names", DEFAULT_MATCHING)
    plays = getattr(settings, "genres_over_time_plays", DEFAULT_PLAYS_COMBINE)
    return CubeRules(
        tuple(junk),
        "always" if other == "always" else "when_alone",
        "full" if counting == "full" else "split",
        basis,
        "exact" if matching == "exact" else "variants",
        plays if plays in {"sum", "highest", "per_source"} else DEFAULT_PLAYS_COMBINE,
    )


_RULE_SETTINGS: Final = (
    "junk_genres",
    "genres_over_time_other",
    "genres_over_time_counting",
    "genres_over_time_year",
    "genres_over_time_artist_names",
    "genres_over_time_plays",
)
_RULES_KEPT: Final = 16
_rules_cache: dict[str | None, CubeRules] = {}
_rules_lock = threading.Lock()


def read_rules(session: Session) -> CubeRules:
    """The rules the saved settings name. The settings document is read as text (one row) and
    parsed only when it changed: a figure read does not pay for loading every setting."""

    raw = session.execute(
        text("SELECT value FROM app_settings WHERE key = :key"), {"key": USER_SETTINGS_KEY}
    ).scalar()
    text_value = raw if isinstance(raw, str) else None
    with _rules_lock:
        found = _rules_cache.get(text_value)
    if found is not None:
        return found
    settings: object = None
    if text_value is not None:
        try:
            document = json.loads(text_value)
        except ValueError:
            document = None
        if isinstance(document, dict):
            settings = SimpleNamespace(
                **{name: document[name] for name in _RULE_SETTINGS if name in document}
            )
    found = rules_from_settings(settings, junk_genres_of(settings))
    with _rules_lock:
        if len(_rules_cache) >= _RULES_KEPT:
            _rules_cache.clear()
        _rules_cache[text_value] = found
    return found


_COLUMNS: Final = (
    "ids",
    "genres",
    "release_year",
    "added_year",
    "album",
    "album_title",
    "artist",
    "album_artist",
    "artist_key",
    "album_artist_key",
    "owner_key",
    "owner",
    "library_artist",
    "stored",
)


class _RangeColumn[T](Sequence[T]):
    """An optional column of a year range, indexed through the whole library's rows.

    Moving the year handles needs the genres, dates and track ids right away. Copying all
    the artist, album and spelling columns as well made every other step pay for a garbage
    collection of large tuples even when the figure used none of their values.
    """

    __slots__ = ("_positions", "_values")

    def __init__(self, positions: tuple[int, ...], values: Sequence[T]) -> None:
        self._positions = positions
        self._values = values

    def __len__(self) -> int:
        return len(self._positions)

    @overload
    def __getitem__(self, index: int) -> T: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[T, ...]: ...

    def __getitem__(self, index: int | slice) -> T | tuple[T, ...]:
        if isinstance(index, slice):
            return _take(self._positions[index], self._values)
        return self._values[self._positions[index]]

    def __iter__(self) -> Iterator[T]:
        return (self._values[index] for index in self._positions)


@dataclass(slots=True)
class GenreCube:
    """The Library's tracks as the figures count them (columns of equal length)."""

    rules: CubeRules
    filters: AnalyticsFilters
    family_map: GenreFamilyMap
    version: GenreDataVersion
    ids: Sequence[int]
    genres: Sequence[TrackGenres]
    release_year: Sequence[int | None]
    added_year: Sequence[int | None]
    album: Sequence[str | None]
    album_title: Sequence[str | None]
    artist: Sequence[str | None]
    album_artist: Sequence[str | None]
    artist_key: Sequence[str | None]
    album_artist_key: Sequence[str | None]
    owner_key: Sequence[str | None]
    owner: Sequence[str | None]
    # The Library's own artist key (``analytics_expressions.artist_key``): what its "N artists"
    # counts, so the artists measure agrees with it.
    library_artist: Sequence[str | None]
    # Each track's stored genres and genre tag (what ``genres`` was placed from).
    stored: Sequence[tuple[str | None, str | None]] = ()
    # The change generations the read's own transaction saw (None for a copy without them), and
    # the database's identity (``store.database_instance``).
    snapshot: Generations | None = None
    instance: str = ""
    _original: Sequence[int | None] | None = None
    # Per source: the copy's version (``plays.source_version``), the plays and the read.
    _source_plays: dict[tuple[str, bool], tuple[object, list[int], SourcePlays]] = field(
        default_factory=dict
    )
    _facts: dict[str, list[Any]] | None = None
    _facts_version: object = None
    mood_key: object = field(default_factory=object, compare=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _factory: Factory | None = None
    _figures: dict[tuple[object, ...], object] = field(default_factory=dict)
    # 0.8.64: a cube kept to one year range (``within``): the range, whether the tracks of an
    # unknown year stay in it (a series reports them), the whole cube and its rows here.
    span: YearSpan | None = None
    unknown_kept: bool = False
    _parent: GenreCube | None = None
    _positions: tuple[int, ...] = ()
    _spans: OrderedDict[tuple[YearSpan, bool], GenreCube] = field(default_factory=OrderedDict)

    def __post_init__(self) -> None:
        # Tuples, not lists: a tuple of numbers and texts leaves the garbage collector's lists
        # after its first look, so a full collection (which holds the interpreter lock) no
        # longer walks every column of every track.
        for name in _COLUMNS:
            value = getattr(self, name)
            if not isinstance(value, (tuple, _RangeColumn)):
                setattr(self, name, tuple(value))

    def __len__(self) -> int:
        return len(self.ids)

    @property
    def root(self) -> GenreCube:
        """The whole cube (itself unless this is a year range's)."""

        return self._parent if self._parent is not None else self

    def within(self, span: YearSpan | None, *, unknown: bool = False) -> GenreCube:
        """0.8.64: this cube kept to the tracks whose year by ``span.basis`` is in ``span``
        (and, with ``unknown``, the tracks without a year by it), made in memory from this
        cube's columns and kept with it (the last ``SPANS_KEPT``). None: this cube."""

        if span is None:
            return self
        root = self.root
        key = (span, unknown)
        with root._lock:
            found = root._spans.get(key)
            if found is not None:
                root._spans.move_to_end(key)
                return found
        years = root.years(span.basis)
        first, last = span.first, span.last
        positions = tuple(
            index
            for index, year in enumerate(years)
            if (year is None and unknown) or (year is not None and first <= year <= last)
        )
        made = _cut(root, positions, span, unknown)
        with root._lock:
            root._spans[key] = made
            while len(root._spans) > SPANS_KEPT:
                root._spans.popitem(last=False)
        return made

    def _cut_values[T](self, values: Sequence[T]) -> list[T]:
        if not self._positions:
            return []
        return list(_take(self._positions, values))

    def remembered(self, key: tuple[object, ...], compute: Callable[[], Any]) -> Any:
        """A figure counted from this cube, remembered with it (the same arguments give the
        same figure until the Library changes and a new cube is read)."""

        with self._lock:
            if key in self._figures:
                return self._figures[key]
        marks: list[bool] = []
        token = _UNCACHED.set(marks)
        try:
            found = compute()
        finally:
            _UNCACHED.reset(token)
        if marks:  # counted from a plays copy that could not be read: the next read tries again
            return found
        with self._lock:
            self._figures[key] = found
            if len(self._figures) > FIGURES_KEPT:
                self._figures.pop(next(iter(self._figures)))
        return found

    def years(self, basis: DateBasis) -> Sequence[int | None]:
        if basis == "played":
            # 0.8.64: a track has no one year played (``played_years.played_index``).
            raise ValueError("A track has no one year played: its plays are counted by year.")
        if basis == "added":
            return self.added_year
        if basis == "original":
            return self.original_years()
        return self.release_year

    def original_years(self) -> Sequence[int | None]:
        """The original release years: read with the tracks when the settings' year is the
        original one, else on first use, in a transaction that checks the cube's snapshot
        (``StaleCube``)."""

        with self._lock:
            if self._original is not None:
                return self._original
        parent = self._parent
        found = (
            tuple(self._cut_values(parent.original_years()))
            if parent is not None
            else tuple(_read_original(self))
        )
        with self._lock:
            if self._original is None:
                self._original = found
            return self._original

    def plays(
        self, sources: Sequence[PlaysSource]
    ) -> tuple[dict[str, list[int]], tuple[PlaysSourceInfo, ...]]:
        """Each source's plays per track (aligned with ``ids``), read once per cube, and what
        each source holds (a year range's: the whole cube's, cut to its rows)."""

        parent = self._parent
        if parent is not None:
            whole, whole_infos = parent.plays(sources)
            cut = {source: self._cut_values(values) for source, values in whole.items()}
            return cut, tuple(
                replace(
                    info,
                    tracks=sum(1 for value in cut.get(info.source, ()) if value > 0),
                    plays=sum(cut.get(info.source, ())),
                )
                for info in whole_infos
            )
        found: dict[str, list[int]] = {}
        infos: list[PlaysSourceInfo] = []
        factory = self._factory
        for source in sources:
            version = source_version(source, factory) if factory is not None else None
            with self._lock:
                kept = self._source_plays.get(self._plays_slot(source))
            if kept is not None and kept[0] == version and not unreadable_version(version):
                values, read = kept[1], kept[2]
            else:
                failed = unreadable_version(version)
                try:
                    read = (
                        source.read(factory, self.ids)
                        if factory is not None
                        else SourcePlays({}, None, "")
                    )
                except Exception:  # an unreadable copy: no plays now, read again next time
                    read = unreadable_plays(source.label)
                    failed = True
                values = [int(read.plays.get(record, 0)) for record in self.ids]
                if failed:
                    marks = _UNCACHED.get()
                    if marks is not None:
                        marks.append(True)
                else:
                    with self._lock:
                        self._source_plays[self._plays_slot(source)] = (version, values, read)
            found[source.source] = values
            infos.append(source_info(source, values, read))
        return found, tuple(infos)

    @staticmethod
    def _plays_slot(source: PlaysSource) -> tuple[str, bool]:
        # A bounded slot per period. The version within it includes account, copy and day.
        return source.source, getattr(source, "since", None) is not None

    def keep_totals(
        self, source: PlaysSource, version: object, values: list[int], read: SourcePlays
    ) -> None:
        """Share a verified dated read's totals with views that need no dates."""
        with self._lock:
            self._source_plays[self._plays_slot(source)] = (version, values, read)

    def plays_key(self, sources: Sequence[PlaysSource]) -> tuple[object, ...]:
        """What a figure of these sources' plays is remembered under: each source and the
        version of its copy (a new Plex snapshot or daily copy is another figure)."""

        if self._parent is not None:
            return self._parent.plays_key(sources)
        factory = self._factory
        return tuple(
            (source.source, source_version(source, factory) if factory is not None else None)
            for source in sources
        )

    def facts(self) -> dict[str, list[Any]]:
        """Each track's mood, tempo band and key (``genre_history_expressions``), and its tempo
        in beats per minute (``bpm``, None without one). Kept with
        the mood measurements' fingerprint they were read with (``facts_version``), read again
        when it moved, each time in a transaction that checks the cube's snapshot (a year
        range's: the whole cube's, cut to its rows)."""

        parent = self._parent
        if parent is not None:
            whole = parent.facts()
            version = parent.facts_version
            with self._lock:
                if self._facts is not None and self._facts_version == version:
                    return self._facts
            cut = {name: self._cut_values(values) for name, values in whole.items()}
            with self._lock:
                self._facts, self._facts_version = cut, version
            return cut
        with self._lock:
            kept = self._facts
        if kept is not None and _ATOMIC.get():  # read with the tracks, in their transaction
            return kept
        factory = self._factory
        if factory is None:
            unknown = ["unknown"] * len(self.ids)
            return {
                "mood": unknown,
                "tempo": list(unknown),
                "key": list(unknown),
                "measured": [""] * len(self.ids),
                "bpm": [None] * len(self.ids),
            }
        with factory() as session:
            _begin_read(session)
            check_snapshot(session, self)
            version = _facts_version(session)
            with self._lock:
                if self._facts is not None and self._facts_version == version:
                    return self._facts
            found = _facts_rows(session, self.ids, self.filters, self.rules.junk)
        with self._lock:
            self._facts, self._facts_version = found, version
        return found

    @property
    def facts_version(self) -> object:
        """The mood measurements' fingerprint of the facts last read (part of a fact
        figure's key)."""

        if self._parent is not None:
            return self._parent.facts_version
        with self._lock:
            return self._facts_version


def _take[T](positions: tuple[int, ...], values: Sequence[T]) -> tuple[T, ...]:
    """``values`` at ``positions``, as a tuple (one C-level pass)."""

    if not positions:
        return ()
    if len(positions) == 1:
        return (values[positions[0]],)
    found: tuple[T, ...] = operator.itemgetter(*positions)(values)
    return found


def _cut(root: GenreCube, positions: tuple[int, ...], span: YearSpan, unknown: bool) -> GenreCube:
    """``root`` kept to ``positions`` (its rows of one year range; see ``GenreCube.within``)."""

    with root._lock:
        original = root._original
    # Its own version: every figure counted from it (and every layout keyed by that figure's
    # version) differs from the whole library's and from another range's, even at equal sizes;
    # its tracks are the range's (the tree's root total).
    kept = "+unknown" if unknown else ""
    version = replace(
        root.version,
        key=f"{root.version.key}|years:{span.basis}:{span.first}-{span.last}{kept}",
        tracks=len(positions),
    )
    return GenreCube(
        rules=root.rules,
        filters=root.filters,
        family_map=root.family_map,
        version=version,
        ids=_take(positions, root.ids),
        genres=_take(positions, root.genres),
        release_year=_take(positions, root.release_year),
        added_year=_take(positions, root.added_year),
        album=_RangeColumn(positions, root.album),
        album_title=_RangeColumn(positions, root.album_title),
        artist=_RangeColumn(positions, root.artist),
        album_artist=_RangeColumn(positions, root.album_artist),
        artist_key=_RangeColumn(positions, root.artist_key),
        album_artist_key=_RangeColumn(positions, root.album_artist_key),
        owner_key=_RangeColumn(positions, root.owner_key),
        owner=_RangeColumn(positions, root.owner),
        library_artist=_RangeColumn(positions, root.library_artist),
        stored=_RangeColumn(positions, root.stored) if root.stored else (),
        snapshot=root.snapshot,
        instance=root.instance,
        _original=None if original is None else _take(positions, original),
        _factory=root._factory,
        span=span,
        unknown_kept=unknown,
        _parent=root,
        _positions=positions,
    )


def _facts_rows(
    session: Session, ids: Sequence[int], filters: AnalyticsFilters, junk: Sequence[str]
) -> dict[str, list[Any]]:
    track = InventoryRecordModel
    by_id: dict[int, tuple[str, str, str, str, float | None]] = {}
    with _mapped(session):
        statement = select(
            track.id,
            mood_value(track),
            tempo_bpm(track),
            key_value(track),
            measured_facts(track),
        ).where(*_scope(session, filters, junk))
        for record, mood, bpm, key, measured in session.connection().execute(statement):
            tempo = float(bpm) if bpm is not None and bpm > 0 else None
            by_id[int(record)] = (
                str(mood),
                tempo_band(tempo),
                str(key),
                str(measured or ""),
                tempo,
            )
    rows = [by_id.get(record, ("unknown", "unknown", "unknown", "", None)) for record in ids]
    return {
        "mood": [row[0] for row in rows],
        "tempo": [row[1] for row in rows],
        "key": [row[2] for row in rows],
        # "t" or "k" for a measurement without a tag. Uppercase marks a retained field.
        "measured": [row[3] for row in rows],
        "bpm": [row[4] for row in rows],
    }


def original_statement() -> Any:
    """The earliest original release year of each track's applied matches. Migration 0160's
    index ``ix_candidates_applied_original`` (status, track, original date) covers it: the
    applied matches come in track order and the matches' own pages are never read."""

    matches = _CANDIDATES
    year = applied_original_year(matches.c.original_release_date)
    return (
        select(matches.c.inventory_record_id, func.min(year))
        .where(matches.c.status == "applied")
        .group_by(matches.c.inventory_record_id)
    )


def _read_original(cube: GenreCube) -> list[int | None]:
    """Each track's original release year: the earliest of its applied matches' original
    release years (``genre_history_expressions.original_year``'s rule), else its release year.
    One read of the applied matches (``original_statement``), not one per track."""

    factory = cube._factory
    if factory is None:
        return list(cube.release_year)
    with factory() as session:
        _begin_read(session)
        check_snapshot(session, cube)
        return _original_rows(session, cube.ids, cube.release_year)


def _original_rows(
    session: Session, ids: Sequence[int], release: Sequence[int | None]
) -> list[int | None]:
    found: dict[int, int] = {}
    for record, earliest in session.connection().execute(original_statement()):
        if earliest is not None:
            found[int(record)] = int(earliest)
    return [found.get(record, year) for record, year in zip(ids, release, strict=True)]


def _scope(session: Session, filters: AnalyticsFilters, junk: Sequence[str]) -> list[Any]:
    base = library_filter(session)
    track = InventoryRecordModel
    return [*scope_expressions(base, track), *filters_expressions(track, filters, junk)]


def where_for_factory(
    session: Session, filters: AnalyticsFilters, junk: Sequence[str]
) -> Callable[[Any], list[Any]]:
    """The scope and filters over any alias of the inventory (the drill-downs' ``where_for``)."""

    base = library_filter(session)

    def where_for(alias: Any) -> list[Any]:
        return [*scope_expressions(base, alias), *filters_expressions(alias, filters, junk)]

    return where_for


def read_statement(session: Session, filters: AnalyticsFilters, junk: Sequence[str]) -> Any:
    """The one read of the Library's tracks. Every column it reads and compares is in the
    covering index ``ix_inventory_genre_history`` (migration 0160), so SQLite answers it from
    the index alone, a small fraction of the table's pages."""

    track = InventoryRecordModel
    return select(
        track.id,
        track.genres,
        track.genre,
        known_year(track),
        added_year(track),
        album_key(track),
        track.album,
        track.artist,
        track.album_artist,
        artist_key(track),
    ).where(*_scope(session, filters, junk))


def _read(
    factory: Factory,
    rules: CubeRules,
    filters: AnalyticsFilters,
    generations: Generations | None,
    *,
    instance: str = "",
    eager: bool = False,
) -> GenreCube:
    """One read of the Library's tracks, in one read transaction that also notes its change
    generations (the cube's ``snapshot``) and reads the original years when the settings' year
    is the original one. ``eager`` (a read made again after ``StaleCube``) reads the original
    years and the facts there too: every column of the figure from one snapshot."""

    started = time.perf_counter()
    family_map = bundled_family_map()
    ids: list[int] = []
    placed: list[TrackGenres] = []
    release: list[int | None] = []
    added: list[int | None] = []
    albums: list[str | None] = []
    titles: list[str | None] = []
    artists: list[str | None] = []
    album_artists: list[str | None] = []
    artist_keys: list[str | None] = []
    album_artist_keys: list[str | None] = []
    owner_keys: list[str | None] = []
    owners: list[str | None] = []
    library_artists: list[str | None] = []
    place = family_map.track_genres
    # Per read, each distinct stored value is placed once and each distinct name keyed once
    # (plain dictionaries: a Library has a few thousand of each).
    placements: dict[tuple[str | None, str | None], TrackGenres] = {}
    names: dict[str | None, tuple[str | None, str | None]] = {None: (None, None)}

    def named(value: str | None) -> tuple[str | None, str | None]:
        found = names.get(value)
        if found is None:
            found = ((value or "").strip() or None, artist_match_key(value, "exact"))
            names[value] = found
        return found

    junk, other, counting = rules.junk, rules.other, rules.counting
    stored_values: list[tuple[str | None, str | None]] = []
    pairs: dict[tuple[str | None, str | None], tuple[str | None, str | None]] = {}
    # Not memory-mapped (unlike Analytics' table scans): the read is a covering index scan
    # (migration 0160). On fresh production copies out of the operating system's cache, its
    # ordinary reads (which the cache manager can read ahead) measured faster than a mapped
    # file's page faults, 14.5 s against 21.3 s; warm, the two take the same (about 1 s).
    original: list[int | None] | None = None
    facts: dict[str, list[str]] | None = None
    facts_version: object = None
    with factory() as session:
        _begin_read(session)
        snapshot = _snapshot(session)
        statement = read_statement(session, filters, rules.junk)
        for batch in _batches(session, statement):
            pause_for_gui()
            for row in batch:
                (
                    record,
                    genres,
                    genre,
                    year,
                    added_at,
                    album,
                    title,
                    artist,
                    album_artist,
                    sql_artist,
                ) = row
                ids.append(record)
                stored = (genres, genre)
                found = placements.get(stored)
                if found is None:
                    found = place(genres, genre, junk, other, counting)
                    placements[stored] = found
                    pairs[stored] = stored
                # One tuple per distinct value, shared: fewer objects for the collector.
                stored_values.append(pairs[stored])
                placed.append(found)
                release.append(year)
                added.append(added_at)
                albums.append(album)
                titles.append(named(title)[0])
                artist_text, artist_exact = named(artist)
                album_artist_text, album_artist_exact = named(album_artist)
                artists.append(artist_text)
                album_artists.append(album_artist_text)
                artist_keys.append(artist_exact)
                album_artist_keys.append(album_artist_exact)
                owner = album_artist_text or artist_text
                owners.append(owner)
                owner_keys.append(album_artist_exact if album_artist_text else artist_exact)
                library_artists.append(sql_artist)
        if eager or rules.basis == "original":
            original = _original_rows(session, ids, release)
        if eager:
            facts_version = _facts_version(session)
            facts = _facts_rows(session, ids, filters, rules.junk)
    seconds = time.perf_counter() - started
    seen = snapshot if snapshot is not None else generations
    version = GenreDataVersion(
        key=_version_key(seen, rules, filters),
        generations=seen or (),
        counting=rules.counting,
        other=rules.other,
        read_at=datetime.now(UTC),
        tracks=len(ids),
        seconds=round(seconds, 3),
    )
    return GenreCube(
        rules=rules,
        filters=filters,
        family_map=family_map,
        version=version,
        ids=ids,
        genres=placed,
        release_year=release,
        added_year=added,
        album=albums,
        album_title=titles,
        artist=artists,
        album_artist=album_artists,
        artist_key=artist_keys,
        album_artist_key=album_artist_keys,
        owner_key=owner_keys,
        owner=owners,
        library_artist=library_artists,
        stored=stored_values,
        snapshot=snapshot,
        instance=instance,
        _original=None if original is None else tuple(original),
        _facts=facts,
        _facts_version=facts_version,
        _factory=factory,
    )


def paced[T](items: Iterable[T], every: int = 512) -> Iterator[T]:
    """``items``, leaving the interpreter lock to a busy GUI thread every ``every`` items
    (``gui_yield.pause_for_gui``): a read on a worker thread never stalls the window long."""

    for index, item in enumerate(items):
        if not index % every:
            pause_for_gui()
        yield item


def _batches(session: Session, statement: Any) -> Any:
    """The statement's rows in batches, from SQLite's own cursor when the statement compiles to
    positional parameters (SQLAlchemy's row processing would add a quarter to the read), else
    through SQLAlchemy."""

    connection = session.connection()
    compiled = statement.compile(
        dialect=connection.dialect, compile_kwargs={"render_postcompile": True}
    )
    driver = getattr(connection.connection, "driver_connection", None)
    order = getattr(compiled, "positiontup", None)
    if driver is None or order is None:
        result = connection.execute(statement)
        yield from iter(lambda: result.fetchmany(FETCH_ROWS), [])
        return
    cursor = driver.cursor()
    try:
        cursor.execute(str(compiled), [compiled.params[name] for name in order])
        while batch := cursor.fetchmany(FETCH_ROWS):
            yield batch
    finally:
        cursor.close()


def _store_key(
    generations: Generations,
    rules: CubeRules,
    filters: AnalyticsFilters,
    marker: Any,
    instance: str,
) -> dict[str, Any]:
    return {
        "instance": instance,
        "generations": [list(item) for item in generations],
        "tracks": list(marker),
        "junk": list(rules.junk),
        "other": rules.other,
        "counting": rules.counting,
        "filters": filters.document(),
        "family_map": bundled_family_map().fingerprint,
    }


def _from_store(
    factory: Factory,
    rules: CubeRules,
    filters: AnalyticsFilters,
    generations: Generations,
    columns: dict[str, Any],
    seconds: float,
    instance: str,
) -> GenreCube:
    family_map = bundled_family_map()
    placements: dict[tuple[str | None, str | None], TrackGenres] = {}
    placed: list[TrackGenres] = []
    for pair in paced(columns["stored"]):
        found = placements.get(pair)
        if found is None:
            found = family_map.track_genres(
                pair[0], pair[1], rules.junk, rules.other, rules.counting
            )
            placements[pair] = found
        placed.append(found)
    version = GenreDataVersion(
        key=_version_key(generations, rules, filters),
        generations=generations,
        counting=rules.counting,
        other=rules.other,
        read_at=datetime.now(UTC),
        tracks=len(columns["ids"]),
        seconds=round(seconds, 3),
    )
    cube = GenreCube(
        rules=rules,
        filters=filters,
        family_map=family_map,
        version=version,
        ids=columns["ids"],
        genres=placed,
        release_year=columns["release_year"],
        added_year=columns["added_year"],
        album=columns["album"],
        album_title=columns["album_title"],
        artist=columns["artist"],
        album_artist=columns["album_artist"],
        artist_key=columns["artist_key"],
        album_artist_key=columns["album_artist_key"],
        owner_key=columns["owner_key"],
        owner=columns["owner"],
        library_artist=columns["library_artist"],
        stored=columns["stored"],
        snapshot=generations,
        instance=instance,
        _factory=factory,
    )
    original = columns.get("original_year")
    cube._original = None if original is None else tuple(original)
    return cube


def _columns(cube: GenreCube) -> dict[str, Any]:
    return {
        "ids": cube.ids,
        "release_year": cube.release_year,
        "added_year": cube.added_year,
        "original_year": cube._original,
        "album": cube.album,
        "album_title": cube.album_title,
        "artist": cube.artist,
        "album_artist": cube.album_artist,
        "artist_key": cube.artist_key,
        "album_artist_key": cube.album_artist_key,
        "owner_key": cube.owner_key,
        "owner": cube.owner,
        "library_artist": cube.library_artist,
        "stored": cube.stored,
    }


def _version_key(
    generations: Generations | None, rules: CubeRules, filters: AnalyticsFilters
) -> str:
    parts = [f"{name}={value}" for name, value in generations or ()] or ["unversioned"]
    parts += [rules.counting, rules.other, f"junk={len(rules.junk)}"]
    if filters.active:
        parts.append("filtered")
    return ";".join(parts)


def _engine_of(factory: object) -> object | None:
    keywords = getattr(factory, "kw", None)
    return keywords.get("bind") if isinstance(keywords, dict) else None


@dataclass(slots=True)
class MoodColumns:
    """Current measurements in the shared read's order. NaN stands for an absent axis."""

    tempo: array[float]
    brightness: array[float]
    intensity: array[float]
    mood: list[str | None]


class CubeCache:
    """The cubes remembered for the process (``CUBES_KEPT``), never stale: keyed by the change
    generations (read before the data), the rules and the filters, for one database at a time.
    Concurrent callers of one cube wait for the first read."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: weakref.ref[Any] | None = None
        self._cubes: OrderedDict[tuple[object, ...], GenreCube] = OrderedDict()
        self._gates: dict[tuple[object, ...], threading.Lock] = {}
        self._store: CubeStore | None = None
        self._mood_map: tuple[object, object, MoodColumns] | None = None
        self._writer: threading.Thread | None = None
        self.reads = 0
        self.hits = 0
        self.loads = 0

    def configure_store(self, folder: Path | None) -> None:
        """Keep reads on disk in ``folder`` between app starts (``store``); None stops it.
        The desktop and the automation server pass their cache folder's ``genre-history``."""

        with self._lock:
            if folder is None:
                self._store = None
            elif self._store is None or self._store.folder != folder:
                self._store = CubeStore(folder)

    def clear(self) -> None:
        with self._lock:
            self._cubes.clear()
            self._engine = None
            self._mood_map = None

    def mood_columns(
        self, key: object, version: object, load: Callable[[], MoodColumns]
    ) -> MoodColumns:
        """Keep one set of numeric columns, without retaining the cube after eviction."""
        with self._lock:
            kept = self._mood_map
            if kept is not None and kept[0] is key and kept[1] == version:
                return kept[2]
        columns = load()
        with self._lock:
            self._mood_map = (key, version, columns)
        return columns

    def _stored(
        self,
        factory: Factory,
        rules: CubeRules,
        filters: AnalyticsFilters,
        generations: Generations,
        instance: str,
    ) -> GenreCube | None:
        store = self._store
        if store is None:
            return None
        started = time.perf_counter()
        try:
            with factory() as session:
                identity = database_identity(session)
                marker = library_marker(session)
        except Exception:  # an unreadable marker: read the Library itself
            return None
        if identity is None:
            return None
        columns = store.load(identity, _store_key(generations, rules, filters, marker, instance))
        if columns is None:
            return None
        self.loads += 1
        return _from_store(
            factory,
            rules,
            filters,
            generations,
            columns,
            time.perf_counter() - started,
            instance,
        )

    def _keep(self, factory: Factory, cube: GenreCube) -> None:
        """After a fresh read: the read written to the store in the background, under the
        generations of its own snapshot."""

        store = self._store
        if store is None or cube.snapshot is None:
            return
        try:
            with factory() as session:
                identity = database_identity(session)
                marker = library_marker(session)
        except Exception:  # no marker, no store
            return
        if identity is None:
            return
        key = _store_key(cube.snapshot, cube.rules, cube.filters, marker, cube.instance)
        columns = _columns(cube)

        def write() -> None:
            # A full or read-only cache folder: the next start reads the Library again.
            with suppress(OSError):
                store.save(identity, key, columns)

        writer = threading.Thread(target=write, name="genre-history-store", daemon=True)
        self._writer = writer
        writer.start()

    def flush_store(self, timeout: float = 30.0) -> None:
        """Wait for the last stored read to be written (tests, and a clean exit)."""

        writer = self._writer
        if writer is not None:
            writer.join(timeout)

    def cube(
        self,
        factory: Factory,
        *,
        filters: AnalyticsFilters | None = None,
        rules: CubeRules | None = None,
    ) -> tuple[GenreCube, bool]:
        """The cube, and whether it came from memory."""

        chosen = filters or AnalyticsFilters()
        engine = _engine_of(factory)
        instance, generations = _current(factory)
        if rules is None:
            with factory() as session:
                rules = read_rules(session)
        # Made again after ``StaleCube``: a new cube, every column in one transaction.
        atomic = _ATOMIC.get()
        if engine is None or generations is None:
            self.reads += 1
            read = _read(factory, rules, chosen, generations, instance=instance, eager=atomic)
            return read, False
        state = (instance, generations)
        key: tuple[object, ...] = (instance, generations, rules, chosen)
        with self._lock:
            if self._engine is None or self._engine() is not engine:
                self._cubes.clear()
                self._mood_map = None
                self._engine = weakref.ref(engine)
            for kept in list(self._cubes):
                if kept[:2] != state:
                    del self._cubes[kept]
            found = None if atomic else self._cubes.get(key)
            if found is not None:
                self._cubes.move_to_end(key)
                self.hits += 1
                return found, True
            gate = self._gates.setdefault(key, threading.Lock())
        with gate:
            if not atomic:
                with self._lock:
                    found = self._cubes.get(key)
                    if found is not None:
                        self.hits += 1
                        return found, True
            cube = None if atomic else self._stored(factory, rules, chosen, generations, instance)
            if cube is None:
                cube = _read(factory, rules, chosen, generations, instance=instance, eager=atomic)
                self._keep(factory, cube)
            # Kept under the generations its own snapshot saw (newer when a write came between).
            kept_key = (instance, cube.snapshot or generations, rules, chosen)
            with self._lock:
                self.reads += 1
                self._cubes[kept_key] = cube
                while len(self._cubes) > CUBES_KEPT:
                    self._cubes.popitem(last=False)
                self._gates.pop(key, None)
            return cube, False


CUBES: Final = CubeCache()


def configure_store(folder: Path | None) -> None:
    """Keep the shared read on disk between app starts (see ``CubeCache.configure_store``)."""

    CUBES.configure_store(folder)


def read_cube(
    factory: Factory,
    *,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
) -> tuple[GenreCube, bool]:
    """The Library's tracks as the figures count them, remembered while nothing changed, and
    whether the cube came from memory."""

    return CUBES.cube(factory, filters=filters, rules=rules)


__all__ = [
    "CUBES",
    "CUBE_GENERATIONS",
    "CubeCache",
    "CubeRules",
    "GenreCube",
    "StaleCube",
    "check_snapshot",
    "configure_store",
    "consistent",
    "not_remembered",
    "original_statement",
    "paced",
    "read_cube",
    "read_rules",
    "read_statement",
    "rules_from_settings",
    "where_for_factory",
]
