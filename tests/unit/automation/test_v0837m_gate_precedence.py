"""0.8.37 merge (parts RP and AC2): Full Auto's field policies come before the evidence confidence.

Part RP's field write policies hold an album change whose date they keep (``field_policy_hold``);
part AC2's routing (``research_confidence_routing`` = ``calibrated``) declines a proposal whose
evidence confidence is below the confident band (``evidence_confidence_below_band``). A proposal
both apply to is reported as the field policies' hold (RP's precedence), exactly as the approval
raises it; either gate alone keeps its own outcome.

Synthetic seed library only (``seed_synthetic_uat``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0837ac2_confidence_gate import _confidence, _seed

from beatneat.automation import service as automation_module


def _hold_date(service: Any) -> None:
    """Keep every date (``field_policy_date`` = ``never_change``): the seed's proposal moves the
    album and changes its date, so the field policies hold it."""

    settings = service._settings().model_copy(update={"field_policy_date": "never_change"})
    service.update_settings({"field_policy_date": "never_change"})
    service._settings = lambda: settings


def test_a_proposal_both_gates_hold_is_reported_as_the_field_policy_hold(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path, "both", routing="calibrated", confidence=_confidence(0.9, 0.8, 0.7)
    )
    try:
        _hold_date(service)
        item = service._review_queue_item(path)
        assert item is not None and item.field_policy_hold is not None
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(path)
    finally:
        service.close()
    assert held.value.outcome == "manual_release_review"
    assert held.value.classification is not None
    assert held.value.classification["reason"] == "field_policy_hold"
    assert "Nothing was approved or written" in held.value.message


def test_without_a_field_policy_the_confidence_gate_declines_as_before(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path, "confidence", routing="calibrated", confidence=_confidence(0.9, 0.8, 0.7)
    )
    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = service._full_auto_expected_outcome(path)
    finally:
        service.close()
    assert item is None
    assert "evidence_confidence_below_band" in str(outcome)


def test_under_score_routing_the_field_policy_hold_stays_the_approvals(tmp_path: Path) -> None:
    """With the default routing the confidence gate never acts, so the merge changes nothing:
    the hold comes from the approval, as part RP built it."""

    path, service = _seed(tmp_path, "score", routing="score", confidence=None)
    try:
        _hold_date(service)
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(path)
    finally:
        service.close()
    assert held.value.classification is not None
    assert held.value.classification["reason"] == "field_policy_hold"
