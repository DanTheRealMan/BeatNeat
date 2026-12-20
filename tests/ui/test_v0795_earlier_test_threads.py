"""A Qt test that failed while its job ran cannot abort the rest of the shard (0.7.95).

On the v0.7.94 CI run a dialog test's wait ran out while its worker thread was still inside a
write; the dialog refused pytest-qt's close (it was busy) and the next test's set-up deleted it,
destroying a running ``QThread``: "Fatal Python error: Aborted", and the qt-3 shard lost every
result and its coverage. ``tests/ui/conftest.py`` now releases the running threads of every
earlier test's top-level widget (``ui.thread_lifetime``: waited for, else detached) before it
deletes them. Before the fix the second test here aborted the pytest process.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QDialog
from tests.ui import conftest as ui_conftest

from beatneat.ui import thread_lifetime


class _BlockingWorker(QObject):
    finished = Signal()

    def __init__(self, release: threading.Event, done: threading.Event) -> None:
        super().__init__()
        self._release = release
        self._done = done

    @Slot()
    def run(self) -> None:
        self._release.wait(timeout=30)
        self._done.set()
        self.finished.emit()


class _BusyDialog(QDialog):
    """A dialog whose job runs on its own thread, as the application's dialogs do."""

    def __init__(self, release: threading.Event, done: threading.Event) -> None:
        super().__init__()
        self._thread = QThread(self)
        self._task = _BlockingWorker(release, done)
        self._task.moveToThread(self._thread)
        self._task.finished.connect(self._thread.quit)
        thread_lifetime.start_worker(self._thread, self._task)


def _end_of_an_earlier_test(dialog: QDialog) -> None:
    """pytest-qt's deferred delete, then the next test's set-up (the autouse fixture)."""

    dialog.deleteLater()
    ui_conftest._release_running_threads_of_earlier_widgets()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_an_earlier_dialogs_running_thread_is_waited_for_before_the_deletion(qtbot: Any) -> None:
    release, done = threading.Event(), threading.Event()
    dialog = _BusyDialog(release, done)
    assert dialog._thread.isRunning()
    threading.Timer(0.3, release.set).start()

    _end_of_an_earlier_test(dialog)

    assert not shiboken6.isValid(dialog)
    assert done.is_set()
    assert thread_lifetime.detached_thread_count() == 0
    qtbot.wait(50)


def test_a_thread_that_outlives_the_wait_is_detached_not_destroyed(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui_conftest, "_EARLIER_THREAD_WAIT_MS", 50)
    release, done = threading.Event(), threading.Event()
    dialog = _BusyDialog(release, done)
    thread = dialog._thread

    _end_of_an_earlier_test(dialog)

    assert not shiboken6.isValid(dialog)  # deleted, and the process is still here
    assert not done.is_set() and thread_lifetime.detached_thread_count() == 1
    assert shiboken6.isValid(thread) and thread.parent() is None
    assert thread_lifetime.parked_worker_count() == 1  # the dialog's task, kept off the GUI thread
    release.set()
    qtbot.waitUntil(lambda: thread_lifetime.detached_thread_count() == 0, timeout=30_000)
    assert done.is_set()
    qtbot.waitUntil(lambda: thread_lifetime.parked_worker_count() == 0, timeout=30_000)
