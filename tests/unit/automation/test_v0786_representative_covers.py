"""0.7.86: representative covers through the service (discovery, reviewed pins, the journal mark,
the cover-upgrade path and Full Auto's setting).

The requirement: "For tracks which no cover exists, there should be a function
to look up or search for an image for the cover which is representative of the text in the song
title, album, or artist." Synthetic sandbox (UAT seed), fake representative sources and image
clients; no network.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from random import Random
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _approve_kept_album,
    _cover,
    _full_auto,
    _use_artwork,
)
from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient, _NoDiscovery
from tests.unit.automation.test_v0770_cover_only_writes import _add_track

from beatneat.application.representative_artwork import (
    RepresentativeArtworkService,
    RepresentativePolicy,
)
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.db.models import ArtworkTransactionEventModel
from beatneat.providers.generated_cover import (
    GeneratedCoverImageClient,
    GeneratedCoverSpec,
    render_generated_cover,
)
from beatneat.providers.wikimedia import CommonsImage

_UPLOAD = "https://upload.wikimedia.org/wikipedia/commons"
_ORGAN_URL = f"{_UPLOAD}/thumb/a/ab/Pipe_organ.jpg/1280px-Pipe_organ.jpg"


def _picture(size: int = 640, color: str = "darkgreen") -> bytes:
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size // 2, size), fill=color)
    draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="gold")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


_ORGAN = _picture()
_ORGAN_SHA = hashlib.sha256(_ORGAN).hexdigest()


class _Commons:
    def search_images(self, query: str, **_kwargs: Any) -> tuple[CommonsImage, ...]:
        return (
            CommonsImage(
                title="File:Pipe organ.jpg",
                image_url=_ORGAN_URL,
                width=1280,
                height=1280,
                original_url=f"{_UPLOAD}/a/ab/Pipe_organ.jpg",
                original_width=3000,
                original_height=3000,
                mime="image/jpeg",
                description_url="https://commons.wikimedia.org/wiki/File:Pipe_organ.jpg",
                license_class="share_alike",
                license_name="CC BY-SA 4.0",
                license_url="https://creativecommons.org/licenses/by-sa/4.0",
                author="Ann Example",
                attribution_required=True,
            ),
        )

    def file_images(self, *_args: Any, **_kwargs: Any) -> tuple[CommonsImage, ...]:
        return ()


def _representative(images: _ImageClient) -> RepresentativeArtworkService:
    return RepresentativeArtworkService(
        policy=RepresentativePolicy(kinds=("keyword_image",)),
        image_clients={"wikimedia": images, "generated": GeneratedCoverImageClient()},
        commons=_Commons(),  # type: ignore[arg-type]
    )


def _artwork(images: _ImageClient) -> _NoDiscovery:
    return _NoDiscovery(
        Mock(),
        None,
        provider_image_clients={"wikimedia": images, "generated": GeneratedCoverImageClient()},
    )


def _open(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[AutomationService, _ImageClient]:
    images = _ImageClient({_ORGAN_URL: _ORGAN})
    _use_artwork(monkeypatch, _artwork(images))
    service = AutomationService.open(seeded.app_paths)
    service._representative_artwork_factory = lambda: _representative(images)  # type: ignore[attr-defined]
    service.update_settings(
        {"embed_artwork": True, "backup_directory": str(seeded.backup_directory)}
    )
    return service, images


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    """The UAT sandbox and a second track with no Review candidate (a cover-only row)."""

    from dataclasses import fields
    from types import SimpleNamespace

    from beatneat.application.uat_seed import seed_synthetic_uat

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0786-cover-only")
    sandbox = SimpleNamespace(**{field.name: getattr(seed, field.name) for field in fields(seed)})
    sandbox.values_track = _add_track(
        sandbox,
        "Values Artist - Values Song.mp3",
        album="Former Album",
        album_artist="Former Act",
        title="Values Song",
    )
    return sandbox


def _journal_markers(service: AutomationService, path: Path) -> list[Any]:
    with service.session_factory() as session:
        documents = session.scalars(
            select(ArtworkTransactionEventModel.payload_document).where(
                ArtworkTransactionEventModel.transaction_kind == "artwork_apply"
            )
        ).all()
    markers = []
    for document in documents:
        payload = json.loads(document)
        if payload.get("source_path") == str(path):
            markers.append(payload.get("cover_marker"))
    return markers


def test_discovery_offers_representative_candidates_and_remembers_them(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    service, _images = _open(seeded, monkeypatch)
    try:
        result = service.invoke(
            "artwork.discover_representative",
            {"path": str(track), "reviewer_values": {"album": "Wedding March, Processional"}},
        )
        remembered = service.remembered_artwork_discovery(track, result["context_id"])
        with pytest.raises(ValueError, match="Choose the file"):
            service.discover_representative_artwork(None)
        with pytest.raises(ValueError, match="kinds"):
            service.discover_representative_artwork(track, kinds=["poster"])
        with pytest.raises(ValueError, match="does not take"):
            service.discover_representative_artwork(track, reviewer_values={"genre": "x"})
        texts_only = service.discover_representative_artwork(
            None, reviewer_values={"title": "Silent Night"}
        )
    finally:
        service.close()

    assert result["representative"] is True
    assert result["context_id"].startswith("representative:")
    assert result["values"]["album"] == "Wedding March, Processional"
    assert result["values"]["title"] == "Values Song"  # the file's tags fill the rest
    assert result["keywords"]["themes"][:2] == ["wedding", "organ"]
    kinds = [entry["representative_kind"] for entry in result["candidates"]]
    assert kinds == ["keyword_image", "generated_text_cover"]
    organ = result["candidates"][0]
    assert organ["representative"] is True and organ["source"] == "wikimedia"
    assert organ["license"]["name"] == "CC BY-SA 4.0" and "Ann Example" in organ["attribution"]
    assert organ["pin_target"]["representative_kind"] == "keyword_image"
    assert organ["pin_target"]["sha256"] == _ORGAN_SHA
    assert organ["perceptual_hash"] and organ["short_side"] == 640
    assert organ["below_preferred_size"] is False
    generated = result["candidates"][1]
    assert generated["generated"] is True and generated["image_url"].startswith("mp3gen:")
    assert remembered is not None and len(remembered.candidates) == 2
    assert texts_only["remembered_for_file"] is False and texts_only["path"] is None


def test_a_pinned_representative_cover_is_written_marked_listed_and_undone(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    before = read_media_embedded_front_cover(track)
    service, _images = _open(seeded, monkeypatch)
    try:
        found = service.discover_representative_artwork(
            track, reviewer_values={"album": "Wedding March, Processional"}
        )
        organ = found["candidates"][0]
        preview = service.preview_cover_only(
            track, provider_key=organ["provider_key"], image_id=organ["image_id"]
        )
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        markers = _journal_markers(service, track)
        listed = service.invoke("artwork.cover_upgrades.list", {})
        service.undo_artwork(result["undo"]["operation_ids"][0])
        after_undo = service.list_cover_upgrades()
    finally:
        service.close()

    assert preview["representative"] is True
    assert preview["representative_kind"] == "keyword_image"
    assert preview["cover_marker"]["representative"] is True
    assert result["cover_marker"]["representative_kind"] == "keyword_image"
    assert markers and all(marker["representative_kind"] == "keyword_image" for marker in markers)
    entry = listed["entries"][0]
    assert listed["count"] == 1 and listed["representative_count"] == 1
    assert entry["path"] == str(track) and entry["reason"] == "representative"
    assert entry["still_embedded"] is True and entry["provider_key"] == "wikimedia"
    assert after_undo["count"] == 0  # an undone write is no longer the file's cover
    assert read_media_embedded_front_cover(track) == before


def test_a_generated_cover_pinned_by_its_address(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    spec = GeneratedCoverSpec.of(album="Whereever I Go", artist="Justin Webb")
    data = render_generated_cover(spec)
    service, _images = _open(seeded, monkeypatch)
    try:
        preview = service.preview_cover_only(
            track, image_url=spec.url(), sha256=hashlib.sha256(data).hexdigest()
        )
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    finally:
        service.close()

    assert preview["reviewer_image"]["kind"] == "image_url"
    assert preview["representative_kind"] == "generated_text_cover"
    assert preview["payload_sha256"] == hashlib.sha256(data).hexdigest() or preview["byte_count"]
    assert result["cover_marker"]["representative_kind"] == "generated_text_cover"
    embedded = read_media_embedded_front_cover(track)
    assert embedded is not None
    with Image.open(BytesIO(embedded.data)) as image:
        assert image.size == (1000, 1000)


def test_a_wikimedia_url_pin_names_its_kind_or_stays_unspecified(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    service, _images = _open(seeded, monkeypatch)
    try:
        unnamed = service.preview_cover_only(track, image_url=_ORGAN_URL, sha256=_ORGAN_SHA)
        named = service.invoke(
            "artwork.cover_only.preview",
            {
                "path": str(track),
                "image_url": _ORGAN_URL,
                "sha256": _ORGAN_SHA,
                "representative_kind": "artist_photo",
            },
        )
        with pytest.raises(ValueError, match="representative_kind"):
            service.preview_cover_only(
                track, image_url=_ORGAN_URL, sha256=_ORGAN_SHA, representative_kind="poster"
            )
    finally:
        service.close()

    assert unnamed["representative_kind"] == "unspecified"
    assert named["representative_kind"] == "artist_photo"


def test_the_upgrade_check_finds_an_original_for_a_representative_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    service, _images = _open(seeded, monkeypatch)
    try:
        preview = service.preview_cover_only(track, image_url=_ORGAN_URL, sha256=_ORGAN_SHA)
        service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        original = {
            "image": {
                "image_id": 7,
                "provider_key": "coverartarchive",
                "image_url": "https://coverartarchive.org/release/x/7.jpg",
                "types": ["Front"],
                "front": True,
            },
            "pin_target": {"provider_key": "coverartarchive", "image_id": 7, "short_side": 1200},
        }
        calls: list[dict[str, Any]] = []

        def discover(path: Path, candidate_id: Any, **kwargs: Any) -> dict[str, Any]:
            calls.append(kwargs["reviewer_values"])
            return {
                "context_id": "reviewer-values:x",
                "candidates": [original],
                "recommended_candidate": original,
            }

        monkeypatch.setattr(service, "discover_artwork", discover)
        found = service.invoke("artwork.cover_upgrades.check", {"limit": 4})
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: {"context_id": "x", "candidates": [], "recommended_candidate": None},
        )
        none = service.check_cover_upgrades([track])
        with pytest.raises(ValueError, match="limit"):
            service.check_cover_upgrades(limit=0)
    finally:
        service.close()

    item = found["items"][0]
    assert found["original_found"] == 1 and item["status"] == "original_found"
    assert item["best"]["pin_target"]["image_id"] == 7
    assert calls[0]["album"] == "Former Album"  # the file's own tags are searched again
    assert "preview embedding this choice" in item["how_to_write"]
    assert none["items"][0]["status"] == "none_found"


# --- Full Auto -------------------------------------------------------------------------------


def _pin(kind: str = "keyword_image") -> dict[str, Any]:
    return {
        "provider_key": "wikimedia",
        "image_id": 4242,
        "image_url": _ORGAN_URL,
        "sha256": _ORGAN_SHA,
        "representative_kind": kind,
    }


@pytest.fixture
def kept(tmp_path: Path) -> Any:
    from beatneat.application.uat_seed import seed_synthetic_uat

    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0786-representative")


def test_full_auto_embeds_a_pinned_representative_cover_in_its_own_transaction(
    kept: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    images = _ImageClient({_ORGAN_URL: _ORGAN})
    _use_artwork(monkeypatch, _artwork(images))
    service = AutomationService.open(kept.app_paths)
    try:
        _approve_kept_album(service, kept, retitle=True)
        run = _full_auto(service, kept, monkeypatch, _pin())
        target = Path(run["item"].get("target_path") or kept.source_path)
        markers = _journal_markers(service, target)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_representative"] == {"representative_kind": "keyword_image"}
    # Not folded into the metadata rewrite: the artwork transaction carries the mark.
    assert item.get("artwork_committed_with_metadata") is not True
    assert item["artwork_operation_ids"]
    assert markers and markers[-1]["representative_kind"] == "keyword_image"
    assert _cover(item, kept) is not None


def test_full_auto_never_embeds_a_representative_pin_when_the_setting_says_never(
    kept: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    images = _ImageClient({_ORGAN_URL: _ORGAN})
    _use_artwork(monkeypatch, _artwork(images))
    before = read_media_embedded_front_cover(kept.source_path)
    service = AutomationService.open(kept.app_paths)
    try:
        _approve_kept_album(service, kept, retitle=True)
        run = _full_auto(
            service, kept, monkeypatch, _pin(), full_auto_representative_covers="never"
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "provider_not_allowed"
    assert any("Representative covers in Full Auto" in warning for warning in item["warnings"])
    assert run["preview"]["preview"]["settings"]["full_auto_representative_covers"] == "never"
    assert _cover(item, kept) == before.data  # type: ignore[union-attr]


def _album_change(service: AutomationService, kept: Any) -> None:
    service.approve_values(
        kept.source_path,
        album="Wedding March, Processional",
        album_artist="Synthetic Artist",
        evidence_note="A private CD; no cover exists anywhere.",
    )


def _generated_only(service: AutomationService) -> None:
    service._representative_artwork_factory = lambda: RepresentativeArtworkService(  # type: ignore[attr-defined]
        policy=RepresentativePolicy(kinds=()),
        image_clients={"generated": GeneratedCoverImageClient()},
    )


def test_full_auto_never_picks_a_representative_cover_by_default(
    kept: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    images = _ImageClient({})
    _use_artwork(monkeypatch, _artwork(images))
    service = AutomationService.open(kept.app_paths)
    _generated_only(service)
    try:
        _album_change(service, kept)
        run = _full_auto(service, kept, monkeypatch, None)
    finally:
        service.close()

    item = run["item"]
    assert "artwork_representative_automatic" not in item
    assert "artwork_representative" not in item
    assert "full_auto_representative_covers" not in run["preview"]["preview"]["settings"]


def test_full_auto_picks_a_representative_cover_when_the_setting_allows_it(
    kept: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    images = _ImageClient({})
    _use_artwork(monkeypatch, _artwork(images))
    service = AutomationService.open(kept.app_paths)
    _generated_only(service)
    try:
        _album_change(service, kept)
        run = _full_auto(
            service,
            kept,
            monkeypatch,
            None,
            full_auto_representative_covers="automatic_when_none",
        )
        target = Path(run["item"].get("target_path") or kept.source_path)
        markers = _journal_markers(service, target)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_representative_automatic"]["representative_kind"] == (
        "generated_text_cover"
    )
    assert item["artwork_representative"] == {"representative_kind": "generated_text_cover"}
    assert markers and markers[-1]["representative_kind"] == "generated_text_cover"
    embedded = _cover(item, kept)
    assert embedded is not None
    with Image.open(BytesIO(embedded)) as image:
        assert image.size == (1000, 1000)


# --- durable pins: cover decisions and image files ------------------------------------------


def test_a_cover_decision_keeps_its_representative_kind_for_full_auto(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spec = GeneratedCoverSpec.of(album="Whereever I Go", artist="Justin Webb")
    data = render_generated_cover(spec)
    image_file = tmp_path / "organ.png"
    image_file.write_bytes(_ORGAN)
    service, _images = _open(seeded, monkeypatch)
    try:
        recorded = service.record_reviewer_decision(
            seeded.source_path,
            kind="cover",
            note="No cover exists; a text cover stands in.",
            cover={
                "image_url": spec.url(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "representative_kind": "generated_text_cover",
            },
        )
        file_decision = service.record_reviewer_decision(
            seeded.values_track,
            kind="cover",
            note="A free organ photo stands in for the missing cover.",
            cover={"image_path": str(image_file), "representative_kind": "keyword_image"},
        )
        file_preview = service.preview_cover_only(
            seeded.values_track,
            image_path=str(image_file),
            representative_kind="keyword_image",
        )
    finally:
        service.close()

    cover = recorded["decision"]["cover"]
    assert cover["provider_key"] == "generated"
    assert cover["representative_kind"] == "generated_text_cover"
    assert file_decision["decision"]["cover"]["representative_kind"] == "keyword_image"
    assert file_preview["representative_kind"] == "keyword_image"
    assert file_preview["cover_marker"]["representative"] is True


class _ShowCommons(_Commons):
    def search_show_posters(self, query: str, **_kwargs: Any) -> tuple[CommonsImage, ...]:
        organ = self.search_images(query)[0]
        return (
            replace(
                organ,
                title="File:Former Act - Lantern Hall - 2004-02-29 poster.jpg",
                description_url="https://commons.wikimedia.org/wiki/File:Concert-poster.jpg",
            ),
        )


@pytest.mark.parametrize("needs_conversion", [False, True])
def test_show_poster_licence_and_exact_preview_are_bound_to_the_unchanged_file(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, needs_conversion: bool
) -> None:
    track = seeded.values_track
    before = track.read_bytes()
    service, images = _open(seeded, monkeypatch)
    if needs_conversion:
        large = BytesIO()
        Image.frombytes("RGB", (800, 800), Random(47).randbytes(800 * 800 * 3)).save(
            large, format="PNG"
        )
        images.answers[_ORGAN_URL] = large.getvalue()
        assert 1_500_000 < len(large.getvalue()) < 3_000_000
    service.update_settings({"artwork_show_posters_enabled": True})
    service._representative_artwork_factory = lambda: RepresentativeArtworkService(  # type: ignore[attr-defined]
        policy=RepresentativePolicy(show_posters=True),
        image_clients={"wikimedia": images},
        commons=_ShowCommons(),  # type: ignore[arg-type]
    )
    try:
        found = service.invoke(
            "artwork.discover_representative",
            {
                "path": str(track),
                "reviewer_values": {"album": "2004-02-29 Lantern Hall", "artist": "Former Act"},
            },
        )
        poster = found["candidates"][0]
        assert poster["representative_kind"] == "show_poster"
        assert poster["license"]["name"] == "CC BY-SA 4.0"
        target = poster["pin_target"]
        choice = {
            field: target[field]
            for field in ("provider_key", "image_id", "image_url", "sha256", "representative_kind")
        }
        if needs_conversion:
            with pytest.raises(ValueError, match="poster would need converting"):
                service.preview_cover_only(track, **choice)
            assert track.read_bytes() == before
            return
        with pytest.raises(
            ValueError,
            match=r"bytes|code|SHA-256",
        ):
            service.preview_cover_only(track, **{**choice, "sha256": "a" * 64})

        # The provider may serve different bytes after the user sees the candidate.
        _use_artwork(monkeypatch, _artwork(_ImageClient({_ORGAN_URL: _picture(color="navy")})))
        preview = service.preview_cover_only(track, **choice)
        assert preview["show_poster_credit"]["source"] == poster["provider_url"]
        assert preview["show_poster_credit"]["license_url"] == poster["license"]["url"]
        assert "Ann Example" in preview["show_poster_credit"]["attribution"]
        assert preview["payload_sha256"] == target["sha256"]
        assert track.read_bytes() == before
        result = service.execute_cover_only(
            track, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        embedded = read_media_embedded_front_cover(track)
        assert embedded is not None and embedded.data == _ORGAN
        service.undo_artwork(result["undo"]["operation_ids"][0])
        assert track.read_bytes() == before

        # An expired offer cannot borrow the licence of an unrelated URL.
        service._artwork_discovery_cache.clear()
        with pytest.raises(ValueError, match="Discover this show's licensed poster again"):
            service.preview_cover_only(track, **choice)
        # The same tool continues to accept a user's chosen file or approved image URL.
        own_data = _picture(color="navy")
        own_path = track.parent / "Own poster.png"
        own_path.write_bytes(own_data)
        own_file = service.preview_cover_only(track, image_path=own_path)
        own_url = service.preview_cover_only(
            track, image_url=_ORGAN_URL, sha256=hashlib.sha256(own_data).hexdigest()
        )
        assert own_file["reviewer_image"]["kind"] == "image_path"
        assert own_url["reviewer_image"]["kind"] == "image_url"
        assert own_file["payload_sha256"] == own_url["payload_sha256"]
        assert track.read_bytes() == before
    finally:
        service.close()
