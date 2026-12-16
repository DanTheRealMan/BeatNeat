"""T1059 (0.8.67): a file another program has open makes a change wait. Synthetic files only.

Python's ``open()`` shares reading and writing but not deleting, as many players and scanners do.
"""

import os

import pytest
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application.test_review_0867t_rename import _plan, library

from beatneat.application import filename_rename as rename
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.pending_file_recovery import retry_file_recovery, waiting_entries
from beatneat.db.file_transaction_repository import FileTransactionEventStore

__all__ = ["library"]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows share modes")


def test_in_use_and_replaced_are_two_answers(tmp_path):
    path = tmp_path / "copy.mp3"
    path.write_bytes(b"ours")
    with path.open("rb"), pytest.raises(PermissionError):
        remove_verified_file_by_handle(path, lambda _descriptor: True)
    assert not remove_verified_file_by_handle(path, lambda _descriptor: False)
    assert path.read_bytes() == b"ours"
    os.chmod(path, 0o444)
    with pytest.raises(PermissionError):
        remove_verified_file_by_handle(path, lambda _descriptor: True)
    os.chmod(path, 0o666)
    assert remove_verified_file_by_handle(path, lambda _descriptor: True)
    assert not remove_verified_file_by_handle(path, lambda _descriptor: True)


@pytest.mark.parametrize("undo", [False, True])
def test_a_rename_says_that_it_waits_and_try_again_now_ends_it(library, undo):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    done = service.execute(plan, confirmation_id=plan.plan_id) if undo else None
    here = [member.target_path if undo else member.source.path for member in plan.members]
    content = [path.read_bytes() for path in here]
    with (
        here[0].open("rb"),
        pytest.raises(rename.FilenameRenameError, match="waits on Home") as refused,
    ):
        if done is not None:
            service.undo(done.operation_id)
        else:
            service.execute(plan, confirmation_id=plan.plan_id)
    assert "Undo" in str(refused.value) or not undo
    ((operation, _label, _at),) = waiting_entries(factory)
    assert retry_file_recovery(factory, operation)["outcome"] == "rolled_back"
    assert [path.read_bytes() for path in here] == content
    others = [member.source.path if undo else member.target_path for member in plan.members]
    assert not any(path.exists() for path in others)


def _interrupted(tmp_path, monkeypatch):
    """A Bulk Apply of three songs. The PC lost power when the second one was staged."""
    factory, plan = bulk._setup_plan(tmp_path, count=3)
    groups = bulk.BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    paths = [member.manifest.source.path for member in plan.members]
    original = [path.read_bytes() for path in paths]
    batch = bulk.BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: bulk._complete_projection(files, op),
    )
    append, prepared = FileTransactionEventStore.append, []

    def stop(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == "PREPARED":
            prepared.append(event)
            if len(prepared) == 2:
                raise SystemExit("the PC lost power")
        return event

    with monkeypatch.context() as patch:
        patch.setattr(FileTransactionEventStore, "append", stop)
        with pytest.raises(SystemExit):
            batch.apply(plan=plan, authorization=bulk._authorize(plan))
    return groups, files, paths, original, prepared[1]


def test_a_group_waits_for_a_song_that_an_earlier_start_gave_up(tmp_path, monkeypatch):
    """The song is already recovery-required. Its staged copy is in use at this start only."""
    groups, files, paths, original, prepared = _interrupted(tmp_path, monkeypatch)
    factory = groups.session_factory
    try:
        for event_type in ("RECOVERY_INTENT", "RECOVERY_REQUIRED"):
            files.append(
                operation_id=prepared.operation_id,
                transaction_kind=prepared.transaction_kind,
                event_type=event_type,
                payload=prepared.payload,
            )
        with open(prepared.payload["staged"], "rb"):
            recover_file_transactions(files)
            assert not bulk._recover(groups, files).recovery_required
            assert "Bulk Apply" in [label for _, label, _ in waiting_entries(factory)]
        recover_file_transactions(files)
        bulk._recover(groups, files)
        assert [path.read_bytes() for path in paths] == original
        assert not waiting_entries(factory)
        assert not files.list_attention()
    finally:
        factory.kw["bind"].dispose()


def test_a_waiting_song_is_settled_by_the_groups_try_again_now(tmp_path, monkeypatch):
    groups, files, paths, original, prepared = _interrupted(tmp_path, monkeypatch)
    factory = groups.session_factory
    try:
        with open(prepared.payload["staged"], "rb"):
            recover_file_transactions(files)
            bulk._recover(groups, files)
            [group] = [op for op, label, _ in waiting_entries(factory) if label == "Bulk Apply"]
            answer = retry_file_recovery(factory, group)
            assert answer["outcome"] == "waiting"
            assert "in use by another program" in answer["detail"]
        recover_interrupted_filename_playlists(factory)  # another family changes nothing
        recover_file_transactions(files)
        bulk._recover(groups, files)
        assert [path.read_bytes() for path in paths] == original
        assert not waiting_entries(factory)
    finally:
        factory.kw["bind"].dispose()
