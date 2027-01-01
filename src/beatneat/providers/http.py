"""Shared deterministic HTTP policy for external metadata providers."""

from __future__ import annotations

import json
import math
import socket
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from functools import partial
from hashlib import sha256
from http.client import HTTPConnection, HTTPResponse, HTTPSConnection
from ipaddress import ip_address
from threading import Event, Lock, Thread
from typing import Any, Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import (
    AbstractHTTPHandler,
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from beatneat import work_wait
from beatneat.providers.credential_health import KEYED_PROVIDERS, CredentialWatch

# The longest request URL the transport sends, for every provider. Public since 0.8.64 (bus
# 0124) so the media-server requester and the JRiver client check a URL against it before
# they rely on sending one. Only a request to the transport's own configured server may ask
# for a longer one (``HttpRequest.maximum_url_length``).
MAXIMUM_PROVIDER_URL_LENGTH = 2_048
_MAXIMUM_PROVIDER_URL_LENGTH = MAXIMUM_PROVIDER_URL_LENGTH
# 0.8.x (unreleased): answers that mean "busy, ask again shortly" (a cold mirror's Solr search
# times out into a 503), and the longest wait before one busy retry.
_BUSY_STATUSES = frozenset({503, 504})
_BUSY_MAXIMUM_DELAY = 30.0
# 0.9.10: how long the next requests wait for a service that named a wait (``Retry-After``). A
# longer one is not sat out: every job is told that the service pauses, and asks later.
_LONGEST_HELD_WAIT = 8.0
_LONGEST_ASKED_WAIT = 86_400.0
_MAXIMUM_REQUEST_BODY_BYTES = 1_000_000
_MAXIMUM_REQUEST_HEADER_BYTES = 32_768
_MAXIMUM_REQUEST_HEADER_COUNT = 64
_MAXIMUM_RESOLVED_ADDRESSES = 8
type AddressResolver = Callable[[str], tuple[str, ...]]
type ProviderFailureKind = Literal[
    "circuit_breaker",
    "network",
    "http",
    "policy",
    "cancelled",
    # 0.9.10: held back on this computer (``providers/outgoing``): its switch in Settings is off.
    "not_sent",
]
# 0.8.x (unreleased): what a keyed provider's refusal means, read from its status and, for a
# provider that says so in its error document (AcoustID's ``{"code": 4, "message": "invalid API
# key"}``), from that document's code; never the body itself. ``credential_rejected``: the key was
# refused; ``rate_limited``: a quota; ``provider_error``: the provider failed; ``request_rejected``:
# this request was refused (a bad fingerprint, say).
type ProviderErrorReason = Literal[
    "credential_rejected", "rate_limited", "provider_error", "request_rejected"
]


class Clock(Protocol):
    """Time boundary used by rate limiting and retry tests."""

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class ProviderCircuitPersistence(Protocol):
    """Durable, non-secret provider cooldown state shared across app restarts."""

    def load_cooldown_seconds(self) -> float: ...

    def record_open(self, cooldown_seconds: float) -> None: ...

    def record_closed(self) -> None: ...


class ReadableStream(Protocol):
    def read(self, maximum_bytes: int) -> bytes: ...


class SystemClock:
    """Production monotonic clock."""

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class ProviderWaitObserver(Protocol):
    """Told when a request is queued for a shared provider slot instead of doing work."""

    def provider_wait_started(self) -> None: ...

    def provider_wait_finished(self) -> None: ...


# 0.7.90 (part B): who asks for a shared provider slot. ``interactive``: a single request a
# person waits for (one artwork search in the desktop or ``artwork.discover``); ``research``:
# batch research (``library.process``, Deep Research, identification); ``discovery``: batch
# artwork, representative and cover searches; ``other``: everything untagged.
LIMITER_CALLERS: tuple[str, ...] = ("interactive", "research", "discovery", "other")
_caller_scope = threading.local()


class ObservedCancellation:
    """A cancellation check that also reports when its requests are queued (0.7.18).

    Every provider request already carries its caller's cancellation callback, including into
    the parallel catalog threads, so wrapping that callback is how a caller such as the Deep
    Research watchdog learns that a request is waiting for a shared rate-limiter slot, for an
    identical request another lane already owns, or for the client's own retry back-off. A
    plain callable keeps working exactly as before.

    0.7.90 (part B): it may also name its caller (``limiter_caller``, one of
    :data:`LIMITER_CALLERS`), which the shared rate limiters schedule and report by; an
    ``observer`` is then optional.
    """

    __slots__ = ("_is_cancelled", "limiter_caller", "observer")

    def __init__(
        self,
        is_cancelled: Callable[[], bool],
        observer: ProviderWaitObserver | None = None,
        *,
        caller: str | None = None,
    ) -> None:
        self._is_cancelled = is_cancelled
        self.observer = observer
        self.limiter_caller = caller

    def __call__(self) -> bool:
        return self._is_cancelled()


def tagged_cancellation(
    is_cancelled: Callable[[], bool] | None, caller: str
) -> ObservedCancellation:
    """``is_cancelled`` naming ``caller`` for the shared rate limiters (0.7.90 part B); an
    observer and a caller it already names are kept (the innermost caller wins)."""

    if caller not in LIMITER_CALLERS:
        raise ValueError(f"Unknown limiter caller: {caller}")
    base: Callable[[], bool] = is_cancelled if is_cancelled is not None else _never_cancelled
    named = getattr(is_cancelled, "limiter_caller", None)
    return ObservedCancellation(
        base, getattr(is_cancelled, "observer", None), caller=named or caller
    )


def _never_cancelled() -> bool:
    return False


@contextmanager
def limiter_caller_scope(caller: str, *, override: bool = False) -> Iterator[None]:
    """Name the caller of this thread's untagged provider requests (0.7.90 part B). An outer
    scope stays unless ``override`` (``artwork.discover_many``'s lanes are discovery even though
    each runs the single ``artwork.discover``)."""

    if caller not in LIMITER_CALLERS:
        raise ValueError(f"Unknown limiter caller: {caller}")
    previous = getattr(_caller_scope, "value", None)
    if previous is None or override:
        _caller_scope.value = caller
    try:
        yield
    finally:
        _caller_scope.value = previous


def current_limiter_caller() -> str | None:
    """The caller :func:`limiter_caller_scope` names for this thread, or ``None``."""

    value = getattr(_caller_scope, "value", None)
    return value if isinstance(value, str) else None


def limiter_caller_of(is_cancelled: Callable[[], bool] | None) -> str:
    """The caller a request's cancellation callback names, else this thread's scope, else
    ``other``."""

    named = getattr(is_cancelled, "limiter_caller", None)
    if isinstance(named, str) and named in LIMITER_CALLERS:
        return named
    return current_limiter_caller() or "other"


@contextmanager
def _queued_for_provider_slot(is_cancelled: Callable[[], bool] | None) -> Iterator[None]:
    """Bracket time spent queued for a shared provider slot for an observing caller, and (0.7.97
    part B, P3-9) as the ``provider_wait`` phase of the batch timing bound to this thread's
    context, if any (``application/phase_timing``; nothing without one)."""

    from beatneat.application import phase_timing

    observer = is_cancelled.observer if isinstance(is_cancelled, ObservedCancellation) else None
    with phase_timing.phase("provider_wait", "provider rate limiter"):
        if observer is None:
            yield
            return
        observer.provider_wait_started()
        try:
            yield
        finally:
            observer.provider_wait_finished()


# 0.7.90 (part B): the share of a shared limiter's requests batch research gets while other
# callers wait too (``provider_rate_research_share`` / 100); process-wide, read at each turn.
_RESEARCH_SHARE = 0.5
_TURN_POLL_SECONDS = 0.2


def set_research_share(share: float) -> None:
    """Set the research share of every shared limiter (0.10-0.90; 0.7.90 part B)."""

    global _RESEARCH_SHARE
    _RESEARCH_SHARE = min(0.9, max(0.1, float(share)))


def research_share() -> float:
    return _RESEARCH_SHARE


@dataclass(slots=True)
class _CallerWaits:
    requests: int = 0
    wait_seconds: float = 0.0
    longest_wait_seconds: float = 0.0


# 0.7.94 part B (A1): an HTTP 503 from MusicBrainz is a rate signal. The shared
# limiter halves its current rate for SLOW_DOWN_SECONDS (a 503 inside that window halves it
# again, down to an eighth of the configured rate), then climbs back additively: a tenth of the
# configured rate every 10 s, never above the configured rate (AIMD).
SLOW_DOWN_SECONDS = 60.0
_RECOVERY_STEP_SECONDS = 10.0
_RECOVERY_STEP_SHARE = 0.1
_MINIMUM_RATE_SHARE = 0.125


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RateLimiter:
    """Serial minimum-interval limiter with an injectable clock.

    0.7.90 (part B): callers take turns by their kind (``limiter_caller_of``): an interactive
    request goes first; batch research and the others (discovery, other operations) share the
    rate by :func:`research_share` (stride scheduling: each turn goes to the kind furthest
    behind its share); within one kind, first come first served. Each kind's requests and the
    time they waited are counted (:meth:`statistics`). Measured before the change: a Deep
    Research chunk took 6 min alone and 11-15 min beside artwork discovery, the waiting threads
    winning the lock in no order.

    0.7.94 part B (A1): :meth:`record_service_unavailable` slows the limiter down
    after an HTTP 503 (``musicbrainz_503_backoff = slow_down``): half the current rate for
    :data:`SLOW_DOWN_SECONDS`, then back step by step to the configured rate. Without it, a
    burst of MusicBrainz 503 answers opened the shared breaker, which then blocked thousands of
    lookups.
    """

    def __init__(
        self,
        *,
        requests_per_second: float,
        clock: Clock | None = None,
        wall_clock: Callable[[], datetime] | None = None,
        within: RateLimiter | None = None,
    ) -> None:
        if not math.isfinite(requests_per_second) or requests_per_second <= 0:
            raise ValueError("Requests per second must be a positive finite value.")
        # 0.9.10: the service's whole pace, which this slower one is a part of.
        self.within = within
        self._minimum_interval = 1.0 / requests_per_second
        self._requests_per_second = requests_per_second
        self._clock = clock or SystemClock()
        self._wall_clock = wall_clock or _utc_now
        self._last_request_at: float | None = None
        self._lock = Lock()
        self._turn = threading.Condition(self._lock)
        self._busy = False
        self._turns = FairTurns()
        self._waits: dict[str, _CallerWaits] = {
            caller: _CallerWaits() for caller in LIMITER_CALLERS
        }
        # The 503 slow-down (0.7.94 part B): the reduced rate and the end of its window.
        self._reduced_rate: float | None = None
        self._slowed_until: float | None = None
        self._service_unavailable_count = 0
        self._counted_service_unavailable_count = 0
        # 0.9.10: no request before this moment: the service asked for a wait.
        self._held_until: float | None = None

    @property
    def requests_per_second(self) -> float:
        """Expose the configured rate for provider-specific policy validation."""
        return self._requests_per_second

    def _current_rate_locked(self, now: float) -> float:
        """The rate in force now (the caller holds the lock): the configured rate, the reduced
        rate inside a slow-down window, or the rate climbing back after it."""

        if self._reduced_rate is None or self._slowed_until is None:
            return self._requests_per_second
        if now < self._slowed_until:
            return self._reduced_rate
        steps = math.floor((now - self._slowed_until) / _RECOVERY_STEP_SECONDS)
        rate = self._reduced_rate + steps * self._requests_per_second * _RECOVERY_STEP_SHARE
        if rate >= self._requests_per_second:
            self._reduced_rate = None
            self._slowed_until = None
            return self._requests_per_second
        return rate

    def current_requests_per_second(self) -> float:
        """The rate in force now (0.7.94 part B: below the configured rate after a 503)."""

        with self._lock:
            return self._current_rate_locked(self._clock.monotonic())

    def is_slowed(self) -> bool:
        """Whether a 503 slow-down window is running now (0.7.94 part B)."""

        with self._lock:
            return self._slowed_until is not None and self._clock.monotonic() < self._slowed_until

    def record_service_unavailable(self) -> bool:
        """An HTTP 503 answered (0.7.94 part B): halve the current rate for
        :data:`SLOW_DOWN_SECONDS` (never below an eighth of the configured rate).

        Returns whether the limiter was already inside a slow-down window, in which case the 503
        counts toward the provider's shared circuit breaker; the first 503 of a burst does not.
        """

        with self._lock:
            now = self._clock.monotonic()
            already_slowed = self._slowed_until is not None and now < self._slowed_until
            current = self._current_rate_locked(now)
            self._reduced_rate = max(current / 2.0, self._requests_per_second * _MINIMUM_RATE_SHARE)
            self._slowed_until = now + SLOW_DOWN_SECONDS
            self._service_unavailable_count += 1
            if already_slowed:
                self._counted_service_unavailable_count += 1
            return already_slowed

    def hold(self, seconds: float) -> None:
        """0.9.10: the service named a wait (``Retry-After``): nobody asks it before."""

        with self._lock:
            until = self._clock.monotonic() + seconds
            self._held_until = max(until, self._held_until or until)
        if self.within is not None:
            self.within.hold(seconds)

    def _wait_out_hold(self, is_cancelled: Callable[[], bool] | None) -> None:
        with self._lock:
            remaining = (self._held_until or 0.0) - self._clock.monotonic()
            if self._held_until is None or remaining <= 0:
                self._held_until = None
                return
        if remaining > _LONGEST_HELD_WAIT:
            raise _in_cooldown("Provider")
        _interruptible_sleep(self._clock, remaining, is_cancelled)

    def _slow_down_statistics_locked(self) -> dict[str, object]:
        now = self._clock.monotonic()
        rate = self._current_rate_locked(now)
        remaining = max(0.0, self._slowed_until - now) if self._slowed_until is not None else 0.0
        slowed_until = (
            (self._wall_clock() + timedelta(seconds=remaining)).isoformat().replace("+00:00", "Z")
            if remaining > 0
            else None
        )
        return {
            "current_requests_per_second": round(rate, 4),
            "slowed": remaining > 0,
            "recovering": remaining <= 0 and rate < self._requests_per_second,
            "slowed_until": slowed_until,
            "slowed_remaining_seconds": round(remaining, 3),
            "status_503_count": self._service_unavailable_count,
            "status_503_counted_toward_breaker": self._counted_service_unavailable_count,
        }

    def acquire(self, *, is_cancelled: Callable[[], bool] | None = None) -> None:
        """Wait only as long as needed before permitting the next request.

        Parallel workers sharing one limiter queue for their turn while the current holder
        sleeps out the interval; an observing caller is told about both waits (0.7.18).
        """
        caller = limiter_caller_of(is_cancelled)
        started = self._clock.monotonic()
        with _queued_for_provider_slot(is_cancelled):
            self._take_turn(caller, is_cancelled)
            try:
                now = self._clock.monotonic()
                with self._lock:
                    # 0.7.94 part B: a 503 slow-down lengthens the interval (see the class).
                    interval = 1.0 / self._current_rate_locked(now)
                if self._last_request_at is not None:
                    remaining = interval - (now - self._last_request_at)
                    if remaining > 0:
                        _interruptible_sleep(self._clock, remaining, is_cancelled)
                self._wait_out_hold(is_cancelled)
                if self.within is not None:
                    self.within.acquire(is_cancelled=is_cancelled)
                now = self._clock.monotonic()
            except BaseException:
                with self._turn:
                    self._busy = False
                    self._turn.notify_all()
                raise
            with self._turn:
                self._last_request_at = now
                self._busy = False
                waits = self._waits[caller]
                waited = max(0.0, now - started)
                waits.requests += 1
                waits.wait_seconds += waited
                waits.longest_wait_seconds = max(waits.longest_wait_seconds, waited)
                self._turn.notify_all()

    def _take_turn(self, caller: str, is_cancelled: Callable[[], bool] | None) -> None:
        with self._turn:
            ticket = self._turns.enqueue(caller)
            try:
                while True:
                    _raise_if_cancelled(is_cancelled)
                    if not self._busy and self._turns.chosen() == ticket:
                        self._turns.start(ticket, caller, research_share())
                        self._busy = True
                        return
                    self._turn.wait(timeout=_TURN_POLL_SECONDS)
            except BaseException:
                self._turns.withdraw(ticket, caller)
                self._turn.notify_all()
                raise

    def statistics(self) -> dict[str, object]:
        """Each caller kind's requests, waits and queue now (0.7.90 part B)."""

        with self._lock:
            callers = {
                name: {
                    "requests": waits.requests,
                    "wait_seconds": round(waits.wait_seconds, 3),
                    "average_wait_seconds": (
                        round(waits.wait_seconds / waits.requests, 3) if waits.requests else None
                    ),
                    "longest_wait_seconds": round(waits.longest_wait_seconds, 3),
                    "waiting_now": self._turns.waiting(name),
                }
                for name, waits in self._waits.items()
            }
            slow_down = self._slow_down_statistics_locked()
        return {
            "requests_per_second": self._requests_per_second,
            "research_share": research_share(),
            "callers": callers,
            # 0.7.94 part B (A1): the HTTP 503 slow-down state.
            "slow_down": slow_down,
        }


class FairTurns:
    """Whose turn a shared limiter's next request is (0.7.90 part B; not thread-safe: the
    limiter calls it under its lock).

    An interactive request goes first. Batch research and the shared kinds (discovery, other)
    are stride-scheduled by the research share: each turn goes to the kind whose pass is lower
    and adds 1/share to it (0.5: they alternate; 0.8: research four turns in five). A kind that
    was idle rejoins level with the other, never with credit saved while it waited for nothing.
    Within a kind (and between discovery and other) the earliest request goes first.
    """

    def __init__(self) -> None:
        self._next_ticket = 0
        self._queues: dict[str, deque[int]] = {caller: deque() for caller in LIMITER_CALLERS}
        self._passes: dict[str, float] = {"research": 0.0, "shared": 0.0}

    @staticmethod
    def _group(caller: str) -> str:
        return "research" if caller == "research" else "shared"

    def waiting(self, caller: str) -> int:
        return len(self._queues[caller])

    def _group_waiting(self, group: str) -> bool:
        if group == "research":
            return bool(self._queues["research"])
        return bool(self._queues["discovery"] or self._queues["other"])

    def enqueue(self, caller: str) -> int:
        ticket = self._next_ticket
        self._next_ticket += 1
        group = self._group(caller)
        if caller != "interactive" and not self._group_waiting(group):
            other = "shared" if group == "research" else "research"
            if self._group_waiting(other):
                self._passes[group] = max(self._passes[group], self._passes[other])
        self._queues[caller].append(ticket)
        return ticket

    def chosen(self) -> int | None:
        """The ticket whose turn it is, or ``None`` when nobody waits."""

        if self._queues["interactive"]:
            return self._queues["interactive"][0]
        research = self._queues["research"]
        shared = [queue[0] for name in ("discovery", "other") if (queue := self._queues[name])]
        if research and shared:
            if self._passes["research"] <= self._passes["shared"]:
                return research[0]
            return min(shared)
        if research:
            return research[0]
        return min(shared) if shared else None

    def start(self, ticket: int, caller: str, share: float) -> None:
        """``ticket`` (the chosen one) takes its turn."""

        self.withdraw(ticket, caller)
        if caller == "interactive":
            return
        group = self._group(caller)
        self._passes[group] += 1.0 / (share if group == "research" else 1.0 - share)

    def withdraw(self, ticket: int, caller: str) -> None:
        with suppress(ValueError):
            self._queues[caller].remove(ticket)


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """Provider-neutral HTTP request with an explicit timeout."""

    method: str
    url: str = field(repr=False)
    headers: dict[str, str] = field(repr=False)
    body: bytes | None = field(repr=False)
    timeout: float
    maximum_response_bytes: int | None = None
    is_cancelled: Callable[[], bool] | None = None
    # 0.8.x (unreleased): the longest the whole request may take, its body included
    # (``timeout`` bounds each socket wait only, so a slowly streamed answer, such as a release
    # browse with recordings on a cold mirror, took 191 s). Past it the request fails as a slow
    # answer (``network``, not retried and never counted toward the cooldown).
    deadline_seconds: float | None = None
    # Headers carrying a billing or other single-value signal must stay unambiguous on the wire.
    unique_response_headers: frozenset[str] = frozenset()
    # 0.8.64 (bus 0124): a longer URL limit this one request asks for. It applies only to a
    # request to the transport's own configured server (its ``mirror``); every other request
    # keeps ``MAXIMUM_PROVIDER_URL_LENGTH``. ``None``: that limit.
    maximum_url_length: int | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.timeout) or self.timeout <= 0 or self.timeout > 60:
            raise ValueError(
                "Provider request timeout must be finite and between 0 and 60 seconds."
            )
        if self.body is not None and len(self.body) > _MAXIMUM_REQUEST_BODY_BYTES:
            raise ValueError("Provider request body exceeded the safe size limit.")
        if len(self.headers) > _MAXIMUM_REQUEST_HEADER_COUNT:
            raise ValueError("Provider request headers exceeded the safe count limit.")
        header_bytes = sum(
            len(name.encode("utf-8")) + len(value.encode("utf-8")) + 4
            for name, value in self.headers.items()
        )
        if header_bytes > _MAXIMUM_REQUEST_HEADER_BYTES:
            raise ValueError("Provider request headers exceeded the safe size limit.")
        if self.maximum_response_bytes is not None and self.maximum_response_bytes < 1:
            raise ValueError("Request response-size limit must be positive.")
        if self.deadline_seconds is not None and (
            not math.isfinite(self.deadline_seconds) or self.deadline_seconds <= 0
        ):
            raise ValueError("A request's time limit must be positive.")
        if self.maximum_url_length is not None and self.maximum_url_length < 1:
            raise ValueError("A request's URL length limit must be positive.")


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """Provider-neutral bounded HTTP response."""

    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str | None = None


