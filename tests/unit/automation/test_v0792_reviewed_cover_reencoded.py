"""0.7.92 (review finding 5): re-encoded and unavailable reviewed covers.

Example: 40 reviewed covers were refused because their provider (Deezer,
Apple) served the same picture in other bytes on a later fetch, and #892's pinned Cover Art
Archive rendition (``.../46365507838-1200.jpg``) answered HTTP 500 while the same image's 500 px
rendition and its original answered.

* A pin is honoured when the download is the pinned picture by the tool's own record of the
  pinned bytes (a discovery preview's fingerprint, a decision's recorded reference): same size,
  dHash within 4 bits, grey sample within 6 levels (``perceptual_reencoded``); a caption added
  to the cover, another size or another picture is refused. ``exact_bytes`` accepts only the
  reviewed bytes.
* A failing pinned Cover Art Archive rendition falls back to the image's original first, then
  its other sizes, checked against the pin's perceptual references
  (``caa_rendition_fallback``); a cover retry tries them before the failing address again;
  ``pinned_url_only`` tries none.

Synthetic sandbox (UAT seed), fake image clients; no network.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import select
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _approve_kept_album,
    _cover,
    _enable,
    _full_auto,
    _use_artwork,
)
from tests.unit.automation.test_v0765_reviewed_cover_repair import _NoDiscovery

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.reviewed_cover_evidence import (
    REENCODED_GREY_TOLERANCE,
    REENCODED_PIN_TOLERANCE,
    CoverFingerprint,
    FailedRenditions,
    PinFingerprints,
    caa_rendition_order,
    cover_fingerprint,
    reencoded_match,
    rendition_acceptor,
)
from beatneat.automation.service import AutomationService, _artwork_perceptual_hash
from beatneat.config import UserSettings
from beatneat.db.models import ArtworkTransactionEventModel
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.reviewer_artwork import ReviewerImageChoice

_DEEZER = "https://cdn-images.dzcdn.net/images/cover/0f4c1e7a2b/1000x1000-000000-80-0-0.jpg"
_RELEASE = "b8b5e3f5-f78b-45f3-a465-361470e1028d"
_BASE = f"https://coverartarchive.org/release/{_RELEASE}/46365507838"
_PINNED_1200 = f"{_BASE}-1200.jpg"
_THUMB_500 = f"{_BASE}-500.jpg"
_THUMB_250 = f"{_BASE}-250.jpg"
_ORIGINAL = f"{_BASE}.jpg"


# Reusing a raised exception would retain every previous request's traceback.
def _server_error() -> ProviderHttpError:
    return ProviderHttpError("HTTP 500", status=500, retryable=True)


def _gone() -> ProviderHttpError:
    return ProviderHttpError("HTTP 404", status=404, retryable=False)


def _photo(seed: int = 7, size: int = 600) -> Image.Image:
    """A photo-like cover: shapes, noise and a little blur (stable difference hashes)."""

    rnd = random.Random(seed)
    image = Image.new("RGB", (size, size), tuple(rnd.randrange(256) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(40):
        x0, y0 = rnd.randrange(size), rnd.randrange(size)
        x1, y1 = x0 + rnd.randrange(size // 2), y0 + rnd.randrange(size // 2)
        colour = tuple(rnd.randrange(256) for _ in range(3))
        if rnd.random() < 0.5:
            draw.rectangle((x0, y0, x1, y1), fill=colour)
        else:
            draw.ellipse((x0, y0, x1, y1), fill=colour)
    noise = Image.effect_noise((size, size), 30).convert("RGB")
    return Image.blend(image, noise, 0.2).filter(ImageFilter.GaussianBlur(1))


def _jpeg(image: Image.Image, quality: int) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def _captioned(image: Image.Image) -> Image.Image:
    edited = image.copy()
    ImageDraw.Draw(edited).text(
        (int(edited.width * 0.55), int(edited.height * 0.9)),
        "Remastered",
        fill=(240, 240, 240),
        font=ImageFont.load_default(size=max(12, edited.width // 25)),
    )
    return edited


_PICTURE = _photo()
# The bytes the reviewer was shown (artwork.discover's preview, whose SHA-256 the pin names).
_PINNED = _jpeg(_PICTURE, 92)
_PINNED_SHA = hashlib.sha256(_PINNED).hexdigest()
# Later the CDN serves the same picture re-encoded.
_REENCODED = _jpeg(_PICTURE, 70)
_CAPTIONED = _jpeg(_captioned(_PICTURE), 92)
_SMALLER = _jpeg(_PICTURE.resize((500, 500), Image.Resampling.LANCZOS), 92)
_OTHER_QUALITIES = {q: _jpeg(_PICTURE, q) for q in (50, 60, 80, 95)}
del _PICTURE
_OTHER = _jpeg(_photo(seed=99), 92)
# One Cover Art Archive image: its 1200 px rendition (pinned) and its original.
_CAA_PICTURE = _photo(seed=11, size=1400)
_CAA_1200 = _jpeg(_CAA_PICTURE.resize((1200, 1200), Image.Resampling.LANCZOS), 90)
_CAA_1200_SHA = hashlib.sha256(_CAA_1200).hexdigest()
_CAA_1200_HASH = _artwork_perceptual_hash(_CAA_1200)
_CAA_ORIGINAL = _jpeg(_CAA_PICTURE, 90)
_CAA_500 = _jpeg(_CAA_PICTURE.resize((500, 500), Image.Resampling.LANCZOS), 90)
del _CAA_PICTURE


class _Images:
    """A provider image client answering per URL (bytes or an exception), JPEG or PNG."""

    def __init__(self, answers: dict[str, bytes | Callable[[], Exception]]) -> None:
        self.answers = answers
        self.requests: list[str] = []

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
    ) -> ArtworkImageBytes:
        self.requests.append(url)
        answer = self.answers.get(url, _gone)
        if callable(answer):
            raise answer()
        kind = "image/jpeg" if answer.startswith(b"\xff\xd8") else "image/png"
        return validate_artwork_bytes(url=url, content_type=kind, data=answer, final_url=url)


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0792-covers")


def _with(monkeypatch: pytest.MonkeyPatch, clients: dict[str, Any]) -> None:
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients=clients))


def _journal_evidence(service: AutomationService) -> list[Any]:
    with service.session_factory() as session:
        documents = session.scalars(
            select(ArtworkTransactionEventModel.payload_document).where(
                ArtworkTransactionEventModel.transaction_kind == "artwork_apply",
                ArtworkTransactionEventModel.event_type == "COMMITTED",
            )
        ).all()
    return [json.loads(document).get("reviewed_cover_evidence") for document in documents]


def _shown_preview(service: AutomationService, data: bytes, url: str = _DEEZER) -> None:
    """What artwork.discover's document does for each preview a reviewer is shown."""

    image = ReviewerImageChoice.for_url(url).cover_image()
    preview = validate_artwork_bytes(url=url, content_type="image/jpeg", data=data, final_url=url)
    discovery = ArtworkDiscovery(
        release=None,
        candidates=(ArtworkCandidate(image=image, thumbnail=preview),),
        context_id="shown",
    )
    document = service._artwork_discovery_document(discovery)
    assert document["candidates"][0]["pin_target"]["sha256"] == hashlib.sha256(data).hexdigest()


