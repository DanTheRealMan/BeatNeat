"""The GUI thread never deletes a job's worker that still belongs to its thread (0.7.56).

The v0.7.55 matrix hung its qt-2 shard for 55 minutes at 0 % CPU in
``test_seeded_artwork_preview_embed_and_restart_undo_restore_exact_source`` while seven other
shards loaded the machine; pytest-timeout (thread method) never fired, so the GUI thread was
blocked inside Qt with the GIL held. Cause: a job's worker is a Python-owned ``QObject`` moved
to its ``QThread`` that deletes itself there (``deleteLater``). When the queued ``quit`` reached
the thread before its event loop ran, that deferred delete happened in ``QThread``'s finish
phase, after ``finished`` was emitted, and the window's ``finished`` slot dropped the last Python
reference first: Shiboken deleted the worker on the GUI thread while the finishing thread was
about to delete it too (a crash or a hang, depending on the interleaving). Preempting the worker
thread at those two points (as CPU load does) makes the cross-thread delete happen every time.
"""

from __future__ import annotations

import ast
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QThread, Signal, Slot
from tests.ui import test_uat_workflow as uat

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import main_window as main_window_module
from beatneat.ui import thread_lifetime
from beatneat.ui.main_window import MainWindow

_UI = Path(main_window_module.__file__).resolve().parent


class _Worker(QObject):
    finished = Signal()

    def __init__(self, before_finish: Callable[[], None] = lambda: None) -> None:
        super().__init__()
        self._before_finish = before_finish
        self.destroyed_on: list[str] = []

    @Slot()
    def run(self) -> None:
        self._before_finish()
        self.finished.emit()


def _record_destruction(worker: QObject, record: list[str]) -> None:
    gui = threading.main_thread().ident  # the Qt GUI thread of the test process

    def destroyed(*_: object) -> None:
        record.append("gui" if threading.get_ident() == gui else "worker")

    worker.destroyed.connect(destroyed, Qt.ConnectionType.DirectConnection)


def _preempted_finish() -> None:
    time.sleep(0.2)  # the worker thread loses the CPU right after QThread emitted finished


class _Owner(QObject):
    """The MainWindow job pattern, with the 0.7.56 release in the ``finished`` slot."""

    def __init__(self) -> None:
        super().__init__()
        self.thread_: QThread | None = None
        self.worker: _Worker | None = None
        self.destroyed_on: list[str] = []

    def start(self) -> None:
        self.thread_ = QThread(self)
        self.worker = _Worker()
        _record_destruction(self.worker, self.destroyed_on)
        self.worker.moveToThread(self.thread_)
        self.worker.finished.connect(self.thread_.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.finished.connect(lambda: time.sleep(0.2), Qt.ConnectionType.DirectConnection)
        self.thread_.finished.connect(self.on_thread_finished)
        self.thread_.finished.connect(self.thread_.deleteLater)
        # The worker thread loses the CPU right after QThread emitted finished (a direct
        # connection runs on the finishing thread, after the queued ones above were posted).
        # 0.7.95: connected here, on the GUI thread, like every connection of a job (it was
        # connected from the worker's run); the job starts as production's do (start_worker).
        self.thread_.finished.connect(_preempted_finish, Qt.ConnectionType.DirectConnection)
        thread_lifetime.start_worker(self.thread_, self.worker)

    @Slot()
    def on_thread_finished(self) -> None:
        thread_lifetime.release_worker(self.thread_, self.worker)
        self.thread_ = None
        self.worker = None


def test_the_finished_slot_lets_the_worker_be_destroyed_on_its_own_thread(qtbot: object) -> None:
    owner = _Owner()
    for _ in range(3):
        owner.start()
        qtbot.waitUntil(lambda: owner.thread_ is None, timeout=5_000)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: len(owner.destroyed_on) == 3, timeout=5_000)  # type: ignore[attr-defined]
    assert owner.destroyed_on == ["worker"] * 3


