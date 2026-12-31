"""0.8.x (unreleased), part U (U1): run estimates when earlier segments have no recorded time.

Genre repair run c337987e began on 0.8.23 and was paused and continued across three deploys.
Its first segment recorded no active time, so every later segment's ``run_active_seconds`` was
None; and a segment's estimate was based before the operation had counted anything (no unit
yet), so it started at 0 done without the earlier time: its own clock against the whole run's
done fraction. Right after the 0.8.26 restart (34,560 of 62,758 done) it read 14 s, then climbed
by about a second every second (6,300 s at 70 %, 346 s at 99.3 %); the segment really took about
16 hours. These tests replay that segment with the saved run document's numbers.
"""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.application.job_progress import ETA_MIN_STEPS, ScopeProgress
from beatneat.automation.runs import (
    RUN_SPECS,
    _carried_progress,
    _Item,
    _RunState,
    _segment_progress,
)

RUN_START = "2026-11-15T14:08:42.831508+00:00"
TOTAL = 62_758
FLOOR = 34_560
# The run's segments as the document saved after the 0.8.26 restart records them (results left
# out): the first of 0.8.23 with no time or count, the next three with their own active time.
SEGMENTS: tuple[dict[str, Any], ...] = (
    {
        "segment": 1,
        "status": "paused",
        "stop_reason": "drain",
        "started_at": RUN_START,
        "finished_at": "2026-11-15T22:28:58.073403+00:00",
        "resumed_after_restart": True,
    },
    {
        "segment": 2,
        "status": "paused",
        "stop_reason": "paused",
        "started_at": RUN_START,
        "finished_at": "2026-11-15T23:00:13.387658+00:00",
        "active_seconds": 695.938,
        "run_active_seconds": None,
        "progress": {"done": 20_608, "total": TOTAL, "unit": "position"},
    },
    {
        "segment": 3,
        "status": "paused",
        "stop_reason": "drain",
        "started_at": RUN_START,
        "finished_at": "2026-11-16T03:33:46.741932+00:00",
        "active_seconds": 16_055.172,
        "run_active_seconds": None,
        "progress": {"done": 32_896, "total": TOTAL, "unit": "position"},
    },
    {
        "segment": 4,
        "status": "paused",
        "stop_reason": "drain",
        "started_at": RUN_START,
        "finished_at": "2026-11-16T04:49:53.805317+00:00",
        "active_seconds": 3_097.39,
        "run_active_seconds": None,
        "progress": {"done": FLOOR, "total": TOTAL, "unit": "position"},
    },
)
FIRST_SEGMENT_SECONDS = 30_015.241895  # 14:08:42.83 to 22:28:58.07
# Segment 5 from the waiter's log (a line every 30 s, sampled): seconds into the segment, the
# operation's own position (it goes over the whole scope again, the finished files in minutes,
# then writes from batch 271 on, 128 files a batch) and the estimate 0.8.26 showed.
TIMELINE: tuple[tuple[int, int, int], ...] = (
    (17, 896, 13),
    (47, 2_432, 39),
    (107, 6_912, 82),
    (229, 14_976, 176),
    (349, 23_936, 279),
    (500, 32_512, 398),
    (560, 34_560, 415),
    (861, 34_560, 599),
    (981, 34_688, 723),
    (1_101, 34_816, 829),
    (1_281, 34_944, 945),
    (1_401, 35_072, 1_030),
    (1_581, 35_200, 1_160),
    (1_701, 35_328, 1_263),
    (3_623, 36_992, 2_438),
    (7_227, 39_808, 4_057),
    (10_829, 40_832, 5_769),
    (14_404, 43_532, 6_336),
    (18_008, 46_720, 6_097),
    (21_611, 48_896, 6_053),
    (25_214, 50_432, 6_081),
    (28_816, 51_712, 6_082),
    (32_419, 53_120, 5_803),
    (36_021, 54_272, 5_575),
    (39_624, 55_680, 4_963),
    (43_227, 56_960, 4_349),
    (46_829, 58_368, 3_497),
    (50_402, 59_776, 2_466),
    (54_004, 61_312, 1_269),
    (56_556, 62_336, 380),
    (56_826, 62_464, 270),
    (57_066, 62_592, 154),
    (57_186, 62_720, 27),
)
FINISHED = 57_276  # the segment completed 62,758 of 62,758


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _resumed(segments: tuple[dict[str, Any], ...], clock: Clock, **extra: Any) -> _RunState:
    seconds, done, total, unit = _carried_progress(list(segments))
    return _RunState(
        run_id="c337987e" * 4,
        operation="library.genres.repair.execute",
        spec=RUN_SPECS["library.genres.repair.execute"],
        lane="write",
        transport="http",
        arguments={},
        items=extra.pop("items", []),
        segment=len(segments) + 1,
        submitted_at="2026-11-15T14:08:42+00:00",
        status="running",
        clock=clock,
        carried_seconds=seconds,
        carried_done=done,
        carried_total=total,
        carried_unit=unit,
        **extra,
    )


