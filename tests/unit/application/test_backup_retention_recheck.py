"""A cleanup preview must still be safe when the user confirms it."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application.test_bulk_metadata_mutation import (
    _authorize,
    _complete_projection,
    _setup_plan,
)

from beatneat.application import volume_reachability
from beatneat.application.backup_retention import BackupRetentionError, BackupRetentionService
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.recovery_check import RecoveryCheckService
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


@pytest.mark.parametrize("clear_all", [False, True])
@pytest.mark.parametrize("marked", [False, True])
def test_a_later_bulk_undo_protects_the_originals_in_an_earlier_cleanup_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clear_all: bool, marked: bool
) -> None:
    """The batch stops after recording intent, before any member or backup has changed."""
    factory, plan = _setup_plan(tmp_path, count=2)
    try:
        groups = BulkFileTransactionEventStore(factory)
        files = FileTransactionEventStore(factory)
        batch = BulkMetadataMutationExecutor(
            event_store=groups,
            file_event_store=files,
            project=lambda op: _complete_projection(files, op),
        )
        originals = {
            m.manifest.source.path: m.manifest.source.path.read_bytes() for m in plan.members
        }
        receipt = batch.apply(plan=plan, authorization=_authorize(plan))
        root = tmp_path / "backups"
        service = BackupRetentionService(factory)
        if clear_all:
            preview = service.preview_clear(backup_root=root)
        else:
            preview = service.preview(
                backup_root=root,
                retention_days=1,
                now=datetime.now(UTC) + timedelta(days=60),
                scope="undo_copies",
            )
        assert preview.operation_count == len(originals)

        class PowerCut(BaseException):
            pass

        def stop(*args, **kwargs):
            raise PowerCut

        with monkeypatch.context() as patch:
            patch.setattr(MetadataMutationExecutor, "undo", stop)
            with pytest.raises(PowerCut):
                batch.undo(receipt)
            patch.setattr(volume_reachability, "volume_answers", lambda *_args, **_kw: False)
            assert not bulk._recover(groups, files).recovery_required
        (interrupted,) = groups.list_incomplete()
        op = interrupted.operation_id
        checks = RecoveryCheckService(factory)
        if marked:
            checks.mark_resolved(op, checks.check(op).facts_token)
        assert service.preview_clear(backup_root=root).kept_for_interrupted == len(originals)

        with pytest.raises(BackupRetentionError) as refused:
            if clear_all:
                BackupRetentionService.execute_clear(preview, destination="permanent")
            else:
                BackupRetentionService.execute(preview, destination="permanent")
        assert refused.value.reason == "plan_changed" and refused.value.next_steps
        if marked:
            checks.undo(op)
        bulk._recover(groups, files)
        assert all(path.read_bytes() == data for path, data in originals.items())
    finally:
        factory.kw["bind"].dispose()
