"""The Library's albums as one in-memory index: read once, then filtered and sorted in memory.

The Albums view (Library's Tracks | Albums switch) and ``library.albums.list`` share this module.

* :func:`read_album_index` reads the Library's tracks once (one ``SELECT`` of the columns an
  album needs, no per-album query) and groups them in Python into :class:`AlbumEntry` rows. It
  reads only the columns stored before the tracks' fingerprints (a few KB each, which the table
  keeps inline): the first grid needs no more. An
  album is the tracks that share an album title and an owner: the album artist, or the track
  artist when the file has no album-artist tag, compared without case and with spacing folded
  (the key of ``library_albums`` and of the cover write's album scope). A title with its own disc
  qualifier ("Hits (Disc 2)") stays an album of its own. Tracks without an album tag form no
  album; they are counted.
* :func:`read_album_facts` adds the tracks waiting in Review and the ones not identified (the
  columns after the fingerprints) and what the journals and the cover facts know: Check cover (a
  stand-in cover written when no original was found, from ``marked_cover_commits``; a reviewed
  cover still waiting to be written, from the pending cover retries), Approved (a cover chosen in
  Review for a track without one) and the cover facts' summary per album (Small cover, Mixed
  covers: only from ``cover_facts.summarize_album_covers`` once ``cover_facts_coverage`` reports
  facts).
* :func:`album_states` classifies one album (every flag, and the one badge by precedence),
  :func:`why_flagged` says why in one plain sentence, and :class:`AlbumSelection` filters, counts
  and sorts the whole index in memory (each sort order is computed once).

Read-only: nothing here writes.
"""

from __future__ import annotations

import gc
import json
import re
import threading
import time
import weakref
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from operator import attrgetter, itemgetter
from pathlib import Path
from typing import Any, Final, Literal, overload

from sqlalchemy import String, and_, literal, select, text, type_coerce
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.cover_facts import (
    FACTS_EXCLUDED_STATUSES,
    STALE_RECORDS_SQL,
    AlbumCoverSummary,
    CoverFactsCoverage,
    all_current_pictures,
    aware_time,
    summarize_album_covers,
    summarize_pictures_by_album,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.release_policy import looks_like_live_album_title
from beatneat.application.worker_reads import inventory_rows_estimate, read_in_worker
from beatneat.db.analytics_expressions import album_folder_key
from beatneat.db.cover_marker_repository import MAX_MARKED_COVERS, marked_cover_commits
from beatneat.db.data_generations import Generations, read_generations
from beatneat.db.folded_text import NAME_SEPARATOR, folded_name
from beatneat.db.inventory_scope import library_filter, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.repositories import _inventory_filter_expression
from beatneat.db.reviewed_cover_retry_repository import ReviewedCoverRetryRepository
from beatneat.domain.cover_facts import PictureFact
from beatneat.domain.library import InventoryFilter
from beatneat.domain.various_artists import is_various_artists_name

type AlbumFilter = Literal[
    "needs_attention",
    "no_cover",
    "some_missing",
    "check_cover",
    "small_cover",
    "mixed_covers",
    "not_identified",
    "all",
]
type AlbumSort = Literal[
    "album_artist",
    "album",
    "year",
    "tracks",
    "genre",
    "cover_state",
    "missing_covers",
    "recently_added",
    "in_review",
]
type OneTrackAlbums = Literal["show", "hide", "singles"]
type LiveShowDetection = Literal["genre", "title_pattern", "either", "off"]

FILTERS: Final[tuple[AlbumFilter, ...]] = (
    "needs_attention",
    "no_cover",
    "some_missing",
    "check_cover",
    "small_cover",
    "mixed_covers",
    "not_identified",
    "all",
)
FILTER_LABELS: Final[dict[str, str]] = {
    "needs_attention": "Needs attention",
    "no_cover": "No cover",
    "some_missing": "Some missing",
    "check_cover": "Check cover",
    "small_cover": "Small cover",
    "mixed_covers": "Mixed covers",
    "not_identified": "Not identified",
    "all": "All",
}
# The filters that need the cover facts (each track's picture size and fingerprint).
FACT_FILTERS: Final = frozenset({"small_cover", "mixed_covers"})
SORTS: Final[tuple[AlbumSort, ...]] = (
    "album_artist",
    "album",
    "year",
    "tracks",
    "genre",
    "cover_state",
    "missing_covers",
    "recently_added",
    "in_review",
)
SORT_LABELS: Final[dict[str, str]] = {
    "album_artist": "Album artist",
    "album": "Album",
    "year": "Year",
    "tracks": "Tracks",
    "genre": "Genre",
    "cover_state": "Cover state",
    "missing_covers": "Tracks missing a cover",
    "recently_added": "Recently added",
    "in_review": "Tracks waiting in Review",
}
ONE_TRACK_CHOICES: Final[tuple[OneTrackAlbums, ...]] = ("show", "hide", "singles")
LIVE_SHOW_DETECTIONS: Final[tuple[LiveShowDetection, ...]] = (
    "genre",
    "title_pattern",
    "either",
    "off",
)
# The genre that marks a live show (the live-show poster rule), compared without case.
LIVE_GENRE: Final = "live performance"
# The badge, one per album, by precedence (``album_states``): a cover written in this session,
# a cover chosen in Review and not written yet, then the cover problems, then a proposal waiting.
BADGE_ORDER: Final = (
    "applied",
    "approved",
    "no_cover",
    "check_cover",
    "mixed_covers",
    "small_cover",
    "some_missing",
    "ready",
)
DEFAULT_SMALL_COVER_MIN_PIXELS: Final = 300
# Record ids per IN (...) of a batched read (well under SQLite's variable limit).
_CHUNK: Final = 900
# Rows fetched and grouped at a time by a library-wide read (0.8.15: they die young).
FETCH_ROWS: Final = 4096
_SEPARATOR: Final = NAME_SEPARATOR
# A date-and-venue title: "1977-05-08: Barton Hall, Cornell" (the date first, as
# release_policy's compilation markers recognise it) or "Cornell, 1977-05-08" (the date last).
_DATE: Final = r"(?:1[89]|20)\d\d-[01]\d-[0-3]\d"
_DATE_VENUE_TITLE: Final = re.compile(
    rf"^\s*{_DATE}\s*(?::|-|\u2013|\u2014|,)\s*\S|\S.*,\s*{_DATE}\s*\)?\s*$"
)


@dataclass(frozen=True, slots=True)
class AlbumEntry:
    """One album of the Library: its words, counts and track record ids."""

    key: str
    title: str
    owner: str
    tracks: int
    with_cover: int
    discs: int
    year_min: int | None
    year_max: int | None
    genre: str | None
    formats: tuple[str, ...]
    # The newest track's ``discovered_at`` as stored (ISO text; "" without one).
    added_at: str
    live_genre_tracks: int
    # Disc, then track order.
    record_ids: tuple[int, ...]
    # The first track (in that order) that embeds a cover: the one a thumbnail is read from.
    cover_record_id: int | None
    # The first track's title (a one-track album's tile shows its song).
    first_title: str | None
    tagged_completeness: tuple[int, int] | None = None

    @property
    def tracks_without_cover(self) -> int:
        return self.tracks - self.with_cover

    @property
    def one_track(self) -> bool:
        return self.tracks == 1

    @property
    def search_text(self) -> str:
        return f"{self.title}\n{self.owner}".casefold()

    @property
    def year_text(self) -> str:
        if self.year_min is None:
            return ""
        if self.year_max is not None and self.year_max != self.year_min:
            return f"{self.year_min}\u2013{self.year_max}"
        return str(self.year_min)


# Exact tuples of scalar fields (including nested scalar tuples) leave cyclic GC after
# collection. Keep the domain records available at the point of use.
type _RecordValues = tuple[Any, ...]
_ENTRY_FIELDS = tuple(field.name for field in fields(AlbumEntry))
_entry_values: Callable[[AlbumEntry], _RecordValues] = attrgetter(*_ENTRY_FIELDS)
_KEY = _ENTRY_FIELDS.index("key")
_TITLE = _ENTRY_FIELDS.index("title")
_OWNER = _ENTRY_FIELDS.index("owner")
_TRACKS = _ENTRY_FIELDS.index("tracks")
_WITH_COVER = _ENTRY_FIELDS.index("with_cover")
_YEAR = _ENTRY_FIELDS.index("year_min")
_GENRE = _ENTRY_FIELDS.index("genre")
_ADDED = _ENTRY_FIELDS.index("added_at")
_LIVE_GENRE_TRACKS = _ENTRY_FIELDS.index("live_genre_tracks")
_RECORDS = _ENTRY_FIELDS.index("record_ids")
_COVER_RECORD = _ENTRY_FIELDS.index("cover_record_id")


class _RecordsByKey[Record](Mapping[str, Record]):
    def __init__(self, values: dict[str, _RecordValues], unpack: Callable[..., Record]) -> None:
        self.values_by_key = values
        self._unpack = unpack

    def __getitem__(self, key: str) -> Record:
        return self._unpack(*self.values_by_key[key])

    def __iter__(self) -> Iterator[str]:
        return iter(self.values_by_key)

    def __len__(self) -> int:
        return len(self.values_by_key)


class AlbumRows(Sequence[AlbumEntry]):
    """Album records materialized per read, with shared values across orders and selections."""

    def __init__(self, values: tuple[_RecordValues, ...]) -> None:
        self._values = values

    @classmethod
    def from_entries(cls, entries: Iterable[AlbumEntry]) -> AlbumRows:
        return cls(tuple(map(_entry_values, entries)))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AlbumRows):
            return NotImplemented
        return self._values == other._values

    def __len__(self) -> int:
        return len(self._values)

    @overload
    def __getitem__(self, position: int) -> AlbumEntry: ...

    @overload
    def __getitem__(self, position: slice) -> AlbumRows: ...

    def __getitem__(self, position: int | slice) -> AlbumEntry | AlbumRows:
        if isinstance(position, slice):
            return AlbumRows(self._values[position])
        return AlbumEntry(*self._values[position])

    def __iter__(self) -> Iterator[AlbumEntry]:
        return (AlbumEntry(*values) for values in self._values)

    def keys(self) -> Iterator[str]:
        return (values[_KEY] for values in self._values)

    def prepend(self, entry: AlbumEntry) -> AlbumRows:
        return AlbumRows((_entry_values(entry), *self._values))

    def filter_keys(self, keep: Callable[[str], bool]) -> AlbumRows:
        return AlbumRows(tuple(row for row in self._values if keep(row[_KEY])))

    def filter_covers(self, *, partial: bool) -> AlbumRows:
        if partial:
            return AlbumRows(
                tuple(row for row in self._values if 0 < row[_WITH_COVER] < row[_TRACKS])
            )
        return AlbumRows(tuple(row for row in self._values if row[_WITH_COVER] == 0))


