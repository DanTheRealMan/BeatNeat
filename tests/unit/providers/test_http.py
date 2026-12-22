"""Deterministic provider HTTP policy tests."""

from dataclasses import replace
from email.message import Message
from io import BytesIO
from threading import Barrier, BrokenBarrierError, Event, Lock, Thread
from typing import Any, ClassVar
from urllib.error import HTTPError

import pytest

from beatneat.providers import http as http_module
from beatneat.providers.http import (
    CircuitBreakerPolicy,
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderDeadlineError,
    ProviderHttpError,
    ProviderRequestCoalescer,
    ProviderResponseError,
    RateLimiter,
    RedirectPolicy,
    RedirectRule,
    RetryPolicy,
    UrllibTransport,
    provider_http_error_summary,
)


@pytest.mark.parametrize("accept", [True, False])
def test_download_checks_final_range_headers_before_reading_body(
    monkeypatch: pytest.MonkeyPatch, accept: bool
) -> None:
    events: list[str] = []
    requested_headers: list[dict[str, str]] = []
    origin = "https://models.example.org/model"
    cdn = "https://cdn.example.org/blob"

    class Response(BytesIO):
        status = 206
        headers = Message()
        headers["Content-Range"] = "bytes 2-3/4"

        def read1(self, size: int = -1) -> bytes:
            events.append("read")
            return super().read1(size)

    class Opener:
        def open(self, request: Any, **_kwargs: Any) -> Response:
            requested_headers.append({k.casefold(): v for k, v in request.header_items()})
            if request.full_url == origin:
                headers = Message()
                headers["Location"] = cdn
                raise HTTPError(origin, 302, "Fixture redirect", headers, BytesIO())
            assert request.full_url == cdn
            return Response(b"cd")

    def check(status: int, headers: dict[str, str]) -> None:
        assert status == 206
        assert headers["content-range"] == "bytes 2-3/4"
        events.append("headers")
        if not accept:
            raise ProviderResponseError("Range refused")

    transport = UrllibTransport(
        maximum_body_bytes=4,
        redirect_policy=RedirectPolicy(
            allowed_hosts=frozenset(),
            rules=(
                RedirectRule(hosts=frozenset({"models.example.org"}), exact_paths=("/model",)),
                RedirectRule(hosts=frozenset({"cdn.example.org"}), exact_paths=("/blob",)),
            ),
        ),
        address_resolver=lambda _host: ("8.8.8.8",),
    )
    monkeypatch.setattr(transport, "_opener", Opener())
    request = HttpRequest(
        "GET",
        origin,
        {
            "Accept-Encoding": "identity",
            "Range": "bytes=2-",
            "If-Range": '"sample"',
            "X-Private": "synthetic",
        },
        None,
        2,
        maximum_response_bytes=4,
        deadline_seconds=5,
    )
    if accept:
        response = transport.download(
            request, lambda data: events.append(data.decode()), check_response=check
        )
        assert response.status == 206
        assert response.body == b""
        assert events == ["headers", "read", "cd", "read"]
    else:
        with pytest.raises(ProviderResponseError, match="Range refused"):
            transport.download(
                request, lambda _data: pytest.fail("body written"), check_response=check
            )
        assert events == ["headers"]
    assert requested_headers == [
        {
            "accept-encoding": "identity",
            "range": "bytes=2-",
            "if-range": '"sample"',
            "x-private": "synthetic",
        },
        {"accept-encoding": "identity", "range": "bytes=2-", "if-range": '"sample"'},
    ]


@pytest.mark.parametrize("expire", [True, False])
def test_download_interruption_never_writes_a_late_chunk(
    monkeypatch: pytest.MonkeyPatch, expire: bool
) -> None:
    clock = FakeClock()
    cancelled = Event()

    class Response(BytesIO):
        status = 200
        headers = Message()

        def read1(self, size: int = -1) -> bytes:
            clock.now += 10
            cancelled.set()
            return super().read1(size)

    class Opener:
        def open(self, *_args: Any, **_kwargs: Any) -> Response:
            return Response(b"late")

    transport = UrllibTransport(address_resolver=lambda _host: ("8.8.8.8",))
    monkeypatch.setattr(transport, "_opener", Opener())
    monkeypatch.setattr(http_module.time, "monotonic", clock.monotonic)
    request = HttpRequest(
        "GET",
        "https://models.example.org/model",
        {},
        None,
        2,
        maximum_response_bytes=4,
        is_cancelled=None if expire else cancelled.is_set,
        deadline_seconds=5 if expire else 50,
    )
    with pytest.raises(ProviderHttpError) as captured:
        transport.download(
            request,
            lambda _data: pytest.fail("late chunk written"),
            check_response=lambda _status, _headers: None,
        )
    assert captured.value.failure_kind == ("network" if expire else "cancelled")
    assert isinstance(captured.value, ProviderDeadlineError) is expire


class FakeClock:
    def __init__(self) -> None:
        self.now = 10.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_rate_limiter_enforces_interval_without_real_sleep() -> None:
    clock = FakeClock()
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)

    limiter.acquire()
    limiter.acquire()
    clock.now += 0.25
    limiter.acquire()

    assert clock.sleeps == [1.0, 0.75]


