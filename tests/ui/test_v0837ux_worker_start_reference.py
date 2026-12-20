"""0.8.37 (part UX): a job's thread keeps no reference to its worker once the worker has run.

``thread_lifetime.start_worker`` connected the thread's ``started`` signal to a function that held
the worker for as long as the ``QThread`` object lived. A worker holds its job, and the job its
window (a dialog's audit reads ``self``). When the thread's ``deleteLater`` ran after every other
reference to a window without a parent had gone (the end of a test), deleting the thread let go
of the window inside the thread's own destructor; the window then deleted its children, that
thread among them, a second time. Linux CI aborted with "malloc_consolidate(): unaligned fastbin
chunk detected" after ``test_closing_the_window_during_an_audit_stops_it_then_closes``.
"""

from __future__ import annotations

import weakref
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QWidget

from beatneat.ui import thread_lifetime


class _WindowJob:
    """A job that refers to its window, as a dialog's audit reads ``self``."""

    def __init__(self, window: QWidget, ran: list[bool]) -> None:
        self.window = window
        self.ran = ran

    def __call__(self) -> None:
        self.ran.append(self.window is not None)


class _Worker(QObject):
    finished = Signal()

    def __init__(self, job: Any) -> None:
        super().__init__()
        self._job = job

    @Slot()
    def run(self) -> None:
        self._job()
        self.finished.emit()


def test_a_finished_jobs_thread_no_longer_holds_its_worker_or_window(qtbot: Any) -> None:
    window = QWidget()  # no parent: Python owns it, as a dialog opened on its own
    thread = QThread(window)
    ran: list[bool] = []
    worker = _Worker(_WindowJob(window, ran))
    worker.moveToThread(thread)
    worker.finished.connect(thread.quit)
    worker.finished.connect(worker.deleteLater)
    worker_seen = weakref.ref(worker)
    thread_lifetime.start_worker(thread, worker)
    qtbot.waitUntil(thread.isFinished, timeout=10_000)
    assert thread_lifetime.release_worker(thread, worker)
    assert ran == [True]

    # Only this test referred to the worker: the thread's start connection lets go of it.
    del worker
    assert worker_seen() is None

    # The window goes when its last reference does, here, and deletes its finished thread with
    # it; the thread's own deleteLater never runs, so nothing is deleted twice.
    thread.deleteLater()
    window_seen = weakref.ref(window)
    del window, thread
    assert window_seen() is None
    qtbot.wait(20)