@dataclass(frozen=True, slots=True)
class AlbumIndex:
    """Every album of one read, sorted by key, and what the read counted."""

    albums: AlbumRows
    tracks: int
    tracks_without_album: int
    read_at: datetime
    seconds: float
    by_key: Mapping[str, AlbumEntry] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        albums: Iterable[AlbumEntry],
        *,
        tracks_without_album: int = 0,
        read_at: datetime | None = None,
        seconds: float = 0.0,
    ) -> AlbumIndex:
        ordered = AlbumRows.from_entries(sorted(albums, key=lambda entry: entry.key))
        return cls(
            albums=ordered,
            tracks=sum(row[_TRACKS] for row in ordered._values),
            tracks_without_album=tracks_without_album,
            read_at=read_at or datetime.now(UTC),
            seconds=seconds,
            by_key=_RecordsByKey({row[_KEY]: row for row in ordered._values}, AlbumEntry),
        )

    def record_map(self) -> dict[int, str]:
        """Inventory record id -> album key."""

        return {record: row[_KEY] for row in self.albums._values for record in row[_RECORDS]}

    def home_counts(self) -> tuple[int, int, int]:
        """Albums without covers, albums missing some covers, and all albums."""

        no_cover = sum(1 for row in self.albums._values if row[_WITH_COVER] == 0)
        some_missing = sum(1 for row in self.albums._values if 0 < row[_WITH_COVER] < row[_TRACKS])
        return no_cover, some_missing, len(self.albums)

    def changed_cover_records(self, previous: AlbumIndex) -> set[str]:
        previous_covers = previous.by_key
        if isinstance(previous_covers, _RecordsByKey):
            old_values = previous_covers.values_by_key
            return {
                row[_KEY]
                for row in self.albums._values
                if (old := old_values.get(row[_KEY])) is not None
                and old[_COVER_RECORD] != row[_COVER_RECORD]
            }
        return {
            entry.key
            for entry in self.albums
            if (old_entry := previous_covers.get(entry.key)) is not None
            and old_entry.cover_record_id != entry.cover_record_id
        }


EMPTY_INDEX: Final = AlbumIndex.build(())


@dataclass(frozen=True, slots=True)
class CheckCover:
    """Why an album is Check cover: its tracks with a stand-in cover, or a cover still waiting."""

    stand_in: int = 0
    waiting: int = 0

    def __bool__(self) -> bool:
        return bool(self.stand_in or self.waiting)


_cover_values: Callable[[AlbumCoverSummary], _RecordValues] = attrgetter(
    "tracks_with_facts", "tracks_total", "short_side", "mixed"
)


@dataclass(frozen=True, slots=True)
class AlbumFacts:
    """What the journals and the cover facts add to an index (``read_album_facts``)."""

    check: Mapping[str, CheckCover]
    approved: frozenset[str]
    summaries: Mapping[str, AlbumCoverSummary]
    coverage: CoverFactsCoverage
    read_at: datetime
    seconds: float = 0.0
    # False until the facts were read (the view says "reading…" for Check cover meanwhile).
    loaded: bool = True
    # Album key -> its tracks waiting in Review, and its tracks neither identified nor ambiguous.
    in_review: Mapping[str, int] = field(default_factory=dict)
    not_identified: Mapping[str, int] = field(default_factory=dict)
    # 0.8.61: album key -> its tracks research looked for and found nothing for (``unresolved``).
    unresolved: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.summaries and not isinstance(self.summaries, _RecordsByKey):
            object.__setattr__(
                self,
                "summaries",
                _RecordsByKey(
                    {key: _cover_values(summary) for key, summary in self.summaries.items()},
                    AlbumCoverSummary,
                ),
            )

    @property
    def facts_available(self) -> bool:
        """Whether Small cover and Mixed covers can be told (any track has cover facts)."""

        return self.coverage.tracks_with_facts > 0


EMPTY_FACTS: Final = AlbumFacts(
    check={},
    approved=frozenset(),
    summaries={},
    coverage=CoverFactsCoverage(0, 0, None),
    read_at=datetime.fromtimestamp(0, UTC),
    loaded=False,
)


@dataclass(frozen=True, slots=True)
class AlbumRules:
    """The settings that decide an album's states."""

    small_cover_min_pixels: int = DEFAULT_SMALL_COVER_MIN_PIXELS
    live_show_detection: LiveShowDetection = "genre"
    # 0.8.17 (``mixed_covers_compilations``): "leave" (default, ruling (ar)) leaves a
    # compilation album (album artist Various Artists) out of Mixed covers; "include" counts it.
    mixed_covers_compilations: Literal["leave", "include"] = "leave"

    def small_cover(self, short_side: int | None) -> bool:
        return short_side is not None and short_side < self.small_cover_min_pixels

    @classmethod
    def from_settings(cls, settings: Any) -> AlbumRules:
        detection = str(getattr(settings, "albums_live_show_detection", "genre"))
        compilations = str(getattr(settings, "mixed_covers_compilations", "leave"))
        return cls(
            small_cover_min_pixels=int(
                getattr(settings, "albums_small_cover_min_pixels", DEFAULT_SMALL_COVER_MIN_PIXELS)
            ),
            live_show_detection=detection if detection in LIVE_SHOW_DETECTIONS else "genre",
            mixed_covers_compilations="include" if compilations == "include" else "leave",
        )


@dataclass(frozen=True, slots=True)
class AlbumStates:
    """Every cover fact of one album, and its one badge."""

    no_cover: bool = False
    some_missing: bool = False
    check_cover: bool = False
    mixed_covers: bool = False
    small_cover: bool = False
    live_show: bool = False
    approved: bool = False
    ready: bool = False
    applied: bool = False
    not_identified: bool = False
    short_side: int | None = None
    # The album's tracks waiting in Review and not identified (known once the facts are read).
    in_review: int = 0
    not_identified_tracks: int = 0
    # 0.8.61: its tracks research looked for and found nothing for (Add to MusicBrainz).
    unresolved_tracks: int = 0
    # 0.8.17: its tracks carry more than one picture, but it is a compilation that
    # ``mixed_covers_compilations`` (leave) leaves out of Mixed covers (ruling (ar)).
    mixed_compilation: bool = False

    @property
    def needs_attention(self) -> bool:
        return (
            self.no_cover
            or self.some_missing
            or self.check_cover
            or self.mixed_covers
            or self.small_cover
        )

    @property
    def badge(self) -> str | None:
        """The one badge a tile shows (``BADGE_ORDER``), or None: nothing to do."""

        for key in BADGE_ORDER:
            if getattr(self, key):
                return key
        return None

    @property
    def problems(self) -> tuple[str, ...]:
        """The cover problems, in badge order."""

        return tuple(
            key
            for key in ("no_cover", "check_cover", "mixed_covers", "small_cover", "some_missing")
            if getattr(self, key)
        )