def test_rate_and_retry_policy_reject_invalid_bounds_and_cap_backoff() -> None:
    for invalid_rate in (0.0, -1.0, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="positive finite"):
            RateLimiter(requests_per_second=invalid_rate)
    with pytest.raises(ValueError, match="at least one attempt"):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError, match="must not be negative"):
        RetryPolicy(base_delay_seconds=-0.1)
    for non_finite in (float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finite"):
            RetryPolicy(base_delay_seconds=non_finite)
        with pytest.raises(ValueError, match="finite"):
            RetryPolicy(maximum_delay_seconds=non_finite)
    assert RetryPolicy(base_delay_seconds=1.0, maximum_delay_seconds=2.0).delay_for(4) == 2.0


def test_shared_provider_circuit_breaker_skips_repeated_outage_until_one_probe_succeeds() -> None:
    clock = FakeClock()
    breaker = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(failure_threshold=2, cooldown_seconds=30),
        clock=clock,
    )
    failure = ProviderHttpError("temporary outage", status=503, retryable=True)

    breaker.before_request()
    breaker.record_failure(failure)
    breaker.before_request()
    breaker.record_failure(failure)

    with pytest.raises(ProviderHttpError, match="shared temporary cooldown") as blocked:
        breaker.before_request()
    assert blocked.value.retryable
    assert blocked.value.failure_kind == "circuit_breaker"
    assert breaker.snapshot()["short_circuited_count"] == 1

    clock.now += 30
    breaker.before_request()
    with pytest.raises(ProviderHttpError, match="shared temporary cooldown"):
        breaker.before_request()
    breaker.record_success()
    breaker.before_request()
    assert breaker.snapshot() == {
        "provider": "Synthetic catalog",
        "state": "closed",
        "cooldown_remaining_seconds": 0.0,
        "consecutive_failures": 0,
        "permitted_count": 4,
        "short_circuited_count": 2,
        "retryable_failure_count": 2,
        "success_count": 1,
        "open_count": 1,
    }


def test_provider_circuit_breaker_restores_and_clears_persistent_cooldown() -> None:
    clock = FakeClock()

    class FakePersistence:
        def __init__(self) -> None:
            self.remaining = 0.0
            self.open_writes: list[float] = []
            self.close_writes = 0

        def load_cooldown_seconds(self) -> float:
            return self.remaining

        def record_open(self, cooldown_seconds: float) -> None:
            self.remaining = cooldown_seconds
            self.open_writes.append(cooldown_seconds)

        def record_closed(self) -> None:
            self.remaining = 0.0
            self.close_writes += 1

    persistence = FakePersistence()
    failure = ProviderHttpError("temporary outage", status=503, retryable=True)
    first = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(failure_threshold=1, cooldown_seconds=30),
        clock=clock,
        persistence=persistence,
    )
    first.before_request()
    first.record_failure(failure)

    restored = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(failure_threshold=1, cooldown_seconds=30),
        clock=clock,
        persistence=persistence,
    )
    with pytest.raises(ProviderHttpError, match="shared temporary cooldown"):
        restored.before_request()
    clock.now += 30
    restored.before_request()
    restored.record_success()

    assert persistence.open_writes == [30]
    assert persistence.close_writes == 1
    assert persistence.remaining == 0


def test_provider_circuit_breaker_expands_repeated_outage_cooldown_to_bounded_maximum() -> None:
    clock = FakeClock()
    failure = ProviderHttpError("temporary outage", status=503, retryable=True)
    breaker = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(
            failure_threshold=1,
            cooldown_seconds=10,
            maximum_cooldown_seconds=25,
        ),
        clock=clock,
    )

    breaker.before_request()
    breaker.record_failure(failure)
    assert breaker.snapshot()["cooldown_remaining_seconds"] == 10
    clock.now += 10
    breaker.before_request()
    breaker.record_failure(failure)
    assert breaker.snapshot()["cooldown_remaining_seconds"] == 20
    clock.now += 20
    breaker.before_request()
    breaker.record_failure(failure)
    assert breaker.snapshot()["cooldown_remaining_seconds"] == 25

    breaker.record_success()
    breaker.before_request()
    breaker.record_failure(failure)
    assert breaker.snapshot()["cooldown_remaining_seconds"] == 10


