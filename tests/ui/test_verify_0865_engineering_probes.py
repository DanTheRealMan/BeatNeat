"""Last-check probes (0.8.65, Engineering): windows and threads at the worst moment of a close."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtWidgets import QWidget
from tests.ui.test_v0774_background_startup import _backup_folder, _QueueReads, _window
from tests.ui.test_v0865_early_recovery_check import _held_disk, _removal_ready

from beatneat.ui.plugin_manager import BackgroundCalls

_ROOT = Path(__file__).resolve().parents[2]


def _gated(gate: threading.Event) -> Any:
    def call() -> object:
        assert gate.wait(20)
        return {"plugins": []}

    return call


def test_a_parent_that_goes_after_its_dialog_meets_no_stale_guard(qtbot: Any) -> None:
    """A dialog's finished call leaves its guard on the window; the dialog goes first."""

    window = QWidget()
    dialog = QWidget(window)
    calls = BackgroundCalls(dialog)
    answers: list[object] = []
    assert calls.start(lambda: "listed", answers.append, answers.append)
    qtbot.waitUntil(lambda: answers == ["listed"] and not calls.busy, timeout=10_000)
    dialog.deleteLater()
    qtbot.waitUntil(lambda: not shiboken6.isValid(dialog), timeout=10_000)
    with qtbot.captureExceptions() as raised:
        window.deleteLater()
        qtbot.waitUntil(lambda: not shiboken6.isValid(window), timeout=10_000)
        qtbot.wait(20)
    assert raised == []


_EXIT = """
import sys, threading
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import shiboken6
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import backup_controls
from beatneat.ui.app import finish_background_threads
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

how, what, folder = sys.argv[1], sys.argv[2], Path(sys.argv[3])
app = QApplication([])
root = folder / "backups"; root.mkdir()
window = MainWindow(create_session_factory(create_database(folder / "inventory.sqlite3")),
                    user_settings=UserSettings(backup_directory=str(root)),
                    defer_startup_work=True)
window._DESTRUCTION_THREAD_WAIT_MS = 300
window.show()
gate, entered, answers = threading.Event(), threading.Event(), []
def held(*_a):
    entered.set(); gate.wait(15); return (1_000_000, 900_000)
if what == "plugins":
    window.lazy_pages.ensure(Workspace.SETTINGS)
    calls = window.settings_controls.plugins_installed_panel._calls
    while calls.busy: app.processEvents()
    assert calls.start(held, answers.append, answers.append)
else:
    song = folder / "a.mp3"; song.write_bytes(b"audio")
    backup_controls.recovery_disk_space = held
    assert window.backup_controls.early_recovery_capacity_later(
        root, (song,), lambda c, p: answers.append((c, p)))
assert entered.wait(15)
if how == "answer lands during close":
    gate.set()
    import time; time.sleep(0.3)   # the worker has reported; its answer is queued
window.close()
if how == "deferred":
    window.deleteLater()
else:
    finish_background_threads(window)
    shiboken6.delete(window)
for _ in range(30): app.processEvents()
gate.set()
import time
from beatneat.ui import thread_lifetime
# In the event loop itself (it deletes the window): at least a second and a half for a late
# answer; a busy computer needs longer to end the thread.
started, poll = time.monotonic(), QTimer()
def ended():
    waited = time.monotonic() - started
    if waited > 30 or (waited > 1.5 and not thread_lifetime.running_detached_threads()):
        app.quit()
poll.timeout.connect(ended)
poll.start(50)
app.exec()
print("survived", answers, thread_lifetime.running_detached_threads(), flush=True)
import os; os._exit(0)
"""


@pytest.mark.parametrize("what", ["plugins", "free space"])
@pytest.mark.parametrize("how", ["deferred", "direct", "answer lands during close"])
def test_the_window_goes_while_a_call_runs(tmp_path: Path, how: str, what: str) -> None:
    sandbox = tmp_path / "app data"
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    for name in (
        "LOCALAPPDATA",
        "APPDATA",
        "WIN_PD_OVERRIDE_LOCAL_APPDATA",
        "WIN_PD_OVERRIDE_APPDATA",
        "WIN_PD_OVERRIDE_COMMON_APPDATA",
        "WIN_PD_OVERRIDE_PERSONAL",
    ):
        (sandbox / name).mkdir(parents=True)
        environment[name] = str(sandbox / name)
    finished = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", _EXIT, how, what, str(tmp_path)],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert finished.returncode == 0 and "survived [] 0" in finished.stdout, (
        f"exit {finished.returncode:#x}: {finished.stdout[-500:]} {finished.stderr[-2500:]}"
    )
    assert "Traceback" not in finished.stderr, finished.stderr[-2500:]


def test_a_removal_confirmed_by_nothing_after_the_window_closed(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    song = tmp_path / "Lantern Song copy.mp3"
    song.write_bytes(b"audio")
    threads, release = _held_disk(monkeypatch)
    previews: list[str] = []
    controller = _removal_ready(window, song, previews)
    controller._recycle_selected_duplicate_member()
    qtbot.waitUntil(lambda: bool(threads), timeout=10_000)
    window.close()
    release.set()
    qtbot.waitUntil(lambda: not window.backup_controls.early_capacity_reading, timeout=10_000)
    qtbot.wait(50)
    assert previews == [] and song.exists()


def test_what_changes_while_the_writer_state_is_drawn_is_drawn_at_the_next_check(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.test_verify3_0865_server_connection_probes import _Beside

    beside = _Beside(qtbot, tmp_path, monkeypatch, answers=False)
    beside.check()
    real = beside.window.banners.follow_writer

    def another_server_meanwhile(*args: Any, **options: Any) -> None:
        real(*args, **options)
        monkeypatch.setattr(beside.window.banners, "follow_writer", real)
        beside.server.release()
        beside.server = beside.start_server()
        beside.quiet_write()  # the lease learns who writes now, after the banner was drawn

    monkeypatch.setattr(beside.window.banners, "follow_writer", another_server_meanwhile)
    beside.lease.show_database_writer_state()
    beside.check()