def looks_like_live_show_title(title: str | None) -> bool:
    """A date-and-venue title ("1977-05-08: Barton Hall", "Cornell, 1977-05-08") or a concert
    title release_policy recognises ("Live at ...", "MTV Unplugged")."""

    if not title:
        return False
    return bool(_DATE_VENUE_TITLE.search(title)) or looks_like_live_album_title(title)


def is_live_show(entry: AlbumEntry, detection: str) -> bool:
    """Whether the album is a live show under the ``albums_live_show_detection`` setting."""

    return _is_live_show(entry.title, entry.live_genre_tracks, entry.tracks, detection)


def _is_live_show(title: str, live_genre_tracks: int, tracks: int, detection: str) -> bool:
    by_genre = live_genre_tracks * 2 > tracks
    if detection == "genre":
        return by_genre
    if detection == "title_pattern":
        return looks_like_live_show_title(title)
    if detection == "either":
        return by_genre or looks_like_live_show_title(title)
    return False


def is_compilation_album(owner: str | None) -> bool:
    """0.8.17: whether an album's owner (its album artist) names a compilation: Various
    Artists in English or another language (``domain/various_artists``)."""

    return bool(owner) and is_various_artists_name(str(owner).strip())


def album_states(
    entry: AlbumEntry,
    facts: AlbumFacts,
    rules: AlbumRules,
    applied: frozenset[str] | set[str] = frozenset(),
) -> AlbumStates:
    """Classify one album from its counts, the journals' facts and the cover facts."""

    return AlbumStates(
        *_classify_album(
            entry.key,
            entry.title,
            entry.owner,
            entry.tracks,
            entry.with_cover,
            entry.live_genre_tracks,
            facts,
            rules,
            applied,
        )
    )


def _classify_album(
    key: str,
    title: str,
    owner: str,
    tracks: int,
    with_cover: int,
    live_genre_tracks: int,
    facts: AlbumFacts,
    rules: AlbumRules,
    applied: frozenset[str] | set[str],
) -> _RecordValues:
    short_side = None
    mixed = False
    if facts.facts_available:
        summaries = facts.summaries
        if isinstance(summaries, _RecordsByKey):
            if (values := summaries.values_by_key.get(key)) is not None:
                _, _, short_side, mixed = values
        elif (summary := summaries.get(key)) is not None:
            short_side, mixed = summary.short_side, summary.mixed
    in_review = facts.in_review.get(key, 0)
    not_identified = facts.not_identified.get(key, 0)
    mixed_compilation = (
        mixed and rules.mixed_covers_compilations == "leave" and is_compilation_album(owner)
    )

    # AlbumStates field order, for reconstruction at the point of use.
    return (
        with_cover == 0,
        0 < with_cover < tracks,
        bool(facts.check.get(key)),
        mixed and not mixed_compilation,
        rules.small_cover(short_side),
        _is_live_show(title, live_genre_tracks, tracks, rules.live_show_detection),
        key in facts.approved,
        in_review > 0,
        key in applied,
        not_identified > 0,
        short_side,
        in_review,
        not_identified,
        facts.unresolved.get(key, 0),
        mixed_compilation,
    )


def matches_filter(states: AlbumStates, album_filter: str) -> bool:
    if album_filter == "all":
        return True
    if album_filter == "needs_attention":
        return states.needs_attention
    if album_filter == "not_identified":
        return states.not_identified
    return bool(getattr(states, album_filter, False))


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else (plural or singular + 's')}"


def why_flagged(
    entry: AlbumEntry, states: AlbumStates, rules: AlbumRules, facts: AlbumFacts
) -> str:
    """Why the album is flagged, in plain sentences; never a rule code."""

    sentences: list[str] = []
    if states.no_cover:
        sentences.append(
            "Its one track has no cover."
            if entry.tracks == 1
            else f"None of its {entry.tracks:,} tracks has a cover."
        )
    elif states.some_missing:
        missing = entry.tracks_without_cover
        sentences.append(
            f"{missing:,} of its {entry.tracks:,} tracks {'has' if missing == 1 else 'have'} "
            "no cover."
        )
    check = facts.check.get(entry.key)
    if check is not None and check.stand_in:
        sentences.append(
            "Its cover is a stand-in, written when no original cover was found; an original may "
            "exist now."
        )
    if check is not None and check.waiting:
        sentences.append(
            f"A cover chosen in Review could not be fetched when "
            f"{_plural(check.waiting, 'track was', 'tracks were')} written, so "
            f"{'it keeps' if check.waiting == 1 else 'they keep'} the previous cover."
        )
    if states.mixed_covers:
        sentences.append("Its tracks carry more than one picture.")
    if states.small_cover and states.short_side is not None:
        sentences.append(
            f"Its cover is {states.short_side:,} px on its shorter side, under the "
            f"{rules.small_cover_min_pixels:,} px set in Settings."
        )
    if states.approved:
        sentences.append("A cover was chosen in Review and is not written yet.")
    if states.ready and not sentences:
        sentences.append(
            f"{_plural(states.in_review, 'track waits', 'tracks wait')} in Review; the proposal "
            "may be about tags rather than the cover."
        )
    if states.applied:
        sentences.insert(0, "A cover was written in this session.")
    if not sentences:
        sentences.append(
            "Nothing to fix: every track has a cover."
            if facts.facts_available
            else "Nothing to fix: every track has a cover. Its size and whether the tracks agree "
            "are known once the cover facts are read."
        )
    if states.live_show:
        sentences.append(
            "It is a live show, so its cover is the show's poster if one exists, otherwise the "
            "act's closest album cover; a poster's shape is never flagged."
        )
    return " ".join(sentences)


# -- reading ---------------------------------------------------------------------------------


class _Accumulator:
    __slots__ = (
        "added",
        "formats",
        "genres",
        "live",
        "pairs",
        "tagged_total",
        "tracks",
        "with_cover",
        "year_max",
        "year_min",
    )

    def __init__(self) -> None:
        # The raw (album, owner) spellings that fold to this album, first seen first.
        self.pairs: list[_Pair] = []
        self.genres: dict[str, int] = {}
        self.formats: set[str] = set()
        self.tracks: list[tuple[int, int, int, bool, str | None]] = []
        self.tagged_total: int | None = 0
        self.with_cover = 0
        self.year_min: int | None = None
        self.year_max: int | None = None
        self.added = ""
        self.live = 0


class _Pair:
    """One raw (album, owner) spelling: the album it folds to (None: no album title), its
    spacing-folded title and owner, and how many tracks carry it."""

    __slots__ = ("count", "entry", "owner", "title")

    def __init__(self, entry: _Accumulator | None, title: str, owner: str) -> None:
        self.entry = entry
        self.title = title
        self.owner = owner
        self.count = 0


def _most_common(counts: Mapping[str, int]) -> str | None:
    best: str | None = None
    best_count = 0
    for value, count in counts.items():
        if count > best_count:
            best, best_count = value, count
    return best


def library_scope(session: Session, *, text_filter: str = "") -> InventoryFilter:
    """The Library's tracks: the saved roots, current files only (as ``library.albums.list``)."""

    return replace(library_filter(session), text=text_filter)


