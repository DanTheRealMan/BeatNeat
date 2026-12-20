"""Queued results belong to one worker, even after it or its thread has gone."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from tests.ui.test_v0861_compare_continue_ui import _window

from beatneat.ui.background_workers import FilePreflightWorker
from beatneat.ui.service_task import TaskRunner


@pytest.mark.parametrize("preview", ["rename", "delete"])
@pytest.mark.parametrize("failed", [False, True])
def test_a_deleted_preview_cannot_answer_for_its_replacement(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preview: str, failed: bool
) -> None:
    window = _window(qtbot, tmp_path)
    rename = window.filename_rename_controller
    removal = window.library_delete_controller
    reported = threading.Event()
    presented: list[object] = []

    def report(worker: FilePreflightWorker) -> None:
        if failed:
            worker.failed.emit("Abandoned preview")
        else:
            worker.finished.emit("Abandoned preview")
        worker.deleteLater()
        QCoreApplication.sendPostedEvents(worker, QEvent.Type.DeferredDelete)
        reported.set()

    monkeypatch.setattr(FilePreflightWorker, "run", report)
    monkeypatch.setattr(rename, "_present_filename_preview", presented.append)
    monkeypatch.setattr(rename, "sender", lambda: None)
    monkeypatch.setattr(removal, "sender", lambda: None)
    if preview == "rename":
        rename._rename((tmp_path / "Song.mp3",), "Library")
        job = rename.preflight_job
    else:
        removal._run_library_delete_worker("preview", lambda: None)
        job = removal.job
    worker = job.worker
    assert worker is not None and reported.wait(10)
    assert not shiboken6.isValid(worker)
    job.abandon_before_confirmation = lambda: True
    assert job.leave_unconfirmed_preview()
    job.begin(None)  # resets the abandoned flag, before the old events are delivered
    replacement = FilePreflightWorker(lambda: None)
    job.worker = replacement
    reservation = rename._preview_reservation
    try:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
        assert job.worker is replacement and job.state == "running"
        assert not presented
        assert rename._preview_reservation is reservation
        assert removal._library_delete_result is None
        assert removal._library_delete_error is None
    finally:
        job.release()


def test_an_already_queued_thread_exit_cannot_release_a_new_call(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = QObject()
    runner = TaskRunner(owner)
    results: list[object] = []
    runner.succeeded.connect(lambda _phase, result: results.append(result))
    assert runner.start("old", lambda _progress: "old")
    old = runner._thread
    assert old is not None
    old.quit()
    assert old.wait(10_000)
    runner.leave_read()
    old.deleteLater()
    QCoreApplication.sendPostedEvents(old, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(old)
    monkeypatch.setattr(runner, "sender", lambda: None)
    assert runner.start("new", lambda _progress: "new")
    qtbot.waitUntil(lambda: not runner.busy, timeout=10_000)
    assert results == ["new"]


def test_duplicate_comparisons_release_their_own_slot_without_a_sender(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    controller = window.duplicates_controller
    qtbot.waitUntil(lambda: not controller.busy(), timeout=10_000)
    monkeypatch.setattr(controller, "sender", lambda: None)
    results: list[object] = []
    assert controller._run("detail", lambda: "detail", results.append, results.append)
    slot = controller._slots["detail"]
    thread = slot.thread
    assert thread is not None
    thread.quit()
    assert thread.wait(10_000)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
    assert results == ["detail"]
    assert slot.thread is None and slot.job is None
