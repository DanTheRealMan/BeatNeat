"""Artwork discovery and bounded image-byte policy tests."""

import base64
import hashlib
import struct
import threading
import zlib
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    ArtworkSourceOutcome,
)
from beatneat.providers import artwork as artwork_module
from beatneat.providers.artwork import (
    ArtworkImageBytes,
    ArtworkImageClient,
    ArtworkImageMemoryCache,
    ArtworkUnsafeDimensionsError,
)
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
    RedirectPolicy,
)

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.parametrize("empty", [False, True])
def test_namespaced_collection_uses_only_exact_lookup_and_keeps_context(empty):
    class Forbidden:
        provider_name = "Forbidden fallback"

        def __getattr__(self, name):
            pytest.fail(f"Exact collection widened into {name}")

    class Exact:
        provider_name = "Apple iTunes"

        def lookup_collection(self, collection_id, *, artist, album, is_cancelled=None):
            assert (collection_id, artist, album) == (402, "Fixture Artist", "First Album")
            assert is_cancelled is not None
            return (
                ()
                if empty
                else (
                    CoverArtImage(
                        image_id=402,
                        image_url="https://is1-ssl.mzstatic.com/front.jpg",
                        thumbnail_urls=(),
                        types=("Front",),
                        front=True,
                        back=False,
                        approved=True,
                        comment=None,
                        provider_key="itunes",
                        provider_name="Apple iTunes",
                        provider_url="https://music.apple.com/us/album/first/402",
                    ),
                )
            )

    forbidden = Forbidden()
    service = ArtworkDiscoveryService(
        forbidden,
        None,
        catalog_gateways=(forbidden,),
        fallback_catalog_gateways=(forbidden,),
        contextual_gateways=(forbidden,),
        release_group_gateway=forbidden,
        itunes_collection_gateway=Exact(),
    )
    discovery = service.discover(
        "itunes-collection-402",
        artist="Fixture Artist",
        album="First Album",
        title="Track",
        context_id="review-1",
        source_path=Path("Fixture.mp3"),
        load_previews=False,
    )
    assert discovery.context_id == "review-1"
    assert discovery.release is None
    assert discovery.collection_binding.release_id == "itunes-collection-402"
    assert discovery.collection_binding.artist == "Fixture Artist"
    assert discovery.collection_binding.album == "First Album"
    assert [c.image.image_id for c in discovery.candidates] == ([] if empty else [402])


@pytest.mark.parametrize(
    "release_id", ["itunes-collection-0", "itunes-collection-0402", "itunes-collection-bad"]
)
def test_invalid_collection_namespace_fails_closed(release_id):
    with pytest.raises(ValueError, match="collection"):
        ArtworkDiscoveryService(None, None).discover(release_id, artist="Artist", album="Album")


def _png_header(*, width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        checksum = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


class Transport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return self.response


class Clock:
    def monotonic(self) -> float:
        return 1.0

    def sleep(self, _seconds: float) -> None:
        return None


def _policy() -> RedirectPolicy:
    return RedirectPolicy(
        allowed_hosts=frozenset({"coverartarchive.org", "archive.org"}),
        allowed_host_suffixes=(".archive.org",),
    )


@pytest.mark.parametrize("status", [403, 429, 503])
def test_image_wait_holds_for_new_clients_without_exposing_body(status):
    transport = Transport(HttpResponse(status, {"retry-after": "180"}, b"private response"))
    cache = ArtworkImageMemoryCache()

    def fetch():
        return ArtworkImageClient(
            transport=transport,
            rate_limiter=RateLimiter(requests_per_second=2),
            url_policy=_policy(),
            memory_cache=cache,
        ).fetch("https://archive.org/download/release/front.png", maximum_bytes=100)

    with pytest.raises(ProviderHttpError) as first:
        fetch()
    assert first.value.rate_limited == (status in {403, 429})
    assert "private response" not in str(first.value)
    with pytest.raises(ProviderHttpError) as second:
        fetch()
    assert second.value.failure_kind == "circuit_breaker"
    assert len(transport.requests) == 1


@pytest.mark.parametrize("status", [403, 200])
def test_repeated_picture_refusals_pause_even_without_valid_wait(status):
    transport = Transport(HttpResponse(status, {"retry-after": "nan"}, b"<html>"))
    for_client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=10000),
        url_policy=_policy(),
    )
    for _ in range(2):
        with pytest.raises((ProviderResponseError, ProviderHttpError)):
            for_client.fetch("https://archive.org/download/release/front.png", maximum_bytes=100)
    with pytest.raises(ProviderHttpError) as stopped:
        for_client.fetch("https://archive.org/download/release/front.png", maximum_bytes=100)
    assert stopped.value.failure_kind == "circuit_breaker"
    assert len(transport.requests) == 2


def test_image_client_accepts_bounded_signature_matching_image() -> None:
    transport = Transport(
        HttpResponse(
            status=200,
            headers={"content-type": "image/png"},
            body=_ONE_PIXEL_PNG,
        )
    )
    client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    image = client.fetch("https://archive.org/download/release/front.png", maximum_bytes=100)

    assert image.content_type == "image/png"
    assert image.data == _ONE_PIXEL_PNG
    assert (image.width, image.height) == (1, 1)
    assert len(transport.requests) == 1
    assert transport.requests[0].maximum_response_bytes == 100


def test_image_client_reuses_validated_bytes_without_another_provider_request() -> None:
    transport = Transport(
        HttpResponse(
            status=200,
            headers={"content-type": "image/png"},
            body=_ONE_PIXEL_PNG,
        )
    )
    cache = ArtworkImageMemoryCache(maximum_bytes=1_000)
    client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
        memory_cache=cache,
    )
    url = "https://archive.org/download/release/front.png"

    first = client.fetch(url, maximum_bytes=100)
    second = client.fetch(url, maximum_bytes=100)

    assert second is first
    assert len(transport.requests) == 1


