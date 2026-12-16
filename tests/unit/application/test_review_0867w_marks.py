"""T1059 (0.8.67): a waiting change that was marked as resolved and then taken back goes on.

Synthetic files only. Each test ends with the same files as if nobody had touched the entry.
"""

import os
import sys
from pathlib import Path

import pytest
from tests.unit.application import test_pending_artwork_recovery as covers
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application import test_pending_file_recovery as tags
from tests.unit.application.test_review_0867t_rename import (
    _head,
    _plan,
    _stop_after_member,
    library,
)

from beatneat.application import filename_recovery, volume_reachability
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.pending_file_recovery import (
    guard_file_paths,
    retry_file_recovery,
    waiting_changes,
    waiting_entries,
)
from beatneat.application.recovery_check import RecoveryCheckError, RecoveryCheckService
from beatneat.db.file_transaction_repository import FileTransactionEventStore

__all__ = ["library"]


def _without_the_drive(monkeypatch, recover):
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
        recover()


def _mark_and_undo(factory, operation_id):
    checks = RecoveryCheckService(factory)
    checks.mark_resolved(operation_id, checks.check(operation_id).facts_token)
    assert not waiting_entries(factory)
    assert "Try again now" in checks.undo(operation_id).detail
    assert [operation for operation, _, _ in waiting_entries(factory)] == [operation_id]


@pytest.mark.parametrize("undo", [False, True])
def test_a_waiting_group_goes_on_after_its_mark_is_undone(tmp_path, monkeypatch, undo):
    if undo:
        groups, files, head, paths = bulk._interruption(tmp_path, 1, terminal=False)
    else:
        groups, files, head, paths = bulk._interrupted_apply(tmp_path, monkeypatch)
    factory = groups.session_factory
    try:
        _without_the_drive(monkeypatch, lambda: bulk._recover(groups, files))
        (waiting,) = waiting_changes(factory)
        assert waiting.needs.startswith(f"{paths[0].name} and 1 more song need ")
        _mark_and_undo(factory, head.operation_id)
        monkeypatch.setattr(
            FileProjectionService,
            "project",
            lambda _self, operation: bulk._complete_projection(files, operation),
        )
        answer = retry_file_recovery(factory, head.operation_id)
        assert answer["outcome"] in {"committed", "rolled_back"}
        members = [files.load_transaction(op) for op in head.payload["member_operation_ids"]]
        for path, events in zip(paths, members, strict=True):
            if events:
                with open(events[0].payload["backup"], "rb") as backup:
                    assert path.read_bytes() == backup.read()
        assert not waiting_entries(factory)
        assert not RecoveryCheckService(factory)._attention.inspect().items
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"])
def test_a_waiting_song_goes_on_after_its_mark_is_undone(tmp_path, monkeypatch, undo, cut):
    for family in ("tags", "cover"):
        place = tmp_path / family
        place.mkdir()
        if family == "tags":
            store, event, _ = tags._cut(place, monkeypatch, undo=undo, cut=cut)
            recover = recover_file_transactions
        else:
            store, event, _ = covers._cut(place, monkeypatch, undo, cut)
            recover = recover_artwork_transactions
        factory = store.session_factory
        _without_the_drive(monkeypatch, lambda recover=recover, store=store: recover(store))
        (waiting,) = waiting_changes(factory)
        assert ".mp3 needs " in waiting.needs and waiting.volumes
        _mark_and_undo(factory, event.operation_id)
        answer = retry_file_recovery(factory, event.operation_id)
        assert answer["outcome"] in {"committed", "rolled_back"}, (family, answer)
        if answer["outcome"] == "rolled_back":
            # An Undo that was taken back leaves the changed version, not the original.
            assert ("The changed version is in place" in answer["detail"]) is undo
            assert ("The original is in place" in answer["detail"]) is not undo
        assert not RecoveryCheckService(factory)._attention.inspect().items


