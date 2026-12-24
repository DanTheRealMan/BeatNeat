"""Read a recording's saved performance credit for manual Apply or a finished song."""

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.conductor_names import AmbiguousConductorName, conductor_name
from beatneat.application.mutation_plan import MutationManifest
from beatneat.audio.conductor import read_conductor
from beatneat.audio.media import inspect_media
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.config import UserSettings
from beatneat.db.conductor_research import retired_recordings
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository, ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionRecord
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.album_title import album_title_key
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.curation_rules_0796 import FINGERPRINT_MATCH_MINIMUM_SCORE
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.release_identity import canonical_uuid
from beatneat.providers.musicbrainz_works import cached_conductor


def conductor_preview(plan: ConductorPlan) -> dict[str, object]:
    """Explain the field without changing the evidence bound to the manifest."""
    return {**plan.document(), "reason": plan.reason}


def conductor_previews(manifests: Iterable[MutationManifest]) -> dict[str, object]:
    rows = [
        {"path": str(manifest.source.path), **conductor_preview(plan)}
        for manifest in manifests
        if (plan := manifest.managed_values.conductor) is not None
    ]
    if not rows:
        return {}
    counts = Counter(str(row["status"]) for row in rows)
    counts.setdefault("retired", 0)
    return {"conductors": rows, "conductor_counts": dict(counts)}


def manual_conductor(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord,
    *,
    enabled: bool,
) -> ConductorPlan | None:
    """Only a manually approved recording can add this field in Review Apply."""
    if not enabled or decision.origin != "manual":
        return None
    return plan_conductor(session, record, decision)


def recheck_manual_conductor(
    session: Session, manifest: MutationManifest, candidate_id: str, *, enabled: bool | None = None
) -> None:
    """A retained desktop preview must still match the live approval and saved evidence."""
    expected = manifest.managed_values.conductor
    if enabled is None:
        enabled = UserSettingsRepository(session).read().fill_missing_conductor
    if not enabled and expected is None:
        return
    path = manifest.source.path
    record = InventoryRepository(session).get_by_path(path)
    decision = IdentificationReviewRepository(session).get_approved_decision(path, candidate_id)
    if (
        record is None
        or decision is None
        or decision.id != manifest.decision_id
        or manual_conductor(session, record, decision, enabled=enabled) != expected
    ):
        raise ValueError("The conductor or the approval changed. Preview the song again.")


def _finished_matches(
    record: InventoryRecord,
    candidate: IdentificationCandidateModel,
    decision: ReviewDecisionModel,
    *,
    missing_disc: bool,
) -> bool:
    """The caller selected the last non-undone applied decision, never a pending one."""
    if candidate.status != "applied" or not album_title_key(record.album):
        return False
    read = inspect_media(record.path)
    if read.status == "error":
        return False
    metadata = read.metadata
    ids = read_musicbrainz_identifiers(record.path)
    return (
        album_title_key(metadata.album)
        == album_title_key(record.album)
        == album_title_key(decision.proposed_album)
        and metadata.disc_number == record.disc_number
        and (missing_disc or record.disc_number == candidate.release_disc_number)
        and metadata.track_number == record.track_number == candidate.release_track_number
        and ids is not None
        and (not ids.album_id or ids.album_id == (decision.provider_release_id,))
        and (not ids.recording_id or ids.recording_id == (decision.provider_recording_id,))
    )


def _fingerprint_matches(
    session: Session, record: InventoryRecord, run: IdentificationRunModel, recording: str
) -> bool:
    """Only a single strong AcoustID identity on this song's same fingerprint counts."""
    # Apply clears the old byte snapshot and carries the recording identification.
    # Losing that identification or taking a different fingerprint breaks the link.
    if (
        record.current_fingerprint_id is None and not record.carried_identification
    ) or record.current_fingerprint_id not in (None, run.fingerprint_id):
        return False
    results = session.scalars(
        select(ProviderResultModel.payload)
        .join(
            IdentificationRunModel,
            IdentificationRunModel.id == ProviderResultModel.identification_run_id,
        )
        .where(
            IdentificationRunModel.inventory_record_id == record.id,
            IdentificationRunModel.fingerprint_id == run.fingerprint_id,
            IdentificationRunModel.status == "completed",
            ProviderResultModel.provider == "acoustid",
            ProviderResultModel.result_kind == "fingerprint_match",
        )
    )
    matched = False
    for raw in results:
        try:
            result = json.loads(raw)
        except (TypeError, ValueError, RecursionError):
            return False
        if not isinstance(result, dict):
            return False
        score, ids = result.get("score"), result.get("recording_ids")
        if (
            not isinstance(score, int | float)
            or isinstance(score, bool)
            or not 0 <= score <= 1
            or not isinstance(ids, list)
        ):
            return False
        if score >= FINGERPRINT_MATCH_MINIMUM_SCORE and ids:
            if ids != [recording]:
                return False
            matched = True
    return matched


