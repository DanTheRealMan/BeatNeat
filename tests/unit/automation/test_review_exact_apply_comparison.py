"""Verification probe (0.8.65, Review comparisons, after the fixes): Full Auto and an approved
change that is only capitals. The synthetic UAT seed only."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from tests.unit.automation.test_rv1_probe_server_dates import _seed

from beatneat.audio.media import inspect_media
from beatneat.automation.service import _approval_changes_tags
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel


def _capitals_only(service: object, path: Path) -> str:
    """Make the proposal equal to the file except for the title's capitals; its new title."""

    with service.session_factory.begin() as session:  # type: ignore[attr-defined]
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None and inventory.title
        title = inventory.title.swapcase()
        candidate.title = title
        candidate.artist = inventory.artist
        candidate.album = inventory.album
        candidate.album_artist = inventory.album_artist
        candidate.genre = inventory.genre
        candidate.composer = candidate.producer = candidate.publisher = None
        candidate.release_track_number = candidate.release_track_total = None
        candidate.release_disc_number = candidate.release_disc_total = None
    return title


def test_full_auto_counts_an_approved_change_of_capitals_as_a_write(tmp_path: Path) -> None:
    """The server's Apply writes the approved title (sound). Full Auto and the tranches ask
    ``_approval_changes_tags`` whether an approval writes anything; it must give the answer
    the queue, the Apply bar and Apply itself give."""

    seeded, service = _seed(tmp_path, "rv2-apply-capitals")
    path = seeded.source_path
    try:
        title = _capitals_only(service, path)
        item = service._review_queue_item(path)
        assert item is not None and item.proposed_title == title
        service.approve(path, item.top_candidate_id, lock_filename=True)
        approved = service._review_queue_item(path)
        assert approved is not None
        full_auto_writes = _approval_changes_tags(approved, approved.proposed_album_artist)
        preview = service.preview_review_apply(path, item.top_candidate_id)
        result = service.execute_review_apply(
            path,
            item.top_candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()
    assert inspect_media(Path(str(result["target_path"]))).metadata.title == title
    assert full_auto_writes
