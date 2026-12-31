"""A reader of a job never has to guess whether a worker has reported anything."""

from beatneat.application.job_progress import ScopeProgress, job_line


def test_counting_becomes_measured_without_losing_time_or_position() -> None:
    now = 0.0
    job = ScopeProgress(clock=lambda: now)
    job.start(None)
    now = 3.0
    job.advance(12_345)
    line = job_line(job)
    assert "12,345" in line and "3 seconds" in line and "%" not in line
    now = 5.0
    job.advance(0, 300_000)
    assert job.done == 12_345
    assert "12,345 of 300,000" in job_line(job)
    job.advance(1, 300_000)
    assert job.done == 12_345


def test_waiting_is_distinct_from_silence_and_excluded_from_speed() -> None:
    now = 0.0
    job = ScopeProgress(clock=lambda: now)
    job.start(100)
    now = 5.0
    job.advance(56)
    job.wait("Plex")
    now = 50.0
    job.wait("Plex")
    line = job_line(job)
    assert "Plex" in line and "45 seconds" in line
    assert "left" not in line and job.eta_seconds() is None
    job.wait(None)
    assert job.active_seconds() == 5
    job.advance(57)
    now += 20
    assert "No news for 20 seconds" in job_line(job)
    assert "57 of 100" in job_line(job)
    assert "left" not in job_line(job)
    job.advance(58)
    assert "No news" not in job_line(job)


def test_long_job_uses_recent_speed_and_does_not_guess_for_a_silent_worker() -> None:
    now = 0.0
    job = ScopeProgress(clock=lambda: now)
    job.start(300_000)
    now = 11.0
    assert "Estimating" not in job_line(job)
    assert "11 seconds" in job_line(job)
    now = 500.0
    job.advance(100_000)
    for i in range(1, 21):
        now += 2
        job.advance(100_000 + 2_000 * i)
        job.eta_seconds()
    eta = job.eta_seconds()
    assert eta is not None and 155 < eta < 170
    now += 15
    assert job.eta_seconds() is None
    assert "No news for 15 seconds" in job_line(job)
    job.pause()
    now += 800
    assert "No news" not in job_line(job, state="paused")