def _replay(state: _RunState, clock: Clock) -> list[tuple[int, int, int | None, int, int]]:
    """(seconds, done, estimate, 0.8.26's estimate, the real time left) along the timeline. The
    first document comes at the resume, before the operation counted anything, as in
    production (``_resume_paused``)."""

    state.progress_document()
    rows = []
    for seconds, position, old in TIMELINE:
        clock.now = float(seconds)
        # A real callback is news even while revisiting previously finished files.
        state.position_progress(position, TOTAL)
        document = state.progress_document()
        rows.append((seconds, document["done"], document["eta_seconds"], old, FINISHED - seconds))
    return rows


def test_a_first_segment_of_before_0824_takes_its_time_from_its_timestamps() -> None:
    seconds, done, total, unit = _carried_progress(list(SEGMENTS))
    assert seconds == pytest.approx(FIRST_SEGMENT_SECONDS + 695.938 + 16_055.172 + 3_097.39)
    assert (done, total, unit) == (FLOOR, TOTAL, "position")


def test_only_a_first_segments_timestamps_are_safe() -> None:
    # A later segment's started_at is the run's start: its span holds the paused time before it.
    later = [dict(SEGMENTS[0], active_seconds=100.0), {**SEGMENTS[1], "active_seconds": None}]
    assert _carried_progress(later)[0] is None
    # A first segment without its end, or that did not pause, or with a naive time: unknown.
    for broken in (
        {key: value for key, value in SEGMENTS[0].items() if key != "finished_at"},
        {**SEGMENTS[0], "status": "running"},
        {**SEGMENTS[0], "started_at": "2026-11-15T14:08:42"},
        {**SEGMENTS[0], "finished_at": "2026-11-25T14:08:42+00:00"},  # over a week
    ):
        assert _carried_progress([broken, *SEGMENTS[1:]])[0] is None
    # The newest record that knows the whole run's time wins; later segments add their own.
    known = [*SEGMENTS[:3], {**SEGMENTS[3], "run_active_seconds": 50_000.0}]
    assert _carried_progress(known)[0] == 50_000.0
    after = [*known, {**SEGMENTS[3], "segment": 5, "active_seconds": 10.0}]
    after[-1]["run_active_seconds"] = None
    assert _carried_progress(after)[0] == 50_010.0


def test_the_replayed_fifth_segment_estimates_hours_from_its_first_count() -> None:
    clock = Clock()
    state = _resumed(SEGMENTS, clock)
    rows = _replay(state, clock)
    first = rows[0]
    # 0.8.26 said 13 s; the whole run's pace says about 11 h (the segment took 15.9 h).
    assert first[3] == 13
    assert first[2] is not None and first[2] > 10 * 3600
    for _seconds, _done, estimate, old, real in rows:
        assert estimate is not None
        # Never the old minutes: 0.45-0.75 of the real time left (the pace slowed from about
        # 1 file/s to about 0.4 during the segment), where 0.8.26 showed 0.0002-0.39 of it.
        if real > 900:
            assert real * 0.4 < estimate < real
            assert old < real * 0.4
    # The segment's record carries the whole run's active time for the next Continue.
    record = _segment_progress(state)
    assert record["run_active_seconds"] == pytest.approx(
        _carried_progress(list(SEGMENTS))[0] + TIMELINE[-1][0], abs=1
    )


