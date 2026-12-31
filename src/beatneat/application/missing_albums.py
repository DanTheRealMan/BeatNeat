"""Missing albums of an artist: release groups MusicBrainz lists that the Library lacks (0.8.61).

The report is read-only. It reads the artist's discography from MusicBrainz (the mirror when one
is configured, else musicbrainz.org at its rate limit), one page of 100 release groups at a time
(``providers/musicbrainz_discography.py``), and compares each release group with the Library:

* **By release group.** A release group that any matched file of the Library belongs to is in
  the Library. A file is matched when its applied MusicBrainz candidate, or its approved
  selection of the current research, names that release group.
* **By title.** An album of the artist whose files are not matched (no applied or approved
  MusicBrainz candidate) counts as one release group of the same normalized title
  (``missing_albums_title_match``, on by default): the one of the kind its track count suggests
  (1-3 tracks a single, 4-6 an EP, else an album), then the nearest first release year. The
  other release groups of that title stay missing and say so. Normalized: case, accents,
  spacing, punctuation, "&" for "and", a leading "The" and a trailing qualifier such as
  "(Remastered)" or "- EP" are ignored. The artist's albums are the Library's albums (as the
  Albums view groups them) whose album artist, or track artist without one, is the artist under
  the artist-name key ("The Beatles" and "Beatles, The" agree).

Every release group gets a release type (``domain/missing_albums.release_type``): an interview,
an audiobook, a DJ-mix and the like are Other; Live and Compilation decide for an album; else
Album, EP or Single. A run lists the types it is asked for (``missing_albums_types`` when it
names none), optionally within a year range of the first release date (a release group without
a date is left out once a bound is set), official releases only or every release
(``missing_albums_official_only``). Various Artists is refused: it is not one artist.

Nothing is downloaded but the browse's JSON, and nothing here writes a file or the Library's
records; the pages are kept in the provider cache, or in memory while the database is read-only
(``BestEffortCache``). A run that stops (Pause or Stop, a request MusicBrainz did not answer, a
page it could not read) says where it stopped (``next_offset``, with ``stop_reason`` when nobody
asked) and carries no CSV: only a run that read the whole discography from its first page
exports one.
"""

from __future__ import annotations

import csv
import io
import threading
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, Final, Protocol
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.album_index import AlbumEntry, AlbumIndex, read_album_index
from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import LeftOutFiles, left_out_scope, left_out_sql
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.missing_albums import (
    RELEASE_TYPES,
    TYPE_LABELS,
    TYPE_PRESETS,
    best_title_match,
    release_type,
    title_keys,
)
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.various_artists import is_various_artists_name
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz_discography import (
    PAGE_SIZE,
    DiscographyPage,
    DiscographyReleaseGroup,
)

if TYPE_CHECKING:
    from beatneat.db.repositories import ProviderCacheRecord

OPERATION: Final = "library.missing_albums.report"
# The most release groups one run reads (50 pages): a larger discography is reported as limited.
MAX_RELEASE_GROUPS: Final = 5_000
CSV_FIELDS: Final[tuple[str, ...]] = (
    "artist",
    "release_type",
    "title",
    "first_release_date",
    "primary_type",
    "secondary_types",
    "release_group_id",
    "musicbrainz_url",
    "in_library",
    "matched_by",
    "library_albums",
)
_BATCH: Final = 400
_MUSICBRAINZ_SITE: Final = "https://musicbrainz.org/release-group/"


class DiscographySource(Protocol):
    def page(
        self,
        artist_id: str,
        *,
        official_only: bool,
        offset: int,
        is_cancelled: Callable[[], bool] | None = None,
        refresh: bool = False,
    ) -> DiscographyPage: ...


