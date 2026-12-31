"""Crash after a sidecar stage was created, including an unrelated new arrival."""

import json
from contextlib import closing

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _row
from tests.unit.automation.test_review_album_cover_recovery import OLD, _cut

from beatneat.application import plex_nfo_transactions as runner
from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.album_cover_transactions import AlbumCoverTransactions


def check_offline_publication(service, monkeypatch, operation, confirmation, family, target):
    """Cut local publication before the first rename, keeping a verified stage."""
    from beatneat.application import volume_reachability
    from beatneat.application.pending_file_recovery import retry_file_recovery
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.pending_file_recovery import pending_recoveries

    def cut(*args, **kwargs):
        raise SystemExit("cut before publish")

    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        patch.setattr(runner, "_publish_without_replace", cut)
        service.invoke(operation, confirmation)
    factory = service.session_factory
    op = confirmation["confirmation_id"]
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
        recover_media_transactions(factory)
        (waiting,) = pending_recoveries(factory)
        assert (waiting.family, waiting.operation_id) == (family, op)
        assert retry_file_recovery(factory, op)["outcome"] == "waiting"
    assert not target.exists()
    assert retry_file_recovery(factory, op)["outcome"] == "rolled_back"
    assert not pending_recoveries(factory)
    assert not target.exists()


def test_only_a_previously_required_backup_root_holds_the_operation_open(tmp_path, monkeypatch):
    from beatneat.db.pending_file_recovery import pending_recoveries

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "retired", _execute, op)
        transactions = AlbumCoverTransactions(service.session_factory)
        head = transactions.store.transaction(op)[-1]
        plan = AlbumCoverPlan.deserialize(head.plan_document)
        away = plan.backup_root.with_name("detached-backup-root")
        plan.backup_root.rename(away)
        try:
            transactions.recover_pending()
            assert transactions.store.transaction(op)[-1] == head
            assert pending_recoveries(service.session_factory)
        finally:
            away.rename(plan.backup_root)
        assert transactions.recover_pending() == 1
        assert target.read_bytes() == OLD
        assert not pending_recoveries(service.session_factory)


@pytest.mark.parametrize("state", ["exact", "partial", "other", "changed original"])
def test_interrupted_sidecar_only_retires_the_exact_planned_stage(tmp_path, monkeypatch, state):
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "staged", _execute, op)
        transactions = AlbumCoverTransactions(service.session_factory)
        plan = AlbumCoverPlan.deserialize(transactions.store.transaction(op)[-1].plan_document)
        stage = runner._stage_path(plan, op, "stage")
        assert stage.read_bytes() == data
        if state == "partial":
            stage.write_bytes(data[:12])
        if state == "other":
            stage.write_bytes(b"x" * len(data))
        if state == "changed original":
            target.write_bytes(b"other")
        before = stage.read_bytes()
        expected = target.read_bytes()
        assert transactions.recover_pending() == 1
        assert transactions.recover_pending() == 0
        assert target.read_bytes() == expected
        head = transactions.store.transaction(op)[-1]
        if state == "changed original":
            assert head.phase == "RECOVERY_REQUIRED"
            assert stage.read_bytes() == before
        else:
            assert head.phase == "ABORTED"
            if state == "exact":
                assert not stage.exists()
            else:
                assert stage.read_bytes() == before
                assert head.details["kept_stage"] == str(stage)
                assert stage.name in str(_row(service, op))