class AlbumGrouper:
    """Groups track rows (``_COLUMNS`` order) into albums, fed in chunks (:meth:`add`), so a
    read never holds every row at once (0.8.15: the rows die young, which keeps the garbage
    collector's passes short on the desktop's worker threads).

    The words of a track's album and owner repeat across an album's tracks: each raw spelling
    is folded once (``_Pair``) and counted per spelling; the title and owner counts are summed
    from the spellings when the albums are built, in the order each spelling was first seen, so
    the most common one (the first seen wins a tie) is the one counting every track gives."""

    __slots__ = (
        "_albums",
        "_folder_owners",
        "_genre_names",
        "_pairs",
        "_suffixes",
        "without_album",
    )

    def __init__(self) -> None:
        self._albums: dict[str, _Accumulator] = {}
        self._folder_owners: dict[tuple[str, str], _Accumulator] = {}
        self._pairs: dict[str, dict[str, _Pair]] = {}
        # 0.8.36 part LM: per stored genre text (a track's genres, a JSON array, or its first
        # genre), each genre's name and whether it marks a live show.
        self._genre_names: dict[str, tuple[tuple[str, bool], ...]] = {}
        self._suffixes: dict[str, str | None] = {}
        self.without_album = 0

    def _pair(self, album: str, raw_owner: str) -> _Pair:
        album_title = " ".join(str(album).split())
        owner = " ".join(str(raw_owner).split())
        entry: _Accumulator | None = None
        if album_title:
            key = folded_name(owner) + _SEPARATOR + folded_name(album_title)
            entry = self._albums.get(key)
            if entry is None:
                entry = self._albums[key] = _Accumulator()
        pair = _Pair(entry, album_title, owner)
        if entry is not None:
            entry.pairs.append(pair)
        self._pairs.setdefault(album, {})[raw_owner] = pair
        return pair

    def _suffix(self, raw_suffix: str) -> str | None:
        lowered = raw_suffix.lower()
        suffix = lowered if lowered and "\\" not in lowered and "/" not in lowered else None
        self._suffixes[raw_suffix] = suffix
        return suffix

    def add(self, rows: Iterable[Sequence[Any]]) -> None:
        pairs = self._pairs
        genre_names = self._genre_names
        suffixes = self._suffixes
        without_album = 0
        for (
            record_id,
            album,
            album_artist,
            artist,
            year,
            date,
            genre,
            artwork_count,
            disc,
            track,
            added,
            title,
            filename,
            *rest,
        ) in rows:
            if not album:
                without_album += 1
                continue
            # Blank is no name, as in every other count of the albums.
            raw_owner = (album_artist and album_artist.strip(" ") and album_artist) or artist or ""
            spellings = pairs.get(album)
            pair = None if spellings is None else spellings.get(raw_owner)
            if pair is None:
                pair = self._pair(album, raw_owner)
            entry = pair.entry
            if entry is None:
                without_album += 1
                continue
            pair.count += 1
            if len(rest) > 3:
                # Compilation and guest credits can split one on-disk album into several
                # display groups. Their positions cannot prove any group is incomplete.
                first = self._folder_owners.setdefault((pair.title.casefold(), rest[3]), entry)
                if first is not entry:
                    first.tagged_total = entry.tagged_total = None
            # 0.8.36 part LM: a track counts under each of its genres (``genres``, the 14th
            # column; rows read before 0.8.36 give their first genre).
            stored = rest[0] if rest and rest[0] and rest[0] != "[]" else genre
            if stored:
                known = genre_names.get(stored)
                if known is None:
                    known = genre_names[stored] = _genre_names_of(str(stored))
                live_track = False
                genres = entry.genres
                for name, live in known:
                    genres[name] = genres.get(name, 0) + 1
                    live_track = live_track or live
                if live_track:
                    entry.live += 1
            if year is not None and 1000 <= year <= 2999:
                value: int | None = year
            elif date and len(date) >= 4 and date[:4].isdigit():
                parsed = int(date[:4])
                value = parsed if 1000 <= parsed <= 2999 else None
            else:
                value = None
            if value is not None:
                if entry.year_min is None or value < entry.year_min:
                    entry.year_min = value
                if entry.year_max is None or value > entry.year_max:
                    entry.year_max = value
            if filename and "." in filename:
                raw_suffix = str(filename).rpartition(".")[2]
                suffix = (
                    suffixes[raw_suffix] if raw_suffix in suffixes else self._suffix(raw_suffix)
                )
                if suffix is not None:
                    entry.formats.add(suffix)
            covered = bool(artwork_count)
            if covered:
                entry.with_cover += 1
            if added and added > entry.added:
                entry.added = added
            entry.tracks.append((disc or 0, track or 0, record_id, covered, title))
            if entry.tagged_total is not None:
                total, disc_total = rest[1:3] if len(rest) >= 3 else (None, None)
                if (
                    not isinstance(total, int)
                    or not isinstance(track, int)
                    or not 1 <= track <= total
                    or (disc or 1) != 1
                    or (disc_total or 1) != 1
                    or entry.tagged_total not in (0, total)
                ):
                    entry.tagged_total = None
                else:
                    entry.tagged_total = total
        self.without_album += without_album

    def result(self) -> list[AlbumEntry]:
        result: list[AlbumEntry] = []
        for key, entry in self._albums.items():
            titles: dict[str, int] = {}
            owners: dict[str, int] = {}
            for pair in entry.pairs:
                if not pair.count:
                    continue
                titles[pair.title] = titles.get(pair.title, 0) + pair.count
                if pair.owner:
                    owners[pair.owner] = owners.get(pair.owner, 0) + pair.count
            tracks = sorted(entry.tracks)
            discs = max((disc for disc, _track, _id, _covered, _title in tracks), default=0)
            result.append(
                AlbumEntry(
                    key=key,
                    title=_most_common(titles) or "",
                    owner=_most_common(owners) or "",
                    tracks=len(tracks),
                    with_cover=entry.with_cover,
                    discs=max(1, discs),
                    year_min=entry.year_min,
                    year_max=entry.year_max,
                    genre=_most_common(entry.genres),
                    formats=tuple(sorted(entry.formats)),
                    added_at=entry.added,
                    live_genre_tracks=entry.live,
                    record_ids=tuple(record for _disc, _track, record, _covered, _title in tracks),
                    cover_record_id=next(
                        (record for _disc, _track, record, covered, _title in tracks if covered),
                        None,
                    ),
                    first_title=tracks[0][4] if tracks else None,
                    tagged_completeness=(
                        (len({track[1] for track in tracks}), entry.tagged_total)
                        if entry.tagged_total
                        else None
                    ),
                )
            )
        return result


def _genre_names_of(stored: str) -> tuple[tuple[str, bool], ...]:
    """The genres a stored text names (a JSON array of a track's genres, or one genre), each
    with its spaces collapsed and whether it is the live-show genre."""

    values: list[object] = [stored]
    if stored.startswith("["):
        try:
            loaded = json.loads(stored)
        except ValueError:
            loaded = None
        if isinstance(loaded, list):
            values = loaded
    found: list[tuple[str, bool]] = []
    for value in values:
        name = " ".join(str(value).split()) if isinstance(value, str) else ""
        if name and all(name != known for known, _live in found):
            found.append((name, name.casefold() == LIVE_GENRE))
    return tuple(found)


def group_rows(rows: Iterable[Sequence[Any]]) -> tuple[list[AlbumEntry], int]:
    """Group track rows (``_COLUMNS`` order) into albums; also count the rows without an album."""

    grouper = AlbumGrouper()
    grouper.add(rows)
    return grouper.result(), grouper.without_album


def _columns() -> tuple[Any, ...]:
    record = InventoryRecordModel
    return (
        record.id,
        record.album,
        record.album_artist,
        record.artist,
        record.year,
        record.date,
        record.genre,
        record.artwork_count,
        record.disc_number,
        record.track_number,
        # As stored (ISO text): no date parsing per row; it only orders "Recently added".
        type_coerce(record.discovered_at, String),
        record.title,
        record.filename,
        # 0.8.36 part LM: every genre of the track (a JSON array; NULL before it was read).
        record.genres,
        record.track_total,
        record.disc_total,
        album_folder_key(record),
    )


@contextmanager
def _bulk_allocation() -> Iterator[None]:
    """Pause the cyclic garbage collector while ~150,000 rows are read and grouped.

    The rows and their groups are acyclic and freed by reference counting; a collection pass over
    them on every few hundred allocations doubled the read's time on a production-size library.

    Only on the main thread (0.8.14): the collector is global, and re-enabling it from a worker
    made that worker the thread most likely to run the next collection, which may free a
    desktop window's Qt objects off the GUI thread. The desktop's reads run on worker threads,
    so they keep the collector; there the rows are read and grouped a chunk at a time
    (``FETCH_ROWS``, 0.8.15), so they die young and the collector's passes stay short.
    """

    if threading.current_thread() is not threading.main_thread():
        yield
        return
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def _driver_chunks(session: Session, statement: Any) -> Iterator[Sequence[Sequence[Any]]]:
    """The statement's rows, ``FETCH_ROWS`` at a time, on the session's own DB-API cursor (0.8.15:
    plain tuples instead of SQLAlchemy's result rows, about half the time of a library-wide
    read). The same SQL and bound values SQLAlchemy would send; values arrive as stored."""

    connection = session.connection()
    compiled = statement.compile(dialect=connection.dialect)
    positions = getattr(compiled, "positiontup", None)
    driver = getattr(connection.connection, "driver_connection", None)
    if driver is None or positions is None:  # pragma: no cover - every supported engine has both
        result = session.execute(statement)
        while chunk := result.fetchmany(FETCH_ROWS):
            yield chunk
        return
    parameters = compiled.construct_params()
    values = tuple(parameters[name] for name in positions)
    cursor = driver.cursor()
    try:
        cursor.execute(str(compiled), values)
        while chunk := cursor.fetchmany(FETCH_ROWS):
            yield chunk
    finally:
        cursor.close()


