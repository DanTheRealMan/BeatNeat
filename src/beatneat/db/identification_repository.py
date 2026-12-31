"""Typed persistence for deduplicated fingerprint and provider identification work."""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.audio.fingerprint import MAX_FINGERPRINT_PAYLOAD_CHARS
from beatneat.db.compressed_text import compression_enabled
from beatneat.db.identification_carry import carried_state_survives, is_carried, is_settled
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderArtistAliasModel,
    ProviderLookupAttemptModel,
    ProviderLookupJobModel,
    ProviderResultModel,
)
from beatneat.domain.identification import ResearchSummaryKind
from beatneat.security import contains_sensitive_key

# 0.8.x (unreleased): what releases before it recorded as terminal for an AcoustID lookup the
# provider refused (a rejected key answered HTTP 400, 401 or 403): owed once more.
LEGACY_OWED_ACOUSTID_ERRORS = frozenset(
    {
        "AcoustID fingerprint lookup failed with HTTP 400 [http]",
        "AcoustID fingerprint lookup failed with HTTP 401 [http]",
        "AcoustID fingerprint lookup failed with HTTP 403 [http]",
    }
)


@dataclass(frozen=True, slots=True)
class FingerprintRecord:
    """One normalized fingerprint persisted once across duplicate audio."""

    id: int
    algorithm: str
    algorithm_version: str
    duration_ms: int
    fingerprint_digest: str
    generated_at: datetime


@dataclass(frozen=True, slots=True)
class ProviderLookupJobRecord:
    """One globally deduplicated provider query request."""

    id: str
    fingerprint_id: int
    provider: str
    lookup_kind: str
    lookup_key: str
    request_summary: str
    status: str
    attempt_count: int
    attempt_id: str | None
    next_attempt_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProviderRetryRecord:
    """One durable retryable provider lookup projected onto a current inventory path."""

    path: str
    provider: str
    lookup_kind: str
    attempt_count: int
    next_attempt_at: datetime
    last_error: str | None
    due: bool
    priority_score: int = 0
    priority_reason: str = "standard retry order"
    failure_kind: str = "unknown"


@dataclass(frozen=True, slots=True)
class SupersededProviderRetryRecord:
    """One queued provider retry that no current Inventory source still needs (0.7.17)."""

    job_id: str
    provider: str
    lookup_kind: str
    attempt_count: int
    last_failed_at: datetime
    failure_kind: str
    reason: Literal["fingerprint_not_current", "superseded_by_completed_research"]


PROVIDER_RETRY_SUPERSEDED_STATUS = "superseded"
# 0.7.18: the fingerprint row that stands in for audio Chromaprint could not decode. It is
# unique to one source snapshot (never shared, so it never forms an audio cohort or a
# duplicate group) and carries the fpcalc failure reason after the first line of its payload.
UNAVAILABLE_FINGERPRINT_ALGORITHM = "unavailable"
# 0.7.55: the fingerprint row a minimal manual identification run stands on when
# ``review.approve_values`` approves reviewer-supplied values for a track that was never
# fingerprinted or identified. Source-bound like the "unavailable" anchor (record id, size and
# modification time in its payload), so it never forms an audio cohort, a duplicate group or a
# provider lookup; the inventory's fingerprint state is left as it was.
MANUAL_FINGERPRINT_ALGORITHM = "manual"
# 0.7.55: the resolver and scoring-policy stamp of such a run (no research ran).
MANUAL_VALUES_RUN_VERSION = "manual-values-v1"
# 0.7.29: a provider lookup identity holds at most 128 characters.
MAX_PROVIDER_LOOKUP_IDENTITY_CHARS = 128


def provider_lookup_identity(*parts: str) -> str:
    """The lookup identity of one provider request made from these parts (0.7.29).

    The parts are joined with NUL. An identity of at most 128 characters is kept as it is, so
    existing jobs keep their keys; a longer one becomes ``sha256:`` and the hex digest of all of
    it. Deep Research used to keep only the first 128 characters, which made two different
    requests one job: Prince of Egypt "Humanity" credits 29 performers (465 characters in the
    tags, 483 at MusicBrainz), both credits begin with the same 128 characters, and the cut
    dropped the end of the performer list and the title. Now two requests share a job only when
    every part is equal.
    """

    identity = "\0".join(parts)
    if len(identity) <= MAX_PROVIDER_LOOKUP_IDENTITY_CHARS:
        return identity
    return "sha256:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class IdentificationRunRecord:
    """One auditable resolver run bound to an immutable source snapshot."""

    id: str
    inventory_record_id: int
    fingerprint_id: int
    source_size_bytes: int
    source_modified_time_ns: int
    resolver_version: str
    scoring_policy_version: str
    status: str


# The reason startup recovery records on research that application shutdown interrupted. An
# interrupted attempt carries it as its error; it is never a provider failure (0.7.30).
INTERRUPTED_RESEARCH_SUMMARY = (
    "Identification was interrupted by application shutdown and can be retried."
)


class StaleFingerprintSourceError(RuntimeError):
    """Fingerprint output no longer matches the inventory snapshot that started it."""


