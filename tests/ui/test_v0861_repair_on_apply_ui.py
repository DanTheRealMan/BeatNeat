"""0.8.61 (part repair-on-apply): the desktop's own Apply repairs an approved damaged file first.

The window's single Apply and Bulk Apply plan the repairs in their preflight, list each one as a
"Repair first" row before the tag changes in the one confirmation, and run them in the write's
worker through the shared repairs, then write the tags. A file Apply would skip says why before any
confirmation. The batch's repair phase is a job with Pause, Continue and Cancel.
"""

from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.ui.main_window import MainWindow

_FRAME = bytes.fromhex("fffb9000") + bytes(413)
_PARTIAL = 150


def _damage(service: AutomationService, path: Path, code: str) -> bytes:
    """Cut the file's last frame short (``truncated_final_frame``) or only record another fail
    finding, keeping its research and approval bound to it."""

    if code == "truncated_final_frame":
        tagged = path.read_bytes()
        size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
        tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
        prior = path.stat()
        path.write_bytes(tagged[:tag_end] + _FRAME * 400 + _FRAME[:_PARTIAL])
        current = path.stat()
        with service.session_factory.begin() as session:
            repository = InventoryRepository(session)
            record = repository.get_by_path(path)
            assert record is not None
            repository.project_artwork_source_identity(
                path=path,
                size_bytes=current.st_size,
                modified_time_ns=current.st_mtime_ns,
                status="ok",
            )
            IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
                inventory_record_id=record.id,
                previous_size_bytes=prior.st_size,
                previous_modified_time_ns=prior.st_mtime_ns,
                size_bytes=current.st_size,
                modified_time_ns=current.st_mtime_ns,
            )
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary="Fail · 1 audit finding(s)",
            findings_document=json.dumps(
                [{"code": code, "severity": "fail", "summary": "Synthetic damage."}]
            ),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 11, 27, tzinfo=UTC),
        )
    return path.read_bytes()


def _sandbox(tmp_path: Path, name: str, code: str) -> tuple[UatSeedResult, bytes]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        original = _damage(service, seeded.source_path, code)
    return seeded, original


def _window(qtbot: object, seeded: UatSeedResult) -> MainWindow:
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(
        session_factory, user_settings=UserSettings(backup_directory=str(seeded.backup_directory))
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _idle(qtbot: object, window: MainWindow) -> None:
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=20_000,
    )


def test_the_single_apply_confirms_the_repair_then_trims_and_tags(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, _original = _sandbox(tmp_path, "ui-trim", "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)

    # One confirmation names the repair as its own row before the tag changes.
    (confirmation,) = [text for text in confirmations if "Repair first" in text]
    assert f"Repair: trim 1 truncated final frame ({_PARTIAL} bytes)" in confirmation
    assert confirmation.index("Repair first") < confirmation.index("Synthetic Verified Title")
    assert "Repair the file first" in confirmation
    targets = list(seeded.media_directory.rglob("*.mp3"))
    (target,) = targets
    assert locate_truncated_final_frame(target.read_bytes()) is None
    assert inspect_media(target).metadata.title == "Synthetic Verified Title"
    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None and "repaired the damaged file first" in status.text()


def test_the_single_apply_skips_damage_no_repair_fixes_before_any_confirmation(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, original = _sandbox(tmp_path, "ui-unrepairable", "mpeg_header_missing")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        MainWindow,
        "_show_operation_warning",
        lambda _self, title, message: warnings.append((title, message)),
    )
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    confirmations.clear()
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None
    apply_button.click()
    _idle(qtbot, window)
    status = window.findChild(QLabel, "reviewActionStatus")
    assert status is not None
    assert status.text() == "Apply skipped: the file is damaged · nothing changed"
    assert "No repair in BeatNeat fixes this" in status.toolTip()
    assert warnings and warnings[0][0] == "Damaged file left as it is"
    assert confirmations == []
    assert seeded.source_path.read_bytes() == original


def test_bulk_apply_repairs_the_damaged_member_in_the_same_job(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ui-bulk")
    second = seeded.source_path.with_name("Second source.mp3")
    copyfile(seeded.source_path, second)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="musicbrainz",
                        provider_recording_id="12345678-1234-4234-9234-123456789003",
                        provider_release_id=None,
                        title="Second Title",
                        artist="Synthetic Artist",
                        album="Synthetic Repairs",
                        release_group_id=None,
                        release_date=None,
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.95,
                        rank=1,
                        query_summary="Synthetic candidate.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(second, candidate.id)
        _damage(service, second, "truncated_final_frame")
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = _window(qtbot, seeded)
    controller = window.review_apply_controller
    # The repair phase is its own job with Pause, Continue and Cancel (0.8.61): Pause holds
    # at the next file boundary; Cancel writes no tags and keeps the finished repairs.
    assert controller.repair_job in controller.jobs()
    assert controller.repair_job.controls.pause and controller.repair_job.controls.stop
    controls = controller.repair_job.controls
    assert "next file boundary" in controls.pause_tooltip()
    assert "stay repaired, each with its Undo" in controls.stop_tooltip()
    assert "Stop" not in controls.stop_tooltip()
    controller.start_bulk_apply((seeded.source_path, second), scope="selected")
    _idle(qtbot, window)

    (confirmation,) = [text for text in confirmations if "Repair first" in text]
    assert "Second source.mp3" in confirmation
    assert "First, 1 repair of the damaged file" in confirmation
    written = {
        inspect_media(path).metadata.title: path for path in seeded.media_directory.rglob("*.mp3")
    }
    assert set(written) == {"Synthetic Verified Title", "Second Title"}
    assert locate_truncated_final_frame(written["Second Title"].read_bytes()) is None
    assert controller.repair_job.active() is False
    assert [repair.kind for repair in controller._last_apply_repairs] == ["final_frames"]
