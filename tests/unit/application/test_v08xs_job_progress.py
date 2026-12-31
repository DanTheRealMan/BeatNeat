"""Progress against the whole scope and the estimated time left (0.8.22, ruling ds).

``application/job_progress.py`` is the one model the desktop's jobs and the server's operation
runs share: the percentage of the counted scope (never 100% early), the ETA formula
(active elapsed / fraction done x fraction left, smoothed; 0.8.61: "Estimating…" until about 3%
or 20 items are done), paused time left out, a continued run measuring its own pace, and the
words every surface shows (0.8.61: "X of Y files done · N%").
"""

from __future__ import annotations

from datetime import datetime

import pytest

from beatneat.application.job_progress import (
    ScopeProgress,
    duration_left_text,
    eta_text,
    job_line,
    percent_of,
    progress_text,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_the_progress_line_names_the_percentage_of_the_whole_scope() -> None:
    assert progress_text(54_321, 147_907) == "54,321 of 147,907 files done · 37%"
    assert progress_text(12_400, None) == "Counting… 12,400 files so far"
    assert progress_text(3, 7, "groups") == "3 of 7 groups done · 43%"
    # Never 100 % before the last item is done.
    assert percent_of(999, 1_000) == 99
    assert percent_of(1_000, 1_000) == 100
    assert percent_of(0, 0) is None


def test_the_eta_words_say_how_long_and_when() -> None:
    now = datetime(2026, 11, 14, 14, 20)
    assert duration_left_text(30) == "less than a minute left"
    assert duration_left_text(12 * 60) == "about 12 min left"
    assert duration_left_text(80 * 60) == "about 1 h 20 min left"
    assert duration_left_text(120 * 60) == "about 2 h left"
    assert eta_text(80 * 60, now=now) == "about 1 h 20 min left · done around 15:40"
    # Past midnight the time names its day.
    assert eta_text(11 * 3600, now=now).endswith("Sun 01:20")
    assert eta_text(None) == ""


def test_the_eta_waits_for_about_three_percent_or_twenty_items() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(100)
    clock.now += 5
    progress.advance(2)  # 2 % and 2 items: still estimating
    assert progress.eta_seconds() is None
    clock.now += 2.5
    progress.advance(3)  # 3 %: 7.5 s / 0.03 x 0.97
    eta = progress.eta_seconds()
    assert eta is not None and abs(eta - 242.5) < 1e-6
    # A big job: 20 items are enough even below 3 %, and time alone never is.
    slow = ScopeProgress(clock=clock)
    slow.start(1_000_000)
    clock.now += 600
    slow.advance(19)
    assert slow.eta_seconds() is None
    clock.now += 30
    slow.advance(20)
    assert slow.eta_seconds() is not None


def test_paused_time_is_left_out_and_the_eta_is_recomputed_after_a_pause() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(100)
    clock.now += 20
    progress.advance(20)
    assert progress.eta_seconds() == 80.0
    progress.pause()
    clock.now += 3_600  # an hour paused
    assert progress.eta_seconds() is None  # no estimate while paused
    assert progress.active_seconds() == 20.0
    progress.resume()
    clock.now += 20
    progress.advance(40)
    # 40 s of work for 40 %: the paused hour does not count.
    assert progress.active_seconds() == 40.0
    assert progress.eta_seconds() == 60.0


def test_the_eta_is_smoothed_and_counts_down_between_estimates() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(100)
    clock.now += 10
    progress.advance(10)
    first = progress.eta_seconds()
    assert first == 90.0
    # Read again within a second: the same estimate, counted down.
    clock.now += 0.5
    assert progress.eta_seconds() == 89.5
    # A slightly faster stretch moves the estimate only part of the way.
    clock.now += 1.5
    progress.advance(13)
    smoothed = progress.eta_seconds()
    raw = 12 / 0.13 * 0.87
    assert smoothed is not None and raw < smoothed < 88.0
    # A real change of pace (more than half off) replaces it.
    clock.now += 2
    progress.advance(50)
    assert progress.eta_seconds() == pytest.approx(14 / 0.5 * 0.5)


def test_a_continued_run_measures_its_own_pace() -> None:
    clock = Clock()
    progress = ScopeProgress(clock=clock)
    # A Stop left 600 of 1,000 done; the continued run starts there.
    progress.start(1_000, done=600)
    assert progress.percent == 60
    # 0.8.x (unreleased): the earlier work's time is unknown, so the estimate waits for a few
    # steps of this run's own (ETA_MIN_STEPS).
    for done in (610, 620):
        clock.now += 10
        progress.advance(done)
        assert progress.eta_seconds() is None
    clock.now += 20
    progress.advance(640)
    # 40 items in 40 s and 360 left: 360 s, not the 600 done counted as instant work.
    assert progress.eta_seconds() == 360.0


def test_provider_wait_invalidates_the_old_pace_even_between_polls() -> None:
    from beatneat.work_wait import LIMIT, waiting

    clock = Clock()
    progress = ScopeProgress(clock=clock)
    progress.start(200)
    for i in range(1, 21):
        clock.now += 1
        progress.advance(i)
    assert progress.eta_seconds() == pytest.approx(180)
    with progress.waits.observe(), waiting(LIMIT):
        clock.now += 45
        assert progress.eta_seconds() is None
    progress.advance(21)
    assert progress.eta_seconds() is None
    for i in range(22, 29):
        clock.now += 0.25
        progress.advance(i)
    assert progress.eta_seconds() == pytest.approx(43)
    clock.now += 10
    progress.report("Still busy")
    assert progress.eta_seconds() is None


def test_the_job_line_names_the_state() -> None:
    clock = Clock()
    now = datetime(2026, 11, 14, 14, 20)
    progress = ScopeProgress(clock=clock)
    assert job_line(progress) == ""
    progress.start(147_907)
    clock.now += 4_000
    progress.advance(54_321)
    line = job_line(progress, now=now)
    assert line.startswith("54,321 of 147,907 files done · 37% · about ")
    assert "done around" in line
    # 0.8.61: no Stop. A Pause that ended the work ("stopped") reads as paused, with what is left.
    paused = "Paused · 54,321 of 147,907 files done · 37% · 93,586 files left"
    assert job_line(progress, state="paused") == paused
    assert job_line(progress, state="stopped") == paused
    assert job_line(progress, state="stopping").startswith("Pausing at the next safe point")
    assert job_line(progress, state="cancelling").startswith("Cancelling at the next safe point")
    assert "Stop" not in " ".join(
        job_line(progress, state=state, now=now)
        for state in ("running", "pausing", "paused", "stopping", "stopped", "cancelling")
    )
