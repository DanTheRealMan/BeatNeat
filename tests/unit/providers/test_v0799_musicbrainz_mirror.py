"""0.7.99 (unreleased): the MusicBrainz mirror's fallback and health.

Example: a local mirror's WSL distro hung (port 5000 refused); every lookup
failed with "Provider transport failed" or "MusicBrainz mirror is in a shared temporary
cooldown" and nothing in system.status said so. Now a request the mirror does not answer goes
to musicbrainz.org at its own one request per second (``musicbrainz_mirror_fallback`` =
``public_rate_limited``), waits for the mirror (``wait``) or fails (``fail``), and the mirror's
health is in system.status. Fake transports only: neither musicbrainz.org nor a mirror is asked.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import provider_runtime
from beatneat.application.musicbrainz_mirror_health import TRACKER, MirrorHealthTracker
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    RateLimiter,
)
from beatneat.providers.musicbrainz_mirror import (
    MirrorFallbackClient,
    MirrorFallbackPolicy,
    mirror_unavailable,
)

MIRROR = "http://127.0.0.1:5000/ws/2"
ARTIST = "89ad4ac3-39f7-470e-963a-56509c546377"


def _request(url: str = f"{MIRROR}/artist/{ARTIST}?fmt=json") -> HttpRequest:
    return HttpRequest(
        method="GET",
        url=url,
        headers={"Accept": "application/json", "User-Agent": "BeatNeat/test"},
        body=None,
        timeout=10,
    )


class _Client:
    """A JsonHttpClient stand-in: answers or raises, and records what it was asked."""

    requests_per_second = 10.0

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.asked: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.asked.append(request)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return dict(outcome)


class _Observer:
    def __init__(self) -> None:
        self.events: list[tuple[Any, ...]] = []

    def mirror_answered(self) -> None:
        self.events.append(("answered",))

    def mirror_unavailable(self, cause: str, message: str) -> None:
        self.events.append(("unavailable", cause))

    def public_fallback(self, succeeded: bool, message: str | None = None) -> None:
        self.events.append(("fallback", succeeded))

    def mirror_waited(self, seconds: float) -> None:
        self.events.append(("waited", seconds))


def _down(kind: str = "network", status: int | None = None) -> ProviderHttpError:
    return ProviderHttpError(
        "Provider transport failed." if kind == "network" else "down",
        status=status,
        retryable=True,
        failure_kind=kind,  # type: ignore[arg-type]
    )


def _client(
    mirror: _Client, public: _Client | None, mode: str = "public_rate_limited", **extra: Any
) -> tuple[MirrorFallbackClient, _Observer]:
    observer = _Observer()
    client = MirrorFallbackClient(
        mirror=mirror,  # type: ignore[arg-type]
        mirror_base=MIRROR,
        public=None if public is None else (lambda: public),  # type: ignore[arg-type,return-value]
        policy=MirrorFallbackPolicy(mode=mode, wait_seconds=extra.pop("wait_seconds", 300)),
        observer=observer,
        user_agent="BeatNeat/test (https://github.com/DanTheRealMan/beatneat)",
        **extra,
    )
    return client, observer


def test_a_mirror_that_does_not_answer_falls_back_to_musicbrainz_org() -> None:
    mirror = _Client(_down())
    public = _Client({"id": ARTIST, "name": "Various Artists"})
    client, observer = _client(mirror, public)

    payload = client.request_json(_request())

    assert payload["name"] == "Various Artists"
    (sent,) = public.asked
    assert sent.url == f"https://musicbrainz.org/ws/2/artist/{ARTIST}?fmt=json"
    assert sent.headers["User-Agent"] == "BeatNeat/test"
    assert observer.events == [("unavailable", "network"), ("fallback", True)]
    assert client.requests_per_second == 10.0  # the mirror's (the gateways' check is public-only)


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (_down("circuit_breaker"), "circuit_breaker"),
        (_down("http", 503), "http_503"),
        (_down("http", 502), "http_502"),
    ],
)
def test_a_cooldown_and_a_503_count_as_not_answering(error: ProviderHttpError, cause: str) -> None:
    assert mirror_unavailable(error) == cause
    client, observer = _client(_Client(error), _Client({"ok": True}))
    assert client.request_json(_request()) == {"ok": True}
    assert observer.events[0] == ("unavailable", cause)


def test_the_mirror_answer_stands_and_a_public_failure_is_raised() -> None:
    not_found = ProviderHttpError(
        "Provider returned HTTP 404.", status=404, retryable=False, failure_kind="http"
    )
    public = _Client({"ok": True})
    client, observer = _client(_Client(not_found), public)
    with pytest.raises(ProviderHttpError, match="404"):
        client.request_json(_request())
    assert public.asked == [] and observer.events == [("answered",)]

    offline = _Client(_down())
    client, observer = _client(_Client(_down()), offline)
    with pytest.raises(ProviderHttpError, match="transport failed"):
        client.request_json(_request())
    assert observer.events == [("unavailable", "network"), ("fallback", False)]


def test_wait_retries_the_mirror_after_its_cooldown_and_gives_up_when_the_budget_is_spent() -> None:
    slept: list[float] = []
    clock = [0.0]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    mirror = _Client(_down("circuit_breaker"), {"ok": True})
    client, observer = _client(
        mirror,
        _Client({"public": True}),
        "wait",
        cooldown_remaining=lambda: 3.0,
        sleep=sleep,
        monotonic=lambda: clock[0],
    )
    assert client.request_json(_request()) == {"ok": True}
    assert sum(slept) == 3.0 and ("waited", 3.0) in observer.events

    clock[0] = 0.0
    stuck, _observer = _client(
        _Client(_down()),
        None,
        "wait",
        wait_seconds=10,
        cooldown_remaining=lambda: 4.0,
        sleep=sleep,
        monotonic=lambda: clock[0],
    )
    with pytest.raises(ProviderHttpError):
        stuck.request_json(_request())
    assert clock[0] >= 10.0


def test_fail_fails_at_once() -> None:
    public = _Client({"ok": True})
    client, _observer = _client(_Client(_down()), public, "fail")
    with pytest.raises(ProviderHttpError):
        client.request_json(_request())
    assert public.asked == []


def test_a_request_outside_the_mirror_is_never_sent_to_musicbrainz_org() -> None:
    public = _Client({"ok": True})
    client, _observer = _client(_Client(_down()), public)
    assert client.public_request(_request("http://127.0.0.1:5000/other/x")) is None
    with pytest.raises(ProviderHttpError):
        client.request_json(_request("http://127.0.0.1:5000/other/x"))
    assert public.asked == []


def test_the_health_tracker_reports_an_outage_and_keeps_its_start(tmp_path: Path) -> None:
    now = [datetime(2026, 11, 4, 9, 0, tzinfo=UTC)]
    tracker = MirrorHealthTracker(clock=lambda: now[0])
    tracker.configure(tmp_path)
    assert tracker.snapshot(mirror_url=None, fallback="fail", alert_minutes=10) == {
        "configured": False
    }
    unknown = tracker.snapshot(
        mirror_url="http://127.0.0.1:5000", fallback="fail", alert_minutes=10
    )
    assert unknown["state"] == "unknown"
    tracker.mirror_answered()
    now[0] += timedelta(minutes=1)
    tracker.mirror_unavailable("network", "Provider transport failed.")
    tracker.public_fallback(True)
    tracker.public_fallback(False, "Provider transport failed.")
    early = tracker.snapshot(
        mirror_url="http://127.0.0.1:5000",
        fallback="public_rate_limited",
        alert_minutes=10,
        breaker={"cooldown_remaining_seconds": 42.0, "open_count": 1},
    )
    assert early["state"] == "unavailable" and early["long_outage"] is False
    assert early["consecutive_failures"] == 1 and early["last_cause"] == "network"
    assert early["cooldown"] == {"state": "open", "remaining_seconds": 42.0, "open_count": 1}
    assert early["public_fallback"]["requests"] == 2 and early["public_fallback"]["failures"] == 1
    assert "musicbrainz.org at its one request per second" in early["message"]
    assert len(early["next_steps"]) == 1
    # A restart keeps the outage's start.
    later = MirrorHealthTracker(clock=lambda: now[0] + timedelta(minutes=30))
    later.configure(tmp_path)
    long = later.snapshot(mirror_url="http://127.0.0.1:5000", fallback="wait", alert_minutes=10)
    assert long["state"] == "unavailable" and long["long_outage"] is True
    assert long["minutes"] == 30.0 and len(long["next_steps"]) == 3
    later.mirror_answered()
    ended = later.snapshot(mirror_url="http://127.0.0.1:5000", fallback="wait", alert_minutes=10)
    assert ended["state"] == "ok" and ended["last_outage"]["minutes"] == 30.0


class _Transport:
    """A fake transport: the mirror refuses, musicbrainz.org answers."""

    def __init__(self, *, fail: bool) -> None:
        self.fail = fail
        self.urls: list[str] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.urls.append(request.url)
        if self.fail:
            raise _down()
        body = (
            b'{"id": "11111111-2222-3333-4444-555555555555", "name": "The Other Ones",'
            b' "disambiguation": "American rock band", "life-span": {"begin": "1998"}}'
        )
        return HttpResponse(status=200, headers={}, body=body, final_url=request.url)


@pytest.fixture
def mirror_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, dict[str, _Transport]]]:
    transports = {
        "musicbrainz mirror": _Transport(fail=True),
        "musicbrainz": _Transport(fail=False),
    }
    limiters: dict[str, RateLimiter] = {}

    def client(
        service: Any, settings: Any, session_factory: Any, retry_policy: Any
    ) -> JsonHttpClient:
        name = service.name.casefold()
        limiters[name] = RateLimiter(requests_per_second=service.requests_per_second)
        return JsonHttpClient(
            transport=transports[name],
            rate_limiter=limiters[name],
            circuit_breaker=provider_runtime._shared_circuit_breaker(service.name, session_factory),
            retry_policy=retry_policy,
            mirror=service.mirror,
        )

    monkeypatch.setattr(provider_runtime, "_web_service_client", client)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.update_settings(
        {
            "musicbrainz_mirror_url": "http://127.0.0.1:5000",
            "online_lookup_enabled": True,
            "musicbrainz_enabled": True,
        }
    )
    service._probe_musicbrainz_mirror = lambda: None  # type: ignore[method-assign]
    yield service, transports
    service.close()
    TRACKER.reset()
    if "musicbrainz" in limiters:
        assert limiters["musicbrainz"].requests_per_second <= 1.0


def test_a_lookup_falls_back_and_system_status_says_so(
    mirror_service: tuple[AutomationService, dict[str, _Transport]],
) -> None:
    service, transports = mirror_service
    profiles = service._musicbrainz_artist_profiles()
    profile = profiles.profile("11111111-2222-3333-4444-555555555555")
    status = service.system_status()["musicbrainz_mirror"]

    assert profile is not None and profile.name == "The Other Ones"
    assert transports["musicbrainz mirror"].urls[0].startswith(MIRROR + "/artist/")
    assert transports["musicbrainz"].urls == [
        "https://musicbrainz.org/ws/2/artist/11111111-2222-3333-4444-555555555555?fmt=json"
    ]
    assert status["configured"] is True and status["state"] == "unavailable"
    assert status["fallback"] == "public_rate_limited"
    assert status["public_fallback"]["requests"] == 1
    assert status["settings"]["musicbrainz_mirror_alert_minutes"] == 10


def test_under_fail_the_lookup_fails_as_before(
    mirror_service: tuple[AutomationService, dict[str, _Transport]],
) -> None:
    service, transports = mirror_service
    service.update_settings({"musicbrainz_mirror_fallback": "fail"})
    with pytest.raises(ProviderHttpError):
        service._musicbrainz_artist_profiles().profile("11111111-2222-3333-4444-555555555555")
    assert transports["musicbrainz"].urls == []


def test_without_a_mirror_status_says_not_configured(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        assert service.system_status()["musicbrainz_mirror"] == {"configured": False}
    finally:
        service.close()
