"""An album move and its Undo both require Navidrome to read the two folders."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.application.test_move_without_copy import _album, _interrupted, _plan
from tests.unit.application.test_navidrome_scan_worker import (
    _connection,
    _run,
    _save,
    _Scanner,
    _status,
)
from tests.unit.db.test_media_server_receipts import ENTRY, RUN, database
from tests.unit.db.test_navidrome_conversion_moves import _prove
from tests.unit.db.test_navidrome_scan_state import SCOPE

from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.db.engine import SessionFactory
from beatneat.db.media_server_receipts import (
    media_changes_for_operation,
    media_moves_for_operation,
    media_writer_for_operation,
)
from beatneat.db.move_journal import MoveJournal, append_in, record_intent
from beatneat.db.navidrome_moves import incoming_move, moved_paths_since
from beatneat.db.navidrome_scan_state import read_scan_snapshot, read_verified_scan, waiting_changes
from beatneat.providers.media_server_navidrome import NavidromeScanTarget

__all__ = ["database"]


def test_each_commit_scans_both_folders_and_proves_the_actual_direction(
    database: SessionFactory, tmp_path: Path
) -> None:
    connection = _connection(tmp_path)
    _save(database, connection)
    _prove(database)
    root, pairs = _album(tmp_path)
    mover = MoveWithoutCopy(database, projection=None)
    expected = [(str(before), str(after)) for _, before, after in pairs]
    for operation in (ENTRY, RUN):
        before_commit = read_scan_snapshot(database, SCOPE)
        if operation == ENTRY:
            result = mover.execute(_plan(root, pairs), operation_id=ENTRY)
        else:
            result = mover.undo(ENTRY, undo_id=RUN)
            expected = [(new, old) for old, new in reversed(expected)]
            assert not media_changes_for_operation(database, ENTRY)
        assert result.outcome == "committed"
        count, snapshot = waiting_changes(database, SCOPE)
        assert count == 1
        assert incoming_move(database, before_commit, {expected[0][1]}.__contains__)
        assert not incoming_move(database, snapshot, lambda _: True)
        paths = {path for pair in expected for path in pair}
        assert set(moved_paths_since(database, snapshot)) == paths
        assert media_writer_for_operation(database, operation) == "rename"
        changes, moves = media_moves_for_operation(database, operation)
        assert list(moves) == expected
        assert set(changes) == {
            item for old, new in expected for item in ((old, "deleted"), (new, "created"))
        }
        (receipt,) = read_verified_scan(database, SCOPE).receipts
        assert receipt.operation_id == operation and not receipt.unverified
        assert receipt.changes == changes and receipt.moves == moves
        assert set(receipt.restored) == paths
        scanner = _Scanner(_status(), _status(1), _status(2, "full-selective"))
        assert _run(database, scanner, connection)["status"] == "proven"
        assert scanner.requests[0] == () and len(scanner.requests) == 2
        assert set(scanner.requests[1]) == {
            NavidromeScanTarget(3, "Incoming"),
            NavidromeScanTarget(3, "The Alders/Coastlines"),
        }
        assert waiting_changes(database, SCOPE)[0] == 0
        assert not set(moved_paths_since(database, read_scan_snapshot(database, SCOPE)))


@pytest.mark.parametrize("finish", [False, True])
def test_only_a_recovery_commit_after_the_scan_needs_both_folders(
    database: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finish: bool
) -> None:
    connection = _connection(tmp_path)
    _save(database, connection)
    root, pairs = _album(tmp_path)
    op = _interrupted(
        database, _plan(root, pairs), monkeypatch, "journal", count=4 if finish else 1
    )
    _prove(database)
    assert not media_changes_for_operation(database, op)
    assert waiting_changes(database, SCOPE)[0] == 0
    recovered = MoveWithoutCopy(database, projection=None).recover_pending()
    count, snapshot = waiting_changes(database, SCOPE)
    if finish:
        assert recovered.committed == (op,) and count == 1
        assert str(pairs[0][2]) in set(moved_paths_since(database, snapshot))
        # A quick scan cannot stand in for a full reread of the two folders.
        scanner = _Scanner(_status(), _status(1), _status(2))
        assert _run(database, scanner, connection)["reason"] == "unconfirmed"
        assert len(scanner.requests[1]) == 2
        assert waiting_changes(database, SCOPE)[0] == 1
    else:
        assert recovered.rolled_back == (op,) and count == 0
        assert not media_changes_for_operation(database, op)
        assert not set(moved_paths_since(database, snapshot))


def test_an_undo_cannot_borrow_an_unrelated_committed_move(
    database: SessionFactory, tmp_path: Path
) -> None:
    _save(database, _connection(tmp_path))
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    mover = MoveWithoutCopy(database, projection=None)
    assert mover.execute(plan, operation_id=ENTRY).outcome == "committed"
    original = MoveJournal(database).load(ENTRY)
    assert original is not None
    # Correct plan digest and checked member count, but the wrong direction.
    with database.begin() as session:
        record_intent(
            session,
            operation_id=RUN,
            kind="undo",
            parent_operation_id=ENTRY,
            run_id=None,
            album_key=plan.album_key,
            plan_digest=plan.digest,
            document={**original.document, "kind": "undo"},
            member_count=len(pairs),
        )
        for index in range(len(pairs)):
            append_in(session, RUN, "MEMBER_MOVED", ordinal=index)
        append_in(session, RUN, "COMMITTED")
    assert not media_changes_for_operation(database, RUN)
    first, second = read_verified_scan(database, SCOPE).receipts
    assert first.moves and not first.unverified
    assert second.unverified and not second.moves and not second.changes
