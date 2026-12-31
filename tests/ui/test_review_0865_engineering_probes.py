"""Review probes (0.8.65 Engineering part): Settings > Plugins' calls.

``ui/plugin_manager.BackgroundCalls`` now parents its call's thread to its owner and guards
only the owner's own deferred delete. When the owner goes with its parent (a page or window
that is deleted, which deletes its children directly: no deferred delete reaches the owner),
the running thread is destroyed with it and the process aborts ("QThread: Destroyed while
thread is still running", 0xC0000409). 0.8.64's parentless thread survived the same steps.
Run in a child interpreter, because the abort ends the process.

Synthetic objects and invented files only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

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
