"""Claude review of T1059 (0.8.67): interrupted Renames that end stuck or in the wrong state.

Synthetic libraries only. Each test stops the real writer, then runs the real recovery.
"""

from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track

from beatneat.application import filename_recovery, volume_reachability
from beatneat.application import filename_rename as rename
from beatneat.application.filename_playlist_recovery import (
    guard_rename_paths,
    recover_interrupted_filename_playlists,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore


@pytest.fixture
def library(tmp_path):
    engine = create_database(tmp_path / "library.sqlite3")
    factory = create_session_factory(engine)
    try:
        yield factory, tmp_path / "music", tmp_path / "backups"
    finally:
        engine.dispose()


def _plan(library, names, template="{album}/{title}.mp3"):
    factory, root, backups = library
    paths = tuple(
        _seed_track(factory, root, name=f"incoming/{name}.mp3", title=name) for name in names
    )
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        paths, naming_template=template, include_disc_when_single=False, backup_root=backups
    ).plan
    return service, plan


def _stop_after_member(library, monkeypatch, service, plan, index):
    """The process ends right after the given member's event."""
    append = FilenameRenameEventStore.append

    def stop(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == "MEMBER_COMMITTED" and kwargs["payload"]["member_index"] == index:
            raise SystemExit("killed")
        return event

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", stop)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    (event,) = FilenameRenameEventStore(library[0]).list_incomplete()
    return event


def _head(factory, event):
    return FilenameRenameEventStore(factory).load_transaction(event.operation_id)[-1].event_type


def test_a_share_that_goes_away_during_recovery_keeps_the_rename_waiting(library, monkeypatch):
    """The share answers the first look and is gone for the next read (WinError 53)."""
    factory, root, _ = library
    service, plan = _plan(library, ("First", "Second"))
    event = _stop_after_member(library, monkeypatch, service, plan, 0)
    gone = False
    validate, lstat = filename_recovery._validate_chain, Path.lstat

    def lose_the_share(*args):
        nonlocal gone
        result = validate(*args)
        gone = True
        return result

    def read(path, *args, **kwargs):
        if gone and path.is_relative_to(root):
            raise OSError(22, "The network path was not found", str(path), 53)
        return lstat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(filename_recovery, "_validate_chain", lose_the_share)
        patch.setattr(filename_recovery, "_assert_no_reparse_components", lambda path: None)
        patch.setattr(Path, "lstat", read)
        patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: not gone)
        recover_interrupted_filename_playlists(factory)

    assert _head(factory, event) == "MEMBER_COMMITTED", "a lost share became a final judgement"
    recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) == "ROLLED_BACK"
    assert all(m.source.path.is_file() and not m.target_path.exists() for m in plan.members)