# --- the fingerprint ------------------------------------------------------------------------


def _legacy_dhash(data: bytes) -> str:
    """The 0.7.69 difference hash, as automation/service computed it before 0.7.92."""

    with Image.open(BytesIO(data)) as image:
        image.load()
        sample = image.convert("L").resize((9, 8), resample=Image.Resampling.LANCZOS)
        pixels = list(sample.tobytes())
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
    return f"{bits:016x}"


@pytest.mark.parametrize(
    "data",
    [_PINNED, _REENCODED, _CAPTIONED, _OTHER, _CAA_500],
    ids=["pinned", "reencoded", "captioned", "other", "caa_500"],
)
def test_the_fingerprint_keeps_the_0769_difference_hash(data: bytes) -> None:
    fingerprint = cover_fingerprint(data)
    assert fingerprint is not None
    assert fingerprint.perceptual_hash == _legacy_dhash(data) == _artwork_perceptual_hash(data)
    assert len(fingerprint.grey) == 32 * 32
    again = CoverFingerprint.from_document(json.loads(json.dumps(fingerprint.document())))
    assert again == fingerprint
    assert cover_fingerprint(b"not an image") is None
    assert CoverFingerprint.from_document({"perceptual_hash": "x"}) is None


def test_a_re_encode_is_the_same_picture_and_nothing_else_is() -> None:
    pinned = cover_fingerprint(_PINNED)
    assert pinned is not None

    def verdict(data: bytes) -> dict[str, int] | None:
        downloaded = cover_fingerprint(data)
        assert downloaded is not None
        return reencoded_match(pinned, downloaded)

    found = verdict(_REENCODED)
    assert found is not None
    assert found["distance"] <= REENCODED_PIN_TOLERANCE
    assert found["grey_difference"] <= REENCODED_GREY_TOLERANCE
    for quality, encoded in _OTHER_QUALITIES.items():
        assert verdict(encoded) is not None, quality
    # A caption added to the same cover: the dHash barely moves, the grey sample does.
    captioned = cover_fingerprint(_CAPTIONED)
    assert captioned is not None
    assert verdict(_CAPTIONED) is None
    # Another size of the picture is no re-encode; another picture never is.
    assert verdict(_SMALLER) is None
    assert verdict(_OTHER) is None


