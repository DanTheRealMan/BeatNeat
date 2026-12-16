"""0.7.83: a reviewed cover that is a thumbnail is never embedded.

0.7.86 : the minimum is the preferred minimum and, by default
(``reviewed_cover_below_minimum`` ``allow_when_no_larger``), a smaller cover is embedded when no
larger one was offered; these tests pin ``refuse``, the 0.7.83 behaviour they describe
(``test_v0786_cover_size_rule.py`` tests the new default).

Example: a reviewer pinned Discogs ``uri150`` thumbnails (150 x 150, JPEG quality
40, ``https://i.discogs.com/.../rs:fit/g:sm/q:40/h:150/w:150/...``) as album covers for 58
tracks, and Full Auto would have embedded them. Now a reviewed cover under
``reviewed_cover_min_pixels`` (default 300) on its short side is refused by Full Auto, a held
track's cover, a cover retry and ``artwork.cover_only`` (``reviewed_cover_too_small``,
attention); a Discogs thumbnail is replaced by its release's full image when a discovery offered
it; and ``artwork.discover`` names the full-size image as the pin target.

Synthetic sandbox (UAT seed), fake image clients; no network.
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
from tests.unit.automation.test_v0765_held_track_covers import _hold, _run
from tests.unit.automation.test_v0765_reviewed_cover_repair import _bytes, _ImageClient

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService, _artwork_pin_target
from beatneat.config import UserSettings
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.discogs_images import discogs_image_key, discogs_thumbnail_url

# The two renditions the Discogs API names for one image (the encoded key split over segments).
_KEY = "czM6Ly9kaXNjb2dzLWRhdGFiYXNl/LWltYWdlcy9SLTEyMzQ1Ni0x/MjM0NTY3OC5qcGVn.jpeg"
_THUMB = f"https://i.discogs.com/AbCdEf123/rs:fit/g:sm/q:40/h:150/w:150/{_KEY}"
_FULL = f"https://i.discogs.com/ZyXwVu987/rs:fit/g:sm/q:90/h:600/w:600/{_KEY}"
_OTHER_FULL = (
    "https://i.discogs.com/QqQq/rs:fit/g:sm/q:90/h:600/w:600/"
    "czM6Ly9kaXNjb2dzLWRhdGFiYXNlLWltYWdlcy9SLTk5OS0x.jpeg"
)
_THUMBOR_THUMB = (
    "https://i.discogs.com/abc=/fit-in/150x150/filters:strip_icc():format(jpeg):mode_rgb():"
    "quality(40)/discogs-images/R-123456-1234567890.jpeg.jpg"
)
_THUMBOR_FULL = (
    "https://i.discogs.com/def=/fit-in/600x600/filters:strip_icc():format(jpeg):mode_rgb():"
    "quality(90)/discogs-images/R-123456-1234567890.jpeg.jpg"
)
_RELEASE_IMAGE_ID = 123_456 * 100


def _picture(size: int, color: str = "navy") -> bytes:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size // 2, size), fill=color)
    draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="orange")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


_SMALL = _picture(150)
_LARGE = _picture(600)
_SMALL_SHA = hashlib.sha256(_SMALL).hexdigest()
_LARGE_SHA = hashlib.sha256(_LARGE).hexdigest()


def _discogs_image(url: str, image_id: int = _RELEASE_IMAGE_ID) -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=url,
        thumbnail_urls=(("150", _THUMB), ("600", url)),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic Artist · Synthetic Single",
        provider_key="discogs",
        provider_name="Discogs",
    )


class _DiscogsDiscovery(ArtworkDiscoveryService):
    """The real image retrieval; discovery offers the given Discogs images (no preview)."""

    def __init__(self, offered: tuple[CoverArtImage, ...], client: _ImageClient) -> None:
        super().__init__(Mock(), None, provider_image_clients={"discogs": client})
        self.offered = offered

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:  # type: ignore[override]
        return ArtworkDiscovery(
            release=None,
            candidates=tuple(
                ArtworkCandidate(image=image, thumbnail=None) for image in self.offered
            ),
            context_id=str(kwargs["context_id"]),
        )


def _discover_all(service: AutomationService, path: Path) -> list[dict[str, Any]]:
    """A pre-review: every current candidate's discovery (the approved one among them)."""

    return [
        service.discover_artwork(path, str(item["id"]))
        for item in service.list_candidates(path)["items"]
    ]


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0783-covers")


# ---- Discogs renditions -------------------------------------------------------------------------


