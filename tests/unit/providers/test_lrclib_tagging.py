"""LRCLIB tagging uses bounded synthetic responses and never opens a network connection."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.providers.http import HttpRequest, HttpResponse, JsonHttpClient, RateLimiter
from beatneat.providers.lrclib import LrclibGateway

SIGNATURE = {
    "title": "Snow & Lanterns",
    "artist": "The Test Ensemble",
    "album": "Winter Sessions",
    "duration_seconds": 126.25,
}
LYRICS = "Lanterns flicker in the snow\nTheir quiet shadows come and go"
TIMED = "[00:05.12]Lanterns flicker in the snow\n[00:08.42]Their quiet shadows come and go"


class StubTransport:
    def __init__(self, **changes: object) -> None:
        self.response = {
            "id": 42,
            "trackName": "Snow & Lanterns",
            "artistName": "The Test Ensemble",
            "albumName": "Winter Sessions",
            "duration": 127,
            "instrumental": False,
            "plainLyrics": LYRICS,
            "syncedLyrics": TIMED,
            **changes,
        }
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(
            status=200, headers={}, body=json.dumps(self.response).encode(), final_url=request.url
        )

    def gateway(self) -> LrclibGateway:
        return LrclibGateway(
            http_client=JsonHttpClient(
                transport=self, rate_limiter=RateLimiter(requests_per_second=1.0)
            ),
            now=lambda: datetime(2026, 11, 23, tzinfo=UTC),
        )


def test_tagging_requests_only_the_exact_track_signature() -> None:
    transport = StubTransport()
    found = transport.gateway().lyrics_for_tags(**SIGNATURE)
    assert found is not None
    assert found.lyrics == LYRICS and found.synced_lyrics == TIMED
    assert found.source_url == "https://lrclib.net/tracks/42"
    (request,) = transport.requests
    url = urlsplit(request.url)
    assert (request.method, url.scheme, url.netloc, url.path, request.body) == (
        "GET",
        "https",
        "lrclib.net",
        "/api/get",
        None,
    )
    assert parse_qs(url.query) == {
        "track_name": ["Snow & Lanterns"],
        "artist_name": ["The Test Ensemble"],
        "album_name": ["Winter Sessions"],
        "duration": ["126"],
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"trackName": "Snow & Lanterns (Live)"},
        {"artistName": "Another Ensemble"},
        {"albumName": "Summer Sessions"},
        {"duration": 129},
        {"duration": None},
        {"instrumental": True},
        {"id": True},
        {"plainLyrics": "broken\0line", "syncedLyrics": None},
        {"plainLyrics": "x" * 20_001, "syncedLyrics": None},
    ],
)
def test_tagging_refuses_mismatches_and_unwritable_records(changes: dict[str, object]) -> None:
    assert StubTransport(**changes).gateway().lyrics_for_tags(**SIGNATURE) is None


def test_tagging_can_make_plain_lyrics_from_a_timed_only_match() -> None:
    found = StubTransport(plainLyrics=None).gateway().lyrics_for_tags(**SIGNATURE)
    assert found is not None
    assert found.lyrics == LYRICS and found.synced_lyrics == TIMED


@pytest.mark.parametrize(
    "changes", [{"duration_seconds": float("nan")}, {"album": None}, {"title": ""}]
)
def test_tagging_does_not_send_incomplete_file_signatures(changes: dict[str, object]) -> None:
    transport = StubTransport()
    assert transport.gateway().lyrics_for_tags(**(SIGNATURE | changes)) is None
    assert not transport.requests


def test_lrclib_retry_after_applies_to_new_clients_without_waiting() -> None:
    from beatneat.db.repositories import ProviderCacheRecord
    from beatneat.providers.http import ProviderHttpError
    from beatneat.providers.lrclib import LrclibCooldownTransport

    time = datetime(2026, 11, 23, tzinfo=UTC)
    calls = 0

    class Transport:
        def send(self, request: HttpRequest) -> HttpResponse:
            nonlocal calls
            calls += 1
            return HttpResponse(429, {"Retry-After": "37"}, b"{}", request.url)

    class Cache:
        value: ProviderCacheRecord | None = None

        def get(self, *, provider: str, key: str, now: datetime) -> ProviderCacheRecord | None:
            if self.value and self.value.expires_at and now < self.value.expires_at:
                return self.value
            return None

        def upsert(
            self,
            *,
            provider: str,
            key: str,
            payload: dict[str, object],
            retrieved_at: datetime,
            expires_at: datetime,
        ) -> ProviderCacheRecord:
            self.value = ProviderCacheRecord(provider, key, payload, retrieved_at, expires_at)
            return self.value

    cache = Cache()
    request = HttpRequest("GET", "https://lrclib.net/api/get", {}, None, 20)
    assert (
        LrclibCooldownTransport(Transport(), cache=cache, now=lambda: time).send(request).status
        == 429
    )
    time += timedelta(seconds=36)
    with pytest.raises(ProviderHttpError, match="paused"):
        LrclibCooldownTransport(Transport(), cache=cache, now=lambda: time).send(request)
    assert calls == 1
    time += timedelta(seconds=1)
    assert (
        LrclibCooldownTransport(Transport(), cache=cache, now=lambda: time).send(request).status
        == 429
    )
    assert calls == 2
