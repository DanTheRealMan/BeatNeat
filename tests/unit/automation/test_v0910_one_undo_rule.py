"""One rule for Undo: an Apply of any size comes back when no whole backups are kept.

The songs are invented; each test runs with **Database history only**.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_review_0867_group_undo_probes import _apply, _group, _undo
from tests.unit.automation.test_v0861_repair_on_apply import _candidate
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, without_old_tags

from beatneat.application.activity_changes import newest_numbers
from beatneat.application.activity_feed import read_activity
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.automation.service import AutomationService
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, list[dict[str, str]]]]:
    service, choices = _library(tmp_path, "one-rule", 3)
    service.update_settings({"backup_strategy": "database_history"})
    with closing(service):
        yield service, choices


def _bytes(choices: list[dict[str, str]]) -> dict[Path, bytes]:
    return {Path(item["path"]): Path(item["path"]).read_bytes() for item in choices}


def _bulk(service: AutomationService, choices: list[dict[str, str]], **options: Any) -> Any:
    preview = service.preview_bulk_review_apply(choices)
    return service.execute_bulk_review_apply(
        choices,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        **options,
    )


def _no_copies(result: dict[str, Any]) -> bool:
    return not any(Path(r["backup_path"]).exists() for r in result["member_receipts"])


def test_one_song_comes_back_exactly(library: Any) -> None:
    service, choices = library
    song = Path(choices[0]["path"])
    before = song.read_bytes()
    result = _apply(service, song, choices[0]["candidate_id"])
    assert result["backup_retained"] is False
    assert not Path(result["backup_path"]).exists() and song.read_bytes() != before
    service.undo_review_apply(result["operation_id"])
    assert song.read_bytes() == before
    # The copy that the Undo made for itself goes again.
    assert not Path(result["backup_path"]).exists()


def test_a_small_batch_comes_back_exactly_after_a_restart(library: Any) -> None:
    service, choices = library
    before = _bytes(choices)
    result = _bulk(service, choices)
    assert _no_copies(result)
    with closing(AutomationService.open(service.paths)) as reopened:
        reopened.undo_bulk_review_apply(result["operation_id"])
    assert _bytes(choices) == before


def test_after_a_restart_the_window_offers_the_last_apply(library: Any) -> None:
    service, choices = library
    sessions = service.session_factory
    files = FileTransactionEventStore(sessions)
    bulk = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(sessions),
        file_event_store=files,
        project=FileProjectionService(session_factory=sessions).project,
    )
    result = _bulk(service, choices[:2])
    last = bulk.latest_undoable_receipt(include_linked_moves=True)
    assert last is not None and last.operation_id == result["operation_id"]
    song = Path(choices[2]["path"])
    single = _apply(service, song, choices[2]["candidate_id"])
    one = MetadataMutationExecutor(event_store=files).latest_undoable_receipt()
    assert one is not None and one.operation_id == single["operation_id"]
    song.write_bytes(b"another program wrote this")
    assert MetadataMutationExecutor(event_store=files).latest_undoable_receipt() is None


def test_a_group_of_single_applies_has_one_undo_even_for_a_song_written_twice(
    library: Any,
) -> None:
    service, choices = library
    before = _bytes(choices)
    ids = [
        _apply(service, Path(item["path"]), item["candidate_id"])["operation_id"]
        for item in choices
    ]
    song = Path(choices[0]["path"])
    better = _candidate(service, song, "A better title")
    ids.append(apply_one(service, {"path": str(song), "candidate_id": better}))
    detail = service.invoke("history.activity.detail", {"key": "file:" + ids[-1]})
    assert [item["operation_id"] for item in detail["undo_items"]] == [ids[3], ids[2], ids[1]]
    preview, result = _undo(service, _group(service, ids))
    assert [item["refused_reason"] for item in preview["files"] if item["refused_reason"]] == []
    assert result["undone_count"] == 4
    assert _bytes(choices) == before


def test_a_group_says_when_nothing_is_left_to_go_back_to(library: Any) -> None:
    service, choices = library
    ids = [
        _apply(service, Path(item["path"]), item["candidate_id"])["operation_id"]
        for item in choices
    ]
    without_old_tags(service)
    [row] = [
        entry
        for entry in read_activity(service.session_factory, offset=0).entries
        if entry.operation_ids == tuple(reversed(ids))
    ]
    assert "None of the songs left has a backup to go back to." in str(row)
    preview = service.invoke(
        "review.stopped_batch_undo.preview", {"operation_id": row.batch_undo_operation_id}
    )
    assert preview["no_backup_count"] == 3


def test_a_stopped_batch_puts_back_what_it_wrote(library: Any) -> None:
    service, choices = library
    before = _bytes(choices)
    writing = False
    done: list[str] = []

    def begin() -> None:
        nonlocal writing
        writing = True

    result = _bulk(
        service,
        choices,
        before_write=begin,
        progress=lambda count, _total, path: done.append(path) if writing and count else None,
        is_cancelled=lambda: len(done) >= 2,
    )
    assert result["cancelled"]
    changed = [path for path, content in before.items() if path.read_bytes() != content]
    assert 1 <= len(changed) < 3
    operation = result["operation_id"]
    preview = service.preview_stopped_batch_undo(operation)
    assert preview["offered"], preview["reason"]
    service.execute_stopped_batch_undo(operation, preview["confirmation_id"])
    assert _bytes(choices) == before


def test_old_tags_kept_for_undo_never_slow_activitys_check(library: Any) -> None:
    """Activity asks every few seconds whether anything changed; these records can be large."""

    service, choices = library
    with service.session_factory() as session:
        settings = newest_numbers(session)
    song = Path(choices[0]["path"])
    _apply(service, song, choices[0]["candidate_id"])
    with service.session_factory() as session:
        kept = session.scalar(
            text("SELECT count(*) FROM app_settings WHERE key LIKE 'review.tags.%'")
        )
        after = newest_numbers(session)
        from beatneat.application.activity_changes import OTHER_TABLES

        plan = session.execute(text("EXPLAIN QUERY PLAN " + OTHER_TABLES["app_settings"])).all()
    assert kept == 1 and after != settings
    place = 2 + list(OTHER_TABLES).index("app_settings")
    assert after[place][0] == settings[place][0]
    assert not [row for row in plan if str(row[-1]).startswith("SCAN app_settings")]
