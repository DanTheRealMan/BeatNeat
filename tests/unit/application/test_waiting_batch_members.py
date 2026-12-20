"""A pending batch must keep all its active restores together, including replacements."""

import pytest
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.db.test_filename_recovery_migration import _INSERT

from beatneat.application import volume_reachability
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.pending_file_recovery import waiting_entries
from beatneat.application.recovery_check import RecoveryCheckService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.pending_file_recovery import (
    defer_recovery,
    mark_waiting,
    marked_changes,
    pending_recoveries,
    reopen_marked,
)


def _interrupt_restore(groups, files, monkeypatch):
    append = FileTransactionEventStore.append

    def interrupt(store, **kwargs):
        event = append(store, **kwargs)
        if event.transaction_kind == "file_undo" and event.event_type == "INTENT_RECORDED":
            raise SystemExit("power loss")
        return event

    with monkeypatch.context() as cut, pytest.raises(SystemExit, match="power loss"):
        cut.setattr(FileTransactionEventStore, "append", interrupt)
        bulk._recover(groups, files)
    (restore,) = files.list_incomplete()
    return restore.operation_id


@pytest.mark.parametrize("compensation", [True, False])
@pytest.mark.parametrize("mark_batch_first", [False, True])
def test_an_interrupted_restore_belongs_to_its_waiting_batch(
    tmp_path, monkeypatch, compensation, mark_batch_first
):
    if compensation:
        groups, files, head, _ = bulk._interrupted_apply(tmp_path, monkeypatch)
    else:
        groups, files, head, _ = bulk._interruption(tmp_path, 0, terminal=False)
    factory = groups.session_factory

    try:
        if not compensation:
            # The first restore gave up before promotion. The batch retries with a new id.
            first = _interrupt_restore(groups, files, monkeypatch)
            recover_file_transactions(files)
            assert files.load_transaction(first)[-1].event_type == "RECOVERED_NOT_PROMOTED"
        restore = _interrupt_restore(groups, files, monkeypatch)
        assert restore not in head.payload.get("undo_operation_ids", ())
        with monkeypatch.context() as offline:
            offline.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
            recover_file_transactions(files)
            bulk._recover(groups, files)

        def waiting():
            return {operation for operation, _label, _at in waiting_entries(factory)}

        assert waiting() == {head.operation_id, restore}
        checks = RecoveryCheckService(factory)
        if mark_batch_first:
            # Marking a waiting Bulk Undo also pauses its unfinished restores.
            for operation in (head.operation_id, restore) if compensation else (head.operation_id,):
                checks.mark_resolved(operation, checks.check(operation).facts_token)
            assert not waiting()
            if not compensation:
                from beatneat.application.recovery_check import RecoveryCheckError

                child = checks.check(restore)
                assert not child.can_undo
                with pytest.raises(RecoveryCheckError, match="batch"):
                    checks.undo(restore)
                assert not waiting()
            checks.undo(head.operation_id)
            assert waiting() == {head.operation_id, restore}
        else:
            check = checks.check(restore)
            assert not check.can_mark_resolved and "belongs to a batch" in check.refusal
    finally:
        factory.kw["bind"].dispose()


def test_reopening_a_batch_leaves_a_different_journal_with_the_same_id_alone(tmp_path):
    groups, _, head, _ = bulk._interruption(tmp_path, 0, terminal=False)
    factory = groups.session_factory
    operation = head.payload["member_operation_ids"][0]
    try:
        with factory.kw["bind"].begin() as db:
            db.exec_driver_sql(_INSERT, (operation, 1, "INTENT_RECORDED", "b" * 64))
            sequence = db.exec_driver_sql(
                "SELECT sequence FROM filename_rename_events"
            ).scalar_one()
        defer_recovery(factory, "rename", operation, sequence, [tmp_path])
        defer_recovery(factory, "bulk", head.operation_id, head.sequence, [tmp_path])
        for waiting in pending_recoveries(factory):
            mark_waiting(factory, waiting, "checked")
        (batch,) = marked_changes(factory, head.operation_id)
        reopen_marked(factory, batch)
        assert [mark.family for mark in marked_changes(factory)] == ["rename"]
    finally:
        factory.kw["bind"].dispose()