def test_discogs_thumbnails_are_recognised_and_matched_to_their_full_image() -> None:
    assert discogs_thumbnail_url(_THUMB) is True
    assert discogs_thumbnail_url(_THUMBOR_THUMB) is True
    assert discogs_thumbnail_url(_FULL) is False
    assert discogs_thumbnail_url(_THUMBOR_FULL) is False
    assert discogs_thumbnail_url("https://coverartarchive.org/release/x/1-250.jpg") is False
    assert discogs_thumbnail_url(None) is False
    assert discogs_image_key(_THUMB) == discogs_image_key(_FULL) is not None
    assert discogs_image_key(_THUMBOR_THUMB) == discogs_image_key(_THUMBOR_FULL)
    assert discogs_image_key(_THUMBOR_FULL) == "R-123456-1234567890"
    assert discogs_image_key(_OTHER_FULL) != discogs_image_key(_FULL)
    assert discogs_image_key("http://i.discogs.com/a/rs:fit/x.jpeg") is None
    assert discogs_image_key("https://example.com/a/rs:fit/x.jpeg") is None


def test_the_reviewed_cover_minimum_is_a_setting() -> None:
    assert UserSettings().reviewed_cover_min_pixels == 300
    assert UserSettings().reviewed_cover_discogs_full_size is True
    with pytest.raises(ValueError):
        UserSettings(reviewed_cover_min_pixels=-1)


# ---- Full Auto ----------------------------------------------------------------------------------


def test_full_auto_refuses_a_reviewed_thumbnail_and_keeps_the_current_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = read_media_embedded_front_cover(seeded.source_path)
    assert before is not None
    client = _ImageClient({_THUMB: _SMALL})
    _use_artwork(monkeypatch, _DiscogsDiscovery((), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "discogs",
                "image_id": 4242,
                "image_url": _THUMB,
                "sha256": _SMALL_SHA,
            },
            reviewed_cover_below_minimum="refuse",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_cover_too_small"
    assert item["artwork_reviewed_cover_too_small"] == {
        "width": 150,
        "height": 150,
        "minimum": 300,
    }
    assert item["requires_attention"] is True
    assert "cover_retry_pending" not in item  # the same thumbnail again would be futile
    assert any("Discogs thumbnail" in warning for warning in item["warnings"])
    assert _cover(item, seeded) == before.data
    # The preview's prefetch already says so.
    prefetch = run["preview"]["reviewed_cover_store"]["items"][0]
    assert prefetch["reason"] == "reviewed_cover_too_small"


def test_a_discogs_thumbnail_pin_takes_its_releases_full_image(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_THUMB: _SMALL, _FULL: _LARGE})
    _use_artwork(monkeypatch, _DiscogsDiscovery((_discogs_image(_FULL),), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        # The pre-review's discovery offered the release's images (the full uri); the pin names
        # the thumbnail and an image id the discovery does not know.
        offered = _discover_all(service, seeded.source_path)
        assert offered[0]["candidates"][0]["pin_target"]["image_url"] == _FULL
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "discogs",
                "image_id": 4242,
                "image_url": _THUMB,
                "sha256": _SMALL_SHA,
            },
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "discogs_full_size"
    embedded = _cover(item, seeded)
    assert embedded is not None
    with Image.open(BytesIO(embedded)) as picture:
        assert picture.size == (600, 600)


def test_a_reviewer_url_of_a_discogs_thumbnail_takes_the_full_image(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_THUMB: _SMALL, _FULL: _LARGE})
    _use_artwork(monkeypatch, _DiscogsDiscovery((_discogs_image(_FULL),), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        _discover_all(service, seeded.source_path)
        run = _full_auto(service, seeded, monkeypatch, {"image_url": _THUMB, "sha256": _SMALL_SHA})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "discogs_full_size"
    assert item["artwork_choice_image"]["url"] == _FULL
    assert _THUMB not in [url for url, _cached in client.requests]
    assert run["preview"]["reviewed_cover_store"]["items"][0]["status"] == "discogs_full_size"


def test_with_no_minimum_the_thumbnail_is_embedded_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_THUMB: _SMALL})
    _use_artwork(monkeypatch, _DiscogsDiscovery((), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "discogs",
                "image_id": 4242,
                "image_url": _THUMB,
                "sha256": _SMALL_SHA,
            },
            reviewed_cover_min_pixels=0,
            reviewed_cover_discogs_full_size=False,
        )
    finally:
        service.close()

    assert run["item"]["artwork_embedded"] is True, run["item"]["warnings"]


