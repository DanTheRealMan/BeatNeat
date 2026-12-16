"""0.8.35 (part QD): the shared parallel layer (``application/parallel_work``).

Worker processes compute per-item work in chunks and hand the results back in the items' order;
an item's exception is raised in its turn. An interrupted pool gets one retry before unfinished
items run in private processes. Workers run below normal priority and none is left behind.
The tests use one or two workers.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import parallel_work
from beatneat.application.parallel_work import (
    AUTOMATIC,
    ParallelStats,
    WorkerPool,
    automatic_worker_processes,
    chunk_size_for,
    file_read_processes,
    ordered_map,
    read_lanes,
    worker_processes,
)

# -- module-level work, importable by a spawned worker -------------------------------------------


def _square_text(value: int) -> str:
    return f"{value}:{value * value}"


def _fails_on_seven(value: int) -> int:
    if value == 7:
        raise ValueError(f"item {value} refused")
    return value * 3


def _read_or_die(path: Path) -> tuple[Path, int | str]:
    if path.name == "bad.mp3" and parallel_work.in_worker_process():
        os._exit(3)
    return path, os.getpid()


def _ends_one_worker(marker: Path, value: int) -> tuple[int, int]:
    if value == 5 and parallel_work.in_worker_process() and not marker.exists():
        marker.touch()
        os._exit(3)
    return value, os.getpid()


class _CountingPool(WorkerPool):
    def __init__(self, limit: int, external: bool) -> None:
        super().__init__()
        self.limit = limit
        self.external = external
        self.singles = 0

    def _new_executor(self, processes: int) -> Any:
        if processes == 1:
            self.singles += 1
            assert self.singles <= self.limit
        return super()._new_executor(processes)

    def acquire(self, processes: int) -> Any:
        executor = super().acquire(processes)
        if self.external and self.started <= 2:
            # End one of our own test workers from outside, before it reads a file.
            executor.submit(time.sleep, 5)
            next(iter(executor._processes.values())).kill()
        return executor


@pytest.mark.parametrize("bad", [(101,), (), (101, 154)], ids=["one", "external", "two"])
def test_private_worker_splits_only_failed_chunks(tmp_path: Path, bad: tuple[int, ...]) -> None:
    pool = _CountingPool({0: 1, 1: 12, 2: 20}[len(bad)], not bad)
    paths = [tmp_path / str(i) / ("bad.mp3" if i in bad else "ok.mp3") for i in range(256)]
    stats = ParallelStats()
    try:
        found = list(
            ordered_map(
                _read_or_die,
                paths,
                processes=2,
                chunk_size=256 if bad else 64,
                window=4,
                pool=pool,
                stats=stats,
                on_worker_loss=lambda path, reason: (path, reason),
            )
        )
        assert [path for path, _ in found] == paths
        assert [i for i, (_, value) in enumerate(found) if isinstance(value, str)] == list(bad)
        assert all(value != os.getpid() for _, value in found)
        assert stats.items_in_workers == len(paths) - len(bad)
        assert stats.items_here == 0 and pool.started == 2
        assert pool.singles and not pool._private
        print(f"Private starts {pool.singles} for {len(bad)} failed files")
    finally:
        pool.shutdown(wait_seconds=5.0)


class _Unpicklable(Exception):
    def __init__(self, handle: Any) -> None:
        super().__init__("cannot cross")
        self.handle = handle


def _raises_unpicklable(value: int) -> int:
    if value == 2:
        raise _Unpicklable(lambda: None)
    return value


def _priority(_value: int) -> tuple[bool, bool]:
    return parallel_work.in_worker_process(), parallel_work.worker_priority_is_below_normal()


def _pid(_value: int) -> int:
    return os.getpid()


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    # An earlier test of this test process (another module) may have left the shared pool up.
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    assert parallel_work.SHARED_POOL.size == 0
    leftover = [child for child in multiprocessing.active_children() if child.is_alive()]
    for child in leftover:
        child.join(5)
    assert not [child for child in leftover if child.is_alive()]


# -- results ---------------------------------------------------------------------------------


def test_parallel_results_equal_the_serial_loop_in_order() -> None:
    items = list(range(203))
    serial = [_square_text(item) for item in items]
    stats = ParallelStats()

    parallel = list(ordered_map(_square_text, items, processes=2, chunk_size=7, stats=stats))

    assert parallel == serial
    assert stats.processes == 2
    assert stats.items_in_workers == len(items)
    assert stats.items_here == 0
    assert stats.chunks == 29
    assert stats.worker_peak_bytes  # each worker reported its peak memory
    assert stats.document()["worker_processes"] == 2


def test_an_items_error_is_raised_in_its_turn_after_the_earlier_results() -> None:
    received: list[int] = []
    with pytest.raises(ValueError, match="item 7 refused"):
        for value in ordered_map(_fails_on_seven, list(range(40)), processes=2, chunk_size=3):
            received.append(value)
    assert received == [value * 3 for value in range(7)]


def test_an_exception_that_cannot_cross_the_boundary_names_itself() -> None:
    with pytest.raises(RuntimeError, match="_Unpicklable: cannot cross"):
        list(ordered_map(_raises_unpicklable, list(range(40)), processes=2, chunk_size=4))


def test_a_consumer_that_stops_early_leaves_the_pool_usable() -> None:
    stream = ordered_map(_square_text, list(range(10_000)), processes=2, chunk_size=10)
    first = [next(stream) for _ in range(5)]
    stream.close()
    assert first == [_square_text(value) for value in range(5)]
    assert list(ordered_map(_square_text, list(range(50)), processes=2)) == [
        _square_text(value) for value in range(50)
    ]


def test_one_process_or_few_items_are_worked_here() -> None:
    stats = ParallelStats()
    assert list(ordered_map(_square_text, list(range(100)), processes=1, stats=stats)) == [
        _square_text(value) for value in range(100)
    ]
    assert stats.items_here == 100 and stats.items_in_workers == 0
    few = ParallelStats()
    assert list(ordered_map(_square_text, [1, 2, 3], processes=4, stats=few)) == [
        "1:1",
        "2:4",
        "3:9",
    ]
    assert few.items_here == 3
    assert parallel_work.SHARED_POOL.size == 0  # nothing was started


def test_the_pause_is_called_before_each_item_worked_here() -> None:
    calls: list[int] = []
    list(ordered_map(_square_text, list(range(5)), processes=1, pause=lambda: calls.append(1)))
    assert len(calls) == 5


def test_a_pool_that_cannot_start_leaves_the_work_here(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = WorkerPool()
    monkeypatch.setattr(pool, "acquire", lambda processes: None)
    stats = ParallelStats()

    result = list(ordered_map(_square_text, list(range(60)), processes=2, pool=pool, stats=stats))

    assert result == [_square_text(value) for value in range(60)]
    assert stats.fallback == "unavailable"
    assert stats.items_here == 60


def test_one_dead_worker_keeps_the_rest_in_workers(tmp_path: Path) -> None:
    pool = WorkerPool()
    stats = ParallelStats()
    try:
        results = list(
            ordered_map(
                partial(_ends_one_worker, tmp_path / "once"),
                list(range(40)),
                processes=2,
                chunk_size=2,
                window=1,
                pool=pool,
                stats=stats,
            )
        )
        assert [value for value, _ in results] == list(range(40))
        assert all(pid != os.getpid() for _, pid in results)
        assert pool.started == 2 and pool.size == 2
        assert stats.items_in_workers == 40 and stats.items_here == 0
        assert stats.chunks == 20 and stats.fallback is None
    finally:
        pool.shutdown(wait_seconds=5.0)


@pytest.mark.parametrize("continue_reading", [False, True])
def test_a_second_worker_death_isolated_from_the_caller(
    tmp_path: Path, continue_reading: bool
) -> None:
    pool = WorkerPool()
    stats = ParallelStats()
    paths = [tmp_path / f"{number}.mp3" for number in range(50)]
    paths[5] = tmp_path / "bad.mp3"
    options: dict[str, Any] = {}
    if continue_reading:
        options["on_worker_loss"] = lambda path, reason: (path, reason)
    try:
        stream = ordered_map(
            _read_or_die,
            paths,
            processes=2,
            chunk_size=2,
            window=1,
            pool=pool,
            stats=stats,
            **options,
        )
        results = [next(stream) for _ in range(5)]
        if continue_reading:
            results.extend(stream)
            assert [path for path, _ in results] == paths
            assert results[5] == (
                paths[5],
                "BeatNeat's helper process stopped while reading this file",
            )
            assert stats.items_in_workers == 49
        else:
            with pytest.raises(RuntimeError, match=r"bad\.mp3"):
                next(stream)
            assert stats.items_in_workers == 5
        assert [path for path, _ in results[:5]] == paths[:5]
        assert all(pid != os.getpid() for _path, pid in results)
        assert stats.items_here == 0
        assert stats.fallback and "isolat" in stats.fallback
    finally:
        pool.shutdown(wait_seconds=5.0)


@pytest.mark.parametrize("startup", [True, False])
def test_isolation_distinguishes_startup_failure_and_a_stopped_read(
    monkeypatch: pytest.MonkeyPatch, startup: bool
) -> None:
    """Never blame a file for a failed initializer or a cancelled private read."""
    active: list[Future[Any]] = []
    closed: list[Future[Any]] = []

    class Executor:
        def __init__(self, *, max_workers: int, **_options: Any) -> None:
            self.private = max_workers == 1

        def submit(self, run: Any, *_args: Any) -> Future[Any]:
            future: Future[Any] = Future()
            if not self.private or startup:
                future.set_exception(BrokenProcessPool())
            elif run is os.getpid:
                future.set_result(1234)
            else:
                assert future.set_running_or_notify_cancel()
                active.append(future)
            return future

        def shutdown(self, **_options: Any) -> None:
            pass

    monkeypatch.setattr(parallel_work, "ProcessPoolExecutor", Executor)
    pool = WorkerPool()
    stream = ordered_map(
        _square_text,
        list(range(50)),
        processes=2,
        pool=pool,
        should_stop=lambda: bool(active),
        on_close=closed.extend,
        on_worker_loss=lambda *_: pytest.fail("no file failed"),
    )
    if startup:
        with pytest.raises(RuntimeError, match="Try again"):
            next(stream)
    else:
        assert list(stream) == []
        assert len(active) == 1 and closed == active
    assert pool.size == 0 and not pool._private


@pytest.mark.parametrize("during_submit", [False, True])
def test_retry_keeps_completed_chunks_including_later_results(
    monkeypatch: pytest.MonkeyPatch, during_submit: bool
) -> None:
    """One lost chunk, with an earlier result delivered and another already waiting."""
    calls: list[list[int]] = []

    class Executor:
        def __init__(self, **_options: Any) -> None:
            self.work: list[int] = []
            calls.append(self.work)

        def submit(self, run: Any, function: Any, chunk: list[int]) -> Future[Any]:
            first = chunk[0]
            self.work.append(first)
            future: Future[Any] = Future()
            if len(calls) == 1 and first == 2:
                if during_submit:
                    raise BrokenProcessPool()
                future.set_exception(BrokenProcessPool())
            else:
                future.set_result(run(function, chunk))
            return future

        def shutdown(self, **_options: Any) -> None:
            pass

    monkeypatch.setattr(parallel_work, "ProcessPoolExecutor", Executor)
    items = list(range(20))
    stats = ParallelStats()
    results = list(
        ordered_map(_square_text, items, processes=2, chunk_size=2, window=3, stats=stats)
    )
    assert results == [_square_text(item) for item in items]
    assert len(calls) == 2
    assert sorted(calls[0] + calls[1]) == sorted([*range(0, 20, 2), 2])
    assert stats.items_in_workers == len(items) and stats.items_here == 0


@pytest.mark.parametrize("stop", [False, True])
def test_a_lost_worker_cannot_restart_after_close_or_stop(tmp_path: Path, stop: bool) -> None:
    class ClosingPool(WorkerPool):
        retired = False

        def release(self, executor: Any, *, broken: bool = False) -> None:
            super().release(executor, broken=broken)
            if broken:
                self.retired = True
                if not stop:
                    self.close()

    pool = ClosingPool()
    stats = ParallelStats()
    try:

        def read() -> list[tuple[int, int]]:
            return list(
                ordered_map(
                    partial(_ends_one_worker, tmp_path / "once"),
                    list(range(20)),
                    processes=2,
                    chunk_size=2,
                    window=1,
                    pool=pool,
                    stats=stats,
                    should_stop=lambda: stop and pool.retired,
                )
            )

        if stop:
            assert [value for value, _ in read()] == list(range(4))
        else:
            with pytest.raises(RuntimeError, match="Try again"):
                read()
        assert pool.retired and pool.started == 1 and pool.size == 0
        assert stats.items_here == 0
    finally:
        pool.shutdown(wait_seconds=5.0)


def test_workers_run_below_normal_priority_and_are_kept_between_uses() -> None:
    started = parallel_work.SHARED_POOL.started
    marks = list(ordered_map(_priority, list(range(32)), processes=2, chunk_size=4))
    assert marks == [(True, True)] * 32
    first = set(ordered_map(_pid, list(range(32)), processes=2, chunk_size=4))
    second = set(ordered_map(_pid, list(range(32)), processes=2, chunk_size=4))
    assert parallel_work.SHARED_POOL.started == started + 1  # one pool for the three uses
    assert os.getpid() not in first | second
    assert len(first | second) <= 2


def test_shutdown_ends_every_worker() -> None:
    list(ordered_map(_pid, list(range(32)), processes=2, chunk_size=4))
    assert parallel_work.SHARED_POOL.size == 2
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    assert parallel_work.SHARED_POOL.size == 0
    # A worker that is still exiting cleanly (exit code 0) when the check runs is not left
    # behind (CI's Linux load caught one between is_alive and its exit): every child must be
    # gone within a few seconds.
    deadline = time.monotonic() + 10.0
    alive = [child for child in multiprocessing.active_children() if child.is_alive()]
    while alive and time.monotonic() < deadline:
        time.sleep(0.05)
        alive = [child for child in multiprocessing.active_children() if child.is_alive()]
    assert not alive


# -- counts ----------------------------------------------------------------------------------


def test_automatic_workers_are_the_physical_cores_minus_two_within_free_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gib = 1024**3
    # memory=None reads the machine's free memory: unknown here, so the count follows the cores
    # alone whatever else the test machine is running.
    monkeypatch.setattr(parallel_work, "available_memory", lambda: None)
    assert automatic_worker_processes(cores=16, memory=28 * gib) == 14
    assert automatic_worker_processes(cores=2, memory=28 * gib) == 1
    assert automatic_worker_processes(cores=16, memory=1 * gib) == 2
    assert automatic_worker_processes(cores=8, memory=None) == 6
    assert automatic_worker_processes(cores=64, memory=512 * gib) == 32
    assert automatic_worker_processes(cores=16, memory=0) == 1


def test_the_settings_give_the_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(parallel_work.CAP_ENVIRONMENT, raising=False)
    monkeypatch.setattr(parallel_work, "physical_cores", lambda: 8)
    monkeypatch.setattr(parallel_work, "available_memory", lambda: 8 * 1024**3)

    class Settings:
        worker_processes = 5
        nas_read_lanes = 3

    assert worker_processes(Settings()) == 5
    assert worker_processes(AUTOMATIC) == 6
    assert worker_processes(99) == parallel_work.MAX_WORKER_PROCESSES
    assert read_lanes(Settings()) == 3
    assert read_lanes(0) == 1
    assert read_lanes(99) == parallel_work.MAX_READ_LANES
    assert file_read_processes(Settings()) == 3


def test_machine_facts_respect_synthetic_topology_and_affinity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parallel_work, "_PLATFORM", "win32")
    monkeypatch.setattr(os, "cpu_count", lambda: 12)
    monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: set(range(4)), raising=False)
    monkeypatch.setattr(parallel_work, "_windows_physical_cores", lambda: 8)
    monkeypatch.setattr(parallel_work, "_windows_available_memory", lambda: 2 * 1024**3)

    assert parallel_work.physical_cores() == 4
    assert parallel_work.available_memory() == 2 * 1024**3

    monkeypatch.setattr(parallel_work, "_windows_physical_cores", lambda: None)
    monkeypatch.setattr(parallel_work, "_windows_available_memory", lambda: None)
    monkeypatch.delattr(os, "sched_getaffinity")
    assert parallel_work.physical_cores() == 6
    assert parallel_work.available_memory() is None


def test_chunks_are_about_four_per_worker_and_bounded() -> None:
    assert chunk_size_for(1000, 4) == 63
    assert chunk_size_for(100_000, 14) == parallel_work.MAX_CHUNK
    assert chunk_size_for(3, 4) == 1
    assert chunk_size_for(0, 4) == 1


def test_the_environment_caps_every_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parallel_work, "physical_cores", lambda: 8)
    monkeypatch.setattr(parallel_work, "available_memory", lambda: 8 * 1024**3)
    monkeypatch.setenv(parallel_work.CAP_ENVIRONMENT, "2")
    assert worker_processes(AUTOMATIC) == 2
    assert worker_processes(9) == 2
    monkeypatch.setenv(parallel_work.CAP_ENVIRONMENT, "not a number")
    assert worker_processes(9) == 9


_HELPER = """
import json, os, sys, time
from beatneat.application.parallel_work import ordered_map

