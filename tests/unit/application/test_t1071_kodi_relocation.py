"""A moved recovery folder still contains the exact original and displaced album covers."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, conflict, settlements
from tests.unit.application.test_v0866_managed_receipts import _read_from_active_root
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _row, _undo
from tests.unit.automation.test_review_album_cover_recovery import OLD, _cut

from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.pending_file_recovery import pending_recoveries


def _move_backups(plan: AlbumCoverPlan, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stand in for an admitted move, retaining the physical identities of all copies."""
    former = plan.backup_root
    active = former.with_name("active")
    former.rename(active)
    _read_from_active_root(former, active, monkeypatch)
    return active


@pytest.mark.parametrize("undo", [False, True], ids=["write", "undo"])
def test_restart_uses_the_moved_backup_after_retirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        if undo:
            _execute(service, op)
        _cut(service, monkeypatch, "retired", _undo if undo else _execute, op)
        assert not target.exists()
        factory = service.session_factory
        store = AlbumCoverTransactions(factory).store
        parent = store.transaction(op)[-1]
        plan = AlbumCoverPlan.deserialize(parent.plan_document)
        active = _move_backups(plan, monkeypatch)
        assert (
            active / plan.backup_path(op, "original").relative_to(plan.backup_root)
        ).read_bytes() == OLD
        recover_media_transactions(factory)
        assert target.is_file() and target.read_bytes() == OLD
        assert not pending_recoveries(factory)
        result = store.transaction(op)[-1]
        assert result.phase == ("UNDONE" if undo else "ABORTED")
        assert result.plan_document == parent.plan_document
        assert not plan.backup_root.exists()


@pytest.mark.parametrize("when", ["before review", "before undo"])
def test_restoration_and_undo_follow_a_moved_copy_without_reviving_the_old_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        runner = settlements(service)
        if when == "before review":
            active = _move_backups(plan, monkeypatch)
        preview = runner.preview(op)
        assert preview.can_restore
        choice = preview.event.operation_id
        assert runner.execute(choice, "restore").phase == "SETTLED"
        assert plan.target.read_bytes() == OLD
        if when == "before undo":
            active = _move_backups(plan, monkeypatch)
        saved = active / plan.backup_path(choice, "saved-2").relative_to(plan.backup_root)
        assert saved.read_bytes() == CURRENT
        assert runner.undo(choice).phase == "UNDONE"
        assert plan.target.read_bytes() == CURRENT
        assert not plan.backup_root.exists()


def test_a_displaced_file_is_saved_in_the_active_recovery_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch, earlier=False)
        # The admitted move can leave a second, empty data folder in place.
        former = plan.backup_root
        active = former.with_name("active")
        active.mkdir()
        _read_from_active_root(former, active, monkeypatch)
        runner = settlements(service)
        choice = runner.preview(op).event.operation_id
        assert runner.execute(choice, "restore").phase == "SETTLED"
        assert not plan.target.exists()
        recorded = plan.backup_path(choice, "saved-2")
        saved = active / recorded.relative_to(former)
        assert not recorded.exists()
        assert saved.read_bytes() == CURRENT
        assert runner.undo(choice).phase == "UNDONE"
        assert plan.target.read_bytes() == CURRENT


@pytest.mark.parametrize("undo", [False, True], ids=["restore", "undo"])
def test_settlement_restart_finds_the_moved_proof_after_retirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    from tests.unit.automation.test_kodi_album_cover_files import PowerLoss

    from beatneat.application import plex_nfo_transactions as files

    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        runner = settlements(service)
        choice = runner.preview(op).event.operation_id
        if undo:
            runner.execute(choice, "restore")

        def stop_before_publish(*args: object) -> None:
            raise PowerLoss

        with monkeypatch.context() as patch, pytest.raises(PowerLoss):
            patch.setattr(files, "_publish", stop_before_publish)
            if undo:
                runner.undo(choice)
            else:
                runner.execute(choice, "restore")
        assert not plan.target.exists()
        _move_backups(plan, monkeypatch)
        recover_media_transactions(service.session_factory)
        assert plan.target.exists() and plan.target.read_bytes() == (CURRENT if undo else OLD)
        assert not pending_recoveries(service.session_factory)
        assert not plan.backup_root.exists()


def test_undo_counts_the_active_recovery_folder_before_saving_another_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, path, device, data = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        target.write_bytes(OLD)
        op = _preview(service, path, device, True)["confirmation_id"]
        _execute(service, op)
        store = AlbumCoverTransactions(service.session_factory).store
        plan = AlbumCoverPlan.deserialize(store.transaction(op)[-1].plan_document)
        active = _move_backups(plan, monkeypatch)
        service.update_settings(
            {
                "backup_directory": str(active),
                "recovery_usage_check": "walk_every_check",
                "recovery_limit_mode": "file_count",
                "recovery_max_file_count": 1,
            }
        )
        # The original is already the one allowed copy.
        original = active / plan.backup_path(op, "original").relative_to(plan.backup_root)
        assert original.read_bytes() == OLD
        with pytest.raises(ValueError):
            _undo(service, op)
        assert target.read_bytes() == data
        assert store.transaction(op)[-1].phase == "COMMITTED"
        service.update_settings({"recovery_max_file_count": 10})
        _undo(service, op)
        assert target.read_bytes() == OLD
        assert not plan.backup_root.exists()


def test_settlement_preview_and_receipt_name_the_active_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        active = _move_backups(plan, monkeypatch)
        service.update_settings({"backup_directory": str(active)})
        prefix = "history.sidecar_settlement."
        preview = service.invoke(prefix + "preview", {"operation_id": op})
        assert preview["earlier"]["state"] == "present" and preview["earlier"]["picture"]
        choice = preview["confirmation_id"]
        parent = plan.backup_path(choice, "saved-2").parent
        expected = active / parent.relative_to(plan.backup_root)
        assert preview["recovery_folder"] == str(expected)
        assert str(expected) in preview["details"]
        result = service.invoke(
            prefix + "execute", {"confirmation_id": choice, "choice": "restore"}
        )
        assert result["recovery_folder"] == str(expected)
        assert (expected / "saved-2.jpg").read_bytes() == CURRENT
        undone = service.invoke(prefix + "undo", {"operation_id": choice})
        assert undone["recovery_folder"] == str(expected)
        assert plan.target.read_bytes() == CURRENT


@pytest.mark.parametrize("settled", [False, True], ids=["conflict", "restored"])
def test_activity_points_to_the_recovery_copy_in_the_admitted_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settled: bool
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        op, plan = conflict(service, path, device, monkeypatch)
        recorded = plan.backup_path(op, "original")
        if settled:
            runner = settlements(service)
            choice = runner.preview(op).event.operation_id
            runner.execute(choice, "restore")
            recorded = plan.backup_path(choice, "saved-2")
        active = _move_backups(plan, monkeypatch)
        copy = active / recorded.relative_to(plan.backup_root)
        assert copy.read_bytes() == (CURRENT if settled else OLD)
        note = _row(service, op)["tracks"][0]["detail"]
        assert str(copy.parent) in note
        assert str(plan.backup_root) not in note
