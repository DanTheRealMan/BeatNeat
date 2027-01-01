"""Whether a provider that needs no account still answers at all.

A short outage is the circuit breaker's work (``http.ProviderCircuitBreaker``): the search says
it is incomplete and the provider is asked again after some minutes. A service that has stopped
is something else. It would leave every cover search incomplete, and every song that no other
catalog knows queued for another try, for good.

So each client that has a :class:`ProviderPresence` keeps one small record in the provider cache
(``provider-presence``: the first refusal since the last answer, how many there were and the last
try; never a query or an answer):

* **Refused**: any HTTP status but success, no connection, a timeout, an answer that can't be
  read, or an error document that isn't about the query itself. A cancelled request and one that
  the circuit breaker held back were never sent, so they count for nothing.
* **Away**: at least 20 consecutive refusals with attempts on three of the last seven UTC days.
  The provider is then asked once in :data:`ASK_EVERY` at most. Every other request fails at once
  with :class:`ProviderAwayError`, which callers don't count as a source they missed.
* **Back**: the first answer ends it, and everything is as before.

The record is read for each request, so all processes on one database agree. A record that can't
be read or written never fails a request.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy.exc import SQLAlchemyError

from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

CACHE_PROVIDER: Final = "provider-presence"
_CACHE_KEY_PREFIX: Final = "refused-v1:"
WINDOW_DAYS: Final = 7
REFUSAL_DAYS: Final = 3
AWAY_TRIES: Final = 20
ASK_EVERY: Final = timedelta(days=1)
# These failures happen before anything is sent.
_NOT_SENT: Final = frozenset({"cancelled", "circuit_breaker", "not_sent"})
# Deezer answers HTTP 200 with {"error": {"code": ...}}. These codes are about the query: too
# many items, a wrong or missing parameter, a query it can't read, nothing found. Any other
# (4: over quota, 200: not permitted, 700: busy) refuses the request.
_DEEZER_QUERY_ERRORS: Final = frozenset({100, 500, 501, 600, 800})

type Payload = dict[str, object]


class ProviderAwayError(ProviderHttpError):
    """The provider has refused everything for days, so this request wasn't sent (or was the one
    try of the day, refused again)."""

    def __init__(self, provider: str, silence: ProviderSilence) -> None:
        self.provider = provider
        self.silence = silence
        super().__init__(
            f"{provider} hasn't answered since {silence.since.date().isoformat()}. BeatNeat asks "
            "it once a day until it answers again.",
            status=None,
            retryable=False,
            failure_kind="policy",
        )


@dataclass(frozen=True, slots=True)
class ProviderSilence:
    """A provider's refusals since its last answer."""

    since: datetime
    tries: int
    last_try: datetime
    days: tuple[int, ...]

    def recent_days(self, now: datetime) -> tuple[int, ...]:
        today = now.toordinal()
        return tuple(day for day in self.days if 0 <= today - day < WINDOW_DAYS)

    def away(self, now: datetime) -> bool:
        return (
            self.tries >= AWAY_TRIES
            and now >= self.last_try
            and len(self.recent_days(now)) >= REFUSAL_DAYS
        )

    def due(self, now: datetime) -> bool:
        """Whether the day's one try is free. A clock that was set back doesn't hold it."""

        return not timedelta(0) <= now - self.last_try < ASK_EVERY


def deezer_refuses(payload: Mapping[str, object]) -> bool:
    """Whether a Deezer answer is an error that says nothing about the query."""

    error = payload.get("error")
    if not error:
        return False
    code = error.get("code") if isinstance(error, Mapping) else None
    return code not in _DEEZER_QUERY_ERRORS


