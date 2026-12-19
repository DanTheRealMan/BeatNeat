"""0.8.69: a look that nobody asked for doesn't count as the user's activity.

Review's deferred maintenance waits until the desktop has been quiet for a second and stops when
it isn't. A page that asks every few seconds whether anything is new would keep it from ending.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QObject

from beatneat.application import gui_yield
from beatneat.ui.service_task import TaskRunner


@pytest.mark.parametrize("asked", [True, False])
def test_only_what_was_asked_for_counts_as_activity(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, asked: bool
) -> None:
    monkeypatch.setattr(gui_yield, "_LAST_DESKTOP_ACTIVITY", float("-inf"))
    monkeypatch.setattr(gui_yield, "_DESKTOP_TASKS", 0)
    owner = QObject()
    runner = TaskRunner(owner, asked=asked)
    quiet_meanwhile: list[bool] = []

    with qtbot.waitSignal(runner.succeeded, timeout=10_000):
        runner.start("look", lambda _p: quiet_meanwhile.append(gui_yield.desktop_quiet_for(1.0)))

    assert quiet_meanwhile == [not asked]
    assert gui_yield.desktop_quiet_for(1.0) is (not asked)