def test_the_records_are_bounded_and_expire() -> None:
    now = [0.0]
    records = PinFingerprints(seconds=10, max_entries=2, clock=lambda: now[0])
    fingerprint = cover_fingerprint(_PINNED)
    assert fingerprint is not None
    for pin in ("a" * 64, "b" * 64, "c" * 64):
        records.record(pin, fingerprint, source="discovery_preview")
    assert records.get("a" * 64) is None and len(records) == 2
    assert records.get("C" * 64) == (fingerprint, "discovery_preview")
    now[0] = 11.0
    assert records.get("c" * 64) is None
    failures = FailedRenditions(seconds=5, clock=lambda: now[0])
    failures.record(_PINNED_1200, "HTTP 500")
    assert failures.documents([_PINNED_1200, _ORIGINAL]) == [
        {"url": _PINNED_1200, "failure": "HTTP 500"}
    ]
    failures.forget(_PINNED_1200)
    assert failures.current() == {}


def test_the_rendition_order_puts_the_original_first_and_a_failed_pin_last() -> None:
    assert caa_rendition_order(_PINNED_1200, failed_earlier=False) == [
        _PINNED_1200,
        _ORIGINAL,
        _THUMB_500,
        _THUMB_250,
    ]
    assert caa_rendition_order(_PINNED_1200, failed_earlier=True) == [
        _ORIGINAL,
        _THUMB_500,
        _THUMB_250,
        _PINNED_1200,
    ]
    assert caa_rendition_order(_ORIGINAL, failed_earlier=False) == [
        _ORIGINAL,
        f"{_BASE}-1200.jpg",
        _THUMB_500,
        _THUMB_250,
    ]
    assert caa_rendition_order(_DEEZER, failed_earlier=True) == []


def test_the_settings_and_their_defaults() -> None:
    settings = UserSettings()
    assert settings.reviewed_cover_reencoded_pin == "perceptual_match"
    assert settings.reviewed_cover_caa_rendition_fallback == "other_renditions"
    with pytest.raises(ValueError):
        UserSettings(reviewed_cover_reencoded_pin="any")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        UserSettings(reviewed_cover_caa_rendition_fallback="any")  # type: ignore[arg-type]


# --- re-encoded pins ------------------------------------------------------------------------