def test_exact_concurrent_json_requests_share_one_transport_result() -> None:
    entered = Event()
    release = Event()
    calls: list[str] = []

    class BlockingTransport:
        def send(self, request: HttpRequest) -> HttpResponse:
            calls.append(request.url)
            entered.set()
            assert release.wait(timeout=2)
            return HttpResponse(
                status=200,
                headers={},
                body=b'{"items":[{"id":42}]}',
                final_url=request.url,
            )

    coalescer = ProviderRequestCoalescer("Synthetic catalog")
    client = JsonHttpClient(
        transport=BlockingTransport(),
        rate_limiter=RateLimiter(requests_per_second=1000),
        request_coalescer=coalescer,
    )
    request = HttpRequest(
        method="GET",
        url="https://provider.invalid/catalog?q=same",
        headers={"Accept": "application/json"},
        body=None,
        timeout=5,
    )
    results: list[dict[str, object]] = []

    owner = Thread(target=lambda: results.append(client.request_json(request)))
    waiter = Thread(target=lambda: results.append(client.request_json(request)))
    owner.start()
    assert entered.wait(timeout=2)
    waiter.start()
    for _ in range(100):
        if coalescer.snapshot()["coalesced_waiter_count"] == 1:
            break
        Event().wait(0.01)
    release.set()
    owner.join(timeout=2)
    waiter.join(timeout=2)

    assert calls == [request.url]
    assert results == [
        {"items": [{"id": 42}]},
        {"items": [{"id": 42}]},
    ]
    assert results[0] is not results[1]
    assert coalescer.snapshot() == {
        "provider": "Synthetic catalog",
        "owner_request_count": 1,
        "coalesced_waiter_count": 1,
        "completed_waiter_count": 1,
        "failed_waiter_count": 0,
        "active_request_count": 0,
    }


def test_json_clients_share_circuit_to_avoid_duplicate_transport_timeouts() -> None:
    clock = FakeClock()
    breaker = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(failure_threshold=1, cooldown_seconds=30),
        clock=clock,
    )
    failing_transport = FakeTransport([HttpResponse(503, {}, b"")])
    skipped_transport = FakeTransport([HttpResponse(200, {}, b'{"unused":true}')])
    request = HttpRequest(
        method="GET",
        url="https://provider.invalid/catalog",
        headers={},
        body=None,
        timeout=5,
    )
    first = JsonHttpClient(
        transport=failing_transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        retry_policy=RetryPolicy(max_attempts=1),
        clock=clock,
        circuit_breaker=breaker,
    )
    second = JsonHttpClient(
        transport=skipped_transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        retry_policy=RetryPolicy(max_attempts=1),
        clock=clock,
        circuit_breaker=breaker,
    )

    with pytest.raises(ProviderHttpError, match="HTTP 503") as http_failure:
        first.request_json(request)
    with pytest.raises(ProviderHttpError, match="shared temporary cooldown") as breaker_failure:
        second.request_json(request)

    assert http_failure.value.failure_kind == "http"
    assert breaker_failure.value.failure_kind == "circuit_breaker"
    assert len(failing_transport.requests) == 1
    assert skipped_transport.requests == []


def test_provider_error_summary_distinguishes_network_http_and_circuit_failures() -> None:
    network = ProviderHttpError("connection reset", status=None, retryable=True)
    http = ProviderHttpError("service unavailable", status=503, retryable=True)
    circuit = ProviderHttpError(
        "shared temporary cooldown",
        status=None,
        retryable=True,
        failure_kind="circuit_breaker",
    )

    assert network.failure_kind == "network"
    assert provider_http_error_summary("Catalog", "lookup", network).endswith("[network]")
    assert provider_http_error_summary("Catalog", "lookup", http).endswith("[http]")
    assert provider_http_error_summary("Catalog", "lookup", circuit).endswith("[circuit_breaker]")


def test_circuit_breaker_stops_one_clients_remaining_retry_attempts() -> None:
    clock = FakeClock()
    breaker = ProviderCircuitBreaker(
        "Synthetic catalog",
        policy=CircuitBreakerPolicy(failure_threshold=2, cooldown_seconds=30),
        clock=clock,
    )
    transport = FakeTransport(
        [
            HttpResponse(503, {}, b""),
            HttpResponse(503, {}, b""),
            HttpResponse(200, {}, b'{"must_not_run":true}'),
        ]
    )
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0),
        clock=clock,
        circuit_breaker=breaker,
    )

    with pytest.raises(ProviderHttpError, match="shared temporary cooldown"):
        client.request_json(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/catalog",
                headers={},
                body=None,
                timeout=5,
            )
        )

    assert len(transport.requests) == 2
    assert breaker.snapshot()["short_circuited_count"] == 1


def test_rate_limiter_serializes_concurrent_callers() -> None:
    class RacingClock:
        def __init__(self) -> None:
            self.guard = Lock()
            self.sleepers = 0
            self.maximum_sleepers = 0
            self.sleep_barrier = Barrier(2)

        def monotonic(self) -> float:
            return 0.0

        def sleep(self, _seconds: float) -> None:
            with self.guard:
                self.sleepers += 1
                self.maximum_sleepers = max(self.maximum_sleepers, self.sleepers)
            try:
                self.sleep_barrier.wait(timeout=0.1)
            except BrokenBarrierError:
                pass
            finally:
                with self.guard:
                    self.sleepers -= 1

    clock = RacingClock()
    limiter = RateLimiter(requests_per_second=1.0, clock=clock)
    limiter.acquire()
    start = Barrier(3)

    def acquire_together() -> None:
        start.wait()
        limiter.acquire()

    threads = [Thread(target=acquire_together) for _ in range(2)]

    for thread in threads:
        thread.start()
    start.wait()
    for thread in threads:
        thread.join(timeout=1.0)

    assert all(not thread.is_alive() for thread in threads)
    assert clock.maximum_sleepers == 1


