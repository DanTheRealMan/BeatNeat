"""0.7.94 (part A): Cover Art Archive originals too large to decode safely, and the cover-retry
verification.

Example: Journey "Escape" (Cover Art Archive image 33390286058, a 26.5 MB original)
failed every row pinned to it ("no safely decoded rendition"), intermittently: a discovery
restored without its decoded preview had nothing to fall back to. 20 of the 354 queued pins had
originals over 10 MB (30, 22.7, 21.6, 20.3 MB ...). With ``reviewed_cover_caa_large_original``
``pinned_rendition`` a too-large original falls back to the rendition whose SHA-256 is the pin,
every time; the original is still asked for first (the size rule prefers it whenever it decodes),
and once it failed it is remembered: the next row asks for its renditions first and the larger-
rendition step does not download it again.

Follow-up e: the cover-retry queue left two files carrying another album's front. With
``cover_retry_verification`` ``perceptual_check`` each retried file's front is checked against its
pin and a mismatch stays pending and reported.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.automation.test_v0792_reviewed_cover_reencoded import (
    _BASE,
    _CAA_500,
    _CAA_1200,
    _CAA_1200_SHA,
    _CAA_ORIGINAL,
    _ORIGINAL,
    _OTHER,
    _PINNED_1200,
    _THUMB_250,
    _THUMB_500,
    _Images,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.automation.representative_cover_operations import (
    RepresentativeCoverOperations,
)
from beatneat.automation.reviewed_cover_evidence import FailedRenditions
from beatneat.automation.service import AutomationService, _artwork_perceptual_hash
from beatneat.config import UserSettings
from beatneat.providers.artwork import ArtworkUnsafeDimensionsError, validate_artwork_bytes
from beatneat.providers.http import ProviderResponseError, ProviderResponseSizeError
from beatneat.providers.reviewer_artwork import ReviewerImageChoice


def _too_large() -> ProviderResponseSizeError:
    return ProviderResponseSizeError("Original too large.")


def _unsafe() -> ArtworkUnsafeDimensionsError:
    return ArtworkUnsafeDimensionsError("Too many pixels.")


def _invalid() -> ProviderResponseError:
    return ProviderResponseError("Image was not valid. No limit was exceeded.")


def _original_candidate(
    client: _Images, *, preview: bytes | None = None
) -> tuple[ArtworkDiscoveryService, ArtworkDiscovery, ArtworkCandidate]:
    """A discovery's candidate naming the archive original (as a remembered discovery does),
    with or without its decoded preview."""

    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    thumbnail = (
        None
        if preview is None
        else validate_artwork_bytes(
            url=_THUMB_500 if preview == _CAA_500 else _PINNED_1200,
            content_type="image/jpeg",
            data=preview,
            final_url=_THUMB_500 if preview == _CAA_500 else _PINNED_1200,
        )
    )
    candidate = ArtworkCandidate(
        image=ReviewerImageChoice.for_url(_ORIGINAL, sha256=_CAA_1200_SHA).cover_image(),
        thumbnail=thumbnail,
    )
    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")
    return service, discovery, candidate


def test_the_settings_and_their_defaults() -> None:
    settings = UserSettings()
    assert settings.reviewed_cover_caa_large_original == "pinned_rendition"
    assert settings.cover_retry_verification == "perceptual_check"


@pytest.mark.parametrize("failure", [_too_large, _unsafe], ids=["too_large", "unsafe"])
@pytest.mark.parametrize("preview", [None, _CAA_500], ids=["no_preview", "preview_500"])
def test_a_too_large_original_falls_back_to_the_pinned_rendition_every_time(
    failure: Callable[[], Exception], preview: bytes | None
) -> None:
    client = _Images({_ORIGINAL: failure, _PINNED_1200: _CAA_1200, _THUMB_500: _CAA_500})
    service, discovery, candidate = _original_candidate(client, preview=preview)
    report: list[dict[str, Any]] = []

    fetched = service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=_CAA_1200_SHA,
        pinned_rendition_fallback=True,
        rendition_report=report,
    )

    # With or without the discovery's preview: the bytes whose SHA-256 is the pin.
    assert hashlib.sha256(fetched.data).hexdigest() == _CAA_1200_SHA
    assert client.requests == [_ORIGINAL, _PINNED_1200]
    assert fetched.url == _ORIGINAL and fetched.final_url == _PINNED_1200
    assert report[0]["verified_by"] == "sha256"
    assert report[0]["failure"] == "larger than the image size limit"


def test_image_errors_cannot_enable_size_fallback_by_mentioning_a_limit() -> None:
    client = _Images({_ORIGINAL: _invalid})
    service, discovery, candidate = _original_candidate(client, preview=_CAA_500)

    with pytest.raises(ProviderResponseError, match="not valid"):
        service.fetch_full_resolution(
            discovery,
            candidate,
            expected_sha256=_CAA_1200_SHA,
            rendition_fallback=False,
        )
    assert client.requests == [_ORIGINAL]


def test_a_usable_original_is_still_asked_for_first() -> None:
    """The size rule: an original that decodes is the larger cover; the caller's check decides."""

    client = _Images({_ORIGINAL: _CAA_ORIGINAL, _PINNED_1200: _CAA_1200})
    service, discovery, candidate = _original_candidate(client, preview=_CAA_1200)

    fetched = service.fetch_full_resolution(
        discovery, candidate, expected_sha256=_CAA_1200_SHA, pinned_rendition_fallback=True
    )

    assert fetched.data == _CAA_ORIGINAL
    assert client.requests == [_ORIGINAL]