def _read_index(factory: sessionmaker[Session], text_filter: str) -> AlbumIndex:
    started = time.perf_counter()
    grouper = AlbumGrouper()
    with _bulk_allocation():
        with factory() as session:
            scope = library_scope(session, text_filter=text_filter)
            where = _inventory_filter_expression(scope)
            statement = select(*_columns()).where(where if where is not None else literal(True))
            for chunk in _driver_chunks(session, statement):
                pause_for_gui()  # 0.8.36: for a busy window or a foreground read (gui_yield)
                grouper.add(chunk)
        albums = grouper.result()
    return AlbumIndex.build(
        albums,
        tracks_without_album=grouper.without_album,
        read_at=datetime.now(UTC),
        seconds=time.perf_counter() - started,
    )


def read_album_index(factory: sessionmaker[Session], *, text_filter: str = "") -> AlbumIndex:
    """Read the Library's tracks once and group them into albums (read-only, no per-album query).

    ``text_filter`` keeps the tracks whose title, artist, album, file name or path contains it
    (the Library's own search, as ``library.albums.list``'s ``text``).

    0.8.15: remembered for the process while nothing it reads changed (see
    :class:`AlbumReadCache`): the same index object is returned until a change generation moves.

    0.8.37 (part SC, U-01): the read and its grouping run in a worker process of the shared pool
    (``worker_reads.read_in_worker``): Home and the Albums view read it in the background, and
    its Python (every track grouped into its album) took turns with the window and the other
    reads on this process's interpreter lock. The same index comes back.
    """

    return ALBUM_CACHE.index(
        factory,
        text_filter,
        lambda: read_in_worker(
            _read_index, factory, (text_filter,), rows=inventory_rows_estimate(factory)
        ),
    )


def _read_facts_in_worker(
    factory: sessionmaker[Session], index: AlbumIndex
) -> tuple[RecordFacts, AlbumFacts]:
    return read_in_worker(_read_facts, factory, (index,), rows=inventory_rows_estimate(factory))


def _record_ids_for_paths(session: Session, paths: Iterable[str]) -> dict[str, int]:
    """Exact-path matches (normalized as the inventory stores them): normalized path -> id."""

    wanted = sorted({normalize_path(Path(path)) for path in paths})
    found: dict[str, int] = {}
    record = InventoryRecordModel
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start : start + _CHUNK]
        for record_id, normalized in session.execute(
            select(record.id, record.normalized_path).where(
                and_(record.normalized_path.in_(chunk), record.status != "unavailable")
            )
        ):
            found[str(normalized)] = int(record_id)
    return found


_APPROVED_COVERS = text(
    "SELECT d.inventory_record_id FROM reviewer_decisions AS d "
    "JOIN inventory_records AS r ON r.id = d.inventory_record_id "
    "WHERE d.kind = 'cover' AND r.artwork_count = 0 AND r.review_state = 'approved' "
    "AND coalesce(json_extract(d.document, '$.cover.keep_current'), 0) != 1 "
    "AND NOT EXISTS (SELECT 1 FROM reviewer_decision_events AS e "
    "WHERE e.decision_id = d.id AND e.event IN ('stale', 'superseded', 'revoked'))"
)


@dataclass(frozen=True, slots=True)
class RecordFacts:
    """What :func:`read_album_facts` reads, per inventory record, before it is grouped by album
    (0.8.15): kept for the process while nothing it reads changed, so a text search's index or a
    refreshed one is grouped from it without reading again.

    ``in_review`` and ``not_identified``: the Library's records waiting in Review and neither
    identified nor ambiguous; ``unresolved`` (0.8.61): the records research looked for and found
    nothing for; ``stand_in``: record -> its stand-in cover writes still standing;
    ``waiting``: record -> its pending reviewed-cover retries; ``approved``: records with a cover
    chosen in Review and not written; ``coverage``: the cover facts' coverage of the Library."""

    in_review: frozenset[int]
    not_identified: frozenset[int]
    stand_in: Mapping[int, int]
    waiting: Mapping[int, int]
    approved: frozenset[int]
    coverage: CoverFactsCoverage
    read_at: datetime
    seconds: float = 0.0
    unresolved: frozenset[int] = frozenset()


type _Pictures = Mapping[int, PictureFact | None]


def _read_record_facts(factory: sessionmaker[Session]) -> tuple[RecordFacts, _Pictures]:
    """The per-record facts, and the current cover facts' pictures (record id -> picture, or
    None: current facts without a picture) of the Library's tracks."""

    started = time.perf_counter()
    # The cover facts' coverage counts the Library's records whose inspection did not fail
    # (``cover_facts.FACTS_EXCLUDED_STATUSES``); Review and identification count every one.
    scope: set[int] = set()
    in_review: set[int] = set()
    not_identified: set[int] = set()
    unresolved: set[int] = set()
    stand_in: Counter[int] = Counter()
    waiting: Counter[int] = Counter()
    approved: set[int] = set()
    record = InventoryRecordModel
    with factory() as session:
        # The Review and identification states (stored after the fingerprints).
        where = _inventory_filter_expression(library_scope(session))
        statement = select(
            record.id, record.review_state, record.identification_state, record.status
        ).where(where if where is not None else literal(True))
        excluded = FACTS_EXCLUDED_STATUSES
        for chunk in _driver_chunks(session, statement):
            pause_for_gui()  # 0.8.36: for a busy window or a foreground read (gui_yield)
            for record_id, review, identification, status in chunk:
                if status not in excluded:
                    scope.add(record_id)
                if review == "required":
                    in_review.add(record_id)
                if identification not in ("identified", "ambiguous"):
                    not_identified.add(record_id)
                if identification == "unresolved":
                    unresolved.add(record_id)
        commits = marked_cover_commits(session, limit=MAX_MARKED_COVERS)
        # The journal function follows renamed and moved files and names each marker's track
        # by its inventory record (None: no record ever held the file, so it is in no album).
        for commit in commits:
            if commit.marker.get("representative") and commit.inventory_record_id is not None:
                stand_in[int(commit.inventory_record_id)] += 1
        retry_paths = [retry.path for retry in ReviewedCoverRetryRepository(session).pending()]
        ids = _record_ids_for_paths(session, retry_paths)
        for path in retry_paths:
            found = ids.get(normalize_path(Path(path)))
            if found is not None:
                waiting[found] += 1
        approved.update(int(record_id) for (record_id,) in session.execute(_APPROVED_COVERS))
        # The cover facts: every current row once (coverage and the albums' pictures), and the
        # stale rows' records (0.8.15: the files changed since their facts were read).
        pictures, read_times = all_current_pictures(session)
        stale = [int(value) for (value,) in session.execute(text(STALE_RECORDS_SQL))]
    covered = [record_id for record_id in pictures if record_id in scope]
    coverage = CoverFactsCoverage(
        tracks_with_facts=len(covered),
        tracks_in_scope=len(scope),
        last_read_at=aware_time(max(read_times[record_id] for record_id in covered))
        if covered
        else None,
        tracks_stale=sum(1 for record_id in stale if record_id in scope),
    )
    facts = RecordFacts(
        in_review=frozenset(in_review),
        not_identified=frozenset(not_identified),
        stand_in=dict(stand_in),
        waiting=dict(waiting),
        approved=frozenset(approved),
        coverage=coverage,
        read_at=datetime.now(UTC),
        seconds=time.perf_counter() - started,
        unresolved=frozenset(unresolved),
    )
    return facts, {record_id: pictures[record_id] for record_id in covered}


