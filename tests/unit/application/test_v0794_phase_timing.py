"""0.7.94 (part A, F9): where a write batch's time goes (``application/phase_timing``)."""

from __future__ import annotations

import threading
from pathlib import Path

from beatneat.application import phase_timing, recovery_capacity
from beatneat.application.phase_timing import PhaseTiming


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_phases_are_exclusive_on_their_thread() -> None:
    clock = _Clock()
    timing = PhaseTiming(clock=clock)
    with timing.measure("decision"):
        clock.now += 2.0
        with timing.measure("transaction"):
            clock.now += 1.0
            with timing.measure("recovery_wait"):
                clock.now += 4.0
            clock.now += 0.5
        clock.now += 0.25
    snapshot = timing.snapshot()
    assert snapshot["decision_seconds"] == 2.25
    assert snapshot["transaction_seconds"] == 1.5
    assert snapshot["recovery_wait_seconds"] == 4.0
    # The phases of one thread add up to its wall time.
    assert sum(snapshot[f"{name}_seconds"] for name in phase_timing.PHASES) == clock.now


def test_enter_and_leave_end_only_the_named_phase() -> None:
    clock = _Clock()
    timing = PhaseTiming(clock=clock)
    assert timing.leave("decision") is False
    timing.enter("decision", "deciding a.mp3")
    clock.now += 3.0
    assert timing.innermost() == "decision"
    assert timing.leave("plex_tail") is False  # not the running phase
    assert timing.leave("decision") is True
    assert timing.innermost() is None
    assert timing.snapshot()["decision_seconds"] == 3.0


def test_the_blocking_phase_names_the_longest_running_one() -> None:
    clock = _Clock()
    timing = PhaseTiming(clock=clock)
    timing.enter("recovery_wait", "recovery capacity check")
    clock.now += 2.0
    assert timing.blocking() is None  # under five seconds
    clock.now += 72.0
    assert timing.blocking() == {
        "phase": "recovery_wait",
        "label": "recovery capacity check",
        "seconds": 74.0,
    }


def test_a_run_finds_its_batch_timing() -> None:
    clock = _Clock()
    timing = PhaseTiming(clock=clock)
    with phase_timing.run_scope("a" * 32), phase_timing.timing_scope(timing):
        phase_timing.enter("plex_tail", "regroup settle")
        clock.now += 30.0
        blocked = phase_timing.blocking_phase_of_run("a" * 32)
        phase_timing.leave("plex_tail")
    assert blocked == {"phase": "plex_tail", "label": "regroup settle", "seconds": 30.0}
    assert phase_timing.blocking_phase_of_run("a" * 32) is None


def test_nothing_is_timed_outside_a_scope_and_bound_threads_join_it() -> None:
    with phase_timing.phase("decision"):
        pass  # no timing bound: nothing happens
    assert phase_timing.current_timing() is None
    with phase_timing.timing_scope() as timing:

        def work() -> None:
            phase_timing.count("transactions")
            with phase_timing.phase("transaction"):
                pass

        unbound = threading.Thread(target=work)
        unbound.start()
        unbound.join()
        assert timing.snapshot()["transactions"] == 0
        joined = threading.Thread(target=phase_timing.bound(work))
        joined.start()
        joined.join()
    assert timing.snapshot()["transactions"] == 1


def test_summed_and_per_track() -> None:
    total = phase_timing.summed(
        [
            {"decision_seconds": 1.5, "recovery_walks": 1, "sqlite_busy_wait_seconds": None},
            {"decision_seconds": 2.5, "recovery_walks": 2, "track_count": 4},
        ]
    )
    assert total == {
        "decision_seconds": 4.0,
        "recovery_walks": 3,
        "sqlite_busy_wait_seconds": None,
        "track_count": 4,
    }
    assert phase_timing.per_track(total, 4) == {"decision_seconds": 1.0}
    assert phase_timing.per_track(total, 0) == {}


def test_a_capacity_check_counts_as_recovery_wait_with_its_walk(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    (root / "a").mkdir(parents=True)
    (root / "a" / "backup.bin").write_bytes(b"x" * 10)
    recovery_capacity.clear_recovery_usage_cache()
    with phase_timing.timing_scope() as timing:
        assessment = recovery_capacity.assess_recovery_capacity(
            root,
            mode="both",
            maximum_file_count=100,
            maximum_bytes=1_000_000,
            planned_file_count=1,
            planned_bytes=10,
            usage_cache_seconds=120.0,
        )
        recovery_capacity.assess_recovery_capacity(
            root,
            mode="both",
            maximum_file_count=100,
            maximum_bytes=1_000_000,
            planned_file_count=1,
            planned_bytes=10,
            usage_cache_seconds=120.0,
        )
    recovery_capacity.clear_recovery_usage_cache()
    assert assessment.allowed
    snapshot = timing.snapshot()
    assert snapshot["recovery_walks"] == 1  # the second check reused the walk
    # The snapshot rounds to milliseconds and a warm walk of one file takes about 0.5 ms, so
    # the measured (unrounded) seconds prove the checks were timed.
    assert timing.seconds.get("recovery_wait", 0.0) > 0
    assert snapshot["recovery_wait_seconds"] >= 0
