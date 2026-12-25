"""The window tells where an original still is after another program saved over a restored file."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from beatneat.application.duplicate_recycle import DuplicateRecycleReceipt
from beatneat.ui import look_alikes_controller, tool_adapters_folder_art
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.library_delete_controller import LibraryDeleteController

_NOTICE = 'Another program changed "song.mp3". The original is still at "copy.mp3".'


def test_a_restored_batch_shows_each_notice() -> None:
    controller = MagicMock()
    rows = [
        {"operation_id": "1", "path": "song.mp3", "notice": _NOTICE},
        {"operation_id": "2", "path": "other.mp3"},
    ]
    LibraryDeleteController._finish_restore(
        controller, "restore", {"restored": rows, "failed": []}, None
    )
    (shown,) = controller._window._show_operation_warning.call_args_list
    assert shown.args[1] == _NOTICE


def test_a_move_that_broke_off_does_not_say_that_no_file_changed() -> None:
    for phase, unchanged in (("preview", True), ("execute", False)):
        controller = MagicMock(_using_server=False, _library_delete_phase=phase)
        controller._library_delete_result = None
        controller._library_delete_error = "The disk is full."
        controller.job.preview_abandoned = controller.job.cancel_requested = False
        controller._hold_continuing.return_value = False
        LibraryDeleteController._on_library_delete_thread_finished(controller)
        (said,) = controller._window.status_label.setText.call_args.args
        assert ("files unchanged" in said) is unchanged, said
    for phase, unchanged in (("restore_preview", True), ("restore", False)):
        controller = MagicMock(_using_server=False)
        LibraryDeleteController._finish_restore(controller, phase, None, "The disk is full.")
        (said,) = controller._end_restore.call_args.args
        assert ("files unchanged" in said) is unchanged, said


def test_undo_of_one_removed_copy_shows_the_notice(monkeypatch) -> None:
    monkeypatch.setattr(look_alikes_controller, "job_seconds", lambda _thread: 1.0)
    controller = MagicMock()
    controller._finish_duplicate_recycle_thread.return_value = (
        False,
        "undo",
        "1",
        Path("song.mp3"),
    )
    receipt = DuplicateRecycleReceipt(
        Path("song.mp3"), 1, 0, "managed_recovery", Path("copy.mp3"), notice=_NOTICE
    )
    look_alikes_controller.LookAlikesController._on_duplicate_recycle_finished(controller, receipt)
    assert _NOTICE in controller.set_duplicate_operation_status.call_args.args[0]
    assert _NOTICE in controller._record_duplicate_operation_event.call_args.kwargs["message"]
    assert controller._window.shell.announce.call_args.args[1] == _NOTICE


def test_restored_folder_pictures_show_the_notice() -> None:
    service = MagicMock()
    service.restore_folder_art.return_value = {
        "restored_count": 1,
        "blocked_count": 0,
        "recycle_bin_note": None,
        "restores": [{"notices": [_NOTICE]}],
    }
    outcome = tool_adapters_folder_art.FolderArtworkTool().undo(
        service, f"{tool_adapters_folder_art.QUARANTINE}:1"
    )
    assert _NOTICE in outcome.message


def test_a_restore_from_the_backup_comparison_shows_the_notice() -> None:
    service = MagicMock()
    service.execute_recovery_restore.return_value = {
        "restored": [{"path": "song.mp3", "notice": _NOTICE}, {"path": "other.mp3"}],
        "restored_count": 2,
        "failed": [],
    }
    preview = MagicMock(context={"confirmation_id": "1", "operation_ids": ["1", "2"]})
    outcome = BackupCompareTool.apply(MagicMock(), service, preview, MagicMock())
    assert outcome.problems == (_NOTICE,) and len(outcome.lines) == 2
