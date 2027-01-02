"""Field write policies where proposals, approvals and writes meet them (0.8.37 part RP).

The rules are ``domain/field_policies``; this module binds them to the application's values:

* :func:`decision_for` decides one proposal with the application's own comparison
  (``metadata_values_differ``: look-alike punctuation, spacing and letter case of the same value
  count as unchanged, as Keep current does) and its junk genres (``junk_genres``: a junk genre
  counts as no genre for *Fill only if empty*), from a research candidate's evidence
  (:func:`evidence_of`: its recording and release confidence, or a reviewer's own values);
* :func:`write_refusal` is the Apply preview's check: an exact manifest whose written values break
  a policy is refused (``field_policy``) before any backup or staged copy, so an approval made
  before a policy changed is never written against it;
* :func:`operation_refusal` is the check of the automatic rewrites (``automation/isolated_writes``:
  the genre repair, the artist-name unification, the credits and release-id repairs and the rest):
  a file whose planned values change a field under *Never change*, or change a value the file has
  under *Fill only if empty*, is left out (``field_policy``). Those rewrites apply rules you
  chose, not research guesses, so *Strong evidence only* does not hold them back.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from beatneat.application.metadata_comparison import (
    display_spelling_differs,
    review_values_differ,
)
from beatneat.domain.field_policies import (
    FIELD_LABELS,
    FIELDS,
    KEPT_TEXT,
    POLICY_LABELS,
    Evidence,
    FieldPolicies,
    PolicyDecision,
    decide,
)
from beatneat.domain.genre_policy import is_junk_genre, junk_keys
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER

FIELD_POLICY_REFUSAL = "field_policy"


def cover_policy_lock(policy: str, *, has_cover: bool, strong: bool) -> str | None:
    """Give the reason a front-cover change is blocked, including for a reviewed image."""

    if (
        policy == "never_change"
        or (policy == "fill_if_empty" and has_cover)
        or (policy == "strong_evidence_only" and not strong)
    ):
        return f"Cover {KEPT_TEXT} ({POLICY_LABELS[policy]})."
    return None


def cover_write_lock(policy: str, path: Path, *, strong: bool) -> str | None:
    """Check a front-cover write against the actual source before creating a backup."""

    from beatneat.audio.media import read_media_embedded_front_cover

    has_cover = policy == "fill_if_empty" and read_media_embedded_front_cover(path) is not None
    return cover_policy_lock(policy, has_cover=has_cover, strong=strong)


def policies_of(settings: Any) -> FieldPolicies:
    """The saved field policies."""

    return FieldPolicies.from_settings(settings)


def junk_check(settings: Any) -> Callable[[str], bool]:
    """Whether a genre is junk under ``junk_genres`` (a junk genre counts as none)."""

    keys = junk_keys(getattr(settings, "junk_genres", ()) or ())
    return lambda value: is_junk_genre(value, keys)


def evidence_of(candidate: Any) -> Evidence:
    """A candidate's evidence: its recording and release confidence; a reviewer's own values
    (``manual-values``) are strong evidence."""

    if candidate is None:
        return Evidence()
    return Evidence(
        recording_score=getattr(candidate, "recording_confidence_score", None),
        release_score=getattr(candidate, "release_confidence_score", None),
        reviewer=getattr(candidate, "provider", None) == MANUAL_VALUES_PROVIDER,
    )


def decision_for(
    settings: Any,
    current: Mapping[str, str | None],
    proposed: Mapping[str, str | None],
    candidate: Any,
    *,
    companions: bool = True,
) -> PolicyDecision:
    """One proposal decided under the saved policies (see the module)."""

    policies = policies_of(settings)
    evidence = evidence_of(candidate)
    if not policies.covers(reviewer=evidence.reviewer):
        from beatneat.domain.field_policies import NO_DECISION

        return NO_DECISION
    return decide(
        policies,
        current,
        proposed,
        evidence,
        differs=review_values_differ,
        is_junk_genre=junk_check(settings),
        display_only=display_spelling_differs,
        companions=companions,
    )


def inventory_values(record: Any) -> dict[str, str | None]:
    """The file's values of the managed fields, from its Library row."""

    return {name: getattr(record, name, None) for name in FIELDS}