@dataclass(frozen=True, slots=True)
class ApprovedRecording:
    """Whether the approval proves the exact recording. Shared by every recording credit."""

    outcome: Literal["ready", "conflict", "unproven", "excluded"]
    recording_id: str | None = None
    decision_id: str | None = None
    approval: str | None = None
    proof: str | None = None


def check_approved_recording(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord | ReviewDecisionModel,
    *,
    only_manual: bool = False,
    settings: UserSettings | None = None,
) -> ApprovedRecording:
    """Use a current manual approval or the applied decision selected by Fill."""
    recording = canonical_uuid(decision.provider_recording_id)
    if (
        decision.decision != "approved"
        or not recording
        or decision.inventory_record_id != record.id
        or (
            isinstance(decision, ReviewDecisionRecord)
            and (
                decision.origin != "manual"
                or decision.path != record.path
                or IdentificationReviewRepository(session).get_approved_decision(
                    record.path, decision.candidate_id
                )
                != decision
            )
        )
    ):
        return ApprovedRecording("conflict")
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if (
        candidate is None
        or candidate.inventory_record_id != record.id
        or candidate.provider != decision.provider
        or candidate.provider_release_id != decision.provider_release_id
        or candidate.provider_recording_id != recording
        or not candidate.identification_run_id
    ):
        return ApprovedRecording("conflict")
    # A missing disc is only eligible for an independent single-disc position check.
    # It cannot excuse a disagreement between the finished song and the inventory.
    missing_disc = (
        decision.origin == "full_auto"
        and record.disc_number is None
        and candidate.release_disc_number == 1
    )
    if isinstance(decision, ReviewDecisionModel) and not _finished_matches(
        record, candidate, decision, missing_disc=missing_disc
    ):
        if decision.origin == "full_auto":
            return ApprovedRecording("unproven", recording, decision.id, "unproven")
        return ApprovedRecording("conflict")
    run = session.get(IdentificationRunModel, candidate.identification_run_id)
    if run is None or run.inventory_record_id != record.id or run.status != "completed":
        return ApprovedRecording("conflict")
    proof = None
    if decision.origin == "full_auto":
        from beatneat.application.disc_titles import confirmed_position

        if not missing_disc and _fingerprint_matches(session, record, run, recording):
            proof = "fingerprint"
        elif confirmed_position(
            session,
            candidate,
            decision.id,
            settings or UserSettingsRepository(session).read(),
            require_single_disc=missing_disc,
        ):
            proof = "position"
        if not proof or only_manual:
            if proof:
                return ApprovedRecording("excluded", recording, decision.id, "full_auto", proof)
            return ApprovedRecording("unproven", recording, decision.id, "unproven")
    return ApprovedRecording("ready", recording, decision.id, decision.origin, proof)


def plan_conductor(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord | ReviewDecisionModel | None,
    *,
    now: datetime | None = None,
    only_manual: bool = False,
    settings: UserSettings | None = None,
) -> ConductorPlan:
    """Use a current manual approval or the applied decision selected by Fill."""
    if decision is not None and carries_exact_values(decision.provider):
        return ConductorPlan("conflict", conflict="exact_values")
    stored = read_conductor(record.path)
    if stored.protected:
        return ConductorPlan("conflict", stored.native, conflict=stored.conflict)
    if stored.native == "unsupported":
        return ConductorPlan("unsupported")
    if stored.value:
        return ConductorPlan("present", stored.native, existing=stored.value)
    if decision is None:
        return ConductorPlan("needs_research", stored.native)
    checked = check_approved_recording(
        session, record, decision, only_manual=only_manual, settings=settings
    )
    if checked.outcome == "conflict":
        return ConductorPlan("conflict", stored.native)
    if checked.outcome != "ready":
        return ConductorPlan(
            "excluded" if checked.outcome == "excluded" else "conflict",
            stored.native,
            recording_id=checked.recording_id,
            decision_id=checked.decision_id,
            approval=checked.approval,
            proof=checked.proof,
        )
    recording, proof = str(checked.recording_id), checked.proof
    instant = now or datetime.now(UTC)
    evidence = cached_conductor(ProviderCacheRepository(session), recording, now=instant)
    if evidence.status == "needs_research" and recording in retired_recordings(
        session, [recording], now=instant
    ):
        return ConductorPlan(
            "retired",
            stored.native,
            recording_id=recording,
            decision_id=decision.id,
            approval=decision.origin,
            proof=proof,
        )
    conflict = evidence.conflict
    try:
        spelling = conductor_name(session, evidence)
    except AmbiguousConductorName:
        spelling = None
        conflict = "spellings"
    return ConductorPlan(
        status=evidence.status if evidence.status != "ready" or spelling else "conflict",
        native=stored.native,
        recording_id=recording,
        decision_id=decision.id,
        evidence_digest=evidence.evidence_digest,
        has_work=evidence.has_work,
        artist_id=evidence.artist_id if spelling else None,
        canonical_name=evidence.name if spelling else None,
        credited_name=evidence.credited_name if spelling else None,
        value=spelling.value if spelling else None,
        source=spelling.source if spelling else None,
        conflict=conflict,
        approval=decision.origin,
        proof=proof,
    )