def test_a_mark_in_the_middle_of_a_recovery_keeps_its_recorded_steps(library, monkeypatch):
    """The recovery put one of three songs back, then the drive went. The next ones follow."""
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second", "Third"))
    event = _stop_after_member(library, monkeypatch, service, plan, 1)
    put_back, done = filename_recovery._return_file, []

    def once(*args, **kwargs):
        if done:
            raise PermissionError("in use")
        done.append(args)
        return put_back(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(filename_recovery, "_return_file", once)
        recover_interrupted_filename_playlists(factory)
    _mark_and_undo(factory, event.operation_id)
    assert retry_file_recovery(factory, event.operation_id)["outcome"] == "rolled_back"
    assert all(member.source.path.is_file() for member in plan.members)
    assert not any(member.target_path.exists() for member in plan.members)


def test_a_marked_change_stops_no_write_and_a_changed_song_then_needs_a_person(
    library, monkeypatch
):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    song = plan.members[0].target_path
    _without_the_drive(monkeypatch, lambda: recover_interrupted_filename_playlists(factory))
    checks = RecoveryCheckService(factory)
    token = checks.check(event.operation_id).facts_token
    checks.mark_resolved(event.operation_id, token)
    with pytest.raises(RecoveryCheckError, match="already marked"):
        checks.mark_resolved(event.operation_id, token)
    guard_file_paths(factory, (song,))
    song.write_bytes(b"the person went on with this song")
    checks.undo(event.operation_id)
    assert retry_file_recovery(factory, event.operation_id)["outcome"] == "recovery_required"
    assert _head(factory, event) == "RECOVERY_REQUIRED"
    assert song.read_bytes() == b"the person went on with this song"


def test_a_drive_that_refuses_to_be_listed_keeps_no_change_waiting(library, monkeypatch):
    """The person may use the music folder, but not list the top of the drive. The Rename worked
    there, so its recovery works too. Before, the change waited for ever and blocked its songs."""
    factory, root, _ = library
    service, plan = _plan(library, ("First", "Second"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    scan, top = os.scandir, root.anchor

    def refused(path="."):
        if os.fspath(path) == top:
            raise PermissionError(13, "Access is denied", top)
        return scan(path)

    monkeypatch.setattr(volume_reachability, "_volume_root", lambda *_args: Path(top))
    monkeypatch.setattr(os, "scandir", refused)
    assert not volume_reachability.volume_answers(Path(top))  # a scan's question is as before
    recover_interrupted_filename_playlists(factory)
    assert not waiting_entries(factory)
    assert _head(factory, event) == "ROLLED_BACK"
    assert all(member.source.path.is_file() for member in plan.members)


@pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="verified file retirement")
@pytest.mark.parametrize("moved", [False, True])
def test_the_next_start_removes_only_the_copy_that_the_undo_had_begun(tmp_path, monkeypatch, moved):
    store, event, song = tags._cut(tmp_path, monkeypatch, undo=True)
    written = song.read_bytes()
    with open(event.payload["backup"], "rb") as backup:
        original = backup.read()
    if moved:
        from tests.unit.application.test_v0866_managed_receipts import _only_current_backup

        _only_current_backup(Path(event.payload["backup"]), monkeypatch)
    staged = Path(event.payload["staged"])

    def hidden(name, content, token="a" * 32):
        path = staged.with_name(f".{name}.{token}.tmp")
        path.write_bytes(content)
        return path

    begun = [hidden(staged.name, original[:1000]), hidden(staged.name, original, "b" * 32)]
    other = staged.name.replace(event.operation_id, "c" * 32)
    kept = [
        hidden(staged.name, b"not the original", "d" * 32),
        hidden(other, original[:1000]),  # another Undo's
        hidden(staged.name, original[:1000], "my-own-copy"),
    ]
    recover_file_transactions(store)
    assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert not any(path.exists() for path in begun)
    assert all(path.exists() for path in kept)
    assert song.read_bytes() == written


@pytest.mark.parametrize("back", ["song first", "batch alone"])
def test_one_song_of_a_waiting_batch_is_not_given_up_alone(tmp_path, monkeypatch, back):
    """That ended the batch at the next start: one of three songs kept the new tags for good."""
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
                raise SystemExit("killed")
        return event

    def recover():
        recover_file_transactions(files)
        bulk._recover(groups, files)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(FileTransactionEventStore, "append", stop)
            with pytest.raises(SystemExit):
                batch.apply(plan=plan, authorization=bulk._authorize(plan))
        _without_the_drive(monkeypatch, recover)
        waiting = {label: operation for operation, label, _ in waiting_entries(factory)}
        assert set(waiting) == {"Bulk Apply", "tag change"}
        song, group = waiting["tag change"], waiting["Bulk Apply"]
        checks = RecoveryCheckService(factory)
        check = checks.check(song)
        assert not check.can_mark_resolved and "belongs to a batch" in check.refusal
        with pytest.raises(RecoveryCheckError, match="belongs to a batch"):
            checks.mark_resolved(song, check.facts_token)
        # With the batch given up, its song can be given up too. Both can come back.
        for operation in (group, song):
            checks.mark_resolved(operation, checks.check(operation).facts_token)
        assert not waiting_entries(factory)
        if back == "song first":
            checks.undo(song)
        checks.undo(group)  # a batch goes on with all its songs
        assert len(waiting_entries(factory)) == 2
        recover()
        assert [path.read_bytes() for path in paths] == original
        assert not waiting_entries(factory) and not checks._attention.inspect().items
    finally:
        factory.kw["bind"].dispose()
