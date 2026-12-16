"""0.7.86: the cover size rule.

"For the 300 px minimum, allow smaller album art if there is no other option, rather than no album
art. Otherwise, higher resolution / quality is always preferred." A reviewed cover's writer takes
the largest rendition of the same image first; a cover still under ``reviewed_cover_min_pixels``
is embedded when no larger acceptable front was offered (``reviewed_cover_below_minimum``
``allow_when_no_larger``, the default), reported ``cover_below_preferred_size`` and marked in the
journal for a later upgrade; refused when a larger front was offered (unless the pin says
``allow_small``), or always allowed, or refused as in 0.7.83 (``refuse``).

Synthetic sandbox (UAT seed), fake discovery and image clients; no network.
"""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image
from sqlalchemy import select
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _approve_kept_album,
    _cover,
    _full_auto,
    _use_artwork,
)
from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient, _NoDiscovery
from tests.unit.automation.test_v0783_reviewed_cover_size import (
    _LARGE,
    _OTHER_FULL,
    _SMALL,
    _SMALL_SHA,
    _THUMB,
    _discogs_image,
    _DiscogsDiscovery,
    _discover_all,
    _picture,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import ArtworkTransactionEventModel

_PIN = {"provider_key": "discogs", "image_id": 4242, "image_url": _THUMB, "sha256": _SMALL_SHA}
_CAA = "https://coverartarchive.org/release/2a79b775-3b8f-46a0-aaad-007075363344/7"


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0786-size")


def _markers(service: AutomationService) -> list[Any]:
    with service.session_factory() as session:
        documents = session.scalars(
            select(ArtworkTransactionEventModel.payload_document).where(
                ArtworkTransactionEventModel.transaction_kind == "artwork_apply",
                ArtworkTransactionEventModel.event_type == "COMMITTED",
            )
        ).all()
    return [json.loads(document).get("cover_marker") for document in documents]


def _size(data: bytes | None) -> tuple[int, int] | None:
    if data is None:
        return None
    with Image.open(BytesIO(data)) as image:
        return image.size


def test_the_rule_is_a_setting_with_its_default() -> None:
    assert UserSettings().reviewed_cover_below_minimum == "allow_when_no_larger"
    assert UserSettings().reviewed_cover_min_pixels == 300
    with pytest.raises(ValueError):
        UserSettings(reviewed_cover_below_minimum="sometimes")  # type: ignore[arg-type]


def test_the_only_cover_is_embedded_under_the_preferred_size_and_marked(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_THUMB: _SMALL})
    _use_artwork(monkeypatch, _DiscogsDiscovery((), client))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(service, seeded, monkeypatch, dict(_PIN))
        markers = _markers(service)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["cover_below_preferred_size"] == {
        "width": 150,
        "height": 150,
        "preferred_minimum": 300,
        "allow_small": False,
    }
    assert "artwork_choice_not_applied_reason" not in item
    assert _size(_cover(item, seeded)) == (150, 150)
    assert markers and markers[-1]["below_preferred_size"] == {
        "width": 150,
        "height": 150,
        "preferred_minimum": 300,
    }
    assert "representative" not in markers[-1]
    # The preview's prefetch says so too (informational).
    prefetch = run["preview"]["reviewed_cover_store"]["items"][0]
    assert prefetch["status"] == "stored"
    assert prefetch["cover_below_preferred_size"]["width"] == 150