def test_a_held_tracks_reviewed_thumbnail_is_not_embedded(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = read_media_embedded_front_cover(seeded.source_path)
    assert before is not None
    client = _ImageClient({_FULL: _SMALL})
    _use_artwork(monkeypatch, _DiscogsDiscovery((_discogs_image(_FULL),), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _hold(service, monkeypatch, "manual_release_review")
        run = _run(
            service,
            seeded,
            monkeypatch,
            {"provider_key": "discogs", "image_id": _RELEASE_IMAGE_ID},
            reviewed_cover_below_minimum="refuse",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["outcome"] == "manual_release_review"
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_cover_too_small"
    assert item["requires_attention"] is True
    assert read_media_embedded_front_cover(seeded.source_path) == before


# ---- artwork.cover_only -------------------------------------------------------------------------


def test_a_cover_only_write_refuses_a_thumbnail(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_THUMB: _SMALL})
    _use_artwork(monkeypatch, _DiscogsDiscovery((), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "reviewed_cover_below_minimum": "refuse",
            }
        )
        with pytest.raises(ValueError, match="below your preferred minimum"):
            service.preview_cover_only(seeded.source_path, image_url=_THUMB, sha256=_SMALL_SHA)
        with pytest.raises(ValueError, match="below your preferred minimum"):
            service.invoke(
                "artwork.cover_only.preview",
                {
                    "path": str(seeded.source_path),
                    "provider_key": "discogs",
                    "image_id": 4242,
                    "image_url": _THUMB,
                    "sha256": _SMALL_SHA,
                },
            )
        service.update_settings({"reviewed_cover_min_pixels": 100})
        preview = service.preview_cover_only(
            seeded.source_path, image_url=_THUMB, sha256=_SMALL_SHA
        )
    finally:
        service.close()
    assert preview["selected_width"] == 150


# ---- artwork.discover ---------------------------------------------------------------------------


def test_the_discovery_names_the_full_image_as_the_pin_target() -> None:
    full_preview = _bytes(_FULL, _LARGE)
    thumb_preview = _bytes(_THUMB, _SMALL)
    image = _discogs_image(_FULL)

    facts = _artwork_pin_target(ArtworkCandidate(image=image, thumbnail=full_preview), None, 300)
    assert facts["preview_is_thumbnail"] is False
    assert facts["pin_target"] == {
        "provider_key": "discogs",
        "image_id": _RELEASE_IMAGE_ID,
        "image_url": _FULL,
        "full_size": True,
        "sha256": _LARGE_SHA,
        "perceptual_hash": None,
        "perceptual_hash_of": None,  # 0.7.85
        "short_side": 600,
        "below_reviewed_cover_minimum": False,
        "below_preferred_size": False,
    }
    # The full image could not be previewed; the thumbnail was shown instead.
    facts = _artwork_pin_target(
        ArtworkCandidate(image=image, thumbnail=thumb_preview), "ab" * 8, 300
    )
    assert facts["preview_is_thumbnail"] is True
    assert facts["pin_target"]["image_url"] == _FULL
    assert facts["pin_target"]["sha256"] is None  # the preview's bytes are not the cover's
    # 0.7.85: the thumbnail's perceptual hash binds the picture (not the bytes) of the image.
    assert facts["pin_target"]["perceptual_hash"] == "ab" * 8
    assert facts["pin_target"]["perceptual_hash_of"] == "preview_thumbnail"
    assert facts["pin_target"]["short_side"] is None
    assert "pin pin_target" in facts["preview_note"]
    # A store image previewed at its own address that is under the minimum says so.
    small = CoverArtImage(
        image_id=9,
        image_url=_THUMB,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key="discogs",
    )
    facts = _artwork_pin_target(ArtworkCandidate(image=small, thumbnail=thumb_preview), None, 300)
    assert facts["pin_target"]["full_size"] is False
    assert facts["pin_target"]["below_reviewed_cover_minimum"] is True
    # A Cover Art Archive original previewed at its 1200 rendition: the rendition viewed is pinned.
    original = "https://coverartarchive.org/release/2a79b775-3b8f-46a0-aaad-007075363344/7.jpg"
    rendition = original.replace("/7.jpg", "/7-1200.jpg")
    caa = CoverArtImage(
        image_id=7,
        image_url=original,
        thumbnail_urls=(("1200", rendition),),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    facts = _artwork_pin_target(
        ArtworkCandidate(image=caa, thumbnail=_bytes(rendition, _LARGE)), "cd" * 8, 300
    )
    assert facts["preview_is_thumbnail"] is False
    assert facts["pin_target"]["image_url"] == rendition
    assert facts["pin_target"]["sha256"] == _LARGE_SHA
    assert facts["pin_target"]["perceptual_hash"] == "cd" * 8
    # ... but its 250 rendition is a thumbnail under the minimum: the original is the target.
    small_rendition = original.replace("/7.jpg", "/7-250.jpg")
    facts = _artwork_pin_target(
        ArtworkCandidate(image=caa, thumbnail=_bytes(small_rendition, _SMALL)), None, 300
    )
    assert facts["preview_is_thumbnail"] is True
    assert facts["pin_target"]["image_url"] == original
    assert facts["pin_target"]["sha256"] is None


def test_artwork_discover_reports_pin_targets_and_guidance(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_FULL: _LARGE})
    _use_artwork(monkeypatch, _DiscogsDiscovery((_discogs_image(_FULL),), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        candidate_id = service.list_candidates(seeded.source_path)["items"][0]["id"]
        result = service.invoke(
            "artwork.discover", {"path": str(seeded.source_path), "candidate_id": candidate_id}
        )
    finally:
        service.close()
    assert "pin_target" in result["pin_guidance"]
    entry = result["candidates"][0]
    assert entry["pin_target"]["image_url"] == _FULL
    assert entry["pin_target"]["full_size"] is True
