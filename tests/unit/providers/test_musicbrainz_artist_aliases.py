"""0.9.8: one artist's MusicBrainz aliases with their locales, cached like fixed-ID lookups."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.http import HttpRequest, ProviderResponseError
from beatneat.providers.musicbrainz_artist_profile import (
    ALIASES_PREFIX,
    MusicBrainzArtistProfileGateway,
    parse_artist_aliases,
)

ARTIST = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 12, 23, tzinfo=UTC)
PAYLOAD: dict[str, Any] = {
    "id": ARTIST,
    "name": "Тихий Лис",
    "sort-name": "Tikhiy Lis",
    "aliases": [
        {
            "name": "Tikhiy Lis",
            "sort-name": "Tikhiy Lis",
            "locale": "en",
            "primary": True,
            "type": "Artist name",
            "ended": False,
        },
        {"name": "Lis Hint", "locale": None, "primary": None, "type": "Search hint"},
        {"locale": "de"},
        "not an alias",
    ],
}


class _Cache:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        return self.rows.get((provider, key))

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=dict(payload),
            retrieved_at=retrieved_at or NOW,
            expires_at=expires_at,
        )
        self.rows[(provider, key)] = record
        return record


class _Http:
    requests_per_second = 1.0

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, Any]:
        self.requests.append(request)
        return self.payload


def _gateway(http: _Http, cache: _Cache) -> MusicBrainzArtistProfileGateway:
    return MusicBrainzArtistProfileGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: NOW,
        cache_days=30,
    )


def test_the_lookup_asks_for_aliases_and_keeps_locale_primary_and_type() -> None:
    http, cache = _Http(PAYLOAD), _Cache()
    artist = _gateway(http, cache).aliases(ARTIST)

    assert artist is not None
    (request,) = http.requests
    assert request.url == f"https://musicbrainz.org/ws/2/artist/{ARTIST}?inc=aliases&fmt=json"
    assert request.method == "GET" and request.body is None
    assert artist.name == "Тихий Лис" and artist.sort_name == "Tikhiy Lis"
    assert [
        (alias.name, alias.locale, alias.primary, alias.alias_type) for alias in artist.aliases
    ] == [
        ("Tikhiy Lis", "en", True, "Artist name"),
        ("Lis Hint", None, False, "Search hint"),
    ]
    record = cache.rows[("musicbrainz", ALIASES_PREFIX + ARTIST)]
    assert record.expires_at == NOW + timedelta(days=30)


def test_a_saved_answer_is_used_without_a_request() -> None:
    http, cache = _Http(PAYLOAD), _Cache()
    gateway = _gateway(http, cache)
    first = gateway.aliases(ARTIST)
    again = gateway.aliases(ARTIST.upper())
    assert first == again and len(http.requests) == 1
    assert _gateway(_Http(PAYLOAD), _Cache()).aliases(ARTIST, fetch=False) is None


def test_an_answer_for_a_merged_artist_is_kept_and_not_asked_again() -> None:
    merged = "22222222-2222-4222-8222-222222222222"
    http, cache = _Http({**PAYLOAD, "id": merged}), _Cache()
    gateway = _gateway(http, cache)
    first = gateway.aliases(ARTIST)
    again = gateway.aliases(ARTIST)
    assert first is not None and first.merged_into == merged and first.artist_id == ARTIST
    assert again == first and len(http.requests) == 1
    with pytest.raises(ProviderResponseError):
        parse_artist_aliases(ARTIST, {**PAYLOAD, "id": "not an id"})
    with pytest.raises(ProviderResponseError):
        parse_artist_aliases(ARTIST, {**PAYLOAD, "aliases": "Tikhiy Lis"})


def test_an_unlimited_cache_keeps_the_answer_without_expiry() -> None:
    http, cache = _Http(PAYLOAD), _Cache()
    gateway = MusicBrainzArtistProfileGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: NOW,
        cache_days=180,
        aliases_never_expire=True,
    )
    gateway.aliases(ARTIST)
    assert cache.rows[("musicbrainz", ALIASES_PREFIX + ARTIST)].expires_at is None
