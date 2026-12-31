"""Every long job's progress line and time left (0.8.61).

"All long running operations should also report progress and calculate ETA based on progress
rate and total operations, showing X of Y operations completed / % completed." The shared model
(``application/job_progress.py``) says "X of Y files done · N%", "Counting… X files so far" while
the scope is counted, and the time left from the measured rate: "Estimating…" until about 3% or
20 items are done, paused time left out, and after Pause and Continue the rate goes on from the
work done so far. A fake clock drives it.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from beatneat.application.job_progress import (
    ESTIMATING_TEXT,
    ETA_MIN_FRACTION,
    ETA_MIN_ITEMS,
    ScopeProgress,
    job_line,
    progress_text,
    run_line,
    time_left_text,
)

NOW = datetime(2026, 11, 27, 14, 0)


class Clock:
    def __init__(self) -> None:
        self.now = 50_000.0

    def __call__(self) -> float:
        return self.now


def test_the_line_says_x_of_y_done_and_the_percentage_in_a_plain_unit() -> None:
    assert progress_text(524, 845) == "524 of 845 files done · 62%"
    assert progress_text(3, 7, "groups") == "3 of 7 groups done · 43%"
    assert progress_text(12, None, "tracks") == "Counting… 12 tracks so far"
    assert progress_text(845, 845) == "845 of 845 files done · 100%"
    assert progress_text(844, 845).endswith("· 99%")  # never 100% early


def test_a_steady_rate_gives_what_is_left_divided_by_the_rate() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(1_000)
    for done in range(10, 110, 10):
        clock.now += 10  # one item a second
        progress.advance(done)
    eta = progress.eta_seconds()
    # 100 items in 100 s, 900 left: 900 s.
    assert eta == pytest.approx(900.0)
    assert job_line(progress, now=NOW) == (
        "100 of 1,000 files done · 10% · about 15 min left · done around 14:15 · 2 min elapsed"
    )


def test_it_says_estimating_until_about_3_percent_or_20_items() -> None:
    assert (ETA_MIN_FRACTION, ETA_MIN_ITEMS) == (0.03, 20)
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(10_000)
    clock.now += 2
    assert f"· {ESTIMATING_TEXT} · 2 seconds elapsed" in job_line(progress, now=NOW)
    clock.now += 118
    progress.advance(19)  # 0.19 % and 19 items, two minutes in: still estimating
    assert progress.eta_seconds() is None
    # After the initial grace period the line reports elapsed time without guessing.
    assert job_line(progress, now=NOW) == "19 of 10,000 files done · 0% · 2 min elapsed"
    clock.now += 5
    progress.advance(20)
    assert progress.eta_seconds() is not None
    small = ScopeProgress(clock=clock)
    small.start(30)
    clock.now += 3
    small.advance(1)  # 3 % of a small scope
    assert small.eta_seconds() is not None


def test_paused_time_is_left_out_and_the_rate_goes_on_after_continue() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(400)
    for done in range(20, 120, 20):
        clock.now += 20
        progress.advance(done)
    before = progress.eta_seconds()
    assert before == pytest.approx(300.0)  # 100 items in 100 s, 300 left
    progress.pause()
    clock.now += 7_200  # two hours paused
    assert progress.eta_seconds() is None
    assert job_line(progress, state="paused") == (
        "Paused · 100 of 400 files done · 25% · 300 files left"
    )
    progress.resume()
    # Continue: the rate is the one measured so far (one item a second), not a fresh start.
    clock.now += 1
    progress.advance(101)
    assert progress.active_seconds() == pytest.approx(101.0)
    after = progress.eta_seconds()
    assert after == pytest.approx(299.0)


def test_a_continued_segment_estimates_over_the_whole_run() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    # A Pause ended the first segment at 200 of 1,000 after 200 s; Continue carries that time.
    progress.start(1_000, done=200, carried_seconds=200.0)
    clock.now += 50
    progress.advance(250)
    # 250 items in 250 s of work: 750 s left, right away (no "Estimating…" after Continue).
    assert progress.eta_seconds() == pytest.approx(750.0)


def test_the_words_of_a_run_known_only_by_its_counts() -> None:
    assert run_line(524, 845, unit="files", eta_seconds=480, now=NOW) == (
        "524 of 845 files done · 62% · about 8 min left · done around 14:08"
    )
    assert run_line(524, 845, unit="files", eta_seconds=480, clock=False) == (
        "524 of 845 files done · 62% · about 8 min left"
    )
    assert run_line(10, 845, unit="tracks") == f"10 of 845 tracks done · 1% · {ESTIMATING_TEXT}"
    assert run_line(12, None, unit="files") == "Counting… 12 files so far"
    assert run_line(400, 845, unit="files", running=False) == "400 of 845 files done · 47%"
    assert run_line(None, None) == ""
    assert time_left_text(None) == ESTIMATING_TEXT


def test_no_line_names_stop() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(100)
    clock.now += 30
    progress.advance(30)
    for state in ("running", "pausing", "paused", "stopping", "stopped", "cancelling"):
        line = job_line(progress, state=state, now=NOW)
        assert "Stop" not in line and "Restart" not in line, (state, line)