def album_facts_from(
    factory: sessionmaker[Session],
    index: AlbumIndex,
    records: RecordFacts,
    pictures: _Pictures | None = None,
) -> AlbumFacts:
    """The facts of ``index``'s albums, grouped from per-record facts (0.8.15). The cover facts'
    summaries come from ``pictures`` when given, else from ``summarize_album_covers``."""

    started = time.perf_counter()
    record_map = index.record_map()
    in_review: Counter[str] = Counter()
    not_identified: Counter[str] = Counter()
    unresolved: Counter[str] = Counter()
    stand_in: Counter[str] = Counter()
    waiting: Counter[str] = Counter()
    approved: set[str] = set()
    for record_id in records.in_review:
        key = record_map.get(record_id)
        if key is not None:
            in_review[key] += 1
    for record_id in records.not_identified:
        key = record_map.get(record_id)
        if key is not None:
            not_identified[key] += 1
    for record_id in records.unresolved:
        key = record_map.get(record_id)
        if key is not None:
            unresolved[key] += 1
    for record_id, count in records.stand_in.items():
        key = record_map.get(record_id)
        if key is not None:
            stand_in[key] += count
    for record_id, count in records.waiting.items():
        key = record_map.get(record_id)
        if key is not None:
            waiting[key] += count
    for record_id in records.approved:
        key = record_map.get(record_id)
        if key is not None:
            approved.add(key)
    summaries: Mapping[str, AlbumCoverSummary] = {}
    if records.coverage.tracks_with_facts > 0:
        albums = {row[_KEY]: row[_RECORDS] for row in index.albums._values}
        summaries = (
            summarize_pictures_by_album(pictures, albums)
            if pictures is not None
            else summarize_album_covers(factory, albums)
        )
    check = {
        key: CheckCover(stand_in=stand_in.get(key, 0), waiting=waiting.get(key, 0))
        for key in set(stand_in) | set(waiting)
    }
    return AlbumFacts(
        check=check,
        approved=frozenset(approved),
        summaries=summaries,
        coverage=records.coverage,
        read_at=records.read_at,
        seconds=records.seconds + time.perf_counter() - started,
        in_review=dict(in_review),
        not_identified=dict(not_identified),
        unresolved=dict(unresolved),
    )


def _read_facts(
    factory: sessionmaker[Session], index: AlbumIndex
) -> tuple[RecordFacts, AlbumFacts]:
    """The per-record facts and ``index``'s album facts from one read (0.8.37, part SC: what a
    worker process works out for :class:`AlbumReadCache`; the pictures stay in the worker)."""

    records, pictures = _read_record_facts(factory)
    return records, album_facts_from(factory, index, records, pictures)


def read_album_facts(factory: sessionmaker[Session], index: AlbumIndex) -> AlbumFacts:
    """Check cover, Approved and the cover facts of every album of ``index`` (read-only).

    The journal reads go through the existing cover-journal function (``marked_cover_commits``,
    the one ``artwork.cover_upgrades.list`` reads) and the pending cover retries; the cover facts
    only through ``cover_facts`` (only current rows; the albums' summaries once any track has
    facts). 0.8.15: the per-record facts are read once for the Library and remembered
    while nothing they read changed (:class:`AlbumReadCache`), as are the facts of an index.

    0.8.37 (part SC, U-01): that read and the albums' facts it gives are worked out in a worker
    process of the shared pool (``_read_facts``); only the per-record facts and the album facts
    come back. The facts are the same."""

    return ALBUM_CACHE.facts(factory, index)


# -- remembered reads (0.8.15) ---------------------------------------------------------

# What the reads depend on (``db/data_generations``): the inventory (tracks, saved folders, path
# history), the cover journals (cover writes and their Undo, reviewer decisions, reviewed-cover
# retries) and the cover facts. Identification and Review states live on the inventory rows.
CACHE_GENERATIONS: Final = ("inventory", "cover_journal", "cover_facts")
TEXT_INDEXES_KEPT: Final = 8
FACTS_KEPT: Final = 4
SELECTIONS_KEPT: Final = 4


def _engine_of(factory: object) -> object | None:
    keywords = getattr(factory, "kw", None)
    bind = keywords.get("bind") if isinstance(keywords, Mapping) else None
    return bind


