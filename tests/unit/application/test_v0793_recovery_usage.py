"""0.7.93 (F1 of the group-processing analysis): recovery usage that never blocks a write on a walk.

Full Auto checks the recovery capacity two to four times per written file. The production
recovery folder (42,346 files in 43,566 folders on the NAS) took 124 s to walk, longer than the
120 s its figures lasted counted from the walk's start, so every check walked and concurrent
tranche rests sat idle 85% of the time. Now the figures' age counts from the walk's end and, with
``recovery_usage_check`` ``background_refresh``, stale figures answer a check with headroom while
one background walk refreshes them; near a limit, without figures, past the hard maximum age and
for every refusal the folder is walked first.

A temporary folder and a counted (sometimes slow or failing) walk only.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application import recovery_capacity
from beatneat.application.recovery_capacity import (
    RecoveryCapacityError,
    assess_recovery_capacity,
    clear_recovery_usage_cache,
    recovery_root_key,
    recovery_usage_state,
)


@pytest.fixture(autouse=True)
def _clean_cache() -> Iterator[None]:
    clear_recovery_usage_cache()
    recovery_capacity._BACKGROUND_WALKS.clear()
    yield
    clear_recovery_usage_cache()
    recovery_capacity._BACKGROUND_WALKS.clear()


class _Walks:
    """The folder's walk, counted; it can be slowed, held or made to fail."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, figures: tuple[int, int] = (10, 1_000)):
        self.count = 0
        self.figures = figures
        self.hold: threading.Event | None = None
        self.fail: Exception | None = None
        self.lock = threading.Lock()
        monkeypatch.setattr(recovery_capacity, "_recovery_usage", self.walk)

    def walk(self, _root: Path) -> tuple[int, int]:
        with self.lock:
            self.count += 1
        if self.hold is not None:
            self.hold.wait(timeout=10)
        if self.fail is not None:
            raise self.fail
        return self.figures


def _check(root: Path, **options: Any) -> Any:
    values: dict[str, Any] = {
        "mode": "both",
        "maximum_file_count": 1_000,
        "maximum_bytes": 100_000,
        "planned_file_count": 1,
        "planned_bytes": 100,
        "minimum_free_percent": 0,
        "usage_cache_seconds": 120.0,
        "usage_check": "background_refresh",
        "refresh_seconds": 900.0,
        "headroom_percent": 10,
    }
    values.update(options)
    return assess_recovery_capacity(root, **values)


def _age(root: Path, seconds: float) -> None:
    """Make the cached figures ``seconds`` old (from the walk's end)."""

    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE[recovery_root_key(root)]
        cached.walk_finished = time.monotonic() - seconds
        cached.walk_started = cached.walk_finished - 1.0


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "recovery"
    folder.mkdir()
    return folder


