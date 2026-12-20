"""Cover Art Archive provider gateway behavior without live network."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers.coverartarchive import CoverArtArchiveGateway
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderResponseError,
    RateLimiter,
)

_RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
_RELEASE_GROUP_ID = "12345678-1234-4234-9234-123456789abc"


class FrozenClock:
    def monotonic(self) -> float:
        return 10.0

    def sleep(self, seconds: float) -> None:
        raise AssertionError(f"unexpected sleep: {seconds}")


class FakeTransport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if 200 <= self.response.status < 300 and self.response.final_url is None:
            return replace(self.response, final_url=request.url)
        return self.response


def test_release_artwork_normalizes_provenance_ranks_front_and_reuses_cache(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    payload = {
        "release": f"https://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [
            {
                "id": 200,
                "image": "https://archive.org/download/mbid-200/back.jpg",
                "thumbnails": {"250": "https://archive.org/download/mbid-200/back-250.jpg"},
                "types": ["Back"],
                "front": False,
                "back": True,
                "approved": True,
                "comment": "Back scan",
                "edit": "unexpected-raw-field",
            },
            {
                "id": 100,
                "image": "https://archive.org/download/mbid-100/front.jpg",
                "thumbnails": {
                    "250": "https://archive.org/download/mbid-100/front-250.jpg",
                    "500": "https://archive.org/download/mbid-100/front-500.jpg",
                },
                "types": ["Front"],
                "front": True,
                "back": False,
                "approved": True,
                "comment": "Front scan",
            },
        ],
        "unexpected": "synthetic-secret-marker",
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode("utf-8"))
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        first = gateway.release(_RELEASE_ID)
        second = gateway.release(_RELEASE_ID)
        session.commit()
        cached_payload = session.scalar(select(ProviderCacheEntryModel.payload))
        cached_key = session.scalar(select(ProviderCacheEntryModel.cache_key))

    assert first.release_id == _RELEASE_ID
    assert not first.from_cache
    assert second.from_cache
    assert len(first.images) == 2
    assert first.preferred_front is not None
    assert first.preferred_front.image_id == 100
    assert first.preferred_front.types == ("Front",)
    assert first.preferred_front.thumbnail_urls == (
        ("250", "https://archive.org/download/mbid-100/front-250.jpg"),
        ("500", "https://archive.org/download/mbid-100/front-500.jpg"),
    )
    assert first.preferred_front.preferred_thumbnail_url == (
        "https://archive.org/download/mbid-100/front-500.jpg"
    )
    assert [image.image_id for image in first.ranked_images] == [100, 200]
    assert first.provenance_url == f"https://coverartarchive.org/release/{_RELEASE_ID}"
    assert len(transport.requests) == 1
    assert transport.requests[0].method == "GET"
    assert transport.requests[0].url == first.provenance_url
    assert transport.requests[0].headers["Accept"] == "application/json"
    assert cached_key == f"release:normalized-v1:{_RELEASE_ID}"
    assert cached_payload is not None
    assert "synthetic-secret-marker" not in cached_payload
    assert "unexpected-raw-field" not in cached_payload


def test_missing_release_artwork_is_a_cached_empty_result(tmp_path: Path) -> None:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    transport = FakeTransport(HttpResponse(status=404, headers={}, body=b"not cached"))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        first = gateway.release(_RELEASE_ID)
        second = gateway.release(_RELEASE_ID)
        session.commit()

    assert first.images == ()
    assert first.preferred_front is None
    assert not first.from_cache
    assert second.from_cache
    assert len(transport.requests) == 1


def test_release_group_artwork_uses_direct_endpoint_and_normalized_cache(tmp_path: Path) -> None:
    now = datetime(2026, 8, 16, tzinfo=UTC)
    payload = {
        "release": f"https://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [
            {
                "id": 901,
                "image": "https://archive.org/download/mbid-group/front.jpg",
                "thumbnails": {"1200": "https://archive.org/download/mbid-group/front-1200.jpg"},
                "types": ["Front"],
                "front": True,
                "back": False,
                "approved": True,
                "comment": "Representative album cover",
            }
        ],
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode("utf-8"))
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        first = gateway.release_group_artwork(_RELEASE_GROUP_ID)
        second = gateway.release_group_artwork(_RELEASE_GROUP_ID)

    assert len(transport.requests) == 1
    assert transport.requests[0].url == (
        f"https://coverartarchive.org/release-group/{_RELEASE_GROUP_ID}"
    )
    assert first == second
    assert first[0].provider_url == transport.requests[0].url


def test_release_artwork_accepts_cover_art_archive_legacy_http_musicbrainz_provenance(
    tmp_path: Path,
) -> None:
    """CAA currently emits HTTP MusicBrainz provenance even though requests stay HTTPS."""

    now = datetime(2026, 7, 29, tzinfo=UTC)
    payload = {
        "release": f"http://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [
            {
                "id": "1675283488",
                "image": f"https://coverartarchive.org/release/{_RELEASE_ID}/front.jpg",
                "thumbnails": {
                    "250": (f"https://coverartarchive.org/release/{_RELEASE_ID}/front-250.jpg")
                },
                "types": ["Front"],
                "front": True,
                "back": False,
                "approved": True,
                "comment": "",
            }
        ],
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode("utf-8"))
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        result = gateway.release(_RELEASE_ID)

    assert result.release_id == _RELEASE_ID
    assert result.images[0].image_id == 1675283488
    assert result.provenance_url == f"https://coverartarchive.org/release/{_RELEASE_ID}"


@pytest.mark.parametrize(
    "image_url",
    (
        "https://127.0.0.1/private.jpg",
        "https://archive.org/unrelated/file.jpg",
        "https://edge.coverartarchive.org/anything.jpg",
        "https://archive.org/download/mbid-release/%252e%252e/private.jpg",
    ),
)
def test_untrusted_artwork_destination_is_rejected_without_caching(
    tmp_path: Path,
    image_url: str,
) -> None:
    payload = {
        "release": f"https://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [
            {
                "id": 100,
                "image": image_url,
                "thumbnails": {},
                "types": ["Front"],
                "front": True,
                "back": False,
                "approved": True,
                "comment": "",
            }
        ],
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode("utf-8"))
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 26, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="image URL"):
            gateway.release(_RELEASE_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize("image_count, accepted", ((64, True), (65, False)))
def test_release_artwork_enforces_exact_image_collection_bound(
    tmp_path: Path,
    image_count: int,
    accepted: bool,
) -> None:
    payload = {
        "release": f"https://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [
            {
                "id": index + 1,
                "image": f"https://archive.org/download/mbid-release/image-{index}.jpg",
                "thumbnails": {},
                "types": ["Front"],
                "front": index == 0,
                "back": False,
                "approved": True,
                "comment": "",
            }
            for index in range(image_count)
        ],
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode("utf-8"))
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 26, tzinfo=UTC),
        )
        if accepted:
            assert len(gateway.release(_RELEASE_ID).images) == image_count
            assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 1
        else:
            with pytest.raises(ProviderResponseError, match="too many images"):
                gateway.release(_RELEASE_ID)
            assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_hostile_metadata_final_destination_is_rejected_without_caching(
    tmp_path: Path,
) -> None:
    payload = {
        "release": f"https://musicbrainz.org/release/{_RELEASE_ID}",
        "images": [],
    }
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(payload).encode("utf-8"),
            final_url="https://attacker.invalid/forged-caa.json",
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with session_factory() as session:
        gateway = CoverArtArchiveGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 26, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="final destination"):
            gateway.release(_RELEASE_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0
