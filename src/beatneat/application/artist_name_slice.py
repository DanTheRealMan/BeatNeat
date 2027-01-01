"""The artist-name model of a few artists, without reading the whole library (0.9.11).

:func:`application.artist_names.build_model` over every file takes minutes on a large library
that isn't in memory yet, nearly all of it for the research document of each file. A question
about a few artists needs the files that can decide them, and nothing else:

* every file whose artist or album artist is a spelling of the artist, or a credit it leads
  ("X feat. Y" for X), and what research found for the files of these spellings;
* the artists your preferred spellings, the names in your alphabet and earlier conversions make
  one with it;
* whether the library has an artist of the name MusicBrainz gives it, and MusicBrainz's name of an
  artist only the local alias graph knows, from the files of its other names.

:class:`ArtistNameSlice` reads these and builds the same model over them, again whenever something
more is asked. For the artists it was asked about (:meth:`ArtistNameSlice.covers`) the canonical
spelling, its source and status, the MusicBrainz artists and what a spelling is written as are those
of the model of the whole library. What relates one artist to another (an alias, a typo, accents)
needs every artist, and is not in a slice.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from threading import RLock
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.artist_names import (
    AliasGraph,
    ArtistNameModel,
    IdentityAnalysis,
    LibraryRecord,
    LibrarySpellings,
    ResearchedArtist,
    ResearchEvidence,
    alias_graph_key,
    library_spellings,
    read_alias_graph,
    read_library_records,
    read_researched_artists,
    research_evidence,
)
from beatneat.application.check_steps import CheckStopped
from beatneat.db.inventory_scope import library_sql
from beatneat.db.review_spelling_index import (
    ALBUM_ARTIST_INDEX,
    ARTIST_INDEX,
    SpellingIndex,
    spelling_indexes_available,
)
from beatneat.domain.artist_names import (
    PlexArtistItem,
    artist_spelling_key,
    clean_spelling,
    is_multi_valued,
    split_featured_credit,
)

# More files than this and the whole library is read instead: its reads run side by side, and it
# answers the next question too.
MAX_SLICE_FILES: Final = 20_000
_LIVE: Final = "status NOT IN ('unavailable', 'error')"


class SliceTooLarge(RuntimeError):
    """The question is about too much of the library to be read apart."""


def keys_of(value: str | None) -> frozenset[str]:
    """The artists a spelling can belong to: its own, and the one that leads the credit."""

    return frozenset() if is_multi_valued(value) else credited_keys(value)


def credited_keys(value: str | None) -> frozenset[str]:
    """The same, also for a tag of several artists ("A; B"), which is no artist's spelling."""

    clean = clean_spelling(value)
    if not clean:
        return frozenset()
    keys = {artist_spelling_key(clean)}
    credit = split_featured_credit(clean)
    if credit is not None:
        keys.add(artist_spelling_key(credit.primary))
    return frozenset(keys - {""})


@dataclass(slots=True)
class NameIndex:
    """Every artist and album-artist spelling of the library, by the artists it can belong to."""

    # Spelling -> the exact tag values, each with its key in the database's own index.
    tags: dict[str, list[tuple[SpellingIndex, str, str]]] = field(default_factory=dict)
    keys: dict[str, frozenset[str]] = field(default_factory=dict)
    by_key: dict[str, set[str]] = field(default_factory=dict)
    # The tags of several artists ("A; B") and the artists these can be: no artist's spelling.
    joined: dict[str, frozenset[str]] = field(default_factory=dict)
    indexed: bool = True

    def values(self, keys: Iterable[str]) -> set[str]:
        """The spellings that can belong to one of these artists."""

        return {value for key in keys for value in self.by_key.get(key, ())}