def test_a_thread_that_does_not_end_in_time_keeps_its_worker_alive(qtbot: object) -> None:
    release = threading.Event()
    thread = QThread()
    worker = _Worker(lambda: release.wait(timeout=10) and None)
    destroyed_on: list[str] = []
    _record_destruction(worker, destroyed_on)
    worker.moveToThread(thread)
    worker.finished.connect(worker.deleteLater)
    thread_lifetime.start_worker(thread, worker)

    assert thread_lifetime.release_worker(thread, worker, wait_ms=50) is False
    assert thread_lifetime.parked_worker_count() == 1
    del worker  # the caller's reference: the parked one keeps the C++ worker alive
    assert destroyed_on == []

    release.set()
    qtbot.waitUntil(lambda: thread_lifetime.parked_worker_count() == 0, timeout=5_000)  # type: ignore[attr-defined]
    assert destroyed_on == ["worker"]
    thread.wait()


def test_a_detached_thread_deleted_elsewhere_is_dropped_and_the_others_are_reaped(
    qtbot: object,
) -> None:
    """0.8.64 matrix: a job runner deletes its own thread once it finished
    (``ui/service_task.TaskRunner``), also one that was detached; when that deferred delete runs
    before the reaper's queued call, the reaper met a deleted ``QThread``. It raised, kept the
    entry and polled on, so it raised in every later test of the Qt lane. Now the entry is
    dropped, the other detached threads are still reaped and the poll stops."""

    reaper = thread_lifetime._reaper()
    releases = [threading.Event(), threading.Event()]
    threads: list[QThread] = []
    for release in releases:
        thread = QThread()
        worker = _Worker(lambda release=release: release.wait(timeout=10) and None)
        worker.moveToThread(thread)
        worker.finished.connect(worker.deleteLater)
        thread_lifetime.start_worker(thread, worker)
        assert thread_lifetime.leave_behind(thread, worker) is False  # still running: detached
        threads.append(thread)
    gone, other = threads
    assert {gone, other} <= thread_lifetime._DETACHED
    for release, thread in zip(releases, threads, strict=True):
        release.set()
        assert thread.wait(5_000)
    # The runner's deleteLater, run before the reaper's queued call (as an event loop that sends
    # the deferred deletes first does).
    gone.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(gone)

    reaper.reap()  # raised RuntimeError ("Internal C++ object already deleted")

    assert gone not in thread_lifetime._DETACHED and other not in thread_lifetime._DETACHED
    assert all(thread not in (gone, other) for thread, _objects in thread_lifetime._PARKED)
    assert thread_lifetime.running_detached_threads() == 0
    # Nothing else parked (an earlier test's thread could be): the poll has stopped.
    assert reaper._poll.isActive() == bool(thread_lifetime._PARKED)
    qtbot.waitUntil(lambda: not shiboken6.isValid(other), timeout=5_000)  # type: ignore[attr-defined]
    reaper.reap()  # the queued calls of both threads' ends run too, and say nothing


def test_anything_but_a_live_thread_needs_no_wait() -> None:
    assert thread_lifetime.release_worker(None) is True
    assert thread_lifetime.release_worker(object(), object()) is True


def test_a_window_deleted_with_a_detached_thread_parks_that_threads_worker(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MainWindow, "_DESTRUCTION_THREAD_WAIT_MS", 50)
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    release = threading.Event()
    thread = QThread(window)
    worker = _Worker(lambda: release.wait(timeout=10) and None)
    destroyed_on: list[str] = []
    _record_destruction(worker, destroyed_on)
    worker.moveToThread(thread)
    worker.finished.connect(thread.quit)
    worker.finished.connect(worker.deleteLater)
    window._probe_worker = worker  # type: ignore[attr-defined]  # a job attribute
    thread_lifetime.start_worker(thread, worker)
    qtbot.wait(50)  # type: ignore[attr-defined]
    # The window's own start-up reads finish first: on a loaded computer one can outlast the short
    # destruction wait and be detached too (0.8.61 matrix), which isn't the thread under test.
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: all(
            other is thread or not other.isRunning() for other in window.findChildren(QThread)
        ),
        timeout=10_000,
    )

    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    assert not shiboken6.isValid(window)
    assert thread_lifetime.detached_thread_count() == 1
    assert thread_lifetime.parked_worker_count() == 1
    del worker
    assert destroyed_on == []
    release.set()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            thread_lifetime.detached_thread_count() == 0
            and thread_lifetime.parked_worker_count() == 0
        ),
        timeout=5_000,
    )
    assert destroyed_on == ["worker"]


