"""No connection runs from a job's QThread to its worker (0.7.95, ``thread_lifetime.start_worker``).

The Qt shards of the v0.7.94 CI runs hung until the job limit; a jammy reproduction caught it with
gdb. A worker destroyed on its own thread (0.7.56) makes Qt's ``~QObject`` call
``disconnectNotify`` on each sender still connected to it, while holding a signal-slot lock shared
by objects whose addresses hash alike; the sender was the job's ``QThread`` (``started`` ->
``run``, ``finished`` -> ``deleteLater``), a Shiboken wrapper whose ``disconnectNotify`` takes the
GIL. The GUI thread held the GIL and waited for the same lock in ``QObject::connect`` (inside
``QLabel.setText``): neither moved again. Every job now starts its worker from a function
connected to ``started`` and the worker deletes itself on its own signals, so destroying it
notifies the thread object of nothing. A ``QThread`` subclass that records its
``disconnectNotify`` calls shows it; with the former wiring the call came from the worker thread.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import SIGNAL, QMetaMethod, QObject, QThread, Signal, Slot

from beatneat.application import gui_yield
from beatneat.ui import main_window as main_window_module
from beatneat.ui import service_task, thread_lifetime
from beatneat.ui.service_task import TaskRunner

_UI = Path(main_window_module.__file__).resolve().parent
_GUI = threading.get_ident()


class _RecordingThread(QThread):
    """Records each ``disconnectNotify`` Qt makes on it: the signal and the calling thread."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.notified: list[tuple[str, int]] = []

    def disconnectNotify(self, signal: QMetaMethod) -> None:
        name = bytes(signal.methodSignature().data()).decode()
        self.notified.append((name, threading.get_ident()))
        super().disconnectNotify(signal)

    def off_the_gui_thread(self) -> list[str]:
        return [name for name, thread in self.notified if thread != _GUI]


class _Worker(QObject):
    finished = Signal()

    def __init__(self, release: threading.Event) -> None:
        super().__init__()
        self.release = release
        self.ran_on: list[int] = []

    @Slot()
    def run(self) -> None:
        self.ran_on.append(threading.get_ident())
        self.release.wait(30)
        self.finished.emit()


def _job(thread: QThread, release: threading.Event) -> _Worker:
    worker = _Worker(release)
    worker.moveToThread(thread)
    worker.finished.connect(thread.quit)
    worker.finished.connect(worker.deleteLater)
    return worker


def test_start_worker_runs_the_worker_on_its_thread_and_its_end_notifies_no_sender(
    qtbot: Any,
) -> None:
    release = threading.Event()
    thread = _RecordingThread()
    worker = _job(thread, release)

    thread_lifetime.start_worker(thread, worker)

    qtbot.waitUntil(lambda: bool(worker.ran_on), timeout=30_000)
    assert worker.ran_on[0] != _GUI
    # The queued quit needs the GUI event loop; the worker is destroyed on its own thread.
    with qtbot.waitSignal(thread.finished, timeout=30_000):
        release.set()
    assert thread.wait(30_000)
    assert thread.off_the_gui_thread() == []


def test_maintenance_gives_way_to_a_running_job(qtbot: Any) -> None:
    """Only the service calls said so: an Approve that ran for more than a second after its click
    met Review's deferred check (0.8.65), which needs the same database."""

    release = threading.Event()
    thread = QThread()
    worker = _job(thread, release)
    qtbot.waitUntil(lambda: gui_yield.desktop_quiet_for(0), timeout=30_000)

    thread_lifetime.start_worker(thread, worker)

    qtbot.waitUntil(lambda: bool(worker.ran_on), timeout=30_000)
    quiet_meanwhile = gui_yield.desktop_quiet_for(0)
    with qtbot.waitSignal(thread.finished, timeout=30_000):
        release.set()
    assert thread.wait(30_000)
    assert not quiet_meanwhile
    assert gui_yield.desktop_quiet_for(0)
    assert not gui_yield.desktop_quiet_for(3_600)