class FakeTransport:
    def __init__(self, responses: list[HttpResponse]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        response = self.responses.pop(0)
        if 200 <= response.status < 300 and response.final_url is None:
            return replace(response, final_url=request.url)
        return response


def test_json_client_rejects_non_https_provider_url_before_transport() -> None:
    clock = FakeClock()
    transport = FakeTransport([])
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )

    with pytest.raises(ValueError, match="HTTPS"):
        client.request_json(
            HttpRequest(method="GET", url="file:///local/data", headers={}, body=None, timeout=5)
        )

    assert transport.requests == []
    assert clock.sleeps == []


@pytest.mark.parametrize("final_url", (None, "https://attacker.invalid/forged.json"))
def test_json_client_rejects_missing_or_untrusted_response_destination(
    final_url: str | None,
) -> None:
    class RawTransport:
        def send(self, _request: HttpRequest) -> HttpResponse:
            return HttpResponse(200, {}, b'{"ok":true}', final_url=final_url)

    clock = FakeClock()
    client = JsonHttpClient(
        transport=RawTransport(),
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )

    with pytest.raises(ProviderResponseError, match="final destination"):
        client.request_json(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/catalog",
                headers={},
                body=None,
                timeout=5,
            )
        )


def test_json_client_retries_safely_and_rejects_invalid_payloads_and_authorities() -> None:
    class SequenceTransport:
        def __init__(self, outcomes: list[HttpResponse | Exception]) -> None:
            self.outcomes = outcomes

        def send(self, request: HttpRequest) -> HttpResponse:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            if 200 <= outcome.status < 300 and outcome.final_url is None:
                return replace(outcome, final_url=request.url)
            return outcome

    request = HttpRequest(
        method="GET",
        url="https://provider.invalid/catalog",
        headers={},
        body=None,
        timeout=5,
    )

    def client(outcomes: list[HttpResponse | Exception]) -> JsonHttpClient:
        clock = FakeClock()
        return JsonHttpClient(
            transport=SequenceTransport(outcomes),
            rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
            retry_policy=RetryPolicy(
                max_attempts=2,
                base_delay_seconds=0.01,
                maximum_delay_seconds=0.02,
            ),
            clock=clock,
        )

    assert client(
        [
            ProviderHttpError("temporary failure", status=None, retryable=True),
            HttpResponse(200, {}, b'{"ok":true}'),
        ]
    ).request_json(request) == {"ok": True}
    assert client(
        [
            HttpResponse(429, {"retry-after": "not-a-number"}, b""),
            HttpResponse(200, {}, b'{"ok":true}'),
        ]
    ).request_json(request) == {"ok": True}

    with pytest.raises(ProviderResponseError, match="invalid JSON"):
        client([HttpResponse(200, {}, b"not-json")]).request_json(request)
    with pytest.raises(ProviderResponseError, match="must be an object"):
        client([HttpResponse(200, {}, b"[]")]).request_json(request)
    for unsafe_url in (
        "https://user:password@provider.invalid/catalog",
        "https://provider.invalid:8443/catalog",
    ):
        with pytest.raises(ValueError, match=r"credentials|ports"):
            client([]).request_json(
                HttpRequest(method="GET", url=unsafe_url, headers={}, body=None, timeout=5)
            )


def test_urllib_transport_rejects_redirect_before_following_or_forwarding_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redirect_body = BytesIO(b"synthetic redirect body")

    class RedirectingOpener:
        def __init__(self, handler: Any) -> None:
            self.handler = handler

        def open(self, request: object, timeout: float) -> object:
            return self.handler.redirect_request(
                request,
                redirect_body,
                302,
                "Found",
                {"Location": "http://attacker.invalid/collect"},
                "http://attacker.invalid/collect",
            )

    def fake_build_opener(handler: object, *_handlers: object) -> RedirectingOpener:
        return RedirectingOpener(handler)

    monkeypatch.setattr(http_module, "build_opener", fake_build_opener)
    transport = UrllibTransport(address_resolver=_public_addresses)

    with pytest.raises(ProviderHttpError, match="redirect") as captured:
        transport.send(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/start",
                headers={"Authorization": "Bearer synthetic"},
                body=None,
                timeout=5,
            )
        )

    assert captured.value.retryable is False
    assert redirect_body.closed


def test_json_client_cancels_during_retry_delay_before_second_request() -> None:
    clock = FakeClock()
    transport = FakeTransport([HttpResponse(503, {}, b""), HttpResponse(200, {}, b"{}")])
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=1),
        clock=clock,
    )
    request = HttpRequest(
        method="GET",
        url="https://provider.invalid/catalog",
        headers={},
        body=None,
        timeout=5,
        is_cancelled=lambda: bool(clock.sleeps),
    )

    with pytest.raises(ProviderHttpError, match="cancelled"):
        client.request_json(request)

    assert len(transport.requests) == 1


