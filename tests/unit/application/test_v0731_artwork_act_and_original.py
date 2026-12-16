"""v0.7.31 artwork: another act's store album, and an archive original that is no image.

Two cases from a cover pre-review (artwork.discover_many on researched candidates):

* Toni Basil "Mickey", album "Word of Mouth" (1981): Apple 79312483, Cowboy Mouth's "Word of
  Mouth", was recommended; the alternates were Jaco Pastorius's "Word of Mouth" (504179391) and Mike
  & the Mechanics' (937203029). The 0.7.24 another-act guard covered only candidates without
  MusicBrainz release context (reviewer-supplied values).
* Cover Art Archive release ee60da03, image 2442740197, was recommended from its decoded 500 px
  thumbnail; its original answers HTTP 500 with a 170-byte HTML page typed image/jpeg. Discovery
  decodes a preview rendition, not the original; the original is fetched when the cover is picked.

Catalog answers here are synthetic but shaped like those responses; no provider is contacted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from typing import Any

import pytest
from PIL import Image

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    recommended_artwork_candidate,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
_WORD_OF_MOUTH_RELEASE = "3f0e6a52-1111-4222-8333-944455556666"
_WORD_OF_MOUTH_GROUP = "4a1f7b63-2222-4333-8444-a55566667777"


def _store(provider: str, collection_id: int, artist: str, album: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=collection_id,
        image_url=f"https://is1-ssl.mzstatic.com/image/thumb/Music/{collection_id}/3000x3000bb.jpg",
        thumbnail_urls=(
            (
                "100",
                f"https://is1-ssl.mzstatic.com/image/thumb/Music/{collection_id}/100x100bb.jpg",
            ),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=f"{artist} \N{MIDDLE DOT} {album}",
        provider_key=provider,
        provider_name="Apple iTunes" if provider == "itunes" else "Deezer album",
        provider_url=f"https://music.example/{provider}/{collection_id}",
    )


def _archive(release_id: str, image_id: int) -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=f"https://coverartarchive.org/release/{release_id}/{image_id}.jpg",
        thumbnail_urls=(
            ("250", f"https://coverartarchive.org/release/{release_id}/{image_id}-250.jpg"),
            ("500", f"https://coverartarchive.org/release/{release_id}/{image_id}-500.jpg"),
            ("1200", f"https://coverartarchive.org/release/{release_id}/{image_id}-1200.jpg"),
        ),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )


_COWBOY_MOUTH = _store("itunes", 79312483, "Cowboy Mouth", "Word of Mouth")
_JACO = _store("itunes", 504179391, "Jaco Pastorius", "Word of Mouth")
_MECHANICS = _store("itunes", 937203029, "Mike & The Mechanics", "Word of Mouth")
_TONI_BASIL_ARCHIVE = _archive(_WORD_OF_MOUTH_RELEASE, 1234567)


class _Archive:
    def __init__(self, images: dict[str, tuple[CoverArtImage, ...]]) -> None:
        self._images = images

    def release(self, release_id: str) -> CoverArtRelease:
        return CoverArtRelease(release_id, self._images.get(release_id, ()), _NOW, False)


class _Catalog:
    def __init__(self, name: str, images: tuple[CoverArtImage, ...]) -> None:
        self.provider_name = name
        self._images = images

    def search(self, *, artist: str, album: str | None, title: str | None) -> Any:
        return self._images


def _discover(
    apple: tuple[CoverArtImage, ...],
    *,
    deezer: tuple[CoverArtImage, ...] = (),
    archive: tuple[CoverArtImage, ...] = (),
    aliases_match: Any = None,
    artist: str = "Toni Basil",
    release_context: bool = True,
) -> ArtworkDiscovery:
    service = ArtworkDiscoveryService(
        _Archive({_WORD_OF_MOUTH_RELEASE: archive}),
        None,
        catalog_gateways=(_Catalog("Apple iTunes", apple), _Catalog("Deezer album", deezer)),
        artist_aliases_match=aliases_match,
    )
    return service.discover(
        _WORD_OF_MOUTH_RELEASE if release_context else None,
        artist=artist,
        album="Word of Mouth",
        title="Mickey",
        context_id="researched-candidate",
        release_group_id=_WORD_OF_MOUTH_GROUP if release_context else None,
        release_date="1981",
        original_release_date="1981",
        load_previews=False,
    )


# ---- another act's store album -----------------------------------------------------------------


def test_toni_basil_is_never_offered_another_acts_word_of_mouth() -> None:
    discovery = _discover((_COWBOY_MOUTH, _JACO, _MECHANICS), archive=(_TONI_BASIL_ARCHIVE,))

    assert [item.image.image_id for item in discovery.candidates] == [_TONI_BASIL_ARCHIVE.image_id]
    recommended = recommended_artwork_candidate(discovery.candidates)
    assert recommended is not None and recommended.image.provider_key == "coverartarchive"


def test_without_the_acts_own_cover_nothing_is_recommended() -> None:
    discovery = _discover(
        (_COWBOY_MOUTH,), deezer=(_store("deezer", 4410, "Cowboy Mouth", "Word of Mouth"),)
    )

    assert discovery.candidates == ()
    assert recommended_artwork_candidate(discovery.candidates) is None


@pytest.mark.parametrize(
    "album_artist",
    ["Toni Basil", "TONI BASIL", "Toni Basil feat. Someone", "The Toni Basil"],
)
def test_the_acts_own_store_album_is_offered(album_artist: str) -> None:
    own = _store("itunes", 1111, album_artist, "Word of Mouth")

    discovery = _discover((_COWBOY_MOUTH, own))

    assert [item.image.image_id for item in discovery.candidates] == [1111]
    assert discovery.candidates[0].another_act is False


def test_a_musicbrainz_alias_of_the_act_is_the_same_act() -> None:
    alias = _store("itunes", 2222, "Antonia Basilotta", "Word of Mouth")

    discovery = _discover(
        (alias,),
        aliases_match=lambda album_artist, artist: (
            {album_artist, artist} == {"Antonia Basilotta", "Toni Basil"}
        ),
    )

    assert [item.image.image_id for item in discovery.candidates] == [2222]


def test_a_various_artists_candidate_or_a_compilation_album_is_not_judged() -> None:
    soundtrack = _store("itunes", 3333, "Various Artists", "Word of Mouth")
    assert [item.image.image_id for item in _discover((soundtrack,), artist="Various Artists")
            .candidates] == [3333]  # fmt: skip


def test_without_release_context_the_0724_mark_still_applies() -> None:
    discovery = _discover((_COWBOY_MOUTH,), release_context=False)

    assert [(item.image.image_id, item.another_act) for item in discovery.candidates] == [
        (_COWBOY_MOUTH.image_id, True)
    ]
    assert recommended_artwork_candidate(discovery.candidates) is None


# ---- an archive original that is no decodable image --------------------------------------------

_BROKEN_RELEASE = "ee60da03-ca92-393a-a2d3-0a9330b2d8d7"
_BROKEN = _archive(_BROKEN_RELEASE, 2442740197)


def _png(color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 64), color).save(buffer, format="PNG")
    return buffer.getvalue()


class _Images:
    """The original fails as ``failure``; every thumbnail of the image decodes."""

    def __init__(self, failure: Exception) -> None:
        self._failure = failure
        self.requested: list[str] = []

    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        self.requested.append(url)
        if url == _BROKEN.image_url:
            raise self._failure
        return ArtworkImageBytes(
            url=url,
            content_type="image/png",
            data=_png("teal"),
            width=64,
            height=64,
            final_url=url,
        )


_HTML_AS_JPEG = ProviderResponseError("Artwork media type did not match its byte signature.")


@pytest.mark.parametrize(
    "failure",
    [
        _HTML_AS_JPEG,
        ProviderHttpError("Artwork provider returned HTTP 500.", status=500, retryable=True),
        ProviderHttpError("Artwork provider returned HTTP 404.", status=404, retryable=False),
        ProviderHttpError("Artwork provider returned HTTP 410.", status=410, retryable=False),
        # 0.8.37 (part LA): a refused or rate-limited original falls back to its thumbnail too.
        ProviderHttpError("Artwork provider returned HTTP 403.", status=403, retryable=False),
        ProviderHttpError(
            "HTTP 429.", status=429, retryable=True, failure_kind="http", rate_limited=True
        ),
    ],
    ids=["html-typed-jpeg", "http-500", "http-404", "http-410", "http-403", "http-429"],
)
def test_a_broken_archive_original_is_embedded_from_its_largest_thumbnail(
    failure: Exception,
) -> None:
    images = _Images(failure)
    candidate = ArtworkCandidate(image=_BROKEN, thumbnail=None)
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")

    result = ArtworkDiscoveryService(object(), images).fetch_full_resolution(  # type: ignore[arg-type]
        discovery, candidate
    )

    largest = _BROKEN.thumbnail_urls[-1][1]
    assert images.requested == [_BROKEN.image_url, largest]
    assert result.url == _BROKEN.image_url  # provenance names the reviewed image
    assert result.final_url == largest
    assert result.data == _png("teal")


def test_another_refusal_or_another_providers_broken_original_still_fails() -> None:
    """0.8.37 (part LA): HTTP 403 and 429 now fall back (above); another client error of the
    archive (400, 401) and another provider's broken original still fail."""

    candidate = ArtworkCandidate(image=_BROKEN, thumbnail=None)
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")
    for status in (400, 401):
        refused = _Images(ProviderHttpError(f"HTTP {status}.", status=status, retryable=False))
        with pytest.raises(ProviderHttpError):
            ArtworkDiscoveryService(object(), refused).fetch_full_resolution(  # type: ignore[arg-type]
                discovery, candidate
            )
        assert refused.requested == [_BROKEN.image_url]

    store_image = _store("deezer", 4410, "Toni Basil", "Word of Mouth")
    store = ArtworkCandidate(image=store_image, thumbnail=None)
    store_discovery = ArtworkDiscovery(release=None, candidates=(store,), context_id="c")

    class _StoreImages:
        def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
            raise _HTML_AS_JPEG

    service = ArtworkDiscoveryService(
        object(),  # type: ignore[arg-type]
        None,
        provider_image_clients={"deezer": _StoreImages()},  # type: ignore[dict-item]
    )
    with pytest.raises(ProviderResponseError):
        service.fetch_full_resolution(store_discovery, store)