class ArtistSearch(Protocol):
    def search_artists(
        self,
        name: str,
        *,
        fetch: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> Sequence[Any] | None: ...


type Progress = Callable[[int, int, str], None]


@dataclass(frozen=True, slots=True)
class ReportFilters:
    """What one run lists (validated)."""

    types: tuple[str, ...]
    year_from: int | None
    year_to: int | None
    official_only: bool
    title_match: bool
    include_owned: bool

    def document(self) -> dict[str, Any]:
        return {
            "types": list(self.types),
            "year_from": self.year_from,
            "year_to": self.year_to,
            "official_only": self.official_only,
            "title_match": self.title_match,
            "include_owned": self.include_owned,
        }

    def keeps(self, kind: str, year: int | None) -> bool:
        if kind not in self.types:
            return False
        if self.year_from is None and self.year_to is None:
            return True
        if year is None:
            return False
        return (self.year_from is None or year >= self.year_from) and (
            self.year_to is None or year <= self.year_to
        )


def report_filters(
    *,
    types: Sequence[str] | None,
    year_from: int | None,
    year_to: int | None,
    official_only: bool,
    title_match: bool,
    include_owned: bool,
    default_types: str,
) -> ReportFilters:
    """Validate a run's filters; ``types`` None takes the ``missing_albums_types`` preset."""

    if types is None:
        chosen = TYPE_PRESETS.get(default_types)
        if chosen is None:
            raise ValueError("missing_albums_types is not a known choice.")
    else:
        unknown = sorted(set(types) - set(RELEASE_TYPES))
        if unknown or not types:
            raise ValueError(
                "types must name one or more of album, ep, single, live, compilation and other."
            )
        chosen = tuple(kind for kind in RELEASE_TYPES if kind in set(types))
    for value, label in ((year_from, "year_from"), (year_to, "year_to")):
        if value is not None and not 1000 <= value <= 2999:
            raise ValueError(f"{label} must be a year from 1000 to 2999.")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ValueError("year_from must not be after year_to.")
    return ReportFilters(chosen, year_from, year_to, official_only, title_match, include_owned)


@dataclass(frozen=True, slots=True)
class UnmatchedAlbum:
    """An album of the artist with files no MusicBrainz match names: its title keys, track
    count and year, for the title match."""

    title: str
    keys: frozenset[str]
    tracks: int
    year: int | None


@dataclass(slots=True)
class ArtistLibrary:
    """The Library's side of the comparison for one artist."""

    artist: str
    key: str
    albums: tuple[AlbumEntry, ...]
    # Record id -> album title, for every album of the Library (a matched file's album).
    album_of_record: dict[int, str]
    library_records: frozenset[int]
    # The artist's albums with unmatched files.
    unmatched_albums: list[UnmatchedAlbum] = field(default_factory=list)
    matched_records: int = 0
    unmatched_records: int = 0


def _selected_condition() -> Any:
    """An approved selection of the record's current research (``applied`` is the other way a
    file is matched)."""

    candidate, record = IdentificationCandidateModel, InventoryRecordModel
    return and_(
        candidate.status == "selected",
        record.review_state == ReviewState.APPROVED.value,
        candidate.identification_run_id.is_not_distinct_from(record.current_identification_run_id),
    )


def _matched_condition() -> Any:
    return or_(IdentificationCandidateModel.status == "applied", _selected_condition())


def read_artist_library(
    factory: SessionFactory, artist: str, *, index: AlbumIndex | None = None
) -> ArtistLibrary:
    """The artist's albums, which of their files are matched, and their unmatched titles."""

    key = artist_spelling_key(artist)
    if not key:
        raise ValueError("artist must name an artist.")
    index = read_album_index(factory) if index is None else index
    albums = tuple(entry for entry in index.albums if artist_spelling_key(entry.owner) == key)
    album_of_record = {
        record_id: entry.title for entry in index.albums for record_id in entry.record_ids
    }
    library = ArtistLibrary(
        artist=" ".join(artist.split()),
        key=key,
        albums=albums,
        album_of_record=album_of_record,
        library_records=frozenset(album_of_record),
    )
    wanted = [record_id for entry in albums for record_id in entry.record_ids]
    matched: set[int] = set()
    candidate, record = IdentificationCandidateModel, InventoryRecordModel
    with factory() as session:
        for batch in batched(wanted, _BATCH):
            matched.update(
                session.scalars(
                    select(candidate.inventory_record_id)
                    .join(record, record.id == candidate.inventory_record_id)
                    .where(
                        candidate.inventory_record_id.in_(batch),
                        candidate.release_group_id.is_not(None),
                        _matched_condition(),
                    )
                    .distinct()
                )
            )
    library.matched_records = len(matched)
    library.unmatched_records = len(wanted) - len(matched)
    for entry in albums:
        if any(record_id not in matched for record_id in entry.record_ids):
            keys = title_keys(entry.title)
            if keys:
                library.unmatched_albums.append(
                    UnmatchedAlbum(entry.title, keys, entry.tracks, entry.year_min)
                )
    return library


def artist_left_out(factory: SessionFactory, artist: str) -> LeftOutFiles:
    """0.9.10: the artist's files that the last scan could not reach, or that are no longer there
    (``db/left_out_files``). An album of the first can be here and still be listed as missing."""

    record, key = InventoryRecordModel, artist_spelling_key(artist)
    # Who a track's album belongs to, as the Albums view reads it.
    owner = func.coalesce(func.nullif(record.album_artist, ""), record.artist, "")
    found = LeftOutFiles()
    if not key:
        return found
    with factory() as session:
        rule = left_out_sql(session, in_scope=True)
        for name, *counts in session.execute(
            select(owner, *rule.counts())
            .where(rule.every, *left_out_scope(session))
            .group_by(owner)
        ):
            if name and artist_spelling_key(name) == key:
                found = LeftOutFiles(*(a + int(b) for a, b in zip(found, counts, strict=True)))
    return found


def owned_release_groups(
    factory: SessionFactory, library: ArtistLibrary, release_group_ids: Iterable[str]
) -> dict[str, tuple[str, ...]]:
    """Release group id -> the Library album titles of the matched files that belong to it.

    Two reads per batch, so each uses its index: the applied candidates through the partial
    index on ``release_group_id`` (status applied), then the approved selections."""

    ids = sorted({value.casefold() for value in release_group_ids})
    found: dict[str, set[str]] = defaultdict(set)
    candidate, record = IdentificationCandidateModel, InventoryRecordModel
    with factory() as session:
        for batch in batched(ids, _BATCH):
            spellings = sorted({*batch, *(value.upper() for value in batch)})
            applied = select(candidate.release_group_id, candidate.inventory_record_id).where(
                candidate.release_group_id.in_(spellings), candidate.status == "applied"
            )
            selected = (
                select(candidate.release_group_id, candidate.inventory_record_id)
                .join(record, record.id == candidate.inventory_record_id)
                .where(candidate.release_group_id.in_(spellings), _selected_condition())
            )
            for statement in (applied, selected):
                for group_id, record_id in session.execute(statement):
                    if record_id in library.library_records and group_id:
                        found[str(group_id).casefold()].add(library.album_of_record[record_id])
    return {group: tuple(sorted(titles)) for group, titles in found.items()}


@dataclass(frozen=True, slots=True)
class ArtistIdentity:
    """Which MusicBrainz artist the report reads, and how it was found."""

    musicbrainz_id: str | None
    name: str | None
    found_by: str
    candidates: tuple[Mapping[str, Any], ...] = ()


def _canonical_id(value: str) -> str:
    try:
        return str(UUID(value.strip()))
    except ValueError as exc:
        raise ValueError("artist_id must be a MusicBrainz artist id.") from exc


def library_artist_ids(
    factory: SessionFactory, library: ArtistLibrary
) -> tuple[Counter[str], dict[str, str]]:
    """The MusicBrainz artists research gave the artist's files (id -> files), and their names."""

    from beatneat.application.artist_names import LibraryRow, read_research_evidence

    record = InventoryRecordModel
    wanted = [record_id for entry in library.albums for record_id in entry.record_ids]
    rows: list[LibraryRow] = []
    with factory() as session:
        for batch in batched(wanted, _BATCH):
            for record_id, path, artist, album_artist, run_id in session.execute(
                select(
                    record.id,
                    record.path,
                    record.artist,
                    record.album_artist,
                    record.current_identification_run_id,
                ).where(record.id.in_(batch))
            ):
                rows.append(LibraryRow(int(record_id), str(path), artist, album_artist, run_id))
    if not any(row.run_id for row in rows):
        return Counter(), {}
    evidence = read_research_evidence(factory, rows)
    counts: Counter[str] = Counter()
    for spelling, ids in evidence.by_value.items():
        if artist_spelling_key(spelling) == library.key:
            counts.update(ids)
    return counts, dict(evidence.names)


def resolve_artist(
    factory: SessionFactory,
    library: ArtistLibrary,
    *,
    artist_id: str | None,
    search: ArtistSearch | None,
    is_cancelled: Callable[[], bool] | None = None,
) -> ArtistIdentity:
    """The MusicBrainz artist: the one given, the one research gave the artist's files, or the
    one artist search whose name (else alias) is the artist's; several or none: a choice."""

    if artist_id:
        return ArtistIdentity(_canonical_id(artist_id), None, "given")
    counts, names = library_artist_ids(factory, library)
    ranked = counts.most_common(2)
    if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
        identity = ranked[0][0]
        return ArtistIdentity(_canonical_id(identity), names.get(identity), "library")
    if search is None:
        raise ValueError(
            "No matched file names this artist's MusicBrainz id and the artist search is not "
            "available: give artist_id, or turn on online lookups and MusicBrainz in Settings."
        )
    found = tuple(search.search_artists(library.artist, is_cancelled=is_cancelled) or ())
    by_name = [item for item in found if artist_spelling_key(item.name) == library.key]
    by_alias = [
        item
        for item in found
        if item not in by_name
        and any(
            artist_spelling_key(alias) == library.key
            for alias in (item.sort_name or "", *item.aliases)
        )
    ]
    for group in (by_name, by_alias):
        if len(group) == 1:
            return ArtistIdentity(group[0].artist_id, group[0].name, "search")
        if group:
            return ArtistIdentity(None, None, "choose", tuple(_candidate(item) for item in group))
    return ArtistIdentity(None, None, "choose", tuple(_candidate(item) for item in found))


def _candidate(item: Any) -> dict[str, Any]:
    return {
        "musicbrainz_id": item.artist_id,
        "name": item.name,
        "disambiguation": item.disambiguation,
        "type": item.artist_type,
        "score": item.score,
    }


@dataclass(frozen=True, slots=True)
class ReportRow:
    """One release group of the report, missing or in the Library."""

    group: DiscographyReleaseGroup
    kind: str
    in_library: bool
    matched_by: str | None
    library_albums: tuple[str, ...]
    # Missing, while an unmatched Library album of the same title counts as another release
    # group of that title (the title match pairs one album with one release group).
    same_title_albums: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        group = self.group
        return {
            "release_group_id": group.release_group_id,
            "title": group.title,
            "release_type": self.kind,
            "release_type_label": TYPE_LABELS[self.kind],
            "primary_type": group.primary_type,
            "secondary_types": list(group.secondary_types),
            "first_release_date": group.first_release_date,
            "year": group.year,
            "musicbrainz_url": _MUSICBRAINZ_SITE + group.release_group_id,
            "in_library": self.in_library,
            "matched_by": self.matched_by,
            "library_albums": list(self.library_albums),
            "same_title_albums": list(self.same_title_albums),
        }


def title_matches(
    groups: Sequence[DiscographyReleaseGroup], library: ArtistLibrary
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Which release group each unmatched Library album counts as, and the release groups of
    the same title it does not (release group id -> the albums' titles, both).

    An album counts as at most one release group of its title, whatever the run lists: the one
    of the kind its track count suggests, then the nearest first release year
    (``domain/missing_albums.best_title_match``). A Library holding only the single "Thriller"
    keeps the album "Thriller" missing."""

    chosen: dict[str, set[str]] = defaultdict(set)
    others: dict[str, set[str]] = defaultdict(set)
    keyed = [(group, title_keys(group.title)) for group in groups]
    for album in library.unmatched_albums:
        same = [group for group, keys in keyed if keys & album.keys]
        best = best_title_match(
            [(group.release_group_id, group.primary_type, group.year) for group in same],
            tracks=album.tracks,
            year=album.year,
        )
        for group in same:
            target = chosen if group.release_group_id == best else others
            target[group.release_group_id].add(album.title)
    return chosen, others


def classify(
    groups: Sequence[DiscographyReleaseGroup],
    filters: ReportFilters,
    library: ArtistLibrary,
    owned: Mapping[str, tuple[str, ...]],
) -> tuple[list[ReportRow], int]:
    """The rows within the filters of every release group read, and how many the filters left
    out. The title match weighs every release group read, also those the filters leave out."""

    by_title, same_title = title_matches(groups, library) if filters.title_match else ({}, {})
    rows: list[ReportRow] = []
    left_out = 0
    for group in groups:
        kind = release_type(group.primary_type, group.secondary_types)
        if not filters.keeps(kind, group.year):
            left_out += 1
            continue
        identifier = group.release_group_id
        matched = owned.get(identifier.casefold())
        if matched:
            rows.append(ReportRow(group, kind, True, "release_group", matched))
        elif identifier in by_title:
            rows.append(ReportRow(group, kind, True, "title", tuple(sorted(by_title[identifier]))))
        else:
            others = tuple(sorted(same_title.get(identifier, ())))
            rows.append(ReportRow(group, kind, False, None, (), others))
    return rows, left_out


def _row_order(row: ReportRow) -> tuple[int, str, str]:
    return (
        RELEASE_TYPES.index(row.kind),
        row.group.first_release_date or "9999",
        row.group.title.casefold(),
    )


@dataclass(frozen=True, slots=True)
class _KeptPage:
    payload: Mapping[str, object]
    expires_at: datetime | None


class BestEffortCache:
    """The provider cache, whose writes may fail: a window that only reads (another process
    holds the writer lease) opens the database read-only. A page the database refuses is kept
    in this process's memory instead (the newest ``MEMORY_PAGES``, until it expires), so
    Continue, another filter and the export do not download it again."""

    MEMORY_PAGES: ClassVar[int] = 200
    _memory: ClassVar[OrderedDict[tuple[str, str], _KeptPage]] = OrderedDict()
    _lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self, cache: ProviderCache) -> None:
        self._cache = cache

    def get(self, *, provider: str, key: str, now: Any = None) -> Any:
        found: ProviderCacheRecord | None = self._cache.get(provider=provider, key=key, now=now)
        if found is not None:
            return found
        with self._lock:
            kept = self._memory.get((provider, key))
            if kept is None:
                return None
            if kept.expires_at is not None and now is not None and kept.expires_at <= now:
                del self._memory[(provider, key)]
                return None
            self._memory.move_to_end((provider, key))
        return SimpleNamespace(payload=kept.payload)

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> Any:
        try:
            return self._cache.upsert(
                provider=provider,
                key=key,
                payload=payload,
                retrieved_at=retrieved_at,
                expires_at=expires_at,
            )
        except SQLAlchemyError:
            with self._lock:
                self._memory[(provider, key)] = _KeptPage(dict(payload), expires_at)
                self._memory.move_to_end((provider, key))
                while len(self._memory) > self.MEMORY_PAGES:
                    self._memory.popitem(last=False)
            return None

    @classmethod
    def forget(cls) -> None:
        """Drop the pages kept in memory (tests)."""

        with cls._lock:
            cls._memory.clear()


def missing_albums_report(
    factory: SessionFactory,
    discography: DiscographySource | None,
    search: ArtistSearch | None,
    *,
    artist: str,
    artist_id: str | None = None,
    filters: ReportFilters,
    offset: int = 0,
    csv_output: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """The report for ``artist`` from release group ``offset`` (see the module)."""

    if not isinstance(artist, str) or not artist.strip():
        raise ValueError("artist must name an artist.")
    if len(artist) > 500:
        raise ValueError("artist must be at most 500 characters.")
    if offset < 0 or offset % PAGE_SIZE or offset >= MAX_RELEASE_GROUPS:
        raise ValueError(
            f"offset must be 0 or a multiple of {PAGE_SIZE} below {MAX_RELEASE_GROUPS:,}."
        )
    if is_various_artists_name(" ".join(artist.split())):
        raise ValueError(
            "Missing albums reads one artist's discography, and Various Artists is not one "
            "artist: choose a track's own artist instead."
        )
    if discography is None:
        raise ValueError(
            "The Missing albums report reads MusicBrainz: turn on online lookups and MusicBrainz "
            "in Settings > Identification and research > Online sources."
        )
    cancelled = is_cancelled or (lambda: False)
    library = read_artist_library(factory, artist)
    identity = resolve_artist(
        factory, library, artist_id=artist_id, search=search, is_cancelled=cancelled
    )
    result: dict[str, Any] = {
        "artist": {
            "name": library.artist,
            "musicbrainz_id": identity.musicbrainz_id,
            "musicbrainz_name": identity.name,
            "found_by": identity.found_by,
        },
        "filters": filters.document(),
        "library": {
            "albums": len(library.albums),
            "matched_files": library.matched_records,
            "unmatched_files": library.unmatched_records,
            **artist_left_out(factory, artist).document(),
        },
    }
    if identity.musicbrainz_id is None:
        return {
            **result,
            "status": "choose_artist",
            "complete": False,
            "candidates": list(identity.candidates),
            "albums": [],
            "groups": [],
            "counts": _counts([], 0, 0),
            "undated": 0,
            "read": 0,
            "total": 0,
            "next_offset": None,
            "limited": False,
        }
    groups: dict[str, DiscographyReleaseGroup] = {}
    owned: dict[str, tuple[str, ...]] = {}
    # 0.9.9: whether the pages are read again because the discography changed between two.
    refresh = False
    total: int | None = None
    position = offset
    stopped = False
    # Why a run stopped without being asked to: MusicBrainz did not answer, or sent a page it
    # could not read. Continue (or the next run) reads on from ``next_offset``.
    reason: str | None = None
    report = progress or (lambda _done, _total, _text: None)
    while total is None or position < min(total, MAX_RELEASE_GROUPS):
        if cancelled():
            stopped = True
            break
        try:
            page = discography.page(
                identity.musicbrainz_id,
                official_only=filters.official_only,
                offset=position,
                is_cancelled=cancelled,
                refresh=refresh,
            )
        except ProviderHttpError as exc:
            stopped = True
            if exc.failure_kind == "not_sent":
                reason = str(exc)  # 0.9.10: switched off on the way
            elif exc.failure_kind != "cancelled" and not cancelled():
                reason = "MusicBrainz did not answer; Continue tries again."
            break
        except ProviderResponseError:
            stopped = True
            reason = "MusicBrainz sent a page that could not be read; Continue tries again."
            break
        if total is not None and page.total != total and not refresh:
            # A page kept before a pause and one read after it do not join up: an album could
            # stand on both or on neither. Every page is read again, once.
            refresh, total, position = True, None, offset
            groups.clear()
            owned.clear()
            continue
        total = page.total
        if not page.release_groups and position < min(total, MAX_RELEASE_GROUPS):
            stopped = True
            reason = "MusicBrainz sent an empty page before the end; Continue tries again."
            break
        owned.update(
            owned_release_groups(
                factory, library, (group.release_group_id for group in page.release_groups)
            )
        )
        groups.update((group.release_group_id, group) for group in page.release_groups)
        position += PAGE_SIZE
        read = min(position, total)
        report(read, min(total, MAX_RELEASE_GROUPS), f"Read {read:,} of {total:,} release groups")
    rows, left_out = classify(tuple(groups.values()), filters, library, owned)
    total = total or 0
    read = min(position, total) if total else offset
    listed = sorted(
        (row for row in rows if filters.include_owned or not row.in_library), key=_row_order
    )
    dated = filters.year_from is not None or filters.year_to is not None
    undated = sum(
        dated
        and group.year is None
        and release_type(group.primary_type, group.secondary_types) in filters.types
        for group in groups.values()
    )
    complete = not stopped
    limited = total > MAX_RELEASE_GROUPS
    result.update(
        {
            "status": "stopped" if stopped else "complete",
            "complete": complete,
            "stop_reason": reason,
            "candidates": [],
            "albums": [row.document() for row in listed],
            "groups": _groups(rows),
            "counts": _counts(rows, left_out, read - offset),
            # 0.9.9: of those the filters left out, the ones without a date: nobody can say
            # whether they belong to the chosen years.
            "undated": undated,
            "read": read,
            "total": total,
            "offset": offset,
            "next_offset": position if stopped else None,
            "limited": limited,
        }
    )
    if csv_output and complete and offset == 0:
        result["csv"] = missing_albums_csv(library.artist, result["albums"])
        if limited:
            result["csv_note"] = (
                f"The CSV lists the first {MAX_RELEASE_GROUPS:,} of {total:,} release groups "
                "only: a run reads at most that many."
            )
    elif csv_output:
        result["csv_note"] = (
            "No CSV: the run did not read the whole discography from its first release group. "
            "Run it again from the start; the pages already read come from the cache."
        )
    return result


def _groups(rows: Sequence[ReportRow]) -> list[dict[str, Any]]:
    missing = Counter(row.kind for row in rows if not row.in_library)
    owned = Counter(row.kind for row in rows if row.in_library)
    return [
        {
            "release_type": kind,
            "label": TYPE_LABELS[kind],
            "missing": missing[kind],
            "in_library": owned[kind],
        }
        for kind in RELEASE_TYPES
        if missing[kind] or owned[kind]
    ]


def _counts(rows: Sequence[ReportRow], left_out: int, read: int) -> dict[str, int]:
    return {
        "release_groups_read": read,
        "filtered_out": left_out,
        "missing": sum(not row.in_library for row in rows),
        "in_library_by_release_group": sum(row.matched_by == "release_group" for row in rows),
        "in_library_by_title": sum(row.matched_by == "title" for row in rows),
    }


def missing_albums_csv(artist: str, albums: Sequence[Mapping[str, Any]]) -> str:
    """The report's rows as CSV (``CSV_FIELDS``; a cell that a spreadsheet would read as a
    formula starts with an apostrophe)."""

    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, CSV_FIELDS, lineterminator="\r\n")
    writer.writeheader()
    for album in albums:
        writer.writerow(
            {
                "artist": _cell(artist),
                "release_type": album["release_type"],
                "title": _cell(album["title"]),
                "first_release_date": album.get("first_release_date") or "",
                "primary_type": _cell(album.get("primary_type") or ""),
                "secondary_types": _cell("; ".join(album.get("secondary_types") or ())),
                "release_group_id": album["release_group_id"],
                "musicbrainz_url": album["musicbrainz_url"],
                "in_library": "yes" if album["in_library"] else "no",
                "matched_by": album.get("matched_by") or "",
                "library_albums": _cell("; ".join(album.get("library_albums") or ())),
            }
        )
    return output.getvalue()


def _cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


__all__ = [
    "CSV_FIELDS",
    "MAX_RELEASE_GROUPS",
    "OPERATION",
    "RELEASE_TYPES",
    "TYPE_LABELS",
    "TYPE_PRESETS",
    "ArtistIdentity",
    "ArtistLibrary",
    "BestEffortCache",
    "ReportFilters",
    "UnmatchedAlbum",
    "classify",
    "missing_albums_csv",
    "missing_albums_report",
    "owned_release_groups",
    "read_artist_library",
    "release_type",
    "report_filters",
    "resolve_artist",
    "title_keys",
    "title_matches",
]
