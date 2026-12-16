"""A MusicBrainz mirror's client with musicbrainz.org behind it (0.7.99).

Example: a local mirror's WSL distro hung (port 5000 refused while wslrelay listened), and
every MusicBrainz lookup failed with "Provider transport failed" or "MusicBrainz mirror is in a
shared temporary cooldown"; nothing said why (the agent-match identity check weighed every
candidate "neutral", Deep Research deferred its tracks). With
``musicbrainz_mirror_url`` set, :class:`MirrorFallbackClient` stands where the mirror's
``JsonHttpClient`` stood, with the same interface (``request_json``, ``request_json_array``,
``requests_per_second``), and decides what a request does when the mirror does not answer
(``musicbrainz_mirror_fallback``):

* ``public_rate_limited`` (default): the same request goes to musicbrainz.org (the same path and
  query under ``https://musicbrainz.org/ws/2``, the project's User-Agent) through the public
  service's own client: its shared one-request-per-second limiter, breaker and coalescer, so the
  fallback never exceeds MusicBrainz's published rate whatever the mirror's rate was;
* ``wait``: the request waits for the mirror's shared cooldown to end (in short steps that
  honour cancellation) and asks the mirror again, for at most ``musicbrainz_mirror_wait_seconds``
  in all, then fails as before;
* ``fail``: the request fails at once (0.7.98).

"Does not answer" means a transport failure (refused, reset, timed out, unresolvable), the
mirror's breaker cooldown, or HTTP 500/502/503/504 (Solr answers 503 for minutes after a restart).
Any other answer (a 404 for an unknown id, a 400) is the mirror's answer and is returned as it
is. Every outcome is told to an observer (``application/musicbrainz_mirror_health``), which
``system.status`` reports. No response body, query or credential is kept.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Final, Protocol, TypeVar

from beatneat.providers.http import HttpRequest, JsonHttpClient, ProviderHttpError

PUBLIC_WEB_SERVICE: Final = "https://musicbrainz.org/ws/2"
FALLBACK_MODES: Final = ("public_rate_limited", "wait", "fail")
# HTTP statuses that mean the mirror is up but not serving (Solr starting, the proxy's backend
# down); a 500 too: a mirror's web server returns it while its database is unreachable.
_UNAVAILABLE_STATUSES: Final = frozenset({500, 502, 503, 504})
_WAIT_STEP_SECONDS: Final = 1.0
_T = TypeVar("_T")


class MirrorObserver(Protocol):
    """Hears every mirror request's outcome (``application/musicbrainz_mirror_health``)."""

    def mirror_answered(self) -> None: ...

    def mirror_unavailable(self, cause: str, message: str) -> None: ...

    def public_fallback(self, succeeded: bool, message: str | None = None) -> None: ...

    def mirror_waited(self, seconds: float) -> None: ...


def mirror_unavailable(error: BaseException) -> str | None:
    """Why a mirror request failed because the mirror does not answer (``network``,
    ``circuit_breaker``, ``http_503`` ...), else None (the mirror answered)."""

    if not isinstance(error, ProviderHttpError):
        return None
    if error.failure_kind in {"network", "circuit_breaker"}:
        return str(error.failure_kind)
    if error.failure_kind == "http" and error.status in _UNAVAILABLE_STATUSES:
        return f"http_{error.status}"
    return None


@dataclass(frozen=True, slots=True)
class MirrorFallbackPolicy:
    """What a request does when the mirror does not answer (see the module)."""

    mode: str = "public_rate_limited"
    wait_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.mode not in FALLBACK_MODES:
            raise ValueError("Choose a listed option for MusicBrainz mirror: when it is down.")
        if not 0 <= self.wait_seconds <= 3_600:
            raise ValueError("MusicBrainz mirror: longest wait must be 0 to 3,600 seconds.")


