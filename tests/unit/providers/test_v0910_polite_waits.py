"""0.9.10: a service that asks for a wait, or refuses, is left alone by every job.

Fake clocks and recording transports only: no network, no real sleeps.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from beatneat.application import provider_runtime
from beatneat.config import UserSettings
from beatneat.providers.http import (
    CircuitBreakerPolicy,
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
    RetryPolicy,
)

REQUEST = HttpRequest("GET", "https://music.example.invalid/song", {}, None, 5.0)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Service:
    """A service's answers in order (the last one again and again), and when it was asked."""

    def __init__(self, clock: FakeClock, *answers: tuple[int, dict[str, str], bytes]) -> None:
        self.clock = clock
        self.answers = list(answers)
        self.asked: list[float] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.asked.append(self.clock.now)
        status, headers, body = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return HttpResponse(status, headers, body, request.url)


class Kept:
    """What outlives a restart: the seconds of the last cooldown."""

    def __init__(self) -> None:
        self.seconds = 0.0

    def load_cooldown_seconds(self) -> float:
        return self.seconds

    def record_open(self, cooldown_seconds: float) -> None:
        self.seconds = cooldown_seconds

    def record_closed(self) -> None:
        self.seconds = 0.0


FINE = (200, {}, b'{"id": "synthetic"}')


def busy(seconds: str, status: int = 429) -> tuple[int, dict[str, str], bytes]:
    return status, {"retry-after": seconds}, b"{}"


def jobs(
    service: Service, *, attempts: int = 3, kept: Kept | None = None, busy_retries: int = 0
) -> tuple[Callable[[], JsonHttpClient], ProviderCircuitBreaker]:
    """A new job's client each time; the pace and the pause are everybody's."""

    clock = service.clock
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)
    breaker = ProviderCircuitBreaker("Synthetic", clock=clock, persistence=kept)

    def job() -> JsonHttpClient:
        return JsonHttpClient(
            transport=service,
            rate_limiter=limiter,
            retry_policy=RetryPolicy(max_attempts=attempts),
            clock=clock,
            circuit_breaker=breaker,
            busy_retries=busy_retries,
        )

    return job, breaker


def refused(job: Callable[[], JsonHttpClient]) -> ProviderHttpError:
    with pytest.raises(ProviderHttpError) as failed:
        job().request_json(REQUEST)
    return failed.value


# ---- the wait a service names ------------------------------------------------------------------


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("status", [429, 503, 403])
def test_a_long_wait_holds_for_every_job(attempts: int, status: int) -> None:
    clock = FakeClock()
    service = Service(clock, busy("120", status), FINE)
    job, breaker = jobs(service, attempts=attempts)

    assert refused(job).status == status
    for _ in range(3):
        failed = refused(job)
        assert (failed.failure_kind, failed.retryable) == ("circuit_breaker", True)
    assert service.asked == [100.0]
    assert breaker.snapshot()["cooldown_remaining_seconds"] == 120.0

    clock.now = 220.0
    assert job().request_json(REQUEST) == {"id": "synthetic"}


@pytest.mark.parametrize(("attempts", "asked"), [(3, [100.0, 105.0, 106.0]), (1, [100.0, 105.0])])
def test_a_short_wait_is_sat_out_by_the_next_request(attempts: int, asked: list[float]) -> None:
    clock = FakeClock()
    service = Service(clock, busy("5"), FINE)
    job, _breaker = jobs(service, attempts=attempts)

    if attempts == 1:
        refused(job)
    else:
        job().request_json(REQUEST)
    job().request_json(REQUEST)
    assert service.asked == asked


def test_a_wait_may_be_a_date() -> None:
    clock = FakeClock()
    until = format_datetime(datetime.now(UTC) + timedelta(minutes=10), usegmt=True)
    service = Service(clock, busy(until), FINE)
    job, breaker = jobs(service)
    refused(job)
    refused(job)
    assert service.asked == [100.0]
    remaining = breaker.snapshot()["cooldown_remaining_seconds"]
    assert isinstance(remaining, float) and 590 < remaining <= 600


def test_a_long_wait_outlives_a_restart_a_new_policy_and_a_late_answer() -> None:
    clock = FakeClock()
    kept = Kept()
    job, breaker = jobs(Service(clock, busy("1200")), kept=kept)
    refused(job)
    breaker.record_success()  # a request that was already under way
    assert kept.seconds == 1200.0

    service = Service(clock, FINE)
    job, breaker = jobs(service, kept=kept)
    breaker.set_policy(CircuitBreakerPolicy(maximum_cooldown_seconds=60.0))
    clock.now += 600.0
    refused(job)
    assert not service.asked
    clock.now += 600.0
    job().request_json(REQUEST)


