"""0.8.65: the cover facts refresher leaves no thread behind.

``automation/cover_facts_at_write.CoverFactsRefresher`` started a worker thread at its first
request and kept it waiting for the next request until ``stop``: every automation service or
window that was never closed left one (nine in one test lane), and the thread kept the refresher
and its owner's callbacks alive. The worker now ends once nothing is asked for, a request it did
not see starts the next one, and ``stop`` joins it.

No database: the setting is ``skip``, or the process may not write, so a pass reads nothing.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from beatneat.automation.cover_facts_at_write import CoverFactsRefresher

_WAIT_S = 10


def _no_factory() -> Any:
    raise AssertionError("a pass that reads nothing opens no database")


def _refresher(
    name: str, *, setting: str = "skip", may_write: Callable[[], bool] = lambda: True
) -> CoverFactsRefresher:
    return CoverFactsRefresher(
        _no_factory,
        settings=lambda: SimpleNamespace(cover_facts_at_write=setting),
        writes_running=lambda: False,
        may_write=may_write,
        name=name,
    )


def _threads(name: str) -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == name]


def _still_alive(name: str) -> list[threading.Thread]:
    """The threads called ``name`` still alive after up to ``_WAIT_S`` in all for them to end."""

    deadline = time.monotonic() + _WAIT_S
    for thread in _threads(name):
        thread.join(max(0.0, deadline - time.monotonic()))
    return _threads(name)


def test_refreshers_never_stopped_leave_no_thread_once_their_reads_ended() -> None:
    name = "test-cover-facts-never-stopped"
    threads_before = threading.active_count()
    assert _threads(name) == []
    # Nine owners (services or windows) that each asked for a read and were never closed.
    refreshers = [_refresher(name) for _number in range(9)]
    try:
        for refresher in refreshers:
            refresher.request()
        for refresher in refreshers:
            assert refresher.wait_idle(_WAIT_S)
            assert refresher.passes == 1

        assert _still_alive(name) == []
        assert threading.active_count() <= threads_before
    finally:
        for refresher in refreshers:
            refresher.stop()


def test_a_request_during_a_pass_gets_a_pass_of_its_own() -> None:
    name = "test-cover-facts-request-during-pass"
    entered = threading.Event()
    gate = threading.Event()
    asked: list[int] = []

    def may_write() -> bool:
        asked.append(len(asked))
        if len(asked) == 1:
            entered.set()
            assert gate.wait(_WAIT_S), "the test never opened the gate"
        return False

    refresher = _refresher(name, setting="record", may_write=may_write)
    try:
        refresher.request()
        assert entered.wait(_WAIT_S)
        refresher.request()  # another write ended while the first pass runs
        gate.set()
        assert refresher.wait_idle(_WAIT_S)

        assert refresher.passes == 2
        assert _still_alive(name) == []
    finally:
        gate.set()
        refresher.stop()


def test_requests_one_after_another_each_get_a_pass() -> None:
    """Each request after the worker ended starts a new one; none is lost on the way."""

    name = "test-cover-facts-one-after-another"
    refresher = _refresher(name)
    try:
        for number in range(1, 51):
            refresher.request()
            assert refresher.wait_idle(_WAIT_S)
            assert refresher.passes == number
        assert _still_alive(name) == []
    finally:
        refresher.stop()


def test_stop_joins_a_running_pass_and_a_later_request_starts_nothing() -> None:
    name = "test-cover-facts-stop"
    entered = threading.Event()
    gate = threading.Event()

    def may_write() -> bool:
        entered.set()
        assert gate.wait(_WAIT_S), "the test never opened the gate"
        return False

    refresher = _refresher(name, setting="record", may_write=may_write)
    refresher.request()
    assert entered.wait(_WAIT_S)
    stopper = threading.Thread(target=refresher.stop, name="test-cover-facts-stopper")
    stopper.start()
    gate.set()
    stopper.join(_WAIT_S)
    assert not stopper.is_alive()

    # stop returned only once the worker had ended.
    assert _threads(name) == []
    refresher.request()
    assert _threads(name) == []
    assert not refresher.running