def test_urllib_transport_follows_only_allowlisted_https_redirect_without_forwarding_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response:
        status = 200
        headers: ClassVar[dict[str, str]] = {"Content-Type": "application/json"}

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return b'{"images":[]}'

    class RedirectingOpener:
        def __init__(self) -> None:
            self.requests: list[Any] = []

        def open(self, request: Any, timeout: float) -> object:
            self.requests.append(request)
            if len(self.requests) == 1:
                raise HTTPError(
                    request.full_url,
                    307,
                    "Temporary Redirect",
                    {"Location": "https://archive.org/download/mbid-example/index.json"},
                    BytesIO(b""),
                )
            return Response()

    opener = RedirectingOpener()
    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: opener)
    transport = UrllibTransport(
        address_resolver=_public_addresses,
        redirect_policy=RedirectPolicy(
            allowed_hosts=frozenset({"coverartarchive.org", "archive.org"}),
            allowed_host_suffixes=(".archive.org",),
            allowed_path_prefixes=("/release/", "/download/mbid-"),
            allowed_path_fragments=("/items/mbid-",),
            maximum_redirects=2,
        ),
    )

    response = transport.send(
        HttpRequest(
            method="GET",
            url="https://coverartarchive.org/release/example",
            headers={
                "Authorization": "Bearer synthetic",
                "Accept": "application/json",
                "User-Agent": "BeatNeat/test",
            },
            body=None,
            timeout=5,
        )
    )

    assert response.status == 200
    assert [request.full_url for request in opener.requests] == [
        "https://coverartarchive.org/release/example",
        "https://archive.org/download/mbid-example/index.json",
    ]
    assert opener.requests[1].get_header("Authorization") is None
    assert opener.requests[1].get_header("Accept") == "application/json"
    assert opener.requests[1].get_header("User-agent") == "BeatNeat/test"


def test_urllib_transport_closes_http_error_response_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_body = BytesIO(b'{"error":"not found"}')

    class ErrorOpener:
        def open(self, request: Any, timeout: float) -> object:
            del timeout
            raise HTTPError(request.full_url, 404, "Not Found", {}, error_body)

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: ErrorOpener())
    transport = UrllibTransport(address_resolver=_public_addresses)

    response = transport.send(
        HttpRequest(
            method="GET",
            url="https://provider.invalid/missing",
            headers={},
            body=None,
            timeout=5,
        )
    )

    assert response.status == 404
    assert response.body == b'{"error":"not found"}'
    assert error_body.closed


def test_redirect_policy_restricts_trusted_hosts_to_caa_owned_paths() -> None:
    policy = RedirectPolicy(
        allowed_hosts=frozenset({"coverartarchive.org", "archive.org"}),
        allowed_host_suffixes=(".archive.org",),
        allowed_path_prefixes=("/release/", "/download/mbid-"),
        allowed_path_fragments=("/items/mbid-",),
    )

    assert policy.permits("https://coverartarchive.org/release/example")
    assert policy.permits("https://archive.org/download/mbid-example/index.json")
    assert policy.permits("https://ia801.example.archive.org/12/items/mbid-example/front.jpg")
    assert not policy.permits("https://archive.org/download/unrelated-collection/file.jpg")
    assert not policy.permits("https://ia801.example.archive.org/12/items/unrelated/file.jpg")


def test_redirect_policy_rejects_query_fragment_and_oversized_url() -> None:
    policy = RedirectPolicy(
        allowed_hosts=frozenset({"coverartarchive.org"}),
        allowed_path_prefixes=("/release/",),
    )
    base = "https://coverartarchive.org/release/example"

    assert not policy.permits(f"{base}?download=1")
    assert not policy.permits(f"{base}#fragment")
    assert not policy.permits(base + "/" + "a" * 2_100)
    assert not policy.permits("https://coverartarchive.org/release/%252e%252e/private.json")


def test_bounded_read_cancellation_does_not_abandon_blocked_stream() -> None:
    entered = Event()
    release = Event()
    cancelled = Event()
    outcome: list[BaseException] = []

    class BlockingStream:
        def read(self, _maximum_bytes: int) -> bytes:
            entered.set()
            release.wait(timeout=5)
            return b""

    def read() -> None:
        try:
            http_module._read_bounded(BlockingStream(), 1024, cancelled.is_set)
        except BaseException as exc:
            outcome.append(exc)

    worker = Thread(target=read, daemon=True)
    worker.start()
    assert entered.wait(timeout=1), repr(outcome)
    cancelled.set()
    try:
        worker.join(timeout=0.1)
        assert worker.is_alive(), "Cancellation abandoned a live provider response read."
    finally:
        release.set()
        worker.join(timeout=1)

    assert not worker.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], ProviderHttpError)
    assert "cancelled" in str(outcome[0])


def test_urllib_transport_applies_policy_to_initial_destination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    class Opener:
        def open(self, request: Any, timeout: float) -> object:
            opened.append(request.full_url)
            raise AssertionError("Disallowed initial destination reached the network boundary.")

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: Opener())
    transport = UrllibTransport(
        address_resolver=_public_addresses,
        redirect_policy=RedirectPolicy(
            allowed_hosts=frozenset({"coverartarchive.org"}),
            allowed_path_prefixes=("/release/",),
        ),
    )

    with pytest.raises(ProviderHttpError, match="allowlist"):
        transport.send(
            HttpRequest(
                method="GET",
                url="https://attacker.invalid/release/example",
                headers={},
                body=None,
                timeout=5,
            )
        )

    assert opened == []


