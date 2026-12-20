"""The private Last.fm lookup uses only fake credentials and transports in tests."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.providers.http import HttpRequest, HttpResponse, JsonHttpClient, RateLimiter
from beatneat.providers.lastfm_top_tags import (
    LastFmApiTransport,
    LastFmTag,
    LastFmTopTagsCache,
    LastFmTopTagsGateway,
)

_BODY = (
    b'{"toptags":{"@attr":{"artist":"Synthetic & Artist","album":"Synthetic/Album"},'
    b'"tag":[{"name":"jazz","count":100}]}}'
)


class FakeClock:
    def __init__(self) -> None:
        self.elapsed = 0.0

    def monotonic(self) -> float:
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds

    def now(self) -> datetime:
        return datetime(2026, 1, 2, tzinfo=UTC) + timedelta(seconds=self.elapsed)


class FakeCredentials:
    def __init__(self) -> None:
        self.value: str | None = "synthetic-test-value"

    def resolve(self, reference: str) -> str | None:
        assert reference == "synthetic-reference"
        return self.value


class FakeTransport:
    def __init__(self, headers: Mapping[str, str]) -> None:
        self.headers = dict(headers)
        self.calls: list[HttpRequest] = []
        self.status = 200
        self.body = _BODY
        self.response_url: str | None = None

    def send(self, request: HttpRequest) -> HttpResponse:
        self.calls.append(request)
        return HttpResponse(self.status, self.headers, self.body, self.response_url or request.url)


def _gateway(
    headers: Mapping[str, str],
) -> tuple[LastFmTopTagsGateway, FakeTransport, FakeClock, FakeCredentials]:
    clock = FakeClock()
    fake = FakeTransport(headers)
    credentials = FakeCredentials()
    client = JsonHttpClient(
        transport=LastFmApiTransport(fake, now=clock.now),
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
    )
    return (
        LastFmTopTagsGateway(
            http_client=client,
            credentials=credentials,
            credential_reference="synthetic-reference",
            cache=LastFmTopTagsCache(),
            now=clock.now,
        ),
        fake,
        clock,
        credentials,
    )


def _lookup(gateway: LastFmTopTagsGateway):
    return gateway.lookup(artist="Synthetic & Artist", album="Synthetic/Album")


def test_fresh_cached_tags_are_bound_to_the_credential_and_http_expiry() -> None:
    gateway, fake, clock, credentials = _gateway(
        {"Cache-Control": "private, max-age=20", "Age": "15"}
    )
    assert _lookup(gateway).tags == (LastFmTag("jazz", 100),)
    assert _lookup(gateway).tags
    request = fake.calls[0]
    assert len(fake.calls) == 1
    target = urlsplit(request.url)
    assert (target.scheme, target.netloc, target.path) == (
        "https",
        "ws.audioscrobbler.com",
        "/2.0/",
    )
    assert parse_qs(target.query) == {
        "method": ["album.gettoptags"],
        "artist": ["Synthetic & Artist"],
        "album": ["Synthetic/Album"],
        "api_key": ["synthetic-test-value"],
        "format": ["json"],
        "autocorrect": ["0"],
    }
    assert request.deadline_seconds and request.maximum_response_bytes
    clock.sleep(5)
    assert _lookup(gateway).tags
    credentials.value = "synthetic-test-value-rotated"
    assert _lookup(gateway).tags
    assert len(fake.calls) == 3
    credentials.value = None
    with pytest.raises(ValueError, match=r"Last\.fm API key"):
        _lookup(gateway)
    assert len(fake.calls) == 3


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"cache-control": "max-age=300, no-store"},
        {"cache-control": 'max-age=300, no-cache="Set-Cookie"'},
        {"cache-control": "max-age=300", "vary": "*"},
        {"cache-control": "max-age=300, max-age=1"},
        {"cache-control": 'max-age="300'},
        {"cache-control": 'extension="start, max-age=300, end"'},
        {"cache-control": "max-age=10", "age": "50"},
        {"cache-control": "max-age=300", "date": "Thu, 01 Jan 2026 23:50:00 GMT"},
    ],
)
def test_no_explicit_reusable_freshness_means_no_cached_tags(headers: Mapping[str, str]) -> None:
    gateway, fake, _, _ = _gateway(headers)
    assert _lookup(gateway).tags
    assert _lookup(gateway).tags
    assert len(fake.calls) == 2


@pytest.mark.parametrize(
    "status, body", [(200, b'{"error":29}'), (200, b'{"error":"29"}'), (429, b"")]
)
def test_rate_limits_pause_other_lookups_until_retry_after(status: int, body: bytes) -> None:
    gateway, fake, clock, _ = _gateway({"Retry-After": "10"})
    fake.status, fake.body = status, body
    with pytest.raises(ValueError, match="rate limit"):
        _lookup(gateway)
    with pytest.raises(ValueError, match="rate limit"):
        gateway.lookup(artist="Other Synthetic Artist")
    assert len(fake.calls) == 1
    clock.sleep(10)
    fake.status, fake.body = 200, _BODY
    assert _lookup(gateway).tags
    assert len(fake.calls) == 2


def test_altered_response_destination_never_provides_evidence() -> None:
    gateway, fake, _, _ = _gateway({})
    fake.response_url = "https://elsewhere.example/"
    with pytest.raises(ValueError, match=r"Last\.fm could not return"):
        _lookup(gateway)
