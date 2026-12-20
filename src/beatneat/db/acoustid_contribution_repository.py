"""Current Review proof and durable AcoustID contribution state."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    CandidateEvidenceModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.audit_currency import OUTDATED_STATE, effective_integrity_state
from beatneat.domain.curation_rules_0796 import FINGERPRINT_MATCH_MINIMUM_SCORE

PREVIEW_LIFETIME_MS = 600_000
_MINIMUM_ATTEMPT_INTERVAL_MS = 350
_MAX_OPEN_PREVIEWS = 128
_PROVIDER = "acoustid+musicbrainz"
_MINIMUM_RECORDING_SCORE = 0.97
_MINIMUM_FINGERPRINT_SCORE = 0.95
_CONTRADICTORY_KINDS = ("fingerprint", "recording", "filename_identity", "duration_integrity")
_PREVIEW = sa.table(
    "acoustid_contribution_previews",
    sa.column("confirmation_id", sa.String),
    sa.column("plan_digest", sa.String),
    sa.column("payload_digest", sa.String),
    sa.column("decision_id", sa.String),
    sa.column("duration_seconds", sa.Integer),
    sa.column("recording_id", sa.String),
    sa.column("created_at_ms", sa.BigInteger),
)
_EVENT = sa.table(
    "acoustid_submission_events",
    sa.column("confirmation_id", sa.String),
    sa.column("event", sa.String),
    sa.column("happened_at_ms", sa.BigInteger),
    sa.column("submission_id", sa.BigInteger),
)


@dataclass(frozen=True, slots=True)
class ReviewedFingerprint:
    path: str
    size_bytes: int
    modified_time_ns: int
    decision_id: str
    candidate_id: str
    run_id: str
    fingerprint_id: int
    fingerprint: str = field(repr=False)
    fingerprint_digest: str
    duration_ms: int
    recording_id: str


def _strong_recording_proof(
    session: Session, candidate: IdentificationCandidateModel, recording_id: str
) -> bool:
    evidence = CandidateEvidenceModel
    from_fingerprint = (
        (evidence.source == "AcoustID")
        & (evidence.kind == "fingerprint")
        & evidence.supports.is_(True)
    )
    fingerprint_agrees = from_fingerprint & evidence.weight.between(_MINIMUM_FINGERPRINT_SCORE, 1.0)
    musicbrainz_agrees = (
        (evidence.source == "MusicBrainz")
        & (evidence.kind == "recording")
        & evidence.supports.is_(True)
        & (evidence.source_url == f"https://musicbrainz.org/recording/{recording_id}")
    )
    agrees = session.execute(
        sa.select(
            sa.exists().where(evidence.candidate_id == candidate.id, fingerprint_agrees),
            sa.exists().where(evidence.candidate_id == candidate.id, musicbrainz_agrees),
            sa.exists().where(
                evidence.candidate_id == candidate.id,
                evidence.kind.in_(_CONTRADICTORY_KINDS),
                evidence.supports.is_(False),
            ),
            sa.select(evidence.id)
            .join(
                IdentificationCandidateModel,
                IdentificationCandidateModel.id == evidence.candidate_id,
            )
            .where(
                IdentificationCandidateModel.identification_run_id
                == candidate.identification_run_id,
                IdentificationCandidateModel.inventory_record_id == candidate.inventory_record_id,
                IdentificationCandidateModel.provider == _PROVIDER,
                IdentificationCandidateModel.provider_recording_id != recording_id,
                from_fingerprint,
                evidence.weight.between(FINGERPRINT_MATCH_MINIMUM_SCORE, 1.0),
            )
            .exists(),
        )
    ).one()
    return bool(agrees[0] and agrees[1] and not agrees[2] and not agrees[3])


def reviewed_fingerprint(session: Session, path: Path) -> ReviewedFingerprint:
    inventory = session.scalar(
        sa.select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None or inventory.status in {"unavailable", "missing", "error"}:
        raise ValueError("Select an available track from the Library.")
    approval = IdentificationReviewRepository(session).get_latest_decision(path)
    if (
        approval is None
        or approval.decision != "approved"
        or approval.origin != "manual"
        or approval.provider != _PROVIDER
        or inventory.review_state != "approved"
    ):
        raise ValueError(
            "This track needs a current manual Review approval of its fingerprint match."
        )
    recording_id = approval.provider_recording_id
    try:
        recording = UUID(recording_id or "")
    except ValueError:
        recording = None
    if recording is None or not recording.int or str(recording) != recording_id:
        raise ValueError("The approved match has no valid MusicBrainz recording ID.")
    candidate = session.get(IdentificationCandidateModel, approval.candidate_id)
    if (
        candidate is None
        or candidate.inventory_record_id != inventory.id
        or candidate.status != "selected"
        or candidate.provider != _PROVIDER
        or candidate.provider_recording_id != recording_id
        or candidate.identification_run_id is None
        or candidate.recording_confidence_score is None
        or not _MINIMUM_RECORDING_SCORE <= candidate.recording_confidence_score <= 1.0
        or not _strong_recording_proof(session, candidate, str(recording))
    ):
        raise ValueError(
            "This approval needs strong, unambiguous fingerprint and recording evidence."
        )
    run = session.get(IdentificationRunModel, candidate.identification_run_id)
    if (
        run is None
        or run.status != "completed"
        or run.inventory_record_id != inventory.id
        or run.id != inventory.current_identification_run_id
        or run.fingerprint_id != inventory.current_fingerprint_id
        or run.source_size_bytes != inventory.size_bytes
        or run.source_modified_time_ns != inventory.modified_time_ns
        or inventory.fingerprint_state != "ready"
        or effective_integrity_state(inventory) in {"fail", "attention"}
    ):
        raise ValueError(
            "The approved evidence does not match the current fingerprint and file snapshot."
        )
    if effective_integrity_state(inventory) == OUTDATED_STATE:
        # 0.8.63: a verdict from an older audit version is unknown; check the file again first.
        raise ValueError(
            "Checked by an older version of the integrity audit: check the file again before "
            "contributing its fingerprint."
        )
    fingerprint = session.get(FingerprintModel, run.fingerprint_id)
    if (
        fingerprint is None
        or fingerprint.algorithm != "chromaprint"
        or fingerprint.algorithm_version != "2"
        or fingerprint.duration_ms <= 0
    ):
        raise ValueError("The current file needs a Chromaprint fingerprint and its duration.")
    return ReviewedFingerprint(
        inventory.path,
        inventory.size_bytes,
        inventory.modified_time_ns,
        approval.id,
        candidate.id,
        run.id,
        fingerprint.id,
        fingerprint.fingerprint_payload,
        fingerprint.fingerprint_digest,
        fingerprint.duration_ms,
        str(recording),
    )


class ContributionJournal:
    """Persist preview authority across clients and two append-only events per attempt."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def lock(self) -> None:
        # Acquire the SQLite writer before revalidating the current approval and claiming a send.
        self._session.connection().exec_driver_sql("BEGIN IMMEDIATE")

    def prepare(
        self,
        *,
        plan_digest: str,
        payload_digest: str,
        decision_id: str,
        duration_seconds: int,
        recording_id: str,
        now_ms: int,
    ) -> str:
        if self._has_previous_attempt(payload_digest):
            raise ValueError(
                "This fingerprint link has already been sent or may have reached AcoustID."
            )
        unspent = ~sa.exists().where(_EVENT.c.confirmation_id == _PREVIEW.c.confirmation_id)
        self._session.execute(
            sa.delete(_PREVIEW).where(
                unspent, _PREVIEW.c.created_at_ms < now_ms - PREVIEW_LIFETIME_MS
            )
        )
        live = self._session.scalar(sa.select(sa.func.count()).select_from(_PREVIEW).where(unspent))
        if live is not None and live >= _MAX_OPEN_PREVIEWS:
            raise ValueError("Too many pending AcoustID previews. Let an earlier preview expire.")
        confirmation_id = uuid4().hex
        self._session.execute(
            sa.insert(_PREVIEW).values(
                confirmation_id=confirmation_id,
                plan_digest=plan_digest,
                payload_digest=payload_digest,
                decision_id=decision_id,
                duration_seconds=duration_seconds,
                recording_id=recording_id,
                created_at_ms=now_ms,
            )
        )
        return confirmation_id

    def require_current(
        self, confirmation_id: str, *, plan_digest: str, payload_digest: str, now_ms: int
    ) -> None:
        if re.fullmatch(r"[0-9a-f]{32}", confirmation_id) is None:
            raise ValueError("Use the confirmation ID from your AcoustID contribution preview.")
        preview = self._session.execute(
            sa.select(_PREVIEW).where(_PREVIEW.c.confirmation_id == confirmation_id)
        ).one_or_none()
        if preview is None or not 0 <= now_ms - preview.created_at_ms <= PREVIEW_LIFETIME_MS:
            raise ValueError(
                "This AcoustID confirmation is unknown or expired. Open a new preview."
            )
        if self._session.scalar(
            sa.select(
                sa.exists().where(
                    _EVENT.c.confirmation_id == confirmation_id, _EVENT.c.event == "intent"
                )
            )
        ) or self._has_previous_attempt(payload_digest):
            raise ValueError("This AcoustID contribution has already been confirmed or attempted.")
        if preview.plan_digest != plan_digest or preview.payload_digest != payload_digest:
            raise ValueError(
                "The AcoustID contribution no longer matches its preview. Open a new preview."
            )

    def claim(
        self,
        confirmation_id: str,
        *,
        plan_digest: str,
        payload_digest: str,
        now_ms: int,
        minimum_interval_ms: int,
    ) -> None:
        self.require_current(
            confirmation_id, plan_digest=plan_digest, payload_digest=payload_digest, now_ms=now_ms
        )
        if self._session.scalar(
            sa.select(
                sa.exists().where(
                    _EVENT.c.event == "intent",
                    _EVENT.c.happened_at_ms
                    > now_ms - max(minimum_interval_ms, _MINIMUM_ATTEMPT_INTERVAL_MS),
                )
            )
        ):
            raise ValueError(
                "AcoustID contributions are rate limited. Wait briefly before trying again."
            )
        self._record(confirmation_id, "intent", now_ms, None)

    def finish(
        self,
        confirmation_id: str,
        event: Literal["queued", "rejected", "unknown"],
        now_ms: int,
        submission_id: int | None,
    ) -> None:
        self._record(confirmation_id, event, now_ms, submission_id)

    def _record(
        self, confirmation_id: str, event: str, now_ms: int, submission_id: int | None
    ) -> None:
        self._session.execute(
            sa.insert(_EVENT).values(
                confirmation_id=confirmation_id,
                event=event,
                happened_at_ms=now_ms,
                submission_id=submission_id,
            )
        )

    def _has_previous_attempt(self, payload_digest: str) -> bool:
        rejected = _EVENT.alias("rejected")
        unresolved_attempt = (
            sa.select(_EVENT.c.confirmation_id)
            .join(_PREVIEW, _PREVIEW.c.confirmation_id == _EVENT.c.confirmation_id)
            .where(
                _EVENT.c.event == "intent",
                _PREVIEW.c.payload_digest == payload_digest,
                ~sa.exists().where(
                    rejected.c.confirmation_id == _EVENT.c.confirmation_id,
                    rejected.c.event == "rejected",
                ),
            )
        )
        return bool(self._session.scalar(sa.select(unresolved_attempt.exists())))