def test_artwork_memory_cache_evicts_oldest_bytes_at_its_ceiling() -> None:
    cache = ArtworkImageMemoryCache(maximum_bytes=8)
    first = ArtworkImageBytes("https://archive.org/1", "image/jpeg", b"12345", 1, 1)
    second = ArtworkImageBytes("https://archive.org/2", "image/jpeg", b"67890", 1, 1)

    cache.put(first.url, first)
    cache.put(second.url, second)

    assert cache.get(first.url, maximum_bytes=10) is None
    assert cache.get(second.url, maximum_bytes=10) is second


def test_image_client_rejects_unpaired_transport_final_url() -> None:
    transport = Transport(
        HttpResponse(
            status=200,
            headers={"content-type": "image/png"},
            body=_ONE_PIXEL_PNG,
            final_url="https://attacker.invalid/unpaired.png",
        )
    )
    client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    with pytest.raises(ProviderResponseError, match="final destination"):
        client.fetch("https://archive.org/download/release/front.png", maximum_bytes=100)


@pytest.mark.parametrize(
    ("url", "response"),
    (
        (
            "https://attacker.invalid/front.jpg",
            HttpResponse(status=200, headers={"content-type": "image/jpeg"}, body=b"\xff\xd8\xffx"),
        ),
        (
            "https://archive.org/download/release/front.jpg",
            HttpResponse(status=200, headers={"content-type": "text/html"}, body=b"<html>"),
        ),
        (
            "https://archive.org/download/release/front.jpg",
            HttpResponse(status=200, headers={"content-type": "image/jpeg"}, body=b"not-an-image"),
        ),
        (
            "https://archive.org/download/release/front.jpg",
            HttpResponse(
                status=200,
                headers={"content-type": "image/jpeg"},
                body=b"\xff\xd8\xffsignature-only",
            ),
        ),
    ),
)
def test_image_client_fails_closed_for_untrusted_or_invalid_content(
    url: str, response: HttpResponse
) -> None:
    client = ArtworkImageClient(
        transport=Transport(response),
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    with pytest.raises((RuntimeError, ValueError)):
        client.fetch(url, maximum_bytes=100)


def test_image_client_rejects_decoded_pixel_bomb_before_allocating_pixels() -> None:
    body = _png_header(width=10_000, height=10_000)
    client = ArtworkImageClient(
        transport=Transport(
            HttpResponse(status=200, headers={"content-type": "image/png"}, body=body)
        ),
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    with pytest.raises(RuntimeError, match="dimensions"):
        client.fetch("https://archive.org/download/release/front.png", maximum_bytes=1000)


def test_image_client_rejects_decoder_format_disagreeing_with_mime_and_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_open = Image.open

    def disagreeing_open(payload: BytesIO) -> Image.Image:
        image = real_open(payload)
        image.format = "JPEG"
        return image

    monkeypatch.setattr(artwork_module.Image, "open", disagreeing_open)
    client = ArtworkImageClient(
        transport=Transport(
            HttpResponse(status=200, headers={"content-type": "image/png"}, body=_ONE_PIXEL_PNG)
        ),
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    with pytest.raises(RuntimeError, match="decoder format"):
        client.fetch("https://archive.org/download/release/front.png", maximum_bytes=100)


def test_artwork_validation_uses_pillow_without_qt_thread_affinity() -> None:
    image = artwork_module.validate_artwork_bytes(
        url="https://archive.org/download/release/front.png",
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
    )

    assert (image.width, image.height) == (1, 1)
    assert not hasattr(artwork_module, "QImageReader")


def test_discovery_ranks_front_approved_high_resolution_and_bounds_candidates() -> None:
    images = tuple(
        CoverArtImage(
            image_id=index,
            image_url=f"https://archive.org/download/release/{index}.jpg",
            thumbnail_urls=(("1200" if index == 7 else "250", f"https://archive.org/{index}.jpg"),),
            types=("Front",) if index == 7 else ("Back",),
            front=index == 7,
            back=index != 7,
            approved=index == 7,
            comment=None,
        )
        for index in range(20)
    )
    release = CoverArtRelease(
        release_id="76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        images=images,
        retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return release

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            return ArtworkImageBytes(url, "image/jpeg", b"\xff\xd8\xffx", 1, 1)

    discovery = ArtworkDiscoveryService(
        Gateway(), Images(), maximum_candidates_per_source=12
    ).discover(release.release_id)  # type: ignore[arg-type]

    assert len(discovery.candidates) == 12
    assert discovery.candidates[0].image.image_id == 7
    assert discovery.candidates[0].image.preferred_thumbnail_dimension == 1200

    forged_image = CoverArtImage(
        image_id=999,
        image_url="https://archive.org/download/mbid-release/forged.jpg",
        thumbnail_urls=(("250", "https://archive.org/download/mbid-release/forged-250.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    with pytest.raises(ValueError, match="discovery"):
        ArtworkDiscoveryService(Gateway(), Images()).fetch_full_resolution(  # type: ignore[arg-type]
            discovery,
            ArtworkCandidate(image=forged_image, thumbnail=None),
        )


def test_discovery_streams_source_outcomes_and_continuously_ranked_previews() -> None:
    best = CoverArtImage(
        image_id=2,
        image_url="https://archive.org/download/release/best.png",
        thumbnail_urls=(("1200", "https://archive.org/download/release/best-1200.png"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    other = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/other.png",
        thumbnail_urls=(("250", "https://archive.org/download/release/other-250.png"),),
        types=("Back",),
        front=False,
        back=True,
        approved=False,
        comment=None,
    )
    release = CoverArtRelease(
        release_id="76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        images=(other, best),
        retrieved_at=datetime(2026, 8, 14, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return release

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            return ArtworkImageBytes(url, "image/png", _ONE_PIXEL_PNG, 1, 1)

    outcomes = []
    snapshots: list[tuple[ArtworkCandidate, ...]] = []
    discovery = ArtworkDiscoveryService(Gateway(), Images()).discover(  # type: ignore[arg-type]
        release.release_id,
        on_source_outcome=outcomes.append,
        on_candidates_changed=snapshots.append,
    )

    assert [outcome.source for outcome in outcomes] == ["Cover Art Archive"]
    assert outcomes[0].state == "succeeded"
    assert [len(snapshot) for snapshot in snapshots] == [1, 2]
    assert snapshots[-1] == discovery.candidates
    assert snapshots[-1][0].image.image_id == best.image_id


def test_discovery_stops_new_provider_calls_at_interactive_budget_and_keeps_results() -> None:
    class Clock:
        current = 0.0

        def __call__(self) -> float:
            return self.current

    clock = Clock()
    selected_id = "12345678-1234-4234-9234-123456789abc"
    sibling_ids = (
        "11111111-2222-4333-8444-555555555555",
        "22222222-3333-4444-8555-666666666666",
    )

    class SlowGateway:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def release(self, release_id: str, **_kwargs: object) -> CoverArtRelease:
            self.calls.append(release_id)
            clock.current += 3.0
            return CoverArtRelease(
                release_id=release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    gateway = SlowGateway()
    outcomes: list[ArtworkSourceOutcome] = []
    discovery = ArtworkDiscoveryService(
        gateway,  # type: ignore[arg-type]
        None,
        maximum_search_seconds=5.0,
        monotonic_clock=clock,
    ).discover(
        selected_id,
        context_id="review-context",
        alternate_release_ids=sibling_ids,
        load_previews=False,
        on_source_outcome=outcomes.append,
    )

    assert gateway.calls == [selected_id, sibling_ids[0]]
    assert discovery.candidates == ()
    assert any(outcome.source == "Artwork search time budget" for outcome in outcomes)


def test_discovery_recovers_preview_from_alternate_safe_rendition() -> None:
    image = CoverArtImage(
        image_id=10,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/cover/3000x3000bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Puddle of Mudd Â· Come Clean",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            raise AssertionError("catalog-only discovery must not load a release")

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            return (image,)

    class Images:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            self.urls.append(url)
            if "100x100" in url:
                raise OSError("synthetic stale thumbnail")
            return ArtworkImageBytes(url, "image/jpeg", b"image", 1_419, 1_409)

    images = Images()
    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        provider_image_clients={"itunes": images},  # type: ignore[dict-item]
    ).discover(
        None,
        artist="Puddle of Mudd",
        album="Come Clean",
        title="Basement",
        context_id="puddle-of-mudd-basement",
    )

    assert images.urls == [image.preferred_thumbnail_url, image.image_url]
    assert len(discovery.candidates) == 1
    assert discovery.candidates[0].thumbnail is not None
    assert discovery.candidates[0].thumbnail.width == 1_419


def test_discovery_omits_blank_dimensionless_candidates_after_preview_failure() -> None:
    image = CoverArtImage(
        image_id=11,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/cover/3000x3000bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Puddle of Mudd Â· Come Clean",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            raise AssertionError("catalog-only discovery must not load a release")

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            return (image,)

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del url, maximum_bytes
            raise OSError("synthetic unavailable rendition")

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        provider_image_clients={"itunes": Images()},  # type: ignore[dict-item]
    ).discover(
        None,
        artist="Puddle of Mudd",
        album="Come Clean",
        title="Basement",
        context_id="puddle-of-mudd-basement",
    )

    assert discovery.candidates == ()
    assert any(
        outcome.source == "Apple iTunes preview validation"
        and outcome.state == "failed"
        and "omitted" in outcome.summary
        for outcome in discovery.source_outcomes
    )


def test_unsafe_original_uses_the_already_validated_safe_rendition() -> None:
    image = CoverArtImage(
        image_id=7,
        image_url="https://archive.org/download/release/front-original.jpg",
        thumbnail_urls=(("1200", "https://archive.org/download/release/front-1200.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    thumbnail = ArtworkImageBytes(
        image.preferred_thumbnail_url,
        "image/jpeg",
        b"safe-rendering",
        1200,
        1200,
        final_url=image.preferred_thumbnail_url,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=thumbnail)
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(candidate,),
        context_id="review-candidate",
    )

    class Images:
        def fetch(self, _url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            raise ArtworkUnsafeDimensionsError(
                "Artwork decoded dimensions exceeded the safe limit."
            )

    service = ArtworkDiscoveryService(
        object(),  # type: ignore[arg-type]
        Images(),  # type: ignore[arg-type]
    )

    selected = service.fetch_full_resolution(discovery, candidate)

    assert selected.url == image.image_url
    assert selected.final_url == image.preferred_thumbnail_url
    assert (selected.width, selected.height) == (1200, 1200)
    assert selected.data == b"safe-rendering"


@pytest.mark.parametrize("body", [b"", b"oversize"])
def test_image_size_refusal_uses_the_already_validated_safe_rendition(body: bytes) -> None:
    image = CoverArtImage(
        image_id=8,
        image_url="https://archive.org/download/release/front-oversized.jpg",
        thumbnail_urls=(("1200", "https://archive.org/download/release/front-safe.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    thumbnail = ArtworkImageBytes(
        image.preferred_thumbnail_url,
        "image/jpeg",
        b"safe-rendering",
        1200,
        1200,
        final_url=image.preferred_thumbnail_url,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=thumbnail)
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(candidate,),
        context_id="review-candidate",
    )

    client = ArtworkImageClient(
        transport=Transport(
            HttpResponse(status=200, headers={"content-type": "image/jpeg"}, body=body)
        ),
        rate_limiter=RateLimiter(requests_per_second=2, clock=Clock()),
        url_policy=_policy(),
    )

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            try:
                return client.fetch(url, maximum_bytes=4)
            except ProviderResponseError as error:
                error.args = ("Image size outside accepted bounds.",)
                raise

    service = ArtworkDiscoveryService(
        object(),  # type: ignore[arg-type]
        Images(),  # type: ignore[arg-type]
    )

    selected = service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=hashlib.sha256(thumbnail.data).hexdigest(),
        rendition_fallback=False,
    )

    assert selected.url == image.image_url
    assert selected.final_url == image.preferred_thumbnail_url
    assert selected.data == b"safe-rendering"


def test_discovery_cancellation_stops_before_later_thumbnail_requests() -> None:
    images = tuple(
        CoverArtImage(
            image_id=index,
            image_url=f"https://archive.org/download/release/{index}.png",
            thumbnail_urls=(("250", f"https://archive.org/download/release/{index}-250.png"),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )
        for index in range(3)
    )
    release = CoverArtRelease(
        release_id="76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        images=images,
        retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(
            self,
            _release_id: str,
            *,
            is_cancelled: object = None,
        ) -> CoverArtRelease:
            del is_cancelled
            return release

    class Images:
        def __init__(self) -> None:
            self.requests = 0

        def fetch(
            self,
            url: str,
            *,
            maximum_bytes: int,
            is_cancelled: object = None,
        ) -> ArtworkImageBytes:
            del is_cancelled, maximum_bytes
            self.requests += 1
            return ArtworkImageBytes(url, "image/png", _ONE_PIXEL_PNG, 1, 1)

    image_client = Images()
    service = ArtworkDiscoveryService(Gateway(), image_client)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="cancelled"):
        service.discover(
            release.release_id,
            is_cancelled=lambda: image_client.requests >= 1,
        )
    assert image_client.requests == 1


def test_same_numeric_id_routes_each_provider_through_its_own_image_client() -> None:
    caa = CoverArtImage(
        image_id=7,
        image_url="https://archive.org/download/mbid-release/front.jpg",
        thumbnail_urls=(("250", "https://archive.org/download/mbid-release/front-250.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key="coverartarchive",
    )
    apple = CoverArtImage(
        image_id=7,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/a.jpg",
        thumbnail_urls=(("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/a.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key="itunes",
        provider_name="Apple iTunes",
    )
    release = CoverArtRelease(
        release_id="76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        images=(caa,),
        retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return release

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            return (apple,)

    class Images:
        def __init__(self, marker: bytes) -> None:
            self.marker = marker
            self.urls: list[str] = []

        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            self.urls.append(url)
            return ArtworkImageBytes(url, "image/jpeg", self.marker, 1, 1)

    caa_images = Images(b"caa")
    apple_images = Images(b"apple")
    service = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        provider_image_clients={
            "coverartarchive": caa_images,
            "itunes": apple_images,
        },
    )  # type: ignore[arg-type]

    discovery = service.discover(
        release.release_id,
        artist="Artist",
        album="Album",
        context_id="review-candidate",
    )

    assert caa_images.urls == [caa.preferred_thumbnail_url]
    assert apple_images.urls == [apple.preferred_thumbnail_url]
    caa_candidate = next(
        candidate
        for candidate in discovery.candidates
        if candidate.image.provider_key == "coverartarchive"
    )
    apple_candidate = next(
        candidate for candidate in discovery.candidates if candidate.image.provider_key == "itunes"
    )
    assert service.fetch_full_resolution(discovery, caa_candidate).data == b"caa"
    assert service.fetch_full_resolution(discovery, apple_candidate).data == b"apple"


def test_discovery_uses_decoded_thumbnail_dimensions_within_equal_semantic_tier() -> None:
    declared_large = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/1.jpg",
        thumbnail_urls=(("1200", "https://archive.org/declared-large.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    decoded_large = CoverArtImage(
        image_id=2,
        image_url="https://archive.org/download/release/2.jpg",
        thumbnail_urls=(("250", "https://archive.org/decoded-large.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    release = CoverArtRelease(
        release_id="76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        images=(declared_large, decoded_large),
        retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return release

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            edge = 100 if "declared-large" in url else 1_000
            return ArtworkImageBytes(url, "image/jpeg", b"image", edge, edge)

    discovery = ArtworkDiscoveryService(Gateway(), Images()).discover(release.release_id)  # type: ignore[arg-type]

    assert [candidate.image.image_id for candidate in discovery.candidates] == [2, 1]


def test_discovery_combines_exact_release_and_catalog_sources_with_one_bound() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
    caa = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/front.jpg",
        thumbnail_urls=(("250", "https://archive.org/download/release/front-250.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    apple = CoverArtImage(
        image_id=2,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/cover/1200x1200bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Artist · Album",
        provider_name="Apple iTunes",
        provider_url="https://music.apple.com/us/album/album/2",
    )
    release = CoverArtRelease(
        release_id=release_id,
        images=(caa,),
        retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
        from_cache=False,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return release

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            assert (artist, album, title) == ("Artist", "Album", "Track")
            return (apple, caa)

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            return ArtworkImageBytes(url, "image/jpeg", b"image", 500, 500)

    discovery = ArtworkDiscoveryService(
        Gateway(), Images(), catalog_gateways=(Catalog(),), maximum_candidates=2
    ).discover(
        release_id,
        artist="Artist",
        album="Album",
        title="Track",
        context_id="candidate:42",
    )

    assert discovery.context_id == "candidate:42"
    assert discovery.sources == ("Cover Art Archive", "Apple iTunes")
    assert len(discovery.candidates) == 2
    assert {candidate.image.provider_name for candidate in discovery.candidates} == {
        "Cover Art Archive",
        "Apple iTunes",
    }


def test_discovery_runs_independent_exact_and_catalog_sources_in_parallel() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
    rendezvous = threading.Barrier(2)
    exact_image = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/exact.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    catalog_image = replace(
        exact_image,
        image_id=2,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/catalog.jpg",
        provider_name="Apple iTunes",
        provider_key="itunes",
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            rendezvous.wait(timeout=1.0)
            return CoverArtRelease(
                release_id=release_id,
                images=(exact_image,),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            assert (artist, album, title) == ("Michael Franks", "The Art of Love", None)
            rendezvous.wait(timeout=1.0)
            return (catalog_image,)

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),  # type: ignore[arg-type]
    ).discover(
        release_id,
        artist="Michael Franks",
        album="The Art of Love",
        context_id="candidate:parallel",
        load_previews=False,
    )

    assert discovery.sources == ("Cover Art Archive", "Apple iTunes")
    assert {candidate.image.image_id for candidate in discovery.candidates} == {1, 2}


def test_selection_cancellation_does_not_wait_for_uncooperative_provider() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
    started = threading.Event()
    release_provider = threading.Event()
    cancelled = threading.Event()
    outcome: list[BaseException] = []

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            started.set()
            release_provider.wait(5)
            return CoverArtRelease(
                release_id=release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
                from_cache=False,
            )

    service = ArtworkDiscoveryService(
        Gateway(),  # type: ignore[arg-type]
        None,
    )

    def discover() -> None:
        try:
            service.discover(
                release_id,
                artist="Artist",
                album="Album",
                context_id="candidate:selection-change",
                is_cancelled=cancelled.is_set,
                load_previews=False,
            )
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=discover)
    thread.start()
    assert started.wait(1)
    cancelled.set()
    thread.join(1)
    try:
        assert not thread.is_alive()
        assert outcome and isinstance(outcome[0], RuntimeError)
        assert "cancelled" in str(outcome[0]).casefold()
    finally:
        release_provider.set()


def test_selection_cancellation_does_not_wait_for_uncooperative_preview() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
    started = threading.Event()
    release_preview = threading.Event()
    cancelled = threading.Event()
    outcome: list[BaseException] = []
    image = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/front.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            return CoverArtRelease(
                release_id=release_id,
                images=(image,),
                retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
                from_cache=False,
            )

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            started.set()
            release_preview.wait(5)
            return ArtworkImageBytes(url, "image/jpeg", b"image", 500, 500)

    service = ArtworkDiscoveryService(Gateway(), Images())  # type: ignore[arg-type]

    def discover() -> None:
        try:
            service.discover(
                release_id,
                artist="Artist",
                album="Album",
                context_id="candidate:selection-change-preview",
                is_cancelled=cancelled.is_set,
            )
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=discover)
    thread.start()
    assert started.wait(1)
    cancelled.set()
    thread.join(1)
    try:
        assert not thread.is_alive()
        assert outcome and isinstance(outcome[0], RuntimeError)
        assert "cancelled" in str(outcome[0]).casefold()
    finally:
        release_preview.set()


def test_discovery_validates_independent_previews_in_parallel() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"
    rendezvous = threading.Barrier(2)
    images = tuple(
        CoverArtImage(
            image_id=image_id,
            image_url=f"https://archive.org/download/release/{image_id}.jpg",
            thumbnail_urls=(),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        )
        for image_id in (1, 2)
    )

    class Gateway:
        def release(self, requested_id: str) -> CoverArtRelease:
            assert requested_id == release_id
            return CoverArtRelease(
                release_id=release_id,
                images=images,
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            assert maximum_bytes == 3_000_000
            rendezvous.wait(timeout=1.0)
            return ArtworkImageBytes(url, "image/jpeg", b"image", 1_200, 1_200)

    discovery = ArtworkDiscoveryService(
        Gateway(),  # type: ignore[arg-type]
        Images(),  # type: ignore[arg-type]
        maximum_parallel_sources=2,
    ).discover(
        release_id,
        artist="Electric Light Orchestra",
        album="Face the Music",
        title="Strange Magic",
        context_id="candidate:parallel-previews",
    )

    assert {candidate.image.image_id for candidate in discovery.candidates} == {1, 2}
    assert all(candidate.thumbnail is not None for candidate in discovery.candidates)


def test_shared_deadline_is_forwarded_to_queued_provider_work() -> None:
    release_id = "76df3287-6cda-33eb-8e9a-044b5e15ffdd"

    class MutableClock:
        value = 0.0

        def __call__(self) -> float:
            return self.value

    clock = MutableClock()
    observed: list[bool] = []

    class Gateway:
        def release(self, requested_id: str, *, is_cancelled=None) -> CoverArtRelease:
            assert requested_id == release_id
            assert is_cancelled is not None and not is_cancelled()
            clock.value = 60.0
            return CoverArtRelease(
                release_id=release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Slow catalog"

        def search(
            self,
            *,
            artist: str,
            album: str | None,
            title: str | None,
            is_cancelled=None,
        ) -> tuple[CoverArtImage, ...]:
            del artist, album, title
            observed.append(bool(is_cancelled is not None and is_cancelled()))
            return ()

    ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        maximum_search_seconds=55,
        maximum_parallel_sources=1,
        monotonic_clock=clock,
    ).discover(
        release_id,
        artist="Artist",
        album="Album",
        context_id="candidate:deadline",
        load_previews=False,
    )

    # A queued request is cancelled before it starts when possible. If the executor already
    # dispatched it, the same shared deadline is visible inside that provider.
    assert observed in ([], [True])


def test_guarded_broad_catalog_runs_only_after_stronger_sources_are_empty() -> None:
    calls: list[str] = []
    web_image = CoverArtImage(
        image_id=77,
        image_url="https://imgs.search.brave.com/token/cover.jpg",
        thumbnail_urls=(("500", "https://imgs.search.brave.com/token/cover.jpg"),),
        types=("Front", "Manual review"),
        front=True,
        back=False,
        approved=False,
        comment="Manual web candidate",
        provider_key="brave",
        provider_name="Brave Image Search",
    )

    class Gateway:
        def release(self, release_id: str) -> CoverArtRelease:
            calls.append("exact")
            return CoverArtRelease(
                release_id=release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Fallback:
        provider_name = "Brave image search (manual review)"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            calls.append("fallback")
            return (web_image,)

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        fallback_catalog_gateways=(Fallback(),),
    ).discover(
        "76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        artist="Artist",
        album="Album",
        context_id="candidate:fallback",
        load_previews=False,
    )

    assert calls == ["exact", "fallback"]
    assert discovery.candidates[0].image.provider_key == "brave"


def test_sparse_catalog_cover_is_previewed_and_widens_to_album_editions() -> None:
    release_id = "4486a69a-56d0-4625-beaf-ce45d3bd0f8d"
    apple = CoverArtImage(
        image_id=1988,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/cover/3000x3000bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Mike + the Mechanics · Living Years",
        provider_key="itunes",
        provider_name="Apple iTunes",
    )

    class Gateway:
        def release(self, requested_id: str) -> CoverArtRelease:
            if requested_id != release_id:
                raise AssertionError("Apple success must skip known-edition fanout")
            return CoverArtRelease(
                release_id=requested_id,
                images=(),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Apple iTunes"

        def search(self, **_kwargs: object) -> tuple[CoverArtImage, ...]:
            return (apple,)

    class ReleaseGroupSearch:
        provider_name = "MusicBrainz release-group editions"

        def __init__(self) -> None:
            self.calls: list[str] = []

        def release_ids(self, requested_group_id: str, *, limit: int) -> tuple[str, ...]:
            self.calls.append(requested_group_id)
            assert limit == 8
            return (release_id,)

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            return ArtworkImageBytes(url, "image/jpeg", b"image", 3_000, 3_000)

    release_groups = ReleaseGroupSearch()
    discovery = ArtworkDiscoveryService(
        Gateway(),  # type: ignore[arg-type]
        None,
        catalog_gateways=(Catalog(),),  # type: ignore[arg-type]
        release_group_gateway=release_groups,  # type: ignore[arg-type]
        provider_image_clients={"itunes": Images()},  # type: ignore[dict-item]
    ).discover(
        release_id,
        artist="Mike + the Mechanics",
        album="Living Years",
        title="The Living Years",
        context_id="living-years-review",
        release_group_id="73203cd4-cf8e-38b8-bfa5-047c24def2c3",
        alternate_release_ids=("aec53676-b254-48a3-b0e6-8b5cecd396c9",),
    )

    assert [candidate.image.provider_key for candidate in discovery.candidates] == ["itunes"]
    assert discovery.candidates[0].thumbnail is not None
    assert discovery.candidates[0].thumbnail.width == 3_000
    assert release_groups.calls == ["73203cd4-cf8e-38b8-bfa5-047c24def2c3"]


def test_discovery_checks_known_album_editions_when_selected_release_has_no_artwork() -> None:
    selected_id = "c3d5afa8-5185-4cf6-a1fa-d0bf54efe441"
    sibling_id = "89c8a463-c899-4905-aa5d-b522e82b644b"
    sibling_image = CoverArtImage(
        image_id=9982410459,
        image_url="https://archive.org/download/brainbox/front.jpg",
        thumbnail_urls=(("1200", "https://archive.org/download/brainbox/front-1200.jpg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Brainbox",
    )
    releases = {
        selected_id: CoverArtRelease(
            release_id=selected_id,
            images=(),
            retrieved_at=datetime(2026, 8, 9, tzinfo=UTC),
            from_cache=False,
        ),
        sibling_id: CoverArtRelease(
            release_id=sibling_id,
            images=(sibling_image,),
            retrieved_at=datetime(2026, 8, 9, tzinfo=UTC),
            from_cache=False,
        ),
    }

    class Gateway:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def release(self, release_id: str) -> CoverArtRelease:
            self.calls.append(release_id)
            return releases[release_id]

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            return ArtworkImageBytes(url, "image/jpeg", b"image", 1_200, 1_200)

    gateway = Gateway()
    discovery = ArtworkDiscoveryService(gateway, Images()).discover(
        selected_id,
        artist="Brainbox",
        album="Brainbox",
        title="Down Man",
        context_id="brainbox-candidate",
        alternate_release_ids=(sibling_id,),
    )

    assert gateway.calls == [selected_id, sibling_id]
    assert [candidate.image.image_id for candidate in discovery.candidates] == [9982410459]
    assert discovery.candidates[0].image.provider_url == (
        f"https://coverartarchive.org/release/{sibling_id}"
    )
    assert any(
        outcome.source == "Cover Art Archive album editions" and outcome.state == "succeeded"
        for outcome in discovery.source_outcomes
    )


def test_discovery_supports_catalog_only_query_without_fake_release_id() -> None:
    apple = CoverArtImage(
        image_id=9,
        image_url="https://is1-ssl.mzstatic.com/image/thumb/Music/cover/1200x1200bb.jpg",
        thumbnail_urls=(
            ("100", "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Artist · Album",
        provider_name="Apple iTunes",
        provider_url="https://music.apple.com/us/album/album/9",
    )

    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            raise AssertionError("catalog-only discovery must not call exact-release lookup")

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            return (apple,)

    discovery = ArtworkDiscoveryService(Gateway(), None, catalog_gateways=(Catalog(),)).discover(
        None,
        artist="Artist",
        album="Album",
        title=None,
        context_id="candidate:no-release",
    )

    assert discovery.release is None
    assert discovery.context_id == "candidate:no-release"
    assert discovery.candidates[0].image.provider_name == "Apple iTunes"


def test_original_release_artwork_outranks_larger_current_plex_compilation_art() -> None:
    release_id = "c3d5afa8-5185-4cf6-a1fa-d0bf54efe441"
    original = CoverArtImage(
        image_id=1,
        image_url="https://coverartarchive.org/release/original/front",
        thumbnail_urls=(("500", "https://coverartarchive.org/release/original/front-500"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Original album",
    )
    compilation = CoverArtImage(
        image_id=2,
        image_url="https://plex.invalid/library/metadata/2/thumb",
        thumbnail_urls=(("1200", "https://plex.invalid/library/metadata/2/thumb/1200"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Current Plex compilation",
        provider_key="plex",
        provider_name="Plex current album",
    )

    class Gateway:
        def release(self, requested_release_id: str) -> CoverArtRelease:
            assert requested_release_id == release_id
            return CoverArtRelease(
                release_id=release_id,
                images=(original,),
                retrieved_at=datetime(2026, 9, 2, tzinfo=UTC),
                from_cache=False,
            )

    class PlexContext:
        provider_name = "Plex current album"

        def search_context(
            self,
            *,
            source_path: object,
            artist: str,
            album: str | None,
            title: str | None,
        ) -> tuple[CoverArtImage, ...]:
            del source_path, artist, album, title
            return (compilation,)

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        contextual_gateways=(PlexContext(),),  # type: ignore[arg-type]
    ).discover(
        release_id,
        artist="Artist",
        album="Original Album",
        title="Track",
        context_id="original-release-artwork",
        source_path=Path("track.mp3"),
        load_previews=False,
    )

    assert [candidate.image.provider_key for candidate in discovery.candidates[:2]] == [
        "coverartarchive",
        "plex",
    ]


def test_discovery_deep_searches_release_group_editions_after_standard_sources_have_no_match() -> (
    None
):
    selected_id = "04c63015-4560-431d-99c7-0df51367cec6"
    sibling_id = "89c8a463-c899-4905-aa5d-b522e82b644b"
    group_id = "1f94530c-4206-3c2f-a3e8-8f9bed86590e"
    sibling_image = CoverArtImage(
        image_id=1991,
        image_url=f"https://coverartarchive.org/release/{sibling_id}/front",
        thumbnail_urls=(("1200", f"https://coverartarchive.org/release/{sibling_id}/front-1200"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="We Can't Dance",
    )

    class Gateway:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def release(self, release_id: str) -> CoverArtRelease:
            self.calls.append(release_id)
            return CoverArtRelease(
                release_id=release_id,
                images=(sibling_image,) if release_id == sibling_id else (),
                retrieved_at=datetime(2026, 8, 10, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            assert (artist, album, title) == ("Genesis", "We Can't Dance", "I Can't Dance")
            return ()

    class ReleaseGroups:
        provider_name = "MusicBrainz release-group editions"

        def release_ids(self, release_group_id: str, *, limit: int) -> tuple[str, ...]:
            assert release_group_id == group_id
            assert limit == 8
            return (selected_id, sibling_id)

    class Images:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            return ArtworkImageBytes(url, "image/jpeg", b"image", 1_200, 1_200)

    gateway = Gateway()
    discovery = ArtworkDiscoveryService(
        gateway,
        Images(),
        catalog_gateways=(Catalog(),),
        release_group_gateway=ReleaseGroups(),
    ).discover(
        selected_id,
        artist="Genesis",
        album="We Can't Dance",
        title="I Can't Dance",
        context_id="genesis-candidate",
        release_group_id=group_id,
    )

    assert gateway.calls == [selected_id, sibling_id]
    assert [candidate.image.image_id for candidate in discovery.candidates] == [1991]
    assert any(
        outcome.source == "MusicBrainz release-group covers" and outcome.state == "succeeded"
        for outcome in discovery.source_outcomes
    )


def test_discovery_resolves_exact_album_group_when_catalog_has_only_compilation_art() -> None:
    release_group_id = "967b5e80-3700-3934-8182-028820926df2"
    release_id = "3cb3bdb4-412c-463c-a66b-0f21b84bce52"
    image = CoverArtImage(
        image_id=1997,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(("1200", f"https://coverartarchive.org/release/{release_id}/front-1200"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Abrasive",
    )

    class Gateway:
        def release(self, requested_release_id: str) -> CoverArtRelease:
            assert requested_release_id == release_id
            return CoverArtRelease(
                release_id=release_id,
                images=(image,),
                retrieved_at=datetime(2026, 8, 16, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            assert (artist, album, title) == ("Puddle of Mudd", "Abrasive", "Abrasive")
            return ()

    class ReleaseGroups:
        provider_name = "MusicBrainz release-group editions"

        def search_release_group_ids(
            self, *, artist: str, album: str, limit: int
        ) -> tuple[str, ...]:
            assert (artist, album, limit) == ("Puddle of Mudd", "Abrasive", 3)
            return (release_group_id,)

        def release_ids(self, requested_group_id: str, *, limit: int) -> tuple[str, ...]:
            assert (requested_group_id, limit) == (release_group_id, 8)
            return (release_id,)

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        release_group_gateway=ReleaseGroups(),
    ).discover(
        None,
        artist="Puddle of Mudd",
        album="Abrasive",
        title="Abrasive",
        context_id="puddle-of-mudd-abrasive",
        load_previews=False,
    )

    assert [candidate.image.image_id for candidate in discovery.candidates] == [1997]
    assert any(
        outcome.source == "MusicBrainz album match" and outcome.state == "succeeded"
        for outcome in discovery.source_outcomes
    )
    assert any(
        outcome.source == "MusicBrainz release-group covers" and outcome.state == "succeeded"
        for outcome in discovery.source_outcomes
    )


def test_discovery_uses_exact_linked_release_after_caa_and_apple_have_no_artwork() -> None:
    release_id = "ef5df44c-0808-4a80-9426-7765d9eb2057"
    discogs_image = CoverArtImage(
        image_id=348160800,
        image_url="https://i.discogs.com/signed/rs:fit/h:600/cover.jpeg",
        thumbnail_urls=(("150", "https://i.discogs.com/signed/rs:fit/h:150/cover.jpeg"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="The Blend · Anytime Delight",
        provider_key="discogs",
        provider_name="Discogs",
        provider_url="https://www.discogs.com/release/3481608-The-Blend-Anytime-Delight",
    )

    class Gateway:
        def release(self, requested_release_id: str) -> CoverArtRelease:
            return CoverArtRelease(
                release_id=requested_release_id,
                images=(),
                retrieved_at=datetime(2026, 8, 15, tzinfo=UTC),
                from_cache=False,
            )

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            assert (artist, album, title) == ("The Blend", "Anytime Delight", "The Prize")
            return ()

    class LinkedRelease:
        provider_name = "Discogs linked release"

        def release_artwork(self, requested_release_id: str) -> tuple[CoverArtImage, ...]:
            assert requested_release_id == release_id
            return (discogs_image,)

    discovery = ArtworkDiscoveryService(
        Gateway(),
        None,
        catalog_gateways=(Catalog(),),
        linked_release_gateways=(LinkedRelease(),),
    ).discover(
        release_id,
        artist="The Blend",
        album="Anytime Delight",
        title="The Prize",
        context_id="the-blend-the-prize",
    )

    assert [candidate.image.provider_key for candidate in discovery.candidates] == ["discogs"]
    assert any(
        outcome.source == "Discogs linked release" and outcome.state == "succeeded"
        for outcome in discovery.source_outcomes
    )


def test_discovery_can_retain_provider_results_without_downloading_previews() -> None:
    release_id = "ef5df44c-0808-4a80-9426-7765d9eb2057"
    image = CoverArtImage(
        image_id=1,
        image_url=f"https://coverartarchive.org/release/{release_id}/front",
        thumbnail_urls=(("500", f"https://coverartarchive.org/release/{release_id}/front-500"),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Anytime Delight",
    )

    class Gateway:
        def release(self, requested_release_id: str) -> CoverArtRelease:
            return CoverArtRelease(
                release_id=requested_release_id,
                images=(image,),
                retrieved_at=datetime(2026, 8, 15, tzinfo=UTC),
                from_cache=False,
            )

    class Images:
        def fetch(self, _url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            del maximum_bytes
            raise AssertionError("Process Selected must retain metadata without preview downloads")

    discovery = ArtworkDiscoveryService(Gateway(), Images()).discover(  # type: ignore[arg-type]
        release_id,
        context_id="candidate",
        load_previews=False,
    )

    assert [candidate.image.image_id for candidate in discovery.candidates] == [1]
    assert discovery.candidates[0].thumbnail is None


def test_provider_failures_are_sanitized_and_missing_image_client_fails_closed() -> None:
    class Gateway:
        def release(self, _release_id: str) -> CoverArtRelease:
            raise OSError("provider details must not escape")

    class Catalog:
        provider_name = "Apple iTunes"

        def search(
            self, *, artist: str, album: str | None, title: str | None
        ) -> tuple[CoverArtImage, ...]:
            raise RuntimeError("catalog details must not escape")

    service = ArtworkDiscoveryService(Gateway(), None, catalog_gateways=(Catalog(),))
    discovery = service.discover(
        "76df3287-6cda-33eb-8e9a-044b5e15ffdd",
        artist="Artist",
        album="Album",
        context_id="candidate:failed-sources",
    )

    assert discovery.candidates == ()
    assert [outcome.state for outcome in discovery.source_outcomes] == ["failed", "failed"]
    assert all("details" not in outcome.summary for outcome in discovery.source_outcomes)
    contextless = ArtworkDiscovery(release=None, candidates=(), context_id=None)
    with pytest.raises(ValueError, match="no immutable context"):
        _ = contextless.identity

    image = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/download/release/front.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=None)
    unavailable = ArtworkDiscovery(
        release=None,
        candidates=(candidate,),
        context_id="candidate:no-client",
    )
    with pytest.raises(RuntimeError, match="unavailable for this provider"):
        service.fetch_full_resolution(unavailable, candidate)
