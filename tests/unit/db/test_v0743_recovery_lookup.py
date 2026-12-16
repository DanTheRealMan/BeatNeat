"""0.7.43: an old removal stays findable behind thousands of newer folder-art events.

``duplicates.restore`` and the managed-duplicate recovery check (startup recovery, History >
Recovery attention, reconcile) searched only the 1,000 newest ``duplicate_recovery_events``; a
library-wide folder-art quarantine (about 3,000 events) would have pushed 1,231 older Library
Delete receipts out of reach. They now look up by operation id and by source path.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, text

from beatneat.application.recovery_attention import _managed_duplicate_resolution
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
    payload_path,
)
from beatneat.db.file_transaction_repository import FileTransactionEvent
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.db.repositories import InventoryRepository

NEWER_FOLDER_ART_OPERATIONS = 520  # 1,040 events, more than the old 1,000-event window


def _add_folder_art_events(engine: Engine, *, count: int, batch: str = "f" * 32) -> None:
    """``count`` STARTED/COMPLETED folder-art quarantine operations, newest of all."""

    rows = []
    for number in range(count):
        operation_id = f"{number + 1:032x}"
        folder = f"M:/Music/Main Library/Mixed {number}"
        for index, event in ((1, "STARTED"), (2, "COMPLETED")):
            rows.append(
                {
                    "o": operation_id,
                    "i": index,
                    "e": event,
                    "p": json.dumps(
                        {
                            "source_path": folder,
                            "message": "Folder artwork quarantine.",
                            "details": {
                                "artifact": "folder_art",
                                "batch_operation_id": batch,
                                "folder": folder,
                                "receipts": [],
                            },
                        }
                    ),
                    "at": "2026-10-04 00:00:00.000000",
                }
            )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO duplicate_recovery_events (operation_id, event_index, "
                "transaction_kind, event_type, payload_document, occurred_at) "
                "VALUES (:o, :i, 'library_delete', :e, :p, :at)"
            ),
            rows,
        )


def _old_removal(
    store: DuplicateRecoveryEventStore,
    *,
    operation_id: str,
    kind: str,
    source: Path,
    recovery: Path,
    payload: bytes,
) -> None:
    details = {
        "path": str(source),
        "size_bytes": len(payload),
        "destination": "managed_recovery",
        "recovery_path": str(recovery),
        "recovery_sha256": hashlib.sha256(payload).hexdigest(),
        "prior_status": "ok",
        "prior_error_message": None,
    }
    if kind == "duplicate_remove":
        details["remaining_group_members"] = 1
    store.append(
        operation_id=operation_id,
        transaction_kind=kind,  # type: ignore[arg-type]
        event_type="STARTED",
        source_path=source,
        message="Confirmed recoverable removal started.",
    )
    store.append(
        operation_id=operation_id,
        transaction_kind=kind,  # type: ignore[arg-type]
        event_type="COMPLETED",
        source_path=source,
        message="File moved to recoverable storage.",
        details=details,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("kind", ["library_delete", "duplicate_remove"])
def test_restore_finds_an_old_removal_behind_newer_folder_art_events(
    tmp_path: Path, kind: str
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    source = tmp_path / "Music" / "Same Folder Copy.mp3"
    source.parent.mkdir(parents=True)
    payload = b"MP3-CLEANER-SYNTHETIC-AUDIO" * 32
    source.write_bytes(payload)
    identity = source.stat()
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=source,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        repository.mark_source_unavailable(path=source, reason="Moved to managed recovery.")
        session.commit()
    recovery = tmp_path / "Recovery" / "library-delete-recovery" / ("1" * 32) / source.name
    recovery.parent.mkdir(parents=True)
    recovery.write_bytes(payload)
    source.unlink()
    store = DuplicateRecoveryEventStore(service.session_factory)
    old_operation = "a" * 32
    try:
        _old_removal(
            store,
            operation_id=old_operation,
            kind=kind,
            source=source,
            recovery=recovery,
            payload=payload,
        )
        _add_folder_art_events(service.engine, count=NEWER_FOLDER_ART_OPERATIONS)
        newest = {event.operation_id for event in store.list_recent(limit=1000)}
        assert old_operation not in newest  # outside the window the old code searched

        result = service.invoke("duplicates.restore", {"operation_id": old_operation})
        history = service.history(limit=100)
    finally:
        service.close()

    assert source.read_bytes() == payload
    assert result["receipt"]["path"] == str(source)
    assert not recovery.exists()
    # History keeps the removal and its restore, and lists the folder-art events apart.
    other = {event["operation_id"] for event in history["duplicate_recovery"]}
    assert old_operation in other
    assert {event["display_kind"] for event in history["folder_art_recovery"]} == {
        "folder_artwork_quarantine"
    }
    assert all(
        event["display_kind"] != "folder_artwork_quarantine"
        for event in history["duplicate_recovery"]
    )


def test_a_folder_art_operation_is_restored_by_its_own_operation(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        _add_folder_art_events(service.engine, count=1)
        with pytest.raises(ValueError, match="Restore it from Folder Artwork"):
            service.restore_duplicate("0" * 31 + "1")
        with pytest.raises(ValueError, match="Unknown completed"):
            service.restore_duplicate("not-an-operation")
    finally:
        service.close()


def test_recovery_check_finds_an_old_library_delete_behind_newer_folder_art_events(
    tmp_path: Path,
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    store = DuplicateRecoveryEventStore(service.session_factory)
    source = tmp_path / "Music" / "Old.mp3"
    target = tmp_path / "Music" / "Current.mp3"
    target.parent.mkdir(parents=True)
    payload = b"exact duplicate audio" * 64
    target.write_bytes(payload)
    recovery = tmp_path / "Recovery" / "library-delete-recovery" / ("2" * 32) / "Old.mp3"
    recovery.parent.mkdir(parents=True)
    recovery.write_bytes(payload)
    old_operation = "b" * 32
    try:
        _old_removal(
            store,
            operation_id=old_operation,
            kind="library_delete",
            source=source,
            recovery=recovery,
            payload=payload,
        )
        _add_folder_art_events(service.engine, count=NEWER_FOLDER_ART_OPERATIONS)
        assert old_operation not in {event.operation_id for event in store.list_recent(limit=1000)}
        file_event = FileTransactionEvent(
            sequence=1,
            operation_id="c" * 32,
            event_index=4,
            parent_operation_id=None,
            transaction_kind="file_apply",
            event_type="RECOVERY_REQUIRED",
            payload={
                "source": str(source),
                "target": str(target),
                "source_removal_authorized": True,
            },
            occurred_at=datetime(2026, 10, 3, tzinfo=UTC),
        )

        assert _managed_duplicate_resolution(file_event, store) == old_operation
        if os.name != "nt":
            pytest.skip("Only Windows paths compare without case (the exact path was found).")
        # Another spelling of the same path (case) is found too.
        respelled = replace(
            file_event, payload={**file_event.payload, "source": str(source).upper()}
        )
        assert _managed_duplicate_resolution(respelled, store) == old_operation
    finally:
        service.close()


def test_source_and_batch_lookups_use_the_0060_indexes(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        _add_folder_art_events(service.engine, count=3, batch="e" * 32)
        store = DuplicateRecoveryEventStore(service.session_factory)
        assert len(store.completed_for_batch("e" * 32)) == 3
        found = store.completed_for_source(
            transaction_kind="library_delete", source_path="M:/Music/Main Library/Mixed 1"
        )
        assert [event.operation_id for event in found] == ["0" * 31 + "2"]
        assert found[0].display_kind == "folder_artwork_quarantine"
        respelled = store.completed_for_source(
            transaction_kind="library_delete", source_path="m:\\music\\main library\\MIXED 1"
        )
        assert [event.operation_id for event in respelled] == ["0" * 31 + "2"]
        with service.engine.connect() as connection:
            # The repository's own statements, compiled with bound values as they run.
            source_query = select(DuplicateRecoveryEventModel.sequence).where(
                DuplicateRecoveryEventModel.transaction_kind == "library_delete",
                DuplicateRecoveryEventModel.event_type == "COMPLETED",
                payload_path("$.source_path") == "M:/Music/Main Library/Mixed 1",
            )
            batch_query = select(DuplicateRecoveryEventModel.sequence).where(
                payload_path("$.details.batch_operation_id") == "e" * 32,
                DuplicateRecoveryEventModel.transaction_kind == "library_delete",
                DuplicateRecoveryEventModel.event_type == "COMPLETED",
            )
            plans = []
            for query in (source_query, batch_query):
                compiled = query.compile(dialect=connection.dialect)
                plans.append(
                    connection.exec_driver_sql(
                        "EXPLAIN QUERY PLAN " + str(compiled),
                        tuple(compiled.params[name] for name in compiled.positiontup or ()),
                    ).all()
                )
            source_plan, batch_plan = plans
        assert any("ix_duplicate_recovery_event_kind_source" in str(row) for row in source_plan)
        assert any("ix_duplicate_recovery_event_batch" in str(row) for row in batch_plan)
        assert store.load_operation("z" * 32) == ()
    finally:
        service.close()
