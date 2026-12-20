"""0.7.57: planning reads run in bounded parallel lanes and are used in the files' order."""

from __future__ import annotations

import contextlib
import threading
import time
from typing import Any

import pytest

from beatneat.application.batch_reads import PLAN_READ_WORKERS, ordered_reads


def test_results_come_in_order_whatever_order_the_reads_finish() -> None:
    def slow_first(value: int) -> int:
        time.sleep(0.02 if value % 3 == 0 else 0.0)
        return value * 10

    assert list(ordered_reads(slow_first, list(range(40)), workers=4)) == [
        value * 10 for value in range(40)
    ]


def test_reads_overlap_but_never_exceed_the_bound() -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    def read(value: int) -> int:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        return value

    assert list(ordered_reads(read, list(range(32)), workers=4)) == list(range(32))
    assert 1 < peak <= 4
    assert PLAN_READ_WORKERS == 8


def test_the_first_failing_item_in_order_raises() -> None:
    def read(value: int) -> int:
        if value in {3, 7}:
            time.sleep(0.01 if value == 3 else 0.0)
            raise ValueError(f"item {value}")
        return value

    seen: list[int] = []
    with pytest.raises(ValueError, match="item 3"):
        for value in ordered_reads(read, list(range(10)), workers=4):
            seen.append(value)
    assert seen == [0, 1, 2]


def test_a_consumer_that_stops_leaves_the_rest_unread() -> None:
    started: list[int] = []
    lock = threading.Lock()

    def read(value: int) -> int:
        with lock:
            started.append(value)
        return value

    taken: list[int] = []
    with contextlib.closing(ordered_reads(read, list(range(1_000)), workers=4)) as values:
        for value in values:
            taken.append(value)
            if len(taken) == 5:
                break
    assert taken == [0, 1, 2, 3, 4]
    # Read-ahead is bounded: at most two windows of the lanes beyond what was taken.
    assert len(started) <= 5 + 2 * 4


def test_one_lane_reads_serially_in_the_callers_thread() -> None:
    threads: set[int] = set()

    def read(value: int) -> int:
        threads.add(threading.get_ident())
        return value

    assert list(ordered_reads(read, [1, 2, 3], workers=1)) == [1, 2, 3]
    assert threads == {threading.get_ident()}


@pytest.mark.parametrize("workers", [1, 4])
def test_no_item_is_started_when_stop_is_true_from_the_start(workers: int) -> None:
    """0.8.64 (T1017): a comparison paused (the window closed) before its groups started
    starts none. The parallel path filled its read-ahead (``2 * workers`` items) before its
    first look at ``stop``; the serial path looked before its first item."""

    visited: list[int] = []

    def visit(item: int) -> int:
        visited.append(item)
        return item

    assert list(ordered_reads(visit, list(range(12)), workers=workers, stop=lambda: True)) == []
    assert visited == []


