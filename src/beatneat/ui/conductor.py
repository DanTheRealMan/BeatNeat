"""Show only the recording and conductor evidence bound to a preview."""

from collections.abc import Sequence
from dataclasses import fields

from beatneat.application.mutation_plan import MutationManifest
from beatneat.domain.conductor import ConductorPlan
from beatneat.ui import review_messages as words

_REASONS = {
    "ready": words.CONDUCTOR_READY,
    "needs_research": words.CONDUCTOR_NEEDS_RESEARCH,
    "retired": words.CONDUCTOR_RETIRED,
    "unknown": words.CONDUCTOR_UNKNOWN,
    "present": words.CONDUCTOR_PRESENT,
    "conflict": words.CONDUCTOR_CONFLICT,
    "unsupported": words.CONDUCTOR_UNSUPPORTED,
    "excluded": words.CONDUCTOR_EXCLUDED,
}
_CONFLICTS = {
    "conductors": words.CONDUCTOR_CONFLICT_CONDUCTORS,
    "duplicate_conductor": words.CONDUCTOR_CONFLICT_DUPLICATE_CONDUCTOR,
    "exact_values": words.CONDUCTOR_CONFLICT_EXACT_VALUES,
    "medley": words.CONDUCTOR_CONFLICT_MEDLEY,
    "partial": words.CONDUCTOR_CONFLICT_PARTIAL,
    "qualified": words.CONDUCTOR_CONFLICT_QUALIFIED,
    "spellings": words.CONDUCTOR_CONFLICT_SPELLINGS,
    "works": words.CONDUCTOR_CONFLICT_WORKS,
}


def recorded_conductor(value: object) -> ConductorPlan | None:
    """Read Fill's preview evidence. The service also returns a separate display reason."""
    if not isinstance(value, dict):
        return None
    try:
        return ConductorPlan.from_document(
            {
                field.name: value[field.name]
                for field in fields(ConductorPlan)
                if field.name in value
            }
        )
    except (KeyError, TypeError, ValueError):
        return None


def conductor_reason(plan: ConductorPlan) -> str:
    if plan.approval == "unproven":
        return words.CONDUCTOR_UNPROVEN()
    if plan.other_field:
        return words.CONDUCTOR_CONFLICT_FIELD(field=plan.other_field)
    if plan.conflict:
        return _CONFLICTS[plan.conflict]()
    parts = [_REASONS[plan.status]()]
    if plan.credited_name and plan.value and plan.credited_name != plan.value:
        parts.append(words.SONG_ARTISTS_ALIAS(main=plan.value, name=plan.credited_name))
    if plan.without_work:
        parts.append(words.CONDUCTOR_NO_WORK())
    return " ".join(parts)


def conductor_note(plan: ConductorPlan) -> str:
    parts = [words.FIELD_CONDUCTOR(), conductor_reason(plan)]
    if plan.value:
        parts.append(f"{words.AFTER()} — {plan.value}")
        if plan.proof == "fingerprint":
            parts.append(words.CONDUCTOR_FINGERPRINT())
        elif plan.proof == "position":
            parts.append(words.CONDUCTOR_POSITION())
    if plan.existing:
        parts.append(f"{words.NOW()} — {plan.existing}")
    if plan.recording_id:
        parts.append(f"{words.CONDUCTOR_RECORDING()} — {plan.recording_id}")
    return " · ".join(parts)


def conductor_summary(manifests: Sequence[MutationManifest]) -> str:
    plans = [p for m in manifests if (p := m.managed_values.conductor) is not None]
    if not plans:
        return ""
    if len(plans) == 1:
        return f" {words.FIELD_CONDUCTOR()} · {conductor_reason(plans[0])}"
    changed = sum(p.value is not None for p in plans)
    summary = words.CONDUCTOR_COUNTS(changed=changed, kept=len(plans) - changed)
    if retired := sum(p.status == "retired" for p in plans):
        summary += " " + words.CONDUCTOR_RETIRED_SONGS(n=retired)
    return " " + summary


def conductor_details(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    return tuple(
        f"{m.source.path.name} · {conductor_note(plan)}"
        for m in manifests
        if (plan := m.managed_values.conductor) is not None
    )
