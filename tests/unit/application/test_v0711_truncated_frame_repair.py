"""v0.7.11: repair a truncated final MPEG frame (trim it) before Full Auto writes the file."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

import beatneat.automation.service as automation_module
from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.application.truncated_frame_repair import (
    TruncatedFrameRepairError,
    locate_truncated_final_frame,
    repair_truncated_final_frame,
    undo_truncated_frame_repair,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION

# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames.
_HEADER = bytes.fromhex("fffb9000")
_FRAME = _HEADER + bytes(413)
_ID3V1 = b"TAG" + bytes(125)


def _mp3(frames: int = 400, *, partial: int = 150, trailer: bool = True) -> bytes:
    body = _FRAME * frames + (_FRAME[:partial] if partial else b"")
    return body + (_ID3V1 if trailer else b"")


def test_locates_the_partial_final_frame_before_an_id3v1_trailer() -> None:
    data = _mp3()
    frame = locate_truncated_final_frame(data)

    assert frame is not None
    assert (frame.start, frame.end) == (400 * 417, 400 * 417 + 150)
    assert locate_truncated_final_frame(_mp3(partial=0)) is None
    assert locate_truncated_final_frame(_mp3(trailer=False)) is not None


def test_repair_trims_only_the_partial_frame_and_keeps_a_verified_backup(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    original = _mp3()
    source.write_bytes(original)

    result = repair_truncated_final_frame(
        source, backup_root=tmp_path / "backup", operation_id="op1"
    )

    assert result.outcome == "repaired" and result.removed_bytes == 150
    assert source.read_bytes() == _FRAME * 400 + _ID3V1  # every complete frame and the tag kept
    assert result.backup_path is not None and result.backup_path.read_bytes() == original
    assert result.before_sha256 == hashlib.sha256(original).hexdigest()
    assert not list(tmp_path.glob(".*frame-repair*"))  # no staging file left behind

    undo_truncated_frame_repair(
        source,
        backup_path=result.backup_path,
        before_sha256=result.before_sha256,
        after_sha256=result.after_sha256 or "",
    )
    assert source.read_bytes() == original


def test_a_healthy_file_is_not_touched(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(_mp3(partial=0))

    result = repair_truncated_final_frame(
        source, backup_root=tmp_path / "backup", operation_id="op2"
    )

    assert result.outcome == "not_needed"
    assert not (tmp_path / "backup").exists()


def test_undo_refuses_a_file_changed_after_the_repair(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(_mp3())
    result = repair_truncated_final_frame(
        source, backup_root=tmp_path / "backup", operation_id="op3"
    )
    source.write_bytes(b"changed")

    with pytest.raises(TruncatedFrameRepairError, match="changed after the repair"):
        undo_truncated_frame_repair(
            source,
            backup_path=result.backup_path,  # type: ignore[arg-type]
            before_sha256=result.before_sha256 or "",
            after_sha256=result.after_sha256 or "",
        )


# ---- Full Auto source-health gate -----------------------------------------------------------


def _service_with_truncated_source(
    tmp_path: Path, handling: str, backup_strategy: str = "full_file"
) -> tuple[AutomationService, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "music"
    music.mkdir()
    source = music / "song.mp3"
    source.write_bytes(_mp3())
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "backup_strategy": backup_strategy,
            "truncated_frame_handling": handling,
        }
    )
    stat_result = source.stat()
    findings = [
        {
            "code": "truncated_final_frame",
            "severity": "fail",
            "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
        }
    ]
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=source,
            size_bytes=stat_result.st_size,
            modified_time_ns=stat_result.st_mtime_ns,
            status="ok",
        )
        repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=stat_result.st_size,
            expected_modified_time_ns=stat_result.st_mtime_ns,
            state="fail",
            summary="Fail - 1 audit finding(s)",
            findings_document=json.dumps(findings),
            audit_version="media-structural-v4",
            checked_at=datetime.now(UTC),
        )
    return service, source


def _receipts(service: AutomationService, source: Path) -> tuple[object, ...]:
    with service.session_factory() as session:
        return AudioRepairRepository(session).list_for_path(source)


def test_the_health_gate_only_checks_and_the_write_time_repair_is_undoable(
    tmp_path: Path,
) -> None:
    # 0.7.18 "repair only when written": the gate passes a trimmable frame without touching the
    # file; Full Auto trims it immediately before it writes the file.
    service, source = _service_with_truncated_source(tmp_path, "repair")
    original = source.read_bytes()
    before = source.stat()
    try:
        assert service._full_auto_source_health_outcome(source) is None
        assert source.read_bytes() == original
        assert source.stat().st_mtime_ns == before.st_mtime_ns
        assert _receipts(service, source) == ()

        repaired = service._full_auto_repair_truncated_frame_before_write(source)

        assert repaired is not None
        operation_id, result = repaired
        assert source.read_bytes() == _FRAME * 400 + _ID3V1
        assert result.before_sha256 == hashlib.sha256(original).hexdigest()
        assert result.after_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(source)
            (receipt,) = AudioRepairRepository(session).list_for_path(source)
        assert record is not None and record.size_bytes == len(source.read_bytes())
        assert "truncated_final_frame" not in (record.audio_integrity_findings or "")
        assert receipt.operation_id == operation_id
        assert receipt.removed_bytes == 150 and receipt.backup_path is not None
        # A later write of the same track does not trim again.
        assert service._full_auto_repair_truncated_frame_before_write(source) is None

        service.undo_truncated_frame_repair(receipt.operation_id)
        assert source.read_bytes() == original
    finally:
        service.close()


def test_a_trim_that_cannot_be_made_stops_the_write_and_leaves_the_file_unchanged(
    tmp_path: Path,
) -> None:
    service, source = _service_with_truncated_source(tmp_path, "repair")
    try:
        # The audit still reports the truncated frame, but the bytes no longer end in one.
        source.write_bytes(_mp3(partial=0))
        changed = source.read_bytes()

        outcome = service._full_auto_source_health_outcome(source)
        assert outcome is not None and outcome["outcome"] == "source_recovery_required"
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as stopped:
            service._full_auto_repair_truncated_frame_before_write(source)

        assert stopped.value.outcome == "source_recovery_required"
        assert "was not written" in stopped.value.message
        assert source.read_bytes() == changed
        assert _receipts(service, source) == ()
    finally:
        service.close()


def test_another_failure_beside_the_truncated_frame_is_quarantined_untouched(
    tmp_path: Path,
) -> None:
    service, source = _service_with_truncated_source(tmp_path, "repair")
    original = source.read_bytes()
    try:
        with service.session_factory.begin() as session:
            repository = InventoryRepository(session)
            record = repository.get_by_path(source)
            assert record is not None
            repository.save_audio_integrity_if_current(
                inventory_record_id=record.id,
                expected_size_bytes=record.size_bytes,
                expected_modified_time_ns=record.modified_time_ns,
                state="fail",
                summary="Fail - 2 audit finding(s)",
                findings_document=json.dumps(
                    [
                        {"code": "truncated_final_frame", "severity": "fail", "summary": "x"},
                        {"code": "bitrate_missing", "severity": "fail", "summary": "y"},
                    ]
                ),
                # 0.8.64: today's audit, so the failure beside the frame is current (a v4 audit
                # naming a missing bit rate is outdated and would be checked again first).
                audit_version=AUDIT_VERSION,
                checked_at=datetime.now(UTC),
            )

        outcome = service._full_auto_source_health_outcome(source)

        assert outcome is not None and outcome["outcome"] == "source_recovery_required"
        assert source.read_bytes() == original
        assert _receipts(service, source) == ()
    finally:
        service.close()


def test_source_recovery_review_never_trims_a_frame(tmp_path: Path) -> None:
    service, source = _service_with_truncated_source(tmp_path, "repair")
    original = source.read_bytes()
    try:
        review = service.source_recovery_review([source])

        assert review["mutated_media"] is False
        assert source.read_bytes() == original
        assert _receipts(service, source) == ()
    finally:
        service.close()


def test_database_history_repairs_are_undone_from_their_trimmed_bytes(tmp_path: Path) -> None:
    """0.8.37 (part LA): no backup is kept under "Database history only", yet the repair
    is undoable: its receipt keeps the trimmed bytes (at most one partial frame)."""

    service, source = _service_with_truncated_source(tmp_path, "repair", "database_history")
    original = source.read_bytes()
    try:
        assert service._full_auto_repair_truncated_frame_before_write(source) is not None
        with service.session_factory() as session:
            (receipt,) = AudioRepairRepository(session).list_for_path(source)
        assert receipt.backup_path is None
        assert not list((tmp_path / "backups").rglob("*.mp3"))
        assert receipt.removed_offset == 400 * 417
        assert receipt.removed_data == _FRAME[:150]
        assert receipt.undoable is True

        result = service.undo_truncated_frame_repair(receipt.operation_id)

        assert result["restored_from"] == "trimmed_bytes"
        assert source.read_bytes() == original
        with pytest.raises(ValueError, match="already undone"):
            service.undo_truncated_frame_repair(receipt.operation_id)
    finally:
        service.close()


def test_a_repair_made_before_the_trimmed_bytes_without_a_backup_stays_final(
    tmp_path: Path,
) -> None:
    service, source = _service_with_truncated_source(tmp_path, "repair", "database_history")
    try:
        assert service._full_auto_repair_truncated_frame_before_write(source) is not None
        with service.session_factory.begin() as session:
            session.execute(
                text("UPDATE audio_repair_receipts SET removed_offset = NULL, removed_data = NULL")
            )
        with service.session_factory() as session:
            (receipt,) = AudioRepairRepository(session).list_for_path(source)
        assert receipt.undoable is False
        with pytest.raises(ValueError, match="cannot be undone"):
            service.undo_truncated_frame_repair(receipt.operation_id)
    finally:
        service.close()


def test_trimmed_bytes_restore_only_the_exact_repaired_file(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    original = _mp3()
    source.write_bytes(original)
    result = repair_truncated_final_frame(source, backup_root=tmp_path / "b", operation_id="op")
    assert result.removed_data is not None and result.removed_offset is not None
    arguments = {
        "backup_path": None,
        "before_sha256": result.before_sha256 or "",
        "after_sha256": result.after_sha256 or "",
    }
    with pytest.raises(TruncatedFrameRepairError, match="do not rebuild"):
        undo_truncated_frame_repair(
            source, removed_offset=result.removed_offset, removed_data=b"x" * 150, **arguments
        )
    repaired = source.read_bytes()
    source.write_bytes(repaired + b"changed")
    with pytest.raises(TruncatedFrameRepairError, match="changed after the repair"):
        undo_truncated_frame_repair(
            source,
            removed_offset=result.removed_offset,
            removed_data=result.removed_data,
            **arguments,
        )
    source.write_bytes(repaired)
    assert (
        undo_truncated_frame_repair(
            source,
            removed_offset=result.removed_offset,
            removed_data=result.removed_data,
            **arguments,
        )
        == "trimmed_bytes"
    )
    assert source.read_bytes() == original


def test_write_as_is_and_skip_leave_the_audio_untouched(tmp_path: Path) -> None:
    for handling, blocked in (("write_as_is", False), ("skip", True)):
        base = tmp_path / handling
        base.mkdir()
        service, source = _service_with_truncated_source(base, handling)
        original = source.read_bytes()
        try:
            outcome = service._full_auto_source_health_outcome(source)
            assert source.read_bytes() == original
            assert (outcome is not None) is blocked
            if blocked:
                assert outcome["outcome"] == "source_recovery_required"  # type: ignore[index]
            # Neither setting trims the frame when Full Auto writes the file.
            assert service._full_auto_repair_truncated_frame_before_write(source) is None
            assert source.read_bytes() == original
            assert _receipts(service, source) == ()
        finally:
            service.close()


def test_repair_operation_previews_then_executes(tmp_path: Path) -> None:
    service, source = _service_with_truncated_source(tmp_path, "skip")
    try:
        preview = service.invoke("audio.repair_truncated_frames.preview", {"paths": [str(source)]})
        assert preview["repairable_count"] == 1
        result = service.invoke(
            "audio.repair_truncated_frames.execute",
            {"paths": [str(source)], "preview_id": preview["preview_id"]},
        )
        assert result["repaired_count"] == 1
        assert result["items"][0]["undo_available"] is True
        with pytest.raises(ValueError, match="preview the repair again"):
            service.invoke(
                "audio.repair_truncated_frames.execute",
                {"paths": [str(source)], "preview_id": preview["preview_id"]},
            )
    finally:
        service.close()


def test_the_repaired_file_passes_the_structural_audit(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(_mp3())
    repair_truncated_final_frame(source, backup_root=tmp_path / "backup", operation_id="op4")
    stat_result = source.stat()
    record = type(
        "Record",
        (),
        {
            "id": 1,
            "path": source,
            "size_bytes": stat_result.st_size,
            "modified_time_ns": stat_result.st_mtime_ns,
            "fingerprint_duration_seconds": None,
        },
    )()

    findings = inspect_audio_integrity(record).findings  # type: ignore[arg-type]

    assert "truncated_final_frame" not in {finding.code for finding in findings}


def test_repair_keeps_the_current_identification_run_current(tmp_path: Path) -> None:
    from beatneat.db.identification_repository import IdentificationWorkRepository
    from beatneat.db.models import (
        FingerprintModel,
        IdentificationRunModel,
        InventoryRecordModel,
    )

    service, source = _service_with_truncated_source(tmp_path, "repair")
    before = source.stat()
    try:
        with service.session_factory.begin() as session:
            fingerprint = FingerprintModel(
                algorithm="chromaprint",
                algorithm_version="1",
                duration_ms=167_000,
                fingerprint_payload="AQAA",
                fingerprint_digest="d" * 64,
                generated_at=datetime.now(UTC),
            )
            session.add(fingerprint)
            session.flush()
            record = session.query(InventoryRecordModel).one()
            run = IdentificationRunModel(
                id="run-1",
                inventory_record_id=record.id,
                fingerprint_id=fingerprint.id,
                source_size_bytes=before.st_size,
                source_modified_time_ns=before.st_mtime_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=datetime.now(UTC),
            )
            session.add(run)
            record.current_fingerprint_id = fingerprint.id
            record.current_identification_run_id = run.id

        # 0.7.18: the trim happens after research, immediately before Full Auto writes.
        service._full_auto_repair_truncated_frame_before_write(source)

        assert source.stat().st_size == before.st_size - 150
        with service.session_factory() as session:
            assert IdentificationWorkRepository(session).identification_run_is_current("run-1")
    finally:
        service.close()
