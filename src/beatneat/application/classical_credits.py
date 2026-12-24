"""The orchestra and soloists of an approved recording, from its saved performance credits.

They follow the conductor's rules: off at first, only empty native fields, the same recording
proof for Full Auto approvals, no new lookups at Apply or Fill.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from beatneat.application.conductor import check_approved_recording
from beatneat.application.conductor_names import AmbiguousConductorName, credited_spelling
from beatneat.application.credit_model import classical_composer
from beatneat.application.mutation_plan import MutationManifest
from beatneat.audio.classical_credits import read_credit
from beatneat.config import UserSettings, composer_name_list
from beatneat.db.conductor_research import retired_recordings
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository, ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionRecord
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.classical_credits import ROLES, CreditPlan, soloist_value
from beatneat.domain.identification import carries_exact_values
from beatneat.providers.musicbrainz_works import CreditEvidence, cached_credits

_SETTINGS = {"orchestra": "fill_missing_orchestra", "soloists": "fill_missing_soloists"}


def enabled_roles(settings: UserSettings) -> tuple[str, ...]:
    return tuple(role for role in ROLES if getattr(settings, _SETTINGS[role]))


def credit_preview(plan: CreditPlan) -> dict[str, object]:
    """Explain the field without changing the evidence bound to the manifest."""
    return {**plan.document(), "reason": plan.reason}


def credit_previews(manifests: Iterable[MutationManifest]) -> dict[str, object]:
    manifests = list(manifests)
    result: dict[str, object] = {}
    for role, key in (("orchestra", "orchestras"), ("soloists", "soloists")):
        rows = [
            {"path": str(manifest.source.path), **credit_preview(plan)}
            for manifest in manifests
            if (plan := getattr(manifest.managed_values, role)) is not None
        ]
        if rows:
            counts = Counter(str(row["status"]) for row in rows)
            counts.setdefault("retired", 0)
            result[key] = rows
            result[f"{'orchestra' if role == 'orchestra' else 'soloist'}_counts"] = dict(counts)
    return result


def manual_credits(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord,
    settings: UserSettings,
) -> dict[str, CreditPlan]:
    """Only a manually approved recording can add these fields in Review Apply."""
    if decision.origin != "manual":
        return {}
    return {
        role: plan_credit(session, record, decision, role, settings=settings)
        for role in enabled_roles(settings)
    }


def recheck_manual_credits(
    session: Session,
    manifest: MutationManifest,
    candidate_id: str,
    *,
    settings: UserSettings | None = None,
) -> None:
    """A retained desktop preview must still match the live approval and saved evidence."""
    values = manifest.managed_values
    expected = {role: plan for role in ROLES if (plan := getattr(values, role)) is not None}
    settings = settings or UserSettingsRepository(session).read()
    if not enabled_roles(settings) and not expected:
        return
    path = manifest.source.path
    record = InventoryRepository(session).get_by_path(path)
    decision = IdentificationReviewRepository(session).get_approved_decision(path, candidate_id)
    if (
        record is None
        or decision is None
        or decision.id != manifest.decision_id
        or manual_credits(session, record, decision, settings) != expected
    ):
        raise ValueError("The orchestra, soloists or the approval changed. Preview again.")


def _skip(role: str, status: str, native: str = "unsupported", **values: object) -> CreditPlan:
    return CreditPlan(role, status, native, **values)  # type: ignore[arg-type]


def plan_credit(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord | ReviewDecisionModel | None,
    role: str,
    *,
    now: datetime | None = None,
    only_manual: bool = False,
    settings: UserSettings | None = None,
) -> CreditPlan:
    """Use a current manual approval or the applied decision selected by Fill."""
    if decision is not None and carries_exact_values(decision.provider):
        return _skip(role, "conflict", conflict="exact_values")
    stored = read_credit(role, record.path)
    if stored.protected:
        return _skip(role, "conflict", stored.native, conflict=stored.conflict)
    if stored.native == "unsupported":
        return _skip(role, "unsupported")
    if stored.values:
        return _skip(role, "present", stored.native, existing=stored.values)
    if role == "soloists" and stored.native == "id3v23":
        return _skip(role, "id3v23", stored.native)
    if decision is None:
        return _skip(role, "needs_research", stored.native)
    checked = check_approved_recording(
        session, record, decision, only_manual=only_manual, settings=settings
    )
    if checked.outcome == "conflict":
        return _skip(role, "conflict", stored.native)
    if checked.outcome != "ready":
        return _skip(
            role,
            "excluded" if checked.outcome == "excluded" else "conflict",
            stored.native,
            recording_id=checked.recording_id,
            decision_id=checked.decision_id,
            approval=checked.approval,
            proof=checked.proof,
        )
    recording = str(checked.recording_id)
    proved: dict[str, object] = {
        "recording_id": recording,
        "decision_id": decision.id,
        "approval": decision.origin,
        "proof": checked.proof,
    }
    instant = now or datetime.now(UTC)
    evidence = cached_credits(ProviderCacheRepository(session), recording, now=instant)[role]
    if evidence.status == "needs_research":
        status = (
            "retired"
            if recording in retired_recordings(session, [recording], now=instant)
            else "needs_research"
        )
        return _skip(role, status, stored.native, **proved)
    if role == "soloists" and not is_classical(
        evidence, settings or UserSettingsRepository(session).read()
    ):
        return _skip(
            role,
            "not_classical",
            stored.native,
            evidence_digest=evidence.evidence_digest,
            has_work=evidence.has_work,
            **proved,
        )
    return _from_evidence(session, role, stored.native, evidence, proved)


def is_classical(evidence: CreditEvidence, settings: UserSettings) -> bool:
    """Soloists belong to classical recordings only, never to every credited pop musician.

    The saved MusicBrainz answer must name a conductor or an orchestra for this recording, or
    link it to a work by a classical composer: the built-in list or a name in More
    composers (``credit_model_composer_names``). A pop or rock song names neither.
    """
    if evidence.ensemble_led:
        return True
    extra = composer_name_list(settings.credit_model_composer_names)
    return any(classical_composer(name, extra) for name in evidence.composers)


def _from_evidence(
    session: Session,
    role: str,
    native: str,
    evidence: CreditEvidence,
    proved: dict[str, object],
) -> CreditPlan:
    base = {
        **proved,
        "evidence_digest": evidence.evidence_digest,
        "has_work": evidence.has_work,
    }
    if evidence.status != "ready":
        return _skip(role, evidence.status, native, conflict=evidence.conflict, **base)
    values: list[str] = []
    ids: list[str] = []
    for person in evidence.people:
        try:
            spelling = credited_spelling(
                session, person.artist_id, person.name, person.credited_name
            )
        except AmbiguousConductorName:
            return _skip(role, "conflict", native, conflict="spellings", **base)
        if spelling is None:
            return _skip(role, "conflict", native, **base)
        value = (
            spelling.value if role == "orchestra" else soloist_value(spelling.value, person.role)
        )
        if value in values:
            continue
        values.append(value)
        ids.append(person.artist_id)
    try:
        return _skip(role, "ready", native, artist_ids=tuple(ids), values=tuple(values), **base)
    except ValueError:
        return _skip(role, "conflict", native, conflict="roles", **base)
