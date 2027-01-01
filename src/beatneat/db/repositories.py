"""Repository helpers for roots and inventory records."""

from __future__ import annotations

import json
import os
import stat
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from time import time_ns
from typing import Any, Final, Literal, cast
from weakref import WeakKeyDictionary

from sqlalchemy import (
    LargeBinary,
    and_,
    case,
    desc,
    distinct,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    text,
    true,
    tuple_,
    update,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Select

from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import is_hidden_or_staging_name, is_supported_media_path
from beatneat.db.analytics_expressions import (
    LOSSLESS_FORMATS,
    album_folder_key,
    album_key,
    analytics_slice_expressions,
    artist_key,
    extension,
    filters_expressions,
    known_year,
    missing_expression,
    nonempty,
    owner_key,
    tags_read,
)
from beatneat.db.audit_currency_sql import (
    current_audit_expression,
    outdated_audit_expression,
)
from beatneat.db.custom_tag_values import CustomTagSnapshot, store_custom_tag_snapshots
from beatneat.db.folded_text import contains_text, credit_key, folded_text, text_key, written_ways
from beatneat.db.identification_carry import SETTLED_IDENTIFICATION_STATES, is_carried
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    library_files,
    library_filter,
    of_album,
    scope_expressions,
)
from beatneat.db.inventory_scope import normalize_path as normalize_path
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
    ScanJobModel,
    ScanRootModel,
    TrackMoodObservationModel,
)
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.db.proposal_continuity import current_candidate, review_notice
from beatneat.db.recent_file_changes import recent_verified_changes
from beatneat.db.sound_continuity import SoundFacts
from beatneat.db.undone_applies import all_undone_candidates, undone_candidates
from beatneat.domain.audit_currency import effective_integrity_state
from beatneat.domain.genre_values import genres_document
from beatneat.domain.library import (
    CURRENT_METADATA_INSPECTION_VERSION,
    InventoryFilter,
    LibraryBrowse,
    LibraryNeed,
    LibraryTrackView,
    LibraryTrackViewCounts,
)
from beatneat.domain.musicbrainz_recheck import RECHECK_PROVIDER
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.pipeline import (
    LOOKING_UP,
    RECORDING_CHECK_REASONS,
    RECORDING_HOLDS,
    RECORDING_RETAINED,
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
    recording_check_after_write,
    recording_hold,
)
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.source_damage import (
    NON_DAMAGE_FAIL_CODES,
    REPAIRABLE_FINDING_CODES,
    SourceIntegrityClass,
    audit_findings,
    classify_source_integrity,
)
from beatneat.security import contains_sensitive_key

# 0.8.34 (part SA): one row of ``InventoryRepository.list_selection_rows``: the record's id, its
# path, its Review state and its fingerprint state (the stored values).
type InventorySelectionRow = tuple[int, str, str, str]

type ScanJobStatus = Literal[
    "queued",
    "running",
    "interrupted",
    "completed",
    "cancelled",
    "failed",
]


@dataclass(frozen=True, slots=True)
class RootRecord:
    """Persisted scan-root row exposed without leaking ORM state."""

    id: int
    path: Path
    recursive: bool
    available: bool
    last_error: str | None


@dataclass(frozen=True, slots=True)
class InventoryRecord:
    """Persisted inventory row exposed without leaking ORM state."""

    id: int
    path: Path
    filename: str
    size_bytes: int
    modified_time_ns: int
    status: str
    error_message: str | None
    metadata_inspection_version: int | None
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    year: int | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    artwork_count: int
    duration_seconds: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    audio_integrity_state: str
    audio_integrity_summary: str | None
    audio_integrity_findings: str | None
    audio_integrity_version: str | None
    audio_integrity_checked_at: datetime | None
    metadata_state: MetadataState
    fingerprint_state: FingerprintState
    fingerprint: str | None
    current_fingerprint_id: int | None
    fingerprint_duration_seconds: float | None
    fingerprinted_at: datetime | None
    provider_lookup_state: ProviderLookupState
    identification_state: IdentificationState
    confidence_score: float | None
    review_state: ReviewState
    unresolved_reason: str | None
    candidate_count: int
    identified_at: datetime | None
    # 0.7.85: the header's estimated length when ``duration_seconds`` was counted from the
    # stream's frames instead (audio/mpeg_duration); None: the header's length stands.
    header_duration_seconds: float | None = None
    # 0.8.x (unreleased; part Y, migration 0090): the fingerprint engine of the last attempt
    # (None: before 0090), why a failed file's audio is unreadable and the decoded share.
    fingerprint_engine_version: int | None = None
    fingerprint_failure_kind: str | None = None
    fingerprint_decoded_share: float | None = None
    # 0.8.10: a candidate of the track was applied (filled by the paged reads; the
    # Library's State column says Applied).
    applied: bool = False
    # 0.9.10: a candidate was applied and an Undo took the change back (State says Undone).
    undone: bool = False
    # 0.8.13 (part X): the identification state was carried through BeatNeat's own write
    # (db.identification_carry.is_carried: no current research run, no candidates); filled
    # by ``_inventory_record``, False where a read does not know.
    carried_identification: bool = False
    # 0.8.36 part LM (migration 0093): the file's genres as the inventory stores them (a JSON
    # array; None: read before 0.8.36); ``domain/genre_values.genres_from_document`` reads it.
    genres_document: str | None = None
    needs: tuple[LibraryNeed, ...] = ()
    recent_change: Literal["verified", "outside"] | None = None
    similar_tracks: int = field(default=0, metadata={"serialize": False})
    outside_change_observed_at_ns: int | None = field(default=None, metadata={"serialize": False})

    # 0.7.40: derived from the stored audit by domain/source_damage.py (never persisted):
    # ``integrity_class`` is not_checked, pass, attention, repairable, damaged or fail, and
    # (0.8.63) outdated for a saved verdict today's audit does not stand behind;
    # ``damaged_source`` marks a source retained for manual review; ``damage_summary`` (one
    # paragraph) and ``damage_findings`` (one line per finding) say in plain language what the
    # audit found.
    integrity_class: SourceIntegrityClass = field(init=False, default="not_checked")
    damaged_source: bool = field(init=False, default=False)
    damage_summary: str | None = field(init=False, default=None)
    damage_findings: tuple[str, ...] = field(init=False, default=())

    @property
    def recording_check_pending(self) -> bool:
        """The current file facts are newer than the proposal's audio evidence."""
        return self.unresolved_reason in RECORDING_CHECK_REASONS

    def __post_init__(self) -> None:
        # 0.8.63: a saved verdict today's audit does not stand behind is outdated
        # (domain/audit_currency): never damaged, repairable or a pass.
        state = effective_integrity_state(self)
        if state != "fail":
            # Only a current failed audit can be damaged or repairable; skip parsing findings.
            object.__setattr__(
                self,
                "integrity_class",
                "pass"
                if state == "pass"
                else "attention"
                if state == "attention"
                else "outdated"
                if state == "outdated"
                else "not_checked",
            )
            return
        damage = classify_source_integrity(state, self.audio_integrity_findings)
        object.__setattr__(self, "integrity_class", damage.classification)
        object.__setattr__(self, "damaged_source", damage.damaged)
        object.__setattr__(self, "damage_summary", damage.summary)
        object.__setattr__(self, "damage_findings", damage.findings if damage.damaged else ())


@dataclass(frozen=True, slots=True)
class InventoryPipelineSummary:
    """One mutually exclusive, scope-bound accounting of current inventory outcomes."""

    total: int = 0
    applied: int = 0
    approved: int = 0
    review: int = 0
    attention: int = 0
    preparing: int = 0
    no_changes: int = 0
    fingerprint_ready: int = 0
    fingerprint_attention: int = 0

    @property
    def accounted(self) -> int:
        return (
            self.applied
            + self.approved
            + self.review
            + self.attention
            + self.preparing
            + self.no_changes
        )


@dataclass(frozen=True, slots=True)
class InventoryPipelineCounts:
    """The pipeline summary and the Library header's two further counts, read in one scan of the
    inventory (0.8.10: four scans took 3.6 s on a production-size library)."""

    summary: InventoryPipelineSummary
    # Fingerprinted and not yet identified (the State filter's "Ready to identify").
    ready_to_identify: int = 0
    # Identified (the State filter's "Identified").
    identified: int = 0
    not_fingerprinted: int = 0


@dataclass(frozen=True, slots=True)
class ProviderCacheSummary:
    """Logical storage occupied by normalized non-secret provider cache rows."""

    record_count: int
    byte_count: int


@dataclass(frozen=True, slots=True)
class ProviderCachePruneResult:
    """Rows and logical payload bytes removed by one retention operation."""

    record_count: int
    byte_count: int


@dataclass(frozen=True, slots=True)
class CohortInventoryRecord:
    """Narrow inventory projection for bounded album-cohort evidence."""

    id: int
    path: Path
    album_artist: str | None
    album: str | None
    artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    date: str | None
    genre: str | None
    metadata_state: MetadataState


@dataclass(frozen=True, slots=True)
class ScanJobRecord:
    """Persisted scan job row exposed as typed immutable data."""

    id: str
    scope_snapshot: dict[str, object] | None
    status: ScanJobStatus
    files_seen: int
    files_completed: int
    error_count: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    last_error: str | None


@dataclass(frozen=True, slots=True)
class ProviderCacheRecord:
    """Persisted non-secret provider cache payload."""

    provider: str
    key: str
    payload: dict[str, object]
    retrieved_at: datetime
    expires_at: datetime | None


# 0.7.29: why a library rescan retired a hidden or staging file's row.
HIDDEN_OR_STAGING_FILE_REASON = (
    'Hidden or BeatNeat staging file (its name or a folder starts with "."); not a library '
    "track, so the completed library rescan retired it. The file was not changed."
)


