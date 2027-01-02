"""A byte-identical copy follows the reviewed values written to its twin (0.7.36).

The library holds thousands of exact duplicates: the same file (whole-file SHA-256) in several
folders. When BeatNeat wrote the reviewed metadata of one of them (its "twin"), researching a
copy again gave other or no answers (in one review about one in seven such copies proposed
something else than what was reviewed and written to the twin, and some got no candidate at
all). Research now proposes, for such a copy, exactly the values written to the twin, as one
candidate of provider ``written-twin`` whose evidence names the twin.

The twin is found from BeatNeat's own transaction history, never by guessing:

* the copy's current bytes (size and whole-file SHA-256, hashed only when some committed write
  started from a file of exactly that size) are the bytes a committed write of another inventory
  file started from: a metadata write, an artwork write or a truncated-final-frame repair that
  preceded its metadata write;
* from there the twin's own lineage is followed through its later committed writes (each must
  start from the bytes the previous one left, and belong to the same inventory record); writes
  that were undone, or that left the bytes unchanged, are not part of it. The values carried are
  those of the last metadata write in that lineage: the latest write still in effect on the twin;
* that write executed an approved Review decision (manual or Full Auto) and visibly changed at
  least one managed tag of the original bytes: a twin whose write kept every value ("Keep Current"
  with only a rename) carries nothing, and "Verified correct as is" or other keep decisions never
  write;
* several twins: the one whose carried write is the most recent.

The copy's own decisions are protected where decisions are made: research is never started for a
copy whose latest decision is manual or a keep (``decision_blocks_written_twin``), and Full Auto
never approves a carried proposal over them.

Full Auto follows a twin it approved itself only when today's checks accept the written values
for the copy: no value is a barcode, a placeholder or a file name (0.7.37,
``written_value_doubts``), the values keep the version the copy's own tags, file name or
research show (0.7.39, ``written_version_changes``), and a date the write kept from the file is
not later than the written album's first release (0.7.39). A reviewer's twin is followed as it
stands.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from beatneat.application.media_fields_set import only_labels
from beatneat.application.metadata_comparison import (
    metadata_values_differ,
    metadata_write_differs,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
)
from beatneat.application.proposal_quality import (
    DoubtfulValueField,
    doubtful_written_value,
    explicit_filename_identity,
    qualifier_version_words,
    source_version_words,
)
from beatneat.application.release_policy import (
    ALBUM_PART_MARKER,
    ALBUM_PREDATES_SINGLE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    HITS_COLLECTION_MARKER,
    HITS_COMPILATION_LEAD_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    LATER_REMAKE_MARKER,
    LIVE_SOURCE_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
    REMIX_SOURCE_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    VA_ORIGINAL_MARKER,
    looks_like_compilation_title,
    looks_like_live_album_title,
    looks_like_remix_album_title,
    looks_like_soundtrack_title,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.written_twin_repository import (
    ByteEvent,
    CandidateFacts,
    DecisionFacts,
    WrittenTwinRepository,
)
from beatneat.domain.artist_credit import primary_artist_credit
from beatneat.domain.curation_rules_0791 import is_classical_excerpt
from beatneat.domain.curation_rules_0792 import is_hits_compilation_title
from beatneat.domain.identification import (
    WRITTEN_TWIN_COVER_EVIDENCE_KIND,
    WRITTEN_TWIN_EVIDENCE_KIND,
    WRITTEN_TWIN_PROVIDER,
    CandidateProposal,
    CandidateRecord,
    EvidenceItem,
)
from beatneat.providers.artwork_policy import (
    REVIEWER_FILE_PROVIDER,
    provider_artwork_url_permitted,
)

# The resolver a carried run records, and the marker its proposal's summary carries.
WRITTEN_TWIN_RESOLVER_VERSION = "written-twin-v1"
WRITTEN_TWIN_MARKER = "written-twin v1"
WRITTEN_TWIN_EVIDENCE_SOURCE = "BeatNeat transaction history"

# A twin's lineage is short (a repair, a cover, a write and perhaps a rewrite); the bound only
# stops a corrupted history from looping.
_MAX_LINEAGE_STEPS = 64
_SHA256 = re.compile(r"[0-9a-f]{64}")
_UNATTENDED_COVER_REFUSED = frozenset({"local", "plex"})
_TEXT_FIELDS = ("title", "artist", "album", "album_artist", "date", "genre")
_OPTIONAL_TEXT_FIELDS = ("composer", "producer", "publisher")
_POSITION_FIELDS = ("track_number", "track_total", "disc_number", "disc_total")


class _InventoryLike(Protocol):
    @property
    def id(self) -> int: ...

    @property
    def path(self) -> Path: ...

    @property
    def size_bytes(self) -> int: ...

    @property
    def modified_time_ns(self) -> int: ...


@dataclass(frozen=True, slots=True)
class WrittenTwinValues:
    """The managed values one committed metadata write put on the twin."""

    title: str
    artist: str
    album: str | None
    album_artist: str | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None

    @classmethod
    def from_managed(cls, managed: Mapping[str, Any]) -> WrittenTwinValues | None:
        title = _text(managed.get("title"))
        artist = _text(managed.get("artist"))
        if title is None or artist is None:
            return None
        return cls(
            title=title,
            artist=artist,
            album=_text(managed.get("album")),
            album_artist=_text(managed.get("album_artist")),
            date=_text(managed.get("date")),
            genre=_text(managed.get("genre")),
            composer=_text(managed.get("composer")),
            producer=_text(managed.get("producer")),
            publisher=_text(managed.get("publisher")),
            track_number=_position(managed.get("track_number")),
            track_total=_position(managed.get("track_total")),
            disc_number=_position(managed.get("disc_number")),
            disc_total=_position(managed.get("disc_total")),
        )

    def document(self) -> dict[str, object]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
            "genre": self.genre,
            "composer": self.composer,
            "producer": self.producer,
            "publisher": self.publisher,
            "track_number": self.track_number,
            "track_total": self.track_total,
            "disc_number": self.disc_number,
            "disc_total": self.disc_total,
        }

    def changes(self, current: object) -> bool:
        """Whether writing these values changes a managed tag of ``current`` visibly.

        The tool's own notion of a change (``metadata_write_differs``: case and spacing alone are
        no change, a look-alike written with its real character is): a twin whose write changed
        nothing the Review row would show was a kept-current write. Composer, producer and
        publisher are written only when set (``None`` keeps the frame); positions compare exactly.
        """

        if any(
            metadata_write_differs(getattr(current, name, None), getattr(self, name))
            for name in _TEXT_FIELDS
        ):
            return True
        if any(
            getattr(self, name) is not None
            and metadata_write_differs(getattr(current, name, None), getattr(self, name))
            for name in _OPTIONAL_TEXT_FIELDS
        ):
            return True
        return any(
            _position(getattr(current, name, None)) != getattr(self, name)
            for name in _POSITION_FIELDS
        )


@dataclass(frozen=True, slots=True)
class WrittenTwinCover:
    """The cover embedded in the twin, as a reviewed Full Auto artwork choice."""

    provider_key: str
    provider_name: str
    image_id: int
    image_url: str
    sha256: str

    def choice(self) -> dict[str, Any]:
        """The ``artwork_choices`` entry Full Auto uses for the copy."""

        return {
            "provider_key": self.provider_key,
            "image_id": self.image_id,
            "image_url": self.image_url,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class WrittenTwin:
    """Another file's committed write that started from the copy's exact bytes."""

    path: str
    inventory_record_id: int
    operation_id: str
    written_at: datetime
    decision_id: str
    decision_origin: str
    source_sha256: str
    values: WrittenTwinValues
    # The research stamp of the run the twin's approved candidate came from (its original-album,
    # featured-artist and join-style policies), when known.
    research_policy: str | None
    release: CandidateFacts | None
    # Whether a write in the twin's lineage replaced its front cover; ``cover`` is that cover
    # when Full Auto may embed it, else ``cover_note`` says why it is not carried.
    cover_replaced: bool
    cover: WrittenTwinCover | None
    cover_note: str | None

    @property
    def origin_phrase(self) -> str:
        return "approved in Review" if self.decision_origin == "manual" else "approved by Full Auto"

    @property
    def summary(self) -> str:
        return (
            f'Byte-identical to "{self.path}", whose reviewed metadata was written on '
            f"{self.written_at.date().isoformat()} ({self.origin_phrase}); this proposal is the "
            f"values written to it. {WRITTEN_TWIN_MARKER}."
        )

    def research_policy_matches(
        self,
        *,
        original_album_policy: str,
        featured_artist_policy: str,
        featured_artist_join_style: str,
        album_choice_stamp: str | None = None,
    ) -> bool:
        return research_policy_matches(
            self.research_policy,
            original_album_policy=original_album_policy,
            featured_artist_policy=featured_artist_policy,
            featured_artist_join_style=featured_artist_join_style,
            album_choice_stamp=album_choice_stamp,
        )

    def document(self) -> dict[str, object]:
        """JSON-ready description for Full Auto items, ``library.written_twin.get`` and logs."""

        return {
            "path": self.path,
            "inventory_record_id": self.inventory_record_id,
            "operation_id": self.operation_id,
            "written_at": self.written_at.isoformat(),
            "decision_id": self.decision_id,
            "decision_origin": self.decision_origin,
            "source_sha256": self.source_sha256,
            "values": self.values.document(),
            "research_policy": self.research_policy,
            "cover_replaced": self.cover_replaced,
            "cover": None
            if self.cover is None
            else {**self.cover.choice(), "provider_name": self.cover.provider_name},
            "cover_note": self.cover_note,
            "summary": self.summary,
        }


@dataclass(frozen=True, slots=True)
class WrittenTwinCarry:
    """A research run recorded with the written twin's values as its only proposal."""

    run_id: str
    summary: str
    twin: WrittenTwin


