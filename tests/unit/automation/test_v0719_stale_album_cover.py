"""0.7.19: an album change that keeps the previous album's embedded cover is reported.

Example: a file retagged from the "Monster TV Rap Hits" compilation to the single "Can't Get
Enough" kept the compilation's embedded cover (Review Apply, artwork_action "preserve_existing"),
and Plex showed it for the single. Full Auto did the same when no cover could be embedded.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PIL import Image
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_IMAGE_URL = "https://coverartarchive.org/release/87654321-4321-4321-8321-cba987654321/7.jpg"


def _png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (48, 48), "olive").save(buffer, format="PNG")
    return buffer.getvalue()


class _Artwork:
    def __init__(self, *, offer: bool) -> None:
        self.offer = offer

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        candidates: tuple[ArtworkCandidate, ...] = ()
        if self.offer:
            candidates = (
                ArtworkCandidate(
                    image=CoverArtImage(
                        image_id=7,
                        image_url=_IMAGE_URL,
                        thumbnail_urls=(),
                        types=("Front",),
                        front=True,
                        back=False,
                        approved=True,
                        comment=None,
                    ),
                    thumbnail=None,
                ),
            )
        return ArtworkDiscovery(
            release=None, candidates=candidates, context_id=str(kwargs["context_id"])
        )

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        assert candidate in discovery.candidates
        return ArtworkImageBytes(
            url=_IMAGE_URL,
            content_type="image/png",
            data=_png(),
            width=48,
            height=48,
            final_url=_IMAGE_URL,
        )


def _full_auto(
    service: AutomationService,
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backup_directory: Path,
    artwork_choices: dict[str, dict[str, Any]] | None = None,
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
    options: dict[str, Any] = (
        {} if artwork_choices is None else {"artwork_choices": artwork_choices}
    )
    preview = service.preview_full_auto([path], **options)
    return service.execute_full_auto(
        [path], confirmation_id=str(preview["confirmation_id"]), **options
    )


def _approve_single(service: AutomationService, path: Path) -> str:
    approved = service.approve_values(
        path,
        album="Can't Get Enough",
        evidence_note="The 2002 single; the compilation was a later appearance.",
    )
    return str(approved["candidate_id"])


@pytest.mark.parametrize(
    ("choice", "reason"),
    [
        (None, "no_safe_candidate"),
        ({"provider_key": "coverartarchive", "image_id": 99}, "reviewed_choice_unavailable"),
    ],
)
def test_full_auto_reports_an_album_change_that_kept_the_old_cover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    choice: dict[str, Any] | None,
    reason: str,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-cover-full-auto")
    old_cover = read_media_embedded_front_cover(seeded.source_path)
    assert old_cover is not None
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _Artwork(offer=False),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_single(service, seeded.source_path)
        result = _full_auto(
            service,
            seeded.source_path,
            monkeypatch,
            seeded.backup_directory,
            None if choice is None else {str(seeded.source_path): choice},
        )
    finally:
        service.close()

    item = result["items"][0]
    assert item["metadata_operation_id"], item
    assert item["artwork_embedded"] is False
    assert item["artwork_stale"] is True
    assert item["artwork_stale_reason"] == reason
    assert item["requires_attention"] is True
    target = Path(item.get("target_path") or seeded.source_path)
    assert item["artwork_retry_required"] is True
    assert item["artwork_retry_paths"] == [str(target)]
    assert result["artwork_stale_count"] == 1
    assert str(target) in result["artwork_retry_paths"]
    assert any("previous album's cover" in warning for warning in item["warnings"])
    # The old cover is reported, never removed automatically.
    kept = read_media_embedded_front_cover(target)
    assert kept is not None and kept.data == old_cover.data


def test_full_auto_with_a_new_cover_or_without_an_old_one_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-cover-embedded")
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _Artwork(offer=True),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_single(service, seeded.source_path)
        result = _full_auto(service, seeded.source_path, monkeypatch, seeded.backup_directory)
    finally:
        service.close()
    item = result["items"][0]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert "artwork_stale" not in item
    assert result["artwork_stale_count"] == 0

    bare = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-cover-none")
    tags = ID3(bare.source_path)
    tags.delall("APIC")
    tags.save(bare.source_path)
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _Artwork(offer=False),
    )
    service = AutomationService.open(bare.app_paths)
    try:
        # Keep the identification run: record the cover-less bytes as the scanned identity.
        stat = bare.source_path.stat()
        with service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.path == str(bare.source_path)
                )
            )
            assert record is not None
            record.size_bytes = stat.st_size
            record.modified_time_ns = stat.st_mtime_ns
            record.artwork_count = 0
        _approve_single(service, bare.source_path)
        result = _full_auto(service, bare.source_path, monkeypatch, bare.backup_directory)
    finally:
        service.close()
    item = result["items"][0]
    assert item["metadata_operation_id"], item
    assert "artwork_stale" not in item
    assert result["artwork_stale_count"] == 0


def test_review_apply_reports_preserve_existing_on_an_album_change(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-cover-apply")
    service = AutomationService.open(seeded.app_paths)
    try:
        candidate_id = _approve_single(service, seeded.source_path)
        preview = service.preview_review_apply(seeded.source_path, candidate_id)
        assert preview["manifest"]["artwork_action"] == "preserve_existing"
        result = service.execute_review_apply(
            seeded.source_path,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()
    assert result["artwork_stale"] is True
    assert result["artwork_stale_reason"] == "preserve_existing"
    assert result["artwork_retry_paths"] == [str(result["target_path"])]


def test_review_apply_after_embedding_the_new_albums_cover_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-cover-approve-apply")
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _Artwork(offer=True),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        candidate_id = _approve_single(service, seeded.source_path)
        # Approve & Apply: the new album's cover is embedded first, then the tags are written.
        cover = service.preview_artwork_embed(
            seeded.source_path, candidate_id, image_id=7, provider_key="coverartarchive"
        )
        service.execute_artwork_embed(
            seeded.source_path,
            candidate_id,
            image_id=7,
            provider_key="coverartarchive",
            confirmation_id=str(cover["confirmation_id"]),
            synchronize_plex=False,
        )
        preview = service.preview_review_apply(seeded.source_path, candidate_id)
        result = service.execute_review_apply(
            seeded.source_path,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()
    assert result["artwork_stale"] is False
    assert "artwork_retry_paths" not in result
