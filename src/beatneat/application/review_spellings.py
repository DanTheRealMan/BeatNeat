"""Inventory spelling counts shared by Review projections in one process."""

import json
from collections import Counter, UserDict
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from threading import Lock
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from beatneat.application.album_spelling import LibraryAlbumSpellings
from beatneat.application.credit_spelling import LibraryArtistSpellings
from beatneat.application.worker_reads import writes_pending
from beatneat.config import UserSettings
from beatneat.db.data_generations import Generations, read_session_generations
from beatneat.db.inventory_scope import library_sql
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.review_spelling_index import (
    ALBUM_ARTIST_INDEX,
    ALBUM_INDEX,
    ARTIST_INDEX,
    LOOSE_ALBUM_ARTIST_INDEX,
    LOOSE_ARTIST_INDEX,
    SpellingIndex,
    spelling_indexes_available,
)
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import artist_spelling_key, clean_spelling, loose_spelling_key


class _Counts[T]:
    def __init__(self, value: T | None = None) -> None:
        self._value = value
        self._lock = Lock()

    def peek(self) -> T | None:
        return self._value

    def read(self, load: Callable[[], T]) -> T:
        value = self._value
        if value is not None:
            return value
        with self._lock:
            if self._value is None:
                self._value = load()
            return self._value


class _InventorySpellings:
    def __init__(self) -> None:
        self.artists = _Counts[LibraryArtistSpellings]()
        self.albums = _Counts[LibraryAlbumSpellings]()
        self.artist_keys = _KeyCounts[Counter[str]]()
        self.album_artist_keys = _KeyCounts[Counter[str]]()
        self.album_keys = _KeyCounts[Counter[tuple[str, str]]]()
        self.loose_keys = _KeyCounts[set[str]]()
        self._outside = _Counts[bool]()

    def outside(self, session: Session) -> bool:
        """0.9.10: whether the indexes hold songs that are not the library's (a folder taken off,
        a hidden one): their spellings have no vote. Without any, a read needs only the index."""

        return self._outside.read(lambda: _songs_outside(session))

    @property
    def only_library(self) -> bool:
        """Whether a read of all names has found none outside. A read of a few names does not ask
        for it: looking at the rows of those names is quicker than at all paths."""

        return self._outside.peek() is False


def _songs_outside(session: Session) -> bool:
    library, values = library_sql(session, intake=True)
    statement = (
        "SELECT EXISTS (SELECT 1 FROM inventory_records "  # nosec B608 # bound values
        f"WHERE NOT {library} AND status NOT IN ('unavailable', 'error'))"
    )
    return bool(session.scalar(text(statement), values))


class _KeyCounts[T]:
    def __init__(self) -> None:
        self._values: dict[str, _Counts[T]] = {}
        self._lock = Lock()

    def read(self, key: str, load: Callable[[str], T]) -> T:
        with self._lock:
            counts = self._values.get(key)
            if counts is None:
                counts = _Counts[T]()
                if len(self._values) < 32_768:
                    self._values[key] = counts
        return counts.read(lambda: load(key))

    def known(self, key: str) -> T | None:
        """The value read for ``key``, or None when none has been read."""
        with self._lock:
            counts = self._values.get(key)
        return None if counts is None else counts.peek()

    def missing(self, keys: set[str]) -> list[str]:
        with self._lock:
            return sorted(keys.difference(self._values))[: 32_768 - len(self._values)]

    def remember(self, values: dict[str, T]) -> None:
        with self._lock:
            for key, value in values.items():
                if len(self._values) == 32_768:
                    break
                self._values.setdefault(key, _Counts(value))


