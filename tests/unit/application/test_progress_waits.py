"""Only simulated waits. No requests leave the fake provider."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.application.plex_integration import PlexReadRetry, PlexUnavailableError
from beatneat.application.volume_reachability import wait_for_volumes
from beatneat.providers.http import HttpRequest, JsonHttpClient


def test_plex_retry_and_drive_wait_do_not_replace_counts_or_leak_across_jobs() -> None:
    now = 0.0
    job = ScopeProgress(clock=lambda: now)
    other = ScopeProgress(clock=lambda: now)
    job.start(100)
    job.advance(56)
    other.start(None)
    seen = []

    def sleep(delay: float) -> None:
        nonlocal now
        seen.append(job_line(job))
        assert "Plex" not in job_line(other)
        now += delay

    read = Mock(side_effect=[PlexUnavailableError("missing", cause="timeout"), 7])
    with job.waits.observe():
        assert PlexReadRetry(sleep=sleep, clock=lambda: now).run(read) == 7
        assert (
            seen[0]
            == "56 of 100 files done · Waiting for Plex · 0 seconds waiting. Next try in 2 s."
        )
        resumed = job_line(job)
        assert resumed.startswith("56 of 100 files done · 56%") and "Plex" not in resumed
        wait_for_volumes(
            [Path("Example")],
            wait_seconds=7,
            sleep=sleep,
            clock=lambda: now,
            answers=lambda _: False,
        )
        assert seen[-1].startswith("56 of 100 files done · ") and "%" not in seen[-1]
        assert "drive" in seen[-1] and "Example" not in seen[-1]
    assert not job.snapshot().waiting
    assert job_line(job).startswith("56 of 100 files done · 56%")


def test_provider_limit_is_named_only_during_acquisition_and_clears_on_error() -> None:
    job = ScopeProgress()
    job.start(None)
    limiter, transport = Mock(), Mock()
    limiter.requests_per_second = 1
    transport.check = None
    client = JsonHttpClient(transport=transport, rate_limiter=limiter)

    def delayed(**_kwargs: object) -> None:
        assert "MusicBrainz allows one question a second" in job_line(job)
        raise RuntimeError("cancelled")

    limiter.acquire.side_effect = delayed
    with job.waits.observe(), pytest.raises(RuntimeError, match="cancelled"):
        client.request_json(HttpRequest("GET", "https://musicbrainz.org/", {}, None, 1))
    assert not job.snapshot().waiting
    transport.send.assert_not_called()
