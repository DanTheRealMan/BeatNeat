"""Claude review of T1059 (0.8.67): an interrupted Bulk Apply or Undo. Synthetic files only."""

import pytest
from sqlalchemy.exc import OperationalError
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application import test_pending_file_recovery as tags

from beatneat.application import metadata_mutation as mutation
from beatneat.application import volume_reachability
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.pending_file_recovery import retry_file_recovery, waiting_entries


def _finish_by_button(monkeypatch, groups, files, head):
    """What the person does: Try again now until nothing is waiting."""
    monkeypatch.setattr(
        FileProjectionService, "project", lambda self, op: bulk._complete_projection(files, op)
    )
    for _ in range(5):
        waiting = waiting_entries(groups.session_factory)
        if not waiting:
            break
        for operation, _label, _at in waiting:
            retry_file_recovery(groups.session_factory, operation)
    recover_file_transactions(files)
    bulk._recover(groups, files)
    return groups.load_transaction(head.operation_id)[-1].event_type


@pytest.mark.parametrize("stop", ["locked song", "killed"])
def test_a_group_undo_finishes_after_one_song_stopped_before_its_replace(
    tmp_path, monkeypatch, stop
):
    """The recovery puts songs back. One song is held by another program for a moment, or the
    program ends there. The song itself is settled (nothing of it was written), so the group
    can go on with it. ``test_busy_member_after_probe_keeps_group_open`` replaces the whole
    Undo, so the song's own receipt is never written there.
    """
    groups, files, head, paths = bulk._interruption(tmp_path, 0, terminal=False)
    factory = groups.session_factory
    parents = [files.load_transaction(op)[0] for op in head.payload["member_operation_ids"]]
    originals = [mutation.Path(str(p.payload["backup"])).read_bytes() for p in parents]

    def held(**kwargs):
        if stop == "killed":
            raise SystemExit("killed")
        raise PermissionError(13, "The process cannot access the file", str(paths[1]), 32)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(mutation, "_replace_restored_path_with_retry", held)
            if stop == "killed":
                with pytest.raises(SystemExit):
                    bulk._recover(groups, files)
            else:
                assert not bulk._recover(groups, files).recovery_required
        if stop == "killed":
            recover_file_transactions(files)
        assert _finish_by_button(monkeypatch, groups, files, head) == "RECOVERED_COMMITTED"
        assert [path.read_bytes() for path in paths] == originals
    finally:
        factory.kw["bind"].dispose()


def test_a_locked_database_does_not_close_the_group_for_ever(tmp_path, monkeypatch):
    groups, files, head, _paths = bulk._interruption(tmp_path, 1, terminal=False)
    factory = groups.session_factory
    busy = True

    def project(operation_id):
        if busy:
            raise OperationalError("UPDATE", {}, Exception("database is locked"))
        bulk._complete_projection(files, operation_id)

    try:
        bulk.recover_bulk_file_transactions(
            event_store=groups, file_event_store=files, project=project
        )
        busy = False
        assert groups.load_transaction(head.operation_id)[-1].event_type != "RECOVERY_REQUIRED"
        assert _finish_by_button(monkeypatch, groups, files, head) == "RECOVERED_COMMITTED"
    finally:
        factory.kw["bind"].dispose()


def test_a_batch_with_one_waiting_song_is_refused_before_it_writes_the_others(
    tmp_path, monkeypatch
):
    """Without a first look at all its songs the batch writes 199 of them and puts them back."""
    factory, plan = bulk._setup_plan(tmp_path, count=3)
    groups, files = (
        bulk.BulkFileTransactionEventStore(factory),
        tags.FileTransactionEventStore(factory),
    )
    blocked = plan.members[2].manifest.source.path
    from beatneat.application import pending_file_recovery

    guard = pending_file_recovery.guard_file_paths

    def one_waits(factory, paths, refusal=ValueError):
        paths = tuple(paths)
        if blocked in paths:
            raise refusal("An interrupted tag change of this song is waiting for the drive.")
        guard(factory, paths, refusal)

    monkeypatch.setattr(pending_file_recovery, "guard_file_paths", one_waits)
    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: True)
    applied = []
    apply = MetadataMutationExecutor.apply

    def counted(self, **kwargs):
        receipt = apply(self, **kwargs)
        applied.append(receipt.source_path.name)
        return receipt

    monkeypatch.setattr(MetadataMutationExecutor, "apply", counted)
    batch = bulk.BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: bulk._complete_projection(files, op),
    )
    try:
        with pytest.raises(Exception, match="waiting"):
            batch.apply(plan=plan, authorization=bulk._authorize(plan))
        assert applied == [], f"{len(applied)} songs were written, then put back"
    finally:
        factory.kw["bind"].dispose()