class _IndexedCounts[T](UserDict[str, T]):
    """One index's values by key, each read when first asked for. The first key that has not been
    read brings the other names of its page with it (``together``)."""

    def __init__(
        self,
        cache: _KeyCounts[T],
        load: Callable[[str], T],
        together: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._cache = cache
        self._load = load
        self._together = together

    def __missing__(self, key: str) -> T:
        if self._together is not None and self._cache.known(key) is None:
            together, self._together = self._together, None
            together()
        return self._cache.read(key, self._load)

    def __contains__(self, key: object) -> bool:
        # UserDict.get checks membership before __getitem__. Check the indexed values
        # instead of its empty backing dict.
        return isinstance(key, str) and bool(self[key])


_engines: WeakKeyDictionary[Engine, tuple[Generations, _InventorySpellings]] = WeakKeyDictionary()
_engines_lock = Lock()


class ReviewSpellingSource[T]:
    def __init__(self, counts: _Counts[T], load: Callable[[], T]) -> None:
        self._counts = counts
        self._load = load

    def get(self) -> T:
        return self._counts.read(self._load)


@dataclass(frozen=True, slots=True)
class ReviewSpellingSnapshot:
    generation: Generations
    artists: LibraryArtistSpellings | None
    albums: LibraryAlbumSpellings | None


def snapshot_review_spellings(
    session: Session, settings: UserSettings
) -> ReviewSpellingSnapshot | None:
    """Share the parent reader's counts for this inventory generation with queue workers."""
    count_artists = (
        settings.approved_credit_spelling == "library"
        or settings.album_artist_accompaniment_credit == "plain_name"
    )
    count_albums = settings.approved_album_spelling == "library_majority"
    if not (count_artists or count_albums):
        return None
    generation = read_session_generations(session, ("inventory",))
    if generation is None:
        return None
    artists, albums = review_spelling_sources(session)
    try:
        return ReviewSpellingSnapshot(
            generation,
            artists.get() if count_artists else None,
            albums.get() if count_albums else None,
        )
    except (SQLAlchemyError, OSError, ValueError):
        return None


def review_spelling_sources(
    session: Session,
    *,
    indexed: bool = False,
    shared: ReviewSpellingSnapshot | None = None,
    credits: set[str] | None = None,
    album_titles: set[str] | None = None,
) -> tuple[
    ReviewSpellingSource[LibraryArtistSpellings], ReviewSpellingSource[LibraryAlbumSpellings]
]:
    counts = _inventory_spellings(session)
    if indexed and spelling_indexes_available(session):
        # The per-read adapters hold this request's own session. Only their resulting counts
        # are shared. Never cache a connection or a live ORM object in the inventory cache.
        return (
            ReviewSpellingSource(
                _Counts(), lambda: _indexed_artist_spellings(session, counts, credits or set())
            ),
            ReviewSpellingSource(
                _Counts(), lambda: _indexed_album_spellings(session, counts, album_titles or set())
            ),
        )
    if (
        shared is not None
        and read_session_generations(session, ("inventory",)) == shared.generation
    ):
        artist_values, album_values = shared.artists, shared.albums
    else:
        artist_values, album_values = None, None
    return (
        ReviewSpellingSource(
            counts.artists if artist_values is None else _Counts(),
            lambda: (
                artist_values if artist_values is not None else _read_whole_credits(session, counts)
            ),
        ),
        ReviewSpellingSource(
            counts.albums if album_values is None else _Counts(),
            lambda: (
                album_values if album_values is not None else _read_whole_albums(session, counts)
            ),
        ),
    )


def _read_whole_credits(session: Session, counts: _InventorySpellings) -> LibraryArtistSpellings:
    if spelling_indexes_available(session) and not counts.outside(session):
        with suppress(SQLAlchemyError):
            found = LibraryArtistSpellings()
            for index, credits in (
                (ALBUM_ARTIST_INDEX, found.album_artists),
                (ARTIST_INDEX, found.artists),
            ):
                sql = text(index.whole_grouping_sql(indexed=True))
                for key, raw, count in session.execute(sql):
                    if not key:
                        continue
                    value = clean_spelling(raw)
                    credits.setdefault(key, Counter())[value] += int(count)
                    found.loose.setdefault(loose_spelling_key(value), set()).add(key)
            return found
    return LibraryArtistSpellings.read_session(session)


def _read_whole_albums(session: Session, counts: _InventorySpellings) -> LibraryAlbumSpellings:
    if spelling_indexes_available(session) and not counts.outside(session):
        with suppress(SQLAlchemyError):
            found = LibraryAlbumSpellings()
            for key, album, artist, count in session.execute(
                text(ALBUM_INDEX.whole_grouping_sql(indexed=True))
            ):
                if key:
                    values = clean_spelling(album), clean_spelling(artist)
                    found.by_key.setdefault(key, Counter())[values] += int(count)
            return found
    return LibraryAlbumSpellings.read_session(session)


# Plain statements: a page asks for several names its rows don't carry (an artist's other names),
# and one through SQLAlchemy's statement cache costs three times as much.
def _of_one_key(
    session: Session, counts: _InventorySpellings, index: SpellingIndex, key: str
) -> Iterable[Any]:
    if counts.only_library:
        return session.connection().exec_driver_sql(index.grouped_sql(), {"key": key})
    library, values = library_sql(session, intake=True)
    return session.connection().exec_driver_sql(
        index.grouped_sql(library=library), {"key": key, **values}
    )


def _of_keys(
    session: Session, counts: _InventorySpellings, index: SpellingIndex, keys: list[str]
) -> Iterable[Any]:
    wanted = {"keys": json.dumps(keys)}
    if counts.only_library:
        return session.connection().exec_driver_sql(index.grouped_keys_sql(), wanted)
    library, values = library_sql(session, "item", intake=True)
    return session.connection().exec_driver_sql(
        index.grouped_keys_sql(library), {**wanted, **values}
    )


def _prefetch_exact(
    session: Session,
    counts: _InventorySpellings,
    index: SpellingIndex,
    cache: _KeyCounts[Counter[str]],
    wanted: set[str],
) -> None:
    keys = cache.missing(wanted)
    if not keys:
        return
    grouped: dict[str, Counter[str]] = {key: Counter() for key in keys}
    for key, raw, count in _of_keys(session, counts, index, keys):
        grouped[key][clean_spelling(raw)] += int(count)
    cache.remember(grouped)


def _prefetch_loose(session: Session, counts: _InventorySpellings, wanted: set[str]) -> None:
    keys = counts.loose_keys.missing(wanted)
    if not keys:
        return
    identities: dict[str, set[str]] = {key: set() for key in keys}
    for index in (LOOSE_ALBUM_ARTIST_INDEX, LOOSE_ARTIST_INDEX):
        for key, raw, _count in _of_keys(session, counts, index, keys):
            identities[key].add(artist_spelling_key(clean_spelling(raw)))
    counts.loose_keys.remember(identities)


def _prefetch_albums(session: Session, counts: _InventorySpellings, albums: set[str]) -> None:
    keys = counts.album_keys.missing(
        {key for value in albums if (key := album_title_key(clean_spelling(value)))}
    )
    if not keys:
        return
    grouped: dict[str, Counter[tuple[str, str]]] = {key: Counter() for key in keys}
    for key, album, artist, count in _of_keys(session, counts, ALBUM_INDEX, keys):
        grouped[key][clean_spelling(album), clean_spelling(artist)] += int(count)
    counts.album_keys.remember(grouped)


def _indexed_artist_spellings(
    session: Session, counts: _InventorySpellings, credits: set[str]
) -> LibraryArtistSpellings:
    """The spellings of one read, looked up by index. ``credits`` are its rows' names: the first
    one asked for reads them together. Most have an album-artist spelling, which decides, so the
    artists and the loose spellings are read only for the names that can still need them: those
    with no other file's spelling before them (a file's own vote does not count)."""

    keys = {value: key for value in credits if (key := artist_spelling_key(value))}

    def undecided(cache: _KeyCounts[Counter[str]], names: Iterable[str]) -> list[str]:
        return [name for name in names if sum((cache.known(keys[name]) or Counter()).values()) < 2]

    def album_artists_together() -> None:
        wanted = set(keys.values())
        _prefetch_exact(session, counts, ALBUM_ARTIST_INDEX, counts.album_artist_keys, wanted)

    def artists_together() -> None:
        album_artists_together()
        names = undecided(counts.album_artist_keys, keys)
        wanted = {keys[name] for name in names}
        _prefetch_exact(session, counts, ARTIST_INDEX, counts.artist_keys, wanted)

    def loose_together() -> None:
        artists_together()
        names = undecided(counts.artist_keys, undecided(counts.album_artist_keys, keys))
        _prefetch_loose(
            session, counts, {key for name in names if (key := loose_spelling_key(name))}
        )

    def exact(index: SpellingIndex, key: str) -> Counter[str]:
        found: Counter[str] = Counter()
        for raw, count in _of_one_key(session, counts, index, key):
            found[clean_spelling(raw)] += int(count)
        return found

    def loose(key: str) -> set[str]:
        return {
            artist_spelling_key(clean_spelling(raw))
            for index in (LOOSE_ALBUM_ARTIST_INDEX, LOOSE_ARTIST_INDEX)
            for raw, _ in _of_one_key(session, counts, index, key)
        }

    return LibraryArtistSpellings(
        album_artists=_IndexedCounts(
            counts.album_artist_keys,
            lambda key: exact(ALBUM_ARTIST_INDEX, key),
            album_artists_together,
        ),
        artists=_IndexedCounts(
            counts.artist_keys, lambda key: exact(ARTIST_INDEX, key), artists_together
        ),
        loose=_IndexedCounts(counts.loose_keys, loose, loose_together),
    )


def _indexed_album_spellings(
    session: Session, counts: _InventorySpellings, albums: set[str]
) -> LibraryAlbumSpellings:
    def peers(key: str) -> Counter[tuple[str, str]]:
        found: Counter[tuple[str, str]] = Counter()
        for album, artist, count in _of_one_key(session, counts, ALBUM_INDEX, key):
            found[clean_spelling(album), clean_spelling(artist)] += int(count)
        return found

    return LibraryAlbumSpellings(
        _IndexedCounts(counts.album_keys, peers, lambda: _prefetch_albums(session, counts, albums))
    )


def _inventory_spellings(session: Session) -> _InventorySpellings:
    bind = session.get_bind()
    if not isinstance(bind, Engine) or active_rehearsal() is not None or writes_pending(session):
        return _InventorySpellings()
    generation = read_session_generations(session, ("inventory",))
    if generation is None:
        return _InventorySpellings()
    with _engines_lock:
        cached = _engines.get(bind)
        if cached is not None and cached[0] == generation:
            return cached[1]
        counts = _InventorySpellings()
        _engines[bind] = (generation, counts)
        return counts