class ProviderPresence:
    """One provider's refusals, kept in the provider cache of one database."""

    def __init__(
        self,
        provider: str,
        *,
        cache: ProviderCache,
        other_service_reached: Callable[[], bool],
        refuses: Callable[[Mapping[str, object]], bool] = lambda _payload: False,
    ) -> None:
        self.provider = " ".join(provider.split())
        self._key = _CACHE_KEY_PREFIX + self.provider.casefold()
        self._cache = cache
        self._refuses = refuses
        self._other_service_reached = other_service_reached
        self._lock = threading.Lock()
        # The last try of this process: a window that may only read can't record its own.
        self._last_try: datetime | None = None
        self._answered_at: datetime | None = None

    # ---- the record -----------------------------------------------------------------------------

    def _read(self) -> ProviderSilence | None:
        try:
            record = self._cache.get(provider=CACHE_PROVIDER, key=self._key)
        except (SQLAlchemyError, OSError, ValueError):
            return None
        if record is None or record.payload.get("state") != "refused":
            return None
        since = _moment(record.payload.get("since"))
        last_try = _moment(record.payload.get("last_try"))
        tries = record.payload.get("tries")
        if since is None or last_try is None or type(tries) is not int:
            return None
        # A read-only window may see the old record again after a successful probe.
        if self._answered_at is not None and since < self._answered_at:
            return None
        # Old records only counted attempts. Never infer visits from elapsed time.
        days = record.payload.get("days")
        if (
            not isinstance(days, list)
            or not 1 <= len(days) <= WINDOW_DAYS
            or any(
                type(d) is not int or not since.toordinal() <= d <= last_try.toordinal()
                for d in days
            )
            or days != sorted(set(days))
            or tries < len(days)
        ):
            return None
        if self._last_try is not None and self._last_try > last_try:
            last_try = self._last_try
        return ProviderSilence(since, tries, last_try, tuple(days))

    def _write(self, silence: ProviderSilence | None, now: datetime) -> None:
        document: dict[str, Any] = {"state": "answered"}
        if silence is not None:
            document = {
                "state": "refused",
                "since": silence.since.isoformat(),
                "tries": silence.tries,
                "last_try": silence.last_try.isoformat(),
                "days": list(silence.days),
            }
        try:
            self._cache.upsert(
                provider=CACHE_PROVIDER, key=self._key, payload=document, retrieved_at=now
            )
        except (SQLAlchemyError, OSError, ValueError):
            return

    # ---- reading --------------------------------------------------------------------------------

    def silence(self, *, now: datetime | None = None) -> ProviderSilence | None:
        """Since when the provider is away, or None while it counts as reachable."""

        found = self._read()
        return found if found is not None and found.away(_utc(now)) else None

    # ---- asking ---------------------------------------------------------------------------------

    def ask(self, send: Callable[[], Payload], *, now: Callable[[], datetime]) -> Payload:
        """Send one request, unless the provider is away and was already tried today."""

        before = self._claim(_utc(now()))
        try:
            payload = send()
        except (ProviderHttpError, ProviderResponseError) as error:
            if isinstance(error, ProviderHttpError) and (
                error.failure_kind in _NOT_SENT
                or (error.failure_kind == "network" and not self._other_service_reached())
            ):
                self._give_back(before, _utc(now()))
                if before is not None and error.failure_kind == "circuit_breaker":
                    raise ProviderAwayError(self.provider, before) from error
                raise
            silence = self._refused(_utc(now()))
            if silence is not None:
                raise ProviderAwayError(self.provider, silence) from error
            raise
        except BaseException:
            self._give_back(before, _utc(now()))
            raise
        if self._refuses(payload):
            silence = self._refused(_utc(now()))
            if silence is not None:
                raise ProviderAwayError(self.provider, silence)
            return payload
        self._answered(_utc(now()))
        return payload

    def _claim(self, now: datetime) -> ProviderSilence | None:
        """Take the day's try. None: not away. Else the record as it was before."""

        with self._lock:
            silence = self._read()
            if silence is None or not silence.away(now):
                return None
            if not silence.due(now):
                raise ProviderAwayError(self.provider, silence)
            self._last_try = now
            self._write(replace(silence, last_try=now), now)
            return silence

    def _give_back(self, before: ProviderSilence | None, now: datetime) -> None:
        if before is None:
            return
        with self._lock:
            self._last_try = None
            self._write(before, now)

    def _refused(self, now: datetime) -> ProviderSilence | None:
        """Count one refusal; the silence, once the provider is away."""

        with self._lock:
            known = self._read()
            days = known.recent_days(now) if known and now >= known.last_try else ()
            silence = ProviderSilence(
                known.since if known and days else now,
                known.tries + 1 if known and days else 1,
                now,
                tuple(sorted({*days, now.toordinal()})),
            )
            self._last_try = now
            self._write(silence, now)
            return silence if silence.away(now) else None

    def _answered(self, now: datetime) -> None:
        with self._lock:
            self._last_try = None
            if self._read() is not None:
                self._write(None, now)
            self._answered_at = now


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return _utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
