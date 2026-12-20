"""A stopped or continued Review Bulk Apply protects only the originals it has to keep."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.unit.automation.test_v0796b_cleared_fields import _dated_copy

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import MetadataMutationReceipt, receipt_from_event
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui import review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, move: bool
) -> tuple[MainWindow, tuple[Path, ...]]:
    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-stopped")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "backup_strategy": "database_history",
                "path_update_mode": "standardized" if move else "keep_current",
                "playlist_files_follow_changes": True,
            }
        )
        names = ("First", "Second") if move else ("First", "Second", "Third")
        paths = tuple(_dated_copy(service, seeded, name) for name in names)
        for index, path in enumerate(paths):
            approval = service.approve_values(
                path,
                title=f"Tone {index}",
                evidence_note="Invented tones. The first recording has no date or genre.",
                clear=["date", "genre"] if index == 0 else [],
                lock_filename=not move,
            )
            if index == 0:
                assert approval["cleared_fields"] == ["date", "genre"]
    window = MainWindow(create_session_factory(create_database(seeded.app_paths.database_path)))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(int(Workspace.REVIEW))
    assert window._user_settings.backup_strategy == "database_history"
    monkeypatch.setattr(review_apply_controller, "confirm_write", lambda *_a, **_kw: True)
    return window, paths


def _observe_writes(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, *, fail_at: Path | None = None
) -> list[MetadataMutationReceipt]:
    """Read each verified receipt before projection or any temporary backup release."""
    events = FileTransactionEventStore(window._session_factory)
    written: list[MetadataMutationReceipt] = []
    project = FileProjectionService.project

    def observe_projection(service: FileProjectionService, operation_id: str) -> None:
        receipt = receipt_from_event(events.load_transaction(operation_id)[-1])
        written.append(receipt)
        if receipt.source_path == fail_at:
            raise RuntimeError("Synthetic projection failure after the file was written.")
        project(service, operation_id)

    monkeypatch.setattr(FileProjectionService, "project", observe_projection)
    return written


def _check_projected_backups(
    cleared: MetadataMutationReceipt, ordinary: MetadataMutationReceipt, original: bytes
) -> None:
    assert not ordinary.manifest.managed_values.cleared
    assert not ordinary.backup_path.exists()
    assert cleared.manifest.managed_values.cleared == ("date", "genre")
    after = inspect_media(cleared.target_path).to_record()
    assert not after.get("date") and not after.get("genre")
    assert cleared.backup_path.read_bytes() == original


def test_stopped_apply_releases_only_the_projected_member_without_a_clear(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, paths = _window(qtbot, tmp_path, monkeypatch, move=False)
    originals = {path: path.read_bytes() for path in paths}
    written = _observe_writes(window, monkeypatch, fail_at=paths[-1])
    events = FileTransactionEventStore(window._session_factory)
    controller = window.review_apply_controller
    controller.start_bulk_apply(paths, scope="selected")
    qtbot.waitUntil(lambda: not controller.busy(), timeout=30_000)
    status = window.review_page.review_action_status
    assert tuple(r.source_path for r in written) == paths, status.toolTip()
    assert [events.load_transaction(r.operation_id)[-1].event_type for r in written] == [
        "COMMITTED",
        "COMMITTED",
        "FILESYSTEM_COMMITTED",
    ]
    cleared, ordinary, unprojected = written
    assert not unprojected.manifest.managed_values.cleared
    assert unprojected.backup_path.read_bytes() == originals[unprojected.source_path]
    _check_projected_backups(cleared, ordinary, originals[cleared.source_path])


def test_continue_after_playlist_search_pause_keeps_the_clear_backup(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, paths = _window(qtbot, tmp_path, monkeypatch, move=True)
    originals = {path: path.read_bytes() for path in paths}
    written = _observe_writes(window, monkeypatch)
    # Hold the worker at the playlist search so the real Pause button can request a pause
    # before the tiny library has been checked. Continue reuses the real preflight request.
    searching, proceed = Event(), Event()
    bind = review_apply_controller.bind_bulk_playlist_updates

    def wait_for_pause(*args: Any, **kwargs: Any) -> Any:
        searching.set()
        if not proceed.wait(timeout=25):
            raise RuntimeError("Timed out waiting for Pause.")
        return bind(*args, **kwargs)

    monkeypatch.setattr(review_apply_controller, "bind_bulk_playlist_updates", wait_for_pause)
    controller = window.review_apply_controller
    line = window.review_page.review_progress
    controller.start_bulk_apply(paths, scope="selected")
    try:
        qtbot.waitUntil(
            lambda: searching.is_set() and not line.pause_button.isHidden(), timeout=25_000
        )
        line.pause_button.click()
    finally:
        proceed.set()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=30_000)
    assert line.is_paused
    assert not written
    assert all(path.read_bytes() == original for path, original in originals.items())

    line.continue_button.click()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=30_000)
    status = window.review_page.review_action_status
    assert tuple(r.source_path for r in written) == paths, status.toolTip()
    events = FileTransactionEventStore(window._session_factory)
    assert all(
        events.load_transaction(r.operation_id)[-1].event_type == "COMMITTED" for r in written
    )
    cleared, ordinary = written
    assert cleared.source_path != cleared.target_path
    _check_projected_backups(cleared, ordinary, originals[cleared.source_path])