# --- whole-file SHA-256 of the copy -----------------------------------------------------------

_SOURCE_SHA256_LIMIT = 8192
_source_sha256_cache: OrderedDict[tuple[str, int, int], str] = OrderedDict()
_source_sha256_lock = threading.Lock()


def remember_source_sha256(
    path: Path, *, size_bytes: int, modified_time_ns: int, sha256: str
) -> None:
    """Keep a whole-file SHA-256 another step already computed for this exact snapshot.

    Full Auto's preview hashes every source; the twin lookup then reads it instead of hashing
    the file again. The key is the path, size and modification time, so a changed file is hashed
    again.
    """

    if _SHA256.fullmatch(sha256) is None:
        return
    key = (normalize_path(path), int(size_bytes), int(modified_time_ns))
    with _source_sha256_lock:
        _source_sha256_cache[key] = sha256
        _source_sha256_cache.move_to_end(key)
        while len(_source_sha256_cache) > _SOURCE_SHA256_LIMIT:
            _source_sha256_cache.popitem(last=False)


def remembered_source_sha256(path: Path, *, size_bytes: int, modified_time_ns: int) -> str | None:
    """0.7.94 (part A, F4): the SHA-256 a step remembered for exactly this snapshot (path, size,
    modification time), without reading the file; ``None`` when none is remembered."""

    key = (normalize_path(path), int(size_bytes), int(modified_time_ns))
    with _source_sha256_lock:
        return _source_sha256_cache.get(key)


