"""Claude's second file-safety review of the server-owned Review (0.8.67): each Apply is confirmed
with "Activity can restore the exact originals". Two songs applied one after the other become one
Activity row, and that row has to keep an Undo for each song."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.automation.service import AutomationService


def _apply(service: AutomationService, path: Path, candidate_id: str) -> str:
    preview = service.preview_review_apply(path, candidate_id)
    receipt = service.execute_review_apply(
        path,
        candidate_id,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        synchronize_plex=False,
    )
    return str(receipt["operation_id"])


def _offered(service: AutomationService) -> set[str]:
    """The operations that some Undo of Activity names: a row's own, or one of its details."""

    offered: set[str] = set()
    for entry in read_activity(service.session_factory).entries:
        if entry.change is not None and entry.change.operation_id:
            offered.add(entry.change.operation_id)
        if entry.undo_operation_id:
            offered.add(entry.undo_operation_id)
        detail = read_activity_detail(service.session_factory, entry)
        offered.update(item.operation_id for item in detail.undo_items if item.operation_id)
    return offered


def test_two_applies_in_a_row_each_keep_an_undo_in_activity(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "two-applies", backup_strategy="full_file")
    with closing(service):
        first = _apply(service, seeded.source_path, seeded.candidate_id)
        assert first in _offered(service), "one Apply alone has its Undo"
        path, candidate_id = _second_track(service, seeded, "Second Harbour.mp3", "Second Harbour")
        second = _apply(service, path, candidate_id)
        missing = {first, second} - _offered(service)
        assert not missing, f"Activity offers no Undo for {len(missing)} of 2 applied songs"
