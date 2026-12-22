"""The two joined journals must contribute exact, independently covered scan positions."""

from contextlib import closing
from dataclasses import replace

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import conflict, settlements
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _undo

from beatneat.db.media_server_follow_up import server_scope
from beatneat.db.media_server_receipts import verify_scan_receipts
from beatneat.db.navidrome_scan_state import (
    read_verified_scan,
    save_scan_result,
    start_scan_tracking,
    waiting_changes,
)

_ADDRESS = "https://player.example.test"
_SCOPE = server_scope("navidrome", _ADDRESS)


def _start(factory):
    with factory.begin() as session:
        start_scan_tracking(session, _ADDRESS)


def _prove(factory, operation, journal, phase, path, kind):
    assert waiting_changes(factory, _SCOPE)[0] == 1
    scan = read_verified_scan(factory, _SCOPE)
    (event,) = scan.snapshot.events
    assert (event.journal, event.operation_id, event.event_type) == (journal, operation, phase)
    (receipt,) = scan.receipts
    assert not receipt.unverified
    assert receipt.changes == ((str(path), kind),)
    assert save_scan_result(factory, scan.snapshot, proven_at=12345, proof_kind="quick")
    assert waiting_changes(factory, _SCOPE)[0] == 0


def test_album_cover_write_and_removal_each_need_a_new_scan(tmp_path):
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        _start(factory)
        preview = _preview(service, track, device)
        assert waiting_changes(factory, _SCOPE)[0] == 0
        token = _execute(service, preview["confirmation_id"])["operation_id"]
        path = track.parent / "folder.jpg"
        journal = "album_cover_file_events"
        _prove(factory, token, journal, "COMMITTED", path, "created")
        _undo(service, token)
        _prove(factory, token, journal, "UNDONE", path, "deleted")


@pytest.mark.parametrize(
    ("earlier", "current", "restore_kind", "undo_kind"),
    [
        (True, True, "modified", "modified"),
        (False, True, "deleted", "created"),
        (True, False, "created", "deleted"),
    ],
)
def test_settlement_and_undo_follow_the_parent_target(
    tmp_path, monkeypatch, earlier, current, restore_kind, undo_kind
):
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        parent, plan = conflict(
            service, track, device, monkeypatch, earlier=earlier, current=current
        )
        _start(factory)
        runner = settlements(service)
        token = runner.preview(parent).event.operation_id
        assert waiting_changes(factory, _SCOPE)[0] == 0
        runner.execute(token, "restore")
        journal = "reviewed_sidecar_settlement_events"
        _prove(factory, token, journal, "SETTLED", plan.target, restore_kind)
        runner.undo(token)
        _prove(factory, token, journal, "UNDONE", plan.target, undo_kind)


@pytest.mark.parametrize("settle", [False, True], ids=["album", "settlement"])
def test_unproved_sidecar_retains_only_its_own_reread_hint(tmp_path, monkeypatch, settle):
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        if settle:
            parent, plan = conflict(service, track, device, monkeypatch, earlier=True, current=True)
            target = plan.target
            runner = settlements(service)
            _start(factory)
            runner.execute(runner.preview(parent).event.operation_id, "restore")
        else:
            target = track.parent / "folder.jpg"
            _start(factory)
            _execute(service, _preview(service, track, device)["confirmation_id"])
        (event,) = read_verified_scan(factory, _SCOPE).snapshot.events
        # A bad sequence cannot prove a write. It must not consult an unrelated
        # format-conversion journal to find the folder that may need a reread.
        with factory() as session:
            (hint,) = verify_scan_receipts(session, [replace(event, sequence=event.sequence + 1)])
        assert hint.unverified and not (hint.changes or hint.moves)
        assert hint.restored == hint.identity_paths == (str(target),)


def test_keep_changes_no_file_and_does_not_claim_a_scan(tmp_path, monkeypatch):
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        parent, _ = conflict(service, track, device, monkeypatch)
        _start(factory)
        runner = settlements(service)
        runner.execute(runner.preview(parent).event.operation_id, "keep")
        assert waiting_changes(factory, _SCOPE)[0] == 0
        assert not read_verified_scan(factory, _SCOPE).receipts


@pytest.mark.migration_round_trip
def test_both_journals_extend_saved_positions_including_disabled_connections(tmp_path):
    import json

    from alembic import command
    from tests.unit.db.test_album_cover_file_migration import _config

    from beatneat.db.engine import create_database

    path = tmp_path / "scan-progress.sqlite"
    config = _config(path)
    engine = create_database(path)
    old = "0179_playlist_file_events"
    original = {"file_transaction_events": 23}
    journals = {
        "album_cover_file_events": 0,
        "reviewed_sidecar_settlement_events": 0,
        "album_move_events": 0,
    }
    try:
        engine.dispose()
        command.downgrade(config, old)
        with engine.begin() as connection:
            for scope, proof in (("a" * 64, True), ("b" * 64, False)):
                connection.exec_driver_sql(
                    "INSERT INTO navidrome_scan_state "
                    "(server_scope,starting_positions,covered_positions,proven_at,proof_kind) "
                    "VALUES (?,?,?,?,?)",
                    (
                        scope,
                        json.dumps(original),
                        json.dumps(original) if proof else None,
                        123 if proof else None,
                        "quick" if proof else None,
                    ),
                )
        for action, revision, expected in (
            (command.upgrade, "head", original | journals),
            (command.downgrade, old, original),
        ):
            engine.dispose()
            action(config, revision)
            with engine.connect() as connection:
                rows = connection.exec_driver_sql(
                    "SELECT starting_positions, covered_positions, proven_at "
                    "FROM navidrome_scan_state ORDER BY server_scope"
                ).all()
            assert [json.loads(row[0]) for row in rows] == [expected, expected]
            assert json.loads(rows[0][1]) == expected and rows[0][2] == 123
            assert rows[1][1:] == (None, None)
    finally:
        engine.dispose()
