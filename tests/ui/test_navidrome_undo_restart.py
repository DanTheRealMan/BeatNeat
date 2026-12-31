"""A restart preserves the exact Undo of a Review write and its later rename."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_navidrome_moves import _WAIT_MS
from tests.ui.test_navidrome_moves import _with_navidrome as _desktop_server
from tests.ui.test_v08x_activity_workspace import _open_activity
from tests.ui.test_v08xo_plex_after_writes import _accept, _window
from tests.unit.automation.test_move_after_tags import _music, _with_navidrome
from tests.unit.automation.test_v0861_repair_on_apply import _apply, _second_track, _seeded
from tests.unit.automation.test_v0865_saved_cover_server_writes import _approve_with_cover

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import _load_restart_safe_undo


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("saved_cover", [False, True], ids=["tags", "with-cover"])
def test_activity_offers_the_same_undo_before_and_after_returning_the_files(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bulk: bool, saved_cover: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome-restart")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        if saved_cover:
            _approve_with_cover(service, seeded)
        else:
            service.approve(seeded.source_path, seeded.candidate_id)
        paths = {seeded.source_path: seeded.candidate_id}
        if bulk:
            second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
            paths[second] = candidate
        before = {path: path.read_bytes() for path in paths}
        original = _with_navidrome(service, _music(service))
        if bulk:
            selections = [
                {"path": str(path), "candidate_id": candidate} for path, candidate in paths.items()
            ]
            preview = service.preview_bulk_review_apply(selections)
            applied = service.execute_bulk_review_apply(
                selections, confirmation_id=preview["confirmation_id"]
            )
        else:
            applied = _apply(service, seeded.source_path, seeded.candidate_id)
        assert applied["saved_covers"]["embedded_count"] == int(saved_cover)
        moved = {
            Path(change["source"]): Path(change["target"])
            for change in applied["navidrome_moves"]["moves"]
        }
        changed = {path: target.read_bytes() for path, target in moved.items()}
        assert changed.keys() == paths.keys()

    server = _desktop_server(monkeypatch, original.music)
    server.songs, server.scans, server.now = original.songs, original.scans, original.now
    _accept(monkeypatch)
    rename = AutomationService.undo_filename_rename
    returned: list[str] = []

    def disconnect(self: AutomationService, operation: str, **kwargs: Any) -> object:
        verified = rename(self, operation, **kwargs)
        returned.append(operation)
        server.away = True
        return verified

    monkeypatch.setattr(AutomationService, "undo_filename_rename", disconnect)
    for attempt in (1, 2):
        factory = create_session_factory(create_database(seeded.app_paths.database_path))
        restored = _load_restart_safe_undo(factory)
        receipt = restored.bulk_receipt if bulk else restored.file_receipt
        assert receipt is not None and receipt.operation_id == applied["operation_id"]
        window = _window(qtbot, seeded, factory)
        try:
            _open_activity(window)
            workspace = window.activity_workspace
            entry = next(e for e in workspace.entries if applied["operation_id"] in e.operation_ids)
            button = workspace.row(entry.key).action_button
            assert button is not None and button.objectName() == "activityUndoButton"
            with qtbot.capture_exceptions():
                button.click()
                qtbot.waitUntil(
                    lambda w=window: not w.review_apply_controller._last_change.busy,
                    timeout=_WAIT_MS,
                )
                qtbot.waitUntil(
                    lambda w=window: w.review_apply_controller.mutation_job.thread is None,
                    timeout=_WAIT_MS,
                )
            if attempt == 1:
                assert "Undo the rest when Navidrome answers" in (
                    window.review_page.review_action_status.text()
                )
                assert {path: path.read_bytes() for path in paths} == changed
                server.away = False
            else:
                assert {path: path.read_bytes() for path in paths} == before
                assert window._last_artwork_receipt is None
            assert len(returned) == 1
            assert not any(target.exists() for target in moved.values())
        finally:
            window.close()
    server.request_scan()
    assert all(server.plays(path) == 5 for path in paths)


@pytest.mark.parametrize("problem", ["occupied", "changed", "backup"])
def test_restart_requires_both_verified_transactions(tmp_path: Path, problem: str) -> None:
    seeded, service = _seeded(tmp_path, "navidrome-stale")
    with closing(service):
        _with_navidrome(service, _music(service))
        applied = _apply(service, seeded.source_path, seeded.candidate_id)
        moved = Path(applied["current_path"])
        if problem == "occupied":
            seeded.source_path.parent.mkdir(parents=True, exist_ok=True)
            seeded.source_path.write_bytes(b"Another song")
        elif problem == "changed":
            moved.write_bytes(b"Changed after the move")
        else:
            Path(applied["backup_path"]).write_bytes(b"Changed backup")
        kept = moved.read_bytes()
        assert _load_restart_safe_undo(service.session_factory).file_receipt is None
        assert moved.read_bytes() == kept
        if problem == "occupied":
            assert seeded.source_path.read_bytes() == b"Another song"
