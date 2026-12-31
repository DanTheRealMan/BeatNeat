"""A filename-only move cannot make an outside change look approved."""

from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v092_review_recording import (
    _OTHER,
    _PRINT,
    Approval,
    _row,
    _sound,
    _touch,
)
from tests.unit.automation.test_v092_review_recording import approved as approved

from beatneat.application import filename_rename
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _FullAutoExpectedOutcome
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.pipeline import PROPOSAL_CHECK_REASONS, RECORDING_RETAINED


def _rename(service: AutomationService, source: Path) -> tuple[Path, str]:
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    plan = service.preview_filename_rename([source])
    receipt = service.execute_filename_rename([source], confirmation_id=plan["confirmation_id"])
    return Path(receipt["changes"][0]["target"]), receipt["operation_id"]


@pytest.mark.parametrize("prior_approval", [False, True], ids=["proposal", "approval"])
@pytest.mark.parametrize("playlist", [False, True], ids=["time", "size-and-playlist"])
def test_rename_marks_an_outside_edit_before_reopening_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prior_approval: bool, playlist: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-rename-recording")
    source, candidate = seeded.source_path, seeded.candidate_id
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        if prior_approval:
            service.approve(source, candidate)
        original = _row(service, source)
        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, original.id)
            assert row is not None
            row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
        if playlist:
            source.with_name("List.m3u8").write_text(source.name + "\n", encoding="utf-8")
            with source.open("ab") as output:
                output.write(b"TAG" + bytes(125))
            os.utime(source, ns=(source.stat().st_atime_ns, original.modified_time_ns))
        else:
            _touch(source)
        replacement = source.read_bytes()
        reads = _sound(monkeypatch, _OTHER)
        target, operation = _rename(service, source)
        moved = _row(service, target)
        assert moved.review_state == "required" and moved.fingerprint == _PRINT
        assert moved.recording_check_pending
        assert (moved.unresolved_reason in PROPOSAL_CHECK_REASONS) is not prior_approval
        assert (moved.unresolved_reason in RECORDING_RETAINED) == (
            original.duration_seconds is not None
            and original.duration_seconds == moved.duration_seconds
        )
        assert target.read_bytes() == replacement and not reads
        if playlist:
            assert target.name in target.with_name("List.m3u8").read_text(encoding="utf-8")
            service.undo_filename_rename(operation)
            target = source
            assert _row(service, target).unresolved_reason == moved.unresolved_reason
        service.scan(selected_files=[target])
        service.update_settings({"path_update_mode": "keep_current"})
        # Only a person can accept another recording: Full Auto leaves it for Review.
        with pytest.raises(_FullAutoExpectedOutcome) as held:
            service.approve(target, candidate, decision_origin="full_auto")
        assert "Check the recording" in str(held.value.message)
        assert not reads and target.read_bytes() == replacement
        answer = service.approve(target, candidate)
        assert answer["recording_accepted"] and "accepts the file as it is now" in answer["message"]
        assert reads == [target]
        assert _row(service, target).fingerprint == _OTHER


@pytest.mark.parametrize("playlist", [False, True])
def test_undo_checks_the_incoming_file_time_not_the_old_rename_plan(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, playlist: bool
) -> None:
    seeded, service = approved
    source = seeded.source_path
    if playlist:
        source.with_name("List.m3u8").write_text(source.name + "\n", encoding="utf-8")
    reads = _sound(monkeypatch, _PRINT)
    target, operation = _rename(service, source)
    assert not _row(service, target).recording_check_pending
    assert "recording_accepted" not in service.approve(target, seeded.candidate_id)
    assert not reads
    _touch(target)
    service.undo_filename_rename(operation)
    restored = _row(service, source)
    assert restored.recording_check_pending
    assert restored.unresolved_reason not in PROPOSAL_CHECK_REASONS
    assert restored.modified_time_ns == source.stat().st_mtime_ns
    assert service.approve(source, seeded.candidate_id)["recording_accepted"]
    assert reads == [source]


@pytest.mark.parametrize("undo", [False, True], ids=["rename", "undo"])
def test_projection_refuses_different_bytes_with_the_same_size_and_time(
    approved: Approval, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    seeded, service = approved
    source = seeded.source_path
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    )
    plan = service.preview_filename_rename([source])
    target = Path(plan["changes"][0]["target"])
    original = source.read_bytes()
    replacement = original[:-1] + bytes([original[-1] ^ 1])
    if undo:
        receipt = service.execute_filename_rename([source], confirmation_id=plan["confirmation_id"])
        source, target = target, source
    before = _row(service, source)
    capture = filename_rename.capture_source_identity

    def swapped(path: Path) -> SourceIdentity:
        if path == target and not source.exists():
            stamp = path.stat()
            path.write_bytes(replacement)
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        return capture(path)

    monkeypatch.setattr(filename_rename, "capture_source_identity", swapped)
    with pytest.raises(filename_rename.FilenameRenameError) as blocked:
        if undo:
            service.undo_filename_rename(receipt["operation_id"])
        else:
            service.execute_filename_rename([source], confirmation_id=plan["confirmation_id"])
    assert blocked.value.code == "filename_rename_recovery_required"
    assert target.read_bytes() == replacement
    assert _row(service, source) == before