def read_name_index(session_factory: sessionmaker[Session]) -> NameIndex:
    """The distinct spellings, from the two small indexes that Review keeps of them."""

    index = NameIndex()
    with session_factory() as session:
        library, params = library_sql(session, intake=True)
        index.indexed = spelling_indexes_available(session)
        for spelling in (ARTIST_INDEX, ALBUM_ARTIST_INDEX):
            column = spelling.column
            key = f"{spelling.function}({column})" if index.indexed else "''"
            source = f"INDEXED BY {spelling.name}" if index.indexed else "NOT INDEXED"
            for stored, tag in session.execute(
                text(
                    f"SELECT {key}, {column} FROM inventory_records {source} "  # nosec B608
                    f"WHERE {_LIVE} AND {library} GROUP BY {key}, {column}"
                ),
                params,
            ):
                gui_yield.pause_for_gui()
                clean = clean_spelling(tag)
                if not clean:
                    continue
                index.tags.setdefault(clean, []).append((spelling, str(stored), str(tag)))
    for value in index.tags:
        gui_yield.pause_for_gui()
        if is_multi_valued(value):
            index.joined[value] = credited_keys(value)
            continue
        index.keys[value] = keys_of(value)
        for key in index.keys[value]:
            index.by_key.setdefault(key, set()).add(value)
    return index


def read_record_ids(
    session_factory: sessionmaker[Session], index: NameIndex, values: Iterable[str]
) -> set[int]:
    """The files with one of these spellings as their artist or album artist."""

    tags: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for value in values:
        for spelling, stored, tag in index.tags.get(value, ()):
            tags[spelling.column].append((stored, tag))
    found: set[int] = set()
    with session_factory() as session:
        library, params = library_sql(session, "item", intake=True)
        for spelling in (ARTIST_INDEX, ALBUM_ARTIST_INDEX):
            wanted = tags.get(spelling.column)
            if not wanted:
                continue
            column = f"item.{spelling.column}"
            if index.indexed:
                statement = (
                    "SELECT item.id FROM json_each(:tags) AS wanted "  # nosec B608
                    f"CROSS JOIN inventory_records AS item INDEXED BY {spelling.name} "
                    f"ON {spelling.function}({column}) = json_extract(wanted.value, '$[0]') "
                    f"AND {column} = json_extract(wanted.value, '$[1]') WHERE item.{_LIVE}"
                )
            else:
                statement = (
                    "SELECT item.id FROM inventory_records AS item "  # nosec B608
                    f"WHERE item.{_LIVE} AND {column} IN "
                    "(SELECT json_extract(value, '$[1]') FROM json_each(:tags))"
                )
            for (record_id,) in session.execute(
                text(f"{statement} AND {library}"), {**params, "tags": json.dumps(wanted)}
            ):
                gui_yield.pause_for_gui()
                found.add(int(record_id))
    return found