def source_sha256(path: Path, *, size_bytes: int, modified_time_ns: int) -> str | None:
    """The file's whole-file SHA-256 while it is exactly the scanned snapshot, else ``None``."""

    key = (normalize_path(path), int(size_bytes), int(modified_time_ns))
    with _source_sha256_lock:
        cached = _source_sha256_cache.get(key)
    if cached is not None:
        return cached
    try:
        identity = capture_source_identity(path)
    except (MetadataMutationError, OSError, ValueError):
        return None
    if identity.size_bytes != size_bytes or identity.modified_time_ns != modified_time_ns:
        # The file changed since it was scanned: the next scan binds the new bytes.
        return None
    remember_source_sha256(
        path,
        size_bytes=identity.size_bytes,
        modified_time_ns=identity.modified_time_ns,
        sha256=identity.sha256_hex,
    )
    return identity.sha256_hex


# --- the lookup -------------------------------------------------------------------------------


def find_written_twin(
    session_factory: SessionFactory,
    record: _InventoryLike,
    *,
    sha256: str | None = None,
) -> WrittenTwin | None:
    """The qualifying written twin of one inventory file, or ``None`` (see the module docs).

    The file is hashed only when a committed write started from a file of exactly its size.
    """

    size = int(record.size_bytes)
    with session_factory() as session:
        if not WrittenTwinRepository(session).has_events_from_size(size):
            return None
    digest = sha256 or source_sha256(
        Path(record.path), size_bytes=size, modified_time_ns=int(record.modified_time_ns)
    )
    if digest is None:
        return None
    with session_factory() as session:
        return written_twin_in_history(WrittenTwinRepository(session), record, (size, digest))


class TwinHistory(Protocol):
    """The read-only history queries the twin lookup needs (``WrittenTwinRepository``)."""

    def events_from(self, size_bytes: int, sha256: str) -> tuple[ByteEvent, ...]: ...

    def decisions(self, decision_ids: Iterable[str]) -> dict[str, DecisionFacts]: ...

    def candidate(self, candidate_id: str) -> CandidateFacts | None: ...

    def inventory_path(self, inventory_record_id: int) -> str | None: ...


def written_twin_in_history(
    history: TwinHistory, copy: _InventoryLike, start: tuple[int, str]
) -> WrittenTwin | None:
    """The most recently written qualifying twin of a file whose bytes are ``start``."""

    lookups: dict[tuple[int, str], tuple[ByteEvent, ...]] = {}

    def events_from(key: tuple[int, str]) -> tuple[ByteEvent, ...]:
        if key not in lookups:
            lookups[key] = history.events_from(*key)
        return lookups[key]

    twin_records = sorted(
        {
            event.inventory_record_id
            for event in events_from(start)
            if event.inventory_record_id is not None and event.inventory_record_id != copy.id
        }
    )
    twins = [
        twin
        for twin_record in twin_records
        if (twin := _twin_of_record(history, events_from, copy, twin_record, start)) is not None
    ]
    best = max(twins, key=lambda twin: (twin.written_at, twin.operation_id), default=None)
    if best is None or best.release is None or _researched(best.release):
        return best
    # 0.7.39: a twin that itself followed a twin carries no research of its album (its
    # candidate is the carried values); another twin of these bytes that wrote the same album
    # from research supplies it, so the date check sees the album's first release.
    researched = next(
        (
            twin.release
            for twin in sorted(
                twins, key=lambda twin: (twin.written_at, twin.operation_id), reverse=True
            )
            if twin is not best
            and _researched(twin.release)
            and not metadata_values_differ(twin.values.album, best.values.album)
        ),
        None,
    )
    return best if researched is None else replace(best, release=researched)


def _researched(release: CandidateFacts | None) -> bool:
    return release is not None and release.provider != WRITTEN_TWIN_PROVIDER


def _twin_of_record(
    history: TwinHistory,
    events_from: Callable[[tuple[int, str]], tuple[ByteEvent, ...]],
    copy: _InventoryLike,
    twin_record: int,
    start: tuple[int, str],
) -> WrittenTwin | None:
    # 0.7.92 (a twin's file had been removed): a twin whose
    # file is gone (status unavailable, missing or error) is no evidence.
    available = getattr(history, "inventory_available", None)
    if callable(available) and not available(twin_record):
        return None
    lineage: list[ByteEvent] = []
    state = start
    visited = {state}
    for _step in range(_MAX_LINEAGE_STEPS):
        successors = [
            event for event in events_from(state) if event.inventory_record_id == twin_record
        ]
        if not successors:
            break
        event = successors[-1]  # the latest committed, not undone write from these bytes
        lineage.append(event)
        state = event.after.key
        if state in visited:
            break
        visited.add(state)
    writes = [event for event in lineage if event.kind == "metadata"]
    if not writes:
        return None
    write = writes[-1]
    if (
        write.decision_id is None
        or write.managed_values is None
        # Part of the tags only: the journal does not hold the album and the rest.
        or only_labels(write.managed_values)
    ):
        return None
    decision = history.decisions((write.decision_id,)).get(write.decision_id)
    if (
        decision is None
        or decision.decision != "approved"
        or decision.inventory_record_id != twin_record
    ):
        return None
    values = WrittenTwinValues.from_managed(write.managed_values)
    if values is None or not values.changes(copy):
        # Nothing the twin's write changed: a kept-current write (a rename at most).
        return None
    candidate = history.candidate(decision.candidate_id)
    covers = [event for event in lineage if event.cover is not None]
    cover, cover_note = _carried_cover(covers[-1].cover if covers else None)
    path = history.inventory_path(twin_record) or lineage[-1].after.path or write.after.path
    return WrittenTwin(
        path=path,
        inventory_record_id=twin_record,
        operation_id=write.operation_id,
        written_at=write.occurred_at,
        decision_id=decision.id,
        decision_origin=decision.origin,
        source_sha256=start[1],
        values=values,
        research_policy=None if candidate is None else candidate.scoring_policy_version,
        # The researched release identity is kept only when its album is the one written: an
        # approval that kept the file's album (an identity-only route) wrote another release.
        release=(
            candidate
            if candidate is not None
            and candidate.album is not None
            and _text(candidate.album) == values.album
            else None
        ),
        cover_replaced=bool(covers),
        cover=cover,
        cover_note=cover_note,
    )


