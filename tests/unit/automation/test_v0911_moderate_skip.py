"""A deliberate skip stays separate from a missing match, a conflict or a human decision."""

from pathlib import Path

import pytest
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _REVIEWED
from tests.unit.automation.test_v0782_full_auto_plan import (
    assert_plan_matches,
    database_state,
    enable,
    plan_then_execute,
    seed,
)


@pytest.mark.parametrize("replay", [False, True])
def test_skip_is_reported_before_approval_or_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replay: bool
) -> None:
    seeded, service = seed(
        tmp_path,
        "skip",
        candidate__album="Uncertain Release",
        candidate__release_confidence_score=0.31,
    )
    try:
        enable(service, seeded, monkeypatch)
        path = seeded.source_path
        if replay:
            row, preserved = service._full_auto_review_selection(path)
            assert row and row.review_state == "approved" and preserved
        before = path.read_bytes()
        decisions = database_state(service)
        service.update_settings({"full_auto_moderate_evidence": "skip"})
        plan, result = plan_then_execute(service, [path])
        assert path.read_bytes() == before
        assert database_state(service) == decisions
    finally:
        service.close()
    planned, executed = plan["items"][0], result["items"][0]
    assert_plan_matches(planned, executed)
    assert planned["expected_outcome"] == "moderate_evidence_skipped"
    assert planned["hold"]["reason"] == "moderate_evidence_skipped"
    assert not planned["requires_attention"]
    assert result["moderate_evidence_skipped_count"] == 1


def test_skip_names_the_reason_even_for_an_explicit_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(
        tmp_path,
        "cover",
        candidate__album="Uncertain Release",
        candidate__release_confidence_score=0.31,
    )
    try:
        enable(service, seeded, monkeypatch)
        path = seeded.source_path
        before = path.read_bytes()
        photo = seeded.media_directory / "front.png"
        photo.write_bytes(_REVIEWED)
        service.update_settings(
            {
                "full_auto_moderate_evidence": "skip",
                "full_auto_reviewed_cover_on_held_tracks": True,
            }
        )
        plan, result = plan_then_execute(
            service, [path], artwork_choices={str(path): {"image_path": str(photo)}}
        )
        assert path.read_bytes() == before
    finally:
        service.close()
    planned, executed = plan["items"][0], result["items"][0]
    assert_plan_matches(planned, executed)
    assert planned["hold_cover"] == {"action": "excluded", "reason": "moderate_evidence_skipped"}
    assert executed["artwork_on_hold_exclusion"] == "moderate_evidence_skipped"
    assert not executed["artwork_embedded"]
    assert "moderate_evidence_skipped" not in executed["artwork_choice_not_applied_message"]


@pytest.mark.parametrize("kind", ["conflict", "keep", "strong"])
def test_skip_does_not_reclassify_other_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    changes = {"candidate__recording_confidence_score": 0.3} if kind == "conflict" else {}
    seeded, service = seed(tmp_path, kind, **changes)
    try:
        enable(service, seeded, monkeypatch)
        path = seeded.source_path
        service.update_settings({"full_auto_moderate_evidence": "skip"})
        if kind == "keep":
            service.record_reviewer_decision(path, kind="keep", note="Keep these tags.")
        item = service.plan_full_auto([path])["items"][0]
    finally:
        service.close()
    if kind == "conflict":
        assert item["hold"]["reason"] == "recording_confidence_below_threshold"
    else:
        assert item["expected_outcome"] == ("reviewer_kept" if kind == "keep" else "applied")
