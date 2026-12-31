"""0.8.63: a plan still running when its page closes is waited for briefly, then left to the window.

Closing the window told the BPM and key page and the Audio leveling page to drop their plan's
result, but not to end it: the plan's thread ran on, and after a test file's last test nothing
waited for it. It then reported to a worker Python had already deleted at its exit ("Signal source
has been deleted"), and one run ended with exit code 127.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, cast

import pytest
from PySide6.QtWidgets import QWidget

from beatneat.automation.service import AutomationService
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.service_task import CLOSE_WAIT_MS, TaskRunner
from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench


class _HeldCall:
    """A service call that runs until it is let go."""

    def __init__(self) -> None:
        self.started, self.release = threading.Event(), threading.Event()

    def __call__(self, _progress: object = None) -> dict[str, Any]:
        self.started.set()
        assert self.release.wait(10)
        return {"total": 0, "potential_count": 0}


def _start(runner: TaskRunner, call: _HeldCall) -> Any:
    assert runner.start("plan", call)
    assert call.started.wait(5)
    thread = runner._thread
    assert thread is not None and thread.isRunning()
    return thread


def _tempo_key() -> QWidget:
    return TempoKeyWorkbench(lambda: cast(AutomationService, None))


def _leveling() -> QWidget:
    return LevelingWorkbench(lambda: cast(AutomationService, None))


@pytest.mark.parametrize("build", [_tempo_key, _leveling], ids=["bpm_and_key", "leveling"])
def test_a_plan_about_to_end_has_ended_when_its_page_is_closed(
    qtbot: Any, build: Callable[[], QWidget]
) -> None:
    page = cast(Any, build())
    qtbot.addWidget(page)
    call = _HeldCall()
    thread = _start(page._runner, call)
    delivered: list[object] = []
    page._runner.succeeded.connect(lambda _phase, result: delivered.append(result))

    threading.Timer(0.05, call.release.set).start()
    page.shutdown()

    assert thread.isFinished()
    qtbot.waitUntil(lambda: not page._runner.busy)
    assert delivered == []  # the closed page's result is dropped, as before


@pytest.mark.parametrize("build", [_tempo_key, _leveling], ids=["bpm_and_key", "leveling"])
def test_a_long_plan_holds_the_close_only_briefly(qtbot: Any, build: Callable[[], QWidget]) -> None:
    page = cast(Any, build())
    qtbot.addWidget(page)
    call = _HeldCall()
    thread = _start(page._runner, call)
    try:
        before = time.monotonic()
        page.shutdown()
        waited = time.monotonic() - before
        assert thread.isRunning()  # left to the window's own release
        assert CLOSE_WAIT_MS / 1000 * 0.5 <= waited < CLOSE_WAIT_MS / 1000 + 1
    finally:
        call.release.set()
    qtbot.waitUntil(lambda: not page._runner.busy)  # ended (and its thread deleted)


def test_closing_an_idle_runner_waits_for_nothing(qtbot: Any) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    runner = TaskRunner(owner)
    before = time.monotonic()
    assert runner.close() is True
    assert time.monotonic() - before < 0.1
