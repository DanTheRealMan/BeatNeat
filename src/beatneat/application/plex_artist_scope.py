"""The check of a few Plex artist items, with the whole check's answer for them (0.9.11).

The whole check (:func:`application.plex_artist_audit.audit_catalog` over everything) reads every
track Plex lists and every file. Someone who types one name, or repairs three items, waits for all
of it. What is said about an item depends on much less:

* its own tracks, their files' tags, and the artists these name (``application.artist_name_slice``);
* the titles of every artist item (one short list): another item with the same name is a duplicate,
  or the place its tracks belong to;
* the tracks of the items titled for the same artist, which a merge is planned over.

A typed name also finds the items that hold tracks of an artist of that name under another title.
Those are found from the library: the files of the artists with this name that none of the read
items holds are looked up in Plex by their folder.

:class:`ArtistItemsCheck` reads until nothing of this is missing. When a question reaches too far
(a name of one letter, every Various Artists album) it raises ``SliceTooLarge`` and the caller
reads everything instead.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

from sqlalchemy import text

from beatneat.application import gui_yield
from beatneat.application.artist_name_slice import ArtistNameSlice, SliceTooLarge
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.check_steps import CheckSteps
from beatneat.application.plex_artist_audit import (
    ArtistCatalog,
    AuditResult,
    IdentityResolver,
    InventoryIndex,
    InventoryTrack,
    ItemAnalysis,
    audit_catalog,
    read_artist_catalog,
    read_inventory_index,
)
from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexTrackMembership,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.artist_names import (
    clean_spelling,
    loose_spelling_key,
)
from beatneat.domain.near_names import NameWords, TypedName, could_be
from beatneat.domain.plex_artist_merge import MergeSettings
from beatneat.domain.plex_artist_repair import (
    IdentityRef,
    RepairSettings,
    is_generic_artist,
    title_keys,
    uninverted,
)
from beatneat.domain.various_artists import VARIOUS_ARTISTS_TITLE, various_artists_tagged

# The tracks of this many items are read at once.
MEMBERSHIP_WORKERS: Final = 8
# More items or tracks than this and the whole library is read instead.
MAX_SCOPE_ITEMS: Final = 500
MAX_SCOPE_TRACKS: Final = 30_000
# Plex goes through all of its files for each folder it is asked about. So the album folders of one
# artist are asked for as one, unless the folder they share holds more files than this.
MAX_FOLDER_FILES: Final = 3_000
# With more folders to ask about than this, the list of every track is read once instead.
MAX_FOLDER_LOOKUPS: Final = 60
FOLDER_WORKERS: Final = 4


class ScopeClient(Protocol):
    """What the check asks of Plex."""

    def list_artist_membership(self, rating_key: str) -> tuple[PlexTrackMembership, ...]: ...

    def list_track_membership(
        self,
        library_key: str,
        *,
        folder: str | None = ...,
        page_size: int = ...,
        is_cancelled: Callable[[], bool] | None = ...,
        progress: Callable[[int, int | None, str], None] | None = ...,
    ) -> tuple[PlexTrackMembership, ...]: ...


class ScopeMapper(Protocol):
    """Where Plex has a file, and where this computer has it."""

    def to_plex(self, source: Path | str) -> str: ...

    def to_windows(self, plex_path: str) -> object | None: ...


class SliceResolver(IdentityResolver):
    """Album-artist spellings -> identities; a spelling that wasn't asked about yet is read."""

    def __init__(self, names: ArtistNameSlice) -> None:
        super().__init__(names.model(), names.aliases)
        self._names = names

    def _resolve(self, clean: str) -> IdentityRef:
        if not is_generic_artist(clean) and not self._names.covers(clean):
            self._names.ask((clean,))
        self._model = self._names.model()
        return super()._resolve(clean)


def matches(analysis: ItemAnalysis, needle: str) -> bool:
    """Use the same spelling rules as the full artist check."""

    return NameWords.of([analysis.facts.title]).has(TypedName.of(needle)) or any(
        identity_matches(group.identity, needle) for group in analysis.classification.groups
    )


def _letters(needle: str) -> str:
    """What of ``needle`` a spelling key can hold."""

    letters = loose_spelling_key(f"x{needle}x")[1:-1]
    if not letters.isalnum():
        raise SliceTooLarge  # only signs: any spelling can have them
    return letters


def identity_matches(identity: IdentityRef, needle: str) -> bool:
    return NameWords.of([str(identity.canonical or identity.key)]).has(TypedName.of(needle))