class MirrorFallbackClient(JsonHttpClient):
    """The mirror's JSON client, with the public service or a bounded wait behind it.

    A ``JsonHttpClient`` to the gateways that take one; every public member is its own (the
    requests go through the wrapped clients), so ``JsonHttpClient.__init__`` is not called."""

    def __init__(  # the wrapped clients hold the transport, limiter, breaker and coalescer
        self,
        *,
        mirror: JsonHttpClient,
        mirror_base: str,
        public: Callable[[], JsonHttpClient] | None,
        policy: MirrorFallbackPolicy,
        observer: MirrorObserver | None = None,
        cooldown_remaining: Callable[[], float] | None = None,
        user_agent: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        base = mirror_base.rstrip("/")
        if not base.endswith("/ws/2"):
            raise ValueError("A MusicBrainz web service base ends with /ws/2.")
        self._mirror_client = mirror
        self._mirror_base = base
        self._public_factory = public
        self._public: JsonHttpClient | None = None
        self._policy = policy
        self._observer = observer
        self._cooldown_remaining = cooldown_remaining
        self._user_agent = user_agent
        self._sleep = sleep
        self._monotonic = monotonic

    @property
    def requests_per_second(self) -> float:
        """The mirror's rate (the gateways' rate check applies to musicbrainz.org only)."""

        return self._mirror_client.requests_per_second

    @property
    def policy(self) -> MirrorFallbackPolicy:
        return self._policy

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        return self._call(request, lambda client, sent: client.request_json(sent))

    def request_json_array(self, request: HttpRequest) -> list[object]:
        return self._call(request, lambda client, sent: client.request_json_array(sent))

    def public_request(self, request: HttpRequest) -> HttpRequest | None:
        """The same request to musicbrainz.org (None: not a request under the mirror's base)."""

        if not request.url.startswith(self._mirror_base + "/") and not request.url.startswith(
            self._mirror_base + "?"
        ):
            return None
        headers = dict(request.headers)
        if self._user_agent and not any(key.casefold() == "user-agent" for key in headers):
            headers["User-Agent"] = self._user_agent
        return replace(
            request, url=PUBLIC_WEB_SERVICE + request.url[len(self._mirror_base) :], headers=headers
        )

    def _call(self, request: HttpRequest, send: Callable[[JsonHttpClient, HttpRequest], _T]) -> _T:
        started = self._monotonic()
        while True:
            try:
                result = send(self._mirror_client, request)
            except ProviderHttpError as error:
                cause = mirror_unavailable(error)
                if cause is None:
                    self._tell("mirror_answered")
                    raise
                self._tell("mirror_unavailable", cause, str(error))
                mode = self._policy.mode
                if mode == "wait":
                    if self._wait(request, started):
                        continue
                    raise
                if mode == "public_rate_limited":
                    return self._fallback(request, send, error)
                raise
            self._tell("mirror_answered")
            return result

    def _wait(self, request: HttpRequest, started: float) -> bool:
        """Wait for the mirror's cooldown (bounded); False when the budget is spent."""

        budget = self._policy.wait_seconds - (self._monotonic() - started)
        if budget <= 0:
            return False
        remaining = self._cooldown_remaining() if self._cooldown_remaining is not None else 0.0
        target = min(budget, max(remaining, _WAIT_STEP_SECONDS))
        waited = 0.0
        while waited < target:
            if request.is_cancelled is not None and request.is_cancelled():
                return False
            step = min(_WAIT_STEP_SECONDS, target - waited)
            self._sleep(step)
            waited += step
        self._tell("mirror_waited", waited)
        return True

    def _fallback(
        self,
        request: HttpRequest,
        send: Callable[[JsonHttpClient, HttpRequest], _T],
        error: ProviderHttpError,
    ) -> _T:
        public_request = self.public_request(request)
        if public_request is None or self._public_factory is None:
            raise error
        if self._public is None:
            self._public = self._public_factory()
        try:
            result = send(self._public, public_request)
        except ProviderHttpError as public_error:
            self._tell("public_fallback", False, str(public_error))
            raise
        self._tell("public_fallback", True)
        return result

    def _tell(self, event: str, *arguments: object) -> None:
        observer = self._observer
        if observer is None:
            return
        try:
            getattr(observer, event)(*arguments)
        except Exception:  # health is advisory: it never fails a lookup
            return


__all__ = [
    "FALLBACK_MODES",
    "PUBLIC_WEB_SERVICE",
    "MirrorFallbackClient",
    "MirrorFallbackPolicy",
    "MirrorObserver",
    "mirror_unavailable",
]