def test_a_kill_after_the_writers_own_rollback_is_recovered(library, monkeypatch):
    """The second song fails, the writer puts the first one back, then the process ends.

    Every song is back with its exact bytes. The put-back song is a copy (a new file object).
    """
    factory, _, _ = library
    service, plan = _plan(library, ("First", "Second"))
    second = plan.members[1].source.path
    original = {m.source.path: m.source.path.read_bytes() for m in plan.members}
    append, move = FilenameRenameEventStore.append, rename.FilenameRenameService._move_member

    def fail_on_second(member, **kwargs):
        if member.source.path == second:
            raise rename.FilenameRenameError("another program holds the file")
        return move(member, **kwargs)

    def stop(store, **kwargs):
        if kwargs["event_type"] == "ROLLED_BACK":
            raise SystemExit("killed")
        return append(store, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(rename.FilenameRenameService, "_move_member", staticmethod(fail_on_second))
        patch.setattr(FilenameRenameEventStore, "append", stop)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    assert {p: p.read_bytes() for p in original} == original
    (event,) = FilenameRenameEventStore(factory).list_incomplete()
    recover_interrupted_filename_playlists(factory)
    assert {p: p.read_bytes() for p in original} == original
    assert _head(factory, event) == "ROLLED_BACK"


@pytest.mark.parametrize("stop_at", ["copying", "published"])
def test_an_interrupted_recovery_to_another_drive_can_be_repeated(library, monkeypatch, stop_at):
    """The recovery folder is on another drive than the music, so setting aside is a copy."""
    factory, root, _ = library
    service, plan = _plan(library, ("First",))
    member = plan.members[0]
    source, target = member.source.path, member.target_path
    original = source.read_bytes()

    def killed(*args, **kwargs):
        raise SystemExit("killed")

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_remove_verified_source", killed)
        with pytest.raises(SystemExit):
            service.execute(plan, confirmation_id=plan.plan_id)
    assert source.read_bytes() == target.read_bytes() == original
    (event,) = FilenameRenameEventStore(factory).list_incomplete()

    def across_drives(old, new, **proof):
        if old.is_relative_to(root) != new.is_relative_to(root):
            raise OSError(18, "Not the same device", str(old), 17, str(new))
        publish(old, new, **proof)

    publish, copy = rename._publish_without_replace, rename._verified_copy
    monkeypatch.setattr(filename_recovery, "_publish_without_replace", across_drives)

    def partial(old, new, expected, **proof):
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_bytes(old.read_bytes()[:5])
        raise SystemExit("killed")

    with monkeypatch.context() as patch:
        if stop_at == "copying":
            patch.setattr(rename, "_verified_copy", partial)
        else:
            patch.setattr(rename, "_remove_verified_source", killed)
        with pytest.raises(SystemExit):
            recover_interrupted_filename_playlists(factory)
    assert copy is rename._verified_copy
    assert source.read_bytes() == original

    recover_interrupted_filename_playlists(factory)
    assert source.read_bytes() == original
    assert (_head(factory, event), target.exists()) == ("ROLLED_BACK", False)


def test_old_failed_renames_do_not_return_as_unresolvable_notices(library, monkeypatch):
    """0.8.65 closed a Rename RECOVERY_REQUIRED. The person renamed the song again since."""
    from beatneat.application.recovery_check import RecoveryCheckService

    factory, _, _ = library
    service, plan = _plan(library, ("First",))
    store = FilenameRenameEventStore(factory)
    owner = "a" * 32
    audio, companions = rename._backup_paths(plan, owner)
    payload = rename._event_payload(plan, audio, companions, fields_set=True)
    for kind in ("INTENT_RECORDED", "RECOVERY_REQUIRED"):
        store.append(
            operation_id=owner,
            transaction_kind="filename_apply",
            event_type=kind,
            payload=payload,
        )
    service.execute(plan, confirmation_id=plan.plan_id)
    assert plan.members[0].target_path.is_file()
    checks = RecoveryCheckService(factory)
    items = checks._attention.inspect().items
    resolvable = [checks.check(item.operation_id).can_mark_resolved for item in items]
    assert not items or all(resolvable), [item.detail for item in items]


def test_a_write_to_another_song_does_not_put_back_a_whole_rename(library, monkeypatch):
    """Ruling 0793: one tag correction must not set off a group's restores."""
    factory, root, _ = library
    names = tuple(f"Song {i}" for i in range(6))
    service, plan = _plan(library, names)
    event = _stop_after_member(library, monkeypatch, service, plan, 4)
    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
        recover_interrupted_filename_playlists(factory)
    assert _head(factory, event) == "MEMBER_COMMITTED"
    moved = []
    step = filename_recovery._return_file
    monkeypatch.setattr(
        filename_recovery, "_return_file", lambda *args: (moved.append(args[0]), step(*args))
    )
    guard_rename_paths(factory, (root / "elsewhere" / "Unrelated.mp3",))
    assert len(moved) == 0, f"a write to an unrelated song moved {len(moved)} files back"


def test_a_locked_database_at_the_end_does_not_block_the_song_until_restart(library, monkeypatch):
    """Files are put back, then the final event cannot be written (database is locked)."""
    from sqlalchemy.exc import OperationalError

    factory, _, _ = library
    service, plan = _plan(library, ("First",))
    source = plan.members[0].source.path
    append = FilenameRenameEventStore.append

    def locked(store, **kwargs):
        if kwargs["event_type"] in {"MEMBER_COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}:
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return append(store, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", locked)
        with pytest.raises(OperationalError):
            service.execute(plan, confirmation_id=plan.plan_id)
    assert source.is_file()
    from beatneat.application.pending_file_recovery import waiting_entries

    try:
        guard_rename_paths(factory, (source,))
    except ValueError as refused:
        assert waiting_entries(factory), (
            f"refused ({refused}) with nothing on Home and no Try again now"
        )
