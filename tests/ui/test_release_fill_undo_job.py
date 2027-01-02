"""History follows the writer's tracked Undo with Cancel between transactions."""

from dataclasses import replace
from functools import partial
from unittest.mock import Mock

from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished

from beatneat.ui import activity_wiring as activity


def test_fill_undo_warns_about_later_approvals_only_for_fill(finished):
    service, tracks, _, _ = finished
    apply(service, preview(service, tracks=tracks[:2]))
    feed = activity.read_activity(service.session_factory, activity_filter="tools")
    (entry,) = [row for row in feed.entries if row.undo_operation == "library.tags.undo"]
    assert "Fill missing disc titles, sort names, artist lists and conductors" in entry.detail
    summary = activity.tool_undo_spec(entry).summary
    assert "approvals" in summary and "after Fill" in summary
    regular = replace(entry, description=replace(entry.description, release_fill=False))
    assert "approvals" not in activity.tool_undo_spec(regular).summary


def test_server_undo_reports_progress_can_stop_and_restores_job_controls(monkeypatch):
    controller = Mock(_closed=False)
    controller._undo_writer_blocker.return_value = None
    controller._undo_runner.busy = False
    controller._begin_undo = partial(activity.ActivityController._begin_undo, controller)
    window = controller._window
    window.shell.undo_blocked_reason.return_value = ""
    lease = window.writer_lease_controller
    lease.server_click.return_value = False
    server = lease.connect_tool_server.return_value
    window._create_ui_automation_service.side_effect = AssertionError("never use a local writer")
    monkeypatch.setattr(activity, "confirm_write", lambda *a, **k: True)
    monkeypatch.setattr(activity, "entry_words", lambda e: ("Fill", ""))
    monkeypatch.setattr(activity, "_undo_question", lambda *a: None)
    entry = Mock(
        change=None, undo_operation="library.tags.undo", undo_operation_id="d" * 32, count=2400
    )
    controller._undo_runner.start.side_effect = lambda phase, work: work(controller.progress)
    activity.ActivityController.undo(controller, entry)
    server.call.assert_not_called()
    server.run_operation.assert_called_once()
    assert server.run_operation.call_args.args == (entry.undo_operation, {"operation_id": "d" * 32})
    hooks = server.run_operation.call_args.kwargs
    assert hooks["control"]() is None
    assert controller.undo_job.controls.stop and not controller.undo_job.controls.pause
    hooks["progress"](23, 2400, "Restoring")
    controller.progress.assert_called_once_with(23, 2400, "Restoring")
    activity.ActivityController._picture_progress(
        controller, entry.undo_operation, 23, 2400, "Restoring"
    )
    controller.undo_job.advance.assert_called_once_with(23, 2400)
    controller.undo_job.cancellation.request_cancel()
    assert hooks["control"]() == "cancel"
    activity.ActivityController._on_tool_undone(
        controller, entry.undo_operation, {"cancelled": True, "restored_count": 23}
    )
    controller._finish_picture_job.assert_called_once()
    window.shell.announce.assert_not_called()
