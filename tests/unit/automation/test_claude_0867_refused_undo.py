"""Claude's second file-safety review of the server-owned Review (0.8.67): an Undo that is refused
says that nothing was undone. That has to be true also for the covers written with the Apply: they
are put back first, before the Undo finds out that it cannot restore the tags."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _apply_with_a_failed_cover,
    _approve_with_cover,
    _cover,
)

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def test_a_refused_batch_undo_leaves_the_covers_of_the_other_files(tmp_path: Path) -> None:
    """Default settings: two songs in one Bulk Apply, one with a saved cover. The other one is
    edited by another program. The batch's Undo is refused because of it."""

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refused-batch")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"backup_directory": str(seed.backup_directory), "path_update_mode": "keep_current"}
        )
        decision = _approve_with_cover(service, seed)
        other, candidate = _second_track(service, seed, "Second Harbour.mp3", "Second")
        selections = [
            {"path": str(seed.source_path), "candidate_id": seed.candidate_id},
            {"path": str(other), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        assert preview["backup_retained"] is True
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            saved_cover_decisions=[decision],
            synchronize_plex=False,
        )
        assert result["saved_covers"]["embedded_count"] == 1
        written = seed.source_path.read_bytes()
        other.write_bytes(other.read_bytes() + b"edited by another program")

        with pytest.raises((MetadataMutationError, BulkMetadataMutationError)) as refused:
            service.undo_bulk_review_apply(str(result["operation_id"]))

        assert "Nothing was undone" in str(refused.value)
        assert seed.source_path.read_bytes() == written, (
            f"the cover was taken out although: {refused.value}"
        )


def test_a_refused_undo_leaves_the_cover_that_was_written_after_the_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tags applied with database history only, the cover written later with a kept backup."""

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refused-undo")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "backup_strategy": "database_history",
            }
        )
        _decision, target = _apply_with_a_failed_cover(service, seed, monkeypatch)
        with service.session_factory() as session:
            (owed,) = owed_saved_covers(session)
        apply_id = owed.apply_operation_id
        assert apply_id is not None
        service.update_settings({"backup_strategy": "full_file"})
        offer = service.preview_saved_covers()
        assert offer["backup_retained"] is True
        assert service.execute_saved_covers(offer["confirmation_id"])["embedded_count"] == 1
        written = target.read_bytes()
        assert _cover(target) is not None

        with pytest.raises(MetadataMutationError, match="Nothing was undone") as refused:
            service.undo_review_apply(apply_id)

        assert target.read_bytes() == written, f"the file changed although: {refused.value}"
