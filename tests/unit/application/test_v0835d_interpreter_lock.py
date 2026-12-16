"""0.8.35 (part QD): the automation servers answer while operations run Python
(``application/interpreter_lock``).

The servers take the desktop's 1 ms switch interval and 1 ms timer resolution, and ask Windows 11
to keep that resolution although they have no visible window (without it the request changed
nothing: a ``/health`` median of 78 ms beside a Python-heavy audit, 6 ms with it).
"""

from __future__ import annotations

import gc
import sys
import weakref
from typing import Any

import pytest

from beatneat.application import interpreter_lock
from beatneat.application.interpreter_lock import (
    FINE_TIMER_MS,
    SWITCH_INTERVAL_SECONDS,
    answer_while_working,
    freeze_start_up_objects,
    request_fine_timer,
)


class _Winmm:
    def __init__(self, result: int = 0) -> None:
        self.calls: list[tuple[str, int]] = []
        self.result = result

    def timeBeginPeriod(self, period: int) -> int:
        self.calls.append(("begin", period))
        return self.result

    def timeEndPeriod(self, period: int) -> int:
        self.calls.append(("end", period))
        return 0


def test_the_fine_timer_is_kept_while_hidden_and_given_back() -> None:
    winmm = _Winmm()
    kept: list[bool] = []
    restore = request_fine_timer(
        platform="win32", winmm=winmm, keep_when_hidden=lambda: kept.append(True) or True
    )
    assert kept == [True]
    assert winmm.calls == [("begin", FINE_TIMER_MS)]
    restore()
    assert winmm.calls[-1] == ("end", FINE_TIMER_MS)


def test_a_refused_timer_or_another_platform_asks_nothing_back() -> None:
    winmm = _Winmm(result=97)
    request_fine_timer(platform="win32", winmm=winmm, keep_when_hidden=lambda: False)()
    assert winmm.calls == [("begin", FINE_TIMER_MS)]
    other = _Winmm()
    request_fine_timer(platform="linux", winmm=other)()
    assert other.calls == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' power throttling")
def test_windows_accepts_the_request_to_keep_the_resolution() -> None:
    assert interpreter_lock.keep_timer_resolution_when_hidden() is True


def test_a_failing_kernel_call_is_not_an_error() -> None:
    class Broken:
        def __getattr__(self, name: str) -> Any:
            raise AttributeError(name)

    assert interpreter_lock.keep_timer_resolution_when_hidden(kernel32=Broken()) is False


def test_answer_while_working_sets_and_restores_the_switch_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(interpreter_lock, "request_fine_timer", lambda: lambda: None)
    previous = sys.getswitchinterval()
    restore = answer_while_working()
    try:
        assert sys.getswitchinterval() == pytest.approx(SWITCH_INTERVAL_SECONDS)
    finally:
        restore()
    assert sys.getswitchinterval() == pytest.approx(previous)


def test_the_start_up_objects_are_not_walked_and_cycles_made_later_are_still_freed() -> None:
    class Cycle:
        def __init__(self) -> None:
            self.myself = self

    made_before: list[object] = [object()]
    garbage = weakref.ref(Cycle())
    collector = (gc.isenabled(), gc.get_threshold())
    try:
        freeze_start_up_objects()
        assert garbage() is None  # freed, not kept for good
        assert not any(item is made_before for item in gc.get_objects())
        assert (gc.isenabled(), gc.get_threshold()) == collector
        later = weakref.ref(Cycle())
        gc.collect()
        assert later() is None
    finally:
        gc.unfreeze()