def test_the_age_is_counted_from_the_walks_end(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    walks = _Walks(monkeypatch)
    now = 1000.0

    def slow_walk(path: Path) -> tuple[int, int]:
        nonlocal now
        now += 150.0
        return walks.walk(path)

    monkeypatch.setattr(recovery_capacity, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(recovery_capacity, "_recovery_usage", slow_walk)
    _check(root, usage_check="walk_when_stale", usage_cache_seconds=120.0)
    now += 30.0
    _check(root, usage_check="walk_when_stale", usage_cache_seconds=120.0)

    assert walks.count == 1  # counted from the start, the second check would have walked again
    (state,) = recovery_usage_state(root)
    assert state["walk_seconds"] == 150.0
    assert state["age_seconds"] == 30.0


def test_no_check_blocks_on_a_refresh_while_headroom_is_large(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    _check(root)
    assert walks.count == 1
    _age(root, 1_000.0)  # older than the 15 min refresh, younger than the hard maximum (60 min)
    old_finish = recovery_capacity._USAGE_CACHE[recovery_root_key(root)].walk_finished
    walks.hold = threading.Event()
    answered: list[bool] = []

    def check() -> None:
        answered.append(_check(root).allowed)

    threads = [threading.Thread(target=check) for _index in range(6)]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            thread.join(timeout=5)
        assert answered == [True] * 6
        assert walks.count == 2  # one background walk for all six
        assert recovery_usage_state(root)[0]["walk_in_flight"] is True
    finally:
        walks.hold.set()
        for thread in threads:
            thread.join(timeout=5)
    for _attempt in range(100):
        if not recovery_usage_state(root)[0]["walk_in_flight"]:
            break
        time.sleep(0.05)
    state = recovery_usage_state(root)[0]
    assert state["walk_in_flight"] is False
    assert state["last_background_walk"]["ok"] is True
    assert recovery_capacity._USAGE_CACHE[recovery_root_key(root)].walk_finished > old_finish


def test_near_a_limit_the_check_walks_first(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    walks = _Walks(monkeypatch, figures=(10, 1_000))
    _check(root)
    _age(root, 1_000.0)
    walks.figures = (10, 95_000)  # the folder grew behind the tool's back

    assessment = _check(root)  # stale 1,000 + 100 is fine, but 95,000 is near the 100,000 limit

    assert assessment.allowed and assessment.current_bytes == 1_000  # still within headroom
    _age(root, 1_000.0)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._USAGE_CACHE[recovery_root_key(root)].total_bytes = 91_000

    near = _check(root)  # stale 91,000 + 100 > 90% of 100,000: walk first, exact figures decide

    assert near.current_bytes == 95_000 and near.allowed


def test_a_refusal_is_always_decided_by_a_fresh_walk(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch, figures=(10, 1_000))
    _check(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._USAGE_CACHE[recovery_root_key(root)].total_bytes = 200_000
    count = walks.count

    assessment = _check(root)  # the (fresh) figures would refuse: the folder is walked again

    assert walks.count == count + 1
    assert assessment.allowed and assessment.current_bytes == 1_000
    walks.figures = (10, 200_000)
    _age(root, 1_000.0)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._USAGE_CACHE[recovery_root_key(root)].total_bytes = 95_000
    refused = _check(root)  # stale figures near the limit: the fresh walk refuses
    assert not refused.allowed and refused.current_bytes == 200_000


def test_past_the_hard_maximum_age_the_check_walks_first(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    _check(root)
    _age(root, 3_700.0)  # older than max(4 x 15 min, 60 min)

    _check(root)

    assert walks.count == 2
    assert recovery_usage_state(root)[0]["walk_in_flight"] is False  # it walked synchronously


def test_without_figures_the_check_walks_first(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    walks = _Walks(monkeypatch)
    _check(root)
    assert walks.count == 1


def test_a_failed_background_walk_keeps_the_figures(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    _check(root)
    _age(root, 1_000.0)
    walks.fail = RecoveryCapacityError("The recovery location contains a link or reparse point.")

    assert _check(root).allowed  # answered from the old figures with headroom
    for _attempt in range(100):
        state = recovery_usage_state(root)[0]
        if state["last_background_walk"] is not None:
            break
        time.sleep(0.05)

    assert state["last_background_walk"]["ok"] is False
    assert "link" in str(state["last_background_walk"]["error"])
    assert state["file_count"] == 10 and float(state["age_seconds"]) >= 999


def test_each_mode(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    walks = _Walks(monkeypatch)
    _check(root, usage_check="walk_every_check")
    _check(root, usage_check="walk_every_check")
    assert walks.count == 2  # walk_every_check: no reuse, as a cache of 0
    _check(root, usage_check="walk_when_stale")
    _check(root, usage_check="walk_when_stale")
    assert walks.count == 3
    _age(root, 200.0)
    _check(root, usage_check="walk_when_stale")  # older than its 120 s: walks, and waits
    assert walks.count == 4
    _age(root, 200.0)
    _check(root, usage_check="background_refresh")  # within the 15 min refresh: no walk
    assert walks.count == 4
    with pytest.raises(ValueError):
        _check(root, usage_check="sometimes")


def test_reservations_are_carried_across_a_walk(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch, figures=(10, 1_000))
    _check(root)
    hold = threading.Event()
    walks.hold = hold
    _age(root, 1_000.0)
    _check(root, planned_bytes=500)  # starts the background walk (held) and reserves 500
    _check(root, planned_bytes=700)  # allowed during the walk: reserved too
    hold.set()
    for _attempt in range(100):
        if not recovery_usage_state(root)[0]["walk_in_flight"]:
            break
        time.sleep(0.05)
    state = recovery_usage_state(root)[0]
    # The walk began before the second reservation: it is kept until a later walk.
    assert int(state["reserved_bytes"]) >= 700