def test_a_remembered_too_large_original_asks_for_its_renditions_first() -> None:
    client = _Images({_ORIGINAL: _too_large, _PINNED_1200: _CAA_1200})
    service, discovery, candidate = _original_candidate(client)
    automation = AutomationService.__new__(AutomationService)
    automation._failed_renditions = FailedRenditions()
    report: list[dict[str, Any]] = []
    service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=_CAA_1200_SHA,
        pinned_rendition_fallback=True,
        failed_urls=automation._failed_renditions.current(),
        rendition_report=report,
    )
    automation._settle_rendition_report(report)
    assert automation._failed_renditions.current() == {
        _ORIGINAL: "larger than the image size limit"
    }

    # The next row pinned to the same original: the pinned rendition first, no original download.
    client.requests.clear()
    fetched = service.fetch_full_resolution(
        discovery,
        candidate,
        expected_sha256=_CAA_1200_SHA,
        pinned_rendition_fallback=True,
        failed_urls=automation._failed_renditions.current(),
        rendition_report=[],
    )
    assert fetched.data == _CAA_1200 and client.requests == [_PINNED_1200]


def test_drop_keeps_the_0793_behaviour() -> None:
    client = _Images({_ORIGINAL: _too_large, _PINNED_1200: _CAA_1200})
    service, discovery, candidate = _original_candidate(client)

    with pytest.raises(RuntimeError, match="no safely decoded rendition"):
        service.fetch_full_resolution(discovery, candidate, expected_sha256=_CAA_1200_SHA)
    assert client.requests == [_ORIGINAL]
    # With a decoded preview at hand the preview stands in, whatever it is (0.7.93).
    client.requests.clear()
    service, discovery, candidate = _original_candidate(client, preview=_CAA_500)
    fetched = service.fetch_full_resolution(discovery, candidate, expected_sha256=_CAA_1200_SHA)
    assert fetched.data == _CAA_500


class _Renditions:
    """``fetch_rendition`` of a processor: one image client for every provider."""

    def __init__(self, client: _Images) -> None:
        self.client = client

    def fetch_rendition(self, _provider_key: str, url: str) -> Any:
        return self.client.fetch(url, maximum_bytes=1)


@pytest.mark.parametrize(
    ("setting", "failure", "remember"),
    [
        ("pinned_rendition", _too_large, True),
        ("drop", _too_large, False),
        ("pinned_rendition", _unsafe, True),
        ("pinned_rendition", _invalid, False),
    ],
)
def test_the_larger_rendition_step_does_not_download_a_remembered_too_large_original(
    setting: str, failure: Callable[[], Exception], remember: bool
) -> None:
    client = _Images({_ORIGINAL: failure})
    automation = AutomationService.__new__(AutomationService)
    automation._failed_renditions = FailedRenditions()
    settings = UserSettings(reviewed_cover_caa_large_original=setting)
    automation._settings = lambda: settings  # type: ignore[method-assign]
    covers = RepresentativeCoverOperations(automation)
    candidate = ArtworkCandidate(
        image=ReviewerImageChoice.for_url(_PINNED_1200, sha256=_CAA_1200_SHA).cover_image(),
        thumbnail=None,
    )
    payload = validate_artwork_bytes(
        url=_PINNED_1200, content_type="image/jpeg", data=_CAA_1200, final_url=_PINNED_1200
    )

    for _row in range(3):
        assert covers.larger_rendition(lambda: _Renditions(client), candidate, payload) is None

    if remember:
        # Downloaded (and refused) once, then remembered for every later row.
        assert client.requests == [_ORIGINAL]
        assert automation._failed_renditions.current() == {
            _ORIGINAL: "larger than the image size limit"
        }
    else:
        assert client.requests == [_ORIGINAL] * 3
        assert automation._failed_renditions.current() == {}
    assert _BASE in _THUMB_250


