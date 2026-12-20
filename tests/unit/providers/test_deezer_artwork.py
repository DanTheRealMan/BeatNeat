"""Credential-free Deezer artwork parsing, identity checks, and caching."""

from datetime import UTC, datetime
from typing import Any

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.deezer import DeezerArtworkGateway, deezer_search_words
from beatneat.providers.http import HttpRequest

_NOW = datetime(2026, 8, 27, tzinfo=UTC)
_COVER = (
    "https://cdn-images.dzcdn.net/images/cover/"
    "ff589211b2b7a102d6f6f18f159dcd05/1000x1000-000000-80-0-0.jpg"
)


class FakeJsonHttpClient:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 2.0

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class FakeCache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del now
        return self.records.get((provider, key))

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: dict[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
        **_unused: Any,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


def test_exact_recording_fallback_recovers_non_compilation_artwork() -> None:
    client = FakeJsonHttpClient(
        [
            {"data": [], "total": 0},
            {
                "data": [
                    {
                        "id": 11303826,
                        "title": "Disconnected",
                        "artist": {"id": 1, "name": "Cowboy Mouth"},
                        "album": {
                            "id": 1034850,
                            "title": "Uh-Oh",
                            "cover_xl": _COVER,
                        },
                    },
                    {
                        "id": 830063702,
                        "title": "Disconnected",
                        "artist": {"id": 1, "name": "Cowboy Mouth"},
                        "album": {
                            "id": 200,
                            "title": "The Name of the Band Is...Cowboy Mouth: Best Of",
                            "cover_xl": _COVER.replace("ff5892", "aa5892"),
                        },
                    },
                ],
                "total": 2,
            },
        ]
    )
    cache = FakeCache()
    gateway = DeezerArtworkGateway(http_client=client, cache=cache, now=lambda: _NOW)

    images = gateway.search(
        artist="Cowboy Mouth",
        album="Fearless",
        title="Disconnected",
    )

    assert len(images) == 1
    assert images[0].provider_key == "deezer"
    assert images[0].comment == "Cowboy Mouth · Uh-Oh"
    assert images[0].preferred_thumbnail_dimension == 1000
    assert len(client.requests) == 2
    # 0.8.36 (part RC): plain words; Deezer's artist filter finds nothing.
    assert "q=Cowboy+Mouth+Fearless&" in client.requests[0].url
    assert "q=Cowboy+Mouth+Disconnected&" in client.requests[1].url
    assert "%3A" not in client.requests[0].url + client.requests[1].url

    cached = gateway.search(
        artist="Cowboy Mouth",
        album="Fearless",
        title="Disconnected",
    )
    assert cached == images
    assert len(client.requests) == 2


def test_album_search_requires_both_exact_artist_and_album() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "data": [
                    {
                        "id": 1440924803,
                        "title": "Fearless",
                        "artist": {"id": 2, "name": "Taylor Swift"},
                        "cover_xl": _COVER,
                    }
                ],
                "total": 1,
            }
        ]
    )
    gateway = DeezerArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)

    images = gateway.search(artist="Cowboy Mouth", album="Fearless", title=None)

    assert images == ()


def test_a_search_is_plain_words_without_deezer_syntax() -> None:
    """0.8.36 (part RC): Deezer's ``artist:"..."`` filter finds nothing, and plain words beside a
    filter are ignored: a search is the act's and the title's plain words, its quotes and colons
    (which Deezer reads as syntax) made spaces."""

    assert deezer_search_words("Daft Punk", "One More Time") == "Daft Punk One More Time"
    assert (
        deezer_search_words('The "Band"', "Re: Stacks", "“Quoted”") == "The Band Re Stacks Quoted"
    )
    assert deezer_search_words("  Spaced   out ", "") == "Spaced out"
