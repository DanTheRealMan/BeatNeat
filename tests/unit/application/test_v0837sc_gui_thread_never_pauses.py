"""0.8.37 (part SC, U-01): the GUI thread never pauses in ``pause_for_gui``.

``gui_yield.pause_for_gui`` lets a background loop wait while the GUI thread is busy or while a
read the user asked for runs (``foreground_read``, 0.8.36). The GUI thread itself was exempt from
the first and not from the second: a loop it ran (the Review queue's display) waited 25 ms a turn
while a Library page was read, and the window stood still for up to 1.2 s at 300,000 tracks.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from tests.unit.application.test_v0836b_foreground_reads import _Idle

from beatneat.application import gui_yield


@pytest.fixture
def idle(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Idle]:
    stub = _Idle()
    monkeypatch.setattr(gui_yield, "_IDLE", stub)
    monkeypatch.setattr(gui_yield, "WORK_SLICE_SECONDS", 0.0)
    gui_yield.track(threading.get_ident())  # this thread is the GUI thread
    try:
        yield stub
    finally:
        gui_yield.stop_tracking()


def _background_pauses() -> None:
    def work() -> None:
        gui_yield.pause_for_gui()
        gui_yield.pause_for_gui()

    thread = threading.Thread(target=work, name="background")
    thread.start()
    thread.join(10)


def test_the_gui_thread_never_waits_for_a_foreground_read(idle: _Idle) -> None:
    started = threading.Event()
    finish = threading.Event()

    def read() -> None:
        with gui_yield.foreground_read():
            started.set()
            finish.wait(10)

    reader = threading.Thread(target=read, name="library page")
    reader.start()
    try:
        assert started.wait(10)
        gui_yield.pause_for_gui()  # the GUI thread: never waits
        gui_yield.pause_for_gui()
        gui_yield.set_gui_busy(True)
        gui_yield.pause_for_gui()
        gui_yield.set_gui_busy(False)
        assert idle.waits == []
        _background_pauses()  # another background loop still gives way to the read
        assert idle.waits == ["background"]
    finally:
        finish.set()
        reader.join(10)