class RootRepository:
    """Persistence operations for user-selected scan roots."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_root(
        self, root: ScanRoot, *, available: bool, error_message: str | None = None
    ) -> RootRecord:
        normalized_path = normalize_path(root.path)
        model = self._session.scalar(
            select(ScanRootModel).where(ScanRootModel.normalized_path == normalized_path)
        )
        if model is None:
            model = ScanRootModel(path=str(root.path), normalized_path=normalized_path)
            self._session.add(model)
        model.path = str(root.path)
        model.recursive = root.recursive
        self._set_available(model, available)
        model.last_error = error_message
        self._session.flush()
        return _root_record(model)

    def mark_scan_started(self, root: ScanRoot) -> None:
        model = self._model_for(root.path)
        if model is not None:
            model.last_scan_started_at = datetime.now(UTC)

    def mark_scan_finished(
        self, root: ScanRoot, *, available: bool, error: str | None = None
    ) -> None:
        model = self._model_for(root.path)
        if model is not None:
            model.last_scan_finished_at = datetime.now(UTC)
            self._set_available(model, available)
            model.last_error = error

    def _set_available(self, model: ScanRootModel, available: bool) -> None:
        """0.9.9: when a folder answers again, nobody knows yet whether the files the last scan
        missed are gone: they stay unreachable until a complete scan has looked."""

        # A new row has no value before it is saved.
        if available and model.available is False:
            record = InventoryRecordModel
            folder = InventoryFilter(
                scope_roots=(ScanRoot(Path(model.path), recursive=model.recursive),),
                scope_required=True,
                include_unavailable=True,
            )
            self._session.execute(
                update(record)
                .where(
                    record.status == "unavailable",
                    record.error_message == MISSING_FROM_SCAN_REASON,
                    *scope_expressions(folder),
                )
                .values(error_message=UNREACHABLE_AT_SCAN_REASON)
            )
        model.available = available

    def list_roots(self) -> list[RootRecord]:
        models = self._session.scalars(select(ScanRootModel).order_by(ScanRootModel.path)).all()
        return [_root_record(model) for model in models]

    def delete_root(self, path: Path) -> None:
        """Remove a saved scan root without touching files under that root."""
        model = self._model_for(path)
        if model is not None:
            self._session.delete(model)

    def _model_for(self, path: Path) -> ScanRootModel | None:
        return self._session.scalar(
            select(ScanRootModel).where(ScanRootModel.normalized_path == normalize_path(path))
        )


# 0.8.33 (part RA): ``pipeline_counts`` remembered per database (a weak key: a closed engine's
# counts go with it) under the filter and the change generations its rows depend on.
_PIPELINE_COUNTS_LOCK = threading.Lock()
_PIPELINE_COUNTS: WeakKeyDictionary[Any, dict[tuple[object, ...], InventoryPipelineCounts]] = (
    WeakKeyDictionary()
)
_PIPELINE_COUNTS_KEPT: Final = 16
_COUNTED_GENERATIONS: Final = ("inventory", "identification")


def _counted_generations(session: Session) -> tuple[int, ...] | None:
    """The inventory and identification change generations, or None without them (a database
    older than migration 0084: nothing is remembered). Read before the counts they guard."""

    try:
        rows = session.execute(
            text(
                "SELECT name, generation FROM data_generations "
                "WHERE name IN ('inventory', 'identification')"
            )
        ).all()
    except SQLAlchemyError:
        return None
    found = {str(name): int(value) for name, value in rows}
    if any(name not in found for name in _COUNTED_GENERATIONS):
        return None
    return tuple(found[name] for name in _COUNTED_GENERATIONS)


def _pipeline_counts_key(
    inventory_filter: InventoryFilter | None, generations: tuple[int, ...]
) -> tuple[object, ...] | None:
    try:
        hash(inventory_filter)
    except TypeError:
        return None
    return (inventory_filter, generations)


def _unfinished_fingerprint() -> ColumnElement[bool]:
    return InventoryRecordModel.fingerprint_state.in_(
        (
            FingerprintState.NOT_STARTED.value,
            FingerprintState.QUEUED.value,
            FingerprintState.RUNNING.value,
        )
    )


def pipeline_outcome(session: Session) -> ColumnElement[str]:
    """How far a song is, as a column: every song has exactly one of these."""

    applied_candidate = InventoryRecordModel.id.in_(applied_record_ids(session))
    failed_or_blocked = or_(
        InventoryRecordModel.metadata_state == MetadataState.FAILED.value,
        InventoryRecordModel.fingerprint_state.in_(
            (FingerprintState.BLOCKED.value, FingerprintState.FAILED.value)
        ),
        InventoryRecordModel.provider_lookup_state.in_(
            (
                ProviderLookupState.NO_MATCH.value,
                ProviderLookupState.BLOCKED.value,
                ProviderLookupState.FAILED_RETRYABLE.value,
                ProviderLookupState.FAILED_TERMINAL.value,
            )
        ),
        InventoryRecordModel.identification_state.in_(
            (
                IdentificationState.AMBIGUOUS.value,
                IdentificationState.UNRESOLVED.value,
                IdentificationState.BLOCKED.value,
                IdentificationState.FAILED.value,
            )
        ),
        InventoryRecordModel.review_state == ReviewState.REJECTED.value,
    )
    preparing = or_(
        InventoryRecordModel.metadata_state.in_(
            (MetadataState.PENDING.value, MetadataState.READING.value)
        ),
        _unfinished_fingerprint(),
        InventoryRecordModel.identification_state.in_(
            (
                IdentificationState.NOT_STARTED.value,
                IdentificationState.QUEUED.value,
                IdentificationState.QUERYING.value,
            )
        ),
    )
    return case(
        (
            and_(
                InventoryRecordModel.review_state == ReviewState.NOT_READY.value,
                applied_candidate,
            ),
            "applied",
        ),
        (InventoryRecordModel.review_state == ReviewState.APPROVED.value, "approved"),
        (InventoryRecordModel.review_state == ReviewState.REQUIRED.value, "review"),
        (failed_or_blocked, "attention"),
        (preparing, "preparing"),
        else_="no_changes",
    ).label("outcome")


class InventoryRepository:
    """Persistence operations for bounded inventory scans and table pages."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_discovered_file(
        self,
        *,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        status: str,
        observed_by_scan: bool = False,
    ) -> InventoryRecord:
        normalized_path = normalize_path(path)
        model = self._session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalized_path
            )
        )
        model = self._discovered(
            model,
            path=path,
            normalized_path=normalized_path,
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            status=status,
            observed_by_scan=observed_by_scan,
        )
        self._session.flush()
        return _inventory_record(model)

    def _discovered(
        self,
        model: InventoryRecordModel | None,
        *,
        path: Path,
        normalized_path: str,
        size_bytes: int,
        modified_time_ns: int,
        status: str,
        observed_by_scan: bool,
        scanned: ScannedFile | None = None,
        changed_input: bool = False,
    ) -> InventoryRecordModel:
        """The change ``upsert_discovered_file`` makes to the row (a new row is added)."""

        now = datetime.now(UTC)
        if model is None:
            model = InventoryRecordModel(
                path=str(path),
                normalized_path=normalized_path,
                filename=path.name,
                size_bytes=size_bytes,
                modified_time_ns=modified_time_ns,
                status=status,
                discovered_at=now,
            )
            self._session.add(model)
        else:
            previous = (model.size_bytes, model.modified_time_ns)
            current = (size_bytes, modified_time_ns)
            source_changed = changed_input or previous != current
            proven = bool(
                scanned
                and scanned.same_frames
                and scanned.matched
                and model.status != "unavailable"
                and _inventory_record(model) == scanned.matched
            )
            facts = SoundFacts.capture(self._session, model) if source_changed and proven else None
            carry = (
                scanned is not None
                and model.status != "unavailable"
                and (proven or model.review_state != ReviewState.NOT_READY.value)
            )
            # A previous reading may be shown but must never count as a current match.
            pending = (
                (model.fingerprint, model.fingerprint_duration_seconds, model.fingerprinted_at)
                if source_changed
                and not proven
                and scanned
                and model.status != "unavailable"
                and model.fingerprint
                and model.fingerprinted_at is not None
                else None
            )
            if source_changed and carry and scanned is not None:
                from beatneat.db.proposal_continuity import move_current_run, now_differs, reopen

                matched = (
                    scanned.matched is not None and _inventory_record(model) == scanned.matched
                )
                if matched:
                    move_current_run(self._session, model, size_bytes, modified_time_ns)
                elif model.review_state != ReviewState.REJECTED.value:
                    # Keep the proposal as a question only. A new fingerprint is due.
                    model.unresolved_reason = LOOKING_UP
                    _reset_fingerprint(model)
                    model.identification_state = IdentificationState.NOT_STARTED.value
                    model.provider_lookup_state = "not_started"
                else:
                    carry = False
                if model.review_state == ReviewState.APPROVED.value and (
                    not matched or now_differs(model, scanned.fields)
                ):
                    reopen(self._session, model)
            if source_changed:
                # A stat failure can leave a 0/0 placeholder. A formerly absent file can be
                # replaced at the same path. Neither proves that this file changed.
                if (
                    observed_by_scan
                    and model.status != "unavailable"
                    and previous != (0, 0)
                    and current != (0, 0)
                ):
                    model.outside_change_observed_at_ns = time_ns()
                else:
                    self._clear_outside_change(model)
            model.path = str(path)
            model.filename = path.name
            model.size_bytes = size_bytes
            model.modified_time_ns = modified_time_ns
            model.status = status
            if source_changed:
                if not carry:
                    _reset_current_identification(model, now)
                elif not proven:
                    _clear_integrity(model)
                else:
                    _end_missed_change(model)
                if pending and model.current_fingerprint_id is None:
                    (
                        model.fingerprint,
                        model.fingerprint_duration_seconds,
                        model.fingerprinted_at,
                    ) = pending
                if facts is not None:
                    facts.restore(self._session, model)
                model.playlist_audio_ready = False
        return model

    def record_scanned_files(self, files: Sequence[ScannedFile]) -> None:
        """For each file in order, exactly ``upsert_discovered_file`` (status ``pending``) and
        then ``mark_inspected`` with its fields, with one query for the stored rows and one
        flush for them all (0.8.37, part SC).

        A scan wrote each changed file with two lookups of its row and two flushes (about
        3 ms a file, most of it the ORM's own work); here the rows of a batch are looked up
        together and their updates go out grouped. Every row ends with the values the two
        calls give it: the same assignments in the same order (a path named twice is the same
        row), and each row's triggers see one update of the same old and new values instead of
        two (the change generations move once per row)."""

        if not files:
            return
        keys = [normalize_path(scanned.path) for scanned in files]
        models: dict[str, InventoryRecordModel] = {}
        wanted = sorted(set(keys))
        for start in range(0, len(wanted), 500):
            for model in self._session.scalars(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path.in_(wanted[start : start + 500])
                )
            ):
                models[str(model.normalized_path)] = model
        custom_values: dict[str, Mapping[str, tuple[str, ...]]] = {}
        for scanned, key in zip(files, keys, strict=True):
            model = self._discovered(
                models.get(key),
                path=scanned.path,
                normalized_path=key,
                size_bytes=scanned.size_bytes,
                modified_time_ns=scanned.modified_time_ns,
                status="pending",
                observed_by_scan=not scanned.verified_export,
                scanned=scanned,
            )
            models[key] = model
            fields = dict(scanned.fields)
            if (
                scanned.same_frames
                and scanned.matched
                and model.duration_seconds is not None
                and model.id == scanned.matched.id
                and model.current_fingerprint_id is not None
                and model.current_fingerprint_id == scanned.matched.current_fingerprint_id
            ):
                fields.update(
                    duration_seconds=model.duration_seconds,
                    header_duration_seconds=model.header_duration_seconds,
                )
            _apply_inspection(model, **fields)
            if scanned.custom_tag_values is None:
                custom_values.pop(key, None)
            else:
                custom_values[key] = scanned.custom_tag_values
        self._session.flush()
        store_custom_tag_snapshots(
            self._session,
            (_custom_snapshot(models[key], values) for key, values in custom_values.items()),
        )

    def invalidate_current_identification(self, *, path: Path) -> None:
        """Invalidate derived pipeline evidence after a known filesystem mutation."""

        model = self._session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if model is not None:
            _reset_current_identification(model, datetime.now(UTC))
            self._session.flush()

    def _clear_outside_change(self, song: InventoryRecordModel) -> None:
        """An independent edit must not put an older Review Apply back in the queue."""
        if song.outside_change_observed_at_ns is None:
            return
        candidate = IdentificationCandidateModel
        if (
            self._session.scalar(
                select(candidate.id)
                .where(candidate.inventory_record_id == song.id, candidate.status == "applied")
                .limit(1)
            )
            is None
        ):
            song.outside_change_observed_at_ns = None

    def project_verified_scan_identity(
        self,
        *,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        in_place_before: object = None,
        tag_hashes: tuple[str, str] | None = None,
    ) -> None:
        """Keep a verified app write distinct from a later scan of an already indexed path."""

        model = self._model_for(path)
        if model is None:
            return
        exact = (
            isinstance(in_place_before, Mapping)
            and (model.size_bytes, model.modified_time_ns)
            == (in_place_before.get("size_bytes"), in_place_before.get("modified_time_ns"))
            and model.status != "unavailable"
        )
        if exact and tag_hashes:
            self._project_tag_write(model, size_bytes, modified_time_ns, tag_hashes)
            return
        if (model.size_bytes, model.modified_time_ns) != (size_bytes, modified_time_ns):
            if exact and (
                model.review_state != ReviewState.NOT_READY.value
                or model.current_identification_run_id
            ):
                self._project_encode(model, size_bytes, modified_time_ns)
                return
            # Pending requests reinspection of tags and audio on the next scan.
            self._discovered(
                model,
                path=path,
                normalized_path=model.normalized_path,
                size_bytes=size_bytes,
                modified_time_ns=modified_time_ns,
                status="pending",
                observed_by_scan=False,
            )
        self._clear_outside_change(model)

    def _project_encode(self, model: InventoryRecordModel, size: int, modified: int) -> None:
        """A verified encode changes the sound facts, never the live selection or decision."""
        from beatneat.db.proposal_continuity import move_current_run

        move_current_run(self._session, model, size, modified, recording_only=True)
        model.size_bytes = size
        model.modified_time_ns = modified
        self._clear_outside_change(model)
        model.status = "pending"
        model.playlist_audio_ready = False
        _reset_sound(model)

    def project_restored_file(
        self,
        *,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        evidence: object,
        converted_output: tuple[int, int] | None = None,
        tag_hashes: tuple[str, str] | None = None,
    ) -> None:
        """0.9.10: the original is back at ``path``, and its checksum proved every byte.
        ``evidence``: what its record knew before (:meth:`identification_evidence`)."""

        model = self._model_for(path)
        if model is None:
            return
        if (
            tag_hashes
            and model.status != "unavailable"
            and converted_output == (model.size_bytes, model.modified_time_ns)
        ):
            self._project_tag_write(model, size_bytes, modified_time_ns, tag_hashes)
            return
        # A removal leaves an unavailable row. An in-place conversion leaves a live
        # recording, including any later withdrawal, new research or consumed Apply.
        if model.status != "unavailable" and (
            (
                converted_output is not None
                and converted_output == (model.size_bytes, model.modified_time_ns)
            )
            or (
                converted_output is None
                and isinstance(evidence, Mapping)
                and "review_state" in evidence
                and model.current_identification_run_id is not None
                and model.current_identification_run_id
                == evidence.get("current_identification_run_id")
            )
        ):
            self._project_encode(model, size_bytes, modified_time_ns)
            if isinstance(evidence, Mapping):
                self.give_back_evidence(model, evidence, sound_only=True)
            return
        self.project_verified_scan_identity(
            path=path, size_bytes=size_bytes, modified_time_ns=modified_time_ns
        )
        if isinstance(evidence, Mapping):
            self.give_back_evidence(model, evidence, sound_only=converted_output is not None)

    def review_source_facts(self, paths: Sequence[Path]) -> dict[str, tuple[int, int]]:
        """The size and time to recheck before executing confirmed desktop manifests."""

        keys = [normalize_path(path) for path in paths]
        row = InventoryRecordModel
        facts: dict[str, tuple[int, int]] = {}
        for start in range(0, len(keys), 500):
            results = self._session.execute(
                select(row.normalized_path, row.size_bytes, row.modified_time_ns).where(
                    row.normalized_path.in_(keys[start : start + 500]),
                    or_(
                        row.unresolved_reason.is_(None),
                        row.unresolved_reason.not_in(RECORDING_CHECK_REASONS),
                    ),
                )
            )
            facts.update((key, (size, modified)) for key, size, modified in results)
        return facts

    def pending_recording(self, path: Path) -> InventoryRecord | None:
        """Find an outstanding recording check for an individual approval."""
        row = InventoryRecordModel
        model = self._session.scalar(
            select(row).where(
                row.normalized_path == normalize_path(path),
                row.unresolved_reason.in_(RECORDING_CHECK_REASONS),
                row.review_state.in_((ReviewState.REQUIRED.value, ReviewState.APPROVED.value)),
            )
        )
        return None if model is None else _inventory_record(model)

    def report_recording_hold(self, expected: InventoryRecord, message: str) -> None:
        """Remember one Full Auto warning only while the observed approval still stands."""
        if not expected.recording_check_pending or message not in RECORDING_HOLDS:
            raise ValueError("Expected a pending recording check and a Review explanation.")
        self._lock_projection()
        row = self._session.get(InventoryRecordModel, expected.id, populate_existing=True)
        if row is not None and _inventory_record(row) == expected:
            row.unresolved_reason = recording_hold(message, expected.unresolved_reason)
            self._session.flush()

    def accept_review_recording(
        self,
        expected: InventoryRecord,
        *,
        fingerprint: str | None,
        seconds: float | None,
        engine_version: int,
    ) -> None:
        """Replace the Library evidence in the transaction of a person's new approval.

        The research that led to the proposal keeps its own fingerprint. The new
        measurement must not turn that research into a match for another recording.
        """
        from beatneat.db.identification_repository import IdentificationWorkRepository

        self._lock_projection()
        row = self._session.get(InventoryRecordModel, expected.id, populate_existing=True)
        if (
            row is None
            or not expected.recording_check_pending
            or _inventory_record(row) != expected
        ):
            raise ValueError("The proposal changed during approval. Review the song again.")
        facts = expected.path.stat()
        if (facts.st_size, facts.st_mtime_ns) != (expected.size_bytes, expected.modified_time_ns):
            raise ValueError("The file changed during approval. Review the song again.")
        work = IdentificationWorkRepository(self._session)
        now = datetime.now(UTC)
        if fingerprint is None or seconds is None:
            row.current_fingerprint_id = work.unavailable_fingerprint_row(
                inventory_record_id=row.id,
                size_bytes=row.size_bytes,
                modified_time_ns=row.modified_time_ns,
                duration_seconds=max(row.duration_seconds or 0, 0.001),
                reason="The listener approved this file without a usable fingerprint.",
                generated_at=now,
            )
            row.fingerprint_state = FingerprintState.FAILED.value
        else:
            row.current_fingerprint_id = work.fingerprint_row(
                fingerprint_payload=fingerprint,
                duration_seconds=seconds,
                generated_at=now,
            ).id
            row.fingerprint_state = FingerprintState.READY.value
        row.fingerprint = fingerprint
        row.fingerprint_duration_seconds = seconds
        row.fingerprinted_at = now
        row.fingerprint_engine_version = engine_version
        row.fingerprint_failure_kind = None
        row.fingerprint_decoded_share = None
        row.provider_lookup_state = "not_started"
        row.unresolved_reason = None
        self._session.flush()

    def reopen_changed_approval(self, path: Path) -> None:
        from beatneat.db.proposal_continuity import reopen

        model = self._require_inventory_model(path)
        if model.review_state == ReviewState.APPROVED.value:
            reopen(self._session, model)

    def refresh_review_observation(
        self,
        expected: InventoryRecord,
        *,
        size_bytes: int,
        modified_time_ns: int,
        fields: Mapping[str, Any],
        persist: bool = True,
    ) -> InventoryRecord | None:
        """Refresh an outside edit that passed Review's recording check.

        Keep the fingerprint, research and approval. Re-read under SQLite's write lock
        first so a concurrent scan or new fingerprint cannot be overwritten. The caller
        verifies the approval in this transaction before committing. A reader
        checks the same snapshot but plans from a detached row, never flushed.
        """

        if persist:
            self._lock_projection()
        model = self._model_for(expected.path)
        if model is None or _inventory_record(model) != expected:
            return None
        if not persist:
            self._session.expunge(model)
        model.size_bytes = size_bytes
        model.modified_time_ns = modified_time_ns
        model.outside_change_observed_at_ns = time_ns()
        if model.unresolved_reason in RECORDING_CHECK_REASONS:
            model.unresolved_reason = None
        model.playlist_audio_ready = False
        if persist:
            self.mark_inspected(path=expected.path, **fields)
            self._session.flush()
        else:
            _apply_inspection(model, **fields)
        return _inventory_record(model)

    def _lock_projection(self) -> None:
        """Keep a concurrent scan from changing the row after its snapshot is checked."""
        connection = self._session.connection()
        if not getattr(connection.connection.dbapi_connection, "in_transaction", False):
            connection.exec_driver_sql("BEGIN IMMEDIATE")

    def _project_tag_write(
        self,
        song: InventoryRecordModel,
        size: int,
        modified: int,
        hashes: tuple[str, str] | None,
        *,
        target: Path | None = None,
        require_fingerprint: bool = False,
    ) -> bool:
        """Move the current research and sound together, in either direction of a write.

        Call only for the receipt's exact input after the writer has verified the audio
        payload. Whole-file hashes bind mood to the two versions. Capture before changing
        the path or stat, as the inventory triggers discard old measurements on flush.
        """
        from beatneat.db.proposal_continuity import move_current_run

        current = move_current_run(
            self._session, song, size, modified, recording_only=not require_fingerprint
        )
        if require_fingerprint and not current:
            return False
        facts = None
        if (size, modified) != (song.size_bytes, song.modified_time_ns) or (
            target is not None and str(target) != song.path
        ):
            facts = SoundFacts.capture(self._session, song, hashes=hashes)
        elif hashes and hashes[0] != hashes[1]:
            # Equal-size tags on a coarse clock don't fire the invalidation triggers.
            mood = TrackMoodObservationModel
            self._session.execute(
                update(mood)
                .where(
                    mood.track_id == song.id,
                    mood.size_bytes == size,
                    mood.modified_time_ns == modified,
                    mood.sha256 == hashes[0],
                )
                .values(sha256=hashes[1])
            )
            self._session.connection().exec_driver_sql(
                "DELETE FROM file_check_memory WHERE normalized_path=? AND size_bytes=? "
                "AND modified_time_ns=? AND check_kind='file_sha256'",
                (song.normalized_path, size, modified),
            )
        if target is not None:
            song.path = str(target)
            song.normalized_path = normalize_path(target)
            song.filename = target.name
        song.size_bytes = size
        song.modified_time_ns = modified
        self._clear_outside_change(song)
        _end_missed_change(song)
        if facts is not None:
            facts.restore(self._session, song)
        return current

    def project_artwork_source_identity(
        self,
        *,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        status: str,
        previous: tuple[int, int] | None = None,
        inspection: InspectionResult | None = None,
        hashes: tuple[str, str] | None = None,
    ) -> InventoryRecord | None:
        """Refresh an artwork-only file identity without discarding valid audio evidence.

        An APIC-only transaction changes the container size and modification time, but it does
        not change the audio fingerprint or the reviewed text-tag proposal.  The general scan
        upsert correctly invalidates those derived values for an unknown source mutation; this
        narrower projection is reserved for a verified transaction. Only writers that
        re-read the file's tags and technical facts may refresh a changed input.
        """

        self._lock_projection()
        model = self._model_for(path)
        if model is None:
            raise ValueError(f"Cannot project artwork for an unknown path: {path}")
        changed = previous is not None and (model.size_bytes, model.modified_time_ns) != previous
        if changed and inspection is None:
            return None
        _remember_path_left(self._session, model, normalize_path(path), reason="artwork")
        if changed and inspection is not None:
            # The receipt proves only the edit to its own input. Even if the output
            # happens to match the old stat, handle the gap exactly as a scan does.
            self._discovered(
                model,
                path=path,
                normalized_path=normalize_path(path),
                size_bytes=size_bytes,
                modified_time_ns=modified_time_ns,
                status=status,
                observed_by_scan=False,
                scanned=ScannedFile(path, size_bytes, modified_time_ns, inspection.to_record()),
                changed_input=True,
            )
            _apply_inspection(model, **inspection.to_record())
            self._session.flush()
            return _inventory_record(model)
        _preserve_recording_check(model, changed=False, inspection=inspection)
        if hashes and previous is not None and model.status != "unavailable":
            self._project_tag_write(model, size_bytes, modified_time_ns, hashes, target=path)
        else:
            _end_missed_change(model)
            model.path = str(path)
            model.normalized_path = normalize_path(path)
            model.filename = path.name
            model.size_bytes = size_bytes
            model.modified_time_ns = modified_time_ns
            self._clear_outside_change(model)
        model.status = status
        self._session.flush()
        return _inventory_record(model)

    def project_repaired_audio_facts(
        self,
        *,
        path: Path,
        duration_seconds: float | None,
        header_duration_seconds: float | None,
        bitrate: int | None,
        sample_rate: int | None,
        channels: int | None,
        fingerprint: str | None = None,
        fingerprint_duration_seconds: float | None = None,
    ) -> InventoryRecord:
        """Refresh the technical facts of a file whose audio a verified lossless repair rewrote
        (0.8.x, part D): its length, header length, bit rate, sample rate and channels and, when
        one was computed, its fingerprint and the length fpcalc reports. The recording is the
        same (the repair proved it), so identification evidence and decisions stay; the general
        scan upsert would discard them.

        0.8.64 (T1010b): the integrity verdict described the bytes before the repair, so it is
        cleared until the repaired bytes are audited; one that could not be audited is never
        judged by the older verdict."""

        model = self._model_for(path)
        if model is None:
            raise ValueError(f"Cannot project repaired audio for an unknown path: {path}")
        model.audio_integrity_state = "not_checked"
        model.audio_integrity_summary = None
        model.audio_integrity_findings = None
        model.audio_integrity_version = None
        model.audio_integrity_checked_at = None
        model.duration_seconds = duration_seconds
        model.header_duration_seconds = header_duration_seconds
        model.bitrate = bitrate
        model.sample_rate = sample_rate
        model.channels = channels
        if fingerprint is not None and fingerprint_duration_seconds is not None:
            model.fingerprint = fingerprint
            model.fingerprint_duration_seconds = fingerprint_duration_seconds
            model.fingerprint_state = FingerprintState.READY.value
            model.fingerprinted_at = datetime.now(UTC)
        self._session.flush()
        return _inventory_record(model)

    def list_equivalent_path_candidates(
        self,
        *,
        path: Path,
        previous_size_bytes: int,
        previous_modified_time_ns: int,
        limit: int = 256,
    ) -> tuple[Path, ...]:
        """Return a bounded set of paths that may alias one physical media file.

        Artwork transactions can address an SMB file through its UNC spelling while the
        inventory retains the mapped-drive spelling.  Path text is therefore only a candidate
        lookup; callers must still prove physical identity with ``samefile`` before projection.
        """

        if not 1 <= limit <= 1000:
            raise ValueError("Equivalent-path candidate limit must be between 1 and 1000.")
        filename_paths = self._session.scalars(
            select(InventoryRecordModel.path)
            .where(func.lower(InventoryRecordModel.filename) == path.name.lower())
            .order_by(InventoryRecordModel.id)
            .limit(limit + 1)
        ).all()
        identity_paths = self._session.scalars(
            select(InventoryRecordModel.path)
            .where(
                InventoryRecordModel.size_bytes == previous_size_bytes,
                InventoryRecordModel.modified_time_ns == previous_modified_time_ns,
            )
            .order_by(InventoryRecordModel.id)
            .limit(limit + 1)
        ).all()
        candidates = tuple(
            dict.fromkeys(Path(value) for value in (*filename_paths, *identity_paths))
        )
        if len(candidates) > limit:
            raise ValueError("Equivalent-path candidate lookup exceeded its safety bound.")
        return candidates

    def mark_source_unavailable(self, *, path: Path, reason: str) -> None:
        """Retain inventory history while removing stale pipeline authority for a missing file."""

        model = self._model_for(path)
        if model is None:
            raise ValueError(f"Cannot mark an unknown path unavailable: {path}")
        model.status = "unavailable"
        self._clear_outside_change(model)
        model.error_message = reason
        _reset_current_identification(model, datetime.now(UTC))
        self._session.flush()

    def identification_evidence(self, path: Path) -> dict[str, object]:
        """0.9.10: what BeatNeat knows of this file's sound, for the journal of the change that
        takes it from its record: a removal, a conversion, a write. A restore that proves the same
        bytes gives it back (:meth:`give_back_evidence`). The measurements of other tables
        (audio quality, decode check, mood, BPM, loudness, covers) stand under the file's size and
        time, so they count again by themselves."""

        model = self._model_for(path)
        if model is None:
            return {}
        known: dict[str, object] = {
            "size_bytes": model.size_bytes,
            "modified_time_ns": model.modified_time_ns,
        }
        # A journal entry has room for 64 KB. A longer list of findings is made again instead.
        whole = len(model.audio_integrity_findings or "") <= _EVIDENCE_FINDINGS_CHARS
        for name in _EVIDENCE_COLUMNS if whole else _EVIDENCE_COLUMNS[:-_INTEGRITY_COLUMNS]:
            value = getattr(model, name)
            if value is not None:
                known[name] = value.isoformat() if isinstance(value, datetime) else value
        return known

    def sound_evidence(self, path: Path) -> dict[str, object]:
        """0.9.10: the part of :meth:`identification_evidence` that only stands for the audio. A
        write that Review approved settles the song's identification, and its Undo leaves that."""

        known = self.identification_evidence(path)
        return {name: value for name, value in known.items() if name not in _RESEARCH_COLUMNS}

    def give_back_evidence(
        self, model: InventoryRecordModel, known: Mapping[str, Any], *, sound_only: bool = False
    ) -> bool:
        """0.9.10: a verified restore brought this file back. Its record gets back what the
        change took, unless the file or the record is another one now."""

        fingerprint_id = known.get("current_fingerprint_id")
        run_id = None if sound_only else known.get("current_identification_run_id")
        if (
            (model.size_bytes, model.modified_time_ns)
            != (known.get("size_bytes"), known.get("modified_time_ns"))
            or model.current_fingerprint_id is not None
            or (not sound_only and model.current_identification_run_id is not None)
            or model.fingerprint_state != FingerprintState.NOT_STARTED.value
        ):
            return False
        fingerprint = (
            None
            if fingerprint_id is None
            else self._session.get(FingerprintModel, int(fingerprint_id))
        )
        if (fingerprint_id is not None and fingerprint is None) or (
            run_id is not None and self._session.get(IdentificationRunModel, run_id) is None
        ):
            return False
        for name in _EVIDENCE_COLUMNS:
            if sound_only and name in _RESEARCH_COLUMNS:
                continue
            if (value := known.get(name)) is not None:
                timed = name in _EVIDENCE_TIMES
                setattr(model, name, datetime.fromisoformat(str(value)) if timed else value)
        if fingerprint is not None and not known.get("fingerprint_shared"):
            model.fingerprint = fingerprint.fingerprint_payload
        self._session.flush()
        return True

    def reconcile_completed_scan_scope(
        self,
        *,
        scope: OperationScope,
        seen_normalized_paths: set[str],
        progress: Callable[[int], None] | None = None,
    ) -> int:
        """Mark formerly inventoried media absent from a successfully completed root scan.

        0.7.29: and retire a row whose file, or a folder between it and the scanned root, has
        a hidden or staging name (``is_hidden_or_staging_name``) even though the file is still
        there: discovery no longer yields it, and it is not a library track (for example
        ".Michael Schenker Group - Into the Arena.<operation>.undo-stage.mp3"). As for a missing
        file, the row keeps its history, loses its current identification, and no media is
        touched.

        0.9.9: the row says whether the file is gone or its folder could not be reached
        (``db/left_out_files``). A file that an earlier scan could not reach is looked for again.
        Returns how many rows became unavailable.
        """

        if not scope.roots:
            return 0
        # 0.8.36 (part RC): the rows are read as four plain columns, the cheap test first, and
        # only the rows that change are loaded whole (every row as an object took about 20 s of
        # a 300,000-track rescan); the same rows change, in the same order, with the same values.
        reasons: list[tuple[int, str]] = []
        absent: list[tuple[int, Path]] = []
        rows = self._session.execute(
            select(
                InventoryRecordModel.id,
                InventoryRecordModel.path,
                InventoryRecordModel.normalized_path,
                InventoryRecordModel.status,
            ).execution_options(yield_per=5000)
        )
        checked = 0
        for record_id, path_text, normalized_path, status in rows:
            checked += 1
            if progress is not None and checked % 5000 == 0:
                progress(checked)
            if status == "unavailable" or normalized_path in seen_normalized_paths:
                continue
            path = Path(path_text)
            if not is_supported_media_path(path) or not _path_is_in_scanned_roots(
                path, scope.roots
            ):
                continue
            if _hidden_below_scanned_root(path, scope.roots):
                reasons.append((int(record_id), HIDDEN_OR_STAGING_FILE_REASON))
                continue
            absent.append((int(record_id), path))
        if progress is not None:
            progress(checked)
        # Discovery deliberately skips unreadable directories. Only project a stale row
        # when the exact formerly inventoried path is now absent, not merely unseen.
        reasons.extend(_absence_reasons(absent, scope.roots))
        self._look_again_for_unreached(scope, seen_normalized_paths)
        for start in range(0, len(reasons), 500):
            batch = dict(reasons[start : start + 500])
            models = {
                model.id: model
                for model in self._session.scalars(
                    select(InventoryRecordModel).where(InventoryRecordModel.id.in_(list(batch)))
                )
            }
            for record_id, reason in batch.items():
                model = models[record_id]
                model.status = "unavailable"
                self._clear_outside_change(model)
                model.error_message = reason
                _reset_current_identification(model, datetime.now(UTC))
        self._session.flush()
        return len(reasons)

    def _look_again_for_unreached(self, scope: OperationScope, seen: set[str]) -> None:
        """0.9.9: a file an earlier scan could not reach, whose folder answers now and does not
        hold it, is gone."""

        record = InventoryRecordModel
        absent = [
            (int(record_id), Path(path))
            for record_id, path, key in self._session.execute(
                select(record.id, record.path, record.normalized_path).where(
                    record.status == "unavailable",
                    func.coalesce(func.nullif(record.error_message, ""), UNREACHABLE_AT_SCAN_REASON)
                    == UNREACHABLE_AT_SCAN_REASON,
                )
            )
            if key not in seen
            and is_supported_media_path(Path(path))
            and _path_is_in_scanned_roots(Path(path), scope.roots)
        ]
        gone = [
            record_id
            for record_id, reason in _absence_reasons(absent, scope.roots)
            if reason == MISSING_FROM_SCAN_REASON
        ]
        for start in range(0, len(gone), 500):
            self._session.execute(
                update(record)
                .where(record.id.in_(gone[start : start + 500]))
                .values(error_message=MISSING_FROM_SCAN_REASON)
            )

    def mark_inspected(
        self,
        *,
        path: Path,
        status: str,
        error_message: str | None,
        title: str | None,
        artist: str | None,
        album: str | None,
        album_artist: str | None,
        track_number: int | None,
        track_total: int | None,
        disc_number: int | None,
        disc_total: int | None,
        year: int | None,
        date: str | None,
        genre: str | None,
        artwork_count: int,
        duration_seconds: float | None,
        bitrate: int | None,
        sample_rate: int | None,
        channels: int | None,
        composer: str | None = None,
        producer: str | None = None,
        publisher: str | None = None,
        header_duration_seconds: float | None = None,
        genres: Sequence[str] | None = None,
        playlist_audio_fields: Mapping[str, Any] | None = None,
        custom_tag_values: Mapping[str, tuple[str, ...]] | None = None,
        keep_duration: bool = False,
    ) -> None:
        model = self._model_for(path)
        if model is None:
            raise ValueError(f"Cannot inspect unknown path: {path}")
        if keep_duration and model.duration_seconds is not None:
            duration_seconds = model.duration_seconds
            header_duration_seconds = model.header_duration_seconds
        _apply_inspection(
            model,
            status=status,
            error_message=error_message,
            title=title,
            artist=artist,
            album=album,
            album_artist=album_artist,
            track_number=track_number,
            track_total=track_total,
            disc_number=disc_number,
            disc_total=disc_total,
            year=year,
            date=date,
            genre=genre,
            artwork_count=artwork_count,
            duration_seconds=duration_seconds,
            bitrate=bitrate,
            sample_rate=sample_rate,
            channels=channels,
            composer=composer,
            producer=producer,
            publisher=publisher,
            header_duration_seconds=header_duration_seconds,
            genres=genres,
            playlist_audio_fields=playlist_audio_fields,
        )
        if custom_tag_values is not None:
            store_custom_tag_snapshots(self._session, (_custom_snapshot(model, custom_tag_values),))

    def relocate_discovered_file(
        self,
        *,
        source_path: Path,
        target_path: Path,
        size_bytes: int,
        modified_time_ns: int,
        status: str,
        verified_previous: tuple[int, int] | None = None,
        hashes: tuple[str, str] | None = None,
        keep_review: bool = False,
    ) -> InventoryRecord:
        """Move one known inventory identity without creating an obsolete-path ghost row.

        0.7.73: a target held only by an unavailable record (a removed file's) is freed first
        (``_retire_unavailable_occupant``); a target held by an available record is refused.
        """

        source_normalized = normalize_path(source_path)
        target_normalized = normalize_path(target_path)
        model = self._model_for(source_path)
        if model is None:
            raise ValueError(f"Cannot relocate unknown path: {source_path}")
        if target_normalized != source_normalized:
            occupied = self._model_for(target_path)
            if (
                occupied is not None
                and occupied.id != model.id
                and not self._retire_unavailable_occupant(occupied)
            ):
                raise ValueError(f"Cannot relocate onto an existing inventory path: {target_path}")
        # 0.7.70: the path the record leaves resolves to it later (db.inventory_path_history).
        same_audio = (
            verified_previous == (model.size_bytes, model.modified_time_ns)
            and model.status != "unavailable"
        )
        _remember_path_left(self._session, model, target_normalized, reason="apply")
        if same_audio:
            current = self._project_tag_write(
                model, size_bytes, modified_time_ns, hashes, target=target_path
            )
            # A later withdrawal or rejection belongs to this recording, even across
            # a rename and its Undo. Never transfer an approval or revive stale research.
            if not (keep_review and current) or model.review_state == ReviewState.NOT_READY.value:
                model.candidate_count = 0
                model.review_state = ReviewState.NOT_READY.value
                model.unresolved_reason = None
            elif model.review_state == ReviewState.APPROVED.value:
                # Approved again before the Library caught up: the approval was for the values
                # before this change. Ask again, as for a song that kept its name.
                from beatneat.db.proposal_continuity import reopen

                reopen(self._session, model)
            model.playlist_audio_ready = False
        else:
            model.path = str(target_path)
            model.normalized_path = target_normalized
            model.filename = target_path.name
            model.size_bytes = size_bytes
            model.modified_time_ns = modified_time_ns
            self._clear_outside_change(model)
            _reset_current_identification(model, datetime.now(UTC))
        model.status = status
        self._session.flush()
        return _inventory_record(model)

    def project_review_write(
        self,
        *,
        path: Path,
        previous: tuple[int, int],
        size_bytes: int,
        modified_time_ns: int,
        inspection: InspectionResult,
        payload: dict[str, object],
        undo: object,
        hashes: tuple[str, str] | None = None,
    ) -> bool:
        """Project an independent verified edit without consuming a Review decision."""
        from beatneat.db.proposal_continuity import (
            PRIOR_REVIEW,
            approval_affected,
            reopen,
            restore_approval,
        )

        song = self._model_for(path)
        if song is None or song.status == "unavailable":
            return False
        exact = previous == (song.size_bytes, song.modified_time_ns)
        if not exact and song.review_state == ReviewState.NOT_READY.value:
            return False
        if exact:
            if not self._project_tag_write(song, size_bytes, modified_time_ns, hashes):
                # Research already belonged to different bytes before the receipt.
                song.current_identification_run_id = None
                song.candidate_count = 0
                song.review_state = ReviewState.NOT_READY.value
            restored = isinstance(undo, Mapping) and restore_approval(
                self._session, song, undo.get(PRIOR_REVIEW)
            )
            if (
                not restored
                and song.review_state == ReviewState.APPROVED.value
                and approval_affected(self._session, song, inspection.to_record())
            ):
                from beatneat.db.identification_carry import PRIOR_EVIDENCE

                evidence = payload.setdefault(PRIOR_EVIDENCE, {})
                if isinstance(evidence, dict):
                    evidence[PRIOR_REVIEW] = reopen(self._session, song)
                else:
                    raise ValueError("Invalid evidence for the previous approval.")
        else:
            _preserve_recording_check(song, changed=True, inspection=inspection)
            if song.review_state == ReviewState.APPROVED.value:
                reopen(self._session, song)
            song.size_bytes = size_bytes
            song.modified_time_ns = modified_time_ns
            self._clear_outside_change(song)
            _end_missed_change(song)
        song.playlist_audio_ready = False
        return True

    def project_unchanged_audio(
        self,
        *,
        path: Path,
        previous: tuple[int, int],
        size_bytes: int,
        modified_time_ns: int,
        expected_run_id: str | None = None,
        hashes: tuple[str, str] | None = None,
    ) -> bool:
        """Carry current evidence across a verified in-place write that preserves audio.

        Keep only facts already attached to the exact previous source. This never
        looks up a historical run to revive it, or transfers approval authority.
        """
        self._lock_projection()
        song = self._model_for(path)
        if (
            song is None
            or song.status != "ok"
            or song.unresolved_reason in RECORDING_CHECK_REASONS
            or song.review_state == ReviewState.APPROVED.value
            or (song.size_bytes, song.modified_time_ns) != previous
            or song.current_fingerprint_id is None
        ):
            return False
        run_id = song.current_identification_run_id
        if expected_run_id is not None and (
            run_id != expected_run_id or song.review_state != ReviewState.REQUIRED.value
        ):
            return False
        if run_id is None and (
            song.review_state == ReviewState.REQUIRED.value or song.candidate_count
        ):
            return False
        if not self._project_tag_write(
            song, size_bytes, modified_time_ns, hashes, require_fingerprint=True
        ):
            return False
        self._session.flush()
        return True

    def project_committed_file(
        self,
        *,
        source_path: Path,
        target_path: Path,
        size_bytes: int,
        modified_time_ns: int,
        status: str,
        verified_previous: tuple[int, int] | None = None,
        hashes: tuple[str, str] | None = None,
        keep_review: bool = False,
    ) -> InventoryRecord:
        """Project a verified commit, absorbing only an unprocessed rescan observation.

        A rescan can discover the committed target after the filesystem write but before
        restart recovery projects the durable transaction.  That target row is safe to
        replace only while it has no fingerprint, identification, candidate, or Review
        authority of its own.  Anything richer still fails closed.
        """

        source = self._model_for(source_path)
        if source is None:
            raise ValueError(f"Cannot project an unknown source path: {source_path}")
        occupied = self._model_for(target_path)
        if (
            occupied is not None
            and occupied.id != source.id
            and occupied.status == "unavailable"
            and self._retire_unavailable_occupant(occupied)
        ):
            # 0.7.73: the target was a removed file's path (a duplicate copy moved to
            # recoverable storage). Its record keeps that removal's evidence under a retired
            # key, and the committed file's own record moves there as for any free path.
            # Before, the removed file's record was promoted to hold the written file and the
            # written file's own record (its research and decisions) was retired instead.
            occupied = None
        if occupied is not None and occupied.id != source.id:
            is_unprocessed_observation = (
                occupied.current_fingerprint_id is None
                and occupied.current_identification_run_id is None
                and occupied.fingerprint_state == FingerprintState.NOT_STARTED.value
                and occupied.identification_state == IdentificationState.NOT_STARTED.value
                and occupied.review_state == ReviewState.NOT_READY.value
                and occupied.candidate_count == 0
            )
            if not is_unprocessed_observation:
                raise ValueError(f"Cannot project onto an analyzed inventory path: {target_path}")
            # Inventory history is intentionally immutable and may still reference either
            # row even when its current pipeline counters are empty. Keep the former source
            # as an unavailable historical identity and promote the observed target in place.
            self.mark_source_unavailable(
                path=source_path,
                reason=f"Superseded by committed transaction target: {target_path}",
            )
            # 0.7.70: the source's path and its reviewer decisions follow the file to the
            # promoted row.
            from beatneat.db.inventory_path_history import record_path_left
            from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository

            record_path_left(
                self._session,
                inventory_record_id=occupied.id,
                path=source.path,
                reason="superseded_row",
            )
            ReviewerDecisionRepository(self._session).carry(
                from_record_id=source.id, to_record_id=occupied.id
            )
            # 0.8.15: and so do its cover facts (marked stale when the written file's
            # identity differs from the one they were read from; read again after the write).
            from beatneat.db.cover_facts_repository import carry_in_session

            carry_in_session(self._session, from_record_id=source.id, to_record_id=occupied.id)
            return self.relocate_discovered_file(
                source_path=target_path,
                target_path=target_path,
                size_bytes=size_bytes,
                modified_time_ns=modified_time_ns,
                status=status,
            )
        return self.relocate_discovered_file(
            source_path=source_path,
            target_path=target_path,
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            status=status,
            verified_previous=verified_previous,
            hashes=hashes,
            keep_review=keep_review,
        )

    def get_by_ids(self, record_ids: Sequence[int]) -> dict[int, InventoryRecord]:
        """Records by id, in chunked reads (0.8.13, part X: the marked covers' files)."""

        wanted = sorted({int(value) for value in record_ids})
        found: dict[int, InventoryRecord] = {}
        for start in range(0, len(wanted), 500):
            for model in self._session.scalars(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.id.in_(wanted[start : start + 500])
                )
            ):
                found[int(model.id)] = _inventory_record(model)
        return found

    def identification_of(
        self, path: Path, *, previous: tuple[int, int]
    ) -> tuple[str, datetime | None] | None:
        """Only carry the identification of the journal's exact input snapshot."""

        self._lock_projection()
        model = self._model_for(path)
        if model is None or (model.size_bytes, model.modified_time_ns) != previous:
            return None
        return str(model.identification_state), model.identified_at

    def carry_identification(
        self, path: Path, *, state: str, identified_at: datetime | None
    ) -> bool:
        """Keep a settled identification through a write's projection (0.8.13, part X).

        Called after ``project_committed_file`` reset the record for the written bytes: the
        state is ``identified`` after the Apply of an approval and the state before the write
        otherwise (``db.identification_carry``). Only a record with no current research run and
        no candidates takes it; anything else is left as it is. Returns whether it was set.
        """

        if state not in SETTLED_IDENTIFICATION_STATES:
            raise ValueError("Only an identified, ambiguous or unresolved state is carried.")
        model = self._model_for(path)
        if (
            model is None
            or model.status == "unavailable"
            or model.current_identification_run_id is not None
            or int(model.candidate_count or 0) != 0
        ):
            return False
        model.identification_state = state
        model.identified_at = (
            None
            if identified_at is None
            else identified_at.replace(tzinfo=UTC)
            if identified_at.tzinfo is None
            else identified_at.astimezone(UTC)
        )
        self._session.flush()
        return True

    def recover_filename_location(
        self,
        *,
        source_path: Path,
        target_path: Path,
        original_id: int,
        original_status: str,
        size_bytes: int,
        modified_time_ns: int,
        previous: tuple[int, int],
        inspect_changed: Callable[[Path], InspectionResult],
    ) -> None:
        """Reunite an exact recovered file with its row after an intervening scan."""
        old = self._model_for(source_path)
        new = self._model_for(target_path)
        if new is not None and new.id == original_id:
            old = new
        if old is None or old.id != original_id:
            raise ValueError("The Rename's original Library record changed.")
        if new is not None and new.id != old.id and new.status != "unavailable":
            if (new.size_bytes, new.modified_time_ns) != (size_bytes, modified_time_ns):
                raise ValueError("The new Library row no longer matches the renamed file.")
            self.mark_source_unavailable(
                path=target_path, reason="Scan of a file now reunited with its Rename record."
            )
        if old.status == "unavailable" and original_status != "unavailable":
            old.status = original_status
            old.error_message = None
        self.relocate_filename_only(
            source_path=Path(old.path),
            target_path=target_path,
            size_bytes=size_bytes,
            modified_time_ns=modified_time_ns,
            previous=previous,
            inspect_changed=inspect_changed,
        )

    def relocate_filename_only(
        self,
        *,
        source_path: Path,
        target_path: Path,
        size_bytes: int,
        modified_time_ns: int,
        previous: tuple[int, int] | None = None,
        inspect_changed: Callable[[Path], InspectionResult] | None = None,
    ) -> InventoryRecord:
        """Relocate unchanged bytes while preserving reusable analysis evidence.

        0.7.73: a target held only by an unavailable record (a removed file's) is freed first
        (``_retire_unavailable_occupant``); a target held by an available record is refused.
        """

        self._lock_projection()
        source_normalized = normalize_path(source_path)
        target_normalized = normalize_path(target_path)
        model = self._model_for(source_path)
        if model is None:
            raise ValueError(f"Cannot rename unknown path: {source_path}")
        if target_normalized != source_normalized:
            occupied = self._model_for(target_path)
            if (
                occupied is not None
                and occupied.id != model.id
                and not self._retire_unavailable_occupant(occupied)
            ):
                raise ValueError(f"Cannot rename onto an existing inventory path: {target_path}")
        from beatneat.db.file_comparisons import carry_path

        _remember_path_left(self._session, model, target_normalized, reason="filename_rename")
        carry_path(self._session, model.id, source_normalized, target_normalized)
        facts = None
        if (model.size_bytes, model.modified_time_ns) == (
            previous or (size_bytes, modified_time_ns)
        ) and (model.path, model.size_bytes, model.modified_time_ns) != (
            str(target_path),
            size_bytes,
            modified_time_ns,
        ):
            from beatneat.db.proposal_continuity import move_current_run

            facts = SoundFacts.capture(self._session, model, rename=True)
            move_current_run(self._session, model, size_bytes, modified_time_ns)
        _end_missed_change(model)
        model.path = str(target_path)
        model.normalized_path = target_normalized
        model.filename = target_path.name
        # Check the old length and approval before replacing the inspection and
        # reopening Review. An ordinary move preserves any existing warning as is.
        if (model.size_bytes, model.modified_time_ns) != (
            previous or (size_bytes, modified_time_ns)
        ):
            inspection = inspect_changed(target_path) if inspect_changed else None
            _preserve_recording_check(model, changed=True, inspection=inspection)
            model.playlist_audio_ready = False
            if inspection is not None:
                _apply_inspection(model, **inspection.to_record())
        model.size_bytes = size_bytes
        model.modified_time_ns = modified_time_ns
        self._clear_outside_change(model)
        if model.review_state == ReviewState.APPROVED.value and (
            model.unresolved_reason in RECORDING_CHECK_REASONS
        ):
            from beatneat.db.proposal_continuity import reopen

            reopen(self._session, model)
        if facts is not None:
            facts.restore(self._session, model)
        self._session.flush()
        return _inventory_record(model)

    def get_by_path(self, path: Path, *, with_applied: bool = False) -> InventoryRecord | None:
        """One record by path; ``with_applied`` (0.8.10) also reads whether one of its
        candidates was applied (one more query: the Library's row and ``library.inventory.get``
        ask for it; the many internal callers, such as the duplicate audit's thousands of reads,
        do not)."""

        model = self._model_for(path)
        if model is None:
            return None
        record = _inventory_record(model)
        return _with_applied(self._session, [record])[0] if with_applied else record

    def get_by_paths(self, paths: Sequence[Path]) -> list[InventoryRecord | None]:
        """The record of each of ``paths``, or None where the Library has none. A few hundred at
        a time are read together: one by one took ten times as long (0.9.10)."""

        names = [normalize_path(path) for path in paths]
        record, found = InventoryRecordModel, {}
        for some in batched(dict.fromkeys(names), 500):
            models = self._session.scalars(select(record).where(record.normalized_path.in_(some)))
            found.update({model.normalized_path: _inventory_record(model) for model in models})
        return [found.get(name) for name in names]

    def rename_destination_with_previous_albums(
        self, path: Path, folder: Path
    ) -> tuple[InventoryRecord | None, set[tuple[str | None, str | None, str | None]]]:
        """Read a destination and the albums that left a cover's folder in one statement.

        The range uses ix_inventory_path_history_path, as in left_folder. Only direct
        neighbours count. A rename in place and a song that came back both tell us
        nothing new. The history is a hint for the preview, never a reason to refuse.
        """
        from beatneat.db.inventory_path_history import inventory_path_history

        start = normalize_path(folder).rstrip(os.sep) + os.sep
        stop = start[:-1] + chr(ord(os.sep) + 1)
        old = inventory_path_history.c
        song = aliased(InventoryRecordModel)
        previous = (
            select(song.album_artist, song.artist, song.album)
            .select_from(inventory_path_history)
            .join(song, song.id == old.inventory_record_id)
            .where(
                old.normalized_path >= start,
                old.normalized_path < stop,
                func.instr(func.substr(old.normalized_path, len(start) + 1), os.sep) == 0,
                song.status != "unavailable",
                or_(
                    song.normalized_path < start,
                    song.normalized_path >= stop,
                    func.instr(func.substr(song.normalized_path, len(start) + 1), os.sep) > 0,
                ),
            )
            .distinct()
            .subquery()
        )
        # A vacant target must still return the previous albums. A folder without
        # previous songs must still return the occupant.
        target = select(literal(normalize_path(path)).label("path")).subquery()
        rows = self._session.execute(
            select(
                InventoryRecordModel, previous.c.album_artist, previous.c.artist, previous.c.album
            )
            .select_from(target)
            .outerjoin(InventoryRecordModel, InventoryRecordModel.normalized_path == target.c.path)
            .outerjoin(previous, true())
        )
        record = None
        albums = set()
        for model, album_artist, artist, album in rows:
            if model is not None and record is None:
                record = _inventory_record(model)
            if album:
                albums.add((album_artist, artist, album))
        return record, albums

    def _retire_unavailable_occupant(self, occupied: InventoryRecordModel) -> bool:
        """Free a path an unavailable record holds, keeping the record (0.7.73).

        Example (0.7.71): ``library.duplicates.remove.execute`` moved "Sonny Rollins - St.
        Thomas.mp3" to managed recovery and kept its same-folder copy "... - Copy(1).mp3"; the
        removed file's record stays, unavailable, as that removal's evidence. Renaming the kept
        copy onto the freed name then failed (``library.rename.execute`` HTTP 500: "Cannot
        rename onto an existing inventory path"). Now the unavailable record moves to a retired
        key (``retired_path_key``: its path plus ``RETIRED_PATH_KEY_MARKER`` and its id, never
        a file's path) with its id, path, status, message, history and decisions unchanged,
        and ``inventory_path_history`` remembers that it left the path. A restore of that
        removal finds it again there (``retired_record_for``). Returns False, and changes
        nothing, for an available record: a path another current file holds is never taken.
        """

        if occupied.status != "unavailable":
            return False
        retired = retired_path_key(occupied.normalized_path, occupied.id)
        _remember_path_left(self._session, occupied, retired, reason="superseded_row")
        occupied.normalized_path = retired
        self._session.flush()
        return True

    def retired_record_for(self, path: Path) -> InventoryRecord | None:
        """The newest unavailable record retired from ``path`` (``_retire_unavailable_occupant``),
        or None (0.7.73)."""

        model = self._retired_model_for(path)
        return None if model is None else _inventory_record(model)

    def _retired_model_for(self, path: Path) -> InventoryRecordModel | None:
        prefix = normalize_path(path) + RETIRED_PATH_KEY_MARKER
        return self._session.scalar(
            select(InventoryRecordModel)
            .where(
                func.substr(InventoryRecordModel.normalized_path, 1, len(prefix)) == prefix,
                InventoryRecordModel.status == "unavailable",
            )
            .order_by(InventoryRecordModel.id.desc())
            .limit(1)
        )

    def restore_retired_record(self, *, path: Path) -> InventoryRecord | None:
        """Give a retired record its path back, for a restore of its removed file (0.7.73).

        Only while no other record holds the path; returns None when there is no retired record.
        """

        model = self._retired_model_for(path)
        if model is None:
            return None
        occupied = self._model_for(path)
        if occupied is not None and occupied.id != model.id:
            raise ValueError(f"Another inventory record holds the path: {path}")
        model.normalized_path = normalize_path(path)
        model.path = str(path)
        model.filename = path.name
        self._session.flush()
        return _inventory_record(model)

    def count_artist_spellings(self, *names: str) -> dict[str, int]:
        """How many library files carry each exact artist credit, letter case and the ways to write
        an accent aside (0.7.9)."""

        cleaned_names = list(
            dict.fromkeys(cleaned for name in names if (cleaned := (name or "").strip()))
        )
        if not cleaned_names:
            return {}
        # 0.7.94 (part A, F3): one query over the expression index ix_inventory_artist_lower
        # (migration 0075) instead of one full scan per name (2 x 264 ms in production).
        # 0.9.12: that index knows the letters A to Z alone, so it is asked for each usual way to
        # write a name, and the key they share adds them up.
        lowered = sorted({way for name in cleaned_names for way in written_ways(name)})
        found: Counter[str] = Counter()
        for artist, total in self._session.execute(
            select(InventoryRecordModel.artist, func.count())
            .where(
                func.lower(InventoryRecordModel.artist).in_(lowered),
                *library_files(self._session, intake=True),
            )
            .group_by(InventoryRecordModel.artist)
        ):
            found[credit_key(artist or "")] += int(total)
        return {name: found[credit_key(name)] for name in cleaned_names}

    def list_by_directory(self, directory: Path, *, limit: int = 500) -> list[InventoryRecord]:
        """Records directly inside one folder (not its subfolders), at most ``limit``."""

        prefix = normalize_path(directory).rstrip("\\/") + os.sep
        # 0.7.94 (part A, F3): a range on the unique (BINARY) index of normalized_path instead
        # of LIKE, which SQLite cannot serve from an index (a full scan per folder). Every key
        # under the folder starts with the prefix, which ends with the separator: the range
        # ends at the separator's successor.
        upper = prefix[:-1] + chr(ord(prefix[-1]) + 1)
        models = self._session.scalars(
            select(InventoryRecordModel)
            .where(
                InventoryRecordModel.normalized_path >= prefix,
                InventoryRecordModel.normalized_path < upper,
            )
            .limit(limit * 4)
        ).all()
        return [
            _inventory_record(model)
            for model in models
            if os.sep not in model.normalized_path[len(prefix) :]
        ][:limit]

    def save_audio_integrity_if_current(
        self,
        *,
        inventory_record_id: int,
        expected_size_bytes: int,
        expected_modified_time_ns: int,
        state: str,
        summary: str,
        findings_document: str,
        audit_version: str,
        checked_at: datetime,
    ) -> bool:
        """Persist an audit only when its exact inventory snapshot is still current."""

        if state not in {"pass", "attention", "fail"}:
            raise ValueError("Audio-integrity state is invalid.")
        if not summary or len(summary) > 1000:
            raise ValueError("Audio-integrity summary must contain 1-1000 characters.")
        if not 2 <= len(findings_document) <= 65_536:
            raise ValueError("Audio-integrity findings document has an invalid size.")
        decoded = json.loads(findings_document)
        if not isinstance(decoded, list) or len(decoded) > 100:
            raise ValueError("Audio-integrity findings must be a bounded JSON list.")
        if not audit_version or len(audit_version) > 32:
            raise ValueError("Audio-integrity audit version is invalid.")
        updated = self._session.connection().execute(
            update(InventoryRecordModel)
            .where(
                InventoryRecordModel.id == inventory_record_id,
                InventoryRecordModel.size_bytes == expected_size_bytes,
                InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
            )
            .values(
                audio_integrity_state=state,
                audio_integrity_summary=summary,
                audio_integrity_findings=findings_document,
                audio_integrity_version=audit_version,
                audio_integrity_checked_at=checked_at,
            )
        )
        if updated.rowcount not in (0, 1):
            raise RuntimeError("Audio-integrity audit updated an unexpected row count.")
        return updated.rowcount == 1

    def forget_failed_audio_integrity_if_current(
        self,
        *,
        inventory_record_id: int,
        expected_size_bytes: int,
        expected_modified_time_ns: int,
    ) -> bool:
        """0.8.64: set a failed saved audit of this exact snapshot back to not checked, so the
        next audit pass reads the file again (a repair's Keep both copies: a check saved from a
        read that failed is no verdict). False when the row knows another snapshot, or its saved
        audit is not a failure (a clean one stays)."""

        updated = self._session.connection().execute(
            update(InventoryRecordModel)
            .where(
                InventoryRecordModel.id == inventory_record_id,
                InventoryRecordModel.size_bytes == expected_size_bytes,
                InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
                InventoryRecordModel.audio_integrity_state == "fail",
            )
            .values(
                audio_integrity_state="not_checked",
                audio_integrity_summary=None,
                audio_integrity_findings=None,
                audio_integrity_version=None,
                audio_integrity_checked_at=None,
            )
        )
        if updated.rowcount not in (0, 1):
            raise RuntimeError("Audio-integrity reset updated an unexpected row count.")
        return updated.rowcount == 1

    def mark_fingerprint_running(self, path: Path) -> InventoryRecord:
        """Persist that local fingerprint generation has begun."""
        model = self._require_inventory_model(path)
        model.fingerprint_state = FingerprintState.RUNNING.value
        if (
            model.review_state == ReviewState.NOT_READY.value
            and model.unresolved_reason not in RECORDING_CHECK_REASONS
        ):
            model.unresolved_reason = None
        self._session.flush()
        return _inventory_record(model)

    def mark_fingerprint_ready(
        self, path: Path, *, fingerprint: str, duration_seconds: float
    ) -> InventoryRecord:
        """Persist validated fingerprint output without claiming a provider match."""
        model = self._require_inventory_model(path)
        model.fingerprint_state = FingerprintState.READY.value
        model.fingerprint = fingerprint
        model.fingerprint_duration_seconds = duration_seconds
        model.fingerprinted_at = datetime.now(UTC)
        model.identification_state = IdentificationState.NOT_STARTED.value
        model.confidence_score = None
        model.review_state = ReviewState.NOT_READY.value
        model.unresolved_reason = None
        model.candidate_count = 0
        self._session.flush()
        return _inventory_record(model)

    def mark_fingerprint_blocked(
        self, path: Path, *, reason: str, expected: InventoryRecord | None = None
    ) -> InventoryRecord:
        """Only block the snapshot for which the prerequisite was checked."""
        if expected is not None:
            self._lock_projection()
            current = _inventory_record(self._require_inventory_model(path))
            if current != expected:
                return current
        return self._mark_fingerprint_terminal(
            path, fingerprint_state=FingerprintState.BLOCKED, reason=reason
        )

    def mark_fingerprint_failed(self, path: Path, *, reason: str) -> InventoryRecord:
        """Persist an attempted local fingerprint failure."""
        return self._mark_fingerprint_terminal(
            path, fingerprint_state=FingerprintState.FAILED, reason=reason
        )

    def mark_fingerprint_failed_if_current(
        self,
        path: Path,
        *,
        expected_size_bytes: int,
        expected_modified_time_ns: int,
        reason: str,
        engine_version: int | None = None,
        failure_kind: str | None = None,
        decoded_share: float | None = None,
    ) -> InventoryRecord:
        """Fail only the source snapshot that owns the running fingerprint claim.

        0.8.x (unreleased; part Y): ``engine_version`` (the fingerprint chain's generation),
        ``failure_kind`` (``domain/unreadable_audio``) and ``decoded_share`` are recorded with
        the failure (migration 0090)."""
        model = self._require_inventory_model(path)
        timestamp = datetime.now(UTC)
        from beatneat.db.proposal_continuity import has_live_proposal

        keep = model.unresolved_reason == LOOKING_UP or has_live_proposal(self._session, model)
        failed = self._session.connection().execute(
            update(InventoryRecordModel)
            .where(
                InventoryRecordModel.id == model.id,
                InventoryRecordModel.size_bytes == expected_size_bytes,
                InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
                InventoryRecordModel.fingerprint_state == FingerprintState.RUNNING.value,
            )
            .values(
                current_fingerprint_id=None,
                fingerprint_state=FingerprintState.FAILED.value,
                fingerprint_stored=None,
                fingerprint_shared=False,
                fingerprint_duration_seconds=None,
                fingerprinted_at=None,
                **(
                    {}
                    if keep
                    else dict(
                        current_identification_run_id=None,
                        provider_lookup_state="not_started",
                        identification_state=IdentificationState.BLOCKED.value,
                        confidence_score=None,
                        recording_confidence_band="unmatched",
                        release_confidence_score=None,
                        release_confidence_band="unmatched",
                        review_state=ReviewState.NOT_READY.value,
                        unresolved_reason=reason,
                        candidate_count=0,
                        identified_at=None,
                    )
                ),
                pipeline_updated_at=timestamp,
                fingerprint_engine_version=engine_version,
                fingerprint_failure_kind=failure_kind,
                fingerprint_decoded_share=decoded_share,
            )
        )
        self._session.expire(model)
        if failed.rowcount not in (0, 1):
            raise RuntimeError("Fingerprint failure claim updated an unexpected row count.")
        return _inventory_record(model)

    def count(
        self,
        *,
        inventory_filter: InventoryFilter | None = None,
        review_state: ReviewState | None = None,
    ) -> int:
        query = select(func.count(InventoryRecordModel.id))
        filter_expression = _inventory_filter_expression(
            inventory_filter, self._read_recent_filter(inventory_filter)
        )
        if filter_expression is not None:
            query = query.where(filter_expression)
        if review_state is not None:
            if not isinstance(review_state, ReviewState):
                raise TypeError("Review-state counts require a typed ReviewState value.")
            query = query.where(InventoryRecordModel.review_state == review_state.value)
        return self._session.scalar(query) or 0

    def count_level(self, *, inventory_filter: InventoryFilter, level: str) -> int:
        """0.8.61: the albums (``album_key``) or artists (``artist_key``) among the filter's
        tracks: what an Analytics album or artist chart counted in the bars it opens."""

        if level not in {"albums", "artists"}:
            return self.count(inventory_filter=inventory_filter)
        key = album_key if level == "albums" else artist_key
        query = select(func.count(distinct(key(InventoryRecordModel))))
        filter_expression = _inventory_filter_expression(
            inventory_filter, self._read_recent_filter(inventory_filter)
        )
        if filter_expression is not None:
            query = query.where(filter_expression)
        return self._session.scalar(query) or 0

    def count_review_state(self, review_state: ReviewState) -> int:
        """Count current inventory rows in one typed human-review state."""

        if not isinstance(review_state, ReviewState):
            raise TypeError("Review-state counts require a typed ReviewState value.")
        query = select(func.count(InventoryRecordModel.id)).where(
            InventoryRecordModel.review_state == review_state.value
        )
        return self._session.scalar(query) or 0

    def track_view_counts(self, inventory_filter: InventoryFilter) -> LibraryTrackViewCounts:
        """Count each built-in view over the same current roots and explicit files, and within
        the filters that stay on when a view is chosen (0.9.11: a view lists what it says)."""

        within = replace(inventory_filter, browse=replace(inventory_filter.browse, view="all"))
        condition = _inventory_filter_expression(within)
        needs = _indexed_track_needs(inventory_filter)
        recent = _read_recent_track_window(self._session, inventory_filter.browse)
        views = _track_view_expressions(needs)
        statement = select(
            func.count(InventoryRecordModel.id),
            func.count().filter(views["needs_attention"]),
            func.count().filter(views["ready_to_review"]),
            func.count().filter(_recent_change_expression(recent)),
            func.count().filter(views["no_cover"]),
            func.count().filter(views["lossless"]),
        ).where(*(() if condition is None else (condition,)))
        total, attention, ready, changed, no_cover, lossless = self._session.execute(
            statement
        ).one()
        return LibraryTrackViewCounts(total, attention, ready, changed, no_cover, lossless)

    def _read_recent_filter(
        self, inventory_filter: InventoryFilter | None
    ) -> _RecentTrackWindow | None:
        if inventory_filter is None or inventory_filter.browse.view != "recently_changed":
            return None
        return _read_recent_track_window(self._session, inventory_filter.browse)

    def filter_expression(self, inventory_filter: InventoryFilter) -> ColumnElement[bool] | None:
        """Use the same Library predicates in another indexed selection."""
        return _inventory_filter_expression(
            inventory_filter, self._read_recent_filter(inventory_filter)
        )

    def pipeline_summary(
        self, *, inventory_filter: InventoryFilter | None = None
    ) -> InventoryPipelineSummary:
        """Return an exhaustive current-state partition plus fingerprint health counts."""

        return self.pipeline_counts(inventory_filter=inventory_filter).summary

    def pipeline_counts(
        self, *, inventory_filter: InventoryFilter | None = None, remember: bool = False
    ) -> InventoryPipelineCounts:
        """The pipeline summary, the fingerprint health counts and the Library header's
        ready-to-identify and identified counts, in one scan of the scoped inventory (0.8.10
        part L; before, the summary took two scans and each further count one).

        0.8.33 (part RA): with ``remember`` (a session that writes nothing: the desktop's
        summary) they are remembered per database and filter under the inventory and
        identification change generations (``db/data_generations``, bumped by triggers in every
        writer's transaction): while neither moved, the counts are not read again (a grouped read
        of every inventory row, about 1.4 s on production, on every Review visit). A writing
        session never remembers: its rolled-back counters could come back with other rows."""

        generations = _counted_generations(self._session) if remember else None
        key = None if generations is None else _pipeline_counts_key(inventory_filter, generations)
        engine = self._session.get_bind()
        if key is not None:
            with _PIPELINE_COUNTS_LOCK:
                remembered = _PIPELINE_COUNTS.get(engine, {}).get(key)
            if remembered is not None:
                return remembered
        counts = self._read_pipeline_counts(inventory_filter)
        if key is not None:
            with _PIPELINE_COUNTS_LOCK, suppress(TypeError):
                entries = _PIPELINE_COUNTS.setdefault(engine, {})
                entries[key] = counts
                while len(entries) > _PIPELINE_COUNTS_KEPT:
                    del entries[next(iter(entries))]
        return counts

    def remembered_pipeline_counts(
        self, *, inventory_filter: InventoryFilter | None = None
    ) -> InventoryPipelineCounts | None:
        """The counts ``pipeline_counts(remember=True)`` remembered for this filter while the
        change generations have not moved since, else None (nothing is read but the
        generations). 0.8.33: the Library's track count of its scope reuses the summary's."""

        generations = _counted_generations(self._session)
        key = None if generations is None else _pipeline_counts_key(inventory_filter, generations)
        if key is None:
            return None
        with _PIPELINE_COUNTS_LOCK:
            return _PIPELINE_COUNTS.get(self._session.get_bind(), {}).get(key)

    def _read_pipeline_counts(
        self, inventory_filter: InventoryFilter | None
    ) -> InventoryPipelineCounts:
        outcome = pipeline_outcome(self._session)
        filter_expression = _inventory_filter_expression(
            inventory_filter, self._read_recent_filter(inventory_filter)
        )

        def tally(condition: ColumnElement[bool]) -> Any:
            return func.sum(case((condition, 1), else_=0))

        fingerprint_ready_condition = (
            InventoryRecordModel.fingerprint_state == FingerprintState.READY.value
        )
        query = select(
            outcome,
            func.count(InventoryRecordModel.id),
            tally(fingerprint_ready_condition),
            tally(_unfinished_fingerprint()),
            tally(
                InventoryRecordModel.fingerprint_state.in_(
                    (FingerprintState.BLOCKED.value, FingerprintState.FAILED.value)
                )
            ),
            tally(
                and_(
                    fingerprint_ready_condition,
                    InventoryRecordModel.identification_state
                    == IdentificationState.NOT_STARTED.value,
                )
            ),
            tally(
                InventoryRecordModel.identification_state == IdentificationState.IDENTIFIED.value
            ),
        ).group_by(outcome)
        if filter_expression is not None:
            query = query.where(filter_expression)
        grouped: dict[str, int] = {}
        fingerprint_ready = fingerprint_attention = ready_to_identify = identified = 0
        unfinished = 0
        for name, count, ready, waiting, attention, ready_identify, done in self._session.execute(
            query
        ):
            unfinished += int(waiting or 0)
            grouped[str(name)] = int(count)
            fingerprint_ready += int(ready or 0)
            fingerprint_attention += int(attention or 0)
            ready_to_identify += int(ready_identify or 0)
            identified += int(done or 0)
        summary = InventoryPipelineSummary(
            total=sum(grouped.values()),
            applied=grouped.get("applied", 0),
            approved=grouped.get("approved", 0),
            review=grouped.get("review", 0),
            attention=grouped.get("attention", 0),
            preparing=grouped.get("preparing", 0),
            no_changes=grouped.get("no_changes", 0),
            fingerprint_ready=fingerprint_ready,
            fingerprint_attention=fingerprint_attention,
        )
        if summary.accounted != summary.total:
            raise RuntimeError("Inventory pipeline summary did not reconcile to its scope total.")
        return InventoryPipelineCounts(
            summary=summary,
            ready_to_identify=ready_to_identify,
            identified=identified,
            not_fingerprinted=unfinished,
        )

    def list_page(
        self,
        *,
        limit: int,
        offset: int,
        sort_column: int = 0,
        descending: bool = False,
        inventory_filter: InventoryFilter | None = None,
        between_chunks: Callable[[], object] | None = None,
        include_needs: bool = False,
    ) -> list[InventoryRecord]:
        """Return one deterministic page using an allowlisted visible-column sort.

        0.8.34 (part SA): ``between_chunks`` (a worker yielding the interpreter lock) runs after
        each chunk of the page's records."""
        sort_expression = _inventory_sort_expression(sort_column, inventory_filter)
        primary_order = desc(sort_expression) if descending else sort_expression
        query = select(InventoryRecordModel)
        recent = self._read_recent_filter(inventory_filter)
        filter_expression = _inventory_filter_expression(inventory_filter, recent)
        if filter_expression is not None:
            query = query.where(filter_expression)
        query = _order_inventory_page(query, primary_order, recent).limit(limit).offset(offset)
        records = _read_inventory_records(self._session, query, between_chunks)
        records = _with_recent_change(_with_applied(self._session, records), recent)
        if include_needs:
            return self._read_page_needs(records, inventory_filter, between_chunks=between_chunks)
        return records

    def processing_paths(
        self,
        inventory_filter: InventoryFilter,
        *,
        between_chunks: Callable[[], object] | None = None,
    ) -> tuple[Path, ...]:
        """Read just the path column, in the same order as the default Library page."""
        recent = self._read_recent_filter(inventory_filter)
        query = select(InventoryRecordModel.path)
        condition = _inventory_filter_expression(inventory_filter, recent)
        if condition is not None:
            query = query.where(condition)
        primary = _inventory_sort_expression(0, inventory_filter)
        query = _order_inventory_page(query, primary, recent)
        paths: list[Path] = []
        for batch in self._session.scalars(query.execution_options(yield_per=2000)).partitions():
            paths.extend(Path(path) for path in batch)
            if between_chunks is not None:
                between_chunks()
        return tuple(paths)

    def page_ids(
        self,
        *,
        limit: int,
        offset: int = 0,
        sort_column: int = 0,
        descending: bool = False,
        inventory_filter: InventoryFilter | None = None,
    ) -> list[int]:
        """0.8.64 (review T1011e): one page's ids in ``list_page``'s order, without the rows (a
        Library view checks the rows it shows above a bounded read against them)."""

        if limit <= 0:
            return []
        sort_expression = _inventory_sort_expression(sort_column, inventory_filter)
        primary_order = desc(sort_expression) if descending else sort_expression
        query = select(InventoryRecordModel.id)
        recent = self._read_recent_filter(inventory_filter)
        filter_expression = _inventory_filter_expression(inventory_filter, recent)
        if filter_expression is not None:
            query = query.where(filter_expression)
        query = _order_inventory_page(query, primary_order, recent).limit(limit).offset(offset)
        return [int(value) for value in self._session.scalars(query)]

    def list_rows(
        self,
        record_ids: Sequence[int],
        *,
        inventory_filter: InventoryFilter | None = None,
        include_needs: bool = False,
    ) -> list[InventoryRecord]:
        """0.8.64 (review T1011f): these rows as ``list_page`` gives them (applied, a recent
        change, the needs), in the order of ``record_ids``, read by id in chunks; an id no
        longer in the Library is left out. A Library view reads only the rows it doesn't show
        when rows were added or moved above a bounded read, not every row above it."""

        wanted = list(dict.fromkeys(int(value) for value in record_ids))
        recent = self._read_recent_filter(inventory_filter)
        found: dict[int, InventoryRecord] = {}
        for start in range(0, len(wanted), 500):
            query = select(InventoryRecordModel).where(
                InventoryRecordModel.id.in_(wanted[start : start + 500])
            )
            records = _read_inventory_records(self._session, query, None)
            records = _with_recent_change(_with_applied(self._session, records), recent)
            if include_needs:
                records = self._read_page_needs(records, inventory_filter)
            found.update((record.id, record) for record in records)
        return [found[record_id] for record_id in wanted if record_id in found]

    def count_and_page(
        self,
        *,
        limit: int,
        sort_column: int = 0,
        descending: bool = False,
        inventory_filter: InventoryFilter | None = None,
        between_chunks: Callable[[], object] | None = None,
        include_needs: bool = False,
    ) -> tuple[int, list[InventoryRecord]]:
        """The filter's count and its first page, read in one scan (0.8.10).

        ``count`` then ``list_page`` scanned the inventory twice, and a page ordered by an
        indexed column walked that index row by row when the filter kept few rows (a filtered
        first page took 1-2.6 s on a production-size library). Here the matching rows' ids,
        their sort key and the count (a window over every matching row) come from one table
        scan, then the page's rows are read by id. The order is ``list_page``'s.
        ``between_chunks``: as ``list_page``'s (0.8.34).
        """

        if sort_column in _INDEXED_SORT_COLUMNS and _keeps_every_current_row(inventory_filter):
            # The whole current library in file-name order (the Library's default view): the
            # index walk stops after one page, so the count and that page are cheaper apart.
            return (
                self.count(inventory_filter=inventory_filter),
                self.list_page(
                    limit=limit,
                    offset=0,
                    sort_column=sort_column,
                    descending=descending,
                    inventory_filter=inventory_filter,
                    between_chunks=between_chunks,
                    include_needs=include_needs,
                ),
            )
        sort_expression = _inventory_sort_expression(sort_column, inventory_filter)
        if sort_column in _INDEXED_SORT_COLUMNS:
            # The same order without the index (one scan and a sort of the matching rows).
            sort_expression = sort_expression.concat("")
        primary_order = desc(sort_expression) if descending else sort_expression
        query = select(InventoryRecordModel.id, func.count().over().label("total"))
        recent = self._read_recent_filter(inventory_filter)
        filter_expression = _inventory_filter_expression(inventory_filter, recent)
        if filter_expression is not None:
            query = query.where(filter_expression)
        found = self._session.execute(
            _order_inventory_page(query, primary_order, recent).limit(limit)
        ).all()
        if not found:
            return 0, []
        ids = [int(row.id) for row in found]
        by_id = select(InventoryRecordModel).where(InventoryRecordModel.id.in_(ids))
        by_record_id = {
            record.id: record
            for record in _read_inventory_records(self._session, by_id, between_chunks)
        }
        records = [by_record_id[record_id] for record_id in ids if record_id in by_record_id]
        records = _with_applied(self._session, records)
        records = _with_recent_change(records, recent)
        if include_needs:
            records = self._read_page_needs(
                records, inventory_filter, between_chunks=between_chunks
            )
        return int(found[0].total), records

    def _read_page_needs(
        self,
        records: list[InventoryRecord],
        inventory_filter: InventoryFilter | None,
        *,
        between_chunks: Callable[[], object] | None = None,
    ) -> list[InventoryRecord]:
        if not records:
            return records
        inventory_filter = inventory_filter or InventoryFilter()
        page_ids = tuple(record.id for record in records)
        expressions = _indexed_track_needs(inventory_filter, page_ids=page_ids)
        expressions.pop("similar_audio")
        keys: tuple[LibraryNeed, ...] = (*expressions, "similar_audio")
        current, matches = _similar_audio_matches(inventory_filter)
        similar_count = case(
            (current, matches.with_only_columns(func.count()).scalar_subquery()), else_=0
        )
        statement = select(InventoryRecordModel.id, *expressions.values(), similar_count).where(
            InventoryRecordModel.id.in_(page_ids)
        )
        facts: dict[int, tuple[tuple[LibraryNeed, ...], int]] = {}
        for part in self._session.execute(statement).partitions(_RECORD_CHUNK):
            facts.update(
                (
                    row[0],
                    (
                        tuple(need for need, present in zip(keys, row[1:], strict=True) if present),
                        int(row[-1]),
                    ),
                )
                for row in part
            )
            if between_chunks is not None:
                between_chunks()
        rows: list[InventoryRecord] = []
        for start in range(0, len(records), _RECORD_CHUNK):
            for record in records[start : start + _RECORD_CHUNK]:
                needs, similar_tracks = facts.get(record.id, ((), 0))
                rows.append(replace(record, needs=needs, similar_tracks=similar_tracks))
            if between_chunks is not None:
                between_chunks()
        return rows

    def list_selection_rows(
        self,
        *,
        sort_column: int = 0,
        descending: bool = False,
        inventory_filter: InventoryFilter | None = None,
        chunk: int = 5_000,
        between_chunks: Callable[[], object] | None = None,
    ) -> list[InventorySelectionRow]:
        rows: list[InventorySelectionRow] = []
        for part in self.selection_batches(
            sort_column=sort_column,
            descending=descending,
            inventory_filter=inventory_filter,
            chunk=chunk,
        ):
            rows.extend(part)
            if between_chunks is not None:
                between_chunks()
        return rows

    def selection_batches(
        self,
        *,
        sort_column: int,
        descending: bool,
        inventory_filter: InventoryFilter | None,
        chunk: int,
    ) -> Iterator[list[InventorySelectionRow]]:
        """Every row of a filter in the table's order, narrow (0.8.34, part SA): the id, the
        path, the Review state and the fingerprint state.

        Library's Select all selected the filter's rows by paging every full record into the
        table on the GUI thread (500 a page: 6.5 minutes and stalls of up to 34 s for 146,369
        tracks on production). This one query reads only what the selection needs, in
        ``list_page``'s order. Stream it so a worker can yield after each batch."""

        sort_expression = _inventory_sort_expression(sort_column, inventory_filter)
        primary_order = desc(sort_expression) if descending else sort_expression
        query = select(
            InventoryRecordModel.id,
            InventoryRecordModel.path,
            InventoryRecordModel.review_state,
            InventoryRecordModel.fingerprint_state,
        )
        recent = self._read_recent_filter(inventory_filter)
        filter_expression = _inventory_filter_expression(inventory_filter, recent)
        if filter_expression is not None:
            query = query.where(filter_expression)
        query = _order_inventory_page(query, primary_order, recent)
        result = self._session.execute(query.execution_options(yield_per=chunk))
        for part in result.partitions(chunk):
            yield [(int(row[0]), str(row[1]), str(row[2]), str(row[3])) for row in part]

    def list_exact_album_artwork_paths(
        self,
        *,
        album: str,
        artist: str,
        companions: InventoryFilter | None = None,
        limit: int = 501,
    ) -> tuple[Path, ...]:
        """Return a narrow, bounded current-tag match for artwork cohort discovery, among
        ``companions`` (``companion_filter``; None: the library's files).

        Artwork sharing is initiated from the GUI thread, so walking every full inventory ORM
        record is both unnecessary and visibly expensive for six-figure libraries.
        Fold both tags and parameters here, even when the source already matches.
        """

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 501:
            raise ValueError("Artwork identity lookup accepts 1-501 paths.")
        album_value = album.strip()
        artist_value = artist.strip()
        if not album_value or not artist_value:
            return ()
        owner = func.coalesce(
            func.nullif(func.trim(InventoryRecordModel.album_artist), ""),
            InventoryRecordModel.artist,
        )
        paths = self._session.scalars(
            select(InventoryRecordModel.path)
            .where(
                *scope_expressions(companions or library_filter(self._session)),
                of_album(InventoryRecordModel, album_value),
                text_key(func.trim(owner)) == folded_text(artist_value),
            )
            .order_by(InventoryRecordModel.id)
            .limit(limit)
        ).all()
        return tuple(Path(path) for path in paths)

    def list_pending_fingerprint_paths(
        self, *, limit: int = 500, files: Sequence[Path] = ()
    ) -> tuple[Path, ...]:
        """Return one deterministic bounded batch ready for automatic fingerprinting: songs of
        the library and the intake folders, and ``files``, which a person picked."""

        if limit < 1 or limit > 500:
            raise ValueError("Automatic fingerprint batches must contain 1-500 files.")
        paths = self._session.scalars(
            select(InventoryRecordModel.path)
            .where(
                InventoryRecordModel.metadata_state == MetadataState.READ.value,
                InventoryRecordModel.fingerprint_state == FingerprintState.NOT_STARTED.value,
                # 0.7.29: a hidden or staging file is never fingerprinted as a track.
                *scope_expressions(library_filter(self._session, intake=True, files=files)),
            )
            .order_by(InventoryRecordModel.id)
            .limit(limit)
        ).all()
        return tuple(Path(path) for path in paths)

    def iter_cohort_inputs(
        self,
        *,
        inventory_record_ids: tuple[int, ...] | None = None,
        page_size: int = 500,
        inventory_filter: InventoryFilter | None = None,
    ) -> Iterator[CohortInventoryRecord]:
        """Stream only the columns used for album inference in inventory ID order."""
        query = select(
            InventoryRecordModel.id,
            InventoryRecordModel.path,
            InventoryRecordModel.album_artist,
            InventoryRecordModel.album,
            InventoryRecordModel.artist,
            InventoryRecordModel.track_number,
            InventoryRecordModel.track_total,
            InventoryRecordModel.disc_number,
            InventoryRecordModel.disc_total,
            InventoryRecordModel.date,
            InventoryRecordModel.genre,
            InventoryRecordModel.metadata_state,
        ).order_by(InventoryRecordModel.id)
        if inventory_filter is not None:
            condition = self.filter_expression(inventory_filter)
            if condition is not None:
                query = query.where(condition)
        if inventory_record_ids is None:
            yield from self._cohort_rows(query.execution_options(yield_per=page_size))
        else:
            for ids in batched(sorted(set(inventory_record_ids)), 500):
                yield from self._cohort_rows(query.where(InventoryRecordModel.id.in_(ids)))

    def _cohort_rows(self, query: Select[*tuple[Any, ...]]) -> Iterator[CohortInventoryRecord]:
        for row in self._session.execute(query):
            yield CohortInventoryRecord(
                id=row.id,
                path=Path(row.path),
                album_artist=row.album_artist,
                album=row.album,
                artist=row.artist,
                track_number=row.track_number,
                track_total=row.track_total,
                disc_number=row.disc_number,
                disc_total=row.disc_total,
                date=row.date,
                genre=row.genre,
                metadata_state=MetadataState(row.metadata_state),
            )

    def list_cohort_inputs(
        self, *, inventory_record_ids: tuple[int, ...]
    ) -> tuple[CohortInventoryRecord, ...]:
        if not inventory_record_ids:
            raise ValueError("Choose at least one track.")
        return tuple(self.iter_cohort_inputs(inventory_record_ids=inventory_record_ids))

    def _model_for(self, path: Path) -> InventoryRecordModel | None:
        return self._session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )

    def _require_inventory_model(self, path: Path) -> InventoryRecordModel:
        model = self._model_for(path)
        if model is None:
            raise ValueError(not_in_library(path))
        return model

    def _mark_fingerprint_terminal(
        self,
        path: Path,
        *,
        fingerprint_state: FingerprintState,
        reason: str,
    ) -> InventoryRecord:
        from beatneat.db.proposal_continuity import has_live_proposal

        model = self._require_inventory_model(path)
        if model.unresolved_reason == LOOKING_UP or has_live_proposal(self._session, model):
            _reset_fingerprint(model)
        else:
            _reset_current_identification(model, datetime.now(UTC))
            model.unresolved_reason = reason
            model.identification_state = IdentificationState.BLOCKED.value
        model.fingerprint_state = fingerprint_state.value
        self._session.flush()
        return _inventory_record(model)


