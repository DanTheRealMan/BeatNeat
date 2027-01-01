"""0.9.10: a provider that has refused everything for days is asked once a day, no more."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy.exc import OperationalError
from tests.unit.providers.test_deezer_artwork import FakeCache

from beatneat.providers.http import (
    CircuitBreakerPolicy,
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderDeadlineError,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
    RetryPolicy,
)
from beatneat.providers.original_album import CombinedOriginalAlbumGateway
from beatneat.providers.presence import (
    ASK_EVERY,
    AWAY_TRIES,
    ProviderAwayError,
    ProviderPresence,
    deezer_refuses,
)

START = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
THREE_DAYS = timedelta(days=2)
FOUND = {"data": [], "total": 0}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def _error(code: int) -> dict[str, object]:
    return {"error": {"type": "Exception", "message": "refused", "code": code}}


def _network() -> ProviderHttpError:
    return ProviderHttpError(
        "Provider transport failed.", status=None, retryable=True, failure_kind="network"
    )


REFUSALS: dict[str, tuple[int, object] | Callable[[], Exception]] = {
    "http_403": (403, {}),
    "http_404": (404, {}),
    "http_410": (410, {}),
    "http_429": (429, {}),
    "http_503": (503, {}),
    "error_4": (200, _error(4)),
    "error_200": (200, _error(200)),
    "error_without_a_code": (200, {"error": "closed"}),
    "no_connection": _network,
    "timeout": lambda: ProviderDeadlineError("Provider request timed out."),
    "a_web_page": (200, "<html>gone</html>"),
}


class Deezer:
    """A transport that answers as told and counts what it was asked."""

    def __init__(self, answer: object = (200, FOUND)) -> None:
        self.answer = answer
        self.asked = 0

    def send(self, request: HttpRequest) -> HttpResponse:
        self.asked += 1
        if callable(self.answer):
            raise self.answer()
        status, body = self.answer  # type: ignore[misc]
        data = body if isinstance(body, str) else json.dumps(body)
        return HttpResponse(status=status, headers={}, body=data.encode(), final_url=request.url)


class Service:
    """One client of one process, as the application builds it."""

    def __init__(
        self,
        answer: object = (200, FOUND),
        *,
        cache: FakeCache | None = None,
        breaker: ProviderCircuitBreaker | None = None,
    ) -> None:
        self.clock = Clock()
        self.deezer = Deezer(answer)
        self.cache = cache or FakeCache()
        self.presence = ProviderPresence(
            "Deezer", cache=self.cache, refuses=deezer_refuses, other_service_reached=lambda: True
        )
        self.client = JsonHttpClient(
            transport=self.deezer,
            rate_limiter=RateLimiter(requests_per_second=100_000),
            retry_policy=RetryPolicy(max_attempts=1),
            circuit_breaker=breaker,
            ask_through=partial(self.presence.ask, now=self.clock),
        )

    def ask(self, is_cancelled: Callable[[], bool] | None = None) -> dict[str, object]:
        return self.client.request_json(
            HttpRequest(
                method="GET",
                url="https://api.deezer.com/search?q=Harbor",
                headers={},
                body=None,
                timeout=1,
                is_cancelled=is_cancelled,
            )
        )

    def refuse(self, times: int = AWAY_TRIES, over: timedelta = THREE_DAYS) -> list[Exception]:
        """Ask ``times`` times, evenly over ``over``."""

        errors: list[Exception] = []
        first = self.clock.now
        for number in range(times):
            self.clock.now = first + over * number / max(times - 1, 1)
            try:
                self.ask()
            except (ProviderHttpError, ProviderResponseError) as error:
                errors.append(error)
        return errors


def _away(kind: str = "http_410") -> Service:
    service = Service(REFUSALS[kind])
    service.refuse()
    assert service.presence.silence(now=service.clock()) is not None
    return service


@pytest.mark.parametrize("kind", REFUSALS)
def test_three_days_of_refusals_leave_one_try_a_day(kind: str) -> None:
    service = Service(REFUSALS[kind])
    errors = service.refuse()

    # Until the twentieth refusal each try is made and fails as it always did.
    assert service.deezer.asked == AWAY_TRIES
    assert not any(isinstance(error, ProviderAwayError) for error in errors[:-1])
    assert isinstance(errors[-1], ProviderAwayError) and errors[-1].retryable is False
    silence = service.presence.silence(now=service.clock())
    assert silence is not None and silence.since == START and silence.tries == AWAY_TRIES

    for _ in range(50):
        with pytest.raises(ProviderAwayError, match="hasn't answered since 2027-01-04"):
            service.ask()
    assert service.deezer.asked == AWAY_TRIES

    for day in range(1, 4):
        service.clock.now = START + THREE_DAYS + ASK_EVERY * day
        for _ in range(5):
            with pytest.raises(ProviderAwayError):
                service.ask()
        assert service.deezer.asked == AWAY_TRIES + day


@pytest.mark.parametrize("kind", ["http_404", "error_4", "no_connection"])
@pytest.mark.parametrize(
    ("times", "over"),
    [(AWAY_TRIES - 1, timedelta(days=30)), (500, timedelta(days=1))],
)
def test_a_shorter_outage_or_fewer_tries_change_nothing(
    kind: str, times: int, over: timedelta
) -> None:
    service = Service(REFUSALS[kind])
    errors = service.refuse(times, over)
    assert service.deezer.asked == times
    assert not any(isinstance(error, ProviderAwayError) for error in errors)
    assert service.presence.silence(now=service.clock()) is None


def test_only_recent_days_with_real_refusals_count() -> None:
    service = Service(REFUSALS["http_410"])
    service.refuse(1)
    service.clock.now += timedelta(days=8)
    service.refuse(20, timedelta(minutes=10))
    assert service.presence.silence(now=service.clock()) is None
    service.clock.now += timedelta(days=1)
    service.refuse(1)
    assert service.presence.silence(now=service.clock()) is None
    service.clock.now += timedelta(days=1)
    service.refuse(1)
    silence = service.presence.silence(now=service.clock())
    assert silence is not None and silence.since == START + timedelta(days=8)
    service.clock.now += timedelta(days=5)
    assert service.presence.silence(now=service.clock()) is None


def test_twenty_refusals_on_three_days_suffice() -> None:
    service = Service(REFUSALS["http_410"])
    service.refuse(19, timedelta(days=2))
    assert service.presence.silence(now=service.clock()) is None
    service.refuse(1)
    assert service.presence.silence(now=service.clock()) is not None


def test_the_first_answer_ends_it_and_the_count_starts_again() -> None:
    service = _away()
    service.deezer.answer = (200, FOUND)
    with pytest.raises(ProviderAwayError):
        service.ask()  # today's try was used
    service.clock.now += ASK_EVERY
    assert service.ask() == FOUND
    assert service.ask() == FOUND
    assert service.presence.silence(now=service.clock()) is None

    service.deezer.answer = REFUSALS["http_410"]
    with pytest.raises(ProviderHttpError) as refused:
        service.ask()
    assert not isinstance(refused.value, ProviderAwayError) and refused.value.status == 410


@pytest.mark.parametrize("code", [100, 500, 501, 600, 800])
def test_an_error_about_the_search_itself_is_an_answer(code: int) -> None:
    service = Service((200, _error(code)))
    service.refuse()
    assert service.deezer.asked == AWAY_TRIES
    assert service.presence.silence(now=service.clock()) is None
    # It also ends a silence: Deezer is there.
    away = _away()
    away.clock.now += ASK_EVERY
    away.deezer.answer = (200, _error(code))
    assert away.ask() == _error(code)
    assert away.presence.silence(now=away.clock()) is None


def test_a_request_that_was_never_sent_counts_for_nothing() -> None:
    breaker = ProviderCircuitBreaker("Deezer", policy=CircuitBreakerPolicy(1, 3600, 3600))
    service = Service(REFUSALS["no_connection"], breaker=breaker)
    service.refuse()
    record = service.presence._read()
    assert service.deezer.asked == 1 and record is not None and record.tries == 1

    with pytest.raises(ProviderHttpError) as cancelled:
        service.ask(is_cancelled=lambda: True)
    assert cancelled.value.failure_kind == "cancelled"
    assert service.presence._read() == record


def test_the_day_keeps_its_try_when_the_request_was_not_sent() -> None:
    service = _away()
    service.clock.now += ASK_EVERY
    with pytest.raises(ProviderHttpError) as cancelled:
        service.ask(is_cancelled=lambda: True)
    assert cancelled.value.failure_kind == "cancelled"
    service.deezer.answer = (200, FOUND)
    assert service.ask() == FOUND


def test_two_processes_share_one_try_a_day() -> None:
    first = _away()
    second = Service(REFUSALS["http_410"], cache=first.cache)
    first.clock.now += ASK_EVERY
    second.clock.now = first.clock.now
    for service in (first, second, first, second):
        with pytest.raises(ProviderAwayError):
            service.ask()
    assert (first.deezer.asked, second.deezer.asked) == (AWAY_TRIES + 1, 0)


def test_searches_at_the_same_time_share_one_try_a_day() -> None:
    service = _away()
    service.clock.now += ASK_EVERY
    start = threading.Barrier(12)
    errors: list[BaseException] = []

    def search() -> None:
        start.wait()
        try:
            service.ask()
        except ProviderHttpError as error:
            errors.append(error)

    threads = [threading.Thread(target=search) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert service.deezer.asked == AWAY_TRIES + 1
    assert len(errors) == 12 and all(isinstance(error, ProviderAwayError) for error in errors)


class LockedCache(FakeCache):
    """A database this process may read but not write."""

    def upsert(self, **_values: object) -> object:  # type: ignore[override]
        raise OperationalError("INSERT", {}, Exception("attempt to write a readonly database"))


def test_a_window_that_may_only_read_also_asks_once_a_day() -> None:
    cache = LockedCache()
    cache.records = _away().cache.records
    service = Service(REFUSALS["http_410"], cache=cache)
    service.clock.now = START + THREE_DAYS + ASK_EVERY
    for _ in range(5):
        with pytest.raises(ProviderAwayError):
            service.ask()
    assert service.deezer.asked == 1


def test_an_answer_ends_the_silence_even_in_a_read_only_window() -> None:
    cache = LockedCache()
    cache.records = _away().cache.records
    service = Service((200, FOUND), cache=cache)
    service.clock.now = START + THREE_DAYS + ASK_EVERY
    assert service.ask() == FOUND
    assert service.presence.silence(now=service.clock()) is None
    assert service.ask() == FOUND


def test_a_damaged_record_or_a_clock_set_back_never_blocks_deezer() -> None:
    service = _away()
    ((key, record),) = service.cache.records.items()
    service.cache.records[key] = type(record)(
        provider=record.provider,
        key=record.key,
        payload={"state": "refused", "since": "soon", "tries": "many"},
        retrieved_at=record.retrieved_at,
        expires_at=None,
    )
    service.deezer.answer = (200, FOUND)
    assert service.ask() == FOUND

    ahead = Service(REFUSALS["http_410"])
    ahead.clock.now = START + timedelta(days=400)  # the clock ran ahead
    ahead.refuse()
    ahead.clock.now = START
    ahead.deezer.answer = (200, FOUND)
    assert ahead.ask() == FOUND


def test_a_catalog_that_is_away_is_not_a_missing_catalog() -> None:
    class Catalog:
        def __init__(self, error: Exception | None = None) -> None:
            self.error = error

        def search_original_albums(self, **_query: object) -> tuple[()]:
            if self.error is not None:
                raise self.error
            return ()

    away = _away()
    with pytest.raises(ProviderAwayError) as error:
        away.ask()
    query = {"title": "Harbor", "artist": "Marla Voss"}
    combined = CombinedOriginalAlbumGateway(Catalog(), Catalog(error.value))  # type: ignore[arg-type]
    assert combined.search_original_albums(**query) == ()  # type: ignore[arg-type]
    broken = CombinedOriginalAlbumGateway(Catalog(_network()), Catalog(error.value))  # type: ignore[arg-type]
    with pytest.raises(ProviderHttpError, match="transport failed"):
        broken.search_original_albums(**query)  # type: ignore[arg-type]
