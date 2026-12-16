"""0.8.37 (part UX): the desktop ends cleanly when a background read still runs at its close.

``launch_app`` let go of the closed window without the deferred delete that releases its threads
(``thread_lifetime.DestructionGuard``), so a read still running (the Review queue's: minutes on a
large library) was deleted with the window and aborted the process ("QThread: Destroyed while
thread is still running", exit code 0xC0000409, 127 in Git Bash). Now the window's threads are
released after the event loop (``finish_background_threads``) and a read still running ends with
the process (``end_desktop_process``), never deleted by the interpreter's teardown.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject, QThread, Signal, Slot

from beatneat.ui import app as app_module
from beatneat.ui import thread_lifetime

_ROOT = Path(__file__).resolve().parents[2]


class _Read(QObject):
    finished = Signal()

    def __init__(self, release: threading.Event) -> None:
        super().__init__()
        self._release = release

    @Slot()
    def run(self) -> None:
        self._release.wait(30)
        self.finished.emit()


class _Window(QObject):
    """The part of ``MainWindow`` the exit uses: its threads' release."""

    def _release_background_threads(self) -> dict[str, int]:
        return thread_lifetime.release_threads_before_destruction(self, wait_ms=50)


def test_a_read_still_running_at_the_close_is_detached_and_counted(qtbot: Any) -> None:
    release = threading.Event()
    window = _Window()
    thread = QThread(window)
    read = _Read(release)
    read.moveToThread(thread)
    read.finished.connect(thread.quit)
    thread_lifetime.start_worker(thread, read)
    try:
        qtbot.waitUntil(thread.isRunning, timeout=5_000)

        assert app_module.finish_background_threads(window) == 1
        assert thread.parent() is None  # deleting the window can no longer reach it
        assert thread_lifetime.running_detached_threads() == 1
    finally:
        release.set()
    qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=10_000)
    # A window without the release (a test double) leaves nothing running.
    assert app_module.finish_background_threads(object()) == 0


def test_the_exit_code_comes_back_when_nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(thread_lifetime, "running_detached_threads", lambda: 0)
    monkeypatch.setattr(
        app_module, "_end_process_now", lambda code: pytest.fail(f"ended the process ({code})")
    )

    assert app_module.end_desktop_process(3) == 3


def test_a_read_still_running_ends_with_the_process(monkeypatch: pytest.MonkeyPatch) -> None:
    ended: list[int] = []

    class _Ended(Exception):
        pass

    def end(code: int) -> None:
        ended.append(code)
        raise _Ended

    monkeypatch.setattr(thread_lifetime, "running_detached_threads", lambda: 1)
    monkeypatch.setattr(app_module, "_end_process_now", end)
    with pytest.raises(_Ended):
        app_module.end_desktop_process(0)
    assert ended == [0]


_SCRIPT = textwrap.dedent(
    """
    import atexit, sys, threading
    atexit.register(lambda: print("teardown ran", flush=True))
    from PySide6.QtCore import QObject, QThread, Slot
    from PySide6.QtWidgets import QApplication
    from beatneat.ui import app as app_module, thread_lifetime

    class Read(QObject):
        @Slot()
        def run(self):
            threading.Event().wait(30)  # a read that outlives the window

    class Window(QObject):
        def _release_background_threads(self):
            return thread_lifetime.release_threads_before_destruction(self, wait_ms=100)

    application = QApplication([])
    window = Window()
    thread = QThread(window)
    read = Read()
    read.moveToThread(thread)
    thread_lifetime.start_worker(thread, read)
    while not thread.isRunning():
        pass
    if sys.argv[1] == "fixed":
        app_module.finish_background_threads(window)
        sys.exit(app_module.end_desktop_process(0))
    sys.exit(0)  # 0.8.36: the window and its running thread went with the interpreter
    """
)


@pytest.mark.parametrize(("mode", "clean"), [("fixed", True), ("before", False)])
def test_the_process_ends_cleanly_with_a_read_running(
    tmp_path: Path, mode: str, clean: bool
) -> None:
    script = tmp_path / "exit_with_read.py"
    script.write_text(_SCRIPT, encoding="utf-8")
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    completed = subprocess.run(
        [sys.executable, str(script), mode],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if clean:
        assert completed.returncode == 0, completed.stderr[-2000:]
        assert "Destroyed while thread" not in completed.stderr
        # Ended at once: no interpreter teardown (where PySide deletes the running thread),
        # and on Windows not through ExitProcess (the Qt libraries' own teardown crashed).
        assert "teardown ran" not in completed.stdout
    else:
        # Windows: 0xC0000409 (Qt's message goes to the debugger output); Linux: SIGABRT.
        assert completed.returncode != 0


@pytest.mark.skipif(sys.platform != "win32", reason="TerminateProcess is Windows' way")
def test_windows_ends_the_process_without_exitprocess(tmp_path: Path) -> None:
    """``os._exit`` would end it through ExitProcess (the Qt libraries' own teardown ran beside
    the read and crashed): TerminateProcess ends it first, so ``os._exit`` is never reached."""

    script = tmp_path / "end_now.py"
    script.write_text(
        "import os, sys\n"
        "from beatneat.ui import app\n"
        "os._exit = lambda code: (print('os._exit reached', flush=True), sys.exit(99))\n"
        "app._end_process_now(7)\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(script)],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 7, completed.stdout + completed.stderr
    assert "os._exit reached" not in completed.stdout