def test_a_stop_set_while_reads_wait_for_a_lane_starts_none_of_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.8.64 (T1017b): four lanes read items 0-3 and items 4-7 wait for a lane. A stop set
    then (a Pause) starts none of the waiting ones: only 0-3 are read and yielded. They were
    submitted already, and each lane read its next one when it was free."""

    from concurrent.futures import Future, ThreadPoolExecutor

    from beatneat.application import batch_reads

    wait_s = 20.0
    entered = threading.Barrier(5)
    release = threading.Event()
    consumer_waiting = threading.Event()
    stop = threading.Event()
    visited: list[int] = []

    class ObservablePool(ThreadPoolExecutor):
        def submit(self, function: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            future = super().submit(function, *args, **kwargs)
            result = future.result

            def wait_for_result(timeout: float | None = None) -> Any:
                consumer_waiting.set()
                return result(timeout)

            future.result = wait_for_result  # type: ignore[method-assign]
            return future

    def read(value: int) -> int:
        visited.append(value)
        if value < 4:
            entered.wait(wait_s)
            assert release.wait(wait_s)
        return value

    monkeypatch.setattr(batch_reads, "ThreadPoolExecutor", ObservablePool)
    with ThreadPoolExecutor(max_workers=1) as caller:
        result = caller.submit(
            lambda: list(ordered_reads(read, list(range(12)), workers=4, stop=stop.is_set))
        )
        try:
            assert consumer_waiting.wait(wait_s)
            entered.wait(wait_s)
            assert sorted(visited) == [0, 1, 2, 3]
            stop.set()
        finally:
            release.set()
        assert result.result(timeout=wait_s) == [0, 1, 2, 3], visited
    assert sorted(visited) == [0, 1, 2, 3]


@pytest.mark.parametrize("workers", [1, 4])
def test_a_stop_set_by_an_item_starts_no_later_item(
    workers: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Items read at once as they are submitted: item 1 sets the stop, and nothing after it is
    read (the read-ahead's own check, 91dc6819e)."""

    from concurrent.futures import Future

    from beatneat.application import batch_reads

    class InlinePool:
        def __init__(self, **_options: Any) -> None:
            pass

        def __enter__(self) -> InlinePool:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

        def submit(self, read: Any, value: int) -> Future[int]:
            future: Future[int] = Future()
            future.set_result(read(value))
            return future

    stop = threading.Event()
    visited: list[int] = []

    def read(value: int) -> int:
        visited.append(value)
        if value == 1:
            stop.set()
        return value

    monkeypatch.setattr(batch_reads, "ThreadPoolExecutor", InlinePool)
    assert list(ordered_reads(read, list(range(16)), workers=workers, stop=stop.is_set)) == [0, 1]
    assert visited == [0, 1]


def test_one_lane_looks_at_stop_after_waiting_for_the_gui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.8.64 (T1017c): the one-lane loop waits for a busy GUI thread before each item, then
    looks at ``stop()``, as each lane of the parallel path does: a Pause set during that wait
    started the item anyway (one more group)."""

    from beatneat.application import gui_yield

    stop = threading.Event()
    visited: list[int] = []

    def read(value: int) -> int:
        visited.append(value)
        return value

    monkeypatch.setattr(gui_yield, "pause_for_gui", stop.set)
    assert list(ordered_reads(read, [0, 1, 2], workers=1, stop=stop.is_set)) == []
    assert visited == []


def test_a_higher_item_read_before_a_pause_is_not_yielded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.8.64 (T1017c): with two lanes, item 1 can be read while item 0 waits for the GUI; a
    Pause then stops item 0. Nothing is yielded (the items yielded are always the ones from the
    first in order with none missing), so a caller that continues from its first missing item
    reads item 1 again."""

    from concurrent.futures import Future, ThreadPoolExecutor

    from beatneat.application import batch_reads, gui_yield

    wait_s = 20.0
    first_waiting = threading.Event()
    let_first_go = threading.Event()
    second_read = threading.Event()
    stop = threading.Event()
    lock = threading.Lock()
    visited: list[int] = []

    def gui_wait() -> None:
        with lock:
            first = not first_waiting.is_set()
            first_waiting.set()
        if first:
            assert let_first_go.wait(wait_s)

    def read(value: int) -> int:
        visited.append(value)
        if value == 1:
            stop.set()
            second_read.set()
        return value

    class FirstWaitsFirst(ThreadPoolExecutor):
        def submit(self, function: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            future = super().submit(function, *args, **kwargs)
            if args == (0,):
                assert first_waiting.wait(wait_s)
            return future

    monkeypatch.setattr(batch_reads, "ThreadPoolExecutor", FirstWaitsFirst)
    monkeypatch.setattr(gui_yield, "pause_for_gui", gui_wait)
    with ThreadPoolExecutor(max_workers=1) as caller:
        result = caller.submit(
            lambda: list(ordered_reads(read, list(range(8)), workers=2, stop=stop.is_set))
        )
        try:
            assert second_read.wait(wait_s)
        finally:
            let_first_go.set()
        assert result.result(timeout=wait_s) == []
    assert visited == [1]
