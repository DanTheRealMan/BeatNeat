"""A person can resolve an actual conflict without losing either version."""

from __future__ import annotations

from contextlib import closing

import pytest
from tests.unit.application.test_album_cover_plan import picture, saved_album
from tests.unit.automation.test_kodi_album_cover_files import (
    PowerLoss,
    _execute,
    _preview,
    _row,
    _undo,
)
from tests.unit.automation.test_review_album_cover_recovery import OLD, _cut

from beatneat.application import plex_nfo_transactions as files
from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.pending_file_recovery import (
    guard_file_paths,
    retry_file_recovery,
    waiting_entries,
)
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.pending_file_recovery import pending_recoveries
from beatneat.db.sidecar_settlements import SettlementStore

CURRENT = picture("green")
OTHER = picture("yellow")


def conflict(service, path, device, monkeypatch, *, earlier=True, current=True, undo=False):
    target = path.parent / "folder.jpg"
    if earlier:
        target.write_bytes(OLD)
    op = _preview(service, path, device, earlier)["confirmation_id"]
    if undo:
        _execute(service, op)
    _cut(service, monkeypatch, "retired", _undo if undo else _execute, op)
    assert not target.exists()
    target.write_bytes(CURRENT)
    factory = service.session_factory
    recover_media_transactions(factory)
    store = AlbumCoverTransactions(factory).store
    parent = store.transaction(op)[-1]
    if parent.phase == ("UNDO_PREPARED" if undo else "PREPARED"):
        # Startup can defer a slow folder check. Retry this setup operation once
        # through the same path as Home, only with its exact waiting receipt.
        (pending,) = pending_recoveries(factory)
        assert pending.family == "album_cover" and pending.operation_id == op
        assert pending.event_sequence == parent.sequence and pending.volumes
        assert target.read_bytes() == CURRENT
        result = retry_file_recovery(factory, op)
        assert result["outcome"] == "recovery_required"
        parent = store.transaction(op)[-1]
    assert parent.phase == "RECOVERY_REQUIRED"
    assert target.read_bytes() == CURRENT
    if not current:
        target.rename(target.with_name("user-kept.jpg"))
    return op, AlbumCoverPlan.deserialize(parent.plan_document)


def settlements(service):
    from beatneat.application.sidecar_settlements import SidecarSettlements

    return SidecarSettlements(service.session_factory)


