"""0.7.19: a reviewed Full Auto cover survives a flaky discovery, a new candidate and a CAA 5xx.

Tranche 18: four reviewed covers failed with "The reviewed artwork is no longer offered for this
candidate" (flaky provider responses, or a new manual-values candidate ID after the pre-review)
and one full-size Cover Art Archive download failed with HTTP 500.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import (
    AutomationService,
    _normalized_full_auto_artwork_choices,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.http import ProviderHttpError

_RELEASE = "87654321-4321-4321-8321-cba987654321"
_IMAGE_URL = f"https://coverartarchive.org/release/{_RELEASE}/7.jpg"
_THUMBNAIL_URL = f"https://coverartarchive.org/release/{_RELEASE}/7-1200.jpg"


# 0.7.83: a reviewed cover is at least reviewed_cover_min_pixels (300) a side.
def _png(color: str, size: int = 320) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


_COVER = _png("navy")


def _cover_bytes(url: str, data: bytes = _COVER) -> ArtworkImageBytes:
    return ArtworkImageBytes(
        url=url, content_type="image/png", data=data, width=320, height=320, final_url=url
    )


def _reviewed_candidate() -> ArtworkCandidate:
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=7,
            image_url=_IMAGE_URL,
            thumbnail_urls=(("1200", _THUMBNAIL_URL),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
            provider_url=f"https://coverartarchive.org/release/{_RELEASE}",
        ),
        thumbnail=_cover_bytes(_THUMBNAIL_URL),
    )


class _SyntheticArtwork:
    """Offers the reviewed image only to the research candidate (as a pre-review saw it)."""

    def __init__(
        self, research_candidate_id: str, *, served: bytes = _COVER, fail: bool = False
    ) -> None:
        self.research_candidate_id = research_candidate_id
        self.served = served
        self.fail = fail
        self.fetched: list[str] = []

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        if self.fail:
            raise RuntimeError("Exact-release source was unavailable.")
        context_id = str(kwargs["context_id"])
        offered = (_reviewed_candidate(),) if context_id == self.research_candidate_id else ()
        return ArtworkDiscovery(release=None, candidates=offered, context_id=context_id)

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        # Exactly like the real service: only an image of the validated discovery is fetched.
        assert candidate in discovery.candidates
        self.fetched.append(candidate.image.image_url)
        return _cover_bytes(candidate.image.image_url, self.served)


def _full_auto(
    service: AutomationService,
    path: Path,
    choice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    backup_directory: Path,
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    choices = {str(path): choice}
    preview = service.preview_full_auto([path], artwork_choices=choices)
    result = service.execute_full_auto(
        [path], confirmation_id=str(preview["confirmation_id"]), artwork_choices=choices
    )
    return dict(result["items"][0])


def _approve_new_album(service: AutomationService, path: Path) -> str:
    approved = service.approve_values(
        path, album="Back Stabbers", evidence_note="Philadelphia International KZ 31712."
    )
    return str(approved["candidate_id"])


def test_reviewed_cover_is_taken_from_a_pre_review_of_an_earlier_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reviewed-remembered")
    artwork = _SyntheticArtwork(seeded.candidate_id)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        # The pre-review saw the cover for the research candidate ...
        reviewed = service.discover_artwork(seeded.source_path, seeded.candidate_id)
        assert reviewed["recommended_candidate"]["image"]["image_id"] == 7
        # ... then the reviewer approved values: a new candidate no discovery offers it to.
        manual_id = _approve_new_album(service, seeded.source_path)
        assert service.discover_artwork(seeded.source_path, manual_id)["candidates"] == []

        item = _full_auto(
            service,
            seeded.source_path,
            {"provider_key": "coverartarchive", "image_id": 7},
            monkeypatch,
            seeded.backup_directory,
        )
    finally:
        service.close()

    assert item["candidate_id"] == manual_id
    assert item["artwork_choice"] == "reviewed"
    assert item["artwork_choice_source"] == "remembered_discovery"
    assert item["artwork_embedded"] is True, item["warnings"]
    target = Path(item.get("target_path") or seeded.source_path)
    embedded = read_media_embedded_front_cover(target)
    assert embedded is not None
    assert artwork.fetched == [_IMAGE_URL]


@pytest.mark.parametrize("discovery_fails", [False, True])
def test_reviewed_cover_is_fetched_from_its_reviewed_url_and_verified_by_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, discovery_fails: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reviewed-url")
    # No discovery offers the image to any candidate (a flaky provider response), or the
    # fresh discovery fails outright.
    artwork = _SyntheticArtwork("no-candidate-sees-it", fail=discovery_fails)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_new_album(service, seeded.source_path)
        item = _full_auto(
            service,
            seeded.source_path,
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _IMAGE_URL,
                "sha256": hashlib.sha256(_COVER).hexdigest().upper(),
            },
            monkeypatch,
            seeded.backup_directory,
        )
    finally:
        service.close()

    # 0.7.96 part C (full_auto_reviewed_cover_resolution store_first): the plan fetched the
    # reviewed URL and checked it by its SHA-256 into the reviewed-cover store; the write takes
    # those bytes from the store (discover_first: "reviewed_url", as before).
    assert item["artwork_choice_source"] == "reviewed_cover_store"
    assert item["artwork_embedded"] is True, item["warnings"]
    assert artwork.fetched == [_IMAGE_URL]


def test_reviewed_url_cover_with_other_bytes_is_not_embedded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reviewed-url-mismatch")
    artwork = _SyntheticArtwork("no-candidate-sees-it", served=_png("red"))
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    service = AutomationService.open(seeded.app_paths)
    before = read_media_embedded_front_cover(seeded.source_path)
    try:
        _approve_new_album(service, seeded.source_path)
        item = _full_auto(
            service,
            seeded.source_path,
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _IMAGE_URL,
                "sha256": hashlib.sha256(_COVER).hexdigest(),
            },
            monkeypatch,
            seeded.backup_directory,
        )
    finally:
        service.close()

    assert item["artwork_embedded"] is False
    assert any("reviewed artwork SHA-256" in warning for warning in item["warnings"])
    target = Path(item.get("target_path") or seeded.source_path)
    after = read_media_embedded_front_cover(target)
    assert (None if after is None else after.data) == (None if before is None else before.data)


def test_reviewed_cover_is_pixel_verified_against_the_reviewed_preview_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reviewed-pixels")
    service = AutomationService.open(seeded.app_paths)
    try:
        # The reviewed preview is still held by a remembered discovery of this process.
        service._remember_artwork_discovery(
            seeded.source_path,
            seeded.candidate_id,
            ArtworkDiscovery(
                release=None, candidates=(_reviewed_candidate(),), context_id=seeded.candidate_id
            ),
        )
        reviewed_sha256 = hashlib.sha256(_COVER).hexdigest()
        # The provider re-encoded the same pixels as JPEG: different bytes, same picture.
        buffer = BytesIO()
        Image.open(BytesIO(_COVER)).save(buffer, format="JPEG", quality=95)
        service._verify_reviewed_artwork(reviewed_sha256, buffer.getvalue(), b"other")
        with pytest.raises(ValueError, match="reviewed artwork SHA-256"):
            service._verify_reviewed_artwork(reviewed_sha256, _stripes(), b"other")
        with pytest.raises(ValueError, match="reviewed artwork SHA-256"):
            service._verify_reviewed_artwork("0" * 64, buffer.getvalue(), b"other")
    finally:
        service.close()


def _stripes() -> bytes:
    image = Image.new("RGB", (64, 64), "white")
    for x in range(0, 64, 8):
        for y in range(64):
            image.putpixel((x, y), (0, 0, 0))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("choice", "message"),
    [
        (
            {"provider_key": "coverartarchive", "image_id": 7, "image_url": _IMAGE_URL},
            "supplied together",
        ),
        (
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": "https://example.com/7.jpg",
                "sha256": "a" * 64,
            },
            "allowed artwork host",
        ),
        (
            {
                "provider_key": "deezer",
                "image_id": 7,
                "image_url": _IMAGE_URL,
                "sha256": "a" * 64,
            },
            "allowed artwork host",
        ),
        (
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _IMAGE_URL.replace("https://", "http://"),
                "sha256": "a" * 64,
            },
            "allowed artwork host",
        ),
        (
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _IMAGE_URL,
                "sha256": "not-a-digest",
            },
            "64 hexadecimal",
        ),
    ],
)
def test_reviewed_url_choices_are_validated(
    tmp_path: Path, choice: dict[str, object], message: str
) -> None:
    path = tmp_path / "a.mp3"
    with pytest.raises(ValueError, match=message):
        _normalized_full_auto_artwork_choices({str(path): choice}, allowed_paths=[path])


def test_reviewed_url_choice_is_normalized_into_the_preview(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    digest = "AB" * 32
    choices = _normalized_full_auto_artwork_choices(
        {
            str(path): {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _IMAGE_URL,
                "sha256": digest,
            }
        },
        allowed_paths=[path],
    )
    assert choices == [
        {
            "path": str(path),
            "provider_key": "coverartarchive",
            "image_id": 7,
            "image_url": _IMAGE_URL,
            "sha256": digest.lower(),
        }
    ]


# --- (c) Cover Art Archive full-size HTTP 5xx: the largest thumbnail of the same image ---


class _ArchiveImages:
    def __init__(self, status: int) -> None:
        self.status = status
        self.requested: list[str] = []

    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        self.requested.append(url)
        if url == _IMAGE_URL:
            raise ProviderHttpError(
                f"Artwork provider returned HTTP {self.status}.",
                status=self.status,
                retryable=self.status >= 500,
            )
        return _cover_bytes(url, _png("teal"))


def _archive_service(images: _ArchiveImages) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(object(), images)  # type: ignore[arg-type]


def test_caa_original_5xx_falls_back_to_the_largest_thumbnail_of_the_same_image() -> None:
    images = _ArchiveImages(500)
    candidate = ArtworkCandidate(
        image=CoverArtImage(
            image_id=7,
            image_url=_IMAGE_URL,
            thumbnail_urls=(
                ("250", _THUMBNAIL_URL.replace("1200", "250")),
                ("500", _THUMBNAIL_URL.replace("1200", "500")),
                ("1200", _THUMBNAIL_URL),
            ),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
        ),
        thumbnail=None,
    )
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")

    result = _archive_service(images).fetch_full_resolution(discovery, candidate)

    assert images.requested == [_IMAGE_URL, _THUMBNAIL_URL]
    assert result.url == _IMAGE_URL
    assert result.final_url == _THUMBNAIL_URL
    assert result.data == _png("teal")


def test_caa_5xx_reuses_the_already_validated_1200_px_preview() -> None:
    images = _ArchiveImages(503)
    candidate = _reviewed_candidate()
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")

    result = _archive_service(images).fetch_full_resolution(discovery, candidate)

    assert images.requested == [_IMAGE_URL]
    assert result.data == _COVER
    assert result.final_url == _THUMBNAIL_URL


def test_caa_4xx_and_other_providers_do_not_fall_back() -> None:
    # 0.7.31: an original that is gone (404, 410) falls back too
    # (test_v0731_artwork_act_and_original.py); 0.8.37 (part LA): so do a refusal (403) and a
    # rate limit (429); another client error (400, 401) does not.
    candidate = _reviewed_candidate()
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")
    for status in (400, 401):
        with pytest.raises(ProviderHttpError):
            _archive_service(_ArchiveImages(status)).fetch_full_resolution(discovery, candidate)

    store = ArtworkCandidate(
        image=CoverArtImage(
            image_id=8,
            image_url=_IMAGE_URL,
            thumbnail_urls=(("1200", _THUMBNAIL_URL),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
            provider_key="deezer",
        ),
        thumbnail=_cover_bytes(_THUMBNAIL_URL),
    )
    store_discovery = ArtworkDiscovery(release=None, candidates=(store,), context_id="c")
    service = ArtworkDiscoveryService(
        object(),  # type: ignore[arg-type]
        None,
        provider_image_clients={"deezer": _ArchiveImages(500)},
    )
    with pytest.raises(ProviderHttpError):
        service.fetch_full_resolution(store_discovery, store)
