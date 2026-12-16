"""Second review of T1059 (0.8.67): a Rename interrupted while it takes itself back.

The third song's new name is taken by another program, so the Rename puts the others back.
Then the PC loses power, or the drive goes away, after the second song has its old name again and
before its new one is gone. Both names hold the same bytes, and nobody touched either. The
recovery calls it "The original file object changed", because the writer's put-back is a new file.
"""

import pytest
from tests.unit.application.test_review_0867t_rename import _plan, library

from beatneat.application import filename_rename as rename
from beatneat.application import volume_reachability
from beatneat.application.activity_feed import read_activity
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.pending_file_recovery import waiting_entries
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.repositories import InventoryRepository

__all__ = ["library"]


@pytest.mark.parametrize("cause", ["power", "drive"])
def test_a_rename_cut_off_while_it_puts_its_songs_back_ends_whole(library, monkeypatch, cause):
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second", "Third"))
    _, second, third = plan.members
    before = {member.source.path: member.source.path.read_bytes() for member in plan.members}
    move, remove = service._move_member, rename._remove_verified_source
    away = []

    def refuse(member, **kwargs):
        if away:
            raise OSError(64, "The network name is gone", None, 64)
        if member.source.path == third.source.path:
            raise rename.FilenameRenameError("The new name is taken.")
        return move(member, **kwargs)

    def stop(source, *args, **kwargs):
        if source != second.target_path:  # the put-back of the second song
            return remove(source, *args, **kwargs)
        if cause == "power":
            raise SystemExit("power loss")
        away.append(source)
        raise rename.FilenameRenameError("The source could not be safely retired.")

    with monkeypatch.context() as patch:
        patch.setattr(rename.FilenameRenameService, "_move_member", staticmethod(refuse))
        patch.setattr(rename, "_remove_verified_source", stop)
        patch.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: not away)
        with pytest.raises((SystemExit, rename.FilenameRenameError)):
            service.execute(plan, confirmation_id=plan.plan_id)
    assert cause == "power" or waiting_entries(factory)
    for _ in range(2):
        recover_interrupted_filename_playlists(factory)
    head = FilenameRenameEventStore(factory).list_recent(limit=1)[0]
    assert (head.event_type, *_names(plan, before)) == ("ROLLED_BACK", "old", "old", "old")


def _names(plan, content):
    """Under which names each song is there, with exactly its bytes."""
    return [
        "+".join(
            name
            for name, path in (("old", member.source.path), ("new", member.target_path))
            if path.exists() and path.read_bytes() == content[member.source.path]
        )
        for member in plan.members
    ]


def test_an_undo_cut_off_while_it_takes_itself_back_ends_whole(library, monkeypatch):
    """The first song's old name is taken, so the Undo gives the others their new names again."""
    factory, _, backups = library
    service, plan = _plan(library, ("First", "Second", "Third"))
    content = {member.source.path: member.source.path.read_bytes() for member in plan.members}
    done = service.execute(plan, confirmation_id=plan.plan_id)
    first, second, _ = plan.members
    move, remove = service._move_member, rename._remove_verified_source

    def refuse(member, **kwargs):
        if member.target_path == first.source.path:
            raise rename.FilenameRenameError("The old name is taken.")
        return move(member, **kwargs)

    def stop(source, *args, **kwargs):
        if source == second.source.path:
            raise SystemExit("power loss")
        return remove(source, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(rename.FilenameRenameService, "_move_member", staticmethod(refuse))
        patch.setattr(rename, "_remove_verified_source", stop)
        with pytest.raises(SystemExit):
            service.undo(done.operation_id)
    assert _names(plan, content) == ["new", "old+new", "old"]
    recover_interrupted_filename_playlists(factory)
    head = FilenameRenameEventStore(factory).list_recent(limit=1)[0]
    assert (head.transaction_kind, head.event_type) == ("filename_undo", "ROLLED_BACK")
    assert _names(plan, content) == ["new"] * 3
    # The extra copy is kept in the recovery folder, and Activity says where.
    (kept,) = backups.glob("filename-renames/*/interrupted/*")
    assert kept.read_bytes() == content[second.source.path]
    (entry,) = [e for e in read_activity(factory).entries if e.journal == "rename_recovery"]
    assert str(kept) in entry.detail


def test_a_finished_rename_keeps_no_hidden_copy_of_a_put_back(library, monkeypatch):
    """Every song had its new name. The library refused the record, the put-back began and the PC
    lost power in its first copy. The Rename is finished then, and the half copy goes."""
    factory, root, _ = library
    service, plan = _plan(library, ("First", "Second"))
    content = {member.source.path: member.source.path.read_bytes() for member in plan.members}

    def refuse(*_args, **_kwargs):
        def half(source, target):
            target.write_bytes(source.read_bytes()[:20])
            raise SystemExit("power loss")

        patch.setattr(rename, "_copy_from_stable_handle", half)
        raise ValueError("The record was refused.")

    with monkeypatch.context() as patch:
        patch.setattr(InventoryRepository, "relocate_filename_only", refuse)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    assert list(root.rglob("*rename-stage*"))
    recover_interrupted_filename_playlists(factory)
    assert FilenameRenameEventStore(factory).list_recent(limit=1)[0].event_type == "COMMITTED"
    assert _names(plan, content) == ["new", "new"]
    assert not list(root.rglob("*rename-stage*"))


def test_another_programs_file_under_the_new_name_is_not_taken_for_a_copy(library, monkeypatch):
    """Same place, other bytes: nothing is moved, and a person decides."""
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    first, second = plan.members
    move = service._move_member

    def refuse(member, **kwargs):
        if member.source.path == second.source.path:
            raise rename.FilenameRenameError("The new name is taken.")
        return move(member, **kwargs)

    def stop(*_args, **_kwargs):
        raise SystemExit("power loss")

    with monkeypatch.context() as patch:
        patch.setattr(rename.FilenameRenameService, "_move_member", staticmethod(refuse))
        patch.setattr(rename.FilenameRenameService, "_restore_moves", stop)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    song = first.target_path.read_bytes()
    first.source.path.write_bytes(song)
    first.target_path.write_bytes(b"another program wrote this")
    recover_interrupted_filename_playlists(factory)
    head = FilenameRenameEventStore(factory).list_recent(limit=1)[0]
    assert head.event_type == "RECOVERY_REQUIRED"
    assert first.source.path.read_bytes() == song
    assert first.target_path.read_bytes() == b"another program wrote this"