class AlbumReadCache:
    """The album reads remembered for the process, never stale (0.8.15).

    **Keyed by the change generations** (``CACHE_GENERATIONS``, read before the data on every
    call: one read of a tiny table). Every insert, update or delete of the inventory, the saved
    folders, the path history, the cover journals, the reviewer decisions, the reviewed-cover
    retries or the cover facts moves one of them in the writer's own transaction (migration
    0084's triggers), so a remembered read is returned only while nothing it read changed; any
    change makes the next call read again. Reading the generations first means a commit during a
    read leaves newer data under older generations: the next call reads again, never the reverse.

    **One database at a time** (its engine, held weakly): another database's call forgets
    everything first. **Nothing is remembered** without the generations (a database older than
    0084), for a factory without an engine, or inside a database rehearsal (Full Auto's dry run:
    its reads see writes that are rolled back). Kept: the Library's index and up to
    ``TEXT_INDEXES_KEPT`` text searches' indexes, the per-record facts, up to ``FACTS_KEPT``
    indexes' facts and ``SELECTIONS_KEPT`` selections (the classified albums and their sort
    orders). Concurrent callers of one read wait for the first (one read, not several).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: weakref.ref[Any] | None = None
        self._generations: Generations | None = None
        self._indexes: OrderedDict[str, AlbumIndex] = OrderedDict()
        self._records: RecordFacts | None = None
        self._facts: OrderedDict[tuple[int, int], tuple[AlbumIndex, RecordFacts, AlbumFacts]] = (
            OrderedDict()
        )
        self._selections: OrderedDict[
            tuple[int, int, AlbumRules], tuple[AlbumIndex, AlbumFacts, AlbumSelection]
        ] = OrderedDict()
        self._gates: dict[tuple[object, ...], threading.Lock] = {}
        self.reads = 0
        self.hits = 0

    # -- keys ----------------------------------------------------------------------------------

    def _token(self, factory: sessionmaker[Session]) -> tuple[object, Generations] | None:
        engine = _engine_of(factory)
        if engine is None or active_rehearsal() is not None:
            return None
        generations = read_generations(factory, CACHE_GENERATIONS)
        if generations is None:
            return None
        return engine, generations

    def _align(self, token: tuple[object, Generations]) -> None:
        """Serve ``token`` (under the lock): anything remembered for another database or other
        generations is forgotten first."""

        engine, generations = token
        if self._engine is None or self._engine() is not engine:
            self._clear()
            self._engine = weakref.ref(engine)
        if self._generations != generations:
            self._clear_values()
            self._generations = generations

    def _current(self, token: tuple[object, Generations]) -> bool:
        engine, generations = token
        return (
            self._engine is not None
            and self._engine() is engine
            and self._generations == generations
        )

    def _gate(self, key: tuple[object, ...]) -> threading.Lock:
        with self._lock:
            return self._gates.setdefault(key, threading.Lock())

    def _release_gate(self, key: tuple[object, ...], gate: threading.Lock) -> None:
        with self._lock:
            if self._gates.get(key) is gate:
                del self._gates[key]

    # -- the reads -----------------------------------------------------------------------------

    def index(
        self, factory: sessionmaker[Session], text_key: str, read: Callable[[], AlbumIndex]
    ) -> AlbumIndex:
        token = self._token(factory)
        if token is None:
            return read()
        with self._lock:
            self._align(token)
            found = self._indexes.get(text_key)
            if found is not None:
                self._indexes.move_to_end(text_key)
                self.hits += 1
                return found
        key: tuple[object, ...] = ("index", token[1], text_key)
        gate = self._gate(key)
        try:
            with gate:
                with self._lock:
                    if self._current(token) and (found := self._indexes.get(text_key)):
                        self.hits += 1
                        return found
                index = read()
                with self._lock:
                    self.reads += 1
                    if self._current(token):
                        self._indexes[text_key] = index
                        self._indexes.move_to_end(text_key)
                        while len(self._indexes) > TEXT_INDEXES_KEPT + 1:
                            oldest = next(kept for kept in self._indexes if kept != "")
                            del self._indexes[oldest]
                return index
        finally:
            self._release_gate(key, gate)

    def _records_for(
        self, factory: sessionmaker[Session], token: tuple[object, Generations]
    ) -> tuple[RecordFacts, _Pictures | None]:
        """The remembered per-record facts, or read them (one reader at a time); the pictures
        only when this call read them."""

        with self._lock:
            if self._current(token) and self._records is not None:
                return self._records, None
        key: tuple[object, ...] = ("records", token[1])
        gate = self._gate(key)
        try:
            with gate:
                with self._lock:
                    if self._current(token) and self._records is not None:
                        return self._records, None
                records, pictures = _read_record_facts(factory)
                with self._lock:
                    self.reads += 1
                    if self._current(token):
                        self._records = records
                return records, pictures
        finally:
            self._release_gate(key, gate)

    def facts(self, factory: sessionmaker[Session], index: AlbumIndex) -> AlbumFacts:
        token = self._token(factory)
        if token is None:
            return _read_facts_in_worker(factory, index)[1]
        with self._lock:
            self._align(token)
            kept = self._records
            if kept is not None:
                found = self._facts.get((id(index), id(kept)))
                if found is not None and found[0] is index:
                    self._facts.move_to_end((id(index), id(kept)))
                    self.hits += 1
                    return found[2]
        records, facts = self._records_and_facts(factory, token, index)
        with self._lock:
            if self._current(token) and self._records is records:
                self._facts[(id(index), id(records))] = (index, records, facts)
                while len(self._facts) > FACTS_KEPT:
                    self._facts.popitem(last=False)
        return facts

    def _records_and_facts(
        self, factory: sessionmaker[Session], token: tuple[object, Generations], index: AlbumIndex
    ) -> tuple[RecordFacts, AlbumFacts]:
        """``index``'s facts from the remembered per-record facts, or from one read of them (one
        reader at a time; 0.8.37, part SC: the read in a worker process, ``_read_facts``)."""

        with self._lock:
            kept = self._records if self._current(token) else None
        if kept is not None:
            return kept, album_facts_from(factory, index, kept, None)
        key: tuple[object, ...] = ("records", token[1])
        gate = self._gate(key)
        try:
            with gate:
                with self._lock:
                    kept = self._records if self._current(token) else None
                if kept is not None:
                    return kept, album_facts_from(factory, index, kept, None)
                records, facts = _read_facts_in_worker(factory, index)
                with self._lock:
                    self.reads += 1
                    if self._current(token):
                        self._records = records
                return records, facts
        finally:
            self._release_gate(key, gate)

    def record_facts(self, factory: sessionmaker[Session]) -> RecordFacts:
        """0.8.17: the per-record facts (stand-ins, waiting covers, Review states),
        remembered like the rest (read when nothing is remembered)."""

        token = self._token(factory)
        if token is None:
            return _read_record_facts(factory)[0]
        with self._lock:
            self._align(token)
        records, _pictures = self._records_for(factory, token)
        return records

    def selection(self, index: AlbumIndex, facts: AlbumFacts, rules: AlbumRules) -> AlbumSelection:
        """The selection of a remembered index and facts under ``rules`` (built once and kept
        with them: its sort orders are computed once)."""

        key = (id(index), id(facts), rules)
        with self._lock:
            found = self._selections.get(key)
            if found is not None and found[0] is index and found[1] is facts:
                self._selections.move_to_end(key)
                return found[2]
            remembered = any(index is kept for kept in self._indexes.values()) and any(
                facts is kept[2] for kept in self._facts.values()
            )
        selection = AlbumSelection(index, facts, rules)
        if remembered:
            with self._lock:
                self._selections[key] = (index, facts, selection)
                while len(self._selections) > SELECTIONS_KEPT:
                    self._selections.popitem(last=False)
        return selection

    # -- forgetting ----------------------------------------------------------------------------

    def _clear_values(self) -> None:
        self._indexes.clear()
        self._records = None
        self._facts.clear()
        self._selections.clear()

    def _clear(self) -> None:
        self._clear_values()
        self._engine = None
        self._generations = None

    def clear(self) -> None:
        with self._lock:
            self._clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._indexes) + len(self._facts) + int(self._records is not None)


# The process's remembered album reads (the Albums view, Home's albums line, library.albums.list).
ALBUM_CACHE: Final = AlbumReadCache()


def clear_album_caches() -> None:
    """Forget every remembered album read (tests, measurements)."""

    ALBUM_CACHE.clear()


@dataclass(frozen=True, slots=True)
class AlbumTrack:
    """One track of an album, read by record id when an action or the details need it."""

    record_id: int
    path: str
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    date: str | None
    artwork_count: int
    review_state: str
    size_bytes: int
    modified_time_ns: int


def album_tracks(factory: sessionmaker[Session], record_ids: Sequence[int]) -> list[AlbumTrack]:
    """The tracks of these record ids, in the order given (primary-key reads in batches)."""

    record = InventoryRecordModel
    found: dict[int, AlbumTrack] = {}
    wanted = list(dict.fromkeys(int(value) for value in record_ids))
    with factory() as session:
        for start in range(0, len(wanted), _CHUNK):
            chunk = wanted[start : start + _CHUNK]
            for row in session.execute(
                select(
                    record.id,
                    record.path,
                    record.title,
                    record.artist,
                    record.album,
                    record.album_artist,
                    record.date,
                    record.artwork_count,
                    record.review_state,
                    record.size_bytes,
                    record.modified_time_ns,
                ).where(record.id.in_(chunk))
            ):
                found[int(row[0])] = AlbumTrack(
                    record_id=int(row[0]),
                    path=str(row[1]),
                    title=row[2],
                    artist=row[3],
                    album=row[4],
                    album_artist=row[5],
                    date=row[6],
                    artwork_count=int(row[7] or 0),
                    review_state=str(row[8]),
                    size_bytes=int(row[9] or 0),
                    modified_time_ns=int(row[10] or 0),
                )
    return [found[value] for value in wanted if value in found]


# -- in memory: filters, counts and sorts ---------------------------------------------------


_STATE_FIELDS = tuple(field.name for field in fields(AlbumStates))
_STATE_IN_REVIEW = _STATE_FIELDS.index("in_review")
_STATE_BADGES = tuple(_STATE_FIELDS.index(key) for key in BADGE_ORDER)
_ATTENTION_FLAGS: Final = ("no_cover", "some_missing", "check_cover", "mixed_covers", "small_cover")
_STATE_ATTENTION = tuple(_STATE_FIELDS.index(key) for key in _ATTENTION_FLAGS)
_STATE_POSITIONS = {name: pos for pos, name in enumerate(_STATE_FIELDS)}
_STATE_NOT_IDENTIFIED = _STATE_POSITIONS["not_identified"]
_COUNT_FIELDS = tuple(zip(_ATTENTION_FLAGS, _STATE_ATTENTION, strict=True))


def _needs_attention(state: _RecordValues) -> bool:
    no_cover, some_missing, check_cover, mixed_covers, small_cover = _STATE_ATTENTION
    return bool(
        state[no_cover]
        or state[some_missing]
        or state[check_cover]
        or state[mixed_covers]
        or state[small_cover]
    )


def _sort_value(row: _RecordValues, states: dict[str, _RecordValues], sort: str) -> Any:
    """The primary sort value, or None (always last, whichever the direction)."""

    if sort == "album":
        return row[_TITLE].casefold()
    if sort == "year":
        return row[_YEAR]
    if sort == "tracks":
        return row[_TRACKS]
    if sort == "genre":
        return row[_GENRE].casefold() if row[_GENRE] else None
    if sort == "cover_state":
        state = states[row[_KEY]]
        return next((rank for rank, pos in enumerate(_STATE_BADGES) if state[pos]), None)
    if sort == "missing_covers":
        return row[_TRACKS] - row[_WITH_COVER]
    if sort == "recently_added":
        return row[_ADDED] or None
    if sort == "in_review":
        return states[row[_KEY]][_STATE_IN_REVIEW]
    return row[_OWNER].casefold()


class AlbumSelection:
    """Classify the album index once and share its stored values across views."""

    def __init__(
        self,
        index: AlbumIndex,
        facts: AlbumFacts,
        rules: AlbumRules,
        applied: frozenset[str] | set[str] = frozenset(),
    ) -> None:
        self.index = index
        self.facts = facts
        self.rules = rules
        self.applied = frozenset(applied)
        self.states = _RecordsByKey(
            {
                row[_KEY]: _classify_album(
                    row[_KEY],
                    row[_TITLE],
                    row[_OWNER],
                    row[_TRACKS],
                    row[_WITH_COVER],
                    row[_LIVE_GENRE_TRACKS],
                    facts,
                    rules,
                    applied,
                )
                for row in index.albums._values
            },
            AlbumStates,
        )
        self._orders: dict[tuple[str, bool], AlbumRows] = {}
        self._positions: dict[tuple[str, bool], dict[str, int]] = {}
        self._matching: dict[str, AlbumRows] = {}
        self._search: dict[str, str] = {}
        self._selected: dict[tuple[str, str, bool, str, str], AlbumRows] = {}
        self._counts: dict[tuple[str, str], dict[str, int]] = {}
        self._one_track: dict[str, int] = {}

    def _ordered(self, sort: str, descending: bool) -> AlbumRows:
        cached = self._orders.get((sort, descending))
        if cached is not None:
            return cached
        if sort == "album_artist" and not descending:
            ordered = self.index.albums
        else:
            # Stable key order breaks ties in both directions. Missing values always go last.
            valued: list[tuple[Any, _RecordValues]] = []
            missing: list[_RecordValues] = []
            states = self.states.values_by_key
            for row in self.index.albums._values:
                value = _sort_value(row, states, sort)
                if value is None:
                    missing.append(row)
                else:
                    valued.append((value, row))
            valued.sort(key=itemgetter(0), reverse=descending)
            ordered = AlbumRows(tuple(row for _value, row in valued) + tuple(missing))
        self._orders[(sort, descending)] = ordered
        return ordered

    def order(self, sort: str, descending: bool) -> list[AlbumEntry]:
        return list(self._ordered(sort, descending))

    def _search_for(self, key: str, title: str, owner: str) -> str:
        value = self._search.get(key)
        if value is None:
            value = self._search[key] = f"{title}\n{owner}".casefold()
        return value

    def search_text(self, entry: AlbumEntry) -> str:
        return self._search_for(entry.key, entry.title, entry.owner)

    def prepare(self) -> None:
        """Compute sort positions and search text off the GUI thread."""

        for row in self.index.albums._values:
            self._search_for(row[_KEY], row[_TITLE], row[_OWNER])
        for sort in SORTS:
            for descending in (False, True):
                self._positions_of(sort, descending)

    def _positions_of(self, sort: str, descending: bool) -> dict[str, int]:
        positions = self._positions.get((sort, descending))
        if positions is None:
            positions = self._positions[(sort, descending)] = {
                key: place for place, key in enumerate(self._ordered(sort, descending).keys())
            }
        return positions

    _MATCHING_KEPT = 48

    def _matching_rows(self, needle: str) -> AlbumRows:
        if not needle:
            return self.index.albums
        kept = self._matching.get(needle)
        if kept is not None:
            return kept
        # A longer search can only keep albums that matched a shorter contained search.
        candidates = self.index.albums
        for earlier, albums in self._matching.items():
            if earlier in needle and len(albums) < len(candidates):
                candidates = albums
        found = AlbumRows(
            tuple(
                row
                for row in candidates._values
                if needle in self._search_for(row[_KEY], row[_TITLE], row[_OWNER])
            )
        )
        if len(self._matching) >= self._MATCHING_KEPT:
            self._matching.pop(next(iter(self._matching)))
        self._matching[needle] = found
        return found

    def matching(self, needle: str) -> list[AlbumEntry]:
        return list(self._matching_rows(needle))

    def select(
        self,
        *,
        album_filter: str = "all",
        sort: str = "album_artist",
        descending: bool = False,
        text_filter: str = "",
        one_track: str = "show",
    ) -> list[AlbumEntry]:
        return list(
            self.select_rows(
                album_filter=album_filter,
                sort=sort,
                descending=descending,
                text_filter=text_filter,
                one_track=one_track,
            )
        )

    def select_rows(
        self,
        *,
        album_filter: str = "all",
        sort: str = "album_artist",
        descending: bool = False,
        text_filter: str = "",
        one_track: str = "show",
    ) -> AlbumRows:
        """The filtered row order. Consumers materialize only the records they read."""

        needle = " ".join(text_filter.split()).casefold()
        if not needle and album_filter == "all" and one_track == "show":
            # The ordering already holds exactly this selection, including its tie breaks.
            return self._ordered(sort, descending)
        key = (album_filter, sort, descending, needle, one_track)
        kept = self._selected.get(key)
        if kept is not None:
            return kept
        candidates: Sequence[_RecordValues]
        if needle and len(matches := self._matching_rows(needle)) < len(self.index.albums):
            positions = self._positions_of(sort, descending)
            candidates = sorted(matches._values, key=lambda row: positions[row[_KEY]])
        else:
            candidates = self._ordered(sort, descending)._values
        chosen = []
        states = self.states.values_by_key
        for row in candidates:
            if one_track == "hide" and row[_TRACKS] == 1:
                continue
            if one_track == "singles" and row[_TRACKS] != 1:
                continue
            if album_filter != "all" and not self._matches(row[_KEY], states, album_filter):
                continue
            chosen.append(row)
        result = self._selected[key] = AlbumRows(tuple(chosen))
        return result

    def _matches(self, key: str, states: dict[str, _RecordValues], album_filter: str) -> bool:
        state = states[key]
        if album_filter == "needs_attention":
            return _needs_attention(state)
        if (position := _STATE_POSITIONS.get(album_filter)) is not None:
            return bool(state[position])
        return matches_filter(self.states[key], album_filter)

    def counts(self, *, text_filter: str = "", one_track: str = "show") -> dict[str, int]:
        """How many albums each filter keeps with the text and one-track choice."""

        needle = " ".join(text_filter.split()).casefold()
        kept = self._counts.get((needle, one_track))
        if kept is not None:
            return dict(kept)
        counts: dict[str, int] = dict.fromkeys(FILTERS, 0)
        states = self.states.values_by_key
        for row in self._matching_rows(needle)._values:
            if one_track == "hide" and row[_TRACKS] == 1:
                continue
            if one_track == "singles" and row[_TRACKS] != 1:
                continue
            state = states[row[_KEY]]
            counts["all"] += 1
            counts["not_identified"] += state[_STATE_NOT_IDENTIFIED]
            attention = False
            for name, position in _COUNT_FIELDS:
                if state[position]:
                    counts[name] += 1
                    attention = True
            if attention:
                counts["needs_attention"] += 1
        self._counts[(needle, one_track)] = counts
        return dict(counts)

    def one_track_count(self, *, text_filter: str = "") -> int:
        needle = " ".join(text_filter.split()).casefold()
        kept = self._one_track.get(needle)
        if kept is None:
            kept = self._one_track[needle] = sum(
                1 for row in self._matching_rows(needle)._values if row[_TRACKS] == 1
            )
        return kept


def album_document(
    entry: AlbumEntry, states: AlbumStates, rules: AlbumRules, facts: AlbumFacts
) -> dict[str, Any]:
    """One album as ``library.albums.list`` reports it (no picture sizes: those are the cover
    facts' own operations)."""

    years = [entry.year_min, entry.year_max] if entry.year_min is not None else []
    if len(years) == 2 and years[0] == years[1]:
        years = years[:1]
    check = facts.check.get(entry.key, CheckCover())
    tagged = entry.tagged_completeness
    return {
        "key": entry.key,
        "album": entry.title,
        "album_artist": entry.owner or None,
        "tracks": entry.tracks,
        "tracks_with_cover": entry.with_cover,
        "tracks_without_cover": entry.tracks_without_cover,
        "discs": entry.discs,
        "years": years,
        "genre": entry.genre,
        "formats": list(entry.formats),
        "added_at": entry.added_at or None,
        "tracks_in_review": states.in_review,
        "tagged_completeness": {"present": tagged[0], "expected": tagged[1]} if tagged else None,
        "one_track_title": entry.first_title if entry.tracks == 1 else None,
        "cover_state": states.badge,
        "cover_states": [key for key in BADGE_ORDER if getattr(states, key)],
        "needs_attention": states.needs_attention,
        "check_cover": {"stand_in_tracks": check.stand_in, "waiting_tracks": check.waiting},
        "live_show": states.live_show,
        "not_identified_tracks": states.not_identified_tracks,
        "why": why_flagged(entry, states, rules, facts),
    }


__all__ = [
    "ALBUM_CACHE",
    "BADGE_ORDER",
    "CACHE_GENERATIONS",
    "DEFAULT_SMALL_COVER_MIN_PIXELS",
    "EMPTY_FACTS",
    "EMPTY_INDEX",
    "FACT_FILTERS",
    "FILTERS",
    "FILTER_LABELS",
    "LIVE_GENRE",
    "LIVE_SHOW_DETECTIONS",
    "ONE_TRACK_CHOICES",
    "SORTS",
    "SORT_LABELS",
    "AlbumEntry",
    "AlbumFacts",
    "AlbumFilter",
    "AlbumGrouper",
    "AlbumIndex",
    "AlbumReadCache",
    "AlbumRows",
    "AlbumRules",
    "AlbumSelection",
    "AlbumSort",
    "AlbumStates",
    "AlbumTrack",
    "CheckCover",
    "LiveShowDetection",
    "OneTrackAlbums",
    "RecordFacts",
    "album_document",
    "album_facts_from",
    "album_states",
    "album_tracks",
    "clear_album_caches",
    "group_rows",
    "is_compilation_album",
    "is_live_show",
    "library_scope",
    "looks_like_live_show_title",
    "matches_filter",
    "read_album_facts",
    "read_album_index",
    "why_flagged",
]
