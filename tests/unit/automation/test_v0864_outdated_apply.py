"""0.8.64 (review T1010): Review's Apply never repairs or writes on an audio finding an older
audit version left, when today's audit cannot check the file again.

Until now such a file kept the older finding in Apply's plan: the trim ran (verified and backed
up) and the tags were written. Now it is left out as "Check again first" in the single and the
bulk plan, before any repair, and a verdict that changed while a confirmation was held stops the
repair too. Each case covers a current finding, an outdated one and no finding. Synthetic files
and names only.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.unit.automation.test_v0861_repair_on_apply import (
    _second_track,
    _seeded,
    _truncate_seeded,
)
from tests.unit.automation.test_v0864_outdated_findings import CODES, OLDER, unjudgeable

from beatneat.application import audio_integrity
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation import apply_repairs
from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.ui.review_apply_repairs import plan_repairs

__all__ = ["unjudgeable"]


def _mark(service: AutomationService, source: Path, **values: Any) -> None:
    values.setdefault("audio_integrity_version", OLDER)
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(source))
            .values(**values)
        )


def _findings(*codes: str, severity: str = "fail") -> str:
    return json.dumps([{"code": code, "severity": severity, "summary": "s"} for code in codes])


def _receipts(service: AutomationService, source: Path) -> int:
    with service.session_factory() as session:
        return len(AudioRepairRepository(session).list_for_path(source))


def _check_again(reason: str | None) -> None:
    assert reason is not None and reason.startswith("Check again first.")
    assert "older version" in reason and "Check files again" in reason
    assert "Damaged" not in reason and not any(code in reason for code in CODES)


# -- one track ------------------------------------------------------------------------------------


def test_review_apply_leaves_unknown_audit_unchanged(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    seeded, service = _seeded(tmp_path, "review-unknown-finding")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        _mark(service, source)
        preview = service.preview_review_apply(source, seeded.candidate_id)
        assert unjudgeable and preview["writable"] is False
        refusal = preview["write_refusal"]
        assert refusal["reason"] == "integrity_outdated"
        assert refusal["next_step"]["operation"] == "library.integrity_recheck.run"
        _check_again(refusal["message"])
        # An execute that skips the preview is refused before any repair too.
        with pytest.raises(WriteRefusedError, match="Check again first"):
            service.execute_review_apply(
                source, seeded.candidate_id, confirmation_id=str(preview["confirmation_id"])
            )
        assert _receipts(service, source) == 0
        assert source.read_bytes() == original


def test_a_current_an_outdated_and_no_finding_plan_as_todays_audit_says(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "review-three-kinds")
    source = seeded.source_path
    key = normalize_path(source)
    with closing(service):
        _truncate_seeded(service, seeded)
        current = apply_repairs.plan_paths(service, [source])[key]
        assert [step.kind for step in current.steps] == ["final_frames"]
        # Outdated, and today's audit still finds the frame cut short: repaired as before.
        _mark(service, source)
        again = apply_repairs.plan_paths(service, [source])[key]
        assert [step.kind for step in again.steps] == ["final_frames"]
        # No finding: nothing to repair.
        _mark(service, source, audio_integrity_state="pass", audio_integrity_findings="[]")
        assert apply_repairs.plan_paths(service, [source]) == {}


@pytest.mark.parametrize("handling", ["repair_first", "skip"])
@pytest.mark.parametrize(
    ("state", "findings"),
    [
        ("fail", _findings("truncated_final_frame")),
        ("fail", _findings("duration_header_wrong")),
        ("fail", _findings("flac_structure_invalid")),
        ("fail", _findings("parser_failed")),  # no repair fixes it: still unknown, not damage
        ("attention", _findings("mp4_media_size_stale", severity="attention")),
    ],
)
def test_every_kind_of_unknown_finding_is_left_out_before_any_plan(
    tmp_path: Path,
    unjudgeable: list[Path],
    monkeypatch: pytest.MonkeyPatch,
    handling: str,
    state: str,
    findings: str,
) -> None:
    seeded, service = _seeded(tmp_path, "unknown-kinds", approved_damage_handling=handling)
    with closing(service):
        _mark(
            service,
            seeded.source_path,
            audio_integrity_state=state,
            audio_integrity_findings=findings,
        )

        def never(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("an unknown file was planned as damaged")

        monkeypatch.setattr(apply_repairs, "plan_damage", never)
        (plan,) = apply_repairs.plan_paths(service, [seeded.source_path]).values()
        assert plan.skipped and plan.steps == ()
        _check_again(plan.skip_reason)
        refusal = plan.refusal()
        assert refusal.reason == "integrity_outdated"
        assert refusal.next_step == {
            "operation": "library.integrity_recheck.run",
            "arguments": {"paths": [str(seeded.source_path)]},
        }
        # The desktop plans through the same rule.
        (desktop,) = plan_repairs(
            service.session_factory, lambda: service, [seeded.source_path]
        ).values()
        _check_again(desktop.skip_reason)


# -- bulk -----------------------------------------------------------------------------------------


def test_bulk_apply_leaves_out_only_the_unknown_file(
    tmp_path: Path, unjudgeable: list[Path]
) -> None:
    seeded, service = _seeded(tmp_path, "bulk-unknown")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        kept = [
            _second_track(service, seeded, f"{name}.mp3", f"{name} Title")
            for name in ("Second", "Third")
        ]
        for path, _candidate_id in kept:
            _mark(service, path, audio_integrity_state="pass", audio_integrity_findings="[]")
        _mark(service, seeded.source_path)
        preview = service.preview_bulk_review_apply(
            [
                {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                *({"path": str(path), "candidate_id": candidate} for path, candidate in kept),
            ]
        )
        (refused,) = preview["refused"]
        assert refused["path"] == str(seeded.source_path)
        assert refused["reason"] == "integrity_outdated"
        _check_again(refused["message"])
        assert preview["repair_count"] == 0 and preview["repairs"] == []
        # The other approved files are still planned.
        planned = json.dumps(preview["confirmation_manifests"], default=str)
        assert all(path.name in planned for path, _candidate_id in kept)
        assert seeded.source_path.name not in planned
        assert seeded.source_path.read_bytes() == original
        assert _receipts(service, seeded.source_path) == 0


# -- a verdict that changes while a confirmation is held ------------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [("unknown", "Check again first"), ("cleared", "Preview again"), ("other", "Preview again")],
)
def test_a_held_plan_is_stopped_when_its_verdict_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, message: str
) -> None:
    """The desktop runs the plan its confirmation showed; the automation server plans again."""

    seeded, service = _seeded(tmp_path, f"held-{change}")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        (plan,) = apply_repairs.plan_paths(service, [source]).values()
        assert plan.steps
        expected = capture_source_identity(source)
        if change == "unknown":
            monkeypatch.setattr(audio_integrity, "judge_in_memory", lambda _record, **_kw: None)
            _mark(service, source)
        elif change == "cleared":
            _mark(service, source, audio_integrity_state="pass", audio_integrity_findings="[]")
        else:
            _mark(
                service,
                source,
                audio_integrity_version=AUDIT_VERSION,
                audio_integrity_findings=_findings("truncated_final_frame", "parser_failed"),
            )
        with pytest.raises(apply_repairs.RepairRefused, match=message):
            apply_repairs.run_repairs(service, plan, expected=expected)
        batch = apply_repairs.run_batch(
            service, [plan], expected={normalize_path(source): expected}
        )
        assert batch.done == {} and message in batch.skipped[normalize_path(source)]
        assert source.read_bytes() == original
        assert _receipts(service, source) == 0


@pytest.mark.parametrize("refusal_reason", ["damaged_source", "integrity_outdated"])
def test_a_refused_repair_is_explained_in_words_never_by_its_internal_reason(
    refusal_reason: Any,
) -> None:
    """The desktop's "Apply stopped at ..., because ..." reads an exception's plain reason."""

    from beatneat.application.apply_failure_text import failure_reason

    refused = apply_repairs.RepairRefused("The audit changed.", refusal_reason=refusal_reason)
    assert refused.refusal_reason == refusal_reason
    assert "audit changed" in failure_reason(refused)
    assert refusal_reason not in failure_reason(refused)


def test_a_held_plan_whose_verdict_stands_still_repairs(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "held-same")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        (plan,) = apply_repairs.plan_paths(service, [source]).values()
        (done,) = apply_repairs.run_repairs(service, plan, expected=capture_source_identity(source))
        assert done.kind == "final_frames" and _receipts(service, source) == 1
