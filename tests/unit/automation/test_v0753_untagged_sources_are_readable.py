"""0.7.53: Full Auto's source-health gate passes an untagged file whose audit proves its audio.

Example: 263 of 373 reviewed live-show, Test Tones and Comedy files (FLAC
'no_tags', MP3 'no_id3', audio integrity 'pass') were refused as ``source_recovery_required`` /
"inventory source unreadable"; files whose inventory status was 'ok' were written. An untagged
status alone does not prove audio (bytes that are not audio at all also scan as 'no_id3'), so
the current structural audit of the exact file must be 'pass' or 'attention'.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository


def _service_with(
    tmp_path: Path, *, name: str, status: str, audit: str | None
) -> tuple[AutomationService, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    source = tmp_path / "music" / name
    source.parent.mkdir()
    source.write_bytes(b"\x00" * 4096)
    stat_result = source.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.upsert_discovered_file(
            path=source,
            size_bytes=stat_result.st_size,
            modified_time_ns=stat_result.st_mtime_ns,
            status=status,
        )
        if audit is not None:
            repository.save_audio_integrity_if_current(
                inventory_record_id=record.id,
                expected_size_bytes=stat_result.st_size,
                expected_modified_time_ns=stat_result.st_mtime_ns,
                state=audit,
                summary=f"{audit} - synthetic",
                findings_document=json.dumps([]),
                audit_version=AUDIT_VERSION,
                checked_at=datetime.now(UTC),
            )
    return service, source


@pytest.mark.parametrize(
    ("name", "status", "audit"),
    [
        ("tone.mp3", "no_id3", "pass"),
        ("tone.flac", "no_tags", "pass"),
        ("tone.flac", "no_tags", "attention"),
    ],
)
def test_an_untagged_source_with_a_current_passing_audit_is_readable(
    tmp_path: Path, name: str, status: str, audit: str
) -> None:
    service, source = _service_with(tmp_path, name=name, status=status, audit=audit)
    try:
        assert service._full_auto_source_health_outcome(source) is None
    finally:
        service.close()


@pytest.mark.parametrize(
    ("status", "audit"), [("no_id3", None), ("no_tags", None), ("error", "pass")]
)
def test_an_untagged_source_without_audit_proof_or_an_error_status_stays_unreadable(
    tmp_path: Path, status: str, audit: str | None
) -> None:
    service, source = _service_with(tmp_path, name="tone.mp3", status=status, audit=audit)
    try:
        outcome = service._full_auto_source_health_outcome(source)
        assert outcome is not None
        assert outcome["outcome"] == "source_recovery_required"
        assert "inventory source unreadable" in outcome["classification"]["signals"]
    finally:
        service.close()


def test_an_untagged_source_whose_audit_is_stale_stays_unreadable(tmp_path: Path) -> None:
    service, source = _service_with(tmp_path, name="tone.flac", status="no_tags", audit="pass")
    try:
        source.write_bytes(b"\x01" * 5000)  # the audited snapshot no longer matches the file
        outcome = service._full_auto_source_health_outcome(source)
        assert outcome is not None
        assert "inventory source unreadable" in outcome["classification"]["signals"]
    finally:
        service.close()