# The control runs the former wiring in a child process: that wiring is the one that deadlocked
# the Qt shards, and in-process it hung 0.8.24's Linux lane qt-4 inside pytest-qt's waitSignal
# (_silent_disconnect) until the job limit. The child has a hard timeout, and either outcome is
# the evidence: it hung, or Qt notified the thread object from the worker thread.
_FORMER_WIRING = r"""
import json
import sys
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal, Slot

GUI = threading.get_ident()


class RecordingThread(QThread):
    def __init__(self):
        super().__init__()
        self.notified = []

    def disconnectNotify(self, signal):
        name = bytes(signal.methodSignature().data()).decode()
        self.notified.append((name, threading.get_ident()))
        super().disconnectNotify(signal)


class Worker(QObject):
    finished = Signal()

    @Slot()
    def run(self):
        self.finished.emit()


app = QCoreApplication(sys.argv)
thread = RecordingThread()
worker = Worker()
worker.moveToThread(thread)
thread.started.connect(worker.run)
worker.finished.connect(thread.quit)
thread.finished.connect(worker.deleteLater)
thread.start()
deadline = time.monotonic() + 30
while not thread.isFinished() and time.monotonic() < deadline:
    app.processEvents()
    time.sleep(0.01)
finished = thread.wait(10_000)
for _ in range(20):
    app.processEvents()
    time.sleep(0.01)
print(json.dumps({
    "finished": bool(finished),
    "off_gui": sorted({name for name, ident in thread.notified if ident != GUI}),
}))
"""


def test_the_former_wiring_notified_the_thread_object_from_the_worker_thread() -> None:
    """The control: ``started`` -> ``run`` and ``finished`` -> ``deleteLater`` (before 0.7.95),
    in a child process with a hard timeout, so it can never hang the test process."""

    try:
        completed = subprocess.run(
            [sys.executable, "-c", _FORMER_WIRING],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            check=False,
        )
    except subprocess.TimeoutExpired:
        return  # it hung: the deadlock 0.7.95's start_worker removed
    assert completed.returncode == 0, completed.stderr[-2_000:]
    outcome = json.loads(completed.stdout.strip().splitlines()[-1])
    assert outcome["finished"] is True
    assert set(outcome["off_gui"]) >= {"started()", "finished()"}


def test_a_worker_without_the_slot_is_refused_before_the_thread_starts() -> None:
    thread = QThread()
    with pytest.raises(ValueError, match="no slot run"):
        thread_lifetime.start_worker(thread, QObject())
    assert not thread.isRunning()


def test_a_task_runner_job_notifies_its_thread_object_of_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[_RecordingThread] = []

    def recording_thread(parent: QObject) -> _RecordingThread:
        threads.append(_RecordingThread(parent))
        return threads[-1]

    monkeypatch.setattr(service_task, "QThread", recording_thread)
    release = threading.Event()
    owner = QObject()
    runner = TaskRunner(owner)
    outcomes: list[object] = []
    runner.succeeded.connect(lambda _phase, result: outcomes.append(result))

    assert runner.start("probe", lambda _progress: release.wait(30))
    (thread,) = threads
    # finished reaches the runner's slot alone (before 0.7.95 also the task's deleteLater).
    assert thread.receivers(SIGNAL("finished()")) == 1
    release.set()
    qtbot.waitUntil(lambda: outcomes == [True], timeout=30_000)
    assert not runner.busy
    assert thread.off_the_gui_thread() == []


def _thread_to_worker_connections(path: Path) -> list[str]:
    """``<x>.started.connect(<y>.<method>)`` (a thread starting an object's slot), and
    ``<x>.<signal>.connect(<y>.deleteLater)`` with y not x."""

    offenders: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "connect" or not node.args:
            continue
        signal = node.func.value
        if not isinstance(signal, ast.Attribute):
            continue
        sender = ast.unparse(signal.value)
        target = node.args[0]
        receiver = ast.unparse(target)
        if signal.attr == "started" and isinstance(target, ast.Attribute):
            offenders.append(f"{path.name}:{node.lineno}: {sender}.started -> {receiver}")
        elif receiver.endswith(".deleteLater") and receiver[: -len(".deleteLater")] != sender:
            offenders.append(f"{path.name}:{node.lineno}: {sender}.{signal.attr} -> {receiver}")
    return offenders


@pytest.mark.parametrize("module", sorted(path.name for path in _UI.glob("*.py")))
def test_no_job_connects_its_thread_to_its_worker(module: str) -> None:
    assert _thread_to_worker_connections(_UI / module) == []