class IdentificationWorkRepository:
    """Persist normalized identification work without exposing raw SQL or credentials."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def recover_interrupted(self, *, now: datetime) -> int:
        """Requeue local fingerprints and terminalize abandoned provider work truthfully.

        0.7.30: an interruption is not a provider failure. An interrupted job stays
        ``failed_retryable`` with ``INTERRUPTED_RESEARCH_SUMMARY`` but is due at once: no
        attempt is counted and no back-off is scheduled. Before, v0.7.29's startup recovery of
        1,473 abandoned runs gave each job its exponential back-off (up to six hours), so a plain
        ``library.process`` of Prince of Egypt "Humanity" reported it blocked in 0.3 s and only
        ``library.deep_research`` researched it.
        """
        timestamp = _as_utc(now)
        summary = INTERRUPTED_RESEARCH_SUMMARY
        runs = list(
            self._session.scalars(
                select(IdentificationRunModel).where(
                    IdentificationRunModel.status.in_(("queued", "running"))
                )
            )
        )
        for run in runs:
            attempts = list(
                self._session.scalars(
                    select(ProviderLookupAttemptModel).where(
                        ProviderLookupAttemptModel.identification_run_id == run.id,
                        ProviderLookupAttemptModel.completed_at.is_(None),
                    )
                )
            )
            for attempt in attempts:
                attempt.status = "failed_retryable"
                attempt.error = summary
                attempt.completed_at = timestamp
                job = self._session.get(ProviderLookupJobModel, attempt.provider_lookup_job_id)
                if job is not None and job.status in {"queued", "running"}:
                    job.status = "failed_retryable"
                    job.last_error = summary
                    job.next_attempt_at = timestamp
                    job.lease_owner = None
                    job.lease_expires_at = None
                    job.updated_at = timestamp
            run.status = "failed"
            run.final_disposition = "failed_retryable"
            run.summary = summary
            run.completed_at = timestamp
            inventory = self._session.get(InventoryRecordModel, run.inventory_record_id)
            if inventory is not None and inventory.current_identification_run_id == run.id:
                inventory.provider_lookup_state = "failed_retryable"
                inventory.identification_state = "failed"
                inventory.review_state = "not_ready"
                inventory.unresolved_reason = summary
                inventory.candidate_count = 0
                inventory.pipeline_updated_at = timestamp
        fingerprint_rows = list(
            self._session.scalars(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.fingerprint_state == "running"
                )
            )
        )
        for inventory in fingerprint_rows:
            inventory.fingerprint_state = "queued"
            inventory.provider_lookup_state = "not_started"
            if not (is_carried(inventory) or is_settled(inventory)):
                # 0.8.13 (part X): an identification carried through a write stays.
                inventory.identification_state = "not_started"
            inventory.review_state = "not_ready"
            inventory.unresolved_reason = (
                "Fingerprinting was interrupted by application shutdown and is queued to retry."
            )
            inventory.pipeline_updated_at = timestamp
        self._session.flush()
        return len(runs) + len(fingerprint_rows)

    def release_failed_identification_run(
        self,
        run_id: str,
        *,
        reason: str,
        now: datetime,
        summary_kind: ResearchSummaryKind | None = None,
    ) -> bool:
        """Close a run that stopped on an unexpected error and release its source (0.7.29).

        Example: Deep Research of Prince of Egypt "Humanity" raised in the
        middle of its run, which left the run "running", a catalog lookup job and its attempts
        "running", and the source "querying"/"running" until the application restarted; each
        later research of it did the same. Every open attempt of the run is closed
        ``failed_terminal`` with the reason, and so is its job while the job is still open (an
        unexpected error is not a provider outage, so no back-off retry is queued for it). The
        run fails, and while it is the source's current run the source shows identification
        ``failed`` and provider state ``failed_terminal`` with the reason, which the next
        ``library.process`` pass researches again. Returns False, changing nothing, when the
        run is already terminal.
        """

        run = self._session.get(IdentificationRunModel, run_id)
        if run is None:
            raise LookupError(f"Identification run {run_id} does not exist.")
        if run.status not in {"queued", "running"} or run.completed_at is not None:
            return False
        clean_reason = " ".join(reason.split())[:500]
        if not clean_reason:
            raise ValueError("Failed identification reason must not be blank.")
        timestamp = _as_utc(now)
        attempts = list(
            self._session.scalars(
                select(ProviderLookupAttemptModel).where(
                    ProviderLookupAttemptModel.identification_run_id == run.id,
                    ProviderLookupAttemptModel.completed_at.is_(None),
                )
            )
        )
        for attempt in attempts:
            attempt.status = "failed_terminal"
            attempt.error = clean_reason
            attempt.completed_at = timestamp
            job = self._session.get(ProviderLookupJobModel, attempt.provider_lookup_job_id)
            if job is not None and job.status in {"queued", "running"}:
                job.status = "failed_terminal"
                job.last_error = clean_reason
                job.last_http_status = None
                job.attempt_count += 1
                job.next_attempt_at = None
                job.lease_owner = None
                job.lease_expires_at = None
                job.updated_at = timestamp
        run.status = "failed"
        run.final_disposition = "failed_terminal"
        run.summary = clean_reason
        run.summary_kind = summary_kind
        run.completed_at = timestamp
        inventory = self._session.get(InventoryRecordModel, run.inventory_record_id)
        if inventory is not None and inventory.current_identification_run_id == run.id:
            inventory.provider_lookup_state = "failed_terminal"
            inventory.identification_state = "failed"
            inventory.review_state = "not_ready"
            inventory.unresolved_reason = clean_reason
            inventory.candidate_count = 0
            inventory.pipeline_updated_at = timestamp
        self._session.flush()
        return True

    def mark_identification_running(self, run_id: str, *, now: datetime) -> None:
        """Make the active provider-query lifecycle truthful before network I/O."""
        run = self._session.get(IdentificationRunModel, run_id)
        if run is None:
            raise LookupError(f"Identification run {run_id} does not exist.")
        _require_active_identification_run(run)
        timestamp = _as_utc(now)
        run.status = "running"
        run.started_at = timestamp
        inventory = self._session.get(InventoryRecordModel, run.inventory_record_id)
        if inventory is not None and inventory.current_identification_run_id == run.id:
            inventory.identification_state = "querying"
            inventory.pipeline_updated_at = timestamp
        self._session.flush()

    def mark_provider_lookup_running(
        self,
        job_id: str,
        *,
        attempt_id: str | None,
        identification_run_id: str,
        now: datetime,
    ) -> None:
        """Mark one provider request and its current projection as running.

        0.7.29: when another attempt closed the job after this attempt was queued, only this
        attempt is marked running and the job keeps its terminal outcome; see
        ``finish_provider_lookup``. Without an open attempt a terminal job is still refused.
        """
        job = self._session.get(ProviderLookupJobModel, job_id)
        if job is None:
            raise LookupError(f"Provider lookup job {job_id} does not exist.")
        job_is_open = job.status in {"queued", "running"}
        if not job_is_open and attempt_id is None:
            raise ValueError("Provider lookup job is already terminal.")
        run = self._session.get(IdentificationRunModel, identification_run_id)
        if run is None:
            raise LookupError(f"Identification run {identification_run_id} does not exist.")
        _require_active_identification_run(run)
        attempt: ProviderLookupAttemptModel | None = None
        if attempt_id is not None:
            attempt = self._session.get(ProviderLookupAttemptModel, attempt_id)
            if attempt is None:
                raise LookupError(f"Provider lookup attempt {attempt_id} does not exist.")
            if attempt.identification_run_id != identification_run_id:
                raise ValueError("Provider lookup attempt does not belong to the selected run.")
            if attempt.provider_lookup_job_id != job.id:
                raise ValueError("Provider lookup attempt does not belong to the selected job.")
            if attempt.completed_at is not None:
                raise ValueError("Provider lookup attempt is already terminal.")
        timestamp = _as_utc(now)
        if job_is_open:
            job.status = "running"
            job.updated_at = timestamp
        if attempt is not None:
            attempt.status = "running"
        inventory = self._session.get(InventoryRecordModel, run.inventory_record_id)
        if inventory is not None and inventory.current_identification_run_id == run.id:
            inventory.provider_lookup_state = "running"
            inventory.identification_state = "querying"
            inventory.pipeline_updated_at = timestamp
        self._session.flush()

    def fingerprint_row(
        self,
        *,
        fingerprint_payload: str,
        duration_seconds: float,
        generated_at: datetime,
        algorithm: str = "chromaprint",
        algorithm_version: str = "2",
    ) -> FingerprintModel:
        """Deduplicate a measurement without changing any research or Review decision."""

        payload = fingerprint_payload.strip()
        if not payload:
            raise ValueError("Fingerprint payload must not be blank.")
        if len(payload) > MAX_FINGERPRINT_PAYLOAD_CHARS:
            raise ValueError(
                "Fingerprint payload must contain at most "
                f"{MAX_FINGERPRINT_PAYLOAD_CHARS} characters."
            )
        if (
            isinstance(duration_seconds, bool)
            or not math.isfinite(duration_seconds)
            or duration_seconds <= 0
        ):
            raise ValueError("Fingerprint duration must be a positive finite value.")
        duration_ms = round(duration_seconds * 1000)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        timestamp = _as_utc(generated_at)
        self._session.execute(
            sqlite_insert(FingerprintModel)
            .values(
                algorithm=algorithm,
                algorithm_version=algorithm_version,
                duration_ms=duration_ms,
                fingerprint_payload=payload,
                fingerprint_digest=digest,
                generated_at=timestamp,
            )
            .on_conflict_do_nothing(
                index_elements=(
                    FingerprintModel.algorithm,
                    FingerprintModel.algorithm_version,
                    FingerprintModel.duration_ms,
                    FingerprintModel.fingerprint_digest,
                )
            )
        )
        model = self._session.scalar(
            select(FingerprintModel).where(
                FingerprintModel.algorithm == algorithm,
                FingerprintModel.algorithm_version == algorithm_version,
                FingerprintModel.duration_ms == duration_ms,
                FingerprintModel.fingerprint_digest == digest,
            )
        )
        if model is None:
            raise RuntimeError("Atomic fingerprint upsert did not retain its row.")
        return model

    def attach_fingerprint(
        self,
        *,
        inventory_record_id: int,
        fingerprint_payload: str,
        duration_seconds: float,
        generated_at: datetime,
        algorithm: str = "chromaprint",
        algorithm_version: str = "2",
        expected_size_bytes: int | None = None,
        expected_modified_time_ns: int | None = None,
        engine_version: int | None = None,
    ) -> FingerprintRecord:
        """Deduplicate and attach one fingerprint to an inventory projection.

        0.8.x (unreleased; part Y): a success clears an earlier failure's kind and decoded share
        and records ``engine_version`` when given (migration 0090)."""
        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if inventory is None:
            raise LookupError(f"Inventory record {inventory_record_id} does not exist.")
        if (expected_size_bytes is None) != (expected_modified_time_ns is None):
            raise ValueError("Expected source size and mtime must be supplied together.")

        timestamp = _as_utc(generated_at)
        model = self.fingerprint_row(
            fingerprint_payload=fingerprint_payload,
            duration_seconds=duration_seconds,
            generated_at=timestamp,
            algorithm=algorithm,
            algorithm_version=algorithm_version,
        )
        duration_ms = model.duration_ms
        payload = fingerprint_payload.strip()
        # 0.8.x (unreleased; part Z, migration 0091): the payload is stored once, in the
        # fingerprint row, when ``database_compression`` is on and that row holds exactly it.
        shared = compression_enabled() and model.fingerprint_payload == payload
        stored = None if shared else payload

        if expected_size_bytes is not None and expected_modified_time_ns is not None:
            # 0.8.13 (part X): an identification carried through BeatNeat's own write stays
            # when the new fingerprint is the audio it was made on (db.identification_carry).
            keeps = carried_state_survives(self._session, inventory, model.id)
            # A retry after an outside change still owes a proposal. A converted song
            # needs new measurements even though its journal kept the recording.
            review = inventory.review_state != "not_ready" and (
                inventory.current_fingerprint_id is None
                or inventory.current_fingerprint_id == model.id
                or self.unavailable_fingerprint_reason(inventory.current_fingerprint_id) is not None
            )
            # The same audio again: what its research settled stays, with the run that did.
            review = review or (
                inventory.current_fingerprint_id == model.id and is_settled(inventory)
            )
            attached = self._session.connection().execute(
                update(InventoryRecordModel)
                .where(
                    InventoryRecordModel.id == inventory_record_id,
                    InventoryRecordModel.size_bytes == expected_size_bytes,
                    InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
                    InventoryRecordModel.fingerprint_state == "running",
                )
                .values(
                    current_fingerprint_id=model.id,
                    current_identification_run_id=inventory.current_identification_run_id
                    if review
                    else None,
                    fingerprint_stored=stored,
                    fingerprint_shared=shared,
                    fingerprint_duration_seconds=duration_ms / 1000,
                    fingerprinted_at=timestamp,
                    fingerprint_state="ready",
                    provider_lookup_state="not_started",
                    identification_state=(
                        inventory.identification_state if keeps or review else "not_started"
                    ),
                    confidence_score=inventory.confidence_score if review else None,
                    recording_confidence_band=inventory.recording_confidence_band
                    if review
                    else "unmatched",
                    release_confidence_score=inventory.release_confidence_score if review else None,
                    release_confidence_band=inventory.release_confidence_band
                    if review
                    else "unmatched",
                    review_state=inventory.review_state if review else "not_ready",
                    unresolved_reason=inventory.unresolved_reason if review else None,
                    candidate_count=inventory.candidate_count if review else 0,
                    identified_at=inventory.identified_at if keeps or review else None,
                    pipeline_updated_at=timestamp,
                    fingerprint_failure_kind=None,
                    fingerprint_decoded_share=None,
                    **(
                        {}
                        if engine_version is None
                        else {"fingerprint_engine_version": engine_version}
                    ),
                )
                .execution_options(synchronize_session=False)
            )
            if attached.rowcount != 1:
                raise StaleFingerprintSourceError(
                    "Inventory source changed while fingerprint generation was running."
                )
            self._session.expire(inventory)
        else:
            if (
                inventory.current_fingerprint_id is not None
                and inventory.current_fingerprint_id != model.id
                and not carried_state_survives(self._session, inventory, model.id)
            ):
                _reset_identification_projection(inventory)
            inventory.current_fingerprint_id = model.id
            inventory.fingerprint_stored = stored
            inventory.fingerprint_shared = shared
            inventory.fingerprint_duration_seconds = duration_ms / 1000
            inventory.fingerprinted_at = timestamp
            inventory.fingerprint_state = "ready"
            inventory.provider_lookup_state = "not_started"
            inventory.pipeline_updated_at = timestamp
            inventory.fingerprint_failure_kind = None
            inventory.fingerprint_decoded_share = None
            if engine_version is not None:
                inventory.fingerprint_engine_version = engine_version
        self._session.flush()
        return _fingerprint_record(model)

    def confirm_current_fingerprint(
        self,
        *,
        inventory_record_id: int,
        fingerprint_id: int,
        expected_size_bytes: int,
        expected_modified_time_ns: int,
        confirmed_at: datetime,
    ) -> bool:
        """A fresh fingerprint equal to the current one (0.7.94 part B, A1): only its time.

        The research completion pass refreshes a fingerprint research flagged as disagreeing with
        the AcoustID match. When the fresh fingerprint is the stored one, attaching it again
        would reset the identification projection (its current run and Review state) for
        nothing; this records when the stored fingerprint was confirmed (``fingerprinted_at``)
        and nothing else, for the exact source snapshot and fingerprint. Returns whether the row
        still matched.
        """

        result = cast(
            CursorResult[Any],
            self._session.execute(
                update(InventoryRecordModel)
                .where(
                    InventoryRecordModel.id == inventory_record_id,
                    InventoryRecordModel.current_fingerprint_id == fingerprint_id,
                    InventoryRecordModel.size_bytes == expected_size_bytes,
                    InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
                )
                .values(fingerprinted_at=_as_utc(confirmed_at))
                .execution_options(synchronize_session=False)
            ),
        )
        return result.rowcount == 1

    def link_stored_fingerprint(self, inventory_record_id: int) -> bool:
        """Link the fingerprint a record holds without one of the ``fingerprints`` rows (0.9.9).

        An audio repair stores the repaired file's fingerprint on the record. When the file had
        none before, nothing linked it: the track counted as fingerprinted, so it never got
        another one, and research refused it for good. Whether the record has a link now."""

        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if (
            inventory is None
            or inventory.current_fingerprint_id is not None
            or inventory.fingerprint_state != "ready"
            or not inventory.fingerprint
            or not inventory.fingerprint_duration_seconds
        ):
            return False
        inventory.current_fingerprint_id = self.fingerprint_row(
            fingerprint_payload=inventory.fingerprint,
            duration_seconds=inventory.fingerprint_duration_seconds,
            generated_at=_as_utc(inventory.fingerprinted_at or datetime.now(UTC)),
        ).id
        self._session.flush()
        return True

    def attach_unavailable_fingerprint(
        self,
        *,
        inventory_record_id: int,
        duration_seconds: float,
        reason: str,
        generated_at: datetime,
        expected_size_bytes: int,
        expected_modified_time_ns: int,
        state: Literal["failed", "too_short"] = "failed",
        engine_version: int | None = None,
        failure_kind: str | None = None,
        decoded_share: float | None = None,
    ) -> bool:
        """Fail the running fingerprint claim but keep the track researchable (0.7.18).

        0.7.96 part B: ``state`` ``too_short`` records a clip shorter than 3 s,
        which Chromaprint cannot fingerprint, with the same anchor (no failure).

        fpcalc could not decode this exact source snapshot. The fingerprint stays ``failed``
        with its reason, and the inventory gets a source-bound "unavailable" fingerprint row so
        identification runs (which always reference a fingerprint) can research the track from
        its tags, filename and media duration. No AcoustID lookup, audio cohort or duplicate
        group ever uses this row. Returns False when the claim is no longer current.
        """

        if (
            isinstance(duration_seconds, bool)
            or not math.isfinite(duration_seconds)
            or duration_seconds <= 0
        ):
            raise ValueError("An unavailable-fingerprint anchor needs a positive media duration.")
        clean_reason = " ".join(reason.split())[:500] or "fpcalc could not decode the audio."
        timestamp = _as_utc(generated_at)
        anchor_id = self.unavailable_fingerprint_row(
            inventory_record_id=inventory_record_id,
            size_bytes=expected_size_bytes,
            modified_time_ns=expected_modified_time_ns,
            duration_seconds=duration_seconds,
            reason=clean_reason,
            generated_at=timestamp,
        )
        # 0.8.13 (part X): a carried identification stays unless research ran on decoded audio.
        from beatneat.db.proposal_continuity import has_live_proposal

        current = self._session.get(InventoryRecordModel, inventory_record_id)
        review = current is not None and has_live_proposal(self._session, current)
        keeps = current is not None and carried_state_survives(self._session, current, anchor_id)
        attached = self._session.connection().execute(
            update(InventoryRecordModel)
            .where(
                InventoryRecordModel.id == inventory_record_id,
                InventoryRecordModel.size_bytes == expected_size_bytes,
                InventoryRecordModel.modified_time_ns == expected_modified_time_ns,
                InventoryRecordModel.fingerprint_state == "running",
            )
            .values(
                current_fingerprint_id=anchor_id,
                fingerprint_state=state,
                fingerprint_stored=None,
                fingerprint_shared=False,
                fingerprint_duration_seconds=None,
                fingerprinted_at=None,
                **(
                    {}
                    if review
                    else dict(
                        current_identification_run_id=None,
                        provider_lookup_state="not_started",
                        identification_state=(
                            current.identification_state
                            if keeps and current is not None
                            else "not_started"
                        ),
                        confidence_score=None,
                        recording_confidence_band="unmatched",
                        release_confidence_score=None,
                        release_confidence_band="unmatched",
                        review_state="not_ready",
                        unresolved_reason=clean_reason,
                        candidate_count=0,
                        identified_at=current.identified_at
                        if keeps and current is not None
                        else None,
                    )
                ),
                pipeline_updated_at=timestamp,
                # 0.8.x (unreleased; part Y, migration 0090): the attempt's engine and why.
                fingerprint_engine_version=engine_version,
                fingerprint_failure_kind=None if state == "too_short" else failure_kind,
                fingerprint_decoded_share=None if state == "too_short" else decoded_share,
            )
            .execution_options(synchronize_session=False)
        )
        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if inventory is not None:
            self._session.expire(inventory)
        return attached.rowcount == 1

    def unavailable_fingerprint_row(
        self,
        *,
        inventory_record_id: int,
        size_bytes: int,
        modified_time_ns: int,
        duration_seconds: float,
        reason: str,
        generated_at: datetime,
    ) -> int:
        """The id of the row that stands for exactly this file having no fingerprint."""

        payload = (
            f"{UNAVAILABLE_FINGERPRINT_ALGORITHM}:v1:{inventory_record_id}:"
            f"{size_bytes}:{modified_time_ns}\n{reason}"
        )
        duration_ms = round(duration_seconds * 1000)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        identity = (
            FingerprintModel.algorithm == UNAVAILABLE_FINGERPRINT_ALGORITHM,
            FingerprintModel.algorithm_version == "1",
            FingerprintModel.duration_ms == duration_ms,
            FingerprintModel.fingerprint_digest == digest,
        )
        self._session.execute(
            sqlite_insert(FingerprintModel)
            .values(
                algorithm=UNAVAILABLE_FINGERPRINT_ALGORITHM,
                algorithm_version="1",
                duration_ms=duration_ms,
                fingerprint_payload=payload,
                fingerprint_digest=digest,
                generated_at=generated_at,
            )
            .on_conflict_do_nothing(
                index_elements=(
                    FingerprintModel.algorithm,
                    FingerprintModel.algorithm_version,
                    FingerprintModel.duration_ms,
                    FingerprintModel.fingerprint_digest,
                )
            )
        )
        found = self._session.scalar(select(FingerprintModel.id).where(*identity))
        if found is None:
            raise RuntimeError("Atomic unavailable-fingerprint upsert did not retain its row.")
        return int(found)

    def unavailable_fingerprint_reason(self, fingerprint_id: int | None) -> str | None:
        """Why Chromaprint could not fingerprint the source, for an unavailable anchor only."""

        if fingerprint_id is None:
            return None
        model = self._session.get(FingerprintModel, fingerprint_id)
        if model is None or model.algorithm != UNAVAILABLE_FINGERPRINT_ALGORITHM:
            return None
        _identity, _separator, reason = model.fingerprint_payload.partition("\n")
        return reason.strip() or None

    def enqueue_provider_lookup(
        self,
        *,
        fingerprint_id: int,
        provider: str,
        lookup_kind: str,
        lookup_identity: str | None = None,
        request_summary: str,
        now: datetime,
        identification_run_id: str | None = None,
    ) -> ProviderLookupJobRecord:
        """Create one hashed provider work item or return its existing equivalent."""
        provider_name = _bounded_token(provider, "Provider")
        lookup_name = _bounded_token(lookup_kind, "Lookup kind")
        summary = request_summary.strip()
        if not summary:
            raise ValueError("Request summary must not be blank.")
        identity = "" if lookup_identity is None else lookup_identity.strip()
        if len(identity) > 128:
            raise ValueError("Lookup identity must contain at most 128 characters.")
        fingerprint = self._session.get(FingerprintModel, fingerprint_id)
        if fingerprint is None:
            raise LookupError(f"Fingerprint {fingerprint_id} does not exist.")
        run: IdentificationRunModel | None = None
        if identification_run_id is not None:
            run = self._session.get(IdentificationRunModel, identification_run_id)
            if run is None:
                raise LookupError(f"Identification run {identification_run_id} does not exist.")
            _require_active_identification_run(run)
            if run.fingerprint_id != fingerprint_id:
                raise ValueError("Provider attempt fingerprint must match its identification run.")

        canonical = "\0".join(
            (
                provider_name,
                lookup_name,
                fingerprint.algorithm,
                fingerprint.algorithm_version,
                str(fingerprint.duration_ms),
                fingerprint.fingerprint_digest,
                identity,
            )
        )
        lookup_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        model = self._session.scalar(
            select(ProviderLookupJobModel).where(
                ProviderLookupJobModel.provider == provider_name,
                ProviderLookupJobModel.lookup_kind == lookup_name,
                ProviderLookupJobModel.lookup_key == lookup_key,
            )
        )
        timestamp = _as_utc(now)
        if model is None:
            model = ProviderLookupJobModel(
                id=str(uuid4()),
                fingerprint_id=fingerprint_id,
                provider=provider_name,
                lookup_kind=lookup_name,
                lookup_key=lookup_key,
                request_summary=summary,
                status="queued",
                attempt_count=0,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._session.add(model)
            self._session.flush()

        model.status = "queued"
        model.next_attempt_at = None
        model.updated_at = timestamp
        attempt_id: str | None = None
        if run is not None:
            attempt = ProviderLookupAttemptModel(
                id=str(uuid4()),
                identification_run_id=run.id,
                provider_lookup_job_id=model.id,
                status="queued",
                created_at=timestamp,
            )
            self._session.add(attempt)
            self._session.flush()
            attempt_id = attempt.id

        projection_update = update(InventoryRecordModel).where(
            InventoryRecordModel.current_fingerprint_id == fingerprint_id
        )
        if identification_run_id is not None:
            projection_update = projection_update.where(
                InventoryRecordModel.current_identification_run_id == identification_run_id
            )
        self._session.execute(
            projection_update.values(provider_lookup_state="queued", pipeline_updated_at=timestamp)
        )
        self._session.flush()
        return _provider_lookup_record(model, attempt_id=attempt_id)

    def begin_identification_run(
        self,
        *,
        inventory_record_id: int,
        resolver_version: str,
        scoring_policy_version: str,
        now: datetime,
    ) -> IdentificationRunRecord:
        """Start an auditable run without implying that any provider matched."""
        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if inventory is None:
            raise LookupError(f"Inventory record {inventory_record_id} does not exist.")
        if inventory.current_fingerprint_id is None:
            self.link_stored_fingerprint(inventory_record_id)
        if inventory.current_fingerprint_id is None:
            raise ValueError("Identification requires a current fingerprint.")
        resolver = _bounded_token(resolver_version, "Resolver version")
        scoring = _bounded_token(scoring_policy_version, "Scoring policy version")
        timestamp = _as_utc(now)
        model = IdentificationRunModel(
            id=str(uuid4()),
            inventory_record_id=inventory.id,
            fingerprint_id=inventory.current_fingerprint_id,
            source_size_bytes=inventory.size_bytes,
            source_modified_time_ns=inventory.modified_time_ns,
            resolver_version=resolver,
            scoring_policy_version=scoring,
            status="queued",
            created_at=timestamp,
        )
        self._session.add(model)
        self._session.flush()
        inventory.current_identification_run_id = model.id
        inventory.provider_lookup_state = "queued"
        inventory.identification_state = "queued"
        inventory.confidence_score = None
        inventory.recording_confidence_band = "unmatched"
        inventory.release_confidence_score = None
        inventory.release_confidence_band = "unmatched"
        inventory.review_state = "not_ready"
        inventory.unresolved_reason = None
        inventory.candidate_count = 0
        inventory.pipeline_updated_at = timestamp
        self._session.flush()
        return _identification_run_record(model)

    def finish_provider_lookup(
        self,
        job_id: str,
        *,
        status: Literal["succeeded", "no_match", "failed_retryable", "failed_terminal", "blocked"],
        now: datetime,
        attempt_id: str | None = None,
        http_status: int | None = None,
        error: str | None = None,
    ) -> None:
        """Persist one terminal provider attempt without retaining response bodies.

        0.7.29: a terminal job is never finished again. A job is one deduplicated request that
        every research run asks afresh: ``enqueue_provider_lookup`` re-queues it with a new
        attempt (that is how a due retry, or any later research, asks again). When two open
        attempts share the job and the other one closes it first, this attempt records its own
        outcome and the job keeps the terminal outcome it already has (no second attempt count,
        no new back-off), the rule startup recovery has always applied to an interrupted
        attempt of a job that is already terminal. Before, the second close raised "Provider
        lookup job is already terminal." and aborted the whole ``library.process`` batch
        (seen with Prince of Egypt "Humanity"). Without an open attempt a terminal job is
        still refused.
        """
        model = self._session.get(ProviderLookupJobModel, job_id)
        if model is None:
            raise LookupError(f"Provider lookup job {job_id} does not exist.")
        job_is_open = model.status in {"queued", "running"}
        if not job_is_open and attempt_id is None:
            raise ValueError("Provider lookup job is already terminal.")
        attempt: ProviderLookupAttemptModel | None = None
        if attempt_id is not None:
            attempt = self._session.get(ProviderLookupAttemptModel, attempt_id)
            if attempt is None:
                raise LookupError(f"Provider lookup attempt {attempt_id} does not exist.")
            if attempt.provider_lookup_job_id != model.id:
                raise ValueError("Provider lookup attempt does not belong to the selected job.")
            run = self._session.get(IdentificationRunModel, attempt.identification_run_id)
            if run is None:
                raise LookupError(
                    f"Identification run {attempt.identification_run_id} does not exist."
                )
            _require_active_identification_run(run)
            if attempt.completed_at is not None:
                raise ValueError("Provider lookup attempt is already terminal.")
        clean_error = None if error is None else error.strip()[:500]
        if not job_is_open and attempt is not None:
            attempt.status = status
            attempt.http_status = http_status
            attempt.error = clean_error
            attempt.completed_at = _as_utc(now)
            self._session.flush()
            return
        model.status = status
        model.attempt_count += 1
        model.last_http_status = http_status
        model.last_error = clean_error
        model.lease_owner = None
        model.lease_expires_at = None
        model.updated_at = _as_utc(now)
        model.next_attempt_at = (
            model.updated_at + _provider_retry_delay(model)
            if status == "failed_retryable"
            else None
        )
        if attempt is not None:
            attempt.status = status
            attempt.http_status = http_status
            attempt.error = model.last_error
            attempt.completed_at = _as_utc(now)
        self._session.flush()

    def next_provider_retry_at(self, fingerprint_id: int) -> datetime | None:
        """Return the earliest historical job time for an explicit fingerprint audit."""

        value = self._session.scalar(
            select(ProviderLookupJobModel.next_attempt_at)
            .where(
                ProviderLookupJobModel.fingerprint_id == fingerprint_id,
                ProviderLookupJobModel.status == "failed_retryable",
                ProviderLookupJobModel.next_attempt_at.is_not(None),
            )
            .order_by(ProviderLookupJobModel.next_attempt_at, ProviderLookupJobModel.id)
            .limit(1)
        )
        return None if value is None else _as_utc(value)

    def next_current_inventory_retry_at(self, inventory_id: int) -> datetime | None:
        """Return backoff only for failed attempts in this source's current research run."""
        value = self._session.scalar(
            select(ProviderLookupJobModel.next_attempt_at)
            .select_from(InventoryRecordModel)
            .join(
                ProviderLookupJobModel,
                ProviderLookupJobModel.fingerprint_id
                == InventoryRecordModel.current_fingerprint_id,
            )
            .where(
                InventoryRecordModel.id == inventory_id,
                ProviderLookupJobModel.status == "failed_retryable",
                ProviderLookupJobModel.next_attempt_at.is_not(None),
                _current_inventory_retry_attempt(),
            )
            .order_by(ProviderLookupJobModel.next_attempt_at, ProviderLookupJobModel.id)
            .limit(1)
        )
        return None if value is None else _as_utc(value)

    def fingerprint_lookup_owed(self, inventory_id: int, *, now: datetime) -> bool:
        """Whether the record's current fingerprint still owes its AcoustID lookup (0.8.x).

        Example: AcoustID refused every lookup (a rejected key, HTTP 400): the records
        were then researched without a fingerprint match and left "identified", so a later
        ``library.process`` never asked AcoustID again. A lookup the provider refused (its key:
        the job ``blocked`` with ``[credential]``; a quota or an outage: ``failed_retryable``,
        once its back-off is due) is owed, whatever research did since. A lookup
        blocked by a missing personal key is also owed. A missing application key
        or cancellation leaves a lookup outside this retry path. A lookup the provider
        answered (``succeeded``, ``no_match``) or refused for this file's own request
        (``failed_terminal``) is not. Rows of before 0.8.x that recorded
        AcoustID's HTTP 400, 401 or 403 as terminal are owed once; the retry stores the new
        classification.
        """

        rows = self._session.execute(
            select(
                ProviderLookupJobModel.status,
                ProviderLookupJobModel.next_attempt_at,
                ProviderLookupJobModel.last_error,
            )
            .select_from(InventoryRecordModel)
            .join(
                ProviderLookupJobModel,
                ProviderLookupJobModel.fingerprint_id
                == InventoryRecordModel.current_fingerprint_id,
            )
            .where(
                InventoryRecordModel.id == inventory_id,
                ProviderLookupJobModel.provider == "acoustid",
                ProviderLookupJobModel.lookup_kind == "fingerprint",
            )
            .order_by(ProviderLookupJobModel.updated_at.desc(), ProviderLookupJobModel.id)
            .limit(1)
        ).first()
        if rows is None:
            return False
        status, next_attempt_at, last_error = rows
        if status == "blocked":
            # Only a key AcoustID refused ("[credential]"): a lookup blocked because no key was
            # configured or the run was cancelled asked AcoustID nothing, and processing
            # identifies such a record anyway while its state says so.
            return (last_error or "").rstrip().endswith("[credential]")
        if status == "failed_retryable":
            return next_attempt_at is None or _as_utc(next_attempt_at) <= _as_utc(now)
        if status == "failed_terminal":
            return (last_error or "").strip() in LEGACY_OWED_ACOUSTID_ERRORS
        return False

    def next_current_candidate_release_retry(
        self, candidate_id: str
    ) -> tuple[str, datetime] | None:
        """Bind a retained proposal to a current-run failed release-provider attempt.

        A fingerprint's historical failures or unrelated AcoustID work do not establish
        that this proposal's original-album research is still waiting on a provider.
        This read-only classification is retry eligibility, never write authority.
        """
        row = self._session.execute(
            select(
                IdentificationRunModel.id,
                ProviderLookupJobModel.next_attempt_at,
            )
            .select_from(IdentificationCandidateModel)
            .join(
                InventoryRecordModel,
                IdentificationCandidateModel.inventory_record_id == InventoryRecordModel.id,
            )
            .join(
                IdentificationRunModel,
                IdentificationCandidateModel.identification_run_id == IdentificationRunModel.id,
            )
            .join(
                ProviderLookupAttemptModel,
                ProviderLookupAttemptModel.identification_run_id == IdentificationRunModel.id,
            )
            .join(
                ProviderLookupJobModel,
                ProviderLookupAttemptModel.provider_lookup_job_id == ProviderLookupJobModel.id,
            )
            .where(
                IdentificationCandidateModel.id == candidate_id,
                IdentificationRunModel.id == InventoryRecordModel.current_identification_run_id,
                IdentificationRunModel.inventory_record_id == InventoryRecordModel.id,
                IdentificationRunModel.fingerprint_id
                == InventoryRecordModel.current_fingerprint_id,
                ProviderLookupJobModel.fingerprint_id
                == InventoryRecordModel.current_fingerprint_id,
                InventoryRecordModel.provider_lookup_state.in_(
                    ("partial", "failed_retryable", "queued", "running")
                ),
                ProviderLookupJobModel.provider.in_(("musicbrainz", "original-album-catalog")),
                ProviderLookupJobModel.status == "failed_retryable",
                ProviderLookupAttemptModel.status == "failed_retryable",
                ProviderLookupJobModel.next_attempt_at.is_not(None),
            )
            .order_by(ProviderLookupJobModel.next_attempt_at, ProviderLookupJobModel.id)
            .limit(1)
        ).first()
        if row is None or row[1] is None:
            return None
        return row[0], _as_utc(row[1])

    def list_provider_retries(
        self,
        *,
        now: datetime,
        limit: int = 1000,
        due_only: bool = False,
        normalized_paths: Sequence[str] | None = None,
        included_providers: Sequence[str] | None = None,
        current_attempts_only: bool = False,
        exclude_settled_research: bool = False,
    ) -> tuple[ProviderRetryRecord, ...]:
        """List current inventory paths with persistent provider retries in deterministic order.

        ``exclude_settled_research`` (0.7.17) drops a path's row when the path's current research
        run completed after the job last failed without needing it: researching that path again
        would not retry the job, so a drain must not spend a slot on it.
        """

        if not 1 <= limit <= 10_000:
            raise ValueError("Provider retry limit must be between 1 and 10,000.")
        timestamp = _as_utc(now)
        specific_identity = case(
            (
                InventoryRecordModel.title.is_not(None)
                & InventoryRecordModel.artist.is_not(None)
                & (func.lower(func.trim(InventoryRecordModel.artist)) != "various artists"),
                50,
            ),
            else_=0,
        )
        priority_score = (
            specific_identity
            + case((InventoryRecordModel.album.is_(None), 20), else_=0)
            + case((InventoryRecordModel.date.is_(None), 10), else_=0)
            + case((InventoryRecordModel.genre.is_(None), 8), else_=0)
            + case((InventoryRecordModel.artwork_count == 0, 6), else_=0)
        ).label("priority_score")
        statement = (
            select(
                InventoryRecordModel.path,
                ProviderLookupJobModel.provider,
                ProviderLookupJobModel.lookup_kind,
                ProviderLookupJobModel.attempt_count,
                ProviderLookupJobModel.next_attempt_at,
                ProviderLookupJobModel.last_error,
                ProviderLookupJobModel.last_http_status,
                priority_score,
                InventoryRecordModel.album,
                InventoryRecordModel.date,
                InventoryRecordModel.genre,
                InventoryRecordModel.artwork_count,
            )
            .join(
                ProviderLookupJobModel,
                ProviderLookupJobModel.fingerprint_id
                == InventoryRecordModel.current_fingerprint_id,
            )
            .where(
                ProviderLookupJobModel.status == "failed_retryable",
                ProviderLookupJobModel.next_attempt_at.is_not(None),
            )
        )
        if normalized_paths is not None:
            if not normalized_paths:
                return ()
            statement = statement.where(
                InventoryRecordModel.normalized_path.in_(tuple(dict.fromkeys(normalized_paths)))
            )
        else:
            statement = statement.where(*library_files(self._session, intake=True))
        if current_attempts_only:
            statement = statement.where(_current_inventory_retry_attempt())
        if exclude_settled_research:
            statement = statement.where(~_inventory_research_settled_without_job())
        if included_providers is not None:
            normalized_included_providers = tuple(
                dict.fromkeys(
                    " ".join(provider.split()).casefold()
                    for provider in included_providers
                    if provider.strip()
                )
            )
            if not normalized_included_providers:
                return ()
            statement = statement.where(
                ProviderLookupJobModel.provider.in_(normalized_included_providers)
            )
        if due_only:
            statement = statement.where(ProviderLookupJobModel.next_attempt_at <= timestamp)
        rows = self._session.execute(
            statement.order_by(
                case((ProviderLookupJobModel.next_attempt_at <= timestamp, 0), else_=1),
                priority_score.desc(),
                ProviderLookupJobModel.next_attempt_at,
                ProviderLookupJobModel.attempt_count,
                InventoryRecordModel.normalized_path,
                ProviderLookupJobModel.id,
            ).limit(limit)
        )
        return tuple(
            ProviderRetryRecord(
                path=str(path),
                provider=str(provider),
                lookup_kind=str(lookup_kind),
                attempt_count=int(attempt_count),
                next_attempt_at=_as_utc(next_attempt_at),
                last_error=None if last_error is None else str(last_error),
                due=_as_utc(next_attempt_at) <= timestamp,
                priority_score=int(score),
                priority_reason=_provider_retry_priority_reason(
                    album=album,
                    date_value=date_value,
                    genre=genre,
                    artwork_count=int(artwork_count or 0),
                    score=int(score),
                ),
                failure_kind=_provider_retry_failure_kind(
                    last_error=None if last_error is None else str(last_error),
                    last_http_status=(None if last_http_status is None else int(last_http_status)),
                ),
            )
            for (
                path,
                provider,
                lookup_kind,
                attempt_count,
                next_attempt_at,
                last_error,
                last_http_status,
                score,
                album,
                date_value,
                genre,
                artwork_count,
            ) in rows
        )

    def provider_retry_provider_names(
        self,
        *,
        now: datetime,
        due_only: bool = False,
    ) -> tuple[str, ...]:
        """List canonical providers with durable retry work without joining Inventory."""

        statement = select(ProviderLookupJobModel.provider).where(
            ProviderLookupJobModel.status == "failed_retryable",
            ProviderLookupJobModel.next_attempt_at.is_not(None),
        )
        if due_only:
            statement = statement.where(ProviderLookupJobModel.next_attempt_at <= _as_utc(now))
        rows = self._session.scalars(statement.distinct().order_by(ProviderLookupJobModel.provider))
        return tuple(str(provider) for provider in rows)

    def provider_retry_path_counts(self, *, now: datetime) -> tuple[int, int]:
        """Count the library's songs with queued and currently due provider work."""

        timestamp = _as_utc(now)
        retry_fingerprints = select(ProviderLookupJobModel.fingerprint_id).where(
            ProviderLookupJobModel.status == "failed_retryable",
            ProviderLookupJobModel.next_attempt_at.is_not(None),
        )
        base = select(func.count(InventoryRecordModel.id)).where(
            InventoryRecordModel.current_fingerprint_id.in_(retry_fingerprints),
            *library_files(self._session, intake=True),
        )
        path_count = int(self._session.scalar(base) or 0)
        due_fingerprints = select(ProviderLookupJobModel.fingerprint_id).where(
            ProviderLookupJobModel.status == "failed_retryable",
            ProviderLookupJobModel.next_attempt_at.is_not(None),
            ProviderLookupJobModel.next_attempt_at <= timestamp,
        )
        due_count = int(
            self._session.scalar(
                select(func.count(InventoryRecordModel.id)).where(
                    InventoryRecordModel.current_fingerprint_id.in_(due_fingerprints),
                    *library_files(self._session, intake=True),
                )
            )
            or 0
        )
        return path_count, due_count

    def superseded_provider_retries(self) -> tuple[SupersededProviderRetryRecord, ...]:
        """List queued retries that no current Inventory source still needs (read-only).

        A job is superseded when its fingerprint is no longer any source's current fingerprint,
        or when every source with that fingerprint finished a newer, completed research run of
        its exact current snapshot that did not leave this job failed. Such a job would stay
        due forever: the source's research is complete, so no later run retries it.
        """

        fingerprint_is_current = (
            select(InventoryRecordModel.id)
            .where(
                InventoryRecordModel.current_fingerprint_id == ProviderLookupJobModel.fingerprint_id
            )
            .correlate(ProviderLookupJobModel)
            .exists()
        )
        rows = self._session.execute(
            select(
                ProviderLookupJobModel.id,
                ProviderLookupJobModel.provider,
                ProviderLookupJobModel.lookup_kind,
                ProviderLookupJobModel.attempt_count,
                ProviderLookupJobModel.updated_at,
                ProviderLookupJobModel.last_error,
                ProviderLookupJobModel.last_http_status,
                fingerprint_is_current,
            )
            .where(_superseded_provider_retry_job())
            .order_by(ProviderLookupJobModel.updated_at, ProviderLookupJobModel.id)
        )
        return tuple(
            SupersededProviderRetryRecord(
                job_id=str(job_id),
                provider=str(provider),
                lookup_kind=str(lookup_kind),
                attempt_count=int(attempt_count),
                last_failed_at=_as_utc(updated_at),
                failure_kind=_provider_retry_failure_kind(
                    last_error=None if last_error is None else str(last_error),
                    last_http_status=None if last_http_status is None else int(last_http_status),
                ),
                reason=(
                    "superseded_by_completed_research" if current else "fingerprint_not_current"
                ),
            )
            for (
                job_id,
                provider,
                lookup_kind,
                attempt_count,
                updated_at,
                last_error,
                last_http_status,
                current,
            ) in rows
        )

    def superseded_provider_retry_count(self) -> int:
        """Count queued retries that no current Inventory source still needs."""

        return int(
            self._session.scalar(
                select(func.count(ProviderLookupJobModel.id)).where(
                    _superseded_provider_retry_job()
                )
            )
            or 0
        )

    def provider_retry_path_count_without_superseded(self) -> int:
        """Count the library's songs that keep queued provider work once superseded jobs retire."""

        live_fingerprints = select(ProviderLookupJobModel.fingerprint_id).where(
            ProviderLookupJobModel.status == "failed_retryable",
            ProviderLookupJobModel.next_attempt_at.is_not(None),
            ~_superseded_provider_retry_job(),
        )
        return int(
            self._session.scalar(
                select(func.count(InventoryRecordModel.id)).where(
                    InventoryRecordModel.current_fingerprint_id.in_(live_fingerprints),
                    *library_files(self._session, intake=True),
                )
            )
            or 0
        )

    def retire_superseded_provider_retries(self, job_ids: Sequence[str], *, now: datetime) -> int:
        """Mark exactly these still-superseded retries as superseded; history is kept.

        The superseded predicate is re-evaluated inside the UPDATE, so a job that a research
        run re-queued, finished or failed again since the preview is left untouched. Retired
        jobs keep their attempts, results and last error. Nothing is deleted, and a later
        research run that needs the same lookup re-queues the job as usual.
        """

        timestamp = _as_utc(now)
        unique = tuple(dict.fromkeys(job_ids))
        retired = 0
        for start in range(0, len(unique), 500):
            result = cast(
                CursorResult[Any],
                self._session.execute(
                    update(ProviderLookupJobModel)
                    .where(
                        ProviderLookupJobModel.id.in_(unique[start : start + 500]),
                        _superseded_provider_retry_job(),
                    )
                    .values(
                        status=PROVIDER_RETRY_SUPERSEDED_STATUS,
                        next_attempt_at=None,
                        lease_owner=None,
                        lease_expires_at=None,
                        updated_at=timestamp,
                    )
                    .execution_options(synchronize_session=False)
                ),
            )
            retired += int(result.rowcount or 0)
        self._session.flush()
        return retired

    def provider_retry_failure_kind_counts(self) -> dict[str, int]:
        """Aggregate queued failure classes without materializing the prioritized path join."""

        folded_error = func.lower(func.trim(ProviderLookupJobModel.last_error))
        failure_kind = case(
            (folded_error.like("%[circuit_breaker]"), "circuit_breaker"),
            (folded_error.like("%[network]"), "network"),
            (folded_error.like("%[http]"), "http"),
            (folded_error.like("%[policy]"), "policy"),
            (folded_error.like("%[cancelled]"), "cancelled"),
            (ProviderLookupJobModel.last_http_status.is_not(None), "http"),
            (folded_error.like("%network%"), "network"),
            (folded_error.like("%transport%"), "network"),
            (folded_error.like("%interrupted by application shutdown%"), "cancelled"),
            (folded_error.like("%cancel%"), "cancelled"),
            (folded_error.like("%policy%"), "policy"),
            else_="unknown",
        ).label("failure_kind")
        rows = self._session.execute(
            select(failure_kind, func.count(ProviderLookupJobModel.id))
            .where(
                ProviderLookupJobModel.status == "failed_retryable",
                ProviderLookupJobModel.next_attempt_at.is_not(None),
            )
            .group_by(failure_kind)
        )
        return {str(kind): int(count) for kind, count in rows}

    def store_provider_result(
        self,
        *,
        identification_run_id: str,
        provider_lookup_job_id: str | None,
        provider: str,
        result_kind: str,
        external_id: str,
        payload: Mapping[str, object],
        from_cache: bool,
        retrieved_at: datetime,
    ) -> str:
        """Store one normalized provider fact once for an immutable run."""
        provider_name = _bounded_token(provider, "Provider")
        kind = _bounded_token(result_kind, "Result kind")
        identifier = external_id.strip()
        if not identifier or len(identifier) > 128:
            raise ValueError("External provider ID must contain at most 128 characters.")
        run = self._session.get(IdentificationRunModel, identification_run_id)
        if run is None:
            raise LookupError(f"Identification run {identification_run_id} does not exist.")
        _require_active_identification_run(run)
        timestamp = _as_utc(retrieved_at)
        self._store_provider_artist_aliases(
            provider=provider_name,
            payload=payload,
            retrieved_at=timestamp,
        )
        existing = self._session.scalar(
            select(ProviderResultModel).where(
                ProviderResultModel.identification_run_id == identification_run_id,
                ProviderResultModel.provider == provider_name,
                ProviderResultModel.result_kind == kind,
                ProviderResultModel.external_id == identifier,
            )
        )
        if existing is not None:
            return existing.id
        model = ProviderResultModel(
            id=str(uuid4()),
            identification_run_id=identification_run_id,
            provider_lookup_job_id=provider_lookup_job_id,
            provider=provider_name,
            result_kind=kind,
            external_id=identifier,
            payload=_validated_result_payload(payload),
            from_cache=from_cache,
            retrieved_at=timestamp,
        )
        self._session.add(model)
        self._session.flush()
        return model.id

    def fingerprint_recording_leads(
        self,
        *,
        inventory_record_id: int,
        fingerprint_id: int,
        limit: int = 12,
    ) -> tuple[tuple[str, float], ...]:
        """AcoustID recording IDs stored for this file's current fingerprint, best score first.

        Only matches from runs on the same fingerprint count, so an edited file never inherits
        the leads of its previous audio. Each recording keeps its highest match score.
        """

        if isinstance(limit, bool) or not 1 <= limit <= 64:
            raise ValueError("Fingerprint lead limit must be between 1 and 64.")
        payloads = self._session.scalars(
            select(ProviderResultModel.payload)
            .join(
                IdentificationRunModel,
                IdentificationRunModel.id == ProviderResultModel.identification_run_id,
            )
            .where(
                IdentificationRunModel.inventory_record_id == inventory_record_id,
                IdentificationRunModel.fingerprint_id == fingerprint_id,
                ProviderResultModel.provider == "acoustid",
                ProviderResultModel.result_kind == "fingerprint_match",
            )
            .order_by(ProviderResultModel.id)
        ).all()
        best: dict[str, float] = {}
        for raw in payloads:
            try:
                payload = json.loads(raw)
                score = float(payload.get("score") or 0.0)
                recording_ids = payload.get("recording_ids") or ()
            except (TypeError, ValueError, AttributeError):
                continue
            for recording_id in recording_ids:
                if isinstance(recording_id, str) and recording_id.strip():
                    best[recording_id] = max(score, best.get(recording_id, 0.0))
        ordered = sorted(best.items(), key=lambda item: (-item[1], item[0]))
        return tuple(ordered[:limit])

    def fingerprint_unlinked_match_score(
        self, *, inventory_record_id: int, fingerprint_id: int
    ) -> float | None:
        """0.7.94 part B, A8: the best score of the AcoustID matches stored for this
        file's current fingerprint that link to no MusicBrainz recording (an empty recording
        list), or None without one. Only runs on the same fingerprint count."""

        payloads = self._session.scalars(
            select(ProviderResultModel.payload)
            .join(
                IdentificationRunModel,
                IdentificationRunModel.id == ProviderResultModel.identification_run_id,
            )
            .where(
                IdentificationRunModel.inventory_record_id == inventory_record_id,
                IdentificationRunModel.fingerprint_id == fingerprint_id,
                ProviderResultModel.provider == "acoustid",
                ProviderResultModel.result_kind == "fingerprint_match",
            )
            .order_by(ProviderResultModel.id)
        ).all()
        best: float | None = None
        for raw in payloads:
            try:
                payload = json.loads(raw)
                score = float(payload.get("score") or 0.0)
                recording_ids = payload.get("recording_ids") or ()
            except (TypeError, ValueError, AttributeError):
                continue
            if any(isinstance(item, str) and item.strip() for item in recording_ids):
                continue
            best = score if best is None else max(best, score)
        return best

    def artist_alias_index(self, *, provider: str) -> ArtistAliasIndex:
        """A provider's exact, ambiguity-checked alias lookups for one queue read."""
        return ArtistAliasIndex(self._session, _bounded_token(provider, "Provider"))

    def provider_artist_aliases(
        self,
        *,
        provider: str,
        provider_artist_ids: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Return exact provider-backed names for stable artist identities."""

        provider_name = _bounded_token(provider, "Provider")
        identifiers = tuple(dict.fromkeys(value.strip() for value in provider_artist_ids if value))
        if not identifiers:
            return ()
        if len(identifiers) > 32 or any(len(value) > 128 for value in identifiers):
            raise ValueError("Provider artist alias lookup accepts at most 32 bounded identities.")
        values = self._session.scalars(
            select(ProviderArtistAliasModel.alias)
            .where(
                ProviderArtistAliasModel.provider == provider_name,
                ProviderArtistAliasModel.provider_artist_id.in_(identifiers),
            )
            .order_by(
                ProviderArtistAliasModel.provider_artist_id,
                ProviderArtistAliasModel.normalized_alias,
            )
        ).all()
        return tuple(dict.fromkeys(str(value) for value in values))

    def provider_artist_id_for_name(self, *, provider: str, alias: str) -> str | None:
        """0.7.97 part A: the one provider artist identity a known name belongs to
        (an exact alias of exactly one identity), else None; the same fail-closed rule as
        :meth:`provider_artist_aliases_for_name`."""

        provider_name = _bounded_token(provider, "Provider")
        clean = " ".join(alias.split())
        normalized = _provider_artist_alias_key(clean)
        if not clean or len(clean) > 500 or not normalized:
            return None
        identifiers = tuple(
            dict.fromkeys(
                str(value)
                for value in self._session.scalars(
                    select(ProviderArtistAliasModel.provider_artist_id)
                    .where(
                        ProviderArtistAliasModel.provider == provider_name,
                        ProviderArtistAliasModel.normalized_alias == normalized,
                    )
                    .order_by(ProviderArtistAliasModel.provider_artist_id)
                    .limit(2)
                ).all()
            )
        )
        return identifiers[0] if len(identifiers) == 1 else None

    def provider_artist_aliases_for_name(
        self,
        *,
        provider: str,
        alias: str,
    ) -> tuple[str, ...]:
        """Reverse-resolve one unambiguous provider identity from a known artist name.

        A display name can legitimately belong to more than one provider identity.  Returning
        aliases in that case would make Plex verification silently accept the wrong artist, so
        the reverse path deliberately fails closed unless exactly one stable identity owns the
        normalized name.
        """

        provider_name = _bounded_token(provider, "Provider")
        clean = " ".join(alias.split())
        normalized = _provider_artist_alias_key(clean)
        if not clean or len(clean) > 500 or not normalized:
            return ()
        identifiers = tuple(
            dict.fromkeys(
                str(value)
                for value in self._session.scalars(
                    select(ProviderArtistAliasModel.provider_artist_id)
                    .where(
                        ProviderArtistAliasModel.provider == provider_name,
                        ProviderArtistAliasModel.normalized_alias == normalized,
                    )
                    .order_by(ProviderArtistAliasModel.provider_artist_id)
                    .limit(2)
                ).all()
            )
        )
        if len(identifiers) != 1:
            return ()
        return self.provider_artist_aliases(
            provider=provider_name,
            provider_artist_ids=identifiers,
        )

    def _store_provider_artist_aliases(
        self,
        *,
        provider: str,
        payload: Mapping[str, object],
        retrieved_at: datetime,
    ) -> None:
        identities = payload.get("artist_identities")
        if not isinstance(identities, list) or len(identities) > 32:
            return
        # Keep the last spelling of each folded name within one answer. Only a strictly
        # newer answer may refresh a spelling already stored for this identity.
        spellings: dict[tuple[str, str], str] = {}
        for identity in identities:
            if not isinstance(identity, Mapping):
                continue
            raw_id = identity.get("artist_id")
            if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id) > 128:
                continue
            names: list[str] = []
            for name_key in ("credited_name", "canonical_name", "sort_name"):
                value = identity.get(name_key)
                if isinstance(value, str) and value.strip():
                    names.append(value)
            raw_aliases = identity.get("aliases")
            if isinstance(raw_aliases, list) and len(raw_aliases) <= 256:
                names.extend(value for value in raw_aliases if isinstance(value, str))
            for value in names:
                clean = " ".join(value.split())
                normalized = _provider_artist_alias_key(clean)
                if not clean or len(clean) > 500 or not normalized:
                    continue
                spellings[raw_id.strip(), normalized] = clean
        self._upsert_alias_spellings(provider, spellings, retrieved_at)

    def store_artist_alias_names(
        self,
        *,
        provider: str,
        artist_id: str,
        names: Iterable[str],
        retrieved_at: datetime,
    ) -> None:
        """0.9.8: one looked-up artist's own name and aliases (an ``inc=aliases`` lookup) in the
        alias graph, so a name written in your alphabet stays that artist's name."""

        clean_id = artist_id.strip()
        if not clean_id or len(clean_id) > 128:
            raise ValueError("An alias needs the artist's provider ID.")
        spellings: dict[tuple[str, str], str] = {}
        for value in names:
            clean = " ".join(value.split())
            normalized = _provider_artist_alias_key(clean)
            if clean and len(clean) <= 500 and normalized:
                spellings[clean_id, normalized] = clean
        self._upsert_alias_spellings(provider, spellings, retrieved_at)

    def _upsert_alias_spellings(
        self, provider: str, spellings: Mapping[tuple[str, str], str], retrieved_at: datetime
    ) -> None:
        model = ProviderArtistAliasModel
        for (artist_id, normalized), clean in spellings.items():
            statement = sqlite_insert(model).values(
                provider=provider,
                provider_artist_id=artist_id,
                normalized_alias=normalized,
                alias=clean,
                retrieved_at=retrieved_at,
            )
            self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=(
                        model.provider,
                        model.provider_artist_id,
                        model.normalized_alias,
                    ),
                    set_={"alias": clean, "retrieved_at": retrieved_at},
                    where=statement.excluded.retrieved_at > model.retrieved_at,
                )
            )

    def finish_identification_run(
        self,
        run_id: str,
        *,
        status: Literal["completed", "blocked", "failed", "superseded"],
        final_disposition: str,
        summary: str,
        now: datetime,
        summary_kind: ResearchSummaryKind | None = None,
    ) -> None:
        """Finalize an auditable run with a concise non-secret summary."""
        model = self._session.get(IdentificationRunModel, run_id)
        if model is None:
            raise LookupError(f"Identification run {run_id} does not exist.")
        _require_active_identification_run(model)
        pending_attempt_id = self._session.scalar(
            select(ProviderLookupAttemptModel.id)
            .where(
                ProviderLookupAttemptModel.identification_run_id == run_id,
                ProviderLookupAttemptModel.completed_at.is_(None),
            )
            .limit(1)
        )
        if pending_attempt_id is not None:
            raise ValueError("Identification run has pending provider attempts.")
        clean_disposition = _bounded_token(final_disposition, "Final disposition")
        clean_summary = " ".join(summary.split())
        if not clean_summary:
            raise ValueError("Identification summary must not be blank.")
        model.status = status
        model.final_disposition = clean_disposition
        model.summary = clean_summary[:1000]
        model.summary_kind = summary_kind
        model.completed_at = _as_utc(now)
        self._session.flush()

    def rebind_runs_to_source_snapshot(
        self,
        *,
        inventory_record_id: int,
        previous_size_bytes: int,
        previous_modified_time_ns: int,
        size_bytes: int,
        modified_time_ns: int,
    ) -> int:
        """Move runs of one exact prior file snapshot to its repaired snapshot (0.7.12).

        Only for a verified truncated-final-frame repair: every complete audio frame is
        unchanged (the fingerprint is identical), so the evidence and decisions bound to the
        prior snapshot stay valid. Returns the number of runs moved.
        """

        result = cast(
            CursorResult[Any],
            self._session.execute(
                update(IdentificationRunModel)
                .where(
                    IdentificationRunModel.inventory_record_id == inventory_record_id,
                    IdentificationRunModel.source_size_bytes == previous_size_bytes,
                    IdentificationRunModel.source_modified_time_ns == previous_modified_time_ns,
                )
                .values(source_size_bytes=size_bytes, source_modified_time_ns=modified_time_ns)
            ),
        )
        return int(result.rowcount or 0)

    def identification_run_is_current(self, run_id: str) -> bool:
        """Return whether a run still matches the source and current fingerprint projection."""
        run = self._session.get(IdentificationRunModel, run_id)
        if run is None:
            raise LookupError(f"Identification run {run_id} does not exist.")
        inventory = self._session.get(InventoryRecordModel, run.inventory_record_id)
        return bool(
            inventory is not None
            and inventory.current_identification_run_id == run.id
            and inventory.current_fingerprint_id == run.fingerprint_id
            and inventory.size_bytes == run.source_size_bytes
            and inventory.modified_time_ns == run.source_modified_time_ns
        )

    def current_run_is_settled_research(
        self,
        inventory_record_id: int,
        *,
        resolver_version: str,
        scoring_policy_version: str,
    ) -> bool:
        """Return whether the current run is a completed research run under today's policy (0.7.16).

        True when the record's current identification run finished with a final disposition for
        the exact current source snapshot and fingerprint, stamped with the given resolver and
        scoring-policy versions. An ambiguous or unresolved result of such a run is the answer,
        not a reason to research the same source again.
        """

        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if inventory is None or inventory.current_identification_run_id is None:
            return False
        run = self._session.get(IdentificationRunModel, inventory.current_identification_run_id)
        return bool(
            run is not None
            and run.status == "completed"
            and run.final_disposition not in (None, "failed_retryable")
            and run.resolver_version == resolver_version
            and run.scoring_policy_version == scoring_policy_version
            and self.identification_run_is_current(run.id)
        )

    def current_run_discogs_answers(
        self, inventory_record_id: int, *, limit: int = 64
    ) -> tuple[tuple[str | None, str | None], ...]:
        """(release date, credited artist) of the Discogs catalog answers the record's current
        identification run stored (0.7.79: the Discogs release proof's settledness rule)."""

        inventory = self._session.get(InventoryRecordModel, inventory_record_id)
        if inventory is None or inventory.current_identification_run_id is None:
            return ()
        payloads = self._session.scalars(
            select(ProviderResultModel.payload)
            .where(
                ProviderResultModel.identification_run_id
                == inventory.current_identification_run_id,
                ProviderResultModel.provider == "discogs",
                ProviderResultModel.result_kind == "original_album_match",
            )
            .order_by(ProviderResultModel.id)
            .limit(limit)
        ).all()
        answers: list[tuple[str | None, str | None]] = []
        for raw in payloads:
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            date, artist = payload.get("release_date"), payload.get("artist")
            answers.append(
                (
                    date if isinstance(date, str) else None,
                    artist if isinstance(artist, str) else None,
                )
            )
        return tuple(answers)

    def claim_current_identification_projection(self, run_id: str) -> bool:
        """Atomically verify the current run and hold SQLite's writer lock through commit."""
        run = self._session.get(IdentificationRunModel, run_id)
        if run is None:
            raise LookupError(f"Identification run {run_id} does not exist.")
        result = cast(
            CursorResult[Any],
            self._session.execute(
                update(InventoryRecordModel)
                .where(
                    InventoryRecordModel.id == run.inventory_record_id,
                    InventoryRecordModel.current_identification_run_id == run.id,
                    InventoryRecordModel.current_fingerprint_id == run.fingerprint_id,
                    InventoryRecordModel.size_bytes == run.source_size_bytes,
                    InventoryRecordModel.modified_time_ns == run.source_modified_time_ns,
                )
                .values(pipeline_updated_at=InventoryRecordModel.pipeline_updated_at)
            ),
        )
        return result.rowcount == 1

    def set_inventory_provider_state(
        self,
        inventory_record_id: int,
        *,
        state: Literal[
            "completed", "partial", "no_match", "blocked", "failed_retryable", "failed_terminal"
        ],
        now: datetime,
    ) -> None:
        """Update only the provider stage in the fast inventory projection."""
        model = self._session.get(InventoryRecordModel, inventory_record_id)
        if model is None:
            raise LookupError(f"Inventory record {inventory_record_id} does not exist.")
        model.provider_lookup_state = state
        model.pipeline_updated_at = _as_utc(now)
        self._session.flush()

    def mark_inventory_identification_blocked(
        self,
        inventory_record_id: int,
        *,
        reason: str,
        now: datetime,
    ) -> None:
        """Block downstream identification while preserving current metadata and fingerprint."""
        model = self._session.get(InventoryRecordModel, inventory_record_id)
        if model is None:
            raise LookupError(f"Inventory record {inventory_record_id} does not exist.")
        clean_reason = " ".join(reason.split())
        if not clean_reason:
            raise ValueError("Blocked identification reason must not be blank.")
        model.provider_lookup_state = "blocked"
        model.identification_state = "blocked"
        model.review_state = "not_ready"
        model.unresolved_reason = clean_reason[:500]
        model.pipeline_updated_at = _as_utc(now)
        self._session.flush()

    def mark_inventory_identification_failed(
        self,
        inventory_record_id: int,
        *,
        provider_state: Literal["failed_retryable", "failed_terminal", "partial"],
        reason: str,
        now: datetime,
    ) -> None:
        """Expose provider failure separately while blocking downstream review."""
        model = self._session.get(InventoryRecordModel, inventory_record_id)
        if model is None:
            raise LookupError(f"Inventory record {inventory_record_id} does not exist.")
        clean_reason = " ".join(reason.split())
        if not clean_reason:
            raise ValueError("Failed identification reason must not be blank.")
        model.provider_lookup_state = provider_state
        model.identification_state = "failed"
        model.review_state = "not_ready"
        model.unresolved_reason = clean_reason[:500]
        model.pipeline_updated_at = _as_utc(now)
        self._session.flush()