class HttpTransport(Protocol):
    """Injectable network boundary."""

    def send(self, request: HttpRequest) -> HttpResponse: ...


class ProviderHttpError(RuntimeError):
    """Sanitized provider failure that never embeds response bodies or credentials."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None,
        retryable: bool,
        failure_kind: ProviderFailureKind | None = None,
        rate_limited: bool = False,
        provider_reason: ProviderErrorReason | None = None,
        provider_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        # 0.8.x (unreleased): the provider's meaning of a refusal and its own error code
        # (``JsonHttpClient``'s ``error_reason``); None for providers that do not say.
        self.provider_reason: ProviderErrorReason | None = provider_reason
        self.provider_code = provider_code
        self.failure_kind: ProviderFailureKind = failure_kind or (
            "http" if status is not None else "network"
        )
        # 0.7.72 (part C): the provider said its rate limit was reached (HTTP 429, or a 403
        # with ``X-RateLimit-Remaining: 0`` or ``Retry-After``, as GitHub answers), so a caller
        # can tell a rate limit from a refused credential. Never set from a response body.
        self.rate_limited = rate_limited


class ProviderDeadlineError(ProviderHttpError):
    """The whole request ran out of time, including the read of its response."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status=None, retryable=False, failure_kind="network")


def provider_http_error_summary(
    provider: str,
    operation: str,
    error: ProviderHttpError,
) -> str:
    """Return stable, query-free telemetry that separates outage failure classes."""

    provider_name = " ".join(provider.split()) or "Provider"
    operation_name = " ".join(operation.split()) or "request"
    if error.failure_kind == "circuit_breaker":
        detail = "blocked by the shared circuit-breaker cooldown"
    elif error.failure_kind == "network":
        detail = "failed with a network transport error"
    elif error.failure_kind == "http":
        detail = (
            f"failed with HTTP {error.status}"
            if error.status is not None
            else "failed with an HTTP protocol error"
        )
    elif error.failure_kind == "cancelled":
        detail = "was cancelled"
    elif error.failure_kind == "not_sent":
        detail = f"was not sent: {str(error).rstrip('.')}"
    else:
        detail = "was rejected by provider request policy"
    return f"{provider_name} {operation_name} {detail} [{error.failure_kind}]"


