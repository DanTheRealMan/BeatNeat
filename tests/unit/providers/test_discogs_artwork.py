"""Exact MusicBrainz-linked Discogs artwork discovery."""

from datetime import UTC, datetime
from typing import Any

import pytest

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.discogs import DiscogsLinkedArtworkGateway
from beatneat.providers.http import HttpRequest, ProviderResponseError

_NOW = datetime(2026, 8, 15, tzinfo=UTC)
_THE_BLEND_RELEASE = "ef5df44c-0808-4a80-9426-7765d9eb2057"
_BLUE_CHEER_RELEASE = "c3066d08-5892-4d23-8f9a-3503adc37b84"


class FakeJsonHttpClient:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 1.0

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


@pytest.mark.parametrize(
    ("musicbrainz_release_id", "discogs_release_id", "artist", "album", "dimension"),
    (
        (_THE_BLEND_RELEASE, 3481608, "The Blend", "Anytime Delight", 300),
        (_BLUE_CHEER_RELEASE, 3572960, "Various", "From The Megavault", 591),
    ),
)
def test_exact_musicbrainz_link_recovers_obscure_discogs_primary_artwork(
    musicbrainz_release_id: str,
    discogs_release_id: int,
    artist: str,
    album: str,
    dimension: int,
) -> None:
    image_url = f"https://i.discogs.com/signed/rs:fit/h:{dimension}/cover.jpeg"
    thumbnail_url = "https://i.discogs.com/signed/rs:fit/h:150/cover.jpeg"
    client = FakeJsonHttpClient(
        [
            {
                "id": musicbrainz_release_id,
                "relations": [
                    {
                        "type": "discogs",
                        "url": {
                            "resource": f"https://www.discogs.com/release/{discogs_release_id}"
                        },
                    }
                ],
            },
            {
                "id": discogs_release_id,
                "title": album,
                "artists": [{"name": artist}],
                "uri": f"https://www.discogs.com/release/{discogs_release_id}-{album}",
                "images": [
                    {
                        "type": "primary",
                        "width": dimension,
                        "height": dimension,
                        "uri": image_url,
                        "uri150": thumbnail_url,
                    }
                ],
            },
        ]
    )
    cache = FakeCache()
    gateway = DiscogsLinkedArtworkGateway(
        http_client=client,
        cache=cache,
        now=lambda: _NOW,
    )

    first = gateway.release_artwork(musicbrainz_release_id)
    second = gateway.release_artwork(musicbrainz_release_id)

    assert second == first
    assert len(client.requests) == 2
    assert first[0].front is True
    assert first[0].provider_key == "discogs"
    assert first[0].provider_name == "Discogs"
    assert first[0].preferred_thumbnail_dimension == dimension
    assert first[0].image_url == image_url
    assert album in (first[0].comment or "")


def test_linked_discogs_artwork_rejects_untrusted_image_destination() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "id": _THE_BLEND_RELEASE,
                "relations": [
                    {
                        "type": "discogs",
                        "url": {"resource": "https://www.discogs.com/release/3481608"},
                    }
                ],
            },
            {
                "id": 3481608,
                "title": "Anytime Delight",
                "artists": [{"name": "The Blend"}],
                "uri": "https://www.discogs.com/release/3481608-Anytime-Delight",
                "images": [
                    {
                        "type": "primary",
                        "width": 600,
                        "height": 600,
                        "uri": "https://evil.example/cover.jpg",
                        "uri150": "https://i.discogs.com/signed/cover.jpg",
                    }
                ],
            },
        ]
    )
    gateway = DiscogsLinkedArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    )

    with pytest.raises(ProviderResponseError, match="Discogs artwork URL"):
        gateway.release_artwork(_THE_BLEND_RELEASE)