def _current_inventory_retry_attempt() -> ColumnElement[bool]:
    """A historical/shared fingerprint job alone cannot schedule this Inventory row.

    0.7.30: nor can an attempt that application shutdown interrupted. It never asked the
    provider, so it schedules no back-off; this also releases the rows v0.7.29's startup
    recovery gave a back-off.
    """
    return (
        select(ProviderLookupAttemptModel.id)
        .join(
            IdentificationRunModel,
            ProviderLookupAttemptModel.identification_run_id == IdentificationRunModel.id,
        )
        .where(
            IdentificationRunModel.id == InventoryRecordModel.current_identification_run_id,
            IdentificationRunModel.inventory_record_id == InventoryRecordModel.id,
            IdentificationRunModel.fingerprint_id == InventoryRecordModel.current_fingerprint_id,
            ProviderLookupAttemptModel.provider_lookup_job_id == ProviderLookupJobModel.id,
            ProviderLookupAttemptModel.status == "failed_retryable",
            func.coalesce(ProviderLookupAttemptModel.error, "") != INTERRUPTED_RESEARCH_SUMMARY,
        )
        .correlate(InventoryRecordModel, ProviderLookupJobModel)
        .exists()
    )


def _inventory_research_settled_without_job() -> ColumnElement[bool]:
    """This source's current run completed after the job's last failure without needing it."""

    job_failed_in_run = (
        select(ProviderLookupAttemptModel.id)
        .where(
            ProviderLookupAttemptModel.identification_run_id == IdentificationRunModel.id,
            ProviderLookupAttemptModel.provider_lookup_job_id == ProviderLookupJobModel.id,
            ProviderLookupAttemptModel.status == "failed_retryable",
        )
        .correlate(IdentificationRunModel, ProviderLookupJobModel)
        .exists()
    )
    return (
        select(IdentificationRunModel.id)
        .where(
            IdentificationRunModel.id == InventoryRecordModel.current_identification_run_id,
            IdentificationRunModel.inventory_record_id == InventoryRecordModel.id,
            IdentificationRunModel.fingerprint_id == InventoryRecordModel.current_fingerprint_id,
            IdentificationRunModel.source_size_bytes == InventoryRecordModel.size_bytes,
            IdentificationRunModel.source_modified_time_ns == InventoryRecordModel.modified_time_ns,
            IdentificationRunModel.status == "completed",
            IdentificationRunModel.final_disposition.is_not(None),
            IdentificationRunModel.final_disposition != "failed_retryable",
            IdentificationRunModel.created_at > ProviderLookupJobModel.updated_at,
            ~job_failed_in_run,
        )
        .correlate(InventoryRecordModel, ProviderLookupJobModel)
        .exists()
    )


