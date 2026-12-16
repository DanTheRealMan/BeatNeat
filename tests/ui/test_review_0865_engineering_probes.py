"""Review probes (0.8.65 Engineering part): Settings > Plugins' calls and the early recovery check.

1. ``ui/plugin_manager.BackgroundCalls`` now parents its call's thread to its owner and guards
   only the owner's own deferred delete. When the owner goes with its parent (a page or window
   that is deleted, which deletes its children directly: no deferred delete reaches the owner),
   the running thread is destroyed with it and the process aborts ("QThread: Destroyed while
   thread is still running", 0xC0000409). 0.8.64's parentless thread survived the same steps.
   Run in a child interpreter, because the abort ends the process.
2. The early recovery check now catches only what the background read raises. The judgement on
   the window's thread (``_early_assessment``) was inside 0.8.64's ``try``: a ``ValueError`` from
   it was recorded as "Recovery capacity could not be verified"; now it escapes the slot and the
   click ends with "Checking the recovery folder's free space…" and nothing else.

Synthetic objects and invented files only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0774_background_startup import _backup_folder, _QueueReads, _window
from tests.ui.test_v0865_early_recovery_check import _removal_ready

from beatneat.ui import backup_controls

_ROOT = Path(__file__).resolve().parents[2]

_OWNER_GOES_WITH_ITS_PARENT = """
import threading
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from beatneat.ui.plugin_manager import BackgroundCalls

app = QApplication.instance() or QApplication([])
page = QWidget()           # a container without a guard of its own
owner = QWidget(page)      # the plugins panel's widget, the calls' owner
calls = BackgroundCalls(owner)
gate = threading.Event()
answers = []
assert calls.start(lambda: gate.wait(5) and "listed", answers.append, answers.append)
page.deleteLater()         # the container goes while the list call runs
QTimer.singleShot(200, gate.set)
QTimer.singleShot(1500, app.quit)
app.exec()
print("survived", answers, flush=True)
"""


def test_probe_a_call_s_owner_deleted_with_its_parent_does_not_end_the_process() -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    finished = subprocess.run(  # nosec B603 - fixed arguments, no shell
        [sys.executable, "-X", "utf8", "-c", _OWNER_GOES_WITH_ITS_PARENT],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert finished.returncode == 0 and "survived" in finished.stdout, (
        f"exit {finished.returncode:#x}: {finished.stderr[-1500:]}"
    )


def test_probe_an_early_check_that_cannot_be_judged_is_refused_in_words(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    song = tmp_path / "Lantern Song copy.mp3"
    song.write_bytes(b"audio")
    monkeypatch.setattr(backup_controls, "recovery_disk_space", lambda _root: (1_000_000, 900_000))

    def unjudgeable(*_args: object, **_options: object) -> Any:
        raise ValueError("Minimum free disk percentage must be between 0 and 50.")

    monkeypatch.setattr(backup_controls, "evaluate_recovery_capacity", unjudgeable)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "beatneat.ui.look_alikes_controller.QMessageBox.warning",
        lambda _parent, title, message: warnings.append((title, message)),
    )
    previews: list[str] = []
    controller = _removal_ready(window, song, previews)

    controller._recycle_selected_duplicate_member()

    qtbot.waitUntil(lambda: not window.backup_controls.early_capacity_reading, timeout=10_000)
    qtbot.wait(100)
    assert previews == []
    assert warnings and warnings[0][0] == "Recovery capacity could not be verified", (
        controller.duplicate_status_label.text()
    )