class ProviderResponseError(RuntimeError):
    """The provider's response could not be used."""


def _in_cooldown(provider: str) -> ProviderHttpError:
    return ProviderHttpError(
        f"{provider} is in a shared temporary cooldown.",
        status=None,
        retryable=True,
        failure_kind="circuit_breaker",
    )


class ProviderResponseSizeError(ProviderResponseError):
    """The response fell outside the permitted size bounds."""


@dataclass(frozen=True, slots=True)
class CircuitBreakerPolicy:
    """Shared provider-outage threshold and bounded cooldown."""

    failure_threshold: int = 2
    cooldown_seconds: float = 45.0
    maximum_cooldown_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.failure_threshold < 1:
            raise ValueError("Circuit-breaker failure threshold must be positive.")
        if not math.isfinite(self.cooldown_seconds) or self.cooldown_seconds <= 0:
            raise ValueError("Circuit-breaker cooldown must be a positive finite value.")
        if (
            not math.isfinite(self.maximum_cooldown_seconds)
            or self.maximum_cooldown_seconds < self.cooldown_seconds
        ):
            raise ValueError(
                "Circuit-breaker maximum cooldown must be finite and at least the base cooldown."
            )


class ProviderCircuitBreaker:
    """Stop parallel workers from repeatedly paying for the same provider outage."""

    def __init__(
        self,
        provider: str,
        *,
        policy: CircuitBreakerPolicy | None = None,
        clock: Clock | None = None,
        persistence: ProviderCircuitPersistence | None = None,
    ) -> None:
        normalized = " ".join(provider.split())
        if not normalized:
            raise ValueError("Circuit-breaker provider name must not be empty.")
        self._provider = normalized
        self._policy = policy or CircuitBreakerPolicy()
        self._clock = clock or SystemClock()
        self._persistence = persistence
        self._lock = Lock()
        self._consecutive_failures = 0
        restored_cooldown = (
            max(0.0, persistence.load_cooldown_seconds()) if persistence is not None else 0.0
        )
        self._open_until: float | None = (
            self._clock.monotonic() + restored_cooldown if restored_cooldown > 0 else None
        )
        self._probe_in_flight = False
        self._permitted_count = 0
        self._short_circuited_count = 0
        self._retryable_failure_count = 0
        self._success_count = 0
        self._last_success: float | None = None
        self._open_count = 0
        # A restored cooldown represents at least one opening in the current outage. Keeping a
        # separate streak lets repeated failed half-open probes shed a provider's long tail while
        # preserving ``open_count`` as a process-lifetime metric.
        self._outage_open_count = 1 if restored_cooldown > 0 else 0
        # 0.9.10: the end of a wait the service itself named (:meth:`hold`). A restored cooldown
        # longer than the policy's longest can only be one.
        self._held_until: float | None = (
            self._open_until if restored_cooldown > self._policy.maximum_cooldown_seconds else None
        )

    @property
    def policy(self) -> CircuitBreakerPolicy:
        """The threshold and cooldowns in force (0.7.94 part B: from the settings)."""

        with self._lock:
            return self._policy

    def set_policy(self, policy: CircuitBreakerPolicy) -> None:
        """Replace the threshold and cooldowns of a breaker in use (0.7.94 part B, A1).

        The shared breakers live as long as the process, so ``breaker_failure_threshold`` and
        ``breaker_max_cooldown_seconds`` reach them here whenever a provider client is built with
        the current settings. A cooldown already running longer than the new maximum is
        shortened to it; the failure count is kept and judged by the new threshold at the next
        failure.
        """

        with self._lock:
            if policy == self._policy:
                return
            self._policy = policy
            if self._open_until is not None:
                self._open_until = min(
                    self._open_until, self._clock.monotonic() + policy.maximum_cooldown_seconds
                )

    def before_request(self) -> None:
        """Permit a request, one half-open probe, or fail fast during cooldown."""

        with self._lock:
            now = self._clock.monotonic()
            if self._held_locked(now) > 0:
                self._short_circuited_count += 1
                raise _in_cooldown(self._provider)
            if self._open_until is not None:
                if now < self._open_until or self._probe_in_flight:
                    self._short_circuited_count += 1
                    raise _in_cooldown(self._provider)
                self._probe_in_flight = True
            self._permitted_count += 1

    def _held_locked(self, now: float) -> float:
        return 0.0 if self._held_until is None else max(0.0, self._held_until - now)

    def hold(self, seconds: float) -> None:
        """0.9.10: the service named a wait (``Retry-After``): no job asks it before, whatever
        the policy's longest cooldown is, and not after a restart either."""

        with self._lock:
            now = self._clock.monotonic()
            if seconds <= self._held_locked(now):
                return
            self._held_until = now + seconds
        if self._persistence is not None:
            self._persistence.record_open(seconds)

    def answered_recently(self, seconds: float) -> bool:
        """Process-local evidence of connectivity, never restored from a previous run."""
        with self._lock:
            return (
                self._last_success is not None
                and 0 <= self._clock.monotonic() - self._last_success <= seconds
            )

    def record_success(self) -> None:
        """Close the circuit after any successful provider response."""

        close_persistent_cooldown = False
        with self._lock:
            self._success_count += 1
            self._last_success = self._clock.monotonic()
            # A request that was under way when the service named a wait does not end the wait.
            close_persistent_cooldown = (
                self._open_until is not None or self._consecutive_failures > 0
            ) and not self._held_locked(self._clock.monotonic())
            self._consecutive_failures = 0
            self._open_until = None
            self._probe_in_flight = False
            self._outage_open_count = 0
        if close_persistent_cooldown and self._persistence is not None:
            self._persistence.record_closed()

    def record_failure(self, error: ProviderHttpError) -> None:
        """Open only for retryable transport/status failures."""

        if error.retryable:
            self.record_refusal()
        else:
            self.record_neutral()

    def record_refusal(self) -> None:
        """Count one failure of the service, or (0.9.10) one refusal: HTTP 403, or a web page
        in place of data. Several in a row pause it for every job."""

        opened = False
        cooldown_seconds = self._policy.cooldown_seconds
        with self._lock:
            self._probe_in_flight = False
            self._retryable_failure_count += 1
            self._consecutive_failures += 1
            if (
                self._open_until is not None
                or self._consecutive_failures >= self._policy.failure_threshold
            ):
                self._outage_open_count += 1
                cooldown_seconds = min(
                    self._policy.maximum_cooldown_seconds,
                    self._policy.cooldown_seconds * (2 ** (self._outage_open_count - 1)),
                )
                now = self._clock.monotonic()
                self._open_until = now + cooldown_seconds
                cooldown_seconds = max(cooldown_seconds, self._held_locked(now))
                self._open_count += 1
                opened = True
        if opened and self._persistence is not None:
            self._persistence.record_open(cooldown_seconds)

    def record_neutral(self) -> None:
        """Release a half-open probe after a non-outage validation failure."""

        with self._lock:
            self._probe_in_flight = False

    def snapshot(self) -> dict[str, object]:
        """Return sanitized process-local evidence for automation summaries."""

        with self._lock:
            now = self._clock.monotonic()
            remaining = max(0.0, (self._open_until or now) - now, self._held_locked(now))
            return {
                "provider": self._provider,
                "state": "open" if remaining > 0 else "closed",
                "cooldown_remaining_seconds": round(remaining, 3),
                "consecutive_failures": self._consecutive_failures,
                "permitted_count": self._permitted_count,
                "short_circuited_count": self._short_circuited_count,
                "retryable_failure_count": self._retryable_failure_count,
                "success_count": self._success_count,
                "open_count": self._open_count,
            }