def _carried_cover(
    provenance: Mapping[str, Any] | None,
) -> tuple[WrittenTwinCover | None, str | None]:
    if provenance is None:
        return None, "The twin's front cover was not replaced; this file keeps its own cover."
    provider_key = str(provenance.get("provider_key") or "").strip()
    provider_name = str(provenance.get("provider_name") or provider_key or "unknown").strip()
    url = provenance.get("final_url") or provenance.get("expected_url")
    sha256 = str(provenance.get("payload_sha256") or "").lower()
    image_id = str(provenance.get("candidate_id") or "")
    if provider_key.casefold() in _UNATTENDED_COVER_REFUSED:
        return None, (
            f"The twin's front cover came from {provider_name} (a folder, sibling or Plex "
            "cover), which Full Auto never embeds unattended; embed it from Review if wanted."
        )
    if provider_key.casefold() == REVIEWER_FILE_PROVIDER:
        # 0.7.52: an image file a reviewer chose for the twin is that reviewer's choice for
        # that file; the copy names it explicitly (artwork_choices image_path) if wanted.
        named = url if isinstance(url, str) else "an image file"
        return None, (
            f"The twin's front cover is a reviewer-chosen image file ({named}); Full Auto does "
            "not carry a local image file to a copy unattended. Choose it for this file with "
            'artwork_choices {"image_path": ...} or embed it from Review.'
        )
    if (
        not provider_key
        or not isinstance(url, str)
        or not url.startswith("https://")
        or not provider_artwork_url_permitted(provider_key, url)
        or _SHA256.fullmatch(sha256) is None
        or not image_id.isdigit()
    ):
        return None, (
            f"The twin's front cover ({provider_name}) has no recorded image address and "
            "checksum Full Auto could verify, so it is not carried; embed a cover from Review."
        )
    return (
        WrittenTwinCover(
            provider_key=provider_key,
            provider_name=provider_name,
            image_id=int(image_id),
            image_url=url,
            sha256=sha256,
        ),
        None,
    )


# --- the proposal -----------------------------------------------------------------------------


def written_twin_proposal(twin: WrittenTwin, *, retrieved_at: datetime) -> CandidateProposal:
    """The single proposal of a carried run: exactly the values written to the twin."""

    values = twin.values
    release = twin.release
    written = (
        f'Byte-identical to "{twin.path}" (whole-file SHA-256 {twin.source_sha256[:16]}...), '
        f"whose reviewed metadata was written on {twin.written_at.date().isoformat()} "
        f"({twin.origin_phrase}; file transaction {twin.operation_id}, Review decision "
        f"{twin.decision_id}). Carried: "
        + "; ".join(
            f"{label} {value}"
            for label, value in (
                ("title", values.title),
                ("artist", values.artist),
                ("album", values.album),
                ("album artist", values.album_artist),
                ("date", values.date),
                ("genre", values.genre),
                ("composer", values.composer),
                ("track", _position_text(values.track_number, values.track_total)),
                ("disc", _position_text(values.disc_number, values.disc_total)),
            )
            if value
        )
        + "."
    )
    evidence = [
        EvidenceItem(
            source=WRITTEN_TWIN_EVIDENCE_SOURCE,
            kind=WRITTEN_TWIN_EVIDENCE_KIND,
            supports=True,
            weight=1.0,
            summary=written,
            source_url=None,
            retrieved_at=retrieved_at,
        )
    ]
    cover_summary = (
        f"The twin's front cover was replaced with a {twin.cover.provider_name} image "
        f"({twin.cover.image_url}); Full Auto embeds that image when it writes this file, "
        "verified by its SHA-256."
        if twin.cover is not None
        else twin.cover_note
    )
    if cover_summary:
        evidence.append(
            EvidenceItem(
                source=WRITTEN_TWIN_EVIDENCE_SOURCE,
                kind=WRITTEN_TWIN_COVER_EVIDENCE_KIND,
                supports=twin.cover is not None,
                weight=1.0 if twin.cover is not None else 0.0,
                summary=cover_summary,
                source_url=None if twin.cover is None else twin.cover.image_url,
                retrieved_at=retrieved_at,
            )
        )
    return CandidateProposal(
        provider=WRITTEN_TWIN_PROVIDER,
        provider_recording_id=None if release is None else release.provider_recording_id,
        provider_release_id=None if release is None else release.provider_release_id,
        title=values.title,
        artist=values.artist,
        album=values.album,
        release_group_id=None if release is None else release.release_group_id,
        release_date=values.date,
        original_release_date=values.date,
        edition=None if release is None else release.edition,
        source_url=None if release is None else release.source_url,
        confidence_score=1.0,
        rank=1,
        query_summary=twin.summary,
        retrieved_at=retrieved_at,
        recording_confidence_score=1.0,
        release_confidence_score=1.0,
        evidence=tuple(evidence),
        genre=values.genre,
        composer=values.composer,
        producer=values.producer,
        publisher=values.publisher,
        release_track_number=values.track_number,
        release_track_total=values.track_total,
        release_disc_number=values.disc_number,
        release_disc_total=values.disc_total,
        album_artist=values.album_artist,
    )


