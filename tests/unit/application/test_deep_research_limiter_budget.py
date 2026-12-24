"""0.7.18: queueing for a shared provider rate limit is neither active research nor a stall.

Six Deep Research lanes share one MusicBrainz limiter (one request per second). About 8 % of
popular songs used to fail with "exceeded its per-track safety budget or stopped receiving
provider progress" because time spent queued for a limiter slot counted against the 180 s
budget and the 45 s stall watchdog. These tests drive the real ``RateLimiter`` with a fake
clock that both the limiter and the watchdog read, so no test sleeps or touches a network.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Thread

import pytest
from sqlalchemy import select

from beatneat.application.deep_research_service import (
    DeepResearchService,
    _ResearchWatchdog,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationRunModel
from beatneat.db.repositories import InventoryRepository
from beatneat.providers.http import ProviderHttpError, RateLimiter
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 9, 28, tzinfo=UTC)
_RECORDING_ID = "5d1a2c3b-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
_RELEASE_ID = "6e2b3d4c-5f6a-4b7c-9d8e-0f1a2b3c4d5e"
_GROUP_ID = "7f3c4e5d-6a7b-4c8d-8e9f-1a2b3c4d5e6f"


class FakeClock:
    """One monotonic clock for the limiter and the watchdog; sleeping advances it."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


class QueuedMusicBrainz:
    """Popular-song MusicBrainz: every request first queues for the shared limiter slot.

    ``requests`` is how many limiter-gated requests the first search makes (a paged release
    browse makes several); ``active_seconds`` is the real work after each slot is granted.
    """

    def __init__(
        self,
        clock: FakeClock,
        limiter: RateLimiter,
        *,
        requests: int,
        active_seconds: float,
        hang_recording_seconds: float = 0.0,
    ) -> None:
        self.clock = clock
        self.limiter = limiter
        self.requests = requests
        self.active_seconds = active_seconds
        self.hang_recording_seconds = hang_recording_seconds
        self.searches = 0
        self.recordings = 0

    def _request(self, is_cancelled: Callable[[], bool] | None) -> None:
        self.limiter.acquire(is_cancelled=is_cancelled)
        self.clock.advance(self.active_seconds)

    def search_recordings(
        self,
        *,
        title: str,
        artist: str | None = None,
        limit: int = 10,
        release_primary_type: object = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[MusicBrainzSearchHit, ...]:
        del title, artist, limit, release_primary_type
        self.searches += 1
        if self.searches == 1:
            for _request in range(self.requests):
                self._request(is_cancelled)
        return (
            MusicBrainzSearchHit(
                recording_id=_RECORDING_ID,
                title="I Got You (I Feel Good)",
                artist_credit="James Brown",
                duration_ms=167000,
                score=1.0,
                retrieved_at=_NOW,
                from_cache=False,
            ),
        )

    def recording(
        self, recording_id: str, *, is_cancelled: Callable[[], bool] | None = None
    ) -> MusicBrainzRecording:
        self.recordings += 1
        if self.hang_recording_seconds:
            # A provider that genuinely stops answering: the request thread polls the
            # cancellation check exactly as ``_call_cancellable`` does, without a limiter wait.
            self.clock.advance(self.hang_recording_seconds)
            if is_cancelled is not None and is_cancelled():
                raise ProviderHttpError(
                    "Provider request was cancelled.",
                    status=None,
                    retryable=False,
                    failure_kind="cancelled",
                )
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="I Got You (I Feel Good)",
            artist_credit="James Brown",
            duration_ms=167000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="I Got You (I Feel Good)",
                    date="1966-01-01",
                    country="US",
                    status="Official",
                    release_group_id=_GROUP_ID,
                    release_group_title="I Got You (I Feel Good)",
                    release_group_first_release_date="1966-01-01",
                    secondary_types=(),
                    primary_type="Album",
                ),
            ),
            retrieved_at=_NOW,
            from_cache=False,
        )


def _seed(session_factory: SessionFactory, path: Path) -> None:
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=167.0,
            generated_at=_NOW,
        )
        session.commit()


def _research(
    tmp_path: Path,
    clock: FakeClock,
    provider: QueuedMusicBrainz,
) -> tuple[object, IdentificationRunModel, SessionFactory]:
    path = tmp_path / "James Brown - I Got You (I Feel Good).mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed(session_factory, path)
    outcome = DeepResearchService(
        session_factory=session_factory,
        musicbrainz=provider,
        now=lambda: _NOW,
        maximum_elapsed_seconds=180,
        maximum_stall_seconds=45,
        monotonic_clock=clock.monotonic,
        sleep=clock.sleep,
    ).identify(path)
    with session_factory() as session:
        run = session.scalar(select(IdentificationRunModel))
    assert run is not None
    return outcome, run, session_factory


def _busy_limiter(clock: FakeClock, *, interval: float, first_wait: float) -> RateLimiter:
    """A shared limiter other lanes keep busy: the first request waits ``first_wait``."""

    limiter = RateLimiter(requests_per_second=1.0 / interval, clock=clock)
    limiter.acquire()  # another lane's request
    clock.advance(interval - first_wait)
    return limiter


