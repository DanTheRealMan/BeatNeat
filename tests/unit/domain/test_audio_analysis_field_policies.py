"""Locally measured fields use their own write policies."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.config import UserSettings
from beatneat.domain.field_policies import FieldPolicies, Policy, allows_analyzed_field_write


def test_defaults_fill_empty_audio_fields_without_activating_identity_policies() -> None:
    settings = UserSettings()
    assert settings.field_policy_bpm == settings.field_policy_initial_key == "fill_if_empty"
    assert not FieldPolicies.from_settings(settings).active


@pytest.mark.parametrize("field", ("field_policy_bpm", "field_policy_initial_key"))
def test_unrecognized_policy_value_is_refused(field: str) -> None:
    with pytest.raises(ValidationError):
        UserSettings.model_validate({field: "unknown"})


@pytest.mark.parametrize(
    ("policy", "current", "proposed", "strong", "expected"),
    (
        ("propose", "119", "120", False, True),
        ("propose", None, "120", False, True),
        ("propose", "A minor", "a minor", True, False),
        ("propose", "119", "", True, False),
        ("propose", "119", None, True, False),
        ("fill_if_empty", None, "120", False, True),
        ("fill_if_empty", "   ", "A minor", False, True),
        ("fill_if_empty", "invalid but existing", "120", True, False),
        ("fill_if_empty", None, "  ", True, False),
        ("strong_evidence_only", None, "120", False, False),
        ("strong_evidence_only", "119", "120", False, False),
        ("strong_evidence_only", "119", "120", True, True),
        ("strong_evidence_only", None, "A minor", True, True),
        ("never_change", None, "120", True, False),
        ("never_change", "D minor", "A minor", True, False),
    ),
)
def test_local_policy_decides_one_measured_value(
    policy: Policy,
    current: str | None,
    proposed: str | None,
    strong: bool,
    expected: bool,
) -> None:
    assert (
        allows_analyzed_field_write(policy, current=current, proposed=proposed, strong=strong)
        is expected
    )