@pytest.mark.parametrize("earlier,current", [(True, True), (False, True), (True, False)])
@pytest.mark.parametrize("choice", ["restore", "keep"])
def test_both_sides_including_absence_are_choices_and_a_restore_has_undo(
    tmp_path, monkeypatch, earlier, current, choice
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        audio = path.read_bytes()
        op, plan = conflict(service, path, device, monkeypatch, earlier=earlier, current=current)
        runner = settlements(service)
        preview = runner.preview(op)
        assert (preview.current is not None, preview.earlier is not None) == (current, earlier)
        assert preview.can_restore
        assert preview.event.parent_operation_id == op
        receipt = runner.execute(preview.event.operation_id, choice)
        assert not pending_recoveries(service.session_factory)
        assert (plan.target.read_bytes() if plan.target.exists() else None) == (
            (OLD if earlier else None) if choice == "restore" else (CURRENT if current else None)
        )
        with pytest.raises(ValueError):
            runner.execute(preview.event.operation_id, "keep")
        with pytest.raises(ValueError):
            runner.preview(op)
        if choice == "restore":
            assert receipt.phase == "SETTLED"
            retained = plan.backup_path(receipt.operation_id, "saved-2")
            if current:
                assert retained.read_bytes() == CURRENT
            undone = runner.undo(receipt.operation_id)
            assert undone.phase == "UNDONE"
            assert (plan.target.read_bytes() if plan.target.exists() else None) == (
                CURRENT if current else None
            )
            if earlier:
                assert plan.backup_path(receipt.operation_id, "saved-5").read_bytes() == OLD
        else:
            assert receipt.phase == "KEPT"
        with pytest.raises(ValueError):
            runner.undo(receipt.operation_id)
        # The original transaction remains immutable. Its confirmed conflict is no longer a lock.
        assert AlbumCoverTransactions(service.session_factory).store.transaction(op)[-1].phase == (
            "RECOVERY_REQUIRED"
        )
        _execute(service, _preview(service, path, device, current)["confirmation_id"])
        assert path.read_bytes() == audio


@pytest.mark.parametrize("bad", ["missing", "corrupt", "oversize"])
def test_missing_or_corrupt_backup_can_only_keep(tmp_path, monkeypatch, bad):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        backup = plan.backup_path(op, "original")
        if bad == "missing":
            backup.rename(tmp_path / "old.jpg")
        elif bad == "oversize":
            backup.write_bytes(OLD + b"x")
        else:
            backup.write_bytes(b"other")
        runner = settlements(service)
        preview = runner.preview(op)
        assert not preview.can_restore and preview.earlier is None
        with pytest.raises(ValueError):
            runner.execute(preview.event.operation_id, "restore")
        assert runner.execute(preview.event.operation_id, "keep").phase == "KEPT"
        assert plan.target.read_bytes() == CURRENT


@pytest.mark.parametrize(
    "changed", ["target", "earlier", "same bytes", "preview", "clock", "stage", "saved"]
)
def test_a_stale_or_occupied_settlement_refuses_before_retirement(tmp_path, monkeypatch, changed):
    from beatneat.db import sidecar_settlements

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        runner = settlements(service)
        preview = runner.preview(op).event
        token = preview.operation_id
        occupied = None
        if changed == "target":
            plan.target.write_bytes(OTHER)
        elif changed == "earlier":
            plan.backup_path(op, "original").write_bytes(OTHER)
        elif changed == "same bytes":
            plan.target.rename(tmp_path / "kept.jpg")
            plan.target.write_bytes(CURRENT)
        elif changed == "preview":
            runner.preview(op)
        elif changed == "clock":
            monkeypatch.setattr(sidecar_settlements, "time", lambda: preview.occurred_at + 1200)
        else:
            occupied = (
                plan.target.parent / f".{token}.sidecar-2"
                if changed == "stage"
                else plan.backup_path(token, "saved-2")
            )
            occupied.parent.mkdir(parents=True, exist_ok=True)
            occupied.write_bytes(OTHER)
        with pytest.raises(ValueError):
            runner.execute(token, "restore")
        if occupied:
            assert occupied.read_bytes() == OTHER
        assert plan.target.read_bytes() == (OTHER if changed == "target" else CURRENT)
        assert SettlementStore(service.session_factory).transaction(token) == (preview,)


@pytest.mark.parametrize("drift", ["target", "saved", "newer"])
def test_undo_cannot_use_replaced_evidence_or_outlive_a_newer_write(tmp_path, monkeypatch, drift):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch, earlier=drift != "newer")
        runner = settlements(service)
        token = runner.preview(op).event.operation_id
        runner.execute(token, "restore")
        if drift == "target":
            plan.target.write_bytes(OTHER)
        elif drift == "saved":
            plan.backup_path(token, "saved-2").write_bytes(OTHER)
        else:
            assert not plan.target.exists()
            new = _preview(service, path, device)["confirmation_id"]
            _execute(service, new)
            _undo(service, new)
            assert not plan.target.exists()
        with pytest.raises(ValueError):
            runner.undo(token)
        assert (
            not plan.target.exists()
            if drift == "newer"
            else plan.target.read_bytes() == (OTHER if drift == "target" else OLD)
        )
        assert SettlementStore(service.session_factory).transaction(token)[-1].phase == "SETTLED"


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize(
    "boundary", ["intent", "backup", "stage", "prepared", "retired", "published"]
)
def test_restart_at_each_boundary_keeps_every_unproved_file(tmp_path, monkeypatch, boundary, undo):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch, undo=True)
        runner = settlements(service)
        token = runner.preview(op).event.operation_id
        if undo:
            runner.execute(token, "restore")
        write, retire, publish = files._write_new, files._retire, files._publish_without_replace
        advance = SettlementStore.advance

        def stop_on_phase(*args, **kwargs):
            event = advance(*args, **kwargs)
            if (boundary == "intent" and event.phase in {"INTENT_RECORDED", "UNDO_INTENT"}) or (
                boundary == "prepared" and event.phase in {"PREPARED", "UNDO_PREPARED"}
            ):
                raise PowerLoss
            return event

        def stop_on_copy(destination, *args, **kwargs):
            result = write(destination, *args, **kwargs)
            if boundary == ("stage" if destination.parent == plan.target.parent else "backup"):
                raise PowerLoss
            return result

        def stop_on_retire(*args, **kwargs):
            retire(*args, **kwargs)
            if boundary == "retired":
                raise PowerLoss

        def stop_on_publish(*args, **kwargs):
            publish(*args, **kwargs)
            if boundary == "published":
                raise PowerLoss

        with monkeypatch.context() as patch, pytest.raises(PowerLoss):
            patch.setattr(SettlementStore, "advance", stop_on_phase)
            patch.setattr(files, "_write_new", stop_on_copy)
            patch.setattr(files, "_retire", stop_on_retire)
            patch.setattr(files, "_publish_without_replace", stop_on_publish)
            if undo:
                runner.undo(token)
            else:
                runner.execute(token, "restore")
        before, after = (OLD, CURRENT) if undo else (CURRENT, OLD)
        assert not plan.target.exists() or plan.target.read_bytes() in {before, after}
        factory = service.session_factory
        assert len(SettlementStore(factory).pending()) == 1
        recover_media_transactions(factory)
        assert not SettlementStore(factory).pending()
        assert plan.backup_path(op, "original").read_bytes() == OLD
        if boundary in {"retired", "published"}:
            assert plan.target.read_bytes() == after
            assert plan.backup_path(token, "saved-5" if undo else "saved-2").read_bytes() == before
        else:
            assert plan.target.read_bytes() == before
            if undo:
                runner.undo(token)
            else:
                assert runner.preview(op).can_restore
        assert not runner.recover_pending()