class AliasLookups(AliasGraph):
    """The local alias graph, read for the names that are asked."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        super().__init__()
        self._session_factory = session_factory
        self._read: set[str] = set()

    def read(self, names: Iterable[str]) -> None:
        """Read these names' entries at once (a name that wasn't is read when it is asked)."""

        wanted = {alias_graph_key(name) for name in names} - self._read - {""}
        if not wanted:
            return
        self.ids_by_alias.update(read_alias_graph(self._session_factory, wanted).ids_by_alias)
        self._read |= wanted

    def unique_artist(self, name: str | None) -> str | None:
        if name:
            self.read((name,))
        # Named: a dataclass with slots is another class than the one ``super()`` looks for.
        return AliasGraph.unique_artist(self, name)


# What builds the model from the files read so far and the Plex items that can matter.
SliceBuilder = Callable[
    [LibrarySpellings, ResearchEvidence, AliasGraph, "ArtistNameSlice"], ArtistNameModel
]


class ArtistNameSlice:
    """The artist-name model of the artists it is asked about (see the module)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        plex_items: Sequence[PlexArtistItem],
        build: SliceBuilder,
        intake_folders: Sequence[str] = (),
        always: Callable[[NameIndex], Iterable[str]] | None = None,
        converted: Iterable[tuple[str, str]] = (),
        every_file: bool = False,
        max_files: int = MAX_SLICE_FILES,
    ) -> None:
        """``always`` gives the artists that are read whatever is asked (the names in your
        alphabet are decided together), ``converted`` the pairs of artists that an earlier
        conversion ties to each other; with either, ``every_file`` reads the research of files
        that only have the album artist in common with the question too."""

        self.session_factory = session_factory
        self.plex_items = tuple(plex_items)
        self.index = read_name_index(session_factory)
        self.aliases = AliasLookups(session_factory)
        self.built_at = time.time()
        # The Cancel of the check that is asking now.
        self.is_cancelled: Callable[[], bool] | None = None
        self._build = build
        self._intake_folders = tuple(intake_folders)
        self._every_file = every_file
        self._max_files = max_files
        self._plex_places: dict[str, list[int]] = defaultdict(list)
        for place, item in enumerate(self.plex_items):
            gui_yield.pause_for_gui()
            for key in keys_of(item.title):
                self._plex_places[key].append(place)
        self._tied: dict[str, set[str]] = defaultdict(set)
        for left, right in converted:
            self._tied[left].add(right)
            self._tied[right].add(left)
        # The artists asked about, and those read for them.
        self._asked: set[str] = set()
        self._support: set[str] = set() if always is None else {*always(self.index)} - {""}
        self._read: set[str] = set()
        self._values: set[str] = set()
        self._records: dict[int, LibraryRecord] = {}
        self._researched: dict[int, ResearchedArtist] = {}
        self._looked_up: set[int] = set()
        self._named: set[str] = set()
        self._model: ArtistNameModel | None = None
        # Two questions of different callers take turns.
        self._lock = RLock()

    # -- the question ---------------------------------------------------------------------------

    def ask(self, values: Iterable[str]) -> None:
        """The spellings whose artists have to be decided."""

        self.ask_keys(key for value in values for key in credited_keys(value))

    def ask_keys(self, keys: Iterable[str]) -> None:
        more = {key for key in keys if key}
        with self._lock:
            if not more <= self._asked:
                self._asked |= more
                self._model = None

    def covers(self, value: str) -> bool:
        return credited_keys(value) <= self._asked

    def known_keys(self) -> set[str]:
        """The artists the library or Plex has, or your settings name."""

        preferred = self.model().preferred
        return {*self.index.by_key, *self._plex_places, *preferred.by_key} - {""}

    def one_artist(self, keys: Iterable[str]) -> set[str]:
        """These artists and the ones that count as the same (your preferred spellings, the names
        in your alphabet, earlier conversions)."""

        preferred = self.model().preferred
        by_target: dict[str, set[str]] = defaultdict(set)
        for variant, target in preferred.remap.items():
            by_target[target].add(variant)
        found: set[str] = set()
        waiting = [key for key in keys if key]
        while waiting:
            key = waiting.pop()
            if key in found:
                continue
            found.add(key)
            target = preferred.remap.get(key, key)
            waiting += {
                target,
                *by_target.get(target, ()),
                *preferred.one_artist.get(key, ()),
                *self._tied.get(key, ()),
            } - found
        return found

    def files_of(self, values: Collection[str]) -> dict[int, str]:
        """The files read so far with one of these spellings: record ID -> path."""

        self.model()
        return {
            record_id: str(path)
            for record_id, path, artist, album_artist, _run, _status in self._records.values()
            if clean_spelling(artist) in values or clean_spelling(album_artist) in values
        }

    def joined_files(self, values: Iterable[str]) -> dict[int, str]:
        """The files with one of these tags of several artists: record ID -> path."""

        unread = [value for value in values if value in self.index.joined]
        if not unread:
            return {}
        found = read_record_ids(self.session_factory, self.index, unread)
        records = read_library_records(
            self.session_factory, sorted(found), is_cancelled=self.is_cancelled
        )
        self._stop_if_cancelled()
        return {int(record[0]): str(record[1]) for record in records}

    def items_for(self, keys: Iterable[str]) -> list[PlexArtistItem]:
        """The Plex items titled for one of these artists, in Plex's order."""

        places = {place for key in keys for place in self._plex_places.get(key, ())}
        return [self.plex_items[place] for place in sorted(places)]

    def model_items(self, also: Iterable[str] = ()) -> list[PlexArtistItem]:
        """The Plex items that can decide an artist read so far (and those of ``also``)."""

        keys = {*self._read, *also}
        for value in self._values:
            keys |= self.index.keys[value]
        return self.items_for(keys)

    # -- the model ------------------------------------------------------------------------------

    def model(self) -> ArtistNameModel:
        """The model, with every artist asked about decided as over the whole library."""

        with self._lock:
            return self._complete()

    def _complete(self) -> ArtistNameModel:
        while self._model is None:
            self._read_files()
            records = (self._records[record_id] for record_id in sorted(self._records))
            library = library_spellings(
                records, intake_folders=self._intake_folders, values=self._values
            )
            self._read_research(library)
            research = research_evidence(library.rows, self._researched)
            self.aliases.read(self._values)
            self._model = self._build(library, research, self.aliases, self)
            more = self._still_open(self._model, research) - self._read
            if more:
                self._support |= more
                self._model = None
        return self._model

    def _read_files(self) -> None:
        keys = (self._asked | self._support) - self._read
        values = self.index.values(keys) - self._values
        found = read_record_ids(self.session_factory, self.index, values) - self._records.keys()
        if len(found) + len(self._records) > self._max_files:
            raise SliceTooLarge
        self._records.update(
            (int(record[0]), record)
            for record in read_library_records(
                self.session_factory, sorted(found), is_cancelled=self.is_cancelled
            )
        )
        self._stop_if_cancelled()
        self._read |= keys
        self._values |= values

    def _read_research(self, library: LibrarySpellings) -> None:
        rows = [
            row
            for row in library.rows
            if row.record_id not in self._looked_up
            and (self._every_file or row.artist in self._values)
        ]
        self._researched.update(
            read_researched_artists(self.session_factory, rows, is_cancelled=self.is_cancelled)
        )
        self._stop_if_cancelled()
        self._looked_up |= {row.record_id for row in rows}

    def _stop_if_cancelled(self) -> None:
        """A read that was cancelled is not complete: nothing of it counts as read."""

        if self.is_cancelled is not None and self.is_cancelled():
            raise CheckStopped

    def _still_open(self, model: ArtistNameModel, research: ResearchEvidence) -> set[str]:
        """What else has to be read before the artists asked about are decided."""

        self._model = model
        keys = self.one_artist(self._asked)
        targets = {model.preferred.remap.get(key, key) for key in keys}
        for identity in (model.identities.get(key) for key in targets):
            if identity is None:
                continue
            name = identity.decision.alternatives.get("musicbrainz")
            if name:
                # Has the library an artist of the name MusicBrainz gives this one?
                named = artist_spelling_key(name)
                if named in self.index.by_key or named in self._plex_places:
                    keys.add(named)
            keys |= self._other_names(identity, research)
        return keys

    def _other_names(self, identity: IdentityAnalysis, research: ResearchEvidence) -> set[str]:
        """The library's artists with another name of the identity's MusicBrainz artist, when no
        file of its own says what MusicBrainz calls it."""

        artist_ids = {*identity.musicbrainz_ids, identity.decision.musicbrainz_id} - {None}
        unnamed = {
            str(artist_id)
            for artist_id in artist_ids
            if not any(
                research.named.get(value, {}).get(str(artist_id)) for value in identity.spellings
            )
        } - self._named
        if not unnamed:
            return set()
        self._named |= unnamed
        found: set[str] = set()
        with self.session_factory() as session:
            for (alias,) in session.execute(
                text(
                    "SELECT normalized_alias FROM provider_artist_aliases "
                    "WHERE provider = 'musicbrainz' AND provider_artist_id IN "
                    "(SELECT value FROM json_each(:artist_ids))"
                ),
                {"artist_ids": json.dumps(sorted(unnamed))},
            ):
                found |= {key for key in _spelling_keys(str(alias)) if key in self.index.by_key}
        return found


def _spelling_keys(alias: str) -> Iterator[str]:
    """The artist keys of the names with this key in the alias graph, which keeps a "The"."""

    yield alias
    leading = alias.removeprefix("the")
    yield leading
    yield alias.removesuffix("the")
    yield leading.removesuffix("the")


__all__ = [
    "MAX_SLICE_FILES",
    "AliasLookups",
    "ArtistNameSlice",
    "NameIndex",
    "SliceTooLarge",
    "keys_of",
    "read_name_index",
    "read_record_ids",
]
