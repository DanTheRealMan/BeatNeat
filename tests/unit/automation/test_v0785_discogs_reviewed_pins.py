"""0.7.85: reviewed Discogs pins whose SHA-256 names the reviewer's own download.

Example: ``artwork.cover_only.preview`` refused all 15 reviewed Discogs pins
("The downloaded cover does not match the reviewed artwork SHA-256 (also after a fresh, uncached
download)"). The pins were the full-size signed Discogs URLs of ``artwork.discover``'s
pin_target, each with the SHA-256 of the bytes the reviewer downloaded (Python's urllib: no
Accept header); Discogs' image proxy answers the same signed URL with other bytes by the Accept
header, and the tool's request accepts WebP. Cover Art Archive, Deezer and Apple pins worked.

Now the same signed URL is fetched again with a reviewer's Accept headers; when one of them
returns exactly the reviewed bytes and the tool's download is pixel-equivalent to them, the pin
is accepted (``discogs_same_url_variant``) in ``artwork.cover_only``, Full Auto's
``artwork_choices`` (and so a tranche's cover pins); ``artwork.discover`` reports each
candidate's perceptual hash and preview SHA-256. A fake Discogs serves different bytes per
Accept header; no network.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _approve_kept_album,
    _cover,
    _full_auto,
    _use_artwork,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _artwork_perceptual_hash
from beatneat.config import UserSettings
from beatneat.providers.artwork import DEFAULT_IMAGE_ACCEPT, ArtworkImageClient
from beatneat.providers.artwork_policy import DEEZER_IMAGE_POLICY, DISCOGS_IMAGE_POLICY
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.discogs_images import discogs_signed_image_url
from beatneat.providers.http import HttpRequest, HttpResponse, RateLimiter

_KEY = "czM6Ly9kaXNjb2dzLWRhdGFiYXNl/LWltYWdlcy9SLTEwMzE4NTcx/LTE1MDAwMDAwMDAuanBlZw.jpeg"
_FULL = f"https://i.discogs.com/sQu4VAlN4JIEq/rs:fit/g:sm/q:90/h:600/w:600/{_KEY}"
_DEEZER = "https://cdn-images.dzcdn.net/images/cover/0123456789abcdef/1000x1000-000000-80-0-0.jpg"


def _picture(color: str = "navy", size: int = 600) -> Image.Image:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size // 2, size), fill=color)
    draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="orange")
    return image


def _encode(image: Image.Image, fmt: str, **options: Any) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=fmt, **options)
    return buffer.getvalue()


_PICTURE = _picture()
# The reviewer's plain download (no Accept header): a JPEG.
_REVIEWED = _encode(_PICTURE, "JPEG", quality=90)
# The tool's request (Accept includes image/webp): the same picture as WebP.
_TOOLS = _encode(_PICTURE, "WEBP", quality=80)
# Another client's request: the same picture at another JPEG quality.
_OTHER_JPEG = _encode(_PICTURE, "JPEG", quality=60)
_REVIEWED_SHA = hashlib.sha256(_REVIEWED).hexdigest()


class _DiscogsProxy:
    """Discogs' image proxy: one signed URL, other bytes by the request's Accept header."""

    def __init__(self, *, reviewer: bytes = _REVIEWED, exact: bool = False) -> None:
        self.reviewer = reviewer
        self.exact = exact
        self.requests: list[tuple[str, str | None]] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        accept = request.headers.get("Accept")
        self.requests.append((request.url, accept))
        if self.exact or accept is None or accept == "*/*":
            body, kind = self.reviewer, "image/jpeg"
        elif "image/webp" in accept:
            body, kind = _TOOLS, "image/webp"
        else:
            body, kind = _OTHER_JPEG, "image/jpeg"
        return HttpResponse(
            status=200, headers={"content-type": kind}, body=body, final_url=request.url
        )


def _client(transport: Any, policy: Any = DISCOGS_IMAGE_POLICY) -> ArtworkImageClient:
    return ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100.0),
        url_policy=policy,
    )


def _discogs_image(url: str = _FULL) -> CoverArtImage:
    return CoverArtImage(
        image_id=10_318_571,
        image_url=url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Roy Orbison · Pretty Paper / Beautiful Dreamer",
        provider_key="discogs",
        provider_name="Discogs",
    )


class _Discovery(ArtworkDiscoveryService):
    """The real image retrieval; discovery offers the Discogs image (no preview)."""

    def __init__(self, clients: dict[str, ArtworkImageClient], offered: tuple[Any, ...]) -> None:
        super().__init__(Mock(), None, provider_image_clients=clients)
        self.offered = offered

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:  # type: ignore[override]
        return ArtworkDiscovery(
            release=None,
            candidates=tuple(
                ArtworkCandidate(image=image, thumbnail=None) for image in self.offered
            ),
            context_id=str(kwargs["context_id"]),
        )


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0785-discogs")


def _enable(service: AutomationService, seeded: Any, **extra: Any) -> None:
    service.update_settings(
        {"embed_artwork": True, "backup_directory": str(seeded.backup_directory), **extra}
    )


def test_the_fake_proxy_serves_other_bytes_of_one_picture() -> None:
    assert discogs_signed_image_url(_FULL) is True
    assert len({_REVIEWED, _TOOLS, _OTHER_JPEG}) == 3
    hashes = {_artwork_perceptual_hash(data) for data in (_REVIEWED, _TOOLS, _OTHER_JPEG)}
    assert None not in hashes
    assert UserSettings().reviewed_cover_discogs_same_url is True


def test_a_cover_only_write_accepts_the_reviewers_bytes_of_the_same_discogs_url(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = _DiscogsProxy()
    _use_artwork(monkeypatch, _Discovery({"discogs": _client(proxy)}, ()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded)
        preview = service.preview_cover_only(
            seeded.source_path, image_url=_FULL, sha256=_REVIEWED_SHA
        )
        executed = service.execute_cover_only(
            seeded.source_path,
            confirmation_id=str(preview["confirmation_id"]),
            synchronize_plex=False,
        )
    finally:
        service.close()
    assert preview["reviewed_cover_match"] == "discogs_same_url_variant"
    assert executed["cover_only"] is True
    # The tool asked with its own Accept header, then as a reviewer's client asks.
    accepts = [accept for _url, accept in proxy.requests]
    assert DEFAULT_IMAGE_ACCEPT in accepts and None in accepts


def test_full_auto_accepts_a_reviewed_discogs_pin_of_the_same_url(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No discovery offers the image (a discovered image of the same id is embedded without
    the pin's SHA-256): the reviewed URL is fetched and checked against the pin."""

    proxy = _DiscogsProxy()
    _use_artwork(monkeypatch, _Discovery({"discogs": _client(proxy)}, ()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "discogs",
                "image_id": 10_318_571,
                "image_url": _FULL,
                "sha256": _REVIEWED_SHA,
            },
        )
    finally:
        service.close()
    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_cover_match"] == "discogs_same_url_variant"
    # The preview's prefetch accepted and stored it the same way.
    prefetch = run["preview"]["reviewed_cover_store"]["items"][0]
    assert prefetch["status"] == "stored" and prefetch["match"] == "discogs_same_url_variant"
    embedded = _cover(item, seeded)
    assert embedded is not None
    # The embedded cover is the reviewed picture.
    reviewed_hash = _artwork_perceptual_hash(_REVIEWED)
    embedded_hash = _artwork_perceptual_hash(embedded)
    assert reviewed_hash is not None and embedded_hash is not None
    assert bin(int(reviewed_hash, 16) ^ int(embedded_hash, 16)).count("1") <= 8