def candidate_follows_twin(candidate: CandidateRecord, twin: WrittenTwin) -> bool:
    """Whether a ``written-twin`` candidate carries exactly this twin's written values."""

    values = twin.values
    date = candidate.original_release_date or candidate.release_date
    return bool(
        candidate.provider == WRITTEN_TWIN_PROVIDER
        and candidate.title == values.title
        and candidate.artist == values.artist
        and candidate.album == values.album
        and candidate.album_artist == values.album_artist
        and date == values.date
        and candidate.genre == values.genre
        and candidate.composer == values.composer
        and candidate.producer == values.producer
        and candidate.publisher == values.publisher
        and candidate.release_track_number == values.track_number
        and candidate.release_track_total == values.track_total
        and candidate.release_disc_number == values.disc_number
        and candidate.release_disc_total == values.disc_total
    )


@dataclass(frozen=True, slots=True)
class WrittenValueDoubt:
    """A carried value that is no real value (0.7.37), or a kept reissue-era date (0.7.39)."""

    field: DoubtfulValueField | Literal["date"]
    value: str
    why: str

    @property
    def sentence(self) -> str:
        return f'{self.field.replace("_", " ")} "{self.value}" {self.why}'

    def document(self) -> dict[str, str]:
        return {"field": self.field, "value": self.value, "why": self.why}


def written_value_doubts(
    values: WrittenTwinValues,
    *,
    paths: Iterable[Path] = (),
    release: CandidateFacts | None = None,
    source_date: str | None = None,
) -> tuple[WrittenValueDoubt, ...]:
    """The carried values today's value checks doubt (``doubtful_written_value``, 0.7.37).

    ``paths`` are the copy and its twin: a value that is one of their file names is doubted
    too. Full Auto follows a twin it approved itself only without doubts; a reviewer's approval
    of the twin is followed as it stands.

    0.7.39: the date is doubted when the twin's write kept the file's own date (``source_date``,
    the copy's current date: the copy's bytes are the twin's before its write) and that date's
    year is later than the first release of the written album that the twin's research gave
    (``release``, the approved candidate of that album). Such a date is a reissue's or a
    compilation's: Pretenders "2000 Miles" from "Christmas Hits" (2007) was written to "Learning
    to Crawl" with 2007 kept (research: 1983). In a read-only check of a real library, each of the
    carried Full Auto twins whose written year was later than their album's and whose copy's
    tags are known had kept the file's date (Camel "Breathless" 1992 for 1978, Strawbs
    "Nomadness" 2008 for 1975); requiring it keeps a catalog-corroborated year followed.
    """

    files = tuple(paths)
    fields: tuple[tuple[DoubtfulValueField, str | None], ...] = (
        ("title", values.title),
        ("artist", values.artist),
        ("album", values.album),
        ("album_artist", values.album_artist),
    )
    doubts: list[WrittenValueDoubt] = []
    for field, value in fields:
        why = doubtful_written_value(
            field, value, title=None if field == "title" else values.title, paths=files
        )
        if why is not None and value is not None:
            doubts.append(WrittenValueDoubt(field=field, value=value, why=why))
    date_doubt = _kept_later_date(values, release=release, source_date=source_date)
    if date_doubt is not None:
        doubts.append(date_doubt)
    return tuple(doubts)


def _kept_later_date(
    values: WrittenTwinValues, *, release: CandidateFacts | None, source_date: str | None
) -> WrittenValueDoubt | None:
    date = values.date
    if (
        date is None
        or not _researched(release)
        or release is None
        or values.album is None
        or release.album is None
        or metadata_values_differ(release.album, values.album)
        or source_date is None
        or metadata_values_differ(source_date, date)
    ):
        return None
    album_date = release.original_release_date or release.release_date
    written_year = _year(date)
    album_year = _year(album_date)
    if written_year is None or album_year is None or written_year <= album_year:
        return None
    return WrittenValueDoubt(
        field="date",
        value=date,
        why=(
            f'kept the file\'s own date, later than the first release of "{values.album}" '
            f"({album_date}) that research gave for it"
        ),
    )


@dataclass(frozen=True, slots=True)
class WrittenVersionChange:
    """The copy is a version (live, remix, edit ...) its twin's written values drop (0.7.39)."""

    # The version word's family ("live", "mix", "edit", "acoustic" ...).
    version: str
    # Where the copy shows it: its album or title tag, its file name, or research of its bytes.
    evidence: Literal["album", "title", "file name", "research"]
    value: str

    @property
    def sentence(self) -> str:
        if self.evidence == "research":
            return (
                f'research of these bytes found the file\'s album "{self.value}" to be a '
                f"{self.version} release"
            )
        return f'its {self.evidence} "{self.value}" names a {self.version} version'

    def document(self) -> dict[str, str]:
        return {"version": self.version, "evidence": self.evidence, "value": self.value}