def test_full_auto_accepts_a_re_encoded_pin_by_the_shown_preview(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Images({_DEEZER: _REENCODED})
    _with(monkeypatch, {"deezer": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _shown_preview(service, _PINNED)
        # The preview itself is no longer held (an hour later); only its fingerprint is.
        with service._artwork_discovery_cache_lock:
            service._artwork_discovery_cache.clear()
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _DEEZER, "sha256": _PINNED_SHA},
            full_auto_reviewed_cover_store=False,
        )
        journal = _journal_evidence(service)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_cover_match"] == "perceptual_reencoded"
    evidence = item["artwork_reviewed_cover_evidence"]
    assert evidence["reference"] == "discovery_preview"
    assert evidence["distance"] <= REENCODED_PIN_TOLERANCE == evidence["tolerance"]
    assert evidence["grey_difference"] <= REENCODED_GREY_TOLERANCE == evidence["grey_tolerance"]
    assert (evidence["width"], evidence["height"]) == (600, 600)
    # The write's own artwork transaction keeps the evidence in its journal.
    assert [entry for entry in journal if entry] == [evidence]
    embedded = _cover(item, seeded)
    assert embedded is not None
    assert _artwork_perceptual_hash(embedded) == _artwork_perceptual_hash(_REENCODED)


@pytest.mark.parametrize(
    ("served", "setting"),
    [
        (_REENCODED, "exact_bytes"),
        (_CAPTIONED, "perceptual_match"),
        (_SMALLER, "perceptual_match"),
        (_OTHER, "perceptual_match"),
    ],
    ids=["exact_bytes", "caption_added", "another_size", "another_picture"],
)
def test_a_re_encode_is_refused_under_exact_bytes_and_another_picture_always(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, served: bytes, setting: str
) -> None:
    before = _cover({}, seeded)
    _with(monkeypatch, {"deezer": _Images({_DEEZER: served})})
    service = AutomationService.open(seeded.app_paths)
    try:
        _shown_preview(service, _PINNED)
        with service._artwork_discovery_cache_lock:
            service._artwork_discovery_cache.clear()
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _DEEZER, "sha256": _PINNED_SHA},
            full_auto_reviewed_cover_store=False,
            reviewed_cover_reencoded_pin=setting,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert item["cover_retry_pending"] is True
    if setting == "exact_bytes":
        assert any("Only the reviewed bytes" in text for text in item["warnings"])
    assert _cover(item, seeded) == before


@pytest.mark.parametrize("exact", [False, True])
def test_a_cover_decision_records_the_pinned_picture_for_after_a_restart(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, exact: bool
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _shown_preview(service, _PINNED)
        recorded = service.record_reviewer_decision(
            seeded.source_path,
            kind="cover",
            note="The original sleeve, as shown by artwork.discover.",
            cover={"image_url": _DEEZER, "sha256": _PINNED_SHA},
        )
    finally:
        service.close()
    decision = recorded["decision"]
    reference = decision["cover_reference"]
    assert reference["source"] == "discovery_preview"
    assert reference["perceptual_hash"] == _artwork_perceptual_hash(_PINNED)
    # The cover stays as the reviewer named it.
    assert "perceptual_hash" not in decision["cover"]

    # A new process (a deploy, a restart) knows nothing of the preview; the decision does.
    before = _cover({}, seeded)
    client = _Images({_DEEZER: _PINNED if exact else _REENCODED})
    _with(monkeypatch, {"deezer": client})
    restarted = AutomationService.open(seeded.app_paths)
    try:
        assert restarted._pin_fingerprints.get(_PINNED_SHA) is None
        _approve_kept_album(restarted, seeded, retitle=True)
        run = _full_auto(restarted, seeded, monkeypatch, None, full_auto_reviewed_cover_store=False)
        evidence = restarted._verify_reviewed_artwork_evidence(_PINNED_SHA, _REENCODED, None)
        assert evidence["match"] == "perceptual_reencoded"
        assert evidence["reference"] == "decision_record"
    finally:
        restarted.close()

    item = run["item"]
    # Recognition survives the restart, but a saved decision only authorizes
    # the pinned bytes at the final write boundary.
    if exact:
        assert item["artwork_embedded"] is True, item["warnings"]
        assert _cover(item, seeded) == _PINNED
    else:
        assert item["artwork_embedded"] is False
        assert any("saved cover choice" in warning for warning in item["warnings"])
        assert _cover(item, seeded) == before


def test_a_decision_without_a_known_preview_records_no_reference(seeded: Any) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        recorded = service.record_reviewer_decision(
            seeded.source_path,
            kind="cover",
            note="A cover the tool has not seen.",
            cover={"image_url": _DEEZER, "sha256": _PINNED_SHA},
        )
    finally:
        service.close()
    assert "cover_reference" not in recorded["decision"]


# --- Cover Art Archive renditions -----------------------------------------------------------


def _caa_service(client: _Images) -> tuple[ArtworkDiscoveryService, ArtworkDiscovery, Any]:
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    candidate = ArtworkCandidate(
        image=ReviewerImageChoice.for_url(_PINNED_1200, sha256=_CAA_1200_SHA).cover_image(),
        thumbnail=None,
    )
    return (
        service,
        ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c"),
        candidate,
    )


def test_a_failing_pinned_rendition_falls_back_to_the_original_first() -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL, _THUMB_500: _CAA_500})
    service, discovery, candidate = _caa_service(client)
    accept, found = rendition_acceptor([("viewed_perceptual_hash", str(_CAA_1200_HASH))])
    report: list[dict[str, Any]] = []

    fetched = service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=_CAA_1200_SHA,
        accept_rendition=accept,
        rendition_report=report,
    )

    assert fetched.data == _CAA_ORIGINAL and fetched.final_url == _ORIGINAL
    assert client.requests == [_PINNED_1200, _ORIGINAL]
    (entry,) = report
    assert entry["pinned_url"] == _PINNED_1200 and entry["failure"] == "HTTP 500"
    assert (entry["url"], entry["verified_by"]) == (_ORIGINAL, "perceptual_hash")
    assert entry["tried"] == [{"url": _ORIGINAL, "outcome": "perceptual_hash"}]
    assert found["reference"] == "viewed_perceptual_hash" and found["distance"] <= 8