def test_another_picture_at_the_reviewers_accept_header_is_refused(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewed SHA-256 reproduced from the same URL, but the tool's download is another
    picture: no perceptual match, no cover."""

    other = _encode(_picture("darkgreen").rotate(90), "JPEG", quality=90)
    proxy = _DiscogsProxy(reviewer=other)
    _use_artwork(monkeypatch, _Discovery({"discogs": _client(proxy)}, ()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded)
        with pytest.raises(ValueError, match="does not match the reviewed artwork SHA-256"):
            service.preview_cover_only(
                seeded.source_path,
                image_url=_FULL,
                sha256=hashlib.sha256(other).hexdigest(),
            )
    finally:
        service.close()


def test_without_the_setting_or_a_reproduced_hash_the_pin_is_refused(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = _DiscogsProxy()
    _use_artwork(monkeypatch, _Discovery({"discogs": _client(proxy)}, ()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded, reviewed_cover_discogs_same_url=False)
        with pytest.raises(ValueError, match="does not match the reviewed artwork SHA-256"):
            service.preview_cover_only(seeded.source_path, image_url=_FULL, sha256=_REVIEWED_SHA)
        _enable(service, seeded, reviewed_cover_discogs_same_url=True)
        # A SHA-256 no Accept header reproduces (the reviewer's bytes are unknown).
        with pytest.raises(ValueError, match="does not match the reviewed artwork SHA-256"):
            service.preview_cover_only(seeded.source_path, image_url=_FULL, sha256="ab" * 32)
        # The caller's perceptual hash of the viewed image still answers on its own.
        viewed = _artwork_perceptual_hash(_REVIEWED)
        preview = service.preview_cover_only(
            seeded.source_path, image_url=_FULL, sha256="ab" * 32, perceptual_hash=viewed
        )
        assert preview["reviewed_cover_match"] == "viewed_perceptual_hash"
    finally:
        service.close()


def test_only_a_signed_discogs_url_is_fetched_as_a_reviewer(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Deezer URL that varies its bytes the same way is refused as before (the variants are
    a Discogs image proxy's)."""

    proxy = _DiscogsProxy()
    _use_artwork(monkeypatch, _Discovery({"deezer": _client(proxy, DEEZER_IMAGE_POLICY)}, ()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded)
        with pytest.raises(ValueError, match="does not match the reviewed artwork SHA-256"):
            service.preview_cover_only(seeded.source_path, image_url=_DEEZER, sha256=_REVIEWED_SHA)
    finally:
        service.close()
    assert all(accept == DEFAULT_IMAGE_ACCEPT for _url, accept in proxy.requests)


def test_a_variant_request_neither_reads_nor_fills_the_memory_cache() -> None:
    from beatneat.providers.artwork import ArtworkImageMemoryCache

    proxy = _DiscogsProxy()
    cache = ArtworkImageMemoryCache()
    client = ArtworkImageClient(
        transport=proxy,
        rate_limiter=RateLimiter(requests_per_second=100.0),
        url_policy=DISCOGS_IMAGE_POLICY,
        memory_cache=cache,
    )
    tools = client.fetch(_FULL, maximum_bytes=5_000_000)
    reviewers = client.fetch(_FULL, maximum_bytes=5_000_000, accept=None)
    again = client.fetch(_FULL, maximum_bytes=5_000_000)
    assert tools.data == _TOOLS and again.data == _TOOLS
    assert reviewers.data == _REVIEWED
    # The second default request came from the cache; the variant went to the proxy.
    assert [accept for _url, accept in proxy.requests] == [DEFAULT_IMAGE_ACCEPT, None]


def test_artwork_discover_reports_each_candidates_perceptual_hash_and_preview_sha() -> None:
    from beatneat.automation.service import _artwork_pin_target
    from beatneat.providers.artwork import validate_artwork_bytes

    thumbnail_url = _FULL.replace("q:90/h:600/w:600", "q:40/h:150/w:150").replace(
        "sQu4VAlN4JIEq", "AbCd"
    )
    thumb = _encode(_PICTURE.resize((150, 150)), "JPEG", quality=40)
    preview = validate_artwork_bytes(
        url=thumbnail_url, content_type="image/jpeg", data=thumb, final_url=thumbnail_url
    )
    hashed = _artwork_perceptual_hash(thumb)
    facts = _artwork_pin_target(
        ArtworkCandidate(image=_discogs_image(), thumbnail=preview), hashed, 300
    )
    assert facts["preview_is_thumbnail"] is True
    assert facts["preview_sha256"] == hashlib.sha256(thumb).hexdigest()
    assert facts["perceptual_hash"] == hashed
    target = facts["pin_target"]
    assert target["image_url"] == _FULL and target["sha256"] is None
    assert target["perceptual_hash"] == hashed
    assert target["perceptual_hash_of"] == "preview_thumbnail"
    # The thumbnail's difference hash is the full image's within the pixel tolerance.
    full_hash = _artwork_perceptual_hash(_TOOLS)
    assert hashed is not None and full_hash is not None
    assert bin(int(hashed, 16) ^ int(full_hash, 16)).count("1") <= 8


@pytest.mark.parametrize("exact", [False, True])
def test_a_tranche_cover_pin_of_the_same_discogs_url_is_embedded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exact: bool
) -> None:
    from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

    import beatneat.automation.service as automation_module

    library = Library(tmp_path, monkeypatch, "tranche-discogs")
    try:
        before = _cover({}, library.seeded)
        proxy = _DiscogsProxy(exact=exact)
        monkeypatch.setattr(
            automation_module,
            "create_artwork_discovery_service",
            lambda *_a, **_k: _Discovery({"discogs": _client(proxy)}, ()),
        )
        library.service.update_settings({"tranche_pilot_size": 0})
        items = [
            {
                "path": str(library.paths[0]),
                "decision": "candidate",
                "release_id": RELEASE,
                "note": "The first release; its Discogs cover viewed.",
                "cover": {
                    "provider_key": "discogs",
                    "image_id": 10_318_571,
                    "image_url": _FULL,
                    "sha256": _REVIEWED_SHA,
                },
            }
        ]
        result = library.run(items)
    finally:
        library.close()
    item = result["items"][0]
    assert item["state"] == "written", item
    full_auto = item["detail"]["full_auto"]
    saved = _cover(full_auto, library.seeded)
    if not exact:
        assert saved == before
        assert full_auto["artwork_embedded"] is False
        assert full_auto["artwork_choice_not_applied"] is True
        assert result["receipt"]["attention"]
        assert any(accept is None or accept == "*/*" for _, accept in proxy.requests)
        return
    assert full_auto["artwork_embedded"] is True, full_auto
    assert saved == _REVIEWED
    assert not [
        entry
        for entry in result["receipt"]["attention"]
        if "full_auto_artwork_retry" in entry["reasons"]
    ]