def written_version_changes(
    values: WrittenTwinValues,
    *,
    title: str | None,
    album: str | None,
    path: Path | None = None,
    research_versions: Iterable[str] = (),
) -> tuple[WrittenVersionChange, ...]:
    """The versions the copy's own tags, name or research show that the twin's values drop.

    0.7.39. Example: twins written by an earlier Full Auto moved live
    recordings to studio albums, and their copies would have followed: John Fogerty "Centerfield
    [live]-Copy(1).mp3" (album "Premonition", 1998, a live album) to "Centerfield" (1985), Dream
    Theater "Acid Rain" from "Live Scenes From New York" to "Train of Thought". Those twins were
    approved before Full Auto's source-version safety (0.6.36) existed, and a copy's file name
    can name a version its twin's name does not.

    The same rules as every other Full Auto route, read from the copy: a version word in its
    ``album`` (``source_version_words``: live, demo, remix, acoustic, edit, mix, version,
    instrumental, extended ...) or a concert album title (``looks_like_live_album_title``) when
    the written album is another; a delimited qualifier of its ``title`` or of its file name's
    title (``qualifier_version_words``: "Centerfield [live]", "Soulshine (Radio Edit)") when
    the written album or title is another; and ``research_versions``, research's finding that
    these bytes come from a live or remix album (``LIVE_SOURCE_MARKER``, ``REMIX_SOURCE_MARKER``),
    when the written album is another. A version the written title or album keeps (the same
    word, a live or remix album title) is no change.
    """

    # A written title keeps a version only in a qualifier: "Live and Let Die" is a song.
    written = qualifier_version_words(values.title) | source_version_words(values.album)
    if looks_like_live_album_title(values.album):
        written |= {"live"}
    if looks_like_remix_album_title(values.album):
        written |= {"mix"}
    album_changed = values.album is not None and metadata_values_differ(album, values.album)
    title_changed = metadata_values_differ(title, values.title)
    changes: list[WrittenVersionChange] = []
    if album_changed and album:
        album_words = set(source_version_words(album))
        if looks_like_live_album_title(album):
            album_words.add("live")
        changes += [
            WrittenVersionChange(version=word, evidence="album", value=album)
            for word in sorted(album_words - written)
        ]
        changes += [
            WrittenVersionChange(version=word, evidence="research", value=album)
            for word in sorted(set(research_versions) - written - album_words)
        ]
    if album_changed or title_changed:
        if title:
            changes += [
                WrittenVersionChange(version=word, evidence="title", value=title)
                for word in sorted(qualifier_version_words(title) - written)
            ]
        identity = None if path is None else explicit_filename_identity(path, preserve_variant=True)
        if identity is not None and path is not None:
            shown = {change.version for change in changes if change.evidence == "title"}
            changes += [
                WrittenVersionChange(version=word, evidence="file name", value=path.name)
                for word in sorted(qualifier_version_words(identity[1]) - written - shown)
            ]
    return tuple(changes)


def written_twin_research_versions(
    session_factory: SessionFactory, copy: _InventoryLike, twin: WrittenTwin
) -> frozenset[str]:
    """Whether research of the copy's bytes found a live or remix source (0.7.39, read-only).

    The copy's own research runs of its current size, and the twin's runs of that size made
    before its write (the twin then held exactly these bytes): a proposal marked
    ``LIVE_SOURCE_MARKER`` gives "live", one marked ``REMIX_SOURCE_MARKER`` gives "mix".
    """

    markers = (LIVE_SOURCE_MARKER, REMIX_SOURCE_MARKER)
    with session_factory() as session:
        repository = WrittenTwinRepository(session)
        summaries = repository.research_summaries(
            copy.id, source_size_bytes=int(copy.size_bytes), markers=markers
        ) + repository.research_summaries(
            twin.inventory_record_id,
            source_size_bytes=int(copy.size_bytes),
            researched_before=twin.written_at,
            markers=markers,
        )
    versions: set[str] = set()
    for summary in summaries:
        if LIVE_SOURCE_MARKER in summary:
            versions.add("live")
        if REMIX_SOURCE_MARKER in summary:
            versions.add("mix")
    return frozenset(versions)


# ---- today's rules (0.7.77) -----------------------------------------------------------------

WrittenTwinChecks = Literal["todays_rules", "as_written"]
# Research markers that say the twin's researched album is not the song's original album, or not
# this recording's: a copy does not follow a twin written to it (0.7.77).
_TWIN_RELEASE_REFUSED_MARKERS = (
    FINGERPRINT_DISAGREES_MARKER,
    HITS_COLLECTION_MARKER,
    LATER_REMAKE_MARKER,
    MATERIALLY_LATER_ALBUM_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    ALBUM_PREDATES_SINGLE_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    ALBUM_PART_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
    # 0.7.92 (the hits-compilation guard): a later hits, budget or reissue compilation research
    # took as the lead.
    HITS_COMPILATION_LEAD_MARKER,
)
# (A live source is the 0.7.39 version check's: ``written_version_changes`` names the version.)


@dataclass(frozen=True, slots=True)
class WrittenTwinConflict:
    """A value written to the twin that today's rules do not accept for the copy (0.7.77)."""

    rule: Literal[
        "release_missing",
        "compilation_album",
        "unproven_various_artists_album",
        "release_marker",
        "featured_album_artist",
        # 0.7.91: the track artist on a soundtrack or compilation research credits to VA.
        "va_album_track_artist",
        # 0.7.91 (ruling bt): a classical excerpt written on a Various Artists set.
        "classical_va_excerpt",
        # 0.7.92 (the hits-compilation guard): a VA hits, budget or reissue compilation.
        "hits_compilation_album",
    ]
    field: str
    value: str
    why: str

    @property
    def sentence(self) -> str:
        return f'{self.field.replace("_", " ")} "{self.value}" {self.why}'

    def document(self) -> dict[str, str]:
        return {"rule": self.rule, "field": self.field, "value": self.value, "why": self.why}


