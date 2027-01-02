"""0.9.13: an automatic check-up starts in a quiet moment, not inside the opening of a tool.

It started 25 ms after Tools or one of its checks opened. It read the settings and the library
beside the rows that were just being built, and its job strip laid the whole window out twice. On
a library of 200,000 songs these openings stood still for up to a quarter of a second."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget

from beatneat.application import gui_yield
from beatneat.ui import tools_wiring
from beatneat.ui.tools_wiring import ToolsWiring


class _Window(QWidget):
    _defer_startup_work = False

    def _has_active_job(self) -> bool:
        return False


@pytest.fixture
def wiring(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[ToolsWiring, list[float]]:
    window = _Window()
    qtbot.addWidget(window)
    made = ToolsWiring(window)  # type: ignore[arg-type]
    started: list[float] = []
    monkeypatch.setattr(made, "_automatic_checkup_enabled", lambda: True)
    job = SimpleNamespace(start=lambda automatic: started.append(time.monotonic()))
    monkeypatch.setattr(made, "_library_checkup", lambda: job)
    monkeypatch.setattr(tools_wiring, "CHECKUP_QUIET_SECONDS", 0.4, raising=False)
    monkeypatch.setattr(tools_wiring, "CHECKUP_LOOK_MS", 50, raising=False)
    return made, started


def test_it_waits_while_the_window_is_used(
    qtbot: Any, wiring: tuple[ToolsWiring, list[float]]
) -> None:
    made, started = wiring
    gui_yield.note_desktop_activity()  # the click that opens the tool
    made.queue_checkup_refresh()
    for _click in range(5):
        qtbot.wait(150)
        gui_yield.note_desktop_activity()
        assert not started, "inside the opening"
    used = time.monotonic()
    qtbot.waitUntil(lambda: bool(started), timeout=10_000)
    assert started[0] - used >= 0.35


def test_it_does_not_wait_for_ever(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, wiring: tuple[ToolsWiring, list[float]]
) -> None:
    made, started = wiring
    monkeypatch.setattr(tools_wiring, "CHECKUP_WAIT_SECONDS", 1.0, raising=False)
    monkeypatch.setattr(gui_yield, "desktop_quiet_for", lambda _seconds: False)
    monkeypatch.setattr(tools_wiring, "desktop_quiet_for", lambda _seconds: False, raising=False)
    asked = time.monotonic()
    made.queue_checkup_refresh()
    qtbot.wait(300)
    made.queue_checkup_refresh()  # another tool opened: the first request still counts
    assert not started
    qtbot.waitUntil(lambda: bool(started), timeout=10_000)
    assert 0.9 <= started[0] - asked < 8
    assert len(started) == 1
