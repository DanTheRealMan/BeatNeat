"""0.7.94 (part A, F2): a batch's Plex tail beside the next batch's writes.

A solo 128-track batch spent about 7.3 of its 17.9 minutes on Plex after its last write (the
renamed lane, a 120 s regroup settle, 45 s re-check sleeps, the playlist carry) before the next
batch of the planned run could start. With ``full_auto_plex_tail`` ``overlap_next_batch`` the next
batch writes while that tail runs on a worker, when the two batches share no folder; one tail
runs at a time and the run returns once every tail has finished.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import Library

from beatneat.automation.batched_operations import BatchedOperations, _OverlappedBatch

TAIL_SECONDS = 1.5


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "tail")
    try:
        yield opened
    finally:
        opened.close()


class _Clock:
    """When each batch's tracks started and when each Plex tail ran (by batch thread)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.track_started: dict[str, float] = {}
        self.tails: list[tuple[float, float, str]] = []
        self.carry_exits: list[tuple[float, str]] = []


def _instrument(library: Library, monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """One batch per track (each track its own album), a slow Plex tail, timestamps."""

    clock = _Clock()
    monkeypatch.setattr(
        BatchedOperations,
        "_full_auto_units",
        staticmethod(lambda row: (f"own:{row['path']}",)),
    )
    library.service.update_settings({"full_auto_batch_size": 1})
    service = library.service
    original_tail = service._automatic_plex_after_full_auto

    def slow_tail(**kwargs: Any) -> Any:
        started = time.monotonic()
        time.sleep(TAIL_SECONDS)
        result = original_tail(**kwargs)
        with clock.lock:
            clock.tails.append((started, time.monotonic(), threading.current_thread().name))
        return result

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", slow_tail)
    original_playlists = service._plex_playlists

    class _Playlists:
        def __init__(self) -> None:
            self._real = original_playlists()

        @contextmanager
        def scope(self, *args: Any, **kwargs: Any) -> Iterator[Any]:
            with self._real.scope(*args, **kwargs) as scope:
                yield scope
            with clock.lock:
                clock.carry_exits.append((time.monotonic(), threading.current_thread().name))

    monkeypatch.setattr(service, "_plex_playlists", lambda: _Playlists())
    return clock


def _run(library: Library, paths: list[Path], clock: _Clock) -> dict[str, Any]:
    plan = library.service.preview_full_auto_batches(paths)
    assert plan["batch_count"] == len(paths), plan

    def event(entry: dict[str, Any]) -> None:
        if entry.get("event") == "track_started":
            with clock.lock:
                clock.track_started.setdefault(str(entry.get("path")), time.monotonic())

    return library.service.execute_full_auto_batches(
        plan["batches"], confirmation_id=plan["confirmation_id"], event_callback=event
    )


def test_disjoint_batches_overlap_the_plex_tail(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _instrument(library, monkeypatch)
    paths = library.paths[1:]  # media/B and media/C: sibling folders

    result = _run(library, paths, clock)

    assert result["status"] == "completed", result
    assert [batch["status"] for batch in result["batches"]] == ["completed", "completed"]
    first_tail_end = min(end for _start, end, _thread in clock.tails)
    second_started = max(clock.track_started.values())
    # The second batch's first track started while the first batch's Plex tail still ran.
    assert second_started < first_tail_end, (clock.track_started, clock.tails)
    tail = result["batches"][0]["plex_tail"]
    assert tail["mode"] == "overlap_next_batch" and tail["overlapped_with_batch"] == 1
    assert tail["tail_seconds"] >= TAIL_SECONDS
    # One tail at a time: the second tail started after the first ended.
    (first, second) = sorted(clock.tails)
    assert second[0] >= first[1] - 0.05
    # The playlist carry closed on the batch's own thread, after its tail.
    assert all(name.startswith("full-auto-batch") for _at, name in clock.carry_exits)
    assert len(clock.carry_exits) == 2


def test_a_shared_folder_waits_for_the_earlier_tail(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _instrument(library, monkeypatch)
    paths = library.paths[:2]  # media and media/B: the first folder holds the second

    result = _run(library, paths, clock)

    assert result["status"] == "completed", result
    first_tail_end = min(end for _start, end, _thread in clock.tails)
    assert max(clock.track_started.values()) >= first_tail_end - 0.05
    assert result["batches"][0]["plex_tail"]["next_batch_waited_seconds"] > 0
    assert "overlapped_with_batch" not in result["batches"][0]["plex_tail"]


def test_blocking_keeps_todays_order(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _instrument(library, monkeypatch)
    library.service.update_settings({"full_auto_plex_tail": "blocking"})

    result = _run(library, library.paths[1:], clock)

    assert result["status"] == "completed"
    first_tail_end = min(end for _start, end, _thread in clock.tails)
    assert max(clock.track_started.values()) >= first_tail_end - 0.05
    assert all("plex_tail" not in batch for batch in result["batches"])


def test_a_stop_during_a_tail_waits_for_it_and_starts_no_next_batch(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _instrument(library, monkeypatch)
    stop = threading.Event()
    service = library.service
    tail = service._automatic_plex_after_full_auto

    tail_entered = threading.Event()

    def stop_in_the_tail(**kwargs: Any) -> Any:
        stop.set()  # a drain or a pause arrives while the first tail runs
        tail_entered.set()
        return tail(**kwargs)

    waits_for_writes = _OverlappedBatch.wait_for_writes

    def writes_then_tail(entry: _OverlappedBatch) -> None:
        waits_for_writes(entry)
        # 0.7.99: the subject is a stop that arrives while the tail runs. The run loop checks for
        # a stop right after the first batch's writes; on a loaded runner the tail's worker could
        # reach the tail only after that check (v0.7.99 release matrix), so hold the loop until
        # the tail has begun.
        if entry.position == 0:
            tail_entered.wait(10)

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", stop_in_the_tail)
    monkeypatch.setattr(_OverlappedBatch, "wait_for_writes", writes_then_tail)
    plan = service.preview_full_auto_batches(library.paths[1:])
    started = time.monotonic()
    result = service.execute_full_auto_batches(
        plan["batches"],
        confirmation_id=plan["confirmation_id"],
        is_cancelled=stop.is_set,
    )

    assert result["stop_reason"] == "cancelled", result
    assert [batch["status"] for batch in result["batches"]] == ["completed", "not_run"]
    # The run returned only once the first batch's tail had finished.
    assert time.monotonic() - started >= TAIL_SECONDS
    assert len(clock.tails) == 1