def test_without_the_earlier_time_the_segment_measures_its_own_pace() -> None:
    legacy = ({k: v for k, v in SEGMENTS[0].items() if k != "finished_at"}, *SEGMENTS[1:])
    assert _carried_progress(list(legacy))[0] is None
    clock = Clock()
    state = _resumed(legacy, clock)
    rows = _replay(state, clock)
    # Nothing while it goes over the finished files and until a few batches have completed.
    batches = 0
    for seconds, done, estimate, _old, real in rows:
        if done > FLOOR:
            batches += 1
        if batches < ETA_MIN_STEPS:
            assert estimate is None, seconds
            continue
        assert estimate is not None
        # This segment's own pace: elapsed ÷ its own done x what is left (or the pace floor).
        own = seconds / (done - FLOOR) * (TOTAL - done)
        least = state.scope.least_seconds()
        if seconds == rows[-1][0]:
            assert estimate == pytest.approx(max(own, least), abs=1)
        if real > 900:
            assert real * 0.4 < estimate < real * 2


def test_a_continued_run_whose_first_document_has_no_count_keeps_the_earlier_time() -> None:
    """0.8.24's F4 case in production order: the resume's first document comes before the
    operation's first count (the F4 test set the position first)."""

    clock = Clock()
    record = {
        "segment": 1,
        "status": "paused",
        "started_at": RUN_START,
        "finished_at": "2026-11-15T17:08:42.831508+00:00",
        "active_seconds": 3 * 3600.0,
        "run_active_seconds": 3 * 3600.0,
        "progress": {"done": 9_216, "total": 88_000, "unit": "position"},
    }
    state = _resumed((record,), clock)
    assert state.progress_document()["eta_seconds"] is None
    clock.now = 60
    state.position = {"done": 4_000, "total": 88_000}
    assert state.progress_document()["done"] == 9_216
    clock.now = 3_660
    state.position = {"done": 9_216 + 3_072, "total": 88_000}
    document = state.progress_document()
    fraction = (9_216 + 3_072) / 88_000
    expected = (3 * 3600 + 3_660) / fraction * (1 - fraction)
    # Smoothed with the estimate of a minute in (the whole run's pace both times).
    assert document["eta_seconds"] == pytest.approx(expected, rel=0.005)


def test_a_continued_item_run_without_counts_builds_on_its_finished_items() -> None:
    clock = Clock()
    items = [f"M:/Music/{index}.mp3" for index in range(10)]
    states = [_Item(state="completed") for _ in range(6)] + [_Item() for _ in range(4)]
    legacy = ({"segment": 1, "status": "paused", "started_at": RUN_START},)
    state = _resumed(legacy, clock, items=items, item_states=states)
    state.progress_document()
    assert state.scope.baseline == 6
    for index, seconds in ((6, 10), (7, 20), (8, 30)):
        clock.now = seconds
        state.item_states[index].state = "completed"
        document = state.progress_document()
    assert document["done"] == 9
    assert document["eta_seconds"] == 10  # three items in 30 s, one left


def test_an_estimate_never_falls_below_what_is_left_at_the_fastest_pace() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    # Earlier segments that claim 500 items in 10 s: the whole run's pace says 10 s for 500.
    progress.start(1_000, done=500, carried_seconds=10.0)
    for done in (510, 520, 530):
        clock.now += 10  # this segment does one item a second
        progress.advance(done)
    assert progress.fastest_pace == pytest.approx(1.0)
    raw = (10 + 30) / 0.53 * 0.47
    assert raw < 470
    assert progress.eta_seconds() == pytest.approx(470.0)  # 470 left at one a second


def test_the_pace_floor_is_measured_between_completed_steps() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(1_000)
    clock.now += 600  # ten minutes of start-up before the first batch completes
    progress.advance(128)
    assert progress.fastest_pace is None  # the first step is where the pace starts
    clock.now += 0.4
    progress.advance(129)  # closer than a second to the last: counted with the next
    assert progress.fastest_pace is None
    clock.now += 0.8
    progress.advance(256)
    assert progress.fastest_pace == pytest.approx(128 / 1.2)
    # A recount moves the count back: the pace is measured from there, never negative.
    progress.advance(200, 2_000)
    assert progress.done == 200
    clock.now += 2
    progress.advance(210)
    assert progress.fastest_pace == pytest.approx(128 / 1.2)


def test_paused_time_never_counts_in_the_pace() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(100)
    clock.now += 10
    progress.advance(10)
    progress.pause()
    clock.now += 3_600
    progress.resume()
    clock.now += 10
    progress.advance(20)
    assert progress.fastest_pace == pytest.approx(1.0)
    assert progress.eta_seconds() == pytest.approx(80.0)