class ArtistItemsCheck:
    """One reading of some artist items (see the module). It keeps what it read, so the next name
    of the same check only reads what is new."""

    def __init__(
        self,
        names: ArtistNameSlice,
        *,
        client: ScopeClient,
        library_key: str,
        mapper: ScopeMapper,
        settings: RepairSettings,
        merging: MergeSettings,
        va_authority: str,
        stale_sorts: Callable[[], Mapping[str, tuple[str, str]]],
    ) -> None:
        self.names = names
        self.inventory = InventoryIndex()
        self._client, self._library_key, self._mapper = client, library_key, mapper
        self._settings, self._merging = settings, merging
        self._va_authority, self._stale_sorts = va_authority, stale_sorts
        self._titled: dict[str, list[str]] = {}
        for artist in names.plex_items:
            gui_yield.pause_for_gui()
            for key in title_keys(artist.title):
                self._titled.setdefault(key, []).append(artist.rating_key)
        self._artists = {artist.rating_key: artist for artist in names.plex_items}
        self.membership: dict[str, list[PlexTrackMembership]] = {}
        # Every track of the library, once so much was looked up that Plex's whole list was read.
        self.catalog: ArtistCatalog | None = None
        # Where Plex has a file (record ID -> items): nowhere, when the set is empty.
        self._places: defaultdict[int, set[str]] = defaultdict(set)
        # The files whose folder Plex was asked about: every item that holds them is known.
        self._asked_for: set[int] = set()

    def read(
        self,
        *,
        needle: str | None = None,
        rating_keys: Collection[str] = (),
        steps: CheckSteps | None = None,
    ) -> tuple[AuditResult, IdentityResolver]:
        """The analyses of the items ``needle`` finds, or of ``rating_keys``, and of the other
        items they depend on. The caller picks the ones it asked for."""

        steps = steps or CheckSteps()
        self.names.is_cancelled = steps.is_cancelled
        try:
            return self._read(needle, set(rating_keys), steps)
        finally:
            self.names.is_cancelled = None

    def _read(
        self, needle: str | None, rating_keys: set[str], steps: CheckSteps
    ) -> tuple[AuditResult, IdentityResolver]:
        asked = {key for key in rating_keys if key in self._artists}
        keys: set[str] = set()
        joined: dict[int, str] = {}
        if needle is not None:
            typed = TypedName.of(needle)
            longest = typed.longest
            asked |= {
                key
                for key, item in self._artists.items()
                if could_be(item.title, longest) and NameWords.of([item.title]).has(typed)
            }
            keys = self._artists_named(needle)
            joined = self.names.joined_files(self._joined_with(needle, keys))
            asked |= {item for key in keys for item in self._titled.get(key, ())}
        items = asked | self._same_artist(asked)
        while True:
            steps.begin("items")
            self._read_items(items, steps)
            steps.begin("names")
            self._ask_about(items)
            self.names.ask_keys(keys)
            resolver = SliceResolver(self.names)
            if needle is not None:
                more = self._items_elsewhere(needle, keys, joined, resolver, steps) - items
                if more:
                    items |= more | self._same_artist(more)
                    continue
            result = audit_catalog(
                ArtistCatalog(
                    artists=self.names.plex_items,
                    membership=self.membership,
                    track_count=sum(len(self.membership[key]) for key in items),
                    tracks_without_artist=0,
                    read_seconds=0.0,
                ),
                inventory=self.inventory,
                resolver=resolver,
                mapper=self._mapper,  # type: ignore[arg-type]
                settings=self._settings,
                merge=self._merging,
                stale_sorts=self._stale_sorts(),
                only=items,
            )
            # An item found through its tracks can be titled for an artist of its own.
            answered = {
                key
                for key, analysis in result.analyses.items()
                if key in asked or (needle is not None and matches(analysis, needle))
            }
            more = self._same_artist(answered) - items
            if not more:
                return result, resolver
            items |= more

    # -- what the question is about ---------------------------------------------------------------

    def _artists_named(self, needle: str) -> set[str]:
        """The artists whose canonical spelling or key can have ``needle`` in it: a few too many,
        never one too few (the comparison decides). Every spelling of an artist has the same key,
        apart from a "The" the key leaves out."""

        letters = _letters(needle)
        found = {
            key for key in self.names.known_keys() if letters in f"the{loose_spelling_key(key)}the"
        }
        if needle in VARIOUS_ARTISTS_TITLE.casefold() or letters in "variousartists":
            found |= {
                key
                for value, keys in self.names.index.keys.items()
                if is_generic_artist(value) or various_artists_tagged(value, None)
                for key in keys
            }
        return self.names.one_artist(found)

    def _joined_with(self, needle: str, keys: set[str]) -> list[str]:
        """The tags of several artists ("A; B") that count as one of these artists, or that have
        ``needle`` in their own key."""

        letters = _letters(needle)
        return [
            value
            for value, own in self.names.index.joined.items()
            if not own.isdisjoint(keys)
            or any(letters in f"the{loose_spelling_key(key)}the" for key in own)
        ]

    def _same_artist(self, items: Iterable[str]) -> set[str]:
        """The items titled for the artist of one of ``items`` (it among them)."""

        return {
            other
            for key in items
            for spelled in title_keys(self._artists[key].title)
            for other in self._titled.get(spelled, ())
        }

    # -- reading --------------------------------------------------------------------------------

    def _read_items(self, items: Collection[str], steps: CheckSteps) -> None:
        """The tracks of the items not read yet, and what the library knows of their files."""

        unread = sorted(set(items) - self.membership.keys())
        if not unread:
            return
        if len(unread) > MAX_SCOPE_ITEMS:
            raise SliceTooLarge
        found: dict[str, tuple[PlexTrackMembership, ...]] = {}
        if self.catalog is not None:
            found = {key: tuple(self.catalog.membership.get(key, ())) for key in unread}
        else:
            for key, tracks in zip(
                unread,
                ordered_reads(
                    self._client.list_artist_membership,
                    unread,
                    workers=MEMBERSHIP_WORKERS,
                    thread_name_prefix="plex-artist-tracks",
                    stop=steps.is_cancelled,
                ),
                strict=False,
            ):
                found[key] = tracks
                steps.at(len(found), len(unread))
            steps.stop_if_cancelled()
        if sum(map(len, (*self.membership.values(), *found.values()))) > MAX_SCOPE_TRACKS:
            raise SliceTooLarge
        self._read_files(
            path
            for tracks in found.values()
            for track in tracks
            for path in map(self._local, track.file_paths)
            if path
        )
        for key, tracks in found.items():
            for track in tracks:
                gui_yield.pause_for_gui()
                for path in track.file_paths:
                    record = self.inventory.get(self._local(path) or path)
                    if record is not None:
                        self._places[record.record_id].add(key)
        self.membership.update((key, list(tracks)) for key, tracks in found.items())

    def _local(self, plex_path: str) -> str:
        """Where this computer has the file, or nothing."""

        local = self._mapper.to_windows(plex_path)
        return "" if local is None else str(local)

    def _read_files(self, paths: Iterable[str]) -> list[InventoryTrack]:
        """The library's rows of these files (kept for the comparison)."""

        found = read_inventory_index(
            self.names.session_factory,
            normalized_paths=[normalize_path(Path(path)) for path in paths],
            va_authority=self._va_authority,
            library_only=True,
        )
        self.inventory.by_path.update(found.by_path)
        self.inventory.read_seconds += found.read_seconds
        return list(found.by_path.values())

    def _ask_about(self, items: Collection[str]) -> None:
        """Every artist the items' files and titles name, asked at once."""

        values: set[str] = set()
        for key in items:
            title = self._artists[key].title
            values |= {title, uninverted(title) or title}
            for track in self.membership[key]:
                gui_yield.pause_for_gui()
                for path in track.file_paths:
                    record = self.inventory.get(self._local(path) or path)
                    if record is not None and record.expected_album_artist:
                        values.add(record.expected_album_artist)
        # A title or tag that is no act's ("Various Artists") has no artist to read.
        named = [value for value in values if not is_generic_artist(value)]
        self.names.ask(named)
        self.names.aliases.read(clean_spelling(value) for value in values)

    # -- the same artist under another title -------------------------------------------------------

    def _items_elsewhere(
        self,
        needle: str,
        keys: set[str],
        joined: Mapping[int, str],
        resolver: IdentityResolver,
        steps: CheckSteps,
    ) -> set[str]:
        """The items that hold a file of an artist named ``needle``. One of them that wasn't read
        yet can hold others, so the caller asks again until it knows them all."""

        # What MusicBrainz or your settings add to the artists' spellings is known by now.
        values = self.names.index.values(self.names.one_artist(keys))
        files = {**self.names.files_of(values), **joined}
        self._read_files(path for path in files.values() if self.inventory.get(path) is None)
        held: dict[str, int] = {}
        for record_id, path in files.items():
            gui_yield.pause_for_gui()
            record = self.inventory.get(path)
            value = None if record is None else record.expected_album_artist
            if value and identity_matches(resolver.resolve(value), needle):
                held[normalize_path(Path(path))] = record_id
        # Also the files of the items already read: Plex can list a file twice, in items of two
        # artists.
        unasked = {
            path: record_id for path, record_id in held.items() if record_id not in self._asked_for
        }
        if unasked:
            steps.stop_if_cancelled()
            places: list[tuple[int, str]] = []
            for track in self._tracks_in(
                self._plex_folders([files[record_id] for record_id in unasked.values()]), steps
            ):
                if track.artist_rating_key is None:
                    continue
                for path in map(self._local, track.file_paths):
                    looked_for = unasked.get(normalize_path(Path(path))) if path else None
                    if looked_for is not None:
                        places.append((looked_for, track.artist_rating_key))
            for record_id, item in places:
                self._places[record_id].add(item)
            self._asked_for.update(unasked.values())
        return {
            item
            for record_id in held.values()
            for item in self._places.get(record_id, ())
            if item in self._artists
        }

    def _plex_folders(self, paths: Iterable[str]) -> list[str]:
        """The folders of these files as Plex's file filter takes them, as few as possible. Files
        outside the folder Plex has are left out."""

        few: dict[Path, bool] = {}
        together: dict[Path, list[Path]] = defaultdict(list)
        for folder in {Path(path).parent for path in paths}:
            widest = folder
            while (parent := widest.parent) != widest:
                if parent not in few:
                    few[parent] = bool(self._in_plex(parent)) and self._few_files(parent)
                if not few[parent]:
                    break
                widest = parent
            together[widest].append(folder)
        return sorted(
            {
                name
                for folders in together.values()
                if (name := self._in_plex(Path(os.path.commonpath(folders))))
            }
        )

    def _in_plex(self, folder: Path) -> str:
        """The folder in Plex, without the first name of its path: a NAS can have several names
        for the volume, and Plex finds the rest of the path under each of them."""

        try:
            parts = PurePosixPath(self._mapper.to_plex(folder)).parts
        except (PlexIntegrationError, ValueError):
            return ""
        return "/" + "/".join(parts[2:] or parts[1:])

    def _few_files(self, folder: Path) -> bool:
        inside = normalize_path(folder).rstrip("\\/")
        separator = "\\" if "\\" in inside else "/"
        with self.names.session_factory() as session:
            count = session.scalar(
                text(
                    "SELECT count(*) FROM (SELECT 1 FROM inventory_records WHERE "
                    "normalized_path >= :low AND normalized_path < :high LIMIT :most)"
                ),
                {
                    "low": inside + separator,
                    "high": inside + chr(ord(separator) + 1),
                    "most": MAX_FOLDER_FILES + 1,
                },
            )
        return int(count or 0) <= MAX_FOLDER_FILES

    def _tracks_in(
        self, folders: Sequence[str], steps: CheckSteps
    ) -> Iterable[PlexTrackMembership]:
        """Plex's tracks in these folders (every track, once all of them were read)."""

        if self.catalog is None and len(folders) > MAX_FOLDER_LOOKUPS:
            self._list_everything(steps)
        if self.catalog is not None:
            return (track for tracks in self.catalog.membership.values() for track in tracks)
        steps.begin("folders")
        found: list[PlexTrackMembership] = []
        answers = ordered_reads(
            lambda folder: self._client.list_track_membership(
                self._library_key, folder=folder, is_cancelled=steps.is_cancelled
            ),
            folders,
            workers=FOLDER_WORKERS,
            thread_name_prefix="plex-folder",
            stop=steps.is_cancelled,
        )
        for done, tracks in enumerate(answers, 1):
            found += tracks
            steps.at(done, len(folders))
        steps.stop_if_cancelled()
        return found

    def _list_everything(self, steps: CheckSteps) -> None:
        steps.begin("tracks")
        catalog = read_artist_catalog(
            self._client,
            self._library_key,
            self.names.plex_items,
            is_cancelled=steps.is_cancelled,
            # About the library's songs: Plex doesn't say beforehand how many tracks it has.
            progress=lambda done, _total, _phase: steps.at(done, steps.songs or None),
        )
        steps.stop_if_cancelled()
        self.catalog = catalog


__all__ = [
    "FOLDER_WORKERS",
    "MAX_FOLDER_FILES",
    "MAX_FOLDER_LOOKUPS",
    "MAX_SCOPE_ITEMS",
    "MAX_SCOPE_TRACKS",
    "MEMBERSHIP_WORKERS",
    "ArtistItemsCheck",
    "SliceResolver",
    "identity_matches",
    "matches",
]
