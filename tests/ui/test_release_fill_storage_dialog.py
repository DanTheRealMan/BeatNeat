"""A storage refusal names the next action without showing raw run dictionaries."""

import pytest
from tests.ui.test_release_fill_dialog import _dialog
from tests.ui.test_release_fill_dialog import finished as finished


@pytest.mark.parametrize("writing", [False, True])
def test_fill_without_a_receipt_does_not_send_people_to_empty_activity(qtbot, finished, writing):
    service, tracks, _, _ = finished
    dialog = _dialog(qtbot, service, tracks, pytest.fail)
    dialog._applying = writing
    dialog._result("operations.runs.get", (service, {"status": "failed", "error": None}))
    assert "Activity" not in dialog.status.text()
    assert "Preview" in dialog.status.text() and dialog.preview.isEnabled()
    assert not dialog.resume.isEnabled() and not dialog.write.isEnabled()


@pytest.mark.parametrize("status", ["refused", "paused"])
def test_fill_reports_a_readable_reason_and_keeps_the_right_action(qtbot, finished, status):
    service, tracks, _, _ = finished
    dialog = _dialog(qtbot, service, tracks, lambda *_: True)
    dialog._applying = True
    dialog._result(
        "operations.runs.get",
        (
            service,
            dict(
                status=status,
                run_id="1",
                error={"code": "test", "message": "The recovery drive is full."},
                result={
                    "paused": True,
                    "written": 2,
                    "left_out_count": 1,
                    "message": "Check the recovery folder and choose Continue.",
                },
                progress={"done": 3, "total": 4},
            ),
        ),
    )
    assert "recovery" in dialog.status.text().lower()
    assert "{" not in dialog.status.text()
    if status == "paused":
        assert "2" in dialog.summary.text() and dialog.resume.isEnabled()


def test_retry_uses_the_full_report_even_if_selection_has_changed(qtbot, finished, monkeypatch):
    from beatneat.automation import tag_editor_batches as batches

    service, tracks, _, _ = finished
    dialog = _dialog(qtbot, service, tracks, lambda *_: True)
    dialog._applying = True
    skipped = tracks[1:4]
    report_id = batches.TagEditorBatches(service)._fill_report(
        [{**row, "reason": "busy"} for row in skipped]
    )
    dialog._show_report(
        {"written": 1, "left_out_count": 3, "left_out": skipped[:1], "report_id": report_id}
    )
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    seen = []
    monkeypatch.setattr(dialog, "_call", lambda op, request: seen.append(request()))
    dialog.retry.click()
    assert seen == [{"tracks": skipped}]


def test_limit_setting_and_new_preview_for_the_rest_use_the_saved_scope(
    qtbot, finished, monkeypatch
):
    from tests.unit.automation.test_release_fill_batches import apply, preview

    service, tracks, flags, _ = finished
    flags.update(recovery_max_file_count=2)
    dialog = _dialog(qtbot, service, tracks, lambda *_: True)
    plan = preview(service, tracks=tracks)
    dialog._result("operations.runs.get", (service, {"status": "completed", "result": plan}))
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert "3 songs" in dialog.limit_note.text()
    with qtbot.waitSignal(dialog.limit_requested) as signal:
        dialog.limits.click()
    assert signal.args == ["recovery_max_file_count"]
    dialog._clear()
    dialog._applying = True
    service.operation_runs.background = False
    dialog._result(
        "operations.runs.get", (service, {"status": "completed", "result": apply(service, plan)})
    )
    seen = []
    monkeypatch.setattr(dialog, "_call", lambda op, request: seen.append(request()))
    dialog.rest.click()
    assert seen == [{"tracks": tracks[2:]}]
