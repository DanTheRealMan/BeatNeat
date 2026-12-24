"""Show only the recording and the orchestra or soloist evidence bound to a preview."""

from collections.abc import Sequence
from dataclasses import fields

from beatneat.application.mutation_plan import MutationManifest
from beatneat.domain.classical_credits import MAX_SOLOISTS, CreditPlan
from beatneat.messages import Message
from beatneat.ui import review_messages as words

_ROLES = ("orchestra", "soloists")
_REASONS: dict[tuple[str, str], Message] = {
    ("orchestra", "ready"): words.CREDIT_ORCHESTRA_READY,
    ("soloists", "ready"): words.CREDIT_SOLOISTS_READY,
    ("orchestra", "unknown"): words.CREDIT_ORCHESTRA_UNKNOWN,
    ("soloists", "unknown"): words.CREDIT_SOLOISTS_UNKNOWN,
    ("orchestra", "present"): words.CREDIT_ORCHESTRA_PRESENT,
    ("soloists", "present"): words.CREDIT_SOLOISTS_PRESENT,
    ("orchestra", "conflict"): words.CREDIT_ORCHESTRA_CONFLICT,
    ("soloists", "conflict"): words.CREDIT_SOLOISTS_CONFLICT,
    ("orchestra", "unsupported"): words.CREDIT_ORCHESTRA_UNSUPPORTED,
    ("soloists", "unsupported"): words.CREDIT_SOLOISTS_UNSUPPORTED,
    ("soloists", "id3v23"): words.CREDIT_SOLOISTS_ID3V23,
    ("soloists", "not_classical"): words.CREDIT_SOLOISTS_NOT_CLASSICAL,
}
_SHARED = {
    "needs_research": words.CONDUCTOR_NEEDS_RESEARCH,
    "retired": words.CONDUCTOR_RETIRED,
    "excluded": words.CONDUCTOR_EXCLUDED,
}
_CONFLICTS = {
    "orchestras": words.CREDIT_CONFLICT_ORCHESTRAS,
    "duplicate": words.CREDIT_CONFLICT_DUPLICATE,
    "exact_values": words.CREDIT_CONFLICT_EXACT_VALUES,
    "spellings": words.CREDIT_CONFLICT_SPELLINGS,
    "partial": words.CONDUCTOR_CONFLICT_PARTIAL,
    "medley": words.CREDIT_CONFLICT_MEDLEY,
    "works": words.CREDIT_CONFLICT_WORKS,
    "qualified": words.CREDIT_CONFLICT_QUALIFIED,
    "roles": words.CREDIT_CONFLICT_ROLES,
}


def credit_label(role: str) -> str:
    return words.FIELD_ORCHESTRA() if role == "orchestra" else words.FIELD_SOLOISTS()


def recorded_credit(value: object) -> CreditPlan | None:
    """Read Fill's preview evidence. The service also returns a separate display reason."""
    if not isinstance(value, dict):
        return None
    try:
        return CreditPlan.from_document(
            {field.name: value[field.name] for field in fields(CreditPlan) if field.name in value}
        )
    except (KeyError, TypeError, ValueError):
        return None


def credit_reason(plan: CreditPlan) -> str:
    if plan.approval == "unproven":
        return words.CONDUCTOR_UNPROVEN()
    if plan.other_field:
        return words.CREDIT_CONFLICT_FIELD(field=plan.other_field)
    if plan.conflict == "many":
        return words.CREDIT_CONFLICT_MANY(n=MAX_SOLOISTS)
    if plan.conflict:
        return _CONFLICTS[plan.conflict]()
    message = _SHARED.get(plan.status) or _REASONS[(plan.role, plan.status)]
    parts = [message()]
    if plan.status == "ready" and not plan.has_work:
        parts.append(words.CONDUCTOR_NO_WORK())
    return " ".join(parts)


def credit_note(plan: CreditPlan) -> str:
    parts = [credit_label(plan.role), credit_reason(plan)]
    if plan.values:
        parts.append(f"{words.AFTER()} — {'; '.join(plan.values)}")
        if plan.proof == "fingerprint":
            parts.append(words.CONDUCTOR_FINGERPRINT())
        elif plan.proof == "position":
            parts.append(words.CONDUCTOR_POSITION())
    if plan.existing:
        parts.append(f"{words.NOW()} — {'; '.join(plan.existing)}")
    if plan.recording_id:
        parts.append(f"{words.CONDUCTOR_RECORDING()} — {plan.recording_id}")
    return " · ".join(parts)


def _plan(manifest: MutationManifest, role: str) -> CreditPlan | None:
    plan = getattr(manifest.managed_values, role, None)
    return plan if isinstance(plan, CreditPlan) else None


def credit_summary(manifests: Sequence[MutationManifest]) -> str:
    text = ""
    for role in _ROLES:
        plans = [p for m in manifests if (p := _plan(m, role)) is not None]
        if not plans:
            continue
        if len(plans) == 1:
            text += f" {credit_label(role)} · {credit_reason(plans[0])}"
            continue
        changed = sum(bool(p.values) for p in plans)
        text += " " + words.CREDIT_COUNTS(
            credit=credit_label(role), changed=changed, kept=len(plans) - changed
        )
        if retired := sum(p.status == "retired" for p in plans):
            text += " " + words.CONDUCTOR_RETIRED_SONGS(n=retired)
    return text


def credit_details(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    return tuple(
        f"{m.source.path.name} · {credit_note(plan)}"
        for role in _ROLES
        for m in manifests
        if (plan := _plan(m, role)) is not None
    )


def has_credits(manifest: MutationManifest) -> bool:
    return any(_plan(manifest, role) is not None for role in _ROLES)
