"""The genre worker process and the window closing (review finding 6, T0995).

Closing the window while Analytics warms the genre worker must never leave a worker process
started after the close, a broken pool is retired, and no read falls back into the closed
window's process.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from typing import Any, ClassVar

import pytest

from beatneat.application import parallel_work
from beatneat.application.genre_history import reads


class FakeExecutor:
    """A process pool that starts nothing: it records itself and answers or breaks."""

    made: ClassVar[list[FakeExecutor]] = []
    submit_breaks: ClassVar[bool] = False
    result_breaks: ClassVar[bool] = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.shut = False
        FakeExecutor.made.append(self)

    def submit(self, function: Any, *args: Any, **kwargs: Any) -> Future[Any]:
        if FakeExecutor.submit_breaks:
            raise BrokenProcessPool("the worker died")
        future: Future[Any] = Future()
        if FakeExecutor.result_breaks:
            future.set_exception(BrokenProcessPool("the worker died"))
        else:
            future.set_result("from the worker")
        return future

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        self.shut = True


@pytest.fixture
def fake_pool(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    FakeExecutor.made = []
    FakeExecutor.submit_breaks = False
    FakeExecutor.result_breaks = False
    monkeypatch.setattr(parallel_work, "ProcessPoolExecutor", FakeExecutor)
    monkeypatch.setattr(reads, "_database_for_worker", lambda factory: "library.sqlite3")
    monkeypatch.setattr(reads, "_worker_read", lambda *args: "read here")
    reads.shutdown_worker(wait_seconds=0.1)
    reads.reopen_worker()
    try:
        yield
    finally:
        reads.shutdown_worker(wait_seconds=0.1)
        reads.reopen_worker()


def test_closing_while_warming_never_starts_a_worker_afterwards(
    fake_pool: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    counting = threading.Event()
    go_on = threading.Event()

    def slow_database(factory: object) -> str:
        counting.set()  # finding the database and counting its rows...
        go_on.wait(5)
        return "library.sqlite3"

    monkeypatch.setattr(reads, "_database_for_worker", slow_database)
    thread = reads.start_warm_worker(object())
    assert thread is not None and counting.wait(5)
    reads.close_worker(wait_seconds=0.2)  # ...while the window closes
    go_on.set()
    thread.join(5)
    assert not thread.is_alive()
    assert FakeExecutor.made == []  # no worker after the close
    assert reads.GENRE_POOL.acquire(1) is None
    assert reads.start_warm_worker(object()) is None
    with pytest.raises(reads.GenreReadsClosed):
        reads.in_worker("read_series", object())


def test_a_closed_window_reads_nothing_in_its_own_process(fake_pool: None) -> None:
    reads.close_worker(wait_seconds=0.1)
    with pytest.raises(reads.GenreReadsClosed):
        reads.in_worker("read_series", object())
    reads.reopen_worker()  # a new window
    assert reads.in_worker("read_series", object()) == "from the worker"


@pytest.mark.parametrize("where", ["submit", "result"])
def test_a_broken_pool_is_retired_and_the_read_made_here(fake_pool: None, where: str) -> None:
    FakeExecutor.submit_breaks = where == "submit"
    FakeExecutor.result_breaks = where == "result"
    assert reads.in_worker("read_series", object()) == "read here"
    broken = FakeExecutor.made[-1]
    assert broken.shut and reads.GENRE_POOL._executor is None
    FakeExecutor.submit_breaks = FakeExecutor.result_breaks = False
    assert reads.in_worker("read_series", object()) == "from the worker"
    assert FakeExecutor.made[-1] is not broken  # a fresh pool, not the broken one