@pytest.mark.parametrize("route", ["button", "startup", "guard"])
@pytest.mark.parametrize("failure", ["offline", "locked", "timeout"])
def test_pending_sidecar_keeps_the_exact_intent_until_reconnected(
    tmp_path, monkeypatch, route, failure
):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from beatneat.application import volume_reachability
    from beatneat.application.pending_file_recovery import guard_file_paths, waiting_entries
    from beatneat.db.pending_file_recovery import pending_recoveries

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "retired", _execute, op)
        transactions = AlbumCoverTransactions(factory)
        before = transactions.store.transaction(op)[-1]
        assert before.phase == "PREPARED" and not target.exists()
        request = {"operation_id": op}
        operation = "history.file_recovery.retry"
        with pytest.raises(ValueError, match="waiting"):
            service.invoke(operation, request)
        with monkeypatch.context() as patch:

            def refused(*args, **kwargs):
                if failure == "timeout":
                    raise TimeoutError("read timed out")
                raise PermissionError("file locked")

            if failure == "offline":
                patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            else:
                patch.setattr(runner, "_require_original_backup", refused)
            assert transactions.recover_pending() == 1
            (pending,) = pending_recoveries(factory)
            assert (pending.family, pending.operation_id, pending.event_sequence) == (
                "album_cover",
                op,
                before.sequence,
            )
            assert waiting_entries(factory)[0][:2] == (op, "album cover")
            from beatneat.application.activity_feed import read_home_activity

            (row,) = [e for e in read_home_activity(factory).entries if e.journal == "file_waiting"]
            assert row.operation_ids == (op,)
            volume = str(volume_reachability.volume_root(target))
            drive = volume.rstrip("\\/") or volume
            assert f"{target.name} needs {drive}." in row.detail
            assert "mark the entry" not in row.detail
            assert service.invoke(operation, request)["outcome"] == "waiting"
            with pytest.raises(ValueError, match=r"album cover.*waiting"):
                guard_file_paths(factory, [target])
            assert not target.exists()
            with factory.begin() as session:
                with pytest.raises(IntegrityError):
                    session.execute(
                        text("DELETE FROM pending_file_recovery WHERE family='album_cover'")
                    )
                with pytest.raises(IntegrityError):
                    session.execute(
                        text(
                            "INSERT INTO pending_file_recovery VALUES ('album_cover',:op,:seq,'x')"
                        ),
                        {"op": op, "seq": before.sequence - 1},
                    )
        if route == "button":
            assert service.invoke(operation, request)["outcome"] == "rolled_back"
        elif route == "guard":
            # The drive is back. An unrelated write on it must not start recovery.
            volume_reachability.forget_volume_answers()
            # A write gives the real drive only 0.1 seconds to answer. A busy disk needs longer.
            monkeypatch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: True)
            guard_file_paths(factory, [path])
            assert pending_recoveries(factory) == (pending,)
            guard_file_paths(factory, [target])
        else:
            assert transactions.recover_pending() == 1
        assert not pending_recoveries(factory)
        assert transactions.store.transaction(op)[-1].phase == "ABORTED"
        assert target.read_bytes() == OLD
        with pytest.raises(ValueError, match="waiting"):
            service.invoke(operation, request)


@pytest.mark.parametrize("direct", [True, False])
def test_a_waiting_sidecar_cannot_be_retired_by_a_song_mark(tmp_path, monkeypatch, direct):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from beatneat.application import volume_reachability
    from beatneat.db.pending_file_recovery import mark_waiting, pending_recoveries

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        _cut(service, monkeypatch, "retired", _execute, op)
        monkeypatch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
        assert AlbumCoverTransactions(factory).recover_pending() == 1
        (waiting,) = pending_recoveries(factory)
        assert waiting.family == "album_cover"
        if direct:
            with factory.begin() as session, pytest.raises(IntegrityError):
                session.execute(
                    text(
                        "INSERT INTO waiting_change_marks VALUES "
                        "('album_cover', :op, 1, :seq, 'MARKED', :evidence)"
                    ),
                    {
                        "op": op,
                        "seq": waiting.event_sequence,
                        "evidence": json.dumps({"volumes": waiting.volumes}),
                    },
                )
        else:
            with pytest.raises(ValueError, match="sidecar"):
                mark_waiting(factory, waiting, "test")
        assert pending_recoveries(factory) == (waiting,)