def written_twin_rule_conflicts(
    twin: WrittenTwin,
    *,
    current_album: str | None = None,
    featured_credit: str | None = None,
    classical_va_copy: str = "hold_until_original",
) -> tuple[WrittenTwinConflict, ...]:
    """The twin's written values today's rules refuse for an automatic copy (0.7.77).

    Example: Full Auto copied a reviewer's twin approvals made under older rulings or by
    mistake (Ultimate Santana, a hits collection; "Sounds of the Big Screen", a 1997 Various
    Artists set for a 1969 single; identity-only approvals without an album or a date). With
    ``written_twin_checks=todays_rules`` a twin is carried only without these conflicts:

    * ``release_missing``: no album, or a new album (not the copy's ``current_album``) without a
      date;
    * ``compilation_album``: an album title of a hits or series compilation
      (``looks_like_compilation_title``, soundtrack titles excepted);
    * ``unproven_various_artists_album``: a Various Artists album that is no soundtrack and that
      research did not propose as the song's original (VA_ORIGINAL_MARKER);
    * ``release_marker``: the twin's researched candidate carries a marker that holds its release
      today (the fingerprint names another recording, a hits collection, a remake ...), also
      for a reviewer's twin: one copy (The Genius Sings the Blues, approved in Review over
      a disagreeing fingerprint) was wrong, another (Cliff Richard's single, the same evidence) was
      right, so both wait for Review.

    * ``va_album_track_artist`` (0.7.91, the AGREE shortcut): research found the
      twin's album to be a soundtrack or compilation original (VA_ORIGINAL_MARKER, album artist
      Various Artists), but the twin was written with the track artist as album artist (Next
      Friday); the copy waits for Review instead of repeating it.

    * ``classical_va_excerpt`` (0.7.91, ruling bt, ``classical_va_copy=hold_until_original``):
      the twin is a classical excerpt written on a Various Artists set; the copy is researched
      until its original recording is matched (the Hallelujah Chorus on a VA sampler).

    * ``featured_album_artist`` (only with ``featured_credit="primary_artist"``, Full Auto's
      ``album_artist_featured_credit``): the album artist names a featured or "with" guest
      ("Louis Armstrong Feat. The Commanders"); approved in Review, the copy's
      write carries the primary artist.

    A reviewer's own approval of this copy is its answer and is applied as it stands; only the
    values carried from another file are checked.
    """

    values = twin.values
    conflicts: list[WrittenTwinConflict] = []
    if not values.album:
        conflicts.append(
            WrittenTwinConflict(
                "release_missing", "album", "", "is missing: the twin's write kept no album"
            )
        )
    if values.album and not values.date and metadata_values_differ(current_album, values.album):
        conflicts.append(
            WrittenTwinConflict(
                "release_missing",
                "date",
                "",
                f'is missing: the write gave the twin\'s album "{values.album}" no date',
            )
        )
    album = values.album or ""
    if album and looks_like_compilation_title(album, soundtrack_titles=False):
        conflicts.append(
            WrittenTwinConflict(
                "compilation_album",
                "album",
                album,
                "is a hits or series compilation's title, which is not the song's album",
            )
        )
    release = twin.release
    summary = ((release.query_summary if release is not None else None) or "").casefold()
    researched_va_original = bool(_researched(release) and VA_ORIGINAL_MARKER.casefold() in summary)
    if (
        album
        and " ".join((values.album_artist or "").split()).casefold()
        in {"various artists", "various artist"}
        and not looks_like_soundtrack_title(album)
        and not researched_va_original
    ):
        conflicts.append(
            WrittenTwinConflict(
                "unproven_various_artists_album",
                "album",
                album,
                "is a Various Artists album that research did not find to be the song's original "
                "release",
            )
        )
    if (
        album
        and " ".join((values.album_artist or "").split()).casefold()
        in {"various artists", "various artist"}
        and not looks_like_soundtrack_title(album)
        and is_hits_compilation_title(album)
        and not any(conflict.rule == "compilation_album" for conflict in conflicts)
    ):
        # 0.7.92 (the fourth guard of the agreement shortcut): a Various Artists
        # hits, budget or reissue compilation ("Pure 80's", 2001, for a 1980s single) is never
        # carried, even when research took it as the song's original: whatever agrees, Review
        # decides.
        conflicts.append(
            WrittenTwinConflict(
                "hits_compilation_album",
                "album",
                album,
                "is a Various Artists hits, budget or reissue compilation, which no agreement "
                "makes the song's album",
            )
        )
    if _researched(release) and release is not None:
        found = [
            marker
            for marker in _TWIN_RELEASE_REFUSED_MARKERS
            if marker.casefold() in summary
            and not (
                marker == FINGERPRINT_DISAGREES_MARKER
                and EXACT_CATALOG_VERSION_MARKER.casefold() in summary
            )
        ]
        if found:
            conflicts.append(
                WrittenTwinConflict(
                    "release_marker",
                    "album",
                    album,
                    f"was researched with evidence that holds it today ({'; '.join(found)})",
                )
            )
    album_artist = " ".join((values.album_artist or "").split())
    if (
        researched_va_original
        and album_artist
        and album_artist.casefold() not in {"various artists", "various artist"}
        # Research's VA-original summary names the album artist it took.
        and 'album artist "various artists"' in summary
        and values.album
        and release is not None
        and not metadata_values_differ(values.album, release.album)
    ):
        conflicts.append(
            WrittenTwinConflict(
                "va_album_track_artist",
                "album_artist",
                album_artist,
                "is the track artist on a soundtrack or compilation research credits to Various "
                "Artists",
            )
        )
    if (
        classical_va_copy == "hold_until_original"
        and album_artist.casefold() in {"various artists", "various artist"}
        and is_classical_excerpt(values.title, values.artist, values.genre)
    ):
        conflicts.append(
            WrittenTwinConflict(
                "classical_va_excerpt",
                "album",
                album,
                "is a Various Artists set carrying a classical excerpt; the original recording "
                "is matched first",
            )
        )
    if (
        featured_credit == "primary_artist"
        and album_artist
        and primary_artist_credit(album_artist) != album_artist
    ):
        conflicts.append(
            WrittenTwinConflict(
                "featured_album_artist",
                "album_artist",
                album_artist,
                "names a featured guest, who is never the album artist "
                "under your Featured guest setting",
            )
        )
    return tuple(conflicts)