def test_a_recent_failure_tries_the_siblings_first_and_the_pin_last() -> None:
    client = _Images({_PINNED_1200: _CAA_1200, _ORIGINAL: _gone})
    service, discovery, candidate = _caa_service(client)
    report: list[dict[str, Any]] = []

    fetched = service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=_CAA_1200_SHA,
        failed_urls={_PINNED_1200: "HTTP 500"},
        rendition_report=report,
    )

    # The pinned URL answers again, last; its exact bytes are returned.
    assert fetched.data == _CAA_1200
    assert client.requests == [_ORIGINAL, _THUMB_500, _THUMB_250, _PINNED_1200]
    assert report[0]["failure"] == "failed earlier (HTTP 500)"
    assert report[0]["url"] == _PINNED_1200


def test_pinned_url_only_tries_no_other_rendition() -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL})
    service, discovery, candidate = _caa_service(client)

    with pytest.raises(ProviderHttpError):
        service.fetch_full_resolution(
            discovery, candidate, expected_sha256=_CAA_1200_SHA, rendition_fallback=False
        )
    assert client.requests == [_PINNED_1200]
    # A discovered cover without a pin still falls back to its largest rendition (0.7.31).
    client.requests.clear()
    fetched = service.fetch_full_resolution(discovery, candidate, rendition_fallback=False)
    assert fetched.data == _CAA_ORIGINAL


def test_full_auto_embeds_the_original_of_a_failing_pinned_rendition(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL})
    _with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "image_url": _PINNED_1200,
                "sha256": _CAA_1200_SHA,
                "perceptual_hash": _CAA_1200_HASH,
            },
            full_auto_reviewed_cover_store=False,
        )
        journal = _journal_evidence(service)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_cover_match"] == "caa_rendition_fallback"
    evidence = item["artwork_reviewed_cover_evidence"]
    assert evidence["pinned_url"] == _PINNED_1200
    assert evidence["failure"] == "HTTP 500"
    assert evidence["url"] == _ORIGINAL
    assert evidence["verified_by"] == "perceptual_hash"
    assert evidence["reference"] == "viewed_perceptual_hash"
    assert client.requests[:2] == [_PINNED_1200, _ORIGINAL]
    assert [entry for entry in journal if entry] == [evidence]


def test_the_preview_prefetch_stores_the_fallback_rendition(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL})
    _with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        preview = service.preview_full_auto(
            [seeded.source_path],
            artwork_choices={
                str(seeded.source_path): {
                    "image_url": _PINNED_1200,
                    "sha256": _CAA_1200_SHA,
                    "perceptual_hash": _CAA_1200_HASH,
                }
            },
        )
    finally:
        service.close()

    (stored,) = preview["reviewed_cover_store"]["items"]
    assert stored["status"] == "stored" and stored["match"] == "caa_rendition_fallback"
    assert stored["evidence"]["url"] == _ORIGINAL
    assert stored["evidence"]["failure"] == "HTTP 500"


