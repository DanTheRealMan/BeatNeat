"""0.8.x (unreleased), part F (F4): the ETA of a run continued over several segments.

Example: after Continue, the genre repair's second segment showed about 2 h for about
80,000 files left; it took about 11 h. The segment's clock was set against the run's whole done
count, and the files the first segment wrote, skipped again in seconds, counted as fast work.
Ruling (ds): elapsed ÷ fraction done x fraction left, paused time excluded, consistent counts
across segments.
"""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.application.job_progress import ScopeProgress
from beatneat.automation.runs import (
    RUN_SPECS,
    _carried_progress,
    _RunState,
    _segment_progress,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_a_continued_run_estimates_over_the_whole_run() -> None:
    clock = Clock()
    total = 88_000
    # Segment 1: 9,216 files in 3 h of work (about 0.85 files/s), then Pause.
    first = ScopeProgress(clock=clock)
    first.start(total)
    clock.now += 3 * 3600
    first.advance(9_216)
    carried = first.active_seconds()
    clock.now += 2 * 3600  # paused for two hours: never counted

    second = ScopeProgress(clock=clock)
    second.start(total, done=9_216, carried_seconds=carried)
    # The operation goes over its finished files again, fast; the count never moves back.
    clock.now += 60
    second.advance(4_000)
    assert second.done == 9_216
    # Then it writes at the same pace as before.
    clock.now += 3600
    second.advance(9_216 + 3_072)
    eta = second.eta_seconds()
    assert eta is not None
    elapsed = carried + 3_660
    fraction = (9_216 + 3_072) / total
    assert eta == pytest.approx(elapsed / fraction * (1 - fraction))
    # Several hours (the honest pace), not the old estimate's minutes.
    assert eta > 20 * 3600


def test_the_old_estimate_counted_the_skipped_files_as_this_segments_pace() -> None:
    """What the second segment showed before: its own clock against the run's done count
    (about 6 h). 0.8.x (unreleased): the pace floor now holds even that start to what is left
    at the fastest pace seen between completed steps (the skipped files are the first step,
    where the pace is measured from, never a pace)."""

    clock = Clock()
    old = ScopeProgress(clock=clock)
    old.start(88_000)  # the old code started a run without items at 0 done
    clock.now += 60
    old.advance(9_216)  # the skipped files, in a minute
    clock.now += 3_600
    old.advance(9_216 + 3_072)
    elapsed = 3_660
    fraction = (9_216 + 3_072) / 88_000
    assert elapsed / fraction * (1 - fraction) < 8 * 3600
    eta = old.eta_seconds()
    assert old.fastest_pace == pytest.approx(3_072 / 3_600)
    assert eta == pytest.approx((88_000 - 12_288) / (3_072 / 3_600))
    assert eta is not None and eta > 24 * 3600


def test_a_continued_run_without_the_earlier_time_measures_its_own_pace() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(1_000, done=600)
    # 0.8.x (unreleased): earlier work of unknown duration: a few steps of its own first.
    for done in (610, 620):
        clock.now += 10
        progress.advance(done)
        assert progress.eta_seconds() is None
    clock.now += 20
    progress.advance(640)
    assert progress.eta_seconds() == 360.0
    assert progress.elapsed_seconds() == 40.0


def _state(segment: int, clock: Clock, **carried: Any) -> _RunState:
    return _RunState(
        run_id="r" * 32,
        operation="library.genres.repair.execute",
        spec=RUN_SPECS["library.genres.repair.execute"],
        lane="write",
        transport="http",
        arguments={},
        items=[],
        segment=segment,
        submitted_at="2026-11-15T08:00:00+00:00",
        status="running",
        clock=clock,
        **carried,
    )


def test_operation_run_segments_carry_their_time_and_count() -> None:
    clock = Clock()
    first = _state(1, clock)
    first.position = {"done": 0, "total": 88_000}
    first.progress_document()
    clock.now += 3 * 3600
    first.position = {"done": 9_216, "total": 88_000}
    first.progress_document()
    record = {"segment": 1, **_segment_progress(first)}
    assert record["run_active_seconds"] == pytest.approx(3 * 3600)
    assert record["progress"] == {"done": 9_216, "total": 88_000, "unit": "position"}

    seconds, done, total, unit = _carried_progress([record])
    assert (done, total, unit) == (9_216, 88_000, "position")
    clock.now += 7_200  # paused between the segments
    second = _state(
        2,
        clock,
        carried_seconds=seconds,
        carried_done=done,
        carried_total=total,
        carried_unit=unit,
    )
    # The same confirmation goes over the scope again: its count starts at 0.
    second.position = {"done": 0, "total": 88_000}
    document = second.progress_document()
    assert document["done"] == 9_216
    clock.now += 3_600
    second.position = {"done": 9_216 + 3_072, "total": 88_000}
    document = second.progress_document()
    fraction = (9_216 + 3_072) / 88_000
    expected = (3 * 3600 + 3_600) / fraction * (1 - fraction)
    assert document["eta_seconds"] == pytest.approx(expected, abs=1)
    # The next segment's record carries the whole run's active time.
    assert _segment_progress(second)["run_active_seconds"] == pytest.approx(4 * 3600)


def test_a_segment_that_counts_only_the_rest_follows_the_earlier_count() -> None:
    clock = Clock()
    state = _state(
        2,
        clock,
        carried_seconds=1_000.0,
        carried_done=600,
        carried_total=1_000,
        carried_unit="position",
    )
    # A new confirmation of the 400 files left: its own count starts at 0 of 400.
    state.position = {"done": 100, "total": 400}
    document = state.progress_document()
    assert (document["done"], document["total"]) == (700, 1_000)


def test_segments_of_before_the_change_keep_the_own_pace_rule() -> None:
    assert _carried_progress([{"segment": 1, "status": "paused"}]) == (None, None, None, None)
    assert _carried_progress([]) == (None, None, None, None)