def test_a_larger_front_offered_for_the_file_refuses_the_small_pin(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = read_media_embedded_front_cover(seeded.source_path)
    client = _ImageClient({_THUMB: _SMALL, _OTHER_FULL: _LARGE})
    _use_artwork(
        monkeypatch, _DiscogsDiscovery((_discogs_image(_OTHER_FULL, image_id=999),), client)
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        _discover_all(service, seeded.source_path)
        run = _full_auto(service, seeded, monkeypatch, dict(_PIN))
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_cover_too_small"
    assert any("Larger covers were offered" in warning for warning in item["warnings"])
    assert any("discogs 999 (600 px)" in warning for warning in item["warnings"])
    assert before is not None and _cover(item, seeded) == before.data


@pytest.mark.parametrize(
    ("pin_extra", "settings"),
    [({"allow_small": True}, {}), ({}, {"reviewed_cover_below_minimum": "always_allow"})],
    ids=["allow_small_pin", "always_allow"],
)
def test_a_small_pin_is_embedded_when_the_reviewer_or_the_setting_accepts_it(
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    pin_extra: dict[str, Any],
    settings: dict[str, Any],
) -> None:
    client = _ImageClient({_THUMB: _SMALL, _OTHER_FULL: _LARGE})
    _use_artwork(
        monkeypatch, _DiscogsDiscovery((_discogs_image(_OTHER_FULL, image_id=999),), client)
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        _discover_all(service, seeded.source_path)
        run = _full_auto(service, seeded, monkeypatch, {**_PIN, **pin_extra}, **settings)
        markers = _markers(service)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["cover_below_preferred_size"]["allow_small"] is bool(pin_extra)
    assert _size(_cover(item, seeded)) == (150, 150)
    assert markers[-1]["below_preferred_size"]["width"] == 150
    assert markers[-1].get("allow_small", False) is bool(pin_extra)
    if settings:
        assert run["preview"]["preview"]["settings"]["reviewed_cover_below_minimum"] == (
            "always_allow"
        )


def test_the_writer_takes_the_largest_rendition_of_the_same_image(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    small_rendition = f"{_CAA}-250.jpg"
    original = f"{_CAA}.jpg"
    large = _picture(900)
    client = _ImageClient({small_rendition: _SMALL, original: large})
    _use_artwork(
        monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"coverartarchive": client})
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {"embed_artwork": True, "backup_directory": str(seeded.backup_directory)}
        )
        preview = service.preview_cover_only(
            seeded.source_path, image_url=small_rendition, sha256=_SMALL_SHA
        )
    finally:
        service.close()

    assert preview["larger_rendition_url"] == original
    assert (preview["selected_width"], preview["selected_height"]) == (900, 900)
    assert "cover_below_preferred_size" not in preview
    assert "cover_marker" not in preview  # an original at full size: nothing to upgrade


def test_another_picture_at_the_larger_address_is_not_taken(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    small_rendition = f"{_CAA}-250.jpg"
    other = Image.new("RGB", (900, 900), "white")
    for x in range(0, 900, 60):
        for y in range(0, 900, 60):
            if (x + y) // 60 % 2:
                other.paste((200, 30, 30), (x, y, x + 60, y + 60))
    buffer = BytesIO()
    other.save(buffer, format="PNG")
    client = _ImageClient({small_rendition: _SMALL, f"{_CAA}.jpg": buffer.getvalue()})
    _use_artwork(
        monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"coverartarchive": client})
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {"embed_artwork": True, "backup_directory": str(seeded.backup_directory)}
        )
        preview = service.preview_cover_only(
            seeded.source_path, image_url=small_rendition, sha256=_SMALL_SHA
        )
    finally:
        service.close()

    assert "larger_rendition_url" not in preview
    assert preview["selected_width"] == 150
    assert preview["cover_below_preferred_size"]["preferred_minimum"] == 300
    assert preview["cover_marker"]["below_preferred_size"]["width"] == 150


def test_a_cover_only_write_accepts_allow_small_and_refuse_still_refuses(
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
            service.preview_cover_only(
                seeded.source_path, image_url=_THUMB, sha256=_SMALL_SHA, allow_small=True
            )
        service.update_settings({"reviewed_cover_below_minimum": "allow_when_no_larger"})
        preview = service.invoke(
            "artwork.cover_only.preview",
            {
                "path": str(seeded.source_path),
                "image_url": _THUMB,
                "sha256": _SMALL_SHA,
                "allow_small": True,
            },
        )
        with pytest.raises(ValueError, match="allow_small"):
            service.preview_cover_only(
                seeded.source_path,
                image_url=_THUMB,
                sha256=_SMALL_SHA,
                allow_small="yes",  # type: ignore[arg-type]
            )
    finally:
        service.close()

    assert preview["cover_below_preferred_size"]["allow_small"] is True
    assert preview["cover_marker"]["allow_small"] is True


def test_the_pin_target_names_a_small_preview(seeded: Any) -> None:
    from beatneat.application.artwork_service import ArtworkCandidate
    from beatneat.automation.service import _artwork_pin_target
    from beatneat.providers.artwork import validate_artwork_bytes

    image = _discogs_image(_THUMB)
    preview = validate_artwork_bytes(
        url=_THUMB, content_type="image/png", data=_SMALL, final_url=_THUMB
    )
    facts = _artwork_pin_target(ArtworkCandidate(image=image, thumbnail=preview), None, 300)
    assert facts["pin_target"]["below_preferred_size"] is True
    assert hashlib.sha256(_SMALL).hexdigest() == _SMALL_SHA