def test_urllib_transport_rejects_redirect_after_maximum_hops_without_opening_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RedirectingOpener:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def open(self, request: Any, timeout: float) -> object:
            self.urls.append(request.full_url)
            step = len(self.urls)
            raise HTTPError(
                request.full_url,
                307,
                "Temporary Redirect",
                {"Location": f"https://archive.org/download/mbid-example/step-{step}.jpg"},
                BytesIO(b""),
            )

    opener = RedirectingOpener()
    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: opener)
    transport = UrllibTransport(
        address_resolver=_public_addresses,
        redirect_policy=RedirectPolicy(
            allowed_hosts=frozenset({"coverartarchive.org", "archive.org"}),
            allowed_path_prefixes=("/release/", "/download/mbid-"),
            maximum_redirects=2,
        ),
    )

    with pytest.raises(ProviderHttpError, match="limit"):
        transport.send(
            HttpRequest(
                method="GET",
                url="https://coverartarchive.org/release/example",
                headers={},
                body=None,
                timeout=5,
            )
        )

    assert opener.urls == [
        "https://coverartarchive.org/release/example",
        "https://archive.org/download/mbid-example/step-1.jpg",
        "https://archive.org/download/mbid-example/step-2.jpg",
    ]


def test_urllib_transport_rejects_redirect_outside_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RedirectingOpener:
        def open(self, request: Any, timeout: float) -> object:
            raise HTTPError(
                request.full_url,
                307,
                "Temporary Redirect",
                {"Location": "https://attacker.invalid/collect"},
                BytesIO(b""),
            )

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: RedirectingOpener())
    transport = UrllibTransport(
        address_resolver=_public_addresses,
        redirect_policy=RedirectPolicy(
            allowed_hosts=frozenset({"coverartarchive.org", "archive.org"}),
            allowed_host_suffixes=(".archive.org",),
            maximum_redirects=2,
        ),
    )

    with pytest.raises(ProviderHttpError, match="allowlist"):
        transport.send(
            HttpRequest(
                method="GET",
                url="https://coverartarchive.org/release/example",
                headers={},
                body=None,
                timeout=5,
            )
        )


def test_json_client_retries_retryable_status_with_bounded_backoff() -> None:
    clock = FakeClock()
    transport = FakeTransport(
        [
            HttpResponse(status=503, headers={}, body=b"temporary provider failure"),
            HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'),
        ]
    )
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1000, clock=clock),
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.5),
        clock=clock,
    )

    payload = client.request_json(
        HttpRequest(method="GET", url="https://example.invalid", headers={}, body=None, timeout=5)
    )

    assert payload == {"status": "ok"}
    assert len(transport.requests) == 2
    assert clock.sleeps == [0.5]


@pytest.mark.parametrize(
    "addresses",
    [
        ("127.0.0.1",),
        ("10.20.30.40",),
        ("169.254.1.1",),
        ("::1",),
        ("fe80::1",),
        ("93.184.216.34", "192.0.2.5"),
    ],
)
def test_urllib_transport_rejects_non_public_dns_answers_before_open(
    monkeypatch: pytest.MonkeyPatch,
    addresses: tuple[str, ...],
) -> None:
    opened: list[str] = []

    class Opener:
        def open(self, request: Any, timeout: float) -> object:
            opened.append(request.full_url)
            raise AssertionError("Unsafe resolved destination reached the network boundary.")

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: Opener())
    transport = UrllibTransport(address_resolver=lambda _host: addresses)

    with pytest.raises(ProviderHttpError, match="public network") as captured:
        transport.send(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/catalog",
                headers={},
                body=None,
                timeout=5,
            )
        )

    assert captured.value.retryable is False
    assert opened == []


def test_urllib_transport_rejects_excessive_dns_cardinality_before_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    class Opener:
        def open(self, request: Any, timeout: float) -> object:
            del timeout
            opened.append(request.full_url)
            raise AssertionError("Excessive DNS results reached the network boundary.")

    addresses = tuple(f"93.184.216.{index}" for index in range(1, 10))
    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: Opener())
    transport = UrllibTransport(address_resolver=lambda _host: addresses)

    with pytest.raises(ProviderHttpError, match="too many") as captured:
        transport.send(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/catalog",
                headers={},
                body=None,
                timeout=5,
            )
        )

    assert captured.value.retryable is False
    assert opened == []


def test_urllib_transport_rejects_oversized_outbound_body_before_dns() -> None:
    resolved: list[str] = []

    def resolver(host: str) -> tuple[str, ...]:
        resolved.append(host)
        return _public_addresses(host)

    transport = UrllibTransport(address_resolver=resolver)

    with pytest.raises(ValueError, match="request body"):
        transport.send(
            HttpRequest(
                method="POST",
                url="https://provider.invalid/catalog",
                headers={},
                body=b"x" * 1_000_001,
                timeout=5,
            )
        )

    assert resolved == []


