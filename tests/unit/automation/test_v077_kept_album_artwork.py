"""v0.7.7: an approval that kept another album never receives the candidate album's cover."""

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel


def test_kept_album_without_a_cover_is_not_given_the_candidate_albums_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Example: a manual approval kept "Live In The UK" while the candidate named the
    # "10 from 6" compilation; with no current cover, Full Auto would have embedded the latter's.
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-kept-album-artwork")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.artwork_count = 0
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        kept = replace(
            review_item,
            review_state="approved",
            proposed_album="Kept Live Album",
            current_album="Kept Live Album",
            current_artwork_count=0,
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (kept, False))
        monkeypatch.setattr(service, "_full_auto_locked_fields", lambda _item: ["album"])
        monkeypatch.setattr(
            automation_module, "_review_item_has_metadata_changes", lambda _item: False
        )
        # 0.7.96 part A: written track numbers are a tag change of their own; none here.
        monkeypatch.setattr(automation_module, "_positions_change", lambda *_a: False)
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: pytest.fail("A kept album must not receive the candidate's cover."),
        )
        monkeypatch.setattr(service, "_remembered_artwork_discovery", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        monkeypatch.setattr(
            service,
            "_apply_full_auto_filename_only",
            lambda *_a, **_k: {"changed": False, "target_path": str(seeded.source_path)},
        )

        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["failed_count"] == 0
    assert not result["items"][0]["artwork_embedded"]
