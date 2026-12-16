"""0.8.65 verification: a reused process number never blocks an action on a batch.

A batch Undo marks its batch "running" with the number of the process that runs it. The process
that writes is the only one that can run a batch Undo, so for it a mark of another process is
over, even when another program now has that number: Reconcile inventory, the recovery list and
the row settle the batch. "May still be running" is a guess for a process that only reads.

The first test is the verification's probe (672413cf8), renamed.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_stopped_batch_undo import PREVIEW, _stopped_batch

from beatneat.application import stopped_batch_undo as batch_undo
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.recovery_resolution_fields import is_closed


def test_a_dead_run_is_closed_although_its_process_number_is_in_use_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that died leaves the batch saying "running", with the number of the process that
    ran it. When another program now has that number, the batch is taken for "being undone":
    it is left out of the recovery list, Reconcile inventory answers "Its Undo is running",
    and the row offers nothing. Only a restart closes it. The process that acts holds writing,
    so no other process can be running an Undo: a mark of another process is over."""

    service, selections = _library(tmp_path, "process-number", 3)
    try:
        operation_id = _stopped_batch(service, selections, monkeypatch, failing=2)
        bulk_store = BulkFileTransactionEventStore(service.session_factory)
        file_store = FileTransactionEventStore(service.session_factory)
        preview = service.invoke(PREVIEW, {"operation_id": operation_id})
        service.undo_review_apply(preview["files"][0]["member_operation_id"])
        # The run stopped with its program; every file is settled. Its mark names another
        # process, whose number a different, running program has now (this test's parent).
        outcome = batch_undo.BatchUndoOutcome(operation_id=operation_id, run_id="c" * 32)
        run = batch_undo._run_document(outcome, batch_undo.RUNNING, datetime.now(UTC), 2)
        run["process_token"] = "d" * 32
        run["process_id"] = os.getppid()
        batch_undo._record(bulk_store, operation_id, run)
        attention = RecoveryAttentionService(
            file_store=file_store,
            artwork_store=ArtworkTransactionEventStore(service.session_factory),
            bulk_store=bulk_store,
        )
        projection = FileProjectionService(session_factory=service.session_factory)

        result = attention.reconcile_inventory(
            (operation_id,), project_file=projection.project, project_artwork=lambda _id: None
        )

        assert "Its Undo is running" not in result.items[0].detail
        assert is_closed(bulk_store.load_transaction(operation_id)[-1].payload, batch=True)
    finally:
        service.close()


def test_only_a_process_that_reads_counts_another_processes_run_as_running(
    tmp_path: Path,
) -> None:
    """The same mark, of another process that still exists: the process that writes counts it
    over (it alone runs batch Undos); one that only reads shows it as running."""

    from beatneat.application.batch_undo_runs import BATCH_UNDO_KEY, RUNNING, counts_as_running
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.writer_lease import WriterLease

    payload = {
        BATCH_UNDO_KEY: {
            "state": RUNNING,
            "run_id": "e" * 32,
            "process_token": "f" * 32,
            "process_id": os.getppid(),  # a different process that runs now
        }
    }
    database = tmp_path / "inventory.sqlite3"
    writing = create_database(database)
    reading = create_database(database)
    writer = WriterLease(writing, kind="automation API server", heartbeat_seconds=3600)
    reader = WriterLease(reading, kind="desktop", heartbeat_seconds=3600)
    try:
        assert writer.start()
        assert reader.start() is False

        assert not counts_as_running(payload, create_session_factory(writing))
        assert counts_as_running(payload, create_session_factory(reading))
        # Without a lease (a script, a test) the process writes.
        assert not counts_as_running(payload, create_session_factory(create_database(database)))
    finally:
        reader.stop()
        writer.stop()
        writing.dispose()
        reading.dispose()