def test_the_hanging_uat_test_destroys_its_workers_on_their_threads(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The v0.7.55 hang's own test, with the worker thread preempted as under load."""

    destroyed_on: list[str] = []
    original = main_window_module.ArtworkMutationWorker.run
    original_start = thread_lifetime.start_worker

    def start(thread: QThread, worker: QObject, slot: str = "run", *, asked: bool = True) -> None:
        # 0.7.95: the hooks connect on the GUI thread, where the job connects everything. A
        # connect made on the worker thread with the GIL held waited for a signal-slot lock the
        # GUI thread held while it waited for the GIL (the c-i qt-2 hang of the v0.7.94 runs).
        if isinstance(worker, main_window_module.ArtworkMutationWorker):
            _record_destruction(worker, destroyed_on)
            thread.finished.connect(_preempted_finish, Qt.ConnectionType.DirectConnection)
        original_start(thread, worker, slot, asked=asked)

    def run(self: main_window_module.ArtworkMutationWorker) -> None:
        original(self)
        time.sleep(0.3)  # ... and right after the worker emitted its own finished

    monkeypatch.setattr(thread_lifetime, "start_worker", start)
    monkeypatch.setattr(main_window_module.ArtworkMutationWorker, "run", Slot()(run))

    uat.test_seeded_artwork_preview_embed_and_restart_undo_restore_exact_source(
        qtbot, monkeypatch, tmp_path
    )

    assert destroyed_on == ["worker", "worker"]  # the embed and the Undo; "gui" before 0.7.56


def _is_self_or_its_window(node: ast.expr) -> bool:
    """``self``, or ``self._window`` (the main window split: a controller drops the window's job
    worker through its window)."""

    if isinstance(node, ast.Name):
        return node.id == "self"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "_window"
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def _releases_before_dropping(path: Path) -> list[str]:
    """Functions that drop a job's worker without releasing it through ``thread_lifetime``
    (``release_worker``, or 0.8.61's ``leave_behind``, which keeps the worker referenced until its
    thread has ended)."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef) or function.name == "__init__":
            continue
        released_at = [
            node.lineno
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"release_worker", "leave_behind"}
        ]
        for node in ast.walk(function):
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
                continue
            if node.value.value is not None:
                continue
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and (_is_self_or_its_window(target.value) or target.attr == "worker")
                    and (target.attr.endswith("_worker") or target.attr in {"worker", "_task"})
                    and not any(line < node.lineno for line in released_at)
                ):
                    offenders.append(f"{path.name}:{function.name}:{node.lineno}")
    return offenders


@pytest.mark.parametrize(
    "module",
    [
        "main_window.py",
        # The main window split's controllers drop the window's job workers too.
        "artwork_apply_controller.py",
        "artwork_lookup_controller.py",
        "filename_rename_controller.py",
        "identification_controller.py",
        "library_delete_controller.py",
        "library_processing_controller.py",
        "look_alikes_controller.py",
        "maintenance_controller.py",
        "plex_sync_controller.py",
        "review_apply_controller.py",
        # A controller's job (ui/window_jobs.py: WindowJob.worker) is dropped the same way.
        "window_jobs.py",
        # 0.8.37 (part RD2): credits_dialog.py retired (its tools run on the five-step page).
        "service_task.py",
        # 0.8.62: lossless_conversion_dialog.py retired (Format conversion converts WAV and SHN).
        # 0.8.37 (part RD2): plex_album_duplicates_dialog.py retired too.
    ],
)
def test_every_job_releases_its_worker_before_dropping_it(module: str) -> None:
    assert _releases_before_dropping(_UI / module) == []
