"""One background automation-service call at a time for a desktop panel or dialog (0.7.71).

The reviewer-decision views and the cover-only dialog call the shared automation service (the
same operations as the HTTP API, MCP and the CLI) off the GUI thread. :class:`TaskRunner` runs
one call on its own ``QThread`` and reports through signals only, so a worker never touches a
widget. A result reaches the owner only after the worker's thread has ended
(:func:`thread_lifetime.release_worker`), and :meth:`TaskRunner.discard` makes the result of a
call the owner no longer wants (its inputs changed, it was superseded) arrive nowhere: stale
callbacks are ignored by generation.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, cast

from PySide6.QtCore import QElapsedTimer, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QLabel

from beatneat.installation_guard import check_installation_admission
from beatneat.ui import thread_lifetime
from beatneat.ui.messages_tools_shared import WORK_ELAPSED
from beatneat.ui.notices import job_notice
from beatneat.ui.worker_delivery import WorkerLifetime

type Progress = Callable[[int, int, str], None]
type Work = Callable[[Progress], object]

# 0.8.63: how long an owner that closes waits for its call (``TaskRunner.close``).
CLOSE_WAIT_MS: Final = 250


class _ServiceTask(QObject):
    """Run one service call on a worker thread; only signals leave it."""

    finished = Signal(int, object)
    failed = Signal(int, str, str)
    progress = Signal(int, int, int, str)

    def __init__(self, generation: int, work: Work) -> None:
        super().__init__()
        self._generation = generation
        self._work = work

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            result = self._work(
                lambda done, total, text: self.progress.emit(self._generation, done, total, text)
            )
        except Exception as exc:  # reported to the owner; the GUI thread decides what to show
            self.failed.emit(
                self._generation,
                str(exc) or type(exc).__name__,
                getattr(exc, "worker_failure_code", ""),
            )
        else:
            self.finished.emit(self._generation, result)


class TaskRunner(QObject):
    """Run one background call at a time and deliver its outcome on the GUI thread.

    ``succeeded(phase, result)`` and ``failed(phase, message)`` are emitted after the worker's
    thread has ended, so a handler may start the next call at once. ``progress(phase, done,
    total, text)`` reports while it runs. ``busy_changed(busy)`` follows the running state.
    """

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    progress = Signal(str, int, int, str)
    busy_changed = Signal(bool)

    def __init__(
        self,
        parent: QObject,
        *,
        asked: bool = True,
        alert_failure: Callable[[str], bool] | None = None,
    ) -> None:
        """``asked=False`` (0.8.69): nobody asked for its calls (``thread_lifetime``)."""

        super().__init__(parent)
        self._owner = parent
        self._asked = asked
        self._alert_failure = alert_failure
        self.failure_code = ""
        self._generation = 0
        self._thread: QThread | None = None
        self._task: _ServiceTask | None = None
        self._phase = ""
        self._outcome: tuple[str, object] | None = None
        self._after_discard: Callable[[], None] | None = None
        self._pulse: QTimer | None = None

    def show_elapsed(self, display: Callable[[int], None]) -> None:
        """Refresh a waiting page without reporting fictional progress from its worker."""
        watch = QElapsedTimer()
        pulse = self._pulse = QTimer(self)
        pulse.setInterval(500)

        def refresh() -> None:
            if self.busy and watch.elapsed() >= 1_000:
                display(watch.elapsed() // 1_000)

        def changed(busy: bool) -> None:
            if busy:
                watch.start()
                pulse.start()
            else:
                pulse.stop()

        pulse.timeout.connect(refresh)
        self.busy_changed.connect(changed)

    def time_label(self, label: QLabel) -> None:
        """Time an existing status. Never restore old text over a new result or refusal."""
        base = shown = ""

        def tick(seconds: int) -> None:
            nonlocal base, shown
            if label.text() != shown:
                base = label.text()
            if base:
                shown = f"{base} · {WORK_ELAPSED(n=seconds)}"
                label.setText(shown)

        def reset(busy: bool) -> None:
            nonlocal base, shown
            if not busy and shown and label.text() == shown:
                label.setText(base)
            base = shown = ""

        self.show_elapsed(tick)
        self.busy_changed.connect(reset)

    @property
    def busy(self) -> bool:
        return self._thread is not None

    @property
    def phase(self) -> str:
        return self._phase if self.busy else ""

    @property
    def worker(self) -> QObject | None:
        """The running call's worker object (an owner parks it with a thread it detaches)."""

        return self._task

    def start(self, phase: str, work: Work) -> bool:
        """Run ``work(progress)`` off the GUI thread; False (nothing started) while busy."""

        if self.busy:
            return False
        self._generation += 1
        self._phase = phase
        self._outcome = None
        thread = QThread(self._owner)
        task = _ServiceTask(self._generation, work)
        task.moveToThread(thread)
        queued = Qt.ConnectionType.QueuedConnection
        task.finished.connect(self._on_finished, queued)
        task.failed.connect(self._on_failed, queued)
        task.progress.connect(self._on_progress, queued)
        task.finished.connect(thread.quit)
        task.failed.connect(thread.quit)
        lifetime = WorkerLifetime(thread, task)
        lifetime.ended.connect(self._on_thread_finished, queued)
        self._thread = thread
        self._task = task
        self.busy_changed.emit(True)
        thread_lifetime.start_worker(thread, task, asked=self._asked)
        return True

    def discard(self) -> None:
        """Ignore the outcome of the running call (its inputs changed or it was superseded)."""

        self._generation += 1
        self._outcome = None
        self._after_discard = None
        if self._pulse is not None:
            self._pulse.stop()

    def close(self, wait_ms: int = CLOSE_WAIT_MS) -> bool:
        """The owner closes (0.8.63): ignore the running call's outcome and wait briefly, with
        the GIL released, for its thread. True when nothing runs any more. A call that takes
        longer keeps its thread: the window's release (``ui/thread_lifetime``) waits for it or
        sets it aside before the window is deleted, as it does for every other read.

        Dropping the outcome alone left a plan running after its window had closed, and its
        worker could be gone when it reported."""

        self.discard()
        if self._thread is None:
            return True
        return thread_lifetime.release_worker(self._thread, self._task, wait_ms=wait_ms)

    def leave_read(self) -> None:
        """Discard an unconfirmed server preview and let its worker settle off-window."""
        self.discard()
        thread, task = self._thread, self._task
        if thread is None:
            return
        thread_lifetime.leave_behind(thread, task)
        self._thread = None
        self._task = None
        self._phase = ""

    def replace_when_idle(self, resume: Callable[[], None]) -> None:
        """Ignore superseded read-only work; let the latest request use the released runner."""

        self.discard()
        if self.busy:
            self._after_discard = resume
        else:
            resume()

    @Slot(int, int, int, str)
    def _on_progress(self, generation: int, done: int, total: int, text: str) -> None:
        if generation == self._generation:
            self.progress.emit(self._phase, done, total, text)

    @Slot(int, object)
    def _on_finished(self, generation: int, result: object) -> None:
        if generation == self._generation:
            self._outcome = ("ok", result)

    @Slot(int, str, str)
    def _on_failed(self, generation: int, message: str, code: str) -> None:
        if generation == self._generation:
            self._outcome = ("error", (code, message))

    @Slot(object)
    def _on_thread_finished(self, finished: object) -> None:
        thread = self._thread
        if thread is None or finished is not thread:
            return
        # The worker is destroyed on its own thread first (0.7.56); then the GUI thread lets go.
        if (
            self._asked
            and self._outcome is not None
            and self._outcome[0] == "error"
            and self._alert_failure is not None
            and self._alert_failure(self._phase)
        ):
            job_notice(self._owner, thread, "failed")
        if thread_lifetime.release_worker(thread, self._task):
            thread.deleteLater()
        self._thread = None
        self._task = None
        phase, self._phase = self._phase, ""
        outcome, self._outcome = self._outcome, None
        self.busy_changed.emit(False)
        resume, self._after_discard = self._after_discard, None
        if resume is not None:
            resume()
        if outcome is None:
            return
        kind, value = outcome
        if kind == "ok":
            self.succeeded.emit(phase, value)
        else:
            code, message = cast(tuple[str, str], value)
            self.failure_code = code
            try:
                self.failed.emit(phase, message)
            finally:
                self.failure_code = ""


__all__ = ["CLOSE_WAIT_MS", "Progress", "TaskRunner", "Work"]
