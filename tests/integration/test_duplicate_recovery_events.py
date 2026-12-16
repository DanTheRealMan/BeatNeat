"""Durable activity history for recoverable duplicate-file operations."""

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory


def test_duplicate_recovery_events_record_completed_and_cancelled_requests(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = DuplicateRecoveryEventStore(create_session_factory(engine))
    source = tmp_path / "library" / "song.mp3"
    completed_id = uuid4().hex
    cancelled_id = uuid4().hex

    store.append(
        operation_id=completed_id,
        transaction_kind="duplicate_remove",
        event_type="STARTED",
        source_path=source,
        message="Moving song.mp3 to recoverable storage.",
    )
    store.append(
        operation_id=completed_id,
        transaction_kind="duplicate_remove",
        event_type="COMPLETED",
        source_path=source,
        message="Moved song.mp3 to MP3 Cleaner Recovery.",
    )
    store.append(
        operation_id=cancelled_id,
        transaction_kind="duplicate_restore",
        event_type="CANCELLED",
        source_path=source,
        message="Restore cancelled; recovery copy retained.",
    )

    events = store.list_recent()
    assert [event.operation_id for event in events] == [cancelled_id, completed_id, completed_id]
    assert events[0].event_type == "CANCELLED"
    assert events[1].event_type == "COMPLETED"
    assert events[1].payload["source_path"] == str(source)


def test_duplicate_recovery_events_refuse_mutation_and_illegal_transitions(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    store = DuplicateRecoveryEventStore(create_session_factory(engine))
    operation_id = uuid4().hex
    source = tmp_path / "song.mp3"
    store.append(
        operation_id=operation_id,
        transaction_kind="duplicate_remove",
        event_type="STARTED",
        source_path=source,
        message="Started.",
    )

    with pytest.raises(ValueError, match="identity cannot change"):
        store.append(
            operation_id=operation_id,
            transaction_kind="duplicate_remove",
            event_type="COMPLETED",
            source_path=tmp_path / "different.mp3",
            message="Completed.",
        )

    with engine.begin() as connection, pytest.raises(Exception, match="append-only"):
        connection.execute(
            text(
                "UPDATE duplicate_recovery_events SET event_type = 'FAILED' "
                "WHERE operation_id = :operation_id"
            ),
            {"operation_id": operation_id},
        )
