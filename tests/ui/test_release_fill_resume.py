"""Continue follows the stopped Fill after closing, even with a different selection."""

import os
import socket
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from tests.ui.progress_wait import wait_for_progress
from tests.ui.test_release_fill_dialog import _dialog
from tests.ui.test_release_fill_dialog import finished as finished
from tests.unit.automation.test_release_fill_batches import preview

from beatneat.automation import release_fill
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.ui.tool_server_service import ToolServerService


def _wait_for_fill(qtbot, dialog):
    wait_for_progress(
        qtbot,
        lambda: dialog._run.get("status") == "completed",
        lambda: dialog._run.get("progress", {}).get("done"),
    )


@pytest.mark.parametrize("writing", [False, True])
def test_reopening_finds_only_the_stopped_fill(qtbot, finished, monkeypatch, writing):
    service, tracks, _, _ = finished
    dialog = _dialog(qtbot, service, tracks[:3], lambda *_: True)
    reached, release = Event(), Event()
    step = "write_song" if writing else "plan_chunk"
    original = getattr(release_fill, step)
    calls = []

    def wait(*args, **kwargs):
        data = original(*args, **kwargs)
        calls.append(data)
        if len(calls) == 1:
            reached.set()
            assert release.wait(20)
        return data

    monkeypatch.setattr(release_fill, step, wait)
    dialog.preview.click()
    try:
        if writing:
            qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
            dialog.write.click()
        qtbot.waitUntil(lambda: dialog.stop.isEnabled() and reached.is_set(), timeout=15000)
        run_id = dialog._run["run_id"]
        dialog.stop.click()
        qtbot.waitUntil(lambda: dialog._run.get("control") == "pause", timeout=15000)
    finally:
        release.set()
    qtbot.waitUntil(dialog.resume.isEnabled, timeout=15000)
    dialog.close()
    reopened = _dialog(qtbot, service, tracks[4:], pytest.fail)
    qtbot.waitUntil(reopened.resume.isEnabled, timeout=5000)
    assert reopened._run["run_id"] == run_id and reopened._applying is writing
    reopened.resume.click()
    _wait_for_fill(qtbot, reopened)
    assert reopened._run["run_id"] == run_id
    if writing:
        assert reopened._report["written"] == 3 and len(calls) == 3
    else:
        assert reopened._retrying == 3 and reopened._report["write_count"] == 3 and len(calls) == 2
    qtbot.waitUntil(lambda: not reopened._runner.busy, timeout=10000)


def _interrupt(service, monkeypatch, operation, values, recovered):
    # Interrupt between storing the submitted arguments and returning the first result.
    with monkeypatch.context() as patch:
        patch.setattr(service.operation_runs, "submit", lambda op, args, **kw: args)
        arguments = service.submit_operation_run(operation, values)
    run_id = uuid4().hex
    with service.engine.begin() as connection:
        OperationRunRepository(connection).insert(
            run_id=run_id,
            operation=operation,
            lane="research" if operation == release_fill.PREVIEW else "write",
            status="running",
            transport="http",
            arguments=arguments,
            items=(),
            owner=f"{socket.gethostname()}:{os.getpid()}:earlier-program",
            owner_process_id=os.getpid(),
        )
    if recovered:
        assert service.operation_runs.recover_interrupted() == [run_id]
    document = service.get_operation_run(run_id)
    assert document["status"] == "interrupted" and document["result"] is None
    return run_id


@pytest.mark.parametrize("writing", [False, True])
@pytest.mark.parametrize("recovered", [False, True])
def test_interrupted_fill_without_result_continues_once_and_skips_tag_edits(
    qtbot, finished, monkeypatch, writing, recovered
):
    service, tracks, flags, _ = finished
    flags["tag_editor_enabled"] = True
    if writing:
        plan = preview(service, tracks=tracks[:3])
        operation = TAG_BATCH_APPLY
        arguments = {"confirmation_id": plan["confirmation_id"]}
    else:
        operation = release_fill.PREVIEW
        arguments = {"tracks": tracks[:3]}
    run_id = _interrupt(service, monkeypatch, operation, arguments, recovered)

    # A newer interrupted edit shares the write operation but has no place in Fill.
    edit = service.invoke(
        TAG_BATCH_PREVIEW,
        {"tracks": tracks[3:], "actions": [{"action": "case", "field": "title", "mode": "upper"}]},
    )["result"]
    editor_id = _interrupt(
        service,
        monkeypatch,
        TAG_BATCH_APPLY,
        {"confirmation_id": edit["confirmation_id"]},
        recovered,
    )
    # Only BeatNeat itself marks a run as a Fill.
    with pytest.raises(ValueError, match="_release_fill"):
        service.submit_operation_run(
            TAG_BATCH_APPLY, {"confirmation_id": edit["confirmation_id"], "_release_fill": True}
        )

    # The server reconciles the stops at startup. The local desktop can discover
    # them earlier, while the stored status is still running.
    server = Mock(
        list=service.list_operation_runs, get=service.get_operation_run, call=service.invoke
    )
    writer = ToolServerService(service, server) if recovered else service

    def reopen():
        dialog = _dialog(qtbot, writer, tracks[4:], pytest.fail)
        qtbot.waitUntil(lambda: dialog._service is not None and not dialog._runner.busy)
        return dialog

    dialog = reopen()
    assert dialog.resume.isEnabled() and dialog._run["run_id"] == run_id
    assert dialog._applying is writing and "Continue" in dialog.status.text()
    if not writing:
        assert "3 songs" in dialog.status.text()
    dialog.resume.click()
    _wait_for_fill(qtbot, dialog)
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    assert dialog._run["progress"]["resumed_from"] == run_id
    assert dialog._report["written" if writing else "write_count"] == 3
    dialog.close()
    assert not reopen().resume.isEnabled()
    assert service.operation_runs.successor(editor_id) is None


