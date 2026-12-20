"""The desktop's idle refresh starts an automatic check-up at most every ten minutes (2026-11-26: a
server restore that kept moving the file clock started one every minute)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QWidget

from beatneat.ui import tools_wiring
from beatneat.ui.tools_wiring import IDLE_CHECKUP_SPACING_SECONDS, ToolsWiring


class _Window(QWidget):
    _defer_startup_work = False

    def __init__(self) -> None:
        super().__init__()
        self.workspace_stack = SimpleNamespace(currentIndex=lambda: -1)

    def _has_active_job(self) -> bool:
        return False


def _wiring(qtbot: Any) -> tuple[ToolsWiring, list[str]]:
    window = _Window()
    qtbot.addWidget(window)
    wiring = ToolsWiring(window)  # type: ignore[arg-type]
    calls: list[str] = []
    wiring.refresh_duplicates_menu = lambda: None  # type: ignore[method-assign]
    wiring.queue_checkup_refresh = lambda: calls.append("queued")  # type: ignore[method-assign]
    return wiring, calls


def test_the_idle_refresh_waits_ten_minutes_after_an_automatic_checkup(qtbot: Any) -> None:
    assert IDLE_CHECKUP_SPACING_SECONDS == 600
    wiring, calls = _wiring(qtbot)
    wiring._idle_checkup()
    assert calls == ["queued"]
    wiring._last_automatic_checkup = time.monotonic()
    wiring._idle_checkup()
    assert calls == ["queued"]
    wiring._last_automatic_checkup = time.monotonic() - IDLE_CHECKUP_SPACING_SECONDS - 1
    wiring._idle_checkup()
    assert calls == ["queued", "queued"]


def test_starting_an_automatic_checkup_records_when(qtbot: Any, monkeypatch: Any) -> None:
    wiring, _calls = _wiring(qtbot)
    started: list[bool] = []
    monkeypatch.setattr(wiring, "_automatic_checkup_enabled", lambda: True)
    monkeypatch.setattr(
        wiring,
        "_library_checkup",
        lambda: SimpleNamespace(start=lambda automatic: started.append(automatic)),
    )
    before = time.monotonic()
    wiring._run_requested_checkup()
    assert started == [True]
    assert wiring._last_automatic_checkup is not None
    assert wiring._last_automatic_checkup >= before
    assert tools_wiring.IDLE_CHECKUP_SPACING_SECONDS == IDLE_CHECKUP_SPACING_SECONDS
