"""Desktop Apply and Fill show the same reason as the service, in every draft language."""

import pytest

from beatneat.application.classical_credits import credit_preview
from beatneat.domain.classical_credits import CreditPlan
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.classical_credits import credit_note, credit_reason, recorded_credit
from beatneat.ui.release_fill_dialog import _notes

_SKIPS = [
    CreditPlan("orchestra", "excluded", approval="full_auto", proof="position"),
    CreditPlan("soloists", "conflict", approval="unproven"),
    CreditPlan("orchestra", "present", "vorbis", existing=("Own Orchestra",)),
    CreditPlan("soloists", "present", "id3v24", existing=("Ana (violin)",)),
    CreditPlan("soloists", "id3v23", "id3v23"),
    CreditPlan("orchestra", "needs_research"),
    CreditPlan("soloists", "retired"),
    CreditPlan("soloists", "not_classical", "vorbis"),
    CreditPlan("soloists", "conflict", "vorbis", conflict="alias_soloists"),
    CreditPlan("soloists", "conflict", "id3v24", conflict="alias_musiciancredits"),
    *(
        CreditPlan(role, status)
        for role in ("orchestra", "soloists")
        for status in ("unknown", "conflict", "unsupported")
    ),
    *(
        CreditPlan("orchestra", "conflict", conflict=code)
        for code in (
            "orchestras",
            "duplicate",
            "exact_values",
            "spellings",
            "partial",
            "medley",
            "works",
            "qualified",
            "roles",
            "many",
            "ensemble",
            "performer",
            "tmcl",
            "apev2",
            "mp4_lowercase",
        )
    ),
]


@pytest.mark.parametrize("plan", _SKIPS, ids=lambda plan: f"{plan.role}-{plan.status}")
def test_every_skip_keeps_the_exact_reason_and_is_translated(plan: CreditPlan) -> None:
    assert credit_reason(plan) == plan.reason
    assert plan.reason in credit_note(plan)
    for value in plan.existing:
        assert value in credit_note(plan)
    row = {plan.role: credit_preview(plan), "notes": {plan.role: plan.reason}}
    assert recorded_credit(row[plan.role]) == plan
    assert plan.reason in _notes(row, detailed=True)
    for language in ("de", "es", "fr"):
        with using_catalog(load_catalog(language)):
            translated = credit_reason(plan)
            assert translated and translated != plan.reason
            assert translated in _notes(row)
            if plan.other_field:
                assert plan.other_field in translated


def test_a_ready_plan_names_each_value_and_its_proof() -> None:
    plan = CreditPlan(
        "soloists",
        "ready",
        "vorbis",
        recording_id="11111111-0000-4000-8000-000000000000",
        decision_id="decision",
        evidence_digest="c" * 64,
        artist_ids=(
            "44444444-4444-4444-8444-444444444444",
            "55555555-5555-4555-8555-555555555555",
        ),
        values=("Ana Vale (violin)", "Ben Ode (soprano vocals)"),
        approval="full_auto",
        proof="fingerprint",
    )
    note = credit_note(plan)
    assert credit_reason(plan) == plan.reason
    assert "Ana Vale (violin); Ben Ode (soprano vocals)" in note
    assert "fingerprint" in note and plan.recording_id in note