def managed_values(values: Any) -> dict[str, str | None]:
    """The values a manifest writes (``ManagedID3Values``) for the managed fields."""

    return {name: getattr(values, name, None) for name in FIELDS}


def refusal_message(decision: PolicyDecision) -> str:
    """Why a write is refused, in plain words."""

    if decision.hold:
        return f"{decision.hold}. Nothing was written."
    named = ", ".join(
        f"{FIELD_LABELS.get(item.name, item.name)} ({POLICY_LABELS.get(item.policy, item.policy)})"
        for item in decision.kept
    )
    return (
        f"The write would change a field {KEPT_TEXT}: {named}. Approve the proposal again (the "
        "approval keeps those fields) or change the policy in Settings. Nothing was written."
    )


def write_refusal(
    settings: Any,
    current: Mapping[str, str | None],
    written: Mapping[str, str | None],
    candidate: Any,
) -> PolicyDecision | None:
    """The Apply preview's check of one exact manifest: the decision when its written values
    break a policy (a field the policy keeps would change, or an album change whose date the
    policy keeps), else None."""

    decision = decision_for(settings, current, written, candidate, companions=False)
    if not decision.kept and decision.hold is None:
        return None
    return decision


def manifest_refusal(session_factory: Any, settings: Any, manifest: Any) -> Any | None:
    """The Apply preview's check of one exact manifest (``MutationManifest``) against the file's
    Library row and the approved decision's candidate: a ``WriteRefusal`` (``field_policy``)
    when the written values break a policy, else None. Shared by ``review.apply`` (and its bulk
    form and Full Auto's planned write) and the desktop's Apply."""

    from beatneat.application.write_readiness import WriteRefusal
    from beatneat.db.models import IdentificationCandidateModel, ReviewDecisionModel
    from beatneat.db.repositories import InventoryRepository

    policy = getattr(settings, "field_policy_cover", "propose")
    cover = getattr(manifest, "artwork", None)
    if not policies_of(settings).active and (cover is None or policy == "propose"):
        return None
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(manifest.source.path)
        decision_row = session.get(ReviewDecisionModel, manifest.decision_id)
        candidate = (
            None
            if decision_row is None
            else session.get(IdentificationCandidateModel, decision_row.candidate_id)
        )
        if cover is not None and policy != "propose":
            from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER

            strong = cover.provenance.provider_key == REVIEWER_FILE_PROVIDER or evidence_of(
                candidate
            ).strong("cover")
            if message := cover_write_lock(policy, manifest.source.path, strong=strong):
                return WriteRefusal(reason="field_policy", message=message)
        if inventory is None:
            return None
        current = inventory_values(inventory)
        written = managed_values(manifest.managed_values)
        parts = getattr(manifest.managed_values, "inbox", None)
        if parts is not None:
            # Only the chosen fields are written. The rest of the manifest labels the song.
            chosen = dict(parts.tags.fields) if parts.tags else {}
            written = {
                name: ("; ".join(chosen[name]) or None) if name in chosen else value
                for name, value in current.items()
            }
        decision = write_refusal(settings, current, written, candidate)
    if decision is None:
        return None
    return WriteRefusal(
        reason="field_policy",
        message=refusal_message(decision),
        field_policy=tuple(item.document() for item in decision.kept),
    )


def operation_refusal(
    settings: Any, current: Mapping[str, str | None], written: Mapping[str, str | None]
) -> PolicyDecision | None:
    """The automatic rewrites' check (see the module): None when the planned values keep every
    field the *Never change* and *Fill only if empty* policies protect."""

    policies = policies_of(settings)
    if not policies.active:
        return None
    # The rewrites apply rules the user chose: their evidence counts as strong, and a value the
    # reviewer typed is no part of them.
    decision = decide(
        policies,
        current,
        written,
        Evidence(recording_score=1.0, release_score=1.0),
        differs=review_values_differ,
        is_junk_genre=junk_check(settings),
        companions=False,
    )
    if not decision.kept and decision.hold is None:
        return None
    return decision


__all__ = [
    "FIELD_POLICY_REFUSAL",
    "cover_policy_lock",
    "cover_write_lock",
    "decision_for",
    "evidence_of",
    "inventory_values",
    "junk_check",
    "managed_values",
    "manifest_refusal",
    "operation_refusal",
    "policies_of",
    "refusal_message",
    "write_refusal",
]