def decision_blocks_written_twin(decision: object | None) -> bool:
    """The copy's own latest decision a twin never overrides: any manual decision or a keep."""

    if decision is None:
        return False
    return bool(
        getattr(decision, "origin", None) == "manual"
        or getattr(decision, "decision", None) == "kept_unresolved"
    )


def research_policy_matches(
    stamp: str | None,
    *,
    original_album_policy: str,
    featured_artist_policy: str,
    featured_artist_join_style: str,
    album_choice_stamp: str | None = None,
) -> bool:
    """Whether a research run's scoring stamp names today's album and credit policies.

    Stamps end in ``-<original album policy>-<featured-artist policy>-<join style>`` (Deep
    Research ``deep-v12-...``, identification ``conservative-v4-...``); an older or unknown
    stamp matches nothing. 0.7.73: ``album_choice_stamp`` (``AlbumChoicePolicy.research_stamp``,
    "" for the defaults) must equal a Deep Research stamp's album-choice segment
    (``deep-v12-ac<digest>-...``; none means the defaults); None does not compare it.
    """

    if not stamp:
        return False
    parts = stamp.split("-")
    if len(parts) < 5:
        return False
    if album_choice_stamp is not None and stamp.startswith("deep-"):
        segment = parts[2] if len(parts) >= 6 and parts[2].startswith("ac") else ""
        if segment != album_choice_stamp:
            return False
    album, featured, join = parts[-3], parts[-2], parts[-1]
    albums = {
        original_album_policy,
        "earliest_album" if original_album_policy == "prefer_user_edition" else "",
    }
    return (
        album in albums
        and featured == featured_artist_policy
        and join == featured_artist_join_style.replace(".", "")
    )


# --- recording a carried run ------------------------------------------------------------------


def carry_written_twin(
    session_factory: SessionFactory,
    path: Path,
    *,
    now: datetime,
    checks: WrittenTwinChecks = "todays_rules",
    classical_va_copy: str = "hold_until_original",
) -> WrittenTwinCarry | None:
    """Record a research run whose only proposal is the written twin's values, if there is one.

    Research (identification and Deep Research) calls this first: a file with a qualifying twin
    needs no provider request. Nothing is recorded when the file has no current fingerprint (a run
    binds one), no qualifying twin, or changed while it was hashed.

    0.7.77: with ``checks="todays_rules"`` (``written_twin_checks``) a twin whose values today's
    rules refuse (``written_twin_rule_conflicts``) is not carried; the file is researched like
    any other.
    """

    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
    if inventory is None or inventory.current_fingerprint_id is None:
        return None
    twin = find_written_twin(session_factory, inventory)
    if twin is None:
        return None
    if checks == "todays_rules" and written_twin_rule_conflicts(
        twin, current_album=inventory.album, classical_va_copy=classical_va_copy
    ):
        return None
    proposal = written_twin_proposal(twin, retrieved_at=now)
    with session_factory() as session:
        current = InventoryRepository(session).get_by_path(path)
        if current is None or (
            current.size_bytes,
            current.modified_time_ns,
            current.current_fingerprint_id,
        ) != (inventory.size_bytes, inventory.modified_time_ns, inventory.current_fingerprint_id):
            return None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=current.id,
            resolver_version=WRITTEN_TWIN_RESOLVER_VERSION,
            scoring_policy_version=_run_policy_stamp(twin.research_policy),
            now=now,
        )
        work.mark_identification_running(run.id, now=now)
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (proposal,),
            identification_run_id=run.id,
            review_required=True,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary=twin.summary,
            now=now,
        )
        work.set_inventory_provider_state(current.id, state="completed", now=now)
        session.commit()
    return WrittenTwinCarry(run_id=run.id, summary=twin.summary, twin=twin)


def _run_policy_stamp(research_policy: str | None) -> str:
    """The carried run keeps the twin's research stamp, so a copy of a copy can still judge it."""

    stamp = (research_policy or "").strip().lower()
    if (
        stamp
        and len(stamp) <= 64
        and all(character.isalnum() or character in "_-" for character in stamp)
    ):
        return stamp
    return WRITTEN_TWIN_RESOLVER_VERSION


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = " ".join(value.split())
    return clean or None


def _position(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _position_text(number: int | None, total: int | None) -> str | None:
    if number is None:
        return None
    return str(number) if total is None else f"{number}/{total}"


def _year(value: str | None) -> int | None:
    text = (value or "").strip()
    if len(text) < 4 or not text[:4].isdigit():
        return None
    year = int(text[:4])
    return year if 1000 <= year <= 9999 else None
