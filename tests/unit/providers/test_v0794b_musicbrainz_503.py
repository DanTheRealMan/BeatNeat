"""0.7.94 part B (A1): MusicBrainz HTTP 503 answers slow the shared limiter down, and
the shared circuit breakers' threshold and longest cooldown are settings.

Example: during a long Various Artists run, 971 MusicBrainz 503 answers opened the shared
breaker, which then blocked 4,859 lookups. With ``musicbrainz_503_backoff =
slow_down`` a 503 halves the shared MusicBrainz limiter's rate for 60 s, then the rate climbs back
step by step; the request is retried per its retry policy, and a 503 counts toward the breaker only
inside the slowed window. Fake clocks and transports only: no network, no real sleeps.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application import provider_runtime
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.http import (
    SLOW_DOWN_SECONDS,
    CircuitBreakerPolicy,
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderHttpError,
    RateLimiter,
    RetryPolicy,
)

_WALL = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
_REQUEST = HttpRequest(
    method="GET",
    url="https://musicbrainz.org/ws/2/recording/synthetic",
    headers={},
    body=None,
    timeout=5,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class SequenceTransport:
    def __init__(self, statuses: list[int]) -> None:
        self.statuses = statuses
        self.sent = 0

    def send(self, request: HttpRequest) -> HttpResponse:
        self.sent += 1
        status = self.statuses.pop(0)
        body = b'{"id": "synthetic"}' if status == 200 else b"busy"
        response = HttpResponse(status=status, headers={}, body=body)
        return replace(response, final_url=request.url) if status == 200 else response


@pytest.fixture(autouse=True)
def _default_breaker_policy() -> Iterator[None]:
    yield
    provider_runtime.configure_shared_providers(UserSettings())


def _client(
    statuses: list[int], *, slow_down: bool, clock: FakeClock, attempts: int = 3
) -> tuple[JsonHttpClient, RateLimiter, ProviderCircuitBreaker, SequenceTransport]:
    limiter = RateLimiter(requests_per_second=1.0, clock=clock, wall_clock=lambda: _WALL)
    breaker = ProviderCircuitBreaker("MusicBrainz", clock=clock)
    transport = SequenceTransport(statuses)
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=limiter,
        retry_policy=RetryPolicy(max_attempts=attempts, base_delay_seconds=0.5),
        clock=clock,
        circuit_breaker=breaker,
        slow_down_on_service_unavailable=slow_down,
    )
    return client, limiter, breaker, transport


# ---- the limiter's slow-down ---------------------------------------------------------------


def test_a_503_halves_the_rate_for_60_seconds_then_it_climbs_back() -> None:
    clock = FakeClock()
    limiter = RateLimiter(requests_per_second=1.0, clock=clock, wall_clock=lambda: _WALL)
    assert limiter.statistics()["slow_down"] == {
        "current_requests_per_second": 1.0,
        "slowed": False,
        "recovering": False,
        "slowed_until": None,
        "slowed_remaining_seconds": 0.0,
        "status_503_count": 0,
        "status_503_counted_toward_breaker": 0,
    }

    assert limiter.record_service_unavailable() is False  # the first 503: not counted
    assert limiter.current_requests_per_second() == pytest.approx(0.5)
    assert limiter.is_slowed()
    slow_down = limiter.statistics()["slow_down"]
    assert slow_down["slowed"] is True  # type: ignore[index]
    assert slow_down["slowed_until"] == "2026-11-01T12:01:00Z"  # type: ignore[index]
    assert slow_down["status_503_count"] == 1  # type: ignore[index]

    clock.now += 30
    assert limiter.record_service_unavailable() is True  # inside the window: it counts
    assert limiter.current_requests_per_second() == pytest.approx(0.25)
    clock.now += SLOW_DOWN_SECONDS  # the window (renewed by the second 503) ends
    assert not limiter.is_slowed()
    assert limiter.current_requests_per_second() == pytest.approx(0.25)
    assert limiter.statistics()["slow_down"]["recovering"] is True  # type: ignore[index]
    clock.now += 10
    assert limiter.current_requests_per_second() == pytest.approx(0.35)  # +0.1 per 10 s
    clock.now += 60
    assert limiter.current_requests_per_second() == pytest.approx(0.95)
    clock.now += 10
    assert limiter.current_requests_per_second() == 1.0  # never above the configured rate
    final = limiter.statistics()["slow_down"]
    assert final["recovering"] is False and final["slowed"] is False  # type: ignore[index]
    assert final["status_503_count"] == 2  # type: ignore[index]
    assert final["status_503_counted_toward_breaker"] == 1  # type: ignore[index]


def test_the_rate_never_drops_below_an_eighth_and_after_recovery_a_503_is_first_again() -> None:
    clock = FakeClock()
    limiter = RateLimiter(requests_per_second=0.8, clock=clock)
    for _ in range(6):
        limiter.record_service_unavailable()
    assert limiter.current_requests_per_second() == pytest.approx(0.1)  # 0.8 / 8
    clock.now += SLOW_DOWN_SECONDS + 100
    assert limiter.current_requests_per_second() == 0.8
    assert limiter.record_service_unavailable() is False


def test_the_slowed_rate_spaces_the_requests() -> None:
    clock = FakeClock()
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)
    limiter.acquire()
    limiter.record_service_unavailable()
    limiter.acquire()
    assert clock.sleeps == [2.0]  # half the rate: two seconds apart


# ---- the client ------------------------------------------------------------------------------


def test_503s_then_200_complete_the_request_and_never_open_the_breaker_in_slow_down() -> None:
    clock = FakeClock()
    client, limiter, breaker, transport = _client([503, 503, 200], slow_down=True, clock=clock)

    assert client.request_json(_REQUEST) == {"id": "synthetic"}

    assert transport.sent == 3
    snapshot = breaker.snapshot()
    assert snapshot["state"] == "closed" and snapshot["open_count"] == 0
    assert snapshot["retryable_failure_count"] == 1  # only the 503 inside the window counted
    assert snapshot["consecutive_failures"] == 0  # the 200 reset it
    statistics = limiter.statistics()["slow_down"]
    assert statistics["status_503_count"] == 2  # type: ignore[index]
    assert statistics["current_requests_per_second"] == pytest.approx(0.25)  # type: ignore[index]


def test_the_same_503s_open_the_breaker_in_breaker_mode() -> None:
    clock = FakeClock()
    client, limiter, breaker, transport = _client([503, 503, 200], slow_down=False, clock=clock)

    with pytest.raises(ProviderHttpError) as refused:
        client.request_json(_REQUEST)

    assert refused.value.failure_kind == "circuit_breaker"
    assert transport.sent == 2
    assert breaker.snapshot()["open_count"] == 1
    assert limiter.statistics()["slow_down"]["status_503_count"] == 0  # type: ignore[index]
    assert limiter.current_requests_per_second() == 1.0


def test_a_burst_inside_the_slowed_window_still_opens_the_breaker() -> None:
    clock = FakeClock()
    client, _limiter, breaker, _transport = _client([503, 503, 503], slow_down=True, clock=clock)

    with pytest.raises(ProviderHttpError) as refused:
        client.request_json(_REQUEST)

    assert refused.value.status == 503
    assert breaker.snapshot()["open_count"] == 1  # the second and third 503 counted


def test_a_single_503_per_window_never_counts() -> None:
    clock = FakeClock()
    client, _limiter, breaker, _transport = _client(
        [503, 200, 503, 200], slow_down=True, clock=clock, attempts=2
    )
    assert client.request_json(_REQUEST) == {"id": "synthetic"}
    clock.now += SLOW_DOWN_SECONDS + 100  # the window ended and the rate recovered
    assert client.request_json(_REQUEST) == {"id": "synthetic"}
    assert breaker.snapshot()["retryable_failure_count"] == 0


def test_other_statuses_keep_the_breaker_rules_in_slow_down() -> None:
    clock = FakeClock()
    client, limiter, breaker, _transport = _client([502, 502, 200], slow_down=True, clock=clock)

    with pytest.raises(ProviderHttpError):
        client.request_json(_REQUEST)

    assert breaker.snapshot()["open_count"] == 1
    assert limiter.statistics()["slow_down"]["status_503_count"] == 0  # type: ignore[index]


# ---- the settings ----------------------------------------------------------------------------


def _factory(tmp_path: Path) -> object:
    return create_session_factory(create_database(tmp_path / "providers.sqlite3"))


def test_the_backoff_setting_reaches_the_musicbrainz_client_only(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    default = provider_runtime.musicbrainz_http_client(UserSettings(), factory)  # type: ignore[arg-type]
    assert default._slow_down_on_service_unavailable is True
    breaker = provider_runtime.musicbrainz_http_client(
        UserSettings(musicbrainz_503_backoff="breaker"),
        factory,  # type: ignore[arg-type]
    )
    assert breaker._slow_down_on_service_unavailable is False
    mirror = provider_runtime.musicbrainz_http_client(
        UserSettings(musicbrainz_mirror_url="http://127.0.0.1:5000"),
        factory,  # type: ignore[arg-type]
    )
    # 0.7.99 (unreleased): the mirror's client stands behind the musicbrainz.org fallback.
    assert mirror._mirror_client._slow_down_on_service_unavailable is True  # type: ignore[attr-defined]


def test_breaker_settings_reach_an_existing_shared_breaker(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    breaker = provider_runtime._shared_circuit_breaker("Synthetic v0794b", factory)  # type: ignore[arg-type]
    assert breaker.policy == CircuitBreakerPolicy()  # 2 failures, 45 s, at most 300 s

    provider_runtime.configure_shared_providers(
        UserSettings(breaker_failure_threshold=4, breaker_max_cooldown_seconds=900)
    )

    assert breaker.policy == CircuitBreakerPolicy(
        failure_threshold=4, cooldown_seconds=45.0, maximum_cooldown_seconds=900.0
    )
    failure = ProviderHttpError("busy", status=503, retryable=True)
    for _ in range(3):
        breaker.before_request()
        breaker.record_failure(failure)
    assert breaker.snapshot()["state"] == "closed"
    breaker.before_request()
    breaker.record_failure(failure)
    assert breaker.snapshot()["state"] == "open"
    # A breaker built afterwards takes the current policy too.
    later = provider_runtime._shared_circuit_breaker("Synthetic v0794b later", factory)  # type: ignore[arg-type]
    assert later.policy.failure_threshold == 4


def test_building_a_client_applies_the_current_breaker_settings(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    breaker = provider_runtime._shared_circuit_breaker("MusicBrainz", factory)  # type: ignore[arg-type]
    provider_runtime.musicbrainz_http_client(
        UserSettings(breaker_failure_threshold=1, breaker_max_cooldown_seconds=60),
        factory,  # type: ignore[arg-type]
    )
    assert breaker.policy.failure_threshold == 1
    assert breaker.policy.maximum_cooldown_seconds == 60.0


def test_a_lower_maximum_shortens_a_running_cooldown() -> None:
    clock = FakeClock()
    breaker = ProviderCircuitBreaker(
        "Synthetic",
        policy=CircuitBreakerPolicy(cooldown_seconds=45.0, maximum_cooldown_seconds=1800.0),
        clock=clock,
    )
    failure = ProviderHttpError("busy", status=503, retryable=True)
    for _ in range(6):  # repeated openings double the cooldown: 45, 90, ... capped at 1800 s
        breaker.record_failure(failure)
    assert breaker.snapshot()["cooldown_remaining_seconds"] > 600
    breaker.set_policy(CircuitBreakerPolicy(maximum_cooldown_seconds=120.0))
    assert breaker.snapshot()["cooldown_remaining_seconds"] == pytest.approx(120.0)


def test_system_activity_reports_the_slow_down_and_the_service_applies_the_breaker_settings(
    tmp_path: Path,
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.update_settings({"breaker_failure_threshold": 6})
        breaker = provider_runtime._shared_circuit_breaker(
            "Synthetic activity v0794b", service.session_factory
        )
        service._settings()
        assert breaker.policy.failure_threshold == 6
        limiter = provider_runtime._shared_rate_limiter("musicbrainz-test-v0794b", 1.0)
        limiter.record_service_unavailable()
        entry = next(
            item
            for item in service.system_activity()["provider_limiters"]
            if item["provider"] == "musicbrainz-test-v0794b"
        )
        assert entry["slow_down"]["status_503_count"] == 1
        assert entry["slow_down"]["slowed"] is True
        assert entry["slow_down"]["current_requests_per_second"] == pytest.approx(0.5)
    finally:
        service.close()