def test_a_busy_copy_of_musicbrainz_is_not_asked_before_its_wait_is_over() -> None:
    clock = FakeClock()
    service = Service(clock, busy("20", 503), FINE)
    job, _breaker = jobs(service, attempts=1, busy_retries=3)
    job().request_json(REQUEST)
    assert service.asked == [100.0, 120.0]

    service = Service(clock, busy("60", 503), FINE)
    job, _breaker = jobs(service, attempts=1, busy_retries=3)
    refused(job)
    refused(job)
    assert len(service.asked) == 1


def test_a_cancelled_probe_leaves_the_service_reachable() -> None:
    clock = FakeClock()
    service = Service(clock, (500, {}, b""), (500, {}, b""), FINE)
    job, _breaker = jobs(service, attempts=1)
    refused(job)
    refused(job)  # the shared cooldown starts
    clock.now += 60.0
    cancelled = iter([False])
    request = HttpRequest(
        "GET", REQUEST.url, {}, None, 5.0, is_cancelled=lambda: next(cancelled, True)
    )
    with pytest.raises(ProviderHttpError) as failed:
        job().request_json(request)
    assert failed.value.failure_kind == "cancelled"
    job().request_json(REQUEST)


# ---- refusals ------------------------------------------------------------------------------------

PAGE = b"\n<!DOCTYPE html><html><title>Are you a robot?</title></html>"


@pytest.mark.parametrize(
    "answer",
    [
        (403, {}, b""),
        (403, {"x-ratelimit-remaining": "0"}, b"{}"),
        (200, {}, PAGE),
        (200, {"content-type": "text/html; charset=utf-8"}, b"Please wait"),
    ],
    ids=["forbidden", "quota", "challenge", "page_by_its_type"],
)
def test_refusals_in_a_row_pause_the_service_for_every_job(
    answer: tuple[int, dict[str, str], bytes],
) -> None:
    clock = FakeClock()
    service = Service(clock, answer, answer, FINE)
    job, _breaker = jobs(service)
    for _ in range(2):
        with pytest.raises((ProviderHttpError, ProviderResponseError)):
            job().request_json(REQUEST)
    for _ in range(3):
        assert refused(job).failure_kind == "circuit_breaker"
    assert service.asked == [100.0, 101.0]
    clock.now += 45.0
    assert job().request_json(REQUEST) == {"id": "synthetic"}


@pytest.mark.parametrize("answer", [(200, {}, b"not-json"), (200, {}, b"[]"), (404, {}, PAGE)])
def test_one_songs_odd_answer_pauses_nothing(answer: tuple[int, dict[str, str], bytes]) -> None:
    clock = FakeClock()
    service = Service(clock, answer)
    job, _breaker = jobs(service)
    for _ in range(4):
        with pytest.raises((ProviderHttpError, ProviderResponseError)):
            job().request_json(REQUEST)
    assert len(service.asked) == 4


def test_a_single_refusal_between_answers_pauses_nothing() -> None:
    clock = FakeClock()
    forbidden = (403, {}, b"")
    service = Service(clock, forbidden, FINE, forbidden, FINE)
    job, _breaker = jobs(service)
    assert refused(job).retryable is False
    job().request_json(REQUEST)
    refused(job)
    job().request_json(REQUEST)
    assert len(service.asked) == 4


# ---- one pace for Apple --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate", "song_waits"), [(0.3, 10.0 / 3), (1.0, 1.0 / 0.34)], ids=["default", "faster_covers"]
)
def test_apple_is_asked_at_one_pace_by_songs_and_covers(
    monkeypatch: pytest.MonkeyPatch, rate: float, song_waits: float
) -> None:
    clock = FakeClock()
    monkeypatch.setattr(provider_runtime, "_SHARED_LIMITERS", {})
    monkeypatch.setattr(
        provider_runtime, "RateLimiter", lambda **options: RateLimiter(**options, clock=clock)
    )
    settings = UserSettings(itunes_requests_per_second=rate)
    songs = provider_runtime._apple_song_limiter(settings, 0.34)
    assert songs is provider_runtime._apple_song_limiter(settings, 0.34)
    covers = provider_runtime._shared_rate_limiter("itunes", rate)
    asked: list[tuple[str, float]] = []
    for name in ("song", "cover", "song", "cover", "cover", "song"):
        (songs if name == "song" else covers).acquire()
        asked.append((name, clock.now))
    moments = [at for _name, at in asked]
    apart = [later - before for before, later in itertools.pairwise(moments)]
    assert min(apart) >= 1.0 / rate - 1e-9
    of_songs = [at for name, at in asked if name == "song"]
    between = [later - before for before, later in itertools.pairwise(of_songs)]
    assert min(between) >= song_waits - 1e-9
    songs.hold(5.0)
    before = clock.now
    covers.acquire()
    assert clock.now - before >= 5.0
