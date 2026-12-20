"""0.8.58: no child process of the desktop needs Qt's GUI.

Qt showed the message box "no Qt platform plugin could be initialized", titled "python",
while scrolling Review. Qt names that box after the program (``python`` for python.exe); the
desktop is pythonw.exe and so is every child it starts, so the box was not the desktop's. Qt
shows it only for a program with no console that constructs a ``QGuiApplication`` whose
platform plugin does not start: the installer's Qt check (``installer/bridge.py``, started with
no window) run by an installer end-to-end test at those minutes waited on it, and ended with
0xC0000409 once it was dismissed. See the changelog's "Review fixes".

These tests start each kind of child the desktop starts in a fresh interpreter whose
``QT_QPA_PLATFORM`` names no platform: a child that constructed a ``QGuiApplication`` (or a
``QApplication``) would end at once. Each must still succeed, with no Qt application and no Qt
widgets loaded:

* the spawned worker processes (``application/parallel_work``: the Review queue's path kinds,
  the queue read, the audits, the scans; the worker imports each module its work lives in);
* the recovery-folder walk (``python -m beatneat recovery-walk-worker``);
* a standalone import of the shared automation service.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import parallel_work, recovery_capacity

INVALID_PLATFORM = "mp3-cleaner-no-such-platform"
REPOSITORY = Path(__file__).resolve().parents[3]
# Every module whose functions the desktop and the servers hand to worker processes
# (``ordered_map`` and ``worker_reads.read_in_worker``); a worker imports it to run its work.
WORKER_MODULES = (
    "beatneat.db.review_repository",
    "beatneat.application.review_queue_paths",
    "beatneat.application.audio_quality",
    "beatneat.application.content_classes",
    "beatneat.application.credits_audit",
    "beatneat.application.release_id_audit",
    "beatneat.application.scan_service",
    "beatneat.application.album_index",
    "beatneat.application.album_spelling",
    "beatneat.application.credit_spelling",
    "beatneat.application.over_long_paths",
    "beatneat.application.worker_reads",
    "beatneat.automation.approved_contradiction_operations",
    "beatneat.automation.audio_quality_runs",
    "beatneat.automation.cover_facts_runs",
    "beatneat.automation.decode_verify_runs",
    "beatneat.automation.lossy_origin_operations",
    "beatneat.automation.plex_playlist_tag_reads",
    "beatneat.automation.tempo_key_batch",
    "beatneat.automation.tranche_overlap",
)


def worker_qt_state(_item: int) -> tuple[bool, bool, bool]:
    """In a worker: whether it is one, whether a Qt application exists, whether Qt's widgets are
    loaded, after importing every module the application's worker work lives in."""

    for name in WORKER_MODULES:
        importlib.import_module(name)
    application = False
    if "PySide6.QtCore" in sys.modules:
        from PySide6.QtCore import QCoreApplication

        application = QCoreApplication.instance() is not None
    return parallel_work.in_worker_process(), application, "PySide6.QtWidgets" in sys.modules


def _environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment["QT_QPA_PLATFORM"] = INVALID_PLATFORM
    environment[parallel_work.CAP_ENVIRONMENT] = "2"
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(REPOSITORY), environment.get("PYTHONPATH", "")) if part
    )
    return environment


def _fresh_interpreter(code: str, *, timeout: float = 300) -> dict[str, Any]:
    """Run ``code`` in a new interpreter (the invalid platform); its last line, as JSON."""

    options: dict[str, Any] = {}
    if sys.platform == "win32":
        # A hidden console of its own: a Qt failure ends the child at once (with no console
        # Qt shows its message box first and waits for a click).
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        options = {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": info}
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPOSITORY,
        env=_environment(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        **options,
    )
    assert completed.returncode == 0, (completed.returncode, completed.stderr[-3_000:])
    assert "Qt platform plugin" not in completed.stderr
    return dict(json.loads(completed.stdout.strip().splitlines()[-1]))


_SPAWNED_WORKERS = r"""
import json
from pathlib import Path
from beatneat.application import parallel_work
from beatneat.application.review_queue_paths import PARALLEL_ROWS, path_change_kinds
from beatneat.application.review_queue_paths import review_item_path_change_kind
from beatneat.config import UserSettings
from tests.unit.application.test_v0836ra_review_queue_paths import _item
from tests.unit.application.test_v0858_children_without_qt import worker_qt_state

if __name__ == "__main__":
    stats = parallel_work.ParallelStats()
    states = list(
        parallel_work.ordered_map(
            worker_qt_state, list(range(8)), processes=2, chunk_size=1, minimum_items=2,
            stats=stats,
        )
    )
    root = Path("C:/Library" if __import__("sys").platform == "win32" else "/library")
    items = [_item(root / "Artist" / f"{n:05d}.mp3", n) for n in range(PARALLEL_ROWS)]
    settings = UserSettings()
    kinds = path_change_kinds(items, settings=settings, roots=(root,), processes=2)
    serial = [
        review_item_path_change_kind(item, settings=settings, available_roots=(root,))
        for item in items
    ]
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    from PySide6.QtCore import QCoreApplication
    print(json.dumps({
        "states": states,
        "in_workers": stats.items_in_workers,
        "kinds_match": kinds == serial,
        "parent_application": QCoreApplication.instance() is not None,
    }))
"""


def test_spawned_workers_never_make_a_qt_application() -> None:
    outcome = _fresh_interpreter(_SPAWNED_WORKERS)
    assert outcome["in_workers"] == 8, "the work ran in worker processes"
    # Every worker: a worker, no Qt application, no Qt widgets, the invalid platform unharmed.
    assert outcome["states"] == [[True, False, False]] * 8
    assert outcome["kinds_match"] is True
    assert outcome["parent_application"] is False


_AUTOMATION_IMPORT = r"""
import json, sys
import beatneat.automation.service
from PySide6.QtCore import QCoreApplication
print(json.dumps({
    "application": QCoreApplication.instance() is not None,
    "widgets": "PySide6.QtWidgets" in sys.modules,
    "gui": "PySide6.QtGui" in sys.modules,
}))
"""


def test_importing_the_automation_service_needs_no_qt_gui() -> None:
    outcome = _fresh_interpreter(_AUTOMATION_IMPORT)
    assert outcome == {"application": False, "widgets": False, "gui": False}


def test_the_recovery_walk_child_runs_with_an_invalid_qt_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    (root / "batch").mkdir(parents=True)
    (root / "batch" / "one.mp3").write_bytes(b"x" * 10)
    (root / "two.mp3").write_bytes(b"y" * 5)
    monkeypatch.setenv("QT_QPA_PLATFORM", INVALID_PLATFORM)
    deadline = time.monotonic() + 120
    counted = recovery_capacity._walk_in_child_process(root, lambda: time.monotonic() > deadline)
    assert counted == (2, 15), "the child answered (None: it could not run)"


_WALK_IMPORTS = r"""
import json, runpy, sys
sys.argv = ["beatneat", "recovery-walk-worker", "--help"]
try:
    runpy.run_module("beatneat", run_name="__main__", alter_sys=True)
except SystemExit:
    pass
from beatneat import cli  # the command line the child runs
from beatneat.application import recovery_capacity, smb_validation  # their two commands
print(json.dumps({"qt": sorted(name for name in sys.modules if name.startswith("PySide6"))}))
"""


def test_the_command_line_children_load_no_qt() -> None:
    """``python -m beatneat`` children (the recovery walk, the SMB probe) import no Qt."""

    assert _fresh_interpreter(_WALK_IMPORTS) == {"qt": []}