def test_urllib_transport_rejects_oversized_outbound_headers_before_dns() -> None:
    resolved: list[str] = []

    def resolver(host: str) -> tuple[str, ...]:
        resolved.append(host)
        return _public_addresses(host)

    transport = UrllibTransport(address_resolver=resolver)

    with pytest.raises(ValueError, match="request headers"):
        transport.send(
            HttpRequest(
                method="GET",
                url="https://provider.invalid/catalog",
                headers={"X-Synthetic": "x" * 32_769},
                body=None,
                timeout=5,
            )
        )

    assert resolved == []


def test_urllib_transport_passes_validated_addresses_to_connection_opener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_addresses = ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")

    class Response:
        status = 200
        headers: ClassVar[dict[str, str]] = {}

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, _maximum_bytes: int) -> bytes:
            return b"{}"

    class Opener:
        def open(self, request: Any, timeout: float) -> Response:
            assert timeout == 5
            assert request.pinned_addresses == expected_addresses
            return Response()

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: Opener())
    response = UrllibTransport(address_resolver=lambda _host: expected_addresses).send(
        HttpRequest(
            method="GET",
            url="https://provider.invalid/catalog",
            headers={},
            body=None,
            timeout=5,
        )
    )

    assert response.final_url == "https://provider.invalid/catalog"


def test_pinned_https_connection_dials_ip_but_verifies_original_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialed: list[tuple[str, int]] = []
    wrapped_hostnames: list[str] = []
    raw_socket = object()

    class Context:
        def wrap_socket(self, sock: object, *, server_hostname: str) -> object:
            assert sock is raw_socket
            wrapped_hostnames.append(server_hostname)
            return sock

    connection_type = http_module._PinnedHTTPSConnection
    connection = connection_type(
        "provider.invalid",
        timeout=5,
        context=Context(),
        pinned_addresses=("93.184.216.34",),
    )

    def create_connection(address: tuple[str, int], _timeout: float) -> object:
        dialed.append(address)
        return raw_socket

    monkeypatch.setattr(http_module.socket, "create_connection", create_connection)
    connection.connect()

    assert dialed == [("93.184.216.34", 443)]
    assert wrapped_hostnames == ["provider.invalid"]


def test_pinned_https_connection_shares_one_timeout_across_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    attempted_timeouts: list[float] = []
    connection = http_module._PinnedHTTPSConnection(
        "provider.invalid",
        timeout=5,
        pinned_addresses=("93.184.216.1", "93.184.216.2", "93.184.216.3"),
    )

    monkeypatch.setattr(http_module.time, "monotonic", lambda: clock[0])

    def fail_connection(address: tuple[str, int], timeout: float) -> object:
        del address
        attempted_timeouts.append(timeout)
        clock[0] += 3
        raise TimeoutError("synthetic timeout")

    monkeypatch.setattr(http_module.socket, "create_connection", fail_connection)

    with pytest.raises(TimeoutError):
        connection.connect()

    assert attempted_timeouts == [5.0, 2.0]


def test_urllib_transport_cancellation_does_not_abandon_blocked_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = Event()
    release = Event()
    cancelled = Event()
    outcome: list[BaseException] = []

    class BlockingOpener:
        def open(self, _request: object, timeout: float) -> object:
            assert timeout == 5
            entered.set()
            release.wait(timeout=5)
            raise TimeoutError("synthetic blocked open released")

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: BlockingOpener())
    transport = UrllibTransport(address_resolver=lambda _host: ("93.184.216.34",))

    def send() -> None:
        try:
            transport.send(
                HttpRequest(
                    method="GET",
                    url="https://provider.invalid/catalog",
                    headers={},
                    body=None,
                    timeout=5,
                    is_cancelled=cancelled.is_set,
                )
            )
        except BaseException as exc:
            outcome.append(exc)

    worker = Thread(target=send, daemon=True)
    worker.start()
    assert entered.wait(timeout=1), repr(outcome)
    cancelled.set()
    try:
        worker.join(timeout=0.1)
        assert worker.is_alive(), "Cancellation abandoned a live provider I/O operation."
    finally:
        release.set()
        worker.join(timeout=1)

    assert not worker.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], ProviderHttpError)
    assert "cancelled" in str(outcome[0])


def test_urllib_transport_cancellation_does_not_abandon_blocked_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = Event()
    release = Event()
    cancelled = Event()
    outcome: list[BaseException] = []

    def blocking_resolver(_hostname: str) -> tuple[str, ...]:
        entered.set()
        release.wait(timeout=2)
        return ("93.184.216.34",)

    class Opener:
        def open(self, _request: object, timeout: float) -> object:
            pytest.fail(f"Cancelled DNS lookup reached the opener with timeout {timeout}.")

    monkeypatch.setattr(
        http_module,
        "build_opener",
        lambda *_handlers: Opener(),
    )
    transport = UrllibTransport(address_resolver=blocking_resolver)

    def send() -> None:
        try:
            transport.send(
                HttpRequest(
                    method="GET",
                    url="https://provider.invalid/catalog",
                    headers={},
                    body=None,
                    timeout=5,
                    is_cancelled=cancelled.is_set,
                )
            )
        except BaseException as exc:
            outcome.append(exc)

    worker = Thread(target=send, daemon=True)
    worker.start()
    assert entered.wait(timeout=1), repr(outcome)
    cancelled.set()
    try:
        worker.join(timeout=0.1)
        assert worker.is_alive(), "Cancellation abandoned a live DNS resolution."
    finally:
        release.set()
        worker.join(timeout=1)

    assert not worker.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], ProviderHttpError)