@dataclass(slots=True)
class _InFlightJsonRequest:
    completed: Event
    payload: dict[str, object] | None = None
    error: BaseException | None = None


class ProviderRequestCoalescer:
    """Share one exact in-flight JSON request across parallel provider workers."""

    def __init__(self, provider: str) -> None:
        normalized = " ".join(provider.split())
        if not normalized:
            raise ValueError("Request-coalescer provider name must not be empty.")
        self._provider = normalized
        self._lock = Lock()
        self._in_flight: dict[str, _InFlightJsonRequest] = {}
        self._owner_count = 0
        self._waiter_count = 0
        self._completed_waiter_count = 0
        self._failed_waiter_count = 0

    def execute(
        self,
        request_key: str,
        call: Callable[[], dict[str, object]],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        """Run one owner request while exact concurrent callers await its result."""

        with self._lock:
            request = self._in_flight.get(request_key)
            owner = request is None
            if request is None:
                request = _InFlightJsonRequest(completed=Event())
                self._in_flight[request_key] = request
                self._owner_count += 1
            else:
                self._waiter_count += 1
        if owner:
            try:
                request.payload = call()
            except BaseException as exc:
                request.error = exc
            finally:
                with self._lock:
                    self._in_flight.pop(request_key, None)
                request.completed.set()
            if request.error is not None:
                raise request.error
            if request.payload is None:
                raise RuntimeError("Coalesced provider request ended without a result.")
            return deepcopy(request.payload)

        # Awaiting another lane's identical in-flight request is queueing, not stalling; the
        # owner's request timeout and cancellation still bound a request that stops responding.
        with _queued_for_provider_slot(is_cancelled):
            while not request.completed.wait(timeout=0.05):
                _raise_if_cancelled(is_cancelled)
        _raise_if_cancelled(is_cancelled)
        if request.error is not None:
            with self._lock:
                self._failed_waiter_count += 1
            raise request.error
        if request.payload is None:
            raise RuntimeError("Coalesced provider request ended without a result.")
        with self._lock:
            self._completed_waiter_count += 1
        return deepcopy(request.payload)

    def snapshot(self) -> dict[str, object]:
        """Return sanitized process-local coalescing evidence."""

        with self._lock:
            return {
                "provider": self._provider,
                "owner_request_count": self._owner_count,
                "coalesced_waiter_count": self._waiter_count,
                "completed_waiter_count": self._completed_waiter_count,
                "failed_waiter_count": self._failed_waiter_count,
                "active_request_count": len(self._in_flight),
            }


class _RejectRedirectHandler(HTTPRedirectHandler):
    """Prevent urllib from forwarding provider requests or headers to redirects."""

    def redirect_request(
        self,
        request: Request,
        file_pointer: object,
        code: int,
        message: str,
        headers: object,
        new_url: str,
    ) -> None:
        close = getattr(file_pointer, "close", None)
        if callable(close):
            close()
        raise ProviderHttpError(
            "Provider redirect was rejected.",
            status=code,
            retryable=False,
            failure_kind="policy",
        )


class _CaptureRedirectHandler(HTTPRedirectHandler):
    """Leave redirect responses for the bounded transport loop to validate."""

    def redirect_request(
        self,
        request: Request,
        file_pointer: object,
        code: int,
        message: str,
        headers: object,
        new_url: str,
    ) -> None:
        return None


class _PinnedRequest(Request):
    """urllib request carrying the exact validated addresses for its destination."""

    pinned_addresses: tuple[str, ...]


_DEFAULT_TLS_CONTEXT: ssl.SSLContext | None = None
_DEFAULT_TLS_CONTEXT_LOCK = Lock()


def default_tls_context() -> ssl.SSLContext:
    """The process's default TLS context for provider requests, built on first use (0.8.35).

    ``ssl.create_default_context()`` loads the system's certificate store: about 0.3 s on
    Windows, each time. Every transport used to build its own when it was constructed, so a
    window action that constructed provider clients (a Review selection's cover search: five
    transports) loaded the store five times on the GUI thread. The context is now built once,
    by the first HTTPS request (on the thread sending it), and shared: it is configured once and
    never changed afterwards, and an ``SSLContext`` may wrap sockets from several threads.
    """

    global _DEFAULT_TLS_CONTEXT
    context = _DEFAULT_TLS_CONTEXT
    if context is None:
        with _DEFAULT_TLS_CONTEXT_LOCK:
            context = _DEFAULT_TLS_CONTEXT
            if context is None:
                context = ssl.create_default_context()
                # Python's own minimum since 3.10, said here whatever the system's OpenSSL allows.
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                _DEFAULT_TLS_CONTEXT = context
    return context


class _PinnedHTTPSConnection(HTTPSConnection):
    """Dial only prevalidated addresses while verifying the original DNS host."""

    def __init__(
        self,
        host: str,
        *,
        pinned_addresses: tuple[str, ...],
        context: ssl.SSLContext | None = None,
        peer_check: Callable[[bytes], None] | None = None,
        **kwargs: Any,
    ) -> None:
        self._tls_context = context or default_tls_context()
        super().__init__(host, context=self._tls_context, **kwargs)
        self._pinned_addresses = pinned_addresses
        # 0.8.63: an approved self-signed certificate is checked after the handshake, before
        # any request byte is sent (providers/tls_pin.py).
        self._peer_check = peer_check

    def connect(self) -> None:
        last_error: OSError | None = None
        if self.timeout is None:
            raise TimeoutError("Provider connection requires a finite timeout.")
        deadline = time.monotonic() + self.timeout
        for address in self._pinned_addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                last_error = TimeoutError("Provider connection deadline was exceeded.")
                continue
            try:
                self.sock = socket.create_connection((address, self.port), remaining)
            except OSError as exc:
                last_error = exc
                continue
            break
        else:
            if last_error is not None:
                raise last_error
            raise OSError("Provider destination had no validated addresses.")
        self.sock = self._tls_context.wrap_socket(self.sock, server_hostname=self.host)
        if self._peer_check is not None:
            try:
                self._peer_check(self.sock.getpeercert(binary_form=True) or b"")
            except BaseException:
                self.sock.close()
                raise


class _PinnedHTTPSHandler(HTTPSHandler):
    """Bind urllib HTTPS requests to the addresses validated for that request."""

    def __init__(
        self,
        *,
        context: ssl.SSLContext | None = None,
        peer_check: Callable[[bytes], None] | None = None,
    ) -> None:
        # Not HTTPSHandler.__init__: given no context it builds one at once, loading the
        # certificate store (0.8.35). The shared default is taken when a request opens.
        AbstractHTTPHandler.__init__(self)
        self._given_tls_context = context
        self._peer_check = peer_check

    @property
    def _tls_context(self) -> ssl.SSLContext:
        return self._given_tls_context or default_tls_context()

    def https_open(self, request: Request) -> HTTPResponse:
        if not isinstance(request, _PinnedRequest) or not request.pinned_addresses:
            raise URLError("provider request was missing validated addresses")

        def connection_factory(host: str, **kwargs: Any) -> _PinnedHTTPSConnection:
            return _PinnedHTTPSConnection(
                host,
                pinned_addresses=request.pinned_addresses,
                peer_check=self._peer_check,
                **kwargs,
            )

        return self.do_open(connection_factory, request, context=self._tls_context)


class _PinnedHTTPConnection(HTTPConnection):
    """Plain HTTP to prevalidated loopback addresses only (a local mirror, 0.7.78)."""

    def __init__(self, host: str, *, pinned_addresses: tuple[str, ...], **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._pinned_addresses = pinned_addresses

    def connect(self) -> None:
        last_error: OSError | None = None
        if self.timeout is None:
            raise TimeoutError("Provider connection requires a finite timeout.")
        deadline = time.monotonic() + self.timeout
        for address in self._pinned_addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                last_error = TimeoutError("Provider connection deadline was exceeded.")
                continue
            try:
                self.sock = socket.create_connection((address, self.port), remaining)
            except OSError as exc:
                last_error = exc
                continue
            return
        if last_error is not None:
            raise last_error
        raise OSError("Provider destination had no validated addresses.")


class _PinnedHTTPHandler(HTTPHandler):
    """Bind urllib plain-HTTP requests to the addresses validated for that request."""

    def http_open(self, request: Request) -> HTTPResponse:
        if not isinstance(request, _PinnedRequest) or not request.pinned_addresses:
            raise URLError("provider request was missing validated addresses")

        def connection_factory(host: str, **kwargs: Any) -> _PinnedHTTPConnection:
            return _PinnedHTTPConnection(host, pinned_addresses=request.pinned_addresses, **kwargs)

        return self.do_open(connection_factory, request)


_LOOPBACK_NAMES = frozenset({"localhost"})
# The public MusicBrainz service is never a "mirror": its rate limit stays.
_PUBLIC_MUSICBRAINZ_HOSTS = ("musicbrainz.org",)


@dataclass(frozen=True, slots=True)
class LocalMirrorOrigin:
    """One operator-configured self-hosted provider mirror (0.7.78, ``musicbrainz_mirror_url``).

    Requests to exactly this origin (scheme, host, port) may resolve to private or loopback
    addresses and, when the host is a loopback name or address, use plain HTTP; every other
    destination keeps the public HTTPS policy. The addresses are still resolved, bounded and
    pinned per request, HTTPS still verifies the host's certificate, proxies are still ignored,
    redirects are still refused and the response's final URL must still equal the request's.
    """

    scheme: Literal["https", "http"]
    host: str
    port: int

    @classmethod
    def from_url(cls, url: str) -> LocalMirrorOrigin:
        """Validate a mirror's base URL (``ValueError`` with the reason)."""

        if len(url) > _MAXIMUM_PROVIDER_URL_LENGTH or any(ord(character) < 33 for character in url):
            raise ValueError("A mirror URL is one absolute http(s) URL without spaces.")
        parsed = urlsplit(url)
        scheme = parsed.scheme.casefold()
        host = (parsed.hostname or "").casefold()
        if scheme not in {"https", "http"} or not host:
            raise ValueError("A mirror URL starts with https:// (or http:// for this computer).")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("A mirror URL must not carry credentials.")
        if parsed.query or parsed.fragment:
            raise ValueError("A mirror URL must not carry a query or fragment.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("A mirror URL's port is invalid.") from exc
        if any(
            host == public or host.endswith(f".{public}") for public in _PUBLIC_MUSICBRAINZ_HOSTS
        ):
            raise ValueError("musicbrainz.org is the public service, not a mirror.")
        if scheme == "http" and not _is_loopback_host(host):
            raise ValueError(
                "Plain http:// is accepted only for this computer (localhost, 127.0.0.1, ::1); "
                "use https:// for a mirror elsewhere on the network."
            )
        return cls(
            scheme="https" if scheme == "https" else "http",
            host=host,
            port=port if port is not None else (443 if scheme == "https" else 80),
        )

    def matches(self, url: str) -> bool:
        parsed = urlsplit(url)
        try:
            port = parsed.port
        except ValueError:
            return False
        scheme = parsed.scheme.casefold()
        default = 443 if scheme == "https" else 80
        return (
            scheme == self.scheme
            and (parsed.hostname or "").casefold() == self.host
            and (port if port is not None else default) == self.port
            and parsed.username is None
            and parsed.password is None
        )

    def permits_addresses(self, addresses: tuple[Any, ...]) -> bool:
        """Loopback only over HTTP; over HTTPS any unicast address (a LAN mirror included)."""

        if self.scheme == "http":
            return all(address.is_loopback for address in addresses)
        return all(
            not (address.is_multicast or address.is_unspecified or address.is_reserved)
            for address in addresses
        )


def _is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class RedirectRule:
    """One host-specific path rule for a redirect destination."""

    hosts: frozenset[str] = frozenset()
    host_suffixes: tuple[str, ...] = ()
    path_prefixes: tuple[str, ...] = ()
    path_fragments: tuple[str, ...] = ()
    allow_query: bool = False
    exact_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.allow_query and (
            not self.hosts
            or self.host_suffixes
            or self.path_fragments
            or not (self.path_prefixes or self.exact_paths)
        ):
            raise ValueError("A signed redirect needs explicit hosts and paths.")
        if not self.hosts and not self.host_suffixes:
            raise ValueError("A redirect rule must authorize at least one host.")
        for host in self.hosts:
            _validate_policy_host(host)
        for suffix in self.host_suffixes:
            if not suffix.startswith("."):
                raise ValueError("Redirect host suffixes must begin with a dot.")
            _validate_policy_host(suffix[1:])
        for path_rule in (*self.path_prefixes, *self.path_fragments, *self.exact_paths):
            if (
                not path_rule.startswith("/")
                or "\\" in path_rule
                or "\x00" in path_rule
                or path_rule != unquote(path_rule)
            ):
                raise ValueError("Redirect path rules must be normalized absolute URL paths.")

    def permits(self, host: str, path: str) -> bool:
        host_allowed = host in self.hosts or any(
            host.endswith(suffix) and host != suffix[1:] for suffix in self.host_suffixes
        )
        if not host_allowed:
            return False
        if not (self.path_prefixes or self.path_fragments or self.exact_paths):
            return True
        return (
            path in self.exact_paths
            or any(path.startswith(prefix) for prefix in self.path_prefixes)
            or any(fragment in path for fragment in self.path_fragments)
        )


@dataclass(frozen=True, slots=True)
class RedirectPolicy:
    """Narrow HTTPS destination policy for providers with known redirect infrastructure."""

    allowed_hosts: frozenset[str]
    allowed_host_suffixes: tuple[str, ...] = ()
    allowed_path_prefixes: tuple[str, ...] = ()
    allowed_path_fragments: tuple[str, ...] = ()
    rules: tuple[RedirectRule, ...] = ()
    maximum_redirects: int = 2
    maximum_resolved_addresses: int = _MAXIMUM_RESOLVED_ADDRESSES
    # A consumer can further restrict the raw Location before urljoin normalizes it.
    # This never replaces the destination rules or the public-address check.
    allow_location: Callable[[str], bool] | None = None

    def __post_init__(self) -> None:
        if self.maximum_redirects < 1 or self.maximum_redirects > 5:
            raise ValueError("Maximum redirects must be between 1 and 5.")
        if not 1 <= self.maximum_resolved_addresses <= 32:
            raise ValueError("Maximum resolved addresses must be between 1 and 32.")
        for host in self.allowed_hosts:
            _validate_policy_host(host)
        for suffix in self.allowed_host_suffixes:
            if not suffix.startswith("."):
                raise ValueError("Redirect host suffixes must begin with a dot.")
            _validate_policy_host(suffix[1:])
        for path_rule in (*self.allowed_path_prefixes, *self.allowed_path_fragments):
            if (
                not path_rule.startswith("/")
                or "\\" in path_rule
                or "\x00" in path_rule
                or path_rule != unquote(path_rule)
            ):
                raise ValueError("Redirect path rules must be normalized absolute URL paths.")

    def permits(self, url: str) -> bool:
        """Return whether one absolute HTTPS destination is explicitly allowed."""
        try:
            _validate_provider_url(url)
        except ValueError:
            return False
        parsed = urlsplit(url)
        if parsed.fragment:
            return False
        host = (parsed.hostname or "").casefold()
        path = unquote(parsed.path)
        if unquote(path) != path:
            return False
        if "\\" in path or "\x00" in path or any(part == ".." for part in path.split("/")):
            return False
        if self.rules:
            return any(
                (not parsed.query or rule.allow_query) and rule.permits(host, path)
                for rule in self.rules
            )
        if parsed.query:
            return False
        host_allowed = host in self.allowed_hosts or any(
            host.endswith(suffix) and host != suffix[1:] for suffix in self.allowed_host_suffixes
        )
        if not host_allowed:
            return False
        if not self.allowed_path_prefixes and not self.allowed_path_fragments:
            return True
        return any(path.startswith(prefix) for prefix in self.allowed_path_prefixes) or any(
            fragment in path for fragment in self.allowed_path_fragments
        )


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded exponential backoff settings."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    maximum_delay_seconds: float = 8.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("Retry policy must allow at least one attempt.")
        if not math.isfinite(self.base_delay_seconds) or not math.isfinite(
            self.maximum_delay_seconds
        ):
            raise ValueError("Retry delays must be finite.")
        if self.base_delay_seconds < 0 or self.maximum_delay_seconds < 0:
            raise ValueError("Retry delays must not be negative.")

    def delay_for(self, retry_number: int) -> float:
        return float(
            min(self.base_delay_seconds * (2 ** (retry_number - 1)), self.maximum_delay_seconds)
        )


@dataclass(frozen=True, slots=True)
class _StreamingDownload:
    write_chunk: Callable[[bytes], object]
    check_response: Callable[[int, dict[str, str]], None] | None


def _response_headers(
    pairs: Iterable[tuple[str, str]], unique: frozenset[str] = frozenset()
) -> dict[str, str]:
    """The response headers by lower-case name. A repeated name in ``unique`` (a billing
    or other single-value signal) is refused; repeated Cache-Control and Vary lines are
    joined; any other repeat keeps its last value."""

    headers: dict[str, str] = {}
    for name, value in pairs:
        key = name.lower()
        if key in headers and key in unique:
            raise ProviderHttpError(
                "Provider returned a repeated single-value response header.",
                status=None,
                retryable=False,
                failure_kind="policy",
            )
        if key in headers and key in {"cache-control", "vary"}:
            headers[key] += ", " + value
        else:
            headers[key] = value
    return headers


class UrllibTransport:
    """Small production transport that bounds response memory and surfaces HTTP statuses."""

    def __init__(
        self,
        *,
        maximum_body_bytes: int = 5_000_000,
        redirect_policy: RedirectPolicy | None = None,
        address_resolver: AddressResolver | None = None,
        mirror: LocalMirrorOrigin | None = None,
        tls_context: ssl.SSLContext | None = None,
        peer_certificate_check: Callable[[bytes], None] | None = None,
    ) -> None:
        """``mirror`` (0.7.78): the one self-hosted origin allowed private addresses and, on
        a loopback host, plain HTTP (``LocalMirrorOrigin``). ``tls_context`` and
        ``peer_certificate_check`` (0.8.63) come together: a media server connection whose
        owner approved one exact self-signed certificate (``providers/tls_pin``)."""

        if maximum_body_bytes < 1:
            raise ValueError("Maximum response size must be positive.")
        if mirror is not None and redirect_policy is not None:
            raise ValueError("A mirror transport follows no redirects.")
        if (tls_context is None) != (peer_certificate_check is None) or (
            tls_context is not None and mirror is None
        ):
            raise ValueError("A pinned certificate belongs to one configured server.")
        self._maximum_body_bytes = maximum_body_bytes
        self._redirect_policy = redirect_policy
        # 0.9.10: asked before each redirect is followed (``providers/outgoing``: the service's
        # switch may have been turned off since the first request).
        self.before_redirect: Callable[[], None] | None = None
        self._address_resolver = address_resolver or _resolve_addresses
        self._mirror = mirror
        handler = _RejectRedirectHandler() if redirect_policy is None else _CaptureRedirectHandler()
        self._opener = build_opener(
            handler,
            ProxyHandler({}),
            _PinnedHTTPSHandler(context=tls_context, peer_check=peer_certificate_check),
            _PinnedHTTPHandler(),
        )

    def send(self, request: HttpRequest) -> HttpResponse:
        if request.deadline_seconds is None:
            return self._send(request)
        # 0.8.x (unreleased): the request's whole time limit, body included.
        deadline = time.monotonic() + request.deadline_seconds
        user_cancelled = request.is_cancelled

        def cancelled_or_late() -> bool:
            return bool(user_cancelled is not None and user_cancelled()) or (
                time.monotonic() >= deadline
            )

        try:
            return self._send(
                replace(request, is_cancelled=cancelled_or_late, deadline_seconds=None)
            )
        except ProviderHttpError as error:
            if (
                error.failure_kind == "cancelled"
                and not (user_cancelled is not None and user_cancelled())
                and time.monotonic() >= deadline
            ):
                raise ProviderDeadlineError("Provider request exceeded its time limit.") from error
            raise

    def download(
        self,
        request: HttpRequest,
        write_chunk: Callable[[bytes], object],
        *,
        check_response: Callable[[int, dict[str, str]], None] | None = None,
    ) -> HttpResponse:
        """Stream a bounded successful GET to a private staging file on this thread.

        A range-aware caller must supply a final-response check before streaming 206.
        The staged sink's owner verifies the expected length and digest before use.
        """
        if (
            request.method != "GET"
            or request.body is not None
            or request.deadline_seconds is None
            or request.maximum_response_bytes is None
            or self._mirror is not None
        ):
            raise ValueError("Downloads require a bounded public HTTPS GET.")
        deadline = time.monotonic() + request.deadline_seconds
        user_cancelled = request.is_cancelled
        interrupted = False

        def cancelled_or_late() -> bool:
            nonlocal interrupted
            interrupted = interrupted or (user_cancelled is not None and user_cancelled())
            return interrupted or time.monotonic() >= deadline

        try:
            return self._send(
                replace(request, is_cancelled=cancelled_or_late),
                download=_StreamingDownload(write_chunk, check_response),
            )
        except ProviderHttpError as error:
            if error.failure_kind == "cancelled" and not interrupted:
                raise ProviderDeadlineError("Provider download exceeded its time limit.") from error
            raise

    def _send(
        self,
        request: HttpRequest,
        *,
        download: _StreamingDownload | None = None,
    ) -> HttpResponse:
        _raise_if_cancelled(request.is_cancelled)
        _validate_provider_url(
            request.url, mirror=self._mirror, maximum_length=request.maximum_url_length
        )
        maximum_body_bytes = (
            self._maximum_body_bytes
            if request.maximum_response_bytes is None
            else min(self._maximum_body_bytes, request.maximum_response_bytes)
        )
        if self._redirect_policy is not None and not self._redirect_policy.permits(request.url):
            raise ProviderHttpError(
                "Provider initial destination is outside the allowlist.",
                status=None,
                retryable=False,
                failure_kind="policy",
            )
        current_url = request.url
        current_headers = dict(request.headers)
        redirect_headers = {"accept", "user-agent"}
        if download is not None and download.check_response is not None:
            redirect_headers.update(("accept-encoding", "range", "if-range"))
        redirect_count = 0
        while True:
            _raise_if_cancelled(request.is_cancelled)
            pinned_addresses = self._require_public_destination(
                current_url,
                request.is_cancelled,
            )
            wire_request = _PinnedRequest(
                current_url,
                data=request.body,
                headers=current_headers,
                method=request.method,
            )
            wire_request.pinned_addresses = pinned_addresses
            open_wire_response = partial(
                self._opener.open,
                wire_request,
                timeout=request.timeout,
            )
            try:
                open_response = (
                    open_wire_response()  # nosec B310 - URL policy is validated above
                    if request.is_cancelled is None
                    else _call_cancellable(
                        open_wire_response,  # nosec B310
                        request.is_cancelled,
                        discard=lambda response: response.close(),
                    )
                )
                with open_response as response:
                    status = int(response.status)
                    headers = _response_headers(
                        response.headers.items(), request.unique_response_headers
                    )
                    if download is not None and (
                        status == 200 or (status == 206 and download.check_response is not None)
                    ):
                        if download.check_response is not None:
                            _check_download_headers(response, status)
                            download.check_response(status, headers)
                        _write_download(
                            response, maximum_body_bytes, download.write_chunk, request.is_cancelled
                        )
                        body = b""
                    else:
                        limit = (
                            maximum_body_bytes
                            if download is None
                            else min(maximum_body_bytes, 65_536)
                        )
                        body = _read_bounded(response, limit, request.is_cancelled)
            except HTTPError as error:
                try:
                    status = int(error.code)
                    headers = _response_headers(
                        error.headers.items(), request.unique_response_headers
                    )
                    if status in {301, 302, 303, 307, 308} and self._redirect_policy is not None:
                        location = headers.get("location")
                        allow = self._redirect_policy.allow_location
                        target = (
                            urljoin(current_url, location)
                            if location is not None and (allow is None or allow(location))
                            else ""
                        )
                        if not self._redirect_policy.permits(target):
                            raise ProviderHttpError(
                                "Provider redirect destination is outside the allowlist.",
                                status=status,
                                retryable=False,
                                failure_kind="policy",
                            ) from error
                        redirect_count += 1
                        if redirect_count > self._redirect_policy.maximum_redirects:
                            raise ProviderHttpError(
                                "Provider redirect limit was exceeded.",
                                status=status,
                                retryable=False,
                                failure_kind="policy",
                            ) from error
                        previous_host = (urlsplit(current_url).hostname or "").casefold()
                        target_host = (urlsplit(target).hostname or "").casefold()
                        if previous_host != target_host:
                            current_headers = {
                                key: value
                                for key, value in current_headers.items()
                                if key.casefold() in redirect_headers
                            }
                        if self.before_redirect is not None:
                            self.before_redirect()
                        current_url = target
                        continue
                    limit = (
                        maximum_body_bytes if download is None else min(maximum_body_bytes, 65_536)
                    )
                    body = _read_bounded(error, limit, request.is_cancelled)
                finally:
                    error.close()
            except (URLError, TimeoutError, OSError) as error:
                raise ProviderHttpError(
                    "Provider transport failed.",
                    status=None,
                    retryable=True,
                    failure_kind="network",
                ) from error
            break
        if len(body) > maximum_body_bytes:
            raise ProviderResponseSizeError("Provider response exceeded the configured size limit.")
        return HttpResponse(status=status, headers=headers, body=body, final_url=current_url)

    def _require_public_destination(
        self,
        url: str,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[str, ...]:
        host = urlsplit(url).hostname
        if host is None:
            raise ProviderHttpError(
                "Provider destination was invalid.",
                status=None,
                retryable=False,
                failure_kind="policy",
            )
        try:
            resolve = partial(self._address_resolver, host)
            addresses = (
                resolve() if is_cancelled is None else _call_cancellable(resolve, is_cancelled)
            )
        except OSError as error:
            raise ProviderHttpError(
                "Provider destination could not be resolved.",
                status=None,
                retryable=True,
                failure_kind="network",
            ) from error
        if not addresses:
            raise ProviderHttpError(
                "Provider destination could not be resolved.",
                status=None,
                retryable=True,
                failure_kind="network",
            )
        address_limit = (
            _MAXIMUM_RESOLVED_ADDRESSES
            if self._redirect_policy is None
            else self._redirect_policy.maximum_resolved_addresses
        )
        if len(addresses) > address_limit:
            raise ProviderHttpError(
                "Provider destination resolved to too many addresses.",
                status=None,
                retryable=False,
                failure_kind="policy",
            )
        try:
            parsed_addresses = tuple(ip_address(address) for address in addresses)
        except ValueError as error:
            raise ProviderHttpError(
                "Provider destination resolution was invalid.",
                status=None,
                retryable=False,
                failure_kind="policy",
            ) from error
        if self._mirror is not None and self._mirror.matches(url):
            if not self._mirror.permits_addresses(parsed_addresses):
                raise ProviderHttpError(
                    "The mirror's address is not allowed (plain HTTP needs this computer).",
                    status=None,
                    retryable=False,
                    failure_kind="policy",
                )
            return tuple(str(address) for address in parsed_addresses)
        if any(not address.is_global for address in parsed_addresses):
            raise ProviderHttpError(
                "Provider destination did not resolve exclusively to the public network.",
                status=None,
                retryable=False,
                failure_kind="policy",
            )
        return tuple(str(address) for address in parsed_addresses)


class JsonHttpClient:
    """Rate-limited JSON client with bounded retries and sanitized failures."""

    _RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        *,
        transport: HttpTransport,
        rate_limiter: RateLimiter,
        retry_policy: RetryPolicy | None = None,
        clock: Clock | None = None,
        response_url_policy: RedirectPolicy | None = None,
        circuit_breaker: ProviderCircuitBreaker | None = None,
        request_coalescer: ProviderRequestCoalescer | None = None,
        mirror: LocalMirrorOrigin | None = None,
        slow_down_on_service_unavailable: bool = False,
        error_reason: Callable[[HttpResponse], tuple[ProviderErrorReason | None, int | None]]
        | None = None,
        credential_watch: CredentialWatch | None = None,
        busy_retries: int = 0,
        busy_retry_seconds: float = 2.0,
        ask_through: Callable[[Callable[[], dict[str, object]]], dict[str, object]] | None = None,
    ) -> None:
        # 0.9.10: what each JSON request goes through before the breaker (a provider's
        # ``presence.ask``, which holds requests to a service that has stopped answering).
        self._ask_through = ask_through
        # 0.8.x (unreleased): how often a busy answer (HTTP 503 or 504) is asked again, with a
        # wait from ``busy_retry_seconds`` doubling, before it counts toward the cooldown.
        if busy_retries < 0 or not math.isfinite(busy_retry_seconds) or busy_retry_seconds < 0:
            raise ValueError("Busy retries and their delay must not be negative.")
        self._busy_retries = int(busy_retries)
        self._busy_retry_seconds = float(busy_retry_seconds)
        self._busy_lock = Lock()
        self._busy_retry_count = 0
        self._busy_recovered_count = 0
        # 0.8.x (unreleased): a keyed provider's key (Discogs' token): a refusal
        # (``credential_rejected``) is recorded and pauses this provider until the key changes, a
        # success clears it (``providers.credential_health``).
        self._credential_watch = credential_watch
        # 0.8.x (unreleased): reads what a refused response means (its status and, for AcoustID,
        # its error document's code): ``credential_rejected`` and ``request_rejected`` are never
        # retried, ``rate_limited`` and ``provider_error`` are, as other retryable statuses.
        self._error_reason = error_reason
        self._mirror = mirror
        self._transport = transport
        # 0.9.10: a transport with a switch (``providers/outgoing``) refuses before the wait for a
        # slot, and once more right before it sends.
        self._may_send: Callable[[], None] | None = getattr(transport, "check", None)
        self._rate_limiter = rate_limiter
        self._retry_policy = retry_policy or RetryPolicy()
        self._clock = clock or SystemClock()
        self._response_url_policy = response_url_policy
        self._circuit_breaker = circuit_breaker
        self._request_coalescer = request_coalescer
        # 0.7.94 part B (A1): MusicBrainz's client with musicbrainz_503_backoff =
        # slow_down. An HTTP 503 slows the shared limiter down (RateLimiter.
        # record_service_unavailable) and counts toward the breaker only inside a slow-down
        # window; other statuses, transport errors and other providers keep the breaker rules.
        self._slow_down_on_service_unavailable = slow_down_on_service_unavailable

    @property
    def requests_per_second(self) -> float:
        """Expose the effective transport rate without allowing mutation."""
        return self._rate_limiter.requests_per_second

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        """Return one JSON object or raise a body-free provider exception."""
        _validate_provider_url(request.url, mirror=self._mirror)
        if self._request_coalescer is not None:
            return self._request_coalescer.execute(
                _request_coalescing_key(request),
                lambda: self._request_json_uncoalesced(request),
                is_cancelled=request.is_cancelled,
            )
        return self._request_json_uncoalesced(request)

    def request_json_array(self, request: HttpRequest) -> list[object]:
        """Return one JSON array or raise a body-free provider exception (0.7.72).

        GitHub's release list (the update check's pre-release channel) answers an array; the
        same retries, rate limit, response-size bound, destination check and circuit breaker
        apply as to :meth:`request_json`. Array requests are never coalesced.
        """
        _validate_provider_url(request.url, mirror=self._mirror)
        return self._request_uncoalesced(
            request, lambda response: _decode_json_array(response.body)
        )

    def request_json_with_headers(
        self, request: HttpRequest
    ) -> tuple[dict[str, object], dict[str, str]]:
        """Return a JSON object and validated response headers for header-governed caching."""
        _validate_provider_url(request.url, mirror=self._mirror)
        return self._request_uncoalesced(
            request, lambda response: (_decode_json_object(response.body), response.headers)
        )

    def _request_json_uncoalesced(self, request: HttpRequest) -> dict[str, object]:
        """Execute the one owner request selected by the optional single-flight boundary."""

        def send() -> dict[str, object]:
            return self._request_uncoalesced(
                request, lambda response: _decode_json_object(response.body)
            )

        return send() if self._ask_through is None else self._ask_through(send)

    def _request_uncoalesced[T](
        self, request: HttpRequest, decode: Callable[[HttpResponse], T]
    ) -> T:
        """One request with bounded retries; ``decode`` turns the body into the payload."""

        watch = self._credential_watch
        if watch is not None and watch.health.paused(watch.provider, watch.secret):
            label = KEYED_PROVIDERS.get(watch.provider, watch.provider)
            raise ProviderHttpError(
                f"{label} lookups are paused: {label} rejected the stored key.",
                status=None,
                retryable=False,
                failure_kind="policy",
                provider_reason="credential_rejected",
            )
        try:
            last_error: ProviderHttpError | None = None
            attempt = 0
            busy_retried = 0
            while attempt < self._retry_policy.max_attempts:
                attempt += 1
                _raise_if_cancelled(request.is_cancelled)
                if self._may_send is not None:
                    self._may_send()
                if self._circuit_breaker is not None:
                    self._circuit_breaker.before_request()
                response: HttpResponse | None = None
                try:
                    wait_reason = (
                        work_wait.MUSICBRAINZ
                        if request.url.startswith("https://musicbrainz.org/")
                        else work_wait.LIMIT
                    )
                    with work_wait.waiting(wait_reason):
                        self._rate_limiter.acquire(is_cancelled=request.is_cancelled)
                except ProviderHttpError:
                    # Cancelled, or held: a half-open probe that was never sent is given back.
                    if self._circuit_breaker is not None:
                        self._circuit_breaker.record_neutral()
                    raise
                try:
                    response = self._transport.send(request)
                except ProviderHttpError as error:
                    if error.failure_kind == "not_sent":
                        # It says nothing about the service.
                        if self._circuit_breaker is not None:
                            self._circuit_breaker.record_neutral()
                        raise
                    last_error = error
                    if self._circuit_breaker is not None:
                        self._circuit_breaker.record_failure(error)
                    if not error.retryable or attempt == self._retry_policy.max_attempts:
                        raise
                else:
                    if 200 <= response.status < 300:
                        if response.final_url is None or (
                            response.final_url != request.url
                            and (
                                self._response_url_policy is None
                                or not self._response_url_policy.permits(response.final_url)
                            )
                        ):
                            raise ProviderResponseError(
                                "Provider response final destination was not authorized."
                            )
                        try:
                            payload = decode(response)
                        except ProviderResponseError:
                            if self._circuit_breaker is not None and _is_web_page(response):
                                self._circuit_breaker.record_refusal()
                            raise
                        if self._circuit_breaker is not None:
                            self._circuit_breaker.record_success()
                        if busy_retried:
                            with self._busy_lock:
                                self._busy_recovered_count += 1
                        if watch is not None:
                            watch.health.accepted(watch.provider, cache=watch.cache)
                        return payload
                    retryable = response.status in self._RETRYABLE_STATUSES
                    reason, code = (
                        self._error_reason(response)
                        if self._error_reason is not None
                        else (None, None)
                    )
                    if reason in {"credential_rejected", "request_rejected"}:
                        retryable = False
                    elif reason in {"rate_limited", "provider_error"} or _rate_limited(response):
                        retryable = True
                    if reason == "credential_rejected" and watch is not None:
                        watch.health.rejected(
                            watch.provider,
                            secret=watch.secret,
                            reason=f"key refused (HTTP {response.status})",
                            http_status=response.status,
                            code=code,
                            cache=watch.cache,
                        )
                    last_error = ProviderHttpError(
                        f"Provider returned HTTP {response.status}.",
                        status=response.status,
                        retryable=retryable,
                        failure_kind="http",
                        rate_limited=_rate_limited(response) or reason == "rate_limited",
                        provider_reason=reason,
                        provider_code=code,
                    )
                    # 0.9.10: the wait the service names holds for every job, also when this one
                    # has no attempt left. One that is longer than this job may wait ends it.
                    asked = _asked_wait(response) if retryable or last_error.rate_limited else None
                    if asked is not None:
                        self._rate_limiter.hold(asked)
                    # 0.9.10: a refusal counts like an outage, unless the key's own pause has it.
                    refused = response.status == 403 and (
                        watch is None or reason != "credential_rejected"
                    )
                    counts_toward_breaker = True
                    if response.status == 503 and self._slow_down_on_service_unavailable:
                        counts_toward_breaker = self._rate_limiter.record_service_unavailable()
                    # 0.8.x (unreleased): a busy answer (a mirror's cold Solr search answers 503
                    # after its time limit) is asked again with backoff before it counts toward
                    # the shared cooldown (``busy_retries``).
                    busy = (
                        response.status in _BUSY_STATUSES
                        and busy_retried < self._busy_retries
                        and (asked is None or asked <= _BUSY_MAXIMUM_DELAY)
                    )
                    if busy:
                        counts_toward_breaker = False
                    if self._circuit_breaker is not None:
                        if refused:
                            self._circuit_breaker.record_refusal()
                        elif counts_toward_breaker:
                            self._circuit_breaker.record_failure(last_error)
                        else:
                            # Releases a half-open probe without counting a failure.
                            self._circuit_breaker.record_neutral()
                    if busy:
                        busy_retried += 1
                        attempt -= 1
                        with self._busy_lock:
                            self._busy_retry_count += 1
                        with _queued_for_provider_slot(request.is_cancelled):
                            _interruptible_sleep(
                                self._clock,
                                self._busy_delay(busy_retried, response),
                                request.is_cancelled,
                            )
                        continue
                    if (
                        not retryable
                        or attempt == self._retry_policy.max_attempts
                        # A used-up quota that names no wait is asked again later, not now.
                        or (response.status == 403 and asked is None)
                        or (asked is not None and asked > self._retry_policy.maximum_delay_seconds)
                    ):
                        if (
                            self._circuit_breaker is not None
                            and asked is not None
                            and asked > _LONGEST_HELD_WAIT
                        ):
                            self._circuit_breaker.hold(asked)
                        raise last_error
                with _queued_for_provider_slot(request.is_cancelled):
                    _interruptible_sleep(
                        self._clock,
                        self._retry_delay(attempt, response),
                        request.is_cancelled,
                    )
            if last_error is not None:
                raise last_error
            raise RuntimeError("Provider request ended without a response.")
        except ProviderHttpError:
            raise
        except BaseException:
            if self._circuit_breaker is not None:
                self._circuit_breaker.record_neutral()
            raise

    def _busy_delay(self, retry: int, response: HttpResponse) -> float:
        """The wait before busy retry ``retry`` (1, 2 ...): ``Retry-After`` when the answer
        names one, else ``busy_retry_seconds`` doubling, at most :data:`_BUSY_MAXIMUM_DELAY`."""

        asked = _asked_wait(response)
        if asked is not None:
            return min(asked, _BUSY_MAXIMUM_DELAY)
        return float(min(self._busy_retry_seconds * (2 ** (retry - 1)), _BUSY_MAXIMUM_DELAY))

    def busy_statistics(self) -> dict[str, int]:
        """How many busy answers were asked again and how many requests then succeeded."""

        with self._busy_lock:
            return {
                "busy_retries": self._busy_retry_count,
                "busy_recovered": self._busy_recovered_count,
            }

    def _retry_delay(self, attempt: int, response: HttpResponse | None) -> float:
        asked = None if response is None else _asked_wait(response)
        if asked is not None:
            return min(asked, self._retry_policy.maximum_delay_seconds)
        return self._retry_policy.delay_for(attempt)


def _asked_wait(response: HttpResponse) -> float | None:
    """The seconds ``Retry-After`` names (a number or a date), at most a day; None without it."""

    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            until = parsedate_to_datetime(value)
        except ValueError:
            return None
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        seconds = max(0.0, (until - _utc_now()).total_seconds())
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, _LONGEST_ASKED_WAIT)


def _rate_limited(response: HttpResponse) -> bool:
    """Whether an error response says the rate limit was reached (0.7.72, part C).

    HTTP 429 always; HTTP 403 when it carries ``X-RateLimit-Remaining: 0`` (GitHub's primary
    limit) or ``Retry-After`` (GitHub's secondary limit). Headers only, never the body.
    """

    if response.status == 429:
        return True
    if response.status != 403:
        return False
    remaining = response.headers.get("x-ratelimit-remaining")
    return (remaining is not None and remaining.strip() == "0") or (
        "retry-after" in response.headers
    )


def _is_web_page(response: HttpResponse) -> bool:
    """Whether a web page came in place of data: a challenge, a block or a login page."""

    kind = response.headers.get("content-type", "").casefold()
    start = response.body[:512].lstrip()[:14].lower()
    return kind.startswith("text/html") or start.startswith((b"<html", b"<!doctype html"))


def keyed_provider_error_reason(
    response: HttpResponse,
) -> tuple[ProviderErrorReason | None, int | None]:
    """The meaning of a keyed provider's refusal from its status alone (0.8.x unreleased).

    HTTP 401, or 403 without rate-limit headers: the key was refused (Discogs answers 401 to a
    revoked token); HTTP 429: a quota. Anything else says nothing more than its status.
    """

    if response.status == 401 or (response.status == 403 and not _rate_limited(response)):
        return "credential_rejected", None
    if response.status == 429:
        return "rate_limited", None
    return None, None


def _request_coalescing_key(request: HttpRequest) -> str:
    """Digest exact request semantics without retaining or exposing credentials."""

    digest = sha256()
    digest.update(request.method.upper().encode("ascii", errors="strict"))
    digest.update(b"\0")
    digest.update(request.url.encode("utf-8"))
    for name, value in sorted(
        ((name.casefold(), value) for name, value in request.headers.items()),
        key=lambda item: item[0],
    ):
        digest.update(b"\0")
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(value.encode("utf-8"))
    digest.update(b"\0")
    digest.update(request.body or b"")
    return digest.hexdigest()


def _decode_json_object(body: bytes) -> dict[str, object]:
    payload = _decode_json(body)
    if not isinstance(payload, dict):
        raise ProviderResponseError("Provider JSON response must be an object.")
    return payload


def _decode_json_array(body: bytes) -> list[object]:
    payload = _decode_json(body)
    if not isinstance(payload, list):
        raise ProviderResponseError("Provider JSON response must be an array.")
    return payload


def _decode_json(body: bytes) -> object:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProviderResponseError("Provider returned invalid JSON.") from error


def _raise_if_cancelled(is_cancelled: Callable[[], bool] | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise ProviderHttpError(
            "Provider request was cancelled.",
            status=None,
            retryable=False,
            failure_kind="cancelled",
        )


def _interruptible_sleep(
    clock: Clock, seconds: float, is_cancelled: Callable[[], bool] | None
) -> None:
    if is_cancelled is None:
        clock.sleep(seconds)
        return
    deadline = clock.monotonic() + seconds
    while True:
        _raise_if_cancelled(is_cancelled)
        remaining = deadline - clock.monotonic()
        if remaining <= 0:
            return
        clock.sleep(min(remaining, 0.05))


def _check_download_headers(response: HTTPResponse, status: int) -> None:
    unique = ("Content-Range", "Content-Length", "Content-Encoding", "Content-Type", "ETag")
    if any(len(response.headers.get_all(name, [])) > 1 for name in unique):
        raise ProviderResponseError(f"Provider download returned ambiguous HTTP {status} headers.")


def _write_download(
    stream: ReadableStream,
    maximum_bytes: int,
    write_chunk: Callable[[bytes], object],
    is_cancelled: Callable[[], bool] | None,
) -> None:
    total = 0
    # HTTPResponse.read1 keeps each step to one buffered read, so a trickle
    # of bytes cannot postpone the overall deadline until the buffer fills.
    read = getattr(stream, "read1", stream.read)
    while True:
        _raise_if_cancelled(is_cancelled)
        chunk = read(min(65_536, maximum_bytes + 1 - total))
        _raise_if_cancelled(is_cancelled)
        if not chunk:
            return
        total += len(chunk)
        if total > maximum_bytes:
            raise ProviderResponseSizeError("Provider download exceeded the configured size limit.")
        write_chunk(chunk)


def _read_bounded(
    stream: ReadableStream,
    maximum_bytes: int,
    is_cancelled: Callable[[], bool] | None,
) -> bytes:
    if is_cancelled is None:
        return stream.read(maximum_bytes + 1)

    def read_chunks() -> bytes:
        chunks: list[bytes] = []
        total = 0
        while total <= maximum_bytes:
            _raise_if_cancelled(is_cancelled)
            chunk = stream.read(min(65_536, maximum_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks)

    return _call_cancellable(read_chunks, is_cancelled)


def _call_cancellable[T](
    call: Callable[[], T],
    is_cancelled: Callable[[], bool],
    *,
    discard: Callable[[T], None] | None = None,
) -> T:
    """Own one bounded blocking call through completion, including cancellation cleanup."""

    completed = Event()
    values: list[T] = []
    errors: list[BaseException] = []

    def invoke() -> None:
        try:
            values.append(call())
        except BaseException as exc:
            errors.append(exc)
        finally:
            completed.set()

    Thread(target=invoke, daemon=False, name="mp3-cleaner-provider-io").start()
    cancellation_requested = False
    while not completed.wait(timeout=0.05):
        if is_cancelled():
            cancellation_requested = True
    if cancellation_requested or is_cancelled():
        if values and discard is not None:
            discard(values.pop())
        if errors and isinstance(errors[0], HTTPError):
            errors[0].close()
        _raise_if_cancelled(is_cancelled)
    if errors:
        raise errors[0]
    return values[0]


def _validate_provider_url(
    url: str, *, mirror: LocalMirrorOrigin | None = None, maximum_length: int | None = None
) -> None:
    limit = _MAXIMUM_PROVIDER_URL_LENGTH
    if maximum_length is not None and mirror is not None and mirror.matches(url):
        limit = maximum_length  # bus 0124: asked for, and only to the configured server
    if len(url) > limit:
        raise ValueError("Provider URL exceeded the safe length limit.")
    if mirror is not None and mirror.matches(url):
        return
    parsed = urlsplit(url)
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        raise ValueError("Provider requests require an absolute HTTPS URL.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Provider requests require a valid HTTPS port.") from exc
    if parsed.username is not None or parsed.password is not None or port not in {None, 443}:
        raise ValueError("Provider requests forbid credentials and non-standard ports.")


def _resolve_addresses(host: str) -> tuple[str, ...]:
    addresses = {
        str(sockaddr[0])
        for _family, _socket_type, _protocol, _canonical_name, sockaddr in socket.getaddrinfo(
            host, 443, type=socket.SOCK_STREAM
        )
    }
    return tuple(sorted(addresses))


def _validate_policy_host(host: str) -> None:
    normalized = host.casefold()
    if (
        not normalized
        or normalized != host
        or ":" in normalized
        or "/" in normalized
        or normalized.startswith(".")
        or normalized.endswith(".")
    ):
        raise ValueError("Redirect policy hosts must be normalized DNS names.")
