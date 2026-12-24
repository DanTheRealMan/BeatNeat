"""Releasing an owner's threads survives a worker that Qt deletes meanwhile (0.9.8).

``release_threads_before_destruction`` lists the owner's live workers, then asks each one for its
thread, to park a detached thread's workers with it. A worker that finished in between is already
deleted: its ``thread()`` raised ``RuntimeError`` and the release stopped halfway, so the threads
after it stayed children of the owner that Qt was deleting.
"""

from __future__ import annotations

import threading
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QThread

from beatneat.ui import thread_lifetime


class _Blocking(QThread):
    """A thread that outlives the destruction wait until the test releases it."""

    def __init__(self, parent: QObject, release: threading.Event) -> None:
        super().__init__(parent)
        self._release = release

    def run(self) -> None:
        self._release.wait(timeout=10)


class _DeletesAnother(QObject):
    """A worker whose ``thread()`` lets Qt delete another worker first: the race's moment."""

    def __init__(self, other: QObject) -> None:
        super().__init__()
        self._other = other

    def thread(self) -> QThread:
        if shiboken6.isValid(self._other):
            shiboken6.delete(self._other)
        return super().thread()


def test_a_worker_deleted_during_the_release_does_not_stop_it(qtbot: Any) -> None:
    owner = QObject()
    release = threading.Event()
    first, second = _Blocking(owner, release), _Blocking(owner, release)
    finished = QObject()  # a worker whose job ends while the owner is released
    worker = _DeletesAnother(finished)
    worker.moveToThread(first)
    first.start()
    second.start()
    try:
        result = thread_lifetime.release_threads_before_destruction(
            owner, workers=(worker, finished), wait_ms=0
        )

        assert not shiboken6.isValid(finished)
        assert result["detached"] == 2
        # Both threads left the owner, so deleting it can no longer destroy a running thread.
        assert first.parent() is None and second.parent() is None
        assert owner.findChildren(QThread) == []
        assert thread_lifetime.detached_thread_count() == 2
    finally:
        release.set()
    qtbot.waitUntil(lambda: thread_lifetime.detached_thread_count() == 0, timeout=5_000)
    assert thread_lifetime.parked_worker_count() == 0