def test_cancelled_open_closes_late_http_error_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    entered = Event()
    release = Event()
    cancelled = Event()
    error_body = BytesIO(b"late error")
    outcome: list[BaseException] = []

    class BlockingErrorOpener:
        def open(self, request: Any, timeout: float) -> object:
            del timeout
            entered.set()
            release.wait(timeout=2)
            raise HTTPError(request.full_url, 503, "Unavailable", {}, error_body)

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: BlockingErrorOpener())
    transport = UrllibTransport(address_resolver=_public_addresses)

    def send() -> None:
        try:
            transport.send(
                HttpRequest(
                    method="GET",
                    url="https://provider.invalid/catalog",
                    headers={},
                    body=None,
                    timeout=5,
                    is_cancelled=cancelled.is_set,
                )
            )
        except BaseException as exc:
            outcome.append(exc)

    worker = Thread(target=send, daemon=True)
    worker.start()
    assert entered.wait(timeout=1), repr(outcome)
    cancelled.set()
    release.set()
    worker.join(timeout=1)

    assert not worker.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], ProviderHttpError)
    assert "cancelled" in str(outcome[0])
    assert error_body.closed


def _public_addresses(_host: str) -> tuple[str, ...]:
    return ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")


class RecordingWaitObserver:
    """Records when a request is queued for a shared provider slot (0.7.18)."""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.clock = clock
        self.events: list[tuple[str, float]] = []
        self._lock = Lock()

    def provider_wait_started(self) -> None:
        with self._lock:
            self.events.append(("started", self.clock.now if self.clock else 0.0))

    def provider_wait_finished(self) -> None:
        with self._lock:
            self.events.append(("finished", self.clock.now if self.clock else 0.0))


def test_observed_cancellation_brackets_limiter_and_retry_waits_but_not_requests() -> None:
    clock = FakeClock()

    class SlowTransport(FakeTransport):
        def send(self, request: HttpRequest) -> HttpResponse:
            clock.now += 3.0  # the provider's own response time is active work
            return super().send(request)

    limiter = RateLimiter(requests_per_second=1.0, clock=clock)
    limiter.acquire()  # another lane just took the slot
    client = JsonHttpClient(
        transport=SlowTransport(
            [
                HttpResponse(status=503, headers={}, body=b""),
                HttpResponse(status=200, headers={}, body=b'{"status":"ok"}'),
            ]
        ),
        rate_limiter=limiter,
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.5),
        clock=clock,
    )
    observer = RecordingWaitObserver(clock)
    cancellation = http_module.ObservedCancellation(lambda: False, observer)

    payload = client.request_json(
        HttpRequest(
            method="GET",
            url="https://example.invalid",
            headers={},
            body=None,
            timeout=5,
            is_cancelled=cancellation,
        )
    )

    assert payload == {"status": "ok"}
    assert not cancellation()
    assert observer.events == [
        ("started", 10.0),  # queued 1 s behind the other lane's slot
        ("finished", 11.0),
        ("started", 14.0),  # the client's own 0.5 s retry back-off
        ("finished", 14.5),
        ("started", 14.5),  # the slot is free again: no wait
        ("finished", 14.5),
    ]


def test_coalesced_waiter_reports_its_wait_for_the_owners_request() -> None:
    entered = Event()
    release = Event()

    class BlockingTransport:
        def send(self, request: HttpRequest) -> HttpResponse:
            entered.set()
            assert release.wait(timeout=2)
            return HttpResponse(status=200, headers={}, body=b"{}", final_url=request.url)

    coalescer = ProviderRequestCoalescer("Synthetic catalog")
    client = JsonHttpClient(
        transport=BlockingTransport(),
        rate_limiter=RateLimiter(requests_per_second=1000),
        request_coalescer=coalescer,
    )
    observer = RecordingWaitObserver()

    def request(is_cancelled: object) -> HttpRequest:
        return HttpRequest(
            method="GET",
            url="https://provider.invalid/catalog?q=same",
            headers={},
            body=None,
            timeout=5,
            is_cancelled=is_cancelled,  # type: ignore[arg-type]
        )

    owner = Thread(target=lambda: client.request_json(request(lambda: False)))
    owner.start()
    assert entered.wait(timeout=2)
    waiter = Thread(
        target=lambda: client.request_json(
            request(http_module.ObservedCancellation(lambda: False, observer))
        )
    )
    waiter.start()
    for _ in range(200):
        if observer.events:
            break
        Event().wait(0.01)
    assert coalescer.snapshot()["coalesced_waiter_count"] == 1
    assert [event for event, _at in observer.events] == ["started"]
    release.set()
    owner.join(timeout=2)
    waiter.join(timeout=2)

    assert [event for event, _at in observer.events] == ["started", "finished"]