def pid(_item):
    return os.getpid()

if __name__ == "__main__":
    pids = set()
    for _attempt in range(50):
        pids |= set(ordered_map(pid, list(range(64)), processes=2, chunk_size=1))
        if len(pids) == 2:
            break
        time.sleep(0.1)
    print(json.dumps({"parent": os.getpid(), "workers": sorted(pids)}), flush=True)
    time.sleep(600)
"""


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A worker that exited but that nobody reaped yet (an orphan in a container whose first
    # process does not reap) is a zombie: it has ended.
    status = Path(f"/proc/{pid}/status")
    try:
        state = next(
            (line for line in status.read_text().splitlines() if line.startswith("State:")), ""
        )
    except OSError:
        return True
    return "Z" not in state.split()[1:2]


def test_workers_end_when_their_parent_is_killed(tmp_path: Path) -> None:
    script = tmp_path / "pool_parent.py"
    script.write_text(_HELPER, encoding="utf-8")
    parent = subprocess.Popen(  # nosec B603: this interpreter, a script of the test
        [sys.executable, str(script)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert parent.stdout is not None
        found = json.loads(parent.stdout.readline())
        workers = found["workers"]
        assert len(workers) == 2 and all(_alive(pid) for pid in workers)
        # The interpreter itself (a virtual environment's python.exe is a launcher), killed
        # without a chance to shut its pool down.
        os.kill(found["parent"], 9)
    finally:
        parent.kill()
        parent.wait(timeout=30)
        if parent.stdout is not None:
            parent.stdout.close()
    deadline = time.monotonic() + 20
    # Once a worker has exited, stop probing its PID. Linux can reap a zombie between
    # signal 0 and the /proc read, making a second check look like a live worker.
    remaining = [pid for pid in workers if _alive(pid)]
    while remaining and time.monotonic() < deadline:
        time.sleep(0.2)
        remaining = [pid for pid in remaining if _alive(pid)]
    assert not remaining
