"""A caller can finish before the last item it handed out."""

import os
import time
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.application import parallel_work
from beatneat.application.parallel_work import WorkerPool


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setattr(parallel_work, "IDLE_SECONDS", 0.08, raising=False)
    workers = WorkerPool()
    try:
        yield workers
    finally:
        workers.close()


def _until(condition):
    end = time.monotonic() + 5
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    assert condition()


def test_idle_limit_is_five_minutes():
    assert parallel_work.IDLE_SECONDS == 300


def test_one_job_starts_one_helper_and_the_next_can_restart_it(pool):
    for number in (1, 2):
        start = time.monotonic()
        executor = pool.acquire(16)
        future = executor.submit(os.getpid)
        assert time.monotonic() - start < 0.25
        pid = future.result(timeout=10)
        assert list(executor._processes) == [pid]
        process = executor._processes[pid]
        pool.release(executor)
        _until(lambda process=process: not process.is_alive())
        assert pool.size == 0 and pool.started == number


def test_queued_work_outlives_its_caller_and_a_pause_keeps_the_lease(pool):
    executor = pool.acquire(1)
    waiting = executor.submit(time.sleep, 0.35)
    queued = executor.submit(pow, 2, 8)
    pool.release(executor)
    time.sleep(0.2)
    assert pool.size == 1
    waiting.result(timeout=10)
    assert queued.result(timeout=10) == 256
    assert pool.acquire(1) is executor
    time.sleep(0.2)
    assert pool.size == 1
    assert executor.submit(pow, 3, 2).result(timeout=10) == 9
    pool.release(executor)
    _until(lambda: pool.size == 0)


def test_late_release_and_old_timer_cannot_retire_a_replacement(pool):
    old = pool.acquire(1)
    pool.release(old)
    pool.close()
    assert pool.acquire(1) is None
    pool.reopen()
    current = pool.acquire(1)
    pool.release(old, broken=True)
    time.sleep(0.2)
    assert pool._users == 1
    assert pool.acquire(1) is current
    pool.release(current)
    pool.release(current)
    _until(lambda: pool.size == 0)


@pytest.mark.parametrize("warm", [False, True])
def test_browser_read_returns_its_lease_even_on_failure(monkeypatch, warm):
    from beatneat.automation.browser_review import projection

    pool = Mock()
    monkeypatch.setattr(projection, "READ_WORKERS", pool)
    model = projection.ReviewReadModel(
        SimpleNamespace(paths=SimpleNamespace(database_path="sample.sqlite3")),
        settings=Mock(),
        refs=Mock(),
        revision=Mock(),
        reads=Mock(),
    )
    model._offload = True
    model._roots = ()
    executor = pool.acquire.return_value
    executor.submit.return_value = Future()
    executor.submit.return_value.set_result("ready")
    if warm:
        model.warm_workers()
    else:
        executor.submit.side_effect = ValueError("unavailable")
        with pytest.raises(ValueError, match="unavailable"):
            model._remote("read")
    pool.release.assert_called_once_with(executor)