def test_without_a_reference_the_retry_tries_the_other_renditions_first(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _cover({}, seeded)
    answers: dict[str, bytes | Callable[[], Exception]] = {
        _PINNED_1200: _server_error,
        _ORIGINAL: _CAA_ORIGINAL,
    }
    client = _Images(answers)
    _with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _PINNED_1200, "sha256": _CAA_1200_SHA},
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()
    item = run["item"]
    # Nothing confirms the original is the pinned picture: refused, the album written, a retry.
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert any("failed (HTTP 500)" in text for text in item["warnings"]), item["warnings"]
    assert item["cover_retry_pending"] is True
    target = Path(item.get("target_path") or seeded.source_path)
    assert _cover(item, seeded) == before

    # After a restart the retry still knows the failure: siblings first, the pin last.
    answers[_PINNED_1200] = _CAA_1200
    client.requests.clear()
    restarted = AutomationService.open(seeded.app_paths)
    try:
        assert restarted._failed_renditions.current() == {}
        preview = restarted.preview_cover_retries()
        (entry,) = preview["items"]
        assert entry["failed_renditions"] == [{"url": _PINNED_1200, "failure": "HTTP 500"}]
        assert entry["rendition_order"] == [_ORIGINAL, _THUMB_500, _THUMB_250, _PINNED_1200]
        executed = restarted.execute_cover_retries(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    finally:
        restarted.close()
    assert executed["embedded_count"] == 1, executed
    assert client.requests[0] == _ORIGINAL
    assert client.requests[:4] == [_ORIGINAL, _THUMB_500, _THUMB_250, _PINNED_1200]
    cover = _cover({"target_path": str(target)}, seeded)
    assert cover is not None and cover != before


def test_pinned_url_only_leaves_the_cover_for_a_retry_of_the_same_address(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL})
    _with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "image_url": _PINNED_1200,
                "sha256": _CAA_1200_SHA,
                "perceptual_hash": _CAA_1200_HASH,
            },
            full_auto_reviewed_cover_store=False,
            reviewed_cover_caa_rendition_fallback="pinned_url_only",
        )
        preview = service.preview_cover_retries()
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "provider_error"
    assert _ORIGINAL not in client.requests
    assert preview["items"][0]["rendition_order"] == [_PINNED_1200]


def test_exact_bytes_refuses_another_rendition_even_of_the_same_picture(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Images({_PINNED_1200: _server_error, _ORIGINAL: _CAA_ORIGINAL})
    _with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "image_url": _PINNED_1200,
                "sha256": _CAA_1200_SHA,
                "perceptual_hash": _CAA_1200_HASH,
            },
            full_auto_reviewed_cover_store=False,
            reviewed_cover_reencoded_pin="exact_bytes",
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert any("Only the reviewed bytes" in text for text in item["warnings"]), item["warnings"]


def test_a_0769_match_reports_its_distance(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _with(monkeypatch, {"deezer": _Images({_DEEZER: _REENCODED})})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "image_url": _DEEZER,
                "sha256": _PINNED_SHA,
                "perceptual_hash": _artwork_perceptual_hash(_PINNED),
            },
            full_auto_reviewed_cover_store=False,
        )
        journal = _journal_evidence(service)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_cover_match"] == "viewed_perceptual_hash"
    evidence = item["artwork_reviewed_cover_evidence"]
    assert evidence["match"] == "viewed_perceptual_hash" and evidence["tolerance"] == 8
    assert 0 <= evidence["distance"] <= 8
    # Only the 0.7.92 matches are journaled; this cover's write is as before.
    assert not any(journal)


def test_a_tranche_item_carries_the_evidence() -> None:
    from beatneat.automation.tranche_operations import _FULL_AUTO_DETAIL

    assert {"artwork_reviewed_cover_match", "artwork_reviewed_cover_evidence"} <= set(
        _FULL_AUTO_DETAIL
    )
