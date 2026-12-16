"""Route queued results by the job that connected them, without looking up a Qt sender."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from weakref import ref

import shiboken6
from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot

if TYPE_CHECKING:
    from beatneat.ui.window_jobs import WindowJob


class WorkerLifetime(QObject):
    """The GUI owns this receiver through the QThread object, even for a detached read.

    The job (or thread_lifetime's parking list) keeps the worker alive through wait().
    Keep only weak references here so deleting a thread cannot release a window through
    a worker's action. Never connect QThread directly to a worker (the 0.7.95 deadlock).
    """

    ended = Signal(object)

    def __init__(self, thread: QThread, worker: QObject) -> None:
        super().__init__(thread)
        self._thread = ref(thread)
        self._worker = ref(worker)
        thread.finished.connect(self._finish, Qt.ConnectionType.DirectConnection)

    @Slot()
    def _finish(self) -> None:
        # Only this slot runs on the finishing thread. Qt still processes deferred deletes
        # there, even when closing the window requested quit before the event loop began.
        worker = self._worker()
        if worker is not None and shiboken6.isValid(worker):
            worker.deleteLater()
        self.ended.emit(self._thread())


class JobDelivery(WorkerLifetime):
    """Deliver a WindowJob's outcome on the GUI thread before asking its thread to quit."""

    succeeded = Signal(object)
    failed = Signal(str)
    released = Signal()

    def __init__(self, job: WindowJob[Any]) -> None:
        thread, worker = job.thread, job.worker
        if thread is None or worker is None:
            raise ValueError("Connect job results after assigning a thread and worker.")
        super().__init__(thread, worker)
        self._job = ref(job)
        queued = Qt.ConnectionType.QueuedConnection
        worker.finished.connect(self._succeeded, queued)
        worker.failed.connect(self._failed, queued)
        self.ended.connect(self._ended, queued)
        thread.finished.connect(thread.deleteLater)

    def current(self) -> bool:
        job = self._job()
        return (
            job is not None
            and not job.preview_abandoned
            and job.thread is self._thread()
            and job.worker is not None
            and job.worker is self._worker()
        )

    def _quit(self) -> None:
        thread = self._thread()
        if thread is not None and shiboken6.isValid(thread):
            thread.quit()

    @Slot(object)
    def _succeeded(self, result: object) -> None:
        try:
            if self.current():
                self.succeeded.emit(result)
        finally:
            self._quit()

    @Slot(str)
    def _failed(self, message: str) -> None:
        try:
            if self.current():
                self.failed.emit(message)
        finally:
            self._quit()

    @Slot()
    def _ended(self) -> None:
        if self.current():
            self.released.emit()