def _superseded_provider_retry_job() -> ColumnElement[bool]:
    """A queued retry that no source whose current fingerprint it serves still needs."""

    still_needed = (
        select(InventoryRecordModel.id)
        .where(
            InventoryRecordModel.current_fingerprint_id == ProviderLookupJobModel.fingerprint_id,
            ~_inventory_research_settled_without_job(),
        )
        .correlate(ProviderLookupJobModel)
        .exists()
    )
    return (
        (ProviderLookupJobModel.status == "failed_retryable")
        & ProviderLookupJobModel.next_attempt_at.is_not(None)
        & ~still_needed
    )


def _require_active_identification_run(model: IdentificationRunModel) -> None:
    if model.status not in {"queued", "running"} or model.completed_at is not None:
        raise ValueError("Identification run is already terminal.")


def _validated_result_payload(payload: Mapping[str, object]) -> str:
    if contains_sensitive_key(payload):
        raise ValueError("Provider result payload must not contain credentials.")

    def validate(value: object) -> None:
        if isinstance(value, Mapping):
            for key, nested in value.items():
                if not isinstance(key, str):
                    raise ValueError("Provider result keys must be strings.")
                validate(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                validate(nested)
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValueError("Provider result payload contains an unsupported value.")

    validate(payload)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _reset_identification_projection(model: InventoryRecordModel) -> None:
    """Invalidate current identification links without deleting normalized history."""
    model.current_identification_run_id = None
    model.provider_lookup_state = "not_started"
    model.identification_state = "not_started"
    model.confidence_score = None
    model.recording_confidence_band = "unmatched"
    model.release_confidence_score = None
    model.release_confidence_band = "unmatched"
    model.review_state = "not_ready"
    model.unresolved_reason = None
    model.candidate_count = 0
    model.identified_at = None


def _bounded_token(value: str, label: str) -> str:
    token = value.strip().lower()
    if not token or len(token) > 64 or not all(char.isalnum() or char in "_-" for char in token):
        raise ValueError(f"{label} must be a non-empty token of at most 64 characters.")
    return token


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _fingerprint_record(model: FingerprintModel) -> FingerprintRecord:
    return FingerprintRecord(
        id=model.id,
        algorithm=model.algorithm,
        algorithm_version=model.algorithm_version,
        duration_ms=model.duration_ms,
        fingerprint_digest=model.fingerprint_digest,
        generated_at=_as_utc(model.generated_at),
    )


def _provider_lookup_record(
    model: ProviderLookupJobModel, *, attempt_id: str | None = None
) -> ProviderLookupJobRecord:
    return ProviderLookupJobRecord(
        id=model.id,
        fingerprint_id=model.fingerprint_id,
        provider=model.provider,
        lookup_kind=model.lookup_kind,
        lookup_key=model.lookup_key,
        request_summary=model.request_summary,
        status=model.status,
        attempt_count=model.attempt_count,
        attempt_id=attempt_id,
        next_attempt_at=(None if model.next_attempt_at is None else _as_utc(model.next_attempt_at)),
    )


def _provider_retry_delay(model: ProviderLookupJobModel) -> timedelta:
    """Return deterministic exponential backoff with bounded per-job jitter."""

    exponent = max(0, min(model.attempt_count - 1, 10))
    base_seconds = min(6 * 60 * 60, 30 * (2**exponent))
    jitter_percent = int(model.lookup_key[:4], 16) % 16
    return timedelta(seconds=base_seconds + (base_seconds * jitter_percent // 100))


_ALIAS_IDENTITIES = (
    "SELECT DISTINCT provider_artist_id FROM provider_artist_aliases "
    "WHERE provider = ? AND normalized_alias = ? LIMIT 2"
)
_IDENTITY_ALIASES = (
    "SELECT alias FROM provider_artist_aliases "
    "WHERE provider = ? AND provider_artist_id = ? ORDER BY normalized_alias"
)
# The same two for many names at once. CROSS JOIN keeps the asked values outside, so each is one
# search of the index whatever the statistics say.
_ALIAS_IDENTITIES_OF = (
    "SELECT DISTINCT asked.value, alias.provider_artist_id FROM json_each(?) AS asked "
    "CROSS JOIN provider_artist_aliases AS alias "
    "ON alias.provider = ? AND alias.normalized_alias = asked.value"
)
_IDENTITY_ALIASES_OF = (
    "SELECT asked.value, alias.alias FROM json_each(?) AS asked "
    "CROSS JOIN provider_artist_aliases AS alias "
    "ON alias.provider = ? AND alias.provider_artist_id = asked.value "
    "ORDER BY asked.key, alias.normalized_alias"
)


class ArtistAliasIndex:
    """One provider's aliases for one queue read: each name is looked up once, when asked for.

    The table grows with every artist a library ever looked up (234,660 rows on a library of
    190,698 tracks), and a page, a queue range in a worker process and a single row all ask for
    a few names only. Loading the whole table for each made a queue of 78,463 rows take 32 s in
    14 workers instead of 6 s (0.8.65), so every read here goes through an index. ``prepare``
    looks the names of a page or range up together, in two statements.
    """

    def __init__(self, session: Session, provider: str) -> None:
        self._session = session
        self._provider = provider
        self._identities: dict[str, str | None] = {}
        self._names: dict[str, tuple[str, ...]] = {}

    def _read(self, statement: str, value: str) -> list[str]:
        # The connection, not the session: a lookup never flushes what the session holds.
        rows = self._session.connection().exec_driver_sql(statement, (self._provider, value))
        return [str(row[0]) for row in rows]

    @staticmethod
    def _key(name: str) -> str | None:
        clean = " ".join(name.split())
        return (_provider_artist_alias_key(clean) or None) if 1 <= len(clean) <= 500 else None

    def prepare(self, names: Iterable[str]) -> None:
        """Look ``names`` and the other names of their artists up at once."""
        keys = {key for name in names if (key := self._key(name)) is not None}
        keys -= self._identities.keys()
        if not keys:
            return
        connection = self._session.connection()
        found: dict[str, str | None] = dict.fromkeys(keys)
        seen: set[str] = set()
        for key, identity in connection.exec_driver_sql(
            _ALIAS_IDENTITIES_OF, (json.dumps(sorted(keys)), self._provider)
        ):
            found[key] = None if key in seen else identity
            seen.add(key)
        self._identities.update(found)
        identities = {value for value in found.values() if value is not None}
        identities -= self._names.keys()
        if identities:
            names_of: dict[str, list[str]] = {identity: [] for identity in identities}
            for identity, alias in connection.exec_driver_sql(
                _IDENTITY_ALIASES_OF, (json.dumps(sorted(identities)), self._provider)
            ):
                names_of[identity].append(alias)
            self._names.update(
                (identity, tuple(dict.fromkeys(values))) for identity, values in names_of.items()
            )

    def identity(self, name: str) -> str | None:
        """The one artist a name belongs to, None when no artist or more than one has it."""
        key = self._key(name)
        if key is None:
            return None
        if key not in self._identities:
            found = self._read(_ALIAS_IDENTITIES, key)
            self._identities[key] = found[0] if len(found) == 1 else None
        return self._identities[key]

    def aliases(self, name: str) -> tuple[str, ...]:
        """Every name of the one artist ``name`` belongs to."""
        identity = self.identity(name)
        if identity is None:
            return ()
        if identity not in self._names:
            self._names[identity] = tuple(dict.fromkeys(self._read(_IDENTITY_ALIASES, identity)))
        return self._names[identity]


def _provider_artist_alias_key(value: str) -> str:
    normalized = (
        unicodedata.normalize("NFKC", value).casefold().replace("&", " and ").replace("+", " and ")
    )
    return "".join(character for character in normalized if character.isalnum())


def _provider_retry_priority_reason(
    *,
    album: object,
    date_value: object,
    genre: object,
    artwork_count: int,
    score: int,
) -> str:
    reasons = [
        label
        for missing, label in (
            (album is None, "album missing"),
            (date_value is None, "date missing"),
            (genre is None, "genre missing"),
            (artwork_count == 0, "artwork missing"),
        )
        if missing
    ]
    if score >= 50:
        reasons.insert(0, "specific artist/title available")
    return "; ".join(reasons) or "complete tags; provider retry remains due"


def _provider_retry_failure_kind(*, last_error: str | None, last_http_status: int | None) -> str:
    """Project the stable provider error category into operator-visible retry telemetry."""

    folded = "" if last_error is None else last_error.casefold().strip()
    for kind in ("circuit_breaker", "network", "http", "policy", "cancelled"):
        if folded.endswith(f"[{kind}]"):
            return kind
    if last_http_status is not None:
        return "http"
    if "network" in folded or "transport" in folded:
        return "network"
    if "interrupted by application shutdown" in folded or "cancel" in folded:
        return "cancelled"
    if "policy" in folded:
        return "policy"
    return "unknown"


def _identification_run_record(model: IdentificationRunModel) -> IdentificationRunRecord:
    return IdentificationRunRecord(
        id=model.id,
        inventory_record_id=model.inventory_record_id,
        fingerprint_id=model.fingerprint_id,
        source_size_bytes=model.source_size_bytes,
        source_modified_time_ns=model.source_modified_time_ns,
        resolver_version=model.resolver_version,
        scoring_policy_version=model.scoring_policy_version,
        status=model.status,
    )