def test_interruption_while_following_a_run_respects_the_continue_control(qtbot, finished):
    service, tracks, _, _ = finished
    dialog = _dialog(qtbot, service, tracks, pytest.fail)
    run = {"status": "interrupted", "controls": {"resume": True}}
    dialog._result("operations.runs.get", (service, run))
    assert dialog.resume.isEnabled() and "Continue" in dialog.status.text()
    dialog._result("operations.runs.get", (service, {**run, "controls": {"resume": False}}))
    assert not dialog.resume.isEnabled()


def _kill_after_six(app, confirmation, grouped, saved):
    """End only this synthetic child, after commit but before the next progress save."""
    from tests.unit.automation.test_release_fill_batches import saved_releases

    from beatneat.automation.runs import _RunState
    from beatneat.automation.service import AutomationService
    from beatneat.db.bulk_write_runs import BulkWriteRuns
    from beatneat.platform_paths import AppPaths

    service = AutomationService.open(AppPaths.from_base(app))
    service.update_settings({"fill_missing_disc_titles": True, "fill_missing_sort_names": True})
    report = _RunState.position_progress
    record = BulkWriteRuns.record

    def checkpoint(state, done, *args, **kwargs):
        if done <= 4:
            report(state, done, *args, **kwargs)
            if done == 4:
                service.operation_runs._flush(state, required=True)

    def exit_at_commit(store, **row):
        sixth = row["position"] == 5
        if grouped or not sixth:
            record(store, **row)
        if sixth:
            os._exit(76)

    with pytest.MonkeyPatch.context() as patch:
        saved_releases(patch, saved)
        patch.setattr(_RunState, "position_progress", checkpoint)
        patch.setattr(BulkWriteRuns, "record", exit_at_commit)
        result = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": confirmation})
        raise AssertionError(result.get("status"))


@pytest.mark.parametrize("finished", [14], indirect=True)
@pytest.mark.parametrize("grouped", [False, True])
def test_interrupted_fill_counts_commits_before_the_next_progress_save(
    qtbot, finished, tmp_path, grouped, monkeypatch
):
    import multiprocessing
    from pathlib import Path

    from beatneat.automation import tag_editor_batches

    service, tracks, _, saved = finished
    if not grouped:
        # Commit before even a first page is saved. Also exercise small, completed pages.
        monkeypatch.setattr(tag_editor_batches, "CHUNK_TRACKS", 256)
    plan = preview(service, tracks=tracks[:-1])
    assert plan["write_count"] == 14
    songs = [Path(row["path"]) for row in tracks[:-1]]
    original = [p.read_bytes() for p in songs]
    child = multiprocessing.get_context("spawn").Process(
        target=_kill_after_six, args=(tmp_path / "app", plan["confirmation_id"], grouped, saved)
    )
    child.start()
    try:
        child.join(90)
        assert child.exitcode == 76
    finally:
        if child.is_alive():
            child.terminate()
            child.join(15)
    assert sum(p.read_bytes() != before for p, before in zip(songs, original, strict=True)) == 6
    (run_id,) = service.operation_runs.recover_interrupted()
    with service.engine.connect() as connection:
        assert OperationRunRepository(connection).get(run_id).progress["done"] == 4
    listing = service.list_operation_runs(operation=TAG_BATCH_APPLY, status="interrupted")
    assert listing["runs"][0]["progress"]["done"] == 6
    assert "arguments" not in listing["runs"][0]
    dialog = _dialog(qtbot, service, [], pytest.fail)
    qtbot.waitUntil(dialog.resume.isEnabled, timeout=10000)
    assert dialog._run["run_id"] == run_id
    assert "6 of 14" in dialog.status.text()
    progress = dialog._run["progress"]
    assert progress["done"] == progress["position"]["done"] == 6
    assert progress["total"] == 14 and progress["percent"] == 42.9
    dialog.resume.click()
    _wait_for_fill(qtbot, dialog)
    assert dialog._run["result"]["written"] == 14
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=10000)