class ScanJobRepository:
    """Persistence operations for durable scan job lifecycle state."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_queued(self, scope: OperationScope, *, after_write: bool = False) -> ScanJobRecord:
        """Persist a queued scan job with an immutable serialized scope snapshot."""
        now = datetime.now(UTC)
        model = ScanJobModel(
            id=str(uuid.uuid4()),
            scope_snapshot=_scope_snapshot_json(scope, after_write=after_write),
            status="queued",
            files_seen=0,
            files_completed=0,
            error_count=0,
            created_at=now,
            updated_at=now,
        )
        self._session.add(model)
        self._session.flush()
        return _scan_job_record(model)

    def get(self, job_id: str) -> ScanJobRecord | None:
        """Return a scan job by stable ID."""
        model = self._session.get(ScanJobModel, job_id)
        return None if model is None else _scan_job_record(model)

    def list_recent(
        self,
        *,
        limit: int = 12,
        for_activity: bool = False,
        sort_column: int = 4,
        descending: bool = True,
    ) -> list[ScanJobRecord]:
        """Return a bounded globally sorted view for the persistent job drawer."""
        if limit < 1:
            raise ValueError("Recent scan job limit must be positive.")
        sort_expressions = (
            ScanJobModel.id,
            ScanJobModel.status,
            ScanJobModel.files_completed,
            ScanJobModel.error_count,
            ScanJobModel.updated_at,
            ScanJobModel.scope_snapshot,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("Recent scan job sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        query = select(ScanJobModel)
        if for_activity:
            # Keep failed or unfinished reads visible. Filter before LIMIT so a large
            # conversion cannot crowd out scans requested by the person.
            query = query.where(
                or_(
                    ScanJobModel.status != "completed",
                    ScanJobModel.error_count != 0,
                    ~ScanJobModel.scope_snapshot.startswith(
                        '{"after_write":true,', autoescape=True
                    ),
                )
            )
        models = self._session.scalars(
            query.order_by(ordered, desc(ScanJobModel.id)).limit(limit)
        ).all()
        return [_scan_job_record(model) for model in models]

    def mark_running(self, job_id: str, *, now: datetime | None = None) -> None:
        """Mark a queued job as running."""
        model = self._required_model(job_id)
        timestamp = _utc_now(now)
        model.status = "running"
        model.started_at = timestamp
        model.updated_at = timestamp

    def claim_running(self, job_id: str, *, now: datetime | None = None) -> ScanJobRecord | None:
        """Atomically claim one queued/interrupted job for a single executor."""
        timestamp = _utc_now(now)
        claimed = self._session.connection().execute(
            update(ScanJobModel)
            .where(
                ScanJobModel.id == job_id,
                ScanJobModel.status.in_(("queued", "interrupted")),
            )
            .values(
                status="running",
                started_at=timestamp,
                finished_at=None,
                updated_at=timestamp,
            )
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            return None
        self._session.flush()
        self._session.expire_all()
        claimed_model = self._session.get(ScanJobModel, job_id)
        if claimed_model is None:
            raise RuntimeError("Claimed scan job disappeared during persistence.")
        return _scan_job_record(claimed_model)

    def update_progress(
        self,
        job_id: str,
        *,
        files_seen: int,
        files_completed: int,
        error_count: int,
        last_error: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Persist monotonic scan progress counters."""
        model = self._required_model(job_id)
        model.files_seen = files_seen
        model.files_completed = files_completed
        model.error_count = error_count
        model.last_error = last_error
        model.updated_at = _utc_now(now)

    def finish(
        self,
        job_id: str,
        *,
        status: Literal["completed", "cancelled", "failed", "interrupted"],
        last_error: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Record a terminal scan job status (0.8.22: or ``interrupted``, a scan the
        desktop's Stop ended between two batches, which Continue resumes)."""
        model = self._required_model(job_id)
        timestamp = _utc_now(now)
        model.status = status
        model.last_error = last_error
        model.finished_at = timestamp
        model.updated_at = timestamp

    def recover_stale_running(self, *, stale_before: datetime) -> int:
        """Convert stale running jobs to interrupted without deleting progress."""
        cutoff = _utc_now(stale_before)
        models = self._session.scalars(
            select(ScanJobModel).where(ScanJobModel.status == "running")
        ).all()
        recovered = 0
        now = datetime.now(UTC)
        for model in models:
            if _as_utc(model.updated_at) < cutoff:
                model.status = "interrupted"
                model.finished_at = now
                model.updated_at = now
                recovered += 1
        return recovered

    def _required_model(self, job_id: str) -> ScanJobModel:
        model = self._session.get(ScanJobModel, job_id)
        if model is None:
            raise ValueError(f"Unknown scan job: {job_id}")
        return model


# 0.8.61: providers whose provider-cache rows are records, not cached answers: the check stamps
# of Check matched tracks against MusicBrainz (when each match was checked, MusicBrainz's data
# for the next check and the values offered). No cache prune removes them.
# 0.9.8: "artist-alphabet" holds artist names in your own alphabet: the files a conversion wrote
# and the library's evidence (``db/artist_alphabet.LIBRARY_PROVIDER``), records too.
# 0.9.11: "sound-new-songs" holds the new songs that a sound recipe was through with.
PRUNE_EXEMPT_PROVIDERS: Final = frozenset({RECHECK_PROVIDER, "artist-alphabet", "sound-new-songs"})
# 0.9.8: saved MusicBrainz artist aliases stay in effect past their cache days (artist names in
# your own alphabet; a lookup refreshes them), so no prune deletes them: (provider, key prefix).
PRUNE_KEPT_KEYS: Final = (("musicbrainz", "artist-aliases:v1:"),)


class ProviderCacheRepository:
    """Minimal get/upsert interface for non-secret provider response caching."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        """Return a cache hit when present and not expired."""
        timestamp = _utc_now(now)
        model = self._session.scalar(
            select(ProviderCacheEntryModel).where(
                ProviderCacheEntryModel.provider == provider,
                ProviderCacheEntryModel.cache_key == key,
            )
        )
        if model is None:
            return None
        if model.expires_at is not None and _as_utc(model.expires_at) <= timestamp:
            return None
        return _provider_cache_record(model)

    def get_many(
        self, *, provider: str, keys: Sequence[str], now: datetime | None = None
    ) -> dict[str, ProviderCacheRecord]:
        """Read a bounded page of cache entries. A damaged answer is a miss for its key."""
        timestamp = _utc_now(now)
        rows = self._session.scalars(
            select(ProviderCacheEntryModel).where(
                ProviderCacheEntryModel.provider == provider,
                ProviderCacheEntryModel.cache_key.in_(keys),
                or_(
                    ProviderCacheEntryModel.expires_at.is_(None),
                    ProviderCacheEntryModel.expires_at > timestamp,
                ),
            )
        )
        records = {}
        for model in rows:
            with suppress(ValueError, RecursionError):
                records[model.cache_key] = _provider_cache_record(model)
        return records

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        """Store or replace a provider payload, rejecting credential-like keys."""
        _validate_non_secret_payload(payload)
        timestamp = _utc_now(retrieved_at)
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        expires = None if expires_at is None else _as_utc(expires_at)
        statement = sqlite_insert(ProviderCacheEntryModel).values(
            provider=provider,
            cache_key=key,
            payload=payload_json,
            retrieved_at=timestamp,
            expires_at=expires,
        )
        self._session.execute(
            statement.on_conflict_do_update(
                index_elements=(
                    ProviderCacheEntryModel.provider,
                    ProviderCacheEntryModel.cache_key,
                ),
                set_={
                    "payload": payload_json,
                    "retrieved_at": timestamp,
                    "expires_at": expires,
                },
            )
        )
        model = self._session.scalar(
            select(ProviderCacheEntryModel).where(
                ProviderCacheEntryModel.provider == provider,
                ProviderCacheEntryModel.cache_key == key,
            )
        )
        if model is None:
            raise RuntimeError("Atomic provider-cache upsert did not retain its row.")
        return _provider_cache_record(model)

    def summary(self) -> ProviderCacheSummary:
        """Return a bounded description without exposing any cached provider content.

        0.7.74: counted in SQL, the UTF-8 length of each value (a UTF-8 database stores TEXT
        as UTF-8, so a cast to BLOB is its exact byte length). Reading every payload into
        Python took 6-75 s on production (573,729 entries, 1.27 GB), twice at each start.
        """

        def utf8_length(column: Any) -> Any:
            return func.length(sql_cast(column, LargeBinary))

        record_count, byte_count = self._session.execute(
            select(
                func.count(),
                func.coalesce(
                    func.sum(
                        utf8_length(ProviderCacheEntryModel.provider)
                        + utf8_length(ProviderCacheEntryModel.cache_key)
                        + utf8_length(ProviderCacheEntryModel.payload)
                    ),
                    0,
                ),
            ).select_from(ProviderCacheEntryModel)
        ).one()
        return ProviderCacheSummary(record_count=int(record_count), byte_count=int(byte_count))

    def prune_older_than(
        self,
        cutoff: datetime,
        *,
        keep: tuple[str, tuple[str, ...], datetime] | None = None,
    ) -> ProviderCachePruneResult:
        """Delete normalized cache rows older than a user-selected UTC cutoff.

        ``keep`` (0.7.69) is ``(provider, key prefixes, cutoff)``: that provider's rows whose
        key starts with one of the prefixes are deleted only when older than that cutoff (the
        MusicBrainz lookups by a fixed id keep their own, longer retention).

        The rows of :data:`PRUNE_EXEMPT_PROVIDERS` are records, not cached answers: never
        deleted here (0.8.61); nor are the answers :data:`PRUNE_KEPT_KEYS` names (0.9.8).
        """

        timestamp = _as_utc(cutoff)
        # 0.8.61: the records kept beside the cache (Check matched tracks against MusicBrainz's
        # check stamps) are never pruned, whatever their age.
        condition = and_(
            ProviderCacheEntryModel.retrieved_at < timestamp,
            ProviderCacheEntryModel.provider.not_in(sorted(PRUNE_EXEMPT_PROVIDERS)),
            *(
                not_(
                    and_(
                        ProviderCacheEntryModel.provider == provider,
                        ProviderCacheEntryModel.cache_key.startswith(prefix, autoescape=True),
                    )
                )
                for provider, prefix in PRUNE_KEPT_KEYS
            ),
        )
        if keep is not None:
            provider, prefixes, keep_cutoff = keep
            kept_kind = and_(
                ProviderCacheEntryModel.provider == provider,
                or_(
                    *(
                        ProviderCacheEntryModel.cache_key.startswith(prefix, autoescape=True)
                        for prefix in prefixes
                    )
                ),
            )
            condition = and_(
                condition,
                or_(not_(kept_kind), ProviderCacheEntryModel.retrieved_at < _as_utc(keep_cutoff)),
            )
        models = self._session.scalars(select(ProviderCacheEntryModel).where(condition)).all()
        byte_count = 0
        for model in models:
            byte_count += len(model.provider.encode("utf-8"))
            byte_count += len(model.cache_key.encode("utf-8"))
            byte_count += len(model.payload.encode("utf-8"))
            self._session.delete(model)
        self._session.flush()
        return ProviderCachePruneResult(record_count=len(models), byte_count=byte_count)


def read_track_view_counts(
    session_factory: Callable[[], Session], inventory_filter: InventoryFilter
) -> LibraryTrackViewCounts:
    """``InventoryRepository.track_view_counts`` in a session of its own: a module-level read
    that ``worker_reads.read_in_worker`` can run in a worker process (0.8.61)."""

    with session_factory() as session:
        return InventoryRepository(session).track_view_counts(inventory_filter)


def _hidden_below_scanned_root(path: Path, roots: tuple[ScanRoot, ...]) -> bool:
    """The file, or a folder between it and a scanned root, has a hidden or staging name."""

    if is_hidden_or_staging_name(path.name):
        return True
    parent_key = normalize_path(path.parent)
    for root in roots:
        root_key = normalize_path(root.path)
        try:
            if os.path.commonpath((parent_key, root_key)) != root_key:
                continue
        except ValueError:
            continue
        relative = os.path.relpath(parent_key, root_key)
        if relative != "." and any(
            is_hidden_or_staging_name(part) for part in Path(relative).parts
        ):
            return True
    return False


_MOUNTED_ON_FOLDERS: Final = os.name == "posix"


def _absence_reasons(
    files: Sequence[tuple[int, Path]], roots: tuple[ScanRoot, ...]
) -> list[tuple[int, str]]:
    """Of files a completed scan did not see, those that are not there, each with the reason: its
    folder could be looked into, or it could not (0.9.9). The folder is asked before and after its
    files, so a drive that goes away in between proves nothing."""

    in_folders: dict[Path, list[tuple[int, Path]]] = {}
    for record_id, path in files:
        in_folders.setdefault(path.parent, []).append((record_id, path))
    found: list[tuple[int, str]] = []
    away: set[str] = set()
    for folder, members in in_folders.items():
        answered = _folder_answers(folder, roots, away)
        missing = []
        for record_id, path in members:
            if (proven := _not_there(path)) is not None:
                missing.append((record_id, proven))
        if missing:
            answered = answered and _folder_answers(folder, roots, away)
            found.extend(
                (
                    record_id,
                    MISSING_FROM_SCAN_REASON if answered and proven else UNREACHABLE_AT_SCAN_REASON,
                )
                for record_id, proven in missing
            )
    return found


def _not_there(path: Path) -> bool | None:
    """Whether the system says that a file is not there (a folder may have its name now). False:
    it can't be reached. None: it is there, or it may not be looked at. Each file is asked once."""

    try:
        return None if stat.S_ISREG(os.stat(path).st_mode) else True
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, ValueError):
        try:
            return None if path.is_file() else False
        except OSError:
            return None


def _folder_answers(folder: Path, roots: tuple[ScanRoot, ...], away: set[str]) -> bool:
    """Whether the scan could look where a file was: in its folder, or, when that was deleted too,
    in the nearest folder above it up to the scanned one. ``away`` keeps the scanned folders that
    did not answer, so they are asked once.

    On Linux and macOS a scanned folder without a single entry is no answer: the folder a drive
    is mounted on stays, and is empty while the drive is away."""

    # The outermost scanned folder: one inside it can be deleted like any other.
    key = normalize_path(folder) + os.sep
    above = [
        root_key
        for root in roots
        if key.startswith((root_key := normalize_path(root.path).rstrip("\\/")) + os.sep)
    ]
    if not above:
        return False
    outermost = min(above, key=len)
    if outermost in away:
        return False
    current = folder
    while True:
        at_top = len(normalize_path(current).rstrip("\\/")) <= len(outermost)
        try:
            os.stat(current)
            if at_top and _MOUNTED_ON_FOLDERS and not _has_entries(current):
                away.add(outermost)
                return False
            return True
        except (FileNotFoundError, NotADirectoryError):
            # A link whose target is away is still there itself.
            if os.path.lexists(current):
                return False
        except OSError:
            return False
        if at_top:
            away.add(outermost)
            return False
        current = current.parent


def _has_entries(folder: Path) -> bool:
    with os.scandir(folder) as entries:
        return next(iter(entries), None) is not None


def _path_is_in_scanned_roots(path: Path, roots: tuple[ScanRoot, ...]) -> bool:
    path_key = normalize_path(path)
    parent_key = normalize_path(path.parent)
    for root in roots:
        root_key = normalize_path(root.path)
        if root.recursive:
            try:
                if os.path.commonpath((path_key, root_key)) == root_key:
                    return True
            except ValueError:
                continue
        elif parent_key == root_key:
            return True
    return False


def _scope_snapshot_json(scope: OperationScope, *, after_write: bool = False) -> str:
    snapshot = {
        **({"after_write": True} if after_write else {}),
        "roots": [{"path": str(root.path), "recursive": root.recursive} for root in scope.roots],
        "selected_files": [str(path) for path in scope.selected_files],
    }
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"))


def _utc_now(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return _as_utc(value)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _validate_non_secret_payload(payload: Mapping[str, object]) -> None:
    if contains_sensitive_key(payload):
        raise ValueError("Provider cache payload must not contain credential values.")


# M4A, MP4, WMA and WavPack filenames do not identify the codec or encoding mode.
_LOSSY_TRACK_FORMATS: Final = ("mp3", "mp2", "ogg", "opus", "mpc")


@dataclass(frozen=True, slots=True)
class _RecentTrackWindow:
    verified: dict[str, int]
    earliest_ns: int
    latest_ns: int
    include_outside: bool


def _utc_epoch_ns(value: datetime) -> int:
    elapsed = value - datetime(1970, 1, 1, tzinfo=UTC)
    return ((elapsed.days * 86_400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds) * 1_000


def _read_recent_track_window(session: Session, browse: LibraryBrowse) -> _RecentTrackWindow:
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=browse.recent_days)
    recent = recent_verified_changes(session, cutoff, include_restores=True)
    return _RecentTrackWindow(
        {path: _utc_epoch_ns(when) for path, when in recent.items() if cutoff <= when <= now},
        _utc_epoch_ns(cutoff),
        _utc_epoch_ns(now),
        browse.recent_include_outside,
    )


def _recent_outside_expression(window: _RecentTrackWindow) -> ColumnElement[bool]:
    return InventoryRecordModel.outside_change_observed_at_ns.between(
        window.earliest_ns, window.latest_ns
    )


def _recent_change_expression(window: _RecentTrackWindow) -> ColumnElement[bool]:
    # One bound JSON value keeps a large journal window below SQLite's parameter limit.
    paths = func.json_each(json.dumps(window.verified)).table_valued("key", "value")
    verified = InventoryRecordModel.normalized_path.in_(select(paths.c.key))
    return or_(verified, _recent_outside_expression(window)) if window.include_outside else verified


def _order_inventory_page[*Columns](
    query: Select[*Columns], primary: Any, recent: _RecentTrackWindow | None
) -> Select[*Columns]:
    model = InventoryRecordModel
    if recent is None:
        return query.order_by(primary, model.id)
    paths = func.json_each(json.dumps(recent.verified)).table_valued("key", "value")
    if recent.include_outside:
        # Materializing gives SQLite an indexable join key for the verified journal events.
        journal = (
            select(paths.c.key.label("path"), paths.c.value.label("occurred"))
            .cte()
            .prefix_with("MATERIALIZED", dialect="sqlite")
        )
        query = query.outerjoin(journal, journal.c.path == model.normalized_path)
        observed = case(
            (_recent_outside_expression(recent), model.outside_change_observed_at_ns),
            else_=0,
        )
        when = func.max(func.coalesce(journal.c.occurred, 0), observed)
        return query.order_by(when.desc(), model.normalized_path, model.id)
    return query.join(paths, paths.c.key == model.normalized_path).order_by(
        paths.c.value.desc(), model.normalized_path, model.id
    )


def _with_recent_change(
    rows: list[InventoryRecord], window: _RecentTrackWindow | None
) -> list[InventoryRecord]:
    if window is None:
        return rows
    marked: list[InventoryRecord] = []
    for row in rows:
        journaled = window.verified.get(normalize_path(row.path))
        observed = row.outside_change_observed_at_ns
        outside = (
            window.include_outside
            and observed is not None
            and window.earliest_ns <= observed <= window.latest_ns
            and (journaled is None or observed > journaled)
        )
        recent: Literal["verified", "outside"] | None = (
            "outside" if outside else "verified" if journaled is not None else None
        )
        marked.append(replace(row, recent_change=recent))
    return marked


def _track_quality(quality: str) -> ColumnElement[bool]:
    suffix = extension(InventoryRecordModel)
    if quality == "lossless":
        return suffix.in_(LOSSLESS_FORMATS)
    if quality == "lossy":
        return suffix.in_(_LOSSY_TRACK_FORMATS)
    return ~suffix.in_((*LOSSLESS_FORMATS, *_LOSSY_TRACK_FORMATS))


def _active_need_scope(inventory_filter: InventoryFilter) -> InventoryFilter:
    return replace(inventory_filter, include_unavailable=False)


def _active_need_row(inventory_filter: InventoryFilter) -> list[ColumnElement[bool]]:
    # The surrounding inventory query already scopes the row. Historical queries also
    # display hidden or unavailable rows, which cannot have these current-library facts.
    if inventory_filter.include_unavailable:
        return scope_expressions(InventoryFilter(include_unavailable=False))
    return []


def _similar_audio_matches(
    inventory_filter: InventoryFilter,
) -> tuple[ColumnElement[bool], Select[int]]:
    model = InventoryRecordModel
    other = aliased(model)
    current = and_(
        model.current_fingerprint_id.is_not(None),
        model.fingerprint_state == FingerprintState.READY.value,
        *_active_need_row(inventory_filter),
    )
    matches = (
        select(literal(1))
        .select_from(other)
        .join(FingerprintModel, FingerprintModel.id == other.current_fingerprint_id)
        .where(
            other.current_fingerprint_id == model.current_fingerprint_id,
            FingerprintModel.algorithm == "chromaprint",
            FingerprintModel.algorithm_version == "2",
            FingerprintModel.duration_ms > 0,
            other.fingerprint_state == FingerprintState.READY.value,
            other.id != model.id,
            *scope_expressions(_active_need_scope(inventory_filter), other),
        )
        .correlate(model)
    )
    return current, matches


def _similar_audio_need(inventory_filter: InventoryFilter) -> ColumnElement[bool]:
    """Find shared current fingerprints once for scoped filtering, sorting and counts."""
    model = InventoryRecordModel
    other = aliased(model)
    shared = (
        select(other.current_fingerprint_id)
        .join(FingerprintModel, FingerprintModel.id == other.current_fingerprint_id)
        .where(
            FingerprintModel.algorithm == "chromaprint",
            FingerprintModel.algorithm_version == "2",
            FingerprintModel.duration_ms > 0,
            other.fingerprint_state == FingerprintState.READY.value,
            *scope_expressions(_active_need_scope(inventory_filter), other),
        )
        .group_by(other.current_fingerprint_id)
        .having(func.count() > 1)
    )
    return and_(
        model.fingerprint_state == FingerprintState.READY.value,
        model.current_fingerprint_id.is_not(None),
        *_active_need_row(inventory_filter),
        model.current_fingerprint_id.in_(shared),
    )


def _has_current_album_position(model: Any) -> ColumnElement[bool]:
    return and_(
        model.track_total.is_not(None),
        func.typeof(model.track_total) == "integer",
        func.typeof(model.track_number) == "integer",
        model.track_number.between(1, model.track_total),
        func.coalesce(func.nullif(model.disc_number, 0), 1) == 1,
        func.coalesce(func.nullif(model.disc_total, 0), 1) == 1,
        model.metadata_state == MetadataState.READ.value,
        model.status == "ok",
    )


def _incomplete_album_need(
    inventory_filter: InventoryFilter, page_ids: tuple[int, ...]
) -> ColumnElement[bool]:
    model = InventoryRecordModel
    track = aliased(model)
    key = album_key(track)
    # Every scoped member must declare a valid position and the same single-disc total.
    # Group once for the statement and count distinct slots so copies cannot fill a gap.
    incomplete = (
        select(key)
        .where(
            track.album.is_not(None),
            *scope_expressions(_active_need_scope(inventory_filter), track),
        )
        .group_by(key)
        .having(
            func.min(case((_has_current_album_position(track), 1), else_=0)) == 1,
            func.min(track.track_total) == func.max(track.track_total),
            func.count(track.track_number.distinct()) < func.max(track.track_total),
        )
    )
    title = text_key(nonempty(track.album))
    folder = album_folder_key(track)
    ambiguous = (
        select(title, folder)
        .where(title.is_not(None), *scope_expressions(_active_need_scope(inventory_filter), track))
        .group_by(title, folder)
        .having(func.count(func.coalesce(owner_key(track), "").distinct()) > 1)
    )
    if page_ids:
        # Other tracks in the page's album or folder still count, regardless of facets.
        page = aliased(model)
        on_page = (page.id.in_(page_ids), _has_current_album_position(page))
        incomplete = incomplete.where(key.in_(select(album_key(page)).where(*on_page)))
        page_folders = select(text_key(nonempty(page.album)), album_folder_key(page)).where(
            *on_page
        )
        ambiguous = ambiguous.where(tuple_(title, folder).in_(page_folders))
    return case(
        (
            and_(
                _has_current_album_position(model),
                model.album.is_not(None),
                owner_key(model).is_not(None),
                *_active_need_row(inventory_filter),
            ),
            and_(
                album_key(model).in_(incomplete),
                tuple_(text_key(nonempty(model.album)), album_folder_key(model)).not_in(ambiguous),
            ),
        ),
        else_=false(),
    )


def _indexed_track_needs(
    inventory_filter: InventoryFilter, *, page_ids: tuple[int, ...] = ()
) -> dict[LibraryNeed, ColumnElement[bool]]:
    model = InventoryRecordModel
    return {
        "no_cover": and_(tags_read(model), model.artwork_count == 0),
        "no_genre": missing_expression(model, "genre", inventory_filter.browse.junk_genres),
        "no_title": missing_expression(model, "title"),
        "damaged": damaged_source_expression(),
        "incomplete_album": _incomplete_album_need(inventory_filter, page_ids),
        "similar_audio": _similar_audio_need(inventory_filter),
    }


def _track_view_expressions(
    needs: dict[LibraryNeed, ColumnElement[bool]],
) -> dict[LibraryTrackView, ColumnElement[bool]]:
    return {
        "needs_attention": or_(*needs.values()),
        "ready_to_review": InventoryRecordModel.review_state == ReviewState.REQUIRED.value,
        "no_cover": needs["no_cover"],
        "lossless": _track_quality("lossless"),
    }


def _track_plex_expression(browse: LibraryBrowse) -> ColumnElement[bool]:
    """0.8.64: the Library's Plex filter from the whole-library Plex read (``db/plex_plays``):
    the tracks whose file Plex lists, the token's account rated, or anyone in the Plex Home
    played, by path (a file keeps its plays when its tags are rewritten); a pinned read's files
    when the filter carries them (``pin_plex_read``)."""

    source = browse.plex_source
    if source is None or browse.plex == "any":
        return false()
    paths = source.paths
    if paths is None:
        paths = PlexPlaysStore(source.data_dir).library_paths(source.configuration, browse.plex)
    rows = func.json_each(paths).table_valued("value")
    return InventoryRecordModel.normalized_path.in_(select(rows.c.value))


def pin_plex_read(inventory_filter: InventoryFilter) -> InventoryFilter:
    """0.8.64: ``inventory_filter`` with its Plex filter pinned to the published read (its key
    and files), so a list's count and every later page read the same read even when a new one
    is published meanwhile (a Library list loads its pages one at a time). Without a Plex filter,
    or already pinned, the filter as it is."""

    browse = inventory_filter.browse
    source = browse.plex_source
    if source is None or browse.plex == "any" or source.paths is not None:
        return inventory_filter
    key, paths = PlexPlaysStore(source.data_dir).library_document(source.configuration, browse.plex)
    pinned = replace(source, read=key, paths=paths)
    return replace(inventory_filter, browse=replace(browse, plex_source=pinned))


def _inventory_filter_expression(
    inventory_filter: InventoryFilter | None,
    recent: _RecentTrackWindow | None = None,
) -> ColumnElement[bool] | None:
    if inventory_filter is None:
        return None
    # 0.8.6: the roots, files and availability come from db/inventory_scope (shared with the
    # Analytics drill-downs, which scope an aliased inventory the same way).
    expressions: list[ColumnElement[bool]] = scope_expressions(inventory_filter)
    if inventory_filter.text:
        # The path ends in the file's name.
        track = InventoryRecordModel
        searched = (track.path, track.title, track.artist, track.album)
        expressions.append(contains_text(inventory_filter.text, searched))
    if inventory_filter.formats:
        # 0.8.10: the Library's Format filter, by the file name's extension.
        expressions.append(extension(InventoryRecordModel).in_(inventory_filter.formats))
    browse = inventory_filter.browse
    if browse.active:
        expressions.extend(
            filters_expressions(InventoryRecordModel, browse.tag_filters, browse.junk_genres)
        )
        if browse.quality != "any":
            expressions.append(_track_quality(browse.quality))
        if browse.plex != "any":
            expressions.append(_track_plex_expression(browse))
        if browse.view != "all" or browse.need is not None:
            needs = _indexed_track_needs(inventory_filter)
            if browse.view == "recently_changed":
                if recent is None:
                    raise ValueError("Load the recent file changes before selecting this view.")
                expressions.append(_recent_change_expression(recent))
            elif browse.view != "all":
                expressions.append(_track_view_expressions(needs)[browse.view])
            if browse.need is not None:
                expressions.append(needs[browse.need])
    if inventory_filter.pipeline == "fingerprinted":
        expressions.append(InventoryRecordModel.fingerprint_state == FingerprintState.READY.value)
    elif inventory_filter.pipeline == "identified":
        expressions.append(
            InventoryRecordModel.identification_state == IdentificationState.IDENTIFIED.value
        )
    elif inventory_filter.pipeline == "not_fingerprinted":
        expressions.append(_unfinished_fingerprint())
    elif inventory_filter.pipeline == "ready_to_identify":
        expressions.append(
            and_(
                InventoryRecordModel.fingerprint_state == FingerprintState.READY.value,
                InventoryRecordModel.identification_state == IdentificationState.NOT_STARTED.value,
            )
        )
    elif inventory_filter.pipeline == "review_required":
        expressions.append(InventoryRecordModel.review_state == ReviewState.REQUIRED.value)
    elif inventory_filter.pipeline == "unresolved":
        expressions.append(
            or_(
                InventoryRecordModel.identification_state.in_(
                    (
                        IdentificationState.AMBIGUOUS.value,
                        IdentificationState.UNRESOLVED.value,
                    )
                ),
                InventoryRecordModel.review_state == ReviewState.REJECTED.value,
            )
        )
    elif inventory_filter.pipeline == "failures":
        expressions.append(
            or_(
                InventoryRecordModel.metadata_state == MetadataState.FAILED.value,
                InventoryRecordModel.fingerprint_state == FingerprintState.FAILED.value,
                InventoryRecordModel.provider_lookup_state.in_(
                    (
                        ProviderLookupState.FAILED_RETRYABLE.value,
                        ProviderLookupState.FAILED_TERMINAL.value,
                    )
                ),
                InventoryRecordModel.identification_state == IdentificationState.FAILED.value,
            )
        )
    elif inventory_filter.pipeline == "integrity_attention":
        # 0.8.63: today's verdicts only; an outdated one is its own filter.
        expressions.append(
            and_(
                InventoryRecordModel.audio_integrity_state == "attention",
                current_audit_expression(),
            )
        )
    elif inventory_filter.pipeline == "integrity_fail":
        expressions.append(
            and_(InventoryRecordModel.audio_integrity_state == "fail", current_audit_expression())
        )
    elif inventory_filter.pipeline == "damaged_source":
        expressions.append(damaged_source_expression())
    elif inventory_filter.pipeline == "integrity_repairable":
        expressions.append(
            and_(
                InventoryRecordModel.audio_integrity_state == "fail",
                current_audit_expression(),
                ~_fail_finding_exists(not_in=NON_DAMAGE_FAIL_CODES),
                _fail_finding_exists(in_=REPAIRABLE_FINDING_CODES),
            )
        )
    elif inventory_filter.pipeline == "integrity_outdated":
        # 0.8.63: checked by an older version of the audit: check again.
        expressions.append(outdated_audit_expression())
    elif inventory_filter.pipeline == "decode_glitches":
        # 0.8.64: the current bytes play with glitches (the Full decode check's stream check).
        from sqlalchemy import Boolean, literal_column

        from beatneat.db.decode_verify_repository import glitch_sql

        expressions.append(literal_column(glitch_sql(InventoryRecordModel.__tablename__), Boolean))
    elif inventory_filter.pipeline == "video_track":
        # 0.8.61: the files known to hold a video track (Duplicates leaves them out).
        from beatneat.application.video_tracks import video_track_condition

        expressions.append(video_track_condition())
    if inventory_filter.analytics is not None:
        # 0.8.6: an Analytics drill-down: the same expressions that computed the chart.
        expressions.extend(analytics_slice_expressions(inventory_filter))
    return and_(*expressions) if expressions else None


def damaged_source_expression() -> ColumnElement[bool]:
    """SQL form of ``domain.source_damage``'s rule: a failed audit with a damage finding (0.7.40).

    A finding is a damage finding when its severity is ``fail`` and its code is neither the
    repairable truncated final frame nor an audit-incomplete code (``NON_DAMAGE_FAIL_CODES``).
    A findings document that is not a JSON array of objects counts as no findings, as in Python.
    0.8.63: only a verdict today's audit stands behind (``db/audit_currency_sql``); an outdated
    one is "checked by an older version", never damaged.
    """

    return and_(
        InventoryRecordModel.audio_integrity_state == "fail",
        current_audit_expression(),
        _fail_finding_exists(not_in=NON_DAMAGE_FAIL_CODES),
    )


def _fail_finding_exists(
    *, in_: frozenset[str] | None = None, not_in: frozenset[str] | None = None
) -> ColumnElement[bool]:
    """EXISTS a fail-severity stored finding whose code is (not) in the given set."""

    document = InventoryRecordModel.audio_integrity_findings
    # Nested CASE so json_type never sees malformed text (SQLite evaluates CASE lazily).
    array = case(
        (
            func.json_valid(document) == 1,
            case((func.json_type(document) == "array", document), else_="[]"),
        ),
        else_="[]",
    )
    finding = func.json_each(array).table_valued("value", "type").alias("finding")
    as_object = case((finding.c.type == "object", finding.c.value), else_="{}")
    code = func.json_extract(as_object, "$.code")
    conditions = [func.json_extract(as_object, "$.severity") == "fail"]
    if in_ is not None:
        conditions.append(code.in_(sorted(in_)))
    if not_in is not None:
        conditions.append(code.is_not(None))
        conditions.append(code.not_in(sorted(not_in)))
    return exists(select(literal(1)).select_from(finding).where(*conditions))


def _keeps_every_current_row(inventory_filter: InventoryFilter | None) -> bool:
    """Whether the filter is only the library's scope (no state, text, format or drill-down)."""

    return inventory_filter is None or (
        inventory_filter.pipeline == "all"
        and not inventory_filter.text
        and not inventory_filter.formats
        and inventory_filter.analytics is None
        and not inventory_filter.browse.active
    )


# The visible-column sorts on a bare indexed column (the file name, ix_inventory_records_filename):
# ``count_and_page`` sorts them without the index.
_INDEXED_SORT_COLUMNS: Final = frozenset({0})


def _inventory_sort_expression(column: int, inventory_filter: InventoryFilter | None) -> Any:
    """Map table column indexes to SQL expressions without accepting user SQL."""
    if column == 18:
        score: ColumnElement[int] = literal(0)
        for expression in _indexed_track_needs(inventory_filter or InventoryFilter()).values():
            score += case((expression, 1), else_=0)
        return score
    sort_expressions: dict[int, Any] = {
        0: InventoryRecordModel.filename,
        1: func.coalesce(InventoryRecordModel.title, ""),
        2: func.coalesce(InventoryRecordModel.artist, ""),
        3: func.coalesce(InventoryRecordModel.album, ""),
        4: func.coalesce(InventoryRecordModel.track_number, 0),
        5: InventoryRecordModel.metadata_state,
        6: InventoryRecordModel.fingerprint_state,
        7: InventoryRecordModel.provider_lookup_state,
        8: InventoryRecordModel.identification_state,
        9: func.coalesce(InventoryRecordModel.confidence_score, -1.0),
        10: InventoryRecordModel.review_state,
        11: InventoryRecordModel.candidate_count,
        12: InventoryRecordModel.path,
        13: func.coalesce(
            InventoryRecordModel.unresolved_reason,
            InventoryRecordModel.error_message,
            "",
        ),
        14: InventoryRecordModel.audio_integrity_state,
        # 0.8.10: the Library's Year, Length and Format columns.
        # 0.8.61: the year the column shows (and Analytics counts): the year tag, else the
        # date's.
        15: func.coalesce(known_year(InventoryRecordModel), InventoryRecordModel.year, 0),
        16: func.coalesce(InventoryRecordModel.duration_seconds, -1.0),
        17: extension(InventoryRecordModel),
    }
    return sort_expressions.get(column, InventoryRecordModel.filename)


# 0.8.34 (part SA): records loaded per chunk by a worker that yields between chunks.
_RECORD_CHUNK: Final = 24


def _read_inventory_records(
    session: Session, query: Any, between_chunks: Callable[[], object] | None
) -> list[InventoryRecord]:
    """Fetch and project one chunk before yielding to the desktop."""
    if between_chunks is None:
        return [_inventory_record(model) for model in session.scalars(query).all()]

    records: list[InventoryRecord] = []
    result = session.scalars(query.execution_options(yield_per=_RECORD_CHUNK))
    for part in result.partitions(_RECORD_CHUNK):
        records.extend(_inventory_record(model) for model in part)
        between_chunks()
    return records


def applied_record_ids(session: Session) -> Select[int]:
    """Read the status index once for both counts. A correlated lookup per song is costly."""
    written = (
        select(IdentificationCandidateModel.inventory_record_id)
        .join(InventoryRecordModel, current_candidate())
        .where(IdentificationCandidateModel.status == "applied")
    )
    if undone := all_undone_candidates(session):
        taken_back = func.json_each(json.dumps(sorted(undone))).table_valued("value")
        written = written.where(IdentificationCandidateModel.id.not_in(select(taken_back.c.value)))
    return written


def _with_applied(session: Session, records: list[InventoryRecord]) -> list[InventoryRecord]:
    """0.8.10: mark the records one of whose candidates was applied (one query). 0.9.10: a record
    whose every Apply an Undo took back is ``undone`` instead (two more reads)."""

    if not records:
        return records
    ids = [record.id for record in records]
    written: dict[str, int] = {}
    for start in range(0, len(ids), 500):
        written.update(
            (str(candidate), int(record))
            for candidate, record in session.execute(
                select(
                    IdentificationCandidateModel.id,
                    IdentificationCandidateModel.inventory_record_id,
                )
                .join(InventoryRecordModel, current_candidate())
                .where(
                    IdentificationCandidateModel.inventory_record_id.in_(ids[start : start + 500]),
                    IdentificationCandidateModel.status == "applied",
                )
            )
        )
    if not written:
        return records
    taken_back = undone_candidates(session, list(written))
    applied = {record for candidate, record in written.items() if candidate not in taken_back}
    undone = set(written.values()) - applied
    return [
        replace(record, applied=True)
        if record.id in applied
        else replace(record, undone=True)
        if record.id in undone
        else record
        for record in records
    ]


def _root_record(model: ScanRootModel) -> RootRecord:
    return RootRecord(
        id=model.id,
        path=Path(model.path),
        recursive=model.recursive,
        available=model.available,
        last_error=model.last_error,
    )


def _inventory_record(model: InventoryRecordModel) -> InventoryRecord:
    return InventoryRecord(
        id=model.id,
        path=Path(model.path),
        filename=model.filename,
        size_bytes=model.size_bytes,
        modified_time_ns=model.modified_time_ns,
        status=model.status,
        error_message=model.error_message,
        metadata_inspection_version=model.metadata_inspection_version,
        title=model.title,
        artist=model.artist,
        album=model.album,
        album_artist=model.album_artist,
        track_number=model.track_number,
        track_total=model.track_total,
        disc_number=model.disc_number,
        disc_total=model.disc_total,
        year=model.year,
        date=model.date,
        genre=model.genre,
        genres_document=model.genres,
        composer=model.composer,
        producer=model.producer,
        publisher=model.publisher,
        artwork_count=model.artwork_count,
        duration_seconds=model.duration_seconds,
        bitrate=model.bitrate,
        sample_rate=model.sample_rate,
        channels=model.channels,
        audio_integrity_state=model.audio_integrity_state,
        audio_integrity_summary=model.audio_integrity_summary,
        audio_integrity_findings=model.audio_integrity_findings,
        audio_integrity_version=model.audio_integrity_version,
        audio_integrity_checked_at=(
            None
            if model.audio_integrity_checked_at is None
            else _as_utc(model.audio_integrity_checked_at)
        ),
        metadata_state=MetadataState(model.metadata_state),
        fingerprint_state=FingerprintState(model.fingerprint_state),
        fingerprint=model.fingerprint,
        current_fingerprint_id=model.current_fingerprint_id,
        fingerprint_duration_seconds=model.fingerprint_duration_seconds,
        fingerprinted_at=(
            None if model.fingerprinted_at is None else _as_utc(model.fingerprinted_at)
        ),
        provider_lookup_state=ProviderLookupState(model.provider_lookup_state),
        identification_state=IdentificationState(model.identification_state),
        confidence_score=model.confidence_score,
        review_state=ReviewState(model.review_state),
        unresolved_reason=review_notice(model.unresolved_reason) or model.unresolved_reason,
        candidate_count=model.candidate_count,
        identified_at=None if model.identified_at is None else _as_utc(model.identified_at),
        header_duration_seconds=model.header_duration_seconds,
        fingerprint_engine_version=model.fingerprint_engine_version,
        fingerprint_failure_kind=model.fingerprint_failure_kind,
        fingerprint_decoded_share=model.fingerprint_decoded_share,
        carried_identification=is_carried(model),
        outside_change_observed_at_ns=model.outside_change_observed_at_ns,
    )


def inventory_record_of(model: InventoryRecordModel) -> InventoryRecord:
    """0.8.63: the ``InventoryRecord`` snapshot of one ORM row (an in-memory audit reads it)."""

    return _inventory_record(model)


# 0.7.73: an unavailable record that gave its path to another file is kept under this key:
# its normalized path, this marker and its id. "|" is never part of a Windows path, so the key
# never names a file, and a lookup by any real path never finds it.
RETIRED_PATH_KEY_MARKER: Final = "|retired|"


def retired_path_key(normalized_path: str, record_id: int) -> str:
    """The key of a record retired from ``normalized_path`` (0.7.73)."""

    base = normalized_path.split(RETIRED_PATH_KEY_MARKER, 1)[0]
    return f"{base}{RETIRED_PATH_KEY_MARKER}{record_id}"


def _remember_path_left(
    session: Session, model: InventoryRecordModel, target_normalized: str, *, reason: str
) -> None:
    """Record the path ``model`` leaves when it moves to another normalized path (0.7.70)."""

    if model.normalized_path == target_normalized:
        return
    from beatneat.db.inventory_path_history import PathHistoryReason, record_path_left

    record_path_left(
        session,
        inventory_record_id=model.id,
        path=model.path,
        reason=cast("PathHistoryReason", reason),
    )


@dataclass(frozen=True, slots=True)
class ScannedFile:
    """One inspected file a scan records (``InventoryRepository.record_scanned_files``): its
    path, size and modification time, and ``mark_inspected``'s keyword arguments."""

    path: Path
    size_bytes: int
    modified_time_ns: int
    fields: Mapping[str, Any]
    custom_tag_values: Mapping[str, tuple[str, ...]] | None = None
    verified_export: bool = False
    matched: InventoryRecord | None = None
    same_frames: bool = False


def _custom_snapshot(
    model: InventoryRecordModel, values: Mapping[str, tuple[str, ...]]
) -> CustomTagSnapshot:
    return CustomTagSnapshot(
        model.id, model.normalized_path, model.size_bytes, model.modified_time_ns, values
    )


def _apply_inspection(
    model: InventoryRecordModel,
    *,
    status: str,
    error_message: str | None,
    title: str | None,
    artist: str | None,
    album: str | None,
    album_artist: str | None,
    track_number: int | None,
    track_total: int | None,
    disc_number: int | None,
    disc_total: int | None,
    year: int | None,
    date: str | None,
    genre: str | None,
    artwork_count: int,
    duration_seconds: float | None,
    bitrate: int | None,
    sample_rate: int | None,
    channels: int | None,
    composer: str | None = None,
    producer: str | None = None,
    publisher: str | None = None,
    header_duration_seconds: float | None = None,
    genres: Sequence[str] | None = None,
    playlist_audio_fields: Mapping[str, Any] | None = None,
) -> None:
    """The change ``mark_inspected`` makes to the row (0.8.37, part SC: shared with
    ``record_scanned_files``)."""

    if playlist_audio_fields is not None:
        model.playlist_audio_ready = playlist_audio_fields["playlist_audio_ready"]
        model.playlist_bpm = playlist_audio_fields["playlist_bpm"]
        model.playlist_musical_key = playlist_audio_fields["playlist_musical_key"]
        model.playlist_moods = playlist_audio_fields["playlist_moods"]
    model.status = status
    model.error_message = error_message
    model.inspected_at = datetime.now(UTC)
    model.metadata_inspection_version = CURRENT_METADATA_INSPECTION_VERSION
    model.title = title
    model.artist = artist
    model.album = album
    model.album_artist = album_artist
    model.track_number = track_number
    model.track_total = track_total
    model.disc_number = disc_number
    model.disc_total = disc_total
    model.year = year
    model.date = date
    model.genre = genre
    # 0.8.36 part LM: every genre of a read file ([] when it has none); None when not read.
    model.genres = (
        genres_document(genres)
        if genres is not None and status in {"ok", "no_id3", "no_tags"}
        else None
    )
    model.composer = composer
    model.producer = producer
    model.publisher = publisher
    model.artwork_count = artwork_count
    model.duration_seconds = duration_seconds
    model.header_duration_seconds = header_duration_seconds
    model.bitrate = bitrate
    model.sample_rate = sample_rate
    model.channels = channels
    model.metadata_state = (
        MetadataState.READ.value
        if status in {"ok", "no_id3", "no_tags"}
        else MetadataState.FAILED.value
    )


def _preserve_recording_check(
    model: InventoryRecordModel, *, changed: bool, inspection: InspectionResult | None
) -> None:
    """Keep the original recording evidence when a verified write updates the file facts."""
    if model.review_state not in (ReviewState.APPROVED.value, ReviewState.REQUIRED.value):
        return
    reason = model.unresolved_reason
    if not changed and reason not in RECORDING_CHECK_REASONS:
        return
    # The original frame count can be more accurate than fpcalc's old
    # estimate. Once lost, a later write must never make it trusted again.
    retained = (
        inspection is not None
        and (reason not in RECORDING_CHECK_REASONS or reason in RECORDING_RETAINED)
        and model.duration_seconds is not None
        and model.duration_seconds == inspection.technical.duration_seconds
    )
    model.unresolved_reason = recording_check_after_write(
        reason,
        approved=model.review_state == ReviewState.APPROVED.value,
        changed=changed,
        retained=retained,
    )


def _reset_current_identification(model: InventoryRecordModel, timestamp: datetime) -> None:
    """Invalidate evidence for an older size/mtime while retaining history tables."""
    _reset_sound(model)
    model.current_identification_run_id = None
    model.provider_lookup_state = "not_started"
    model.identification_state = IdentificationState.NOT_STARTED.value
    model.confidence_score = None
    model.recording_confidence_band = "unmatched"
    model.release_confidence_score = None
    model.release_confidence_band = "unmatched"
    model.review_state = ReviewState.NOT_READY.value
    model.unresolved_reason = None
    model.candidate_count = 0
    model.identified_at = None
    model.pipeline_updated_at = timestamp


def _reset_sound(model: InventoryRecordModel) -> None:
    _reset_fingerprint(model)
    _clear_integrity(model)


def _reset_fingerprint(model: InventoryRecordModel) -> None:
    model.current_fingerprint_id = None
    model.fingerprint_state = FingerprintState.NOT_STARTED.value
    model.fingerprint = None
    model.fingerprint_duration_seconds = None
    model.fingerprinted_at = None
    # The last attempt's facts describe the old bytes.
    model.fingerprint_engine_version = None
    model.fingerprint_failure_kind = None
    model.fingerprint_decoded_share = None


def _end_missed_change(model: InventoryRecordModel) -> None:
    """The row is current again, so a check that only said "the file changed" is over.

    It judged the row, not the sound. A check that found anything else wrong stays."""

    failed = {
        code
        for code, severity, _summary in audit_findings(model.audio_integrity_findings)
        if severity == "fail"
    }
    if failed and failed <= {"stale_inventory", "changed_during_audit"}:
        _clear_integrity(model)


def _clear_integrity(model: InventoryRecordModel) -> None:
    model.audio_integrity_state = "not_checked"
    model.audio_integrity_summary = None
    model.audio_integrity_findings = None
    model.audio_integrity_version = None
    model.audio_integrity_checked_at = None


# 0.9.10: what ``_reset_current_identification`` takes from a file's record. A verified restore
# gives it back: the file is the same, byte for byte. The integrity check's columns are the last.
_EVIDENCE_COLUMNS: Final = (
    "current_fingerprint_id",
    "current_identification_run_id",
    "fingerprint_state",
    "fingerprint_shared",
    "fingerprint_duration_seconds",
    "fingerprinted_at",
    "provider_lookup_state",
    "identification_state",
    "confidence_score",
    "recording_confidence_band",
    "release_confidence_score",
    "release_confidence_band",
    "review_state",
    "unresolved_reason",
    "candidate_count",
    "identified_at",
    "fingerprint_engine_version",
    "fingerprint_failure_kind",
    "fingerprint_decoded_share",
    "audio_integrity_state",
    "audio_integrity_summary",
    "audio_integrity_findings",
    "audio_integrity_version",
    "audio_integrity_checked_at",
)
_INTEGRITY_COLUMNS: Final = 5
_RESEARCH_COLUMNS: Final = frozenset(
    {
        "current_identification_run_id",
        "provider_lookup_state",
        "identification_state",
        "confidence_score",
        "recording_confidence_band",
        "release_confidence_score",
        "release_confidence_band",
        "review_state",
        "unresolved_reason",
        "candidate_count",
        "identified_at",
    }
)
_EVIDENCE_TIMES: Final = ("fingerprinted_at", "identified_at", "audio_integrity_checked_at")
_EVIDENCE_FINDINGS_CHARS: Final = 4_096


def _scan_job_record(model: ScanJobModel) -> ScanJobRecord:
    return ScanJobRecord(
        id=model.id,
        scope_snapshot=_decoded_scope_snapshot(model.scope_snapshot),
        status=_scan_job_status(model.status),
        files_seen=model.files_seen,
        files_completed=model.files_completed,
        error_count=model.error_count,
        created_at=_as_utc(model.created_at),
        updated_at=_as_utc(model.updated_at),
        started_at=None if model.started_at is None else _as_utc(model.started_at),
        finished_at=None if model.finished_at is None else _as_utc(model.finished_at),
        last_error=model.last_error,
    )


def _decoded_scope_snapshot(raw_snapshot: str) -> dict[str, object] | None:
    try:
        decoded: object = json.loads(raw_snapshot)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(decoded, dict) or any(not isinstance(key, str) for key in decoded):
        return None
    return decoded


def _scan_job_status(status: str) -> ScanJobStatus:
    valid_statuses: set[ScanJobStatus] = {
        "queued",
        "running",
        "interrupted",
        "completed",
        "cancelled",
        "failed",
    }
    if status not in valid_statuses:
        raise ValueError(f"Unknown scan job status: {status}")
    return status


def _provider_cache_record(model: ProviderCacheEntryModel) -> ProviderCacheRecord:
    payload = json.loads(model.payload)
    if not isinstance(payload, dict):
        raise ValueError("Provider cache payload must decode to an object.")
    return ProviderCacheRecord(
        provider=model.provider,
        key=model.cache_key,
        payload=payload,
        retrieved_at=_as_utc(model.retrieved_at),
        expires_at=None if model.expires_at is None else _as_utc(model.expires_at),
    )
