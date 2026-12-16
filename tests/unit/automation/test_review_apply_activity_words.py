"""Review progress, refusal and Activity stay accurate without assuming an album or Undo."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0863_rolled_back_approvals import _library

from beatneat.application.activity_feed import read_activity
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError


def test_bulk_progress_and_history_without_a_retained_backup(tmp_path: Path) -> None:
    service, choices = _library(tmp_path, "history-words", 2)
    with closing(service):
        service.update_settings({"backup_strategy": "database_history"})
        preview = service.preview_bulk_review_apply(choices)
        steps = []
        result = service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
            progress=lambda _done, _total, step: steps.append(step),
        )
        assert not result["backup_retained"]
        assert all(not Path(member["backup_path"]).exists() for member in result["member_receipts"])
        entry = next(
            row
            for row in read_activity(service.session_factory).entries
            if result["operation_id"] in row.operation_ids
        )
        assert "backups verified" not in entry.detail and "files verified" in entry.detail
        assert "Applying album" not in steps and "Applying changes" in steps


def test_missing_batch_undo_names_the_action_in_plain_words(tmp_path: Path) -> None:
    service, _ = _library(tmp_path, "missing-undo", 1)
    with closing(service), pytest.raises(BulkMetadataMutationError) as problem:
        service.undo_bulk_review_apply("f" * 32)
    assert "Nothing was undone" in str(problem.value) and "parent" not in str(problem.value)