# ---- the cover-retry verification ---


class _Front:
    def __init__(self, data: bytes) -> None:
        self.data = data


def _service_with_front(
    monkeypatch: pytest.MonkeyPatch, data: bytes | None, *, references: list[tuple[str, str]]
) -> AutomationService:
    from beatneat.automation import service as service_module

    service = AutomationService.__new__(AutomationService)
    monkeypatch.setattr(
        service_module,
        "read_media_embedded_front_cover",
        lambda _path: None if data is None else _Front(data),
    )
    monkeypatch.setattr(service, "_reviewed_cover_store", lambda: None, raising=False)
    monkeypatch.setattr(
        service, "_pin_reference_hashes", lambda *_args, **_kwargs: references, raising=False
    )
    return service


def test_a_retried_front_that_is_the_pin_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service_with_front(monkeypatch, _CAA_1200, references=[])
    verdict = service._verify_retried_cover(
        __import__("pathlib").Path("a.mp3"), {"sha256": _CAA_1200_SHA}
    )
    assert verdict == {"status": "matches", "by": "sha256"}


def test_the_same_picture_at_another_size_matches_by_its_perceptual_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = str(_artwork_perceptual_hash(_CAA_1200))
    service = _service_with_front(
        monkeypatch, _CAA_500, references=[("reviewed_cover_store", reference)]
    )
    verdict = service._verify_retried_cover(
        __import__("pathlib").Path("a.mp3"), {"sha256": _CAA_1200_SHA}
    )
    assert verdict["status"] == "matches" and verdict["by"] == "perceptual_hash"


def test_another_albums_front_is_a_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    reference = str(_artwork_perceptual_hash(_CAA_1200))
    service = _service_with_front(
        monkeypatch, _OTHER, references=[("viewed_perceptual_hash", reference)]
    )
    verdict = service._verify_retried_cover(
        __import__("pathlib").Path("a.mp3"), {"sha256": _CAA_1200_SHA}
    )
    assert verdict["status"] == "mismatch" and verdict["distance"] > 8
    assert _service_with_front(monkeypatch, None, references=[])._verify_retried_cover(
        __import__("pathlib").Path("a.mp3"), {"sha256": _CAA_1200_SHA}
    ) == {"status": "mismatch", "reason": "the file has no front cover"}
    unverified = _service_with_front(monkeypatch, _OTHER, references=[])._verify_retried_cover(
        __import__("pathlib").Path("a.mp3"), {"sha256": _CAA_1200_SHA}
    )
    assert unverified["status"] == "unverified"


def _retry_scenario(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, *, verdict: dict[str, Any] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """0.7.69's scenario: an album written, its reviewed cover retried alone once the provider
    answers; ``verdict`` replaces the after-retry check (None: the real check)."""

    from pathlib import Path

    from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _full_auto
    from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient
    from tests.unit.automation.test_v0769_reviewed_cover_embeds import (
        _REVIEWED,
        _SHA,
        _THUMB_1200,
        _service_with,
    )

    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(Path(tmp_path) / "mp3-cleaner-uat-v0794-retry")
    answers: dict[str, bytes | Exception] = {}
    _service_with(monkeypatch, {"coverartarchive": _ImageClient(answers)})
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        _full_auto(service, seeded, monkeypatch, {"image_url": _THUMB_1200, "sha256": _SHA})
        answers[_THUMB_1200] = _REVIEWED
        if verdict is not None:
            monkeypatch.setattr(service, "_verify_retried_cover", lambda *_args: dict(verdict))
        preview = service.preview_cover_retries()
        executed = service.execute_cover_retries(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        after = service.list_cover_retries()
    finally:
        service.close()
    return executed, after


def test_a_retry_whose_front_is_the_pin_leaves_the_queue(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    executed, after = _retry_scenario(tmp_path, monkeypatch, verdict=None)
    (item,) = executed["items"]
    assert item["status"] == "embedded"
    assert item["verification"]["status"] == "matches"
    assert executed["verification_mismatch_count"] == 0
    assert after["items"] == []


def test_a_retry_that_left_another_picture_stays_pending_and_is_reported(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    executed, after = _retry_scenario(
        tmp_path,
        monkeypatch,
        verdict={"status": "mismatch", "reason": "another picture (difference 31 > 8)"},
    )
    (item,) = executed["items"]
    assert item["status"] == "embedded" and item["requires_attention"] is True
    assert "not the pinned picture" in item["message"]
    assert executed["verification_mismatch_count"] == 1
    assert executed["verification_mismatch_paths"] == [item["path"]]
    (pending,) = after["items"]
    assert pending["path"] == item["path"]
