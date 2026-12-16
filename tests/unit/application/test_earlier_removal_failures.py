"""Check stopped removals with the real removal intent, current Library and exact backup."""

from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_review_0867t_rename import library

from beatneat.application import volume_reachability
from beatneat.application.companion_removal import CompanionRemoval, recycle_orphan
from beatneat.application.duplicate_recycle import RecoverableFileRemovalService, RemovalJournal
from beatneat.application.earlier_failures import check_earlier_failures
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.repositories import InventoryRepository

__all__ = ["library"]


def _remove(library, *, complete=False):
    factory, root, backup_root = library
    source = _seed_track(factory, root)
    backup_root.mkdir()
    operation = "a" * 32
    store = DuplicateRecoveryEventStore(factory)
    journal = RemovalJournal(store, operation_id=operation, kind="library_delete", source=source)
    receipt = RecoverableFileRemovalService(factory).remove(
        path=source, recovery_directory=backup_root, journal=journal
    )
    assert not source.exists()
    if complete:
        journal.complete(receipt)
    else:
        (initial,) = store.load_operation(operation)
        store.append(
            operation_id=operation,
            event_type="FAILED",
            transaction_kind="library_delete",
            source_path=source,
            message="Synthetic failure",
            details={**initial.payload["details"], "recovery_attention": True},
        )
    return store, operation, source, receipt.recovery_path


def _companion(library, monkeypatch):
    factory, root, backup_root = library
    _seed_track(factory, root)
    source = root / "gone.lrc"
    source.write_bytes(b"lyrics")
    store = DuplicateRecoveryEventStore(factory)
    append = store.append

    def interrupted(**kwargs):
        if kwargs["event_type"] == "COMPLETED":
            raise SystemExit("Synthetic interruption")
        return append(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "append", interrupted)
        with pytest.raises(SystemExit):
            recycle_orphan(
                CompanionRemoval(capture_file_identity(source), (root / "gone.mp3",), True),
                backup_root=backup_root,
                journal=store,
                run_id="d" * 32,
            )
    (intent,) = store.interrupted_companions()
    assert not source.exists()
    store.append(
        operation_id=intent.operation_id,
        event_type="FAILED",
        transaction_kind="library_delete",
        source_path=source,
        message="Synthetic failure",
        details={**intent.payload["details"], "recovery_attention": True},
    )
    return store, intent.operation_id, source, Path(intent.payload["details"]["backup_path"])


@pytest.mark.parametrize("companion", [False, True])
def test_the_original_name_and_recovery_copy_must_agree(library, monkeypatch, companion):
    factory, _, _ = library
    store, operation, source, backup = (
        _companion(library, monkeypatch) if companion else _remove(library)
    )
    before = store.load_operation(operation)
    with monkeypatch.context() as away:
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        assert check_earlier_failures(factory).items[0].finding == "waiting"
    for _ in range(2):
        (row,) = check_earlier_failures(factory).items
        assert row.finding == "removed" and not row.undo
        assert row.operation_id == operation
        assert row.recorded_at == before[-1].occurred_at
        assert row.planned == ("Remove a companion file." if companion else "Remove a song.")
        assert row.outcome == "The change failed."
        assert not source.exists()
        assert store.restorable_library_removals([operation]) == {}
    source.write_bytes(b"different")
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    assert source.read_bytes() == b"different"
    source.rename(source.with_name("parked"))
    moved = backup.rename(backup.with_name("kept"))
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    assert not backup.exists()
    backup.write_bytes(b"x" * moved.stat().st_size)
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    assert store.load_operation(operation) == before
    assert not source.exists() and moved.is_file()


def test_earlier_removal_needs_the_same_inventory_record(library):
    factory, _, _ = library
    _store, _operation, source, _backup = _remove(library)
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=source, size_bytes=7, modified_time_ns=1, status="ok"
        )
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    with factory() as session:
        assert InventoryRepository(session).get_by_path(source).status == "ok"


@pytest.mark.parametrize("new_spelling", [False, True])
def test_a_failed_restore_is_rechecked_only_until_a_successor_completes(
    library, monkeypatch, new_spelling
):
    factory, _, _ = library
    store, operation, source, backup = _remove(library, complete=True)

    def restore(identifier, outcome, name):
        for phase in ("STARTED", outcome):
            store.append(
                operation_id=identifier,
                event_type=phase,
                transaction_kind="duplicate_restore",
                source_path=name,
                message="Synthetic restore",
                details={"parent_operation_id": operation} if phase != "STARTED" else {},
            )

    restore("b" * 32, "FAILED", source)
    (row,) = check_earlier_failures(factory).items
    assert row.finding == "removed" and row.undo
    assert row.recorded_at == store.load_operation("b" * 32)[-1].occurred_at
    assert row.planned == "Restore the removed file." and row.outcome == "Undo failed."
    source.write_bytes(b"occupied")
    assert check_earlier_failures(factory).items[0].finding == "uncertain"
    source.write_bytes(backup.read_bytes())
    assert check_earlier_failures(factory).items[0].finding == "original"
    alias = str(source).swapcase().replace("\\", "/") if new_spelling else source
    restore("c" * 32, "COMPLETED", alias)

    def unexpected(*a, **kw):
        pytest.fail("A completed restore supersedes the old failure before any probe")

    monkeypatch.setattr(volume_reachability, "volume_answers", unexpected)
    assert check_earlier_failures(factory).total == 0


def test_a_history_row_cannot_substitute_for_a_bound_removal_intent(library):
    factory, root, _ = library
    source = _seed_track(factory, root)
    store = DuplicateRecoveryEventStore(factory)
    for phase in ("STARTED", "FAILED"):
        store.append(
            operation_id="f" * 32,
            transaction_kind="library_delete",
            event_type=phase,
            source_path=source,
            message="unbound",
            details={"managed_removal_intent": True, "recovery_attention": True}
            if phase == "FAILED"
            else {},
        )
    report = check_earlier_failures(factory)
    assert report.items[0].finding == "uncertain"
    assert store.restorable_library_removals(["f" * 32]) == {}


def test_cancelled_before_the_check_does_not_open_the_library():
    def offline():
        pytest.fail("A closed dialog or drained writer must not take a new connection.")

    with pytest.raises(InterruptedError):
        check_earlier_failures(offline, cancelled=lambda: True)