def test_limiter_queueing_is_not_charged_to_the_budget_or_the_stall_watchdog(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    # Five requests, each queued 60 s (longer than the 45 s stall limit) behind other lanes,
    # each followed by 4 s of real work: 300 s queued, 20 s active, 320 s elapsed (> 180 s).
    limiter = _busy_limiter(clock, interval=64.0, first_wait=60.0)
    provider = QueuedMusicBrainz(clock, limiter, requests=5, active_seconds=4.0)

    outcome, run, _factory = _research(tmp_path, clock, provider)

    assert outcome.disposition != "failed_retryable"  # type: ignore[attr-defined]
    assert outcome.timed_out is False  # type: ignore[attr-defined]
    assert outcome.limiter_wait_seconds == pytest.approx(300.0)  # type: ignore[attr-defined]
    assert provider.recordings >= 1  # research went on after the queueing
    assert run.status == "completed"
    assert run.summary is not None
    assert "Timing: 320.0 s elapsed, 20.0 s active research, 300.0 s queued" in run.summary
    assert "shared provider rate limits" in run.summary


def test_a_genuinely_stalled_provider_request_still_times_out(tmp_path: Path) -> None:
    clock = FakeClock()
    # The search queues 100 s for its slot (not a stall), then the recording request hangs
    # for 46 s with no limiter wait: that is a real stall.
    limiter = _busy_limiter(clock, interval=101.0, first_wait=100.0)
    provider = QueuedMusicBrainz(
        clock, limiter, requests=1, active_seconds=1.0, hang_recording_seconds=46.0
    )

    outcome, run, factory = _research(tmp_path, clock, provider)

    assert outcome.disposition == "failed_retryable"  # type: ignore[attr-defined]
    assert outcome.timed_out is True  # type: ignore[attr-defined]
    assert outcome.limiter_wait_seconds == pytest.approx(100.0)  # type: ignore[attr-defined]
    assert "no provider progress for 45 s" in outcome.summary  # type: ignore[attr-defined]
    assert "safety budget" in outcome.summary  # type: ignore[attr-defined]
    assert run.final_disposition == "failed_retryable"
    assert run.summary_kind == "budget_timeout"
    assert run.summary is not None and "100.0 s queued" in run.summary
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(
            tmp_path / "James Brown - I Got You (I Feel Good).mp3"
        )
    assert inventory is not None and inventory.identification_state == "failed"


def test_the_absolute_wall_clock_ceiling_still_ends_a_track_that_only_queues(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    # Twelve 60 s waits with 1 s of work each: never stalled and only ~9 s active, but the
    # 540 s ceiling (three 180 s budgets) ends the track during the ninth wait.
    limiter = _busy_limiter(clock, interval=61.0, first_wait=60.0)
    provider = QueuedMusicBrainz(clock, limiter, requests=12, active_seconds=1.0)

    outcome, run, _factory = _research(tmp_path, clock, provider)

    assert outcome.disposition == "failed_retryable"  # type: ignore[attr-defined]
    assert outcome.timed_out is True  # type: ignore[attr-defined]
    assert "540 s absolute ceiling" in outcome.summary  # type: ignore[attr-defined]
    assert outcome.limiter_wait_seconds == pytest.approx(532.0, abs=0.5)  # type: ignore[attr-defined]
    assert provider.recordings == 0
    assert run.summary is not None and "540.0 s elapsed" in run.summary


def test_active_research_beyond_the_budget_still_times_out(tmp_path: Path) -> None:
    clock = FakeClock()
    # No queueing at all: five 40 s stretches of real work, each shorter than the 45 s stall
    # limit, add up to 200 s and exceed the 180 s active budget.
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)
    provider = QueuedMusicBrainz(clock, limiter, requests=5, active_seconds=40.0)

    outcome, _run, _factory = _research(tmp_path, clock, provider)

    assert outcome.disposition == "failed_retryable"  # type: ignore[attr-defined]
    assert "180 s of active research" in outcome.summary  # type: ignore[attr-defined]
    assert outcome.limiter_wait_seconds == pytest.approx(0.0)  # type: ignore[attr-defined]


def test_overlapping_parallel_waits_are_charged_once_and_expiry_latches() -> None:
    clock = FakeClock()
    watchdog = _ResearchWatchdog.start(
        user_cancelled=lambda: False,
        maximum_elapsed_seconds=180,
        maximum_stall_seconds=45,
        clock=clock.monotonic,
    )
    assert watchdog.maximum_wall_clock_seconds == 540
    cancellation = watchdog.cancellation()

    # Two catalog threads queue at once (Wikidata and Apple share one lane's watchdog).
    watchdog.provider_wait_started()
    clock.advance(30)
    watchdog.provider_wait_started()
    clock.advance(40)  # 70 s queued: past the stall limit, yet not stalled
    assert not cancellation()
    watchdog.provider_wait_finished()
    clock.advance(20)
    watchdog.provider_wait_finished()
    assert watchdog.limiter_wait_seconds == pytest.approx(90.0)
    assert watchdog.active_seconds() == pytest.approx(0.0)

    with watchdog.outage_wait():
        clock.advance(100)
    assert watchdog.outage_wait_seconds == pytest.approx(100.0)
    assert not watchdog.timed_out

    clock.advance(46)  # a real stall after the last wait ended
    assert watchdog.expiry == "stall"
    watchdog.heartbeat()  # late progress cannot revive a track that already expired
    assert watchdog.expiry == "stall"
    assert cancellation()


def test_parallel_catalog_threads_report_their_limiter_waits_to_one_watchdog() -> None:
    clock = FakeClock()
    watchdog = _ResearchWatchdog.start(
        user_cancelled=lambda: False,
        maximum_elapsed_seconds=180,
        maximum_stall_seconds=45,
        clock=clock.monotonic,
    )
    cancellation = watchdog.cancellation()
    started = Barrier(3)
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)

    def catalog() -> None:
        started.wait(timeout=2.0)
        limiter.acquire(is_cancelled=cancellation)

    threads = [Thread(target=catalog) for _ in range(2)]
    for thread in threads:
        thread.start()
    started.wait(timeout=2.0)
    for thread in threads:
        thread.join(timeout=5.0)

    # The second thread queued behind the first for the 1 s interval; both waits were seen.
    assert watchdog.limiter_wait_seconds == pytest.approx(1.0)
    assert not watchdog.timed_out
