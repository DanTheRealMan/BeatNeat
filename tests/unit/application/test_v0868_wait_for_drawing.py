"""0.8.68 (T0868-REPEATS): a read that opening a page starts lets the window draw the page first."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest

from beatneat.application import gui_yield


class _Idle:
    """Stands in for the event that says the window is idle; records how long one waited."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        return True

    def set(self) -> None:
        return None

    def clear(self) -> None:
        return None


@pytest.fixture
def idle(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Idle]:
    stub = _Idle()
    monkeypatch.setattr(gui_yield, "_IDLE", stub)
    try:
        yield stub
    finally:
        gui_yield.stop_tracking()


def _on_a_worker() -> None:
    thread = threading.Thread(target=gui_yield.wait_for_drawing)
    thread.start()
    thread.join(10)
    assert not thread.is_alive()


def test_a_worker_waits_once_for_a_busy_window_and_never_without_end(idle: _Idle) -> None:
    gui_yield.track(threading.get_ident())
    gui_yield.set_gui_busy(True)

    _on_a_worker()

    assert idle.waits == [gui_yield.MAX_DRAWING_SECONDS]


def test_nothing_waits_for_an_idle_window(idle: _Idle) -> None:
    gui_yield.track(threading.get_ident())

    _on_a_worker()

    assert idle.waits == []


def test_nothing_waits_outside_the_desktop_application(idle: _Idle) -> None:
    gui_yield.set_gui_busy(True)

    _on_a_worker()

    assert idle.waits == []


def test_the_windows_own_thread_never_waits_for_itself(idle: _Idle) -> None:
    gui_yield.track(threading.get_ident())
    gui_yield.set_gui_busy(True)

    gui_yield.wait_for_drawing()

    assert idle.waits == []


def test_a_worker_waits_for_what_the_user_just_asked_for(idle: _Idle) -> None:
    gui_yield.track(threading.get_ident())

    with gui_yield.foreground_read():
        _on_a_worker()

    assert idle.waits == [gui_yield.MAX_DRAWING_SECONDS]
