"""Background loops give way to a read the user asked for (0.8.36, part RB, U-01).

At 300,000 tracks the Library's "Waiting in Review" took 0.7 s alone and 17 s beside the Albums
index build and the Review queue read. While a ``foreground_read`` runs, the loops that call
``pause_for_gui`` pause as they do for a busy GUI thread (the desktop application only).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest

from beatneat.application import gui_yield


class _Idle:
    def __init__(self) -> None:
        self.waits: list[str] = []
        self.flag = True

    def wait(self, _timeout: float) -> bool:
        self.waits.append(threading.current_thread().name)
        return True

    def set(self) -> None:
        self.flag = True

    def clear(self) -> None:
        self.flag = False

    def is_set(self) -> bool:
        return self.flag


@pytest.fixture
def idle(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Idle]:
    stub = _Idle()
    monkeypatch.setattr(gui_yield, "_IDLE", stub)
    monkeypatch.setattr(gui_yield, "WORK_SLICE_SECONDS", 0.0)
    gui_yield.track(-1)  # a GUI thread that is not this one, and idle
    try:
        yield stub
    finally:
        gui_yield.stop_tracking()


def _paused_twice(name: str) -> None:
    def work() -> None:
        gui_yield.pause_for_gui()
        gui_yield.pause_for_gui()

    thread = threading.Thread(target=work, name=name)
    thread.start()
    thread.join(10)


def test_a_background_loop_pauses_only_while_a_foreground_read_runs(idle: Any) -> None:
    _paused_twice("before")
    assert idle.waits == []
    with gui_yield.foreground_read():
        assert not idle.flag
        _paused_twice("during")
        gui_yield.pause_for_gui()  # the reading thread itself never waits
        gui_yield.pause_for_gui()
    assert idle.flag
    _paused_twice("after")
    assert idle.waits == ["during"]


def test_outside_the_desktop_nothing_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _Idle()
    monkeypatch.setattr(gui_yield, "_IDLE", stub)
    gui_yield.stop_tracking()
    with gui_yield.foreground_read():
        _paused_twice("during")
    assert stub.waits == []
