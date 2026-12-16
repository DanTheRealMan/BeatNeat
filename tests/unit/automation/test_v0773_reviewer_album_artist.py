"""0.7.73: a reviewer's album artist is written as it stands (a bug on 0.7.71).

Four M4A files of "Kuch Kuch Hota Hai" (track artist and album artist "Jatin-Lalit", the music
directors) were approved with ``review.approve_values``: album "Kuch Kuch Hota Hai", date 1998,
album artist "Various Artists", no release context. Full Auto then reported
``no_changes_plex_synchronized`` with album artist "Jatin-Lalit": its change check compared the
album artist with the track artist only, so a change of the album artist alone was no change, and
nothing was written. Rows whose album also changed (Kal Ho Naa Ho) were written. Synthetic UAT
sandbox only; no provider, Plex or real library file is touched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService, _review_item_has_metadata_changes
from beatneat.db.models import InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository


class _NoArtwork:
    """Artwork discovery that offers no cover: the file keeps its own."""

    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0773-album-artist")


def _current_path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        return Path(inventory.path)


def _full_auto(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    path = _current_path(service)
    preview = service.preview_full_auto([path])
    result = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    return dict(result["items"][0])


def test_the_seed_is_the_production_shape(seeded: Any) -> None:
    metadata = inspect_media(seeded.source_path).metadata
    # Track artist and album artist alike, as Jatin-Lalit's files were.
    assert metadata.album_artist == "; ".join(metadata.artists) == "MP3 Cleaner UAT"


def test_full_auto_writes_a_reviewers_album_artist_when_nothing_else_changes(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        before = inspect_media(seeded.source_path).metadata
        approval = service.approve_values(
            seeded.source_path,
            album=before.album,
            album_artist="Various Artists",
            evidence_note="A film soundtrack: Various Artists, as the reviewer decided.",
        )
        assert approval["values"]["album_artist"] == "Various Artists"
        item = _full_auto(service, seeded, monkeypatch)
        target = Path(str(item.get("target_path") or _current_path(service)))
        written = inspect_media(target).metadata
    finally:
        service.close()

    assert item["outcome"] == "applied", item
    assert item["proposed"]["album_artist"] == "Various Artists"
    assert written.album_artist == "Various Artists"
    # The reviewer's other values stand too.
    assert written.album == before.album
    assert written.artists == before.artists
    assert "reviewer_values_not_written" not in item


def test_the_review_queue_counts_a_reviewer_album_artist_as_a_change(seeded: Any) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        before = inspect_media(seeded.source_path).metadata
        service.approve_values(
            seeded.source_path,
            album=before.album,
            album_artist="Various Artists",
            evidence_note="Various Artists, as the reviewer decided.",
        )
        with service.session_factory() as session:
            item = IdentificationReviewRepository(session).get_queue_item(seeded.source_path)
        planned = service._planned_album_artist(seeded.source_path, str(item.top_candidate_id))
    finally:
        service.close()

    assert item is not None
    assert item.effective_change_state == "metadata_changes"
    assert planned == "Various Artists"
    # 0.7.72's check (the album artist follows the track artist) saw no change.
    assert not _review_item_has_metadata_changes(item)
    assert _review_item_has_metadata_changes(item, album_artist=planned)


def test_an_omitted_album_artist_follows_the_approval_rule_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        before = inspect_media(seeded.source_path).metadata
        # The album stays, the artist changes: the album artist mirrored the old artist, so it
        # follows the correction (``_approved_album_artist``).
        service.approve_values(
            seeded.source_path,
            album=before.album,
            artist="UAT Corrected",
            evidence_note="The artist, corrected by the reviewer.",
        )
        item = _full_auto(service, seeded, monkeypatch)
        target = Path(str(item.get("target_path") or _current_path(service)))
        written = inspect_media(target).metadata
    finally:
        service.close()

    assert item["outcome"] == "applied", item
    assert written.artists == ("UAT Corrected",)
    assert written.album_artist == "UAT Corrected"