@pytest.mark.parametrize("route", ["startup", "button", "guard", "foreign"])
def test_cut_while_replacing_retries_after_folder_returns_and_never_overwrites(
    tmp_path, monkeypatch, route
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        runner = settlements(service)
        token = runner.preview(op).event.operation_id
        with monkeypatch.context() as patch, pytest.raises(PowerLoss):
            patch.setattr(files, "_publish", lambda *_: (_ for _ in ()).throw(PowerLoss()))
            runner.execute(token, "restore")
        assert not plan.target.exists()
        away = plan.target.parent.with_name("unavailable")
        plan.target.parent.rename(away)
        factory = service.session_factory
        try:
            recover_media_transactions(factory)
            assert waiting_entries(factory)[0][:2] == (token, "sidecar settlement")
            assert retry_file_recovery(factory, token)["outcome"] == "waiting"
        finally:
            away.rename(plan.target.parent)
        if route == "button":
            assert retry_file_recovery(factory, token)["outcome"] == "committed"
        elif route == "guard":
            guard_file_paths(factory, [plan.target])
        else:
            if route == "foreign":
                plan.target.write_bytes(OTHER)
            recover_media_transactions(factory)
        assert not pending_recoveries(factory)
        assert plan.backup_path(token, "saved-2").read_bytes() == CURRENT
        assert plan.target.read_bytes() == (OTHER if route == "foreign" else OLD)
        if route == "foreign":
            assert runner.preview(op).can_restore


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("boundary", ["stage", "prepared"])
@pytest.mark.parametrize("foreign", [False, True])
def test_interrupted_choice_removes_only_exact_stages_and_names_the_rest(
    tmp_path, monkeypatch, undo, boundary, foreign
):
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        runner = settlements(service)
        token = runner.preview(op).event.operation_id
        if undo:
            runner.execute(token, "restore")
        stage = plan.target.parent / f".{token}.sidecar-{5 if undo else 2}"
        advance = SettlementStore.advance

        def stop_on_prepare(self, event, phase, *args, **kwargs):
            if phase in {"PREPARED", "UNDO_PREPARED"}:
                if boundary == "prepared":
                    advance(self, event, phase, *args, **kwargs)
                raise PowerLoss
            return advance(self, event, phase, *args, **kwargs)

        with monkeypatch.context() as patch, pytest.raises(PowerLoss):
            patch.setattr(SettlementStore, "advance", stop_on_prepare)
            if undo:
                runner.undo(token)
            else:
                runner.execute(token, "restore")
        assert stage.read_bytes() == (CURRENT if undo else OLD)
        if foreign:
            stage.write_bytes(OTHER)
        recover_media_transactions(service.session_factory)
        assert plan.target.read_bytes() == (OLD if undo else CURRENT)
        head = SettlementStore(service.session_factory).transaction(token)[-1]
        assert head.phase == ("UNDO_ABORTED" if undo else "RECOVERY_REQUIRED")
        if foreign:
            assert stage.read_bytes() == OTHER
            assert head.details["kept_stage"] == str(stage)
            assert str(stage) in _row(service, op)["tracks"][0]["detail"]
        else:
            assert not stage.exists()
            assert not head.details
