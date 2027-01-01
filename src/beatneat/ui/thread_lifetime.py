"""Never let Qt destroy a running QThread when its owning window is deleted (0.7.44).

``MainWindow.closeEvent`` refuses to close while a background job (a cover-art lookup, a scan, a
transaction) runs: it asks the job to cancel and closes once it ended. A window can still be
*deleted* without a successful close (``deleteLater`` after an ignored close, as pytest-qt does
at the end of every test), and deleting a QObject deletes its children: a ``QThread`` child whose
thread still runs aborts the whole process ("QThread: Destroyed while thread is still running",
exit 0xC0000409).

:func:`release_threads_before_destruction` runs just before such a deletion. It asks every
cancellation token to stop, tells every running child thread's event loop to quit, waits a
bounded time for them (the GIL released), and detaches any thread that is still running from the
window (keeping a reference here) so the deletion never reaches it. A detached thread is waited for
and deleted on the GUI thread once it finishes. :class:`DestructionGuard` runs it from an event
filter, so the deletion itself happens in C++ without the GIL.

:func:`release_worker` (0.7.56) is the other half: the GUI thread may let go of a job's worker
only once the worker's own thread has destroyed it. A worker is a Python-owned ``QObject`` moved to
its ``QThread``; it deletes itself there (``deleteLater`` on its ``finished`` or ``failed``). When
the thread was told to quit before its event loop ever ran (the worker reported before ``exec()``
started and the queued ``quit`` arrived first), that deferred delete runs in ``QThread``'s finish
phase, *after* the thread emitted ``finished``. A ``finished`` slot on the GUI thread that dropped
the last Python reference first made Shiboken delete the C++ worker on the GUI thread while it
still belonged to the finishing thread, which was about to delete it as well: a cross-thread
delete (which Qt forbids) racing a double delete. Under CPU load it crashed (access violation) or
left the GUI thread blocked inside Qt with the GIL held, where pytest-timeout's timer thread can
never run: the 55-minute hang of the v0.7.55 qt-2 shard. Waiting for the thread first
(``QThread.wait`` releases the GIL) lets its finish phase delete the worker on its own thread; a
worker whose thread does not end in time is parked here instead, never deleted across threads.

:func:`start_worker` (0.7.95) starts a job: no connection may run from the ``QThread`` to its
worker. When the worker is destroyed on its thread, Qt's ``~QObject`` calls
``disconnectNotify`` on every sender still connected to it while holding a signal-slot lock that
is shared by every object whose address hashes alike; a ``QThread`` created from Python is a
Shiboken wrapper, whose ``disconnectNotify`` takes the GIL to look for a Python override. A GUI
thread that held the GIL and needed the same lock (``QObject::connect`` inside
``QLabel.setText``) then waited for the worker thread, and the worker thread for the GIL: the
Qt shards of the v0.7.94 CI runs hung there until the job limit (caught with gdb in a jammy
reproduction: the worker thread in ``QThreadPrivate::finish`` -> ``~QObject`` ->
``Shiboken::GilState::acquire``, the GUI thread in ``QBasicMutex::lockInternal``). So a worker
is started by a function connected to ``thread.started`` (the connection ends at PySide's own
receiver, not at the worker) and deletes itself on its own ``finished``/``failed`` instead of on
``thread.finished``.

0.8.37: that function keeps the worker only until the worker's slot runs. It held it for as long
as the ``QThread`` object lived, and a worker holds its job, and the job its window (a dialog's
audit reads ``self``). When the thread's ``deleteLater`` ran after every other reference to a
window without a parent had gone (the end of a test), destroying the thread let go of the window
inside the thread's own destructor; the window then deleted its children, that thread among
them, a second time. Linux CI's qt-1 shard aborted with "malloc_consolidate(): unaligned
fastbin chunk detected" in pytest-qt's event processing right after
``test_closing_the_window_during_an_audit_stops_it_then_closes``. The worker's other owners keep
it as before: a job's worker reference is dropped only after :func:`release_worker` (or with
its thread, parked).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from typing import Final

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QThread, QTimer, Slot

from beatneat.application.gui_yield import desktop_task
from beatneat.writing_authority import one_job

DEFAULT_WAIT_MS: Final = 5_000
# 0.8.4 (part B): the dynamic property ``start_worker`` records a job's start in (time.monotonic),
# so a completion can say how long the job ran (a long one notifies Windows; ui/shell_wiring.py).
STARTED_AT_PROPERTY: Final = "mp3CleanerStartedAt"

_DETACHED: set[QThread] = set()
# Worker objects whose thread had not ended when the GUI thread let go of them (0.7.56). They stay
# referenced here, so that only their own thread deletes them, until that thread has ended.
_PARKED: list[tuple[QThread, tuple[object, ...]]] = []
_PARKED_POLL_MS: Final = 1_000


def _ended(thread: QThread) -> bool:
    """True once ``thread`` has completed its finish phase (or no longer exists: deleted
    elsewhere, see ``_ThreadReaper.reap``)."""

    try:
        return not shiboken6.isValid(thread) or thread.wait(0)
    except RuntimeError:  # deleted between the check and the call
        return True


def start_worker(
    thread: QThread, worker: QObject, slot: str = "run", *, asked: bool = True
) -> None:
    """Start ``thread`` and run ``worker.<slot>()`` on it (0.7.95).

    Use it instead of ``thread.started.connect(worker.run)`` and ``thread.start()`` (see the
    module). As before, the slot runs on the new thread as soon as it starts, before its event
    loop (so a ``quit`` cannot skip it), but through a function connected to ``started`` with a
    direct connection: the thread's connection ends at PySide's receiver for that function, so
    destroying the worker notifies no sender that is a Python object. The method is looked up
    when the thread starts. Raises ValueError, before anything starts, when there is none.

    0.8.65: while the slot runs, disposable maintenance (Review's deferred check) gives way to it,
    as to the user's input: every job the user asks for starts here. 0.8.69: ``asked=False`` is
    for a short look that nobody asked for and that comes back every few seconds (an open page
    that asks whether anything is new); it would keep that maintenance from ever finishing.
    """

    if not callable(getattr(worker, slot, None)):
        raise ValueError(f"{type(worker).__name__} has no slot {slot}()")

    # 0.8.37: the connection keeps the worker only until its slot runs (see the module).
    pending = [worker]

    def run_worker() -> None:
        if not pending:
            return
        target = pending.pop()
        # 0.9.11: once it changes files, closing and a hand-over know it until it ends.
        with one_job(type(target).__name__), desktop_task() if asked else nullcontext():
            getattr(target, slot)()

    thread.started.connect(run_worker, Qt.ConnectionType.DirectConnection)
    thread.setProperty(STARTED_AT_PROPERTY, time.monotonic())
    thread.start()


def started_at(thread: object) -> float | None:
    """When ``start_worker`` started ``thread`` (``time.monotonic``), or None."""

    if not isinstance(thread, QThread) or not shiboken6.isValid(thread):
        return None
    value = thread.property(STARTED_AT_PROPERTY)
    return float(value) if isinstance(value, (int, float)) else None


class _ThreadReaper(QObject):
    """Lives on the GUI thread; deletes detached threads and releases parked workers."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._poll = QTimer(self)
        self._poll.setInterval(_PARKED_POLL_MS)
        self._poll.timeout.connect(self.reap)

    def poll_parked(self) -> None:
        if not self._poll.isActive():
            self._poll.start()

    @Slot()
    def reap(self) -> None:
        """Delete the detached threads that ended and release the parked workers whose thread
        ended. 0.8.64: a detached thread can be deleted by someone else first (a job runner's
        own ``deleteLater`` once its thread finished, ``ui/service_task.TaskRunner``), and that
        deletion can run before this queued call: such a thread is dropped. It raised here
        before, on every poll from then on, in every later test of a Qt lane (0.8.64 matrix)."""

        try:
            for thread in list(_DETACHED):
                if _reap(thread):
                    _DETACHED.discard(thread)
            _PARKED[:] = [(thread, objects) for thread, objects in _PARKED if not _ended(thread)]
        finally:
            if not _PARKED:
                self._poll.stop()


def _reap(thread: QThread) -> bool:
    """Delete a detached ``thread`` once it has ended; whether it is done with (ended and
    deleted, or deleted already). Never raises for a thread that is gone."""

    try:
        if not shiboken6.isValid(thread):
            return True
        if thread.isRunning():
            return False
        thread.wait()
        thread.deleteLater()
        return True
    except RuntimeError:  # deleted between the check and the call
        return True


_REAPER: _ThreadReaper | None = None


def _reaper() -> _ThreadReaper:
    global _REAPER
    if _REAPER is None:
        _REAPER = _ThreadReaper(QCoreApplication.instance())
    return _REAPER


def detached_thread_count() -> int:
    """Threads detached from a deleted window that have not finished (and been reaped) yet."""

    return len(_DETACHED)


def running_detached_threads() -> int:
    """Detached threads that still run (0.8.37). At the interpreter's exit PySide deletes every
    Qt object Python owns, and deleting a running ``QThread`` aborts the process ("QThread:
    Destroyed while thread is still running", exit 0xC0000409): the desktop's exit asks this
    (``ui/app.end_desktop_process``)."""

    return sum(1 for thread in list(_DETACHED) if not _ended(thread))


def parked_worker_count() -> int:
    """Groups of worker objects kept alive until their thread ends (see :func:`release_worker`)."""

    return len(_PARKED)


def _park(thread: QThread, objects: Iterable[object]) -> None:
    kept = tuple(item for item in objects if item is not None)
    if not kept:
        return
    _PARKED.append((thread, kept))
    _reaper().poll_parked()


def release_worker(thread: object, *objects: object, wait_ms: int = DEFAULT_WAIT_MS) -> bool:
    """Make it safe for the GUI thread to drop its references to ``thread``'s worker objects.

    Call it on the GUI thread before setting a job's thread and worker attributes to ``None``.
    It asks the thread to quit (nothing happens once it has finished) and waits, with the GIL
    released, until the thread has completed its finish phase, in which a worker that called
    ``deleteLater`` is destroyed on its own thread. Returns True when the thread has ended, or
    when ``thread`` is not a live ``QThread`` (nothing to wait for, e.g. a test double).
    Otherwise ``objects`` are parked, kept alive until the thread ends, so that dropping the
    caller's references cannot delete them on the GUI thread, and False is returned.
    """

    if not isinstance(thread, QThread) or not shiboken6.isValid(thread):
        return True
    if thread.isRunning():
        thread.quit()
    if thread.wait(max(0, wait_ms)):
        return True
    _park(thread, objects)
    return False


def leave_behind(thread: object, *objects: object) -> bool:
    """0.8.61: let a read-only job's thread finish on its own, without waiting for it.

    The checks before an Apply only read; when Stop gets no answer from one of their steps
    (``ui/apply_check_guard.py``), the window stops waiting for it. The thread is told to quit,
    detached from its window (deleting the window can no longer reach it) and deleted once it
    has ended; ``objects`` (its worker) stay referenced here until then, so they are never
    deleted across threads. Returns True when the thread had already ended."""

    if not isinstance(thread, QThread) or not shiboken6.isValid(thread):
        return True
    if thread.isRunning():
        thread.quit()
    if thread.wait(0):
        return True
    thread.setParent(None)
    _DETACHED.add(thread)
    _park(thread, objects)
    reaper = _reaper()
    thread.finished.connect(reaper.reap, Qt.ConnectionType.QueuedConnection)
    if not thread.isRunning():
        reaper.reap()
    return False


def request_cancellations(tokens: Iterable[object]) -> int:
    """Ask every cooperative cancellation token to stop; returns how many were asked."""

    asked = 0
    for token in tokens:
        cancel = getattr(token, "request_cancel", None)
        if callable(cancel):
            cancel()
            asked += 1
    return asked


def _thread_of(worker: QObject) -> QThread | None:
    """``worker``'s thread, or ``None`` once Qt has deleted it (0.9.8): a worker whose job
    finished after the owner listed its live workers belongs to no thread to park it with."""

    try:
        return worker.thread()
    except RuntimeError:
        return None


def release_threads_before_destruction(
    owner: QObject,
    *,
    cancellations: Iterable[object] = (),
    workers: Iterable[object] = (),
    wait_ms: int = DEFAULT_WAIT_MS,
) -> dict[str, int]:
    """Stop (or detach) every unfinished ``QThread`` below ``owner`` before Qt deletes it.

    "Unfinished" includes a thread that is finishing: while a thread emits ``finished`` and
    releases its Python state, ``isRunning()`` is already false and ``isFinished()`` already
    true, yet ``~QThread`` waits for that phase. So every child is waited for: ``wait`` returns
    at once for a finished or never-started thread, and releases the GIL, so a finishing thread
    that needs it can complete here. ``workers`` are the owner's references to its jobs' worker
    objects: those that belong to a thread that has to be detached are parked with it (0.7.56),
    so that releasing the owner's Python object later cannot delete them on the GUI thread.
    """

    cancelled = request_cancellations(cancellations)
    threads = owner.findChildren(QThread)
    running = 0
    for thread in threads:
        if thread.isRunning():
            running += 1
            thread.quit()
    deadline = time.monotonic() + max(0, wait_ms) / 1000
    pending: list[QThread] = []
    for thread in threads:
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        if not thread.wait(remaining):
            pending.append(thread)
    live_workers = [
        worker for worker in workers if isinstance(worker, QObject) and shiboken6.isValid(worker)
    ]
    for thread in pending:
        # Out of the owner's child list: deleting the owner can no longer destroy it.
        thread.setParent(None)
        _DETACHED.add(thread)
        _park(thread, [worker for worker in live_workers if _thread_of(worker) is thread])
        reaper = _reaper()
        thread.finished.connect(reaper.reap, Qt.ConnectionType.QueuedConnection)
        if not thread.isRunning():
            reaper.reap()
    return {
        "cancellations_requested": cancelled,
        "running_threads": running,
        "threads": len(threads),
        "stopped": len(threads) - len(pending),
        "detached": len(pending),
    }


class DestructionGuard(QObject):
    """An event filter that releases ``owner``'s threads when a deferred delete reaches it.

    A filter rather than an ``event()`` override: Qt calls the filter, which returns, and then
    deletes the owner in C++ without the GIL. Calling the base ``event()`` from a Python override
    would run the deletion (and any ``~QThread`` wait for a finishing thread) with the GIL held,
    and a finishing thread that needs the GIL would never end.
    """

    def __init__(self, owner: QObject, release: Callable[[], object]) -> None:
        super().__init__(owner)
        self._owner = owner
        self._release = release
        owner.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.DeferredDelete and watched is self._owner:
            self._release()
        return False


__all__ = [
    "DEFAULT_WAIT_MS",
    "STARTED_AT_PROPERTY",
    "DestructionGuard",
    "detached_thread_count",
    "leave_behind",
    "parked_worker_count",
    "release_threads_before_destruction",
    "release_worker",
    "request_cancellations",
    "running_detached_threads",
    "start_worker",
    "started_at",
]
