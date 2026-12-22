"""Only the move journal may settle an album. These views only report its latest state."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from beatneat.application import recovery_availability
from beatneat.application.activity_feed import (
    find_entry,
    read_activity,
    read_activity_detail,
    read_home_activity,
)
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.move_journal import MoveJournal, record_intent


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "synthetic.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _intent(factory: SessionFactory, *, parent: str | None = None) -> str:
    op = uuid4().hex
    members = [
        {"kind": "song", "source": "M:/Incoming/First.mp3", "target": "M:/Coast/01.mp3"},
        {"kind": "companion", "source": "M:/Incoming/First.lrc", "target": "M:/Coast/01.lrc"},
    ]
    with factory.begin() as session:
        record_intent(
            session,
            operation_id=op,
            kind="undo" if parent else "move",
            parent_operation_id=parent,
            run_id=None,
            album_key="opaque",
            plan_digest="1" * 64,
            document={"kind": "undo" if parent else "move", "plan": {"members": members}},
            member_count=2,
        )
    return op


def _attention(factory: SessionFactory) -> RecoveryAttentionService:
    return RecoveryAttentionService(
        file_store=FileTransactionEventStore(factory),
        artwork_store=ArtworkTransactionEventStore(factory),
        bulk_store=BulkFileTransactionEventStore(factory),
    )


@pytest.mark.parametrize("attention", [False, True])
def test_home_and_activity_show_unsettled_moves_without_actions(
    library: SessionFactory, attention: bool
) -> None:
    journal = MoveJournal(library)
    op = _intent(library)
    if attention:
        journal.append(op, "RECOVERY_REQUIRED", details={"reason": "Both names exist."})
    before = journal.load(op)
    home = read_home_activity(library, limit=1)
    assert len(home.entries) == 1
    row = home.entries[0]
    assert row.operation_ids == (op,)
    assert "album" in row.title.lower()
    assert ("attention" if attention else "waiting") in row.title.lower()
    assert row.outcome == ("failed" if attention else "interrupted")
    assert "First.mp3" in row.detail
    assert row.undo_operation is None and row.journal != "file_waiting"
    if attention:
        assert "Both names exist" in row.detail
    assert find_entry(library, row.key) == row
    assert row in read_activity(library, activity_filter="file_changes").entries
    detail = read_activity_detail(library, row)
    assert len(detail.tracks) == 2
    assert [track.title for track in detail.tracks] == ["First.mp3", "First.lrc"]
    assert journal.load(op) == before


def test_recovery_list_does_not_offer_reconciliation_or_a_mark(library: SessionFactory) -> None:
    journal = MoveJournal(library)
    op = _intent(library)
    with recovery_availability.running(op):
        assert not read_home_activity(library).entries
        assert _attention(library).inspect().total == 0
    (notice,) = _attention(library).inspect().items
    assert notice.operation_id == op and notice.stage == "Waiting"
    assert not notice.affected_paths and not notice.resolution_options
    journal.append(op, "RECOVERY_REQUIRED", details={"reason": "A file changed."})
    report = _attention(library).inspect()
    assert report.total == report.recovery_required == 1
    assert report.items[0].event_type == "RECOVERY_REQUIRED"
    assert "A file changed." in report.items[0].detail
    journal.append(op, "KEPT")
    assert not read_home_activity(library).entries
    assert not _attention(library).inspect().items


def test_open_undo_names_the_undo_and_disappears_when_rolled_back(library: SessionFactory) -> None:
    journal = MoveJournal(library)
    parent = _intent(library)
    for ordinal in (0, 1):
        journal.append(parent, "MEMBER_MOVED", ordinal=ordinal)
    journal.append(parent, "COMMITTED")
    undo = _intent(library, parent=parent)
    (row,) = read_home_activity(library).entries
    assert "Undo" in row.title and row.operation_ids == (undo,)
    assert not row.undo_operation
    journal.append(undo, "ROLLED_BACK")
    assert not read_home_activity(library).entries


def test_move_cannot_offer_a_second_undo_until_the_first_rolls_back(tmp_path: Path) -> None:
    from tests.naming_fixtures import named_library

    with named_library(tmp_path, move_folder_rest=False) as data:
        service = data.service
        data.album("Incoming", 2)
        plan = service.invoke("library.rename.batch.preview")["result"]
        if plan["copy_albums"]:
            pytest.skip("This temporary volume cannot move by handle")
        result = service.invoke(
            "library.rename.batch.execute", {"confirmation_id": plan["confirmation_id"]}
        )
        assert result["status"] == "completed"
        factory = service.session_factory
        (moved,) = (row for row in read_activity(factory).entries if row.source == "whole_rename")
        parent = moved.undo_operation_id
        assert parent
        operation = _intent(factory, parent=parent)
        blocked = find_entry(factory, moved.key)
        assert blocked and not blocked.undo_operation_id and not blocked.undo_operation
        MoveJournal(factory).append(operation, "ROLLED_BACK")
        assert find_entry(factory, moved.key) == moved
        stopped = _intent(factory, parent=parent)
        MoveJournal(factory).append(stopped, "RECOVERY_REQUIRED")
        blocked = find_entry(factory, moved.key)
        assert blocked and not blocked.undo_operation_id and not blocked.undo_operation
