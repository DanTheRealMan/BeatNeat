"""Claude review of T1059 (0.8.67): tag and cover writes on real drives. Synthetic files only."""

import os
import shutil
import time
from pathlib import Path

import pytest
from tests.unit.application import test_pending_artwork_recovery as covers
from tests.unit.application import test_pending_file_recovery as tags
from tests.unit.application.test_v0865_apply_safety import (
    _apply,
    _complete_projection,
    _identity,
    _in_place_manifest,
)

from beatneat.application import artwork_recovery, file_recovery, volume_reachability
from beatneat.application import metadata_mutation as mutation
from beatneat.application.file_recovery import rollback_copy_path
from beatneat.application.pending_file_recovery import (
    guard_file_paths,
    retry_file_recovery,
    waiting_entries,
)


@pytest.fixture
def new_id_after_rename(monkeypatch):
    """A share that gives a renamed file another file ID (docs/data-safety.md, since 0.7.39)."""
    rename, replace = os.rename, os.replace

    def renew(destination):
        twin = f"{destination}.twin"
        shutil.copy2(destination, twin)
        replace(twin, destination)

    def renamed(source, destination, **kwargs):
        rename(source, destination, **kwargs)
        if Path(destination).is_file():
            renew(destination)

    def replaced(source, destination, **kwargs):
        replace(source, destination, **kwargs)
        if Path(destination).is_file():
            renew(destination)

    monkeypatch.setattr(os, "rename", renamed)
    monkeypatch.setattr(os, "replace", replaced)


def test_undo_of_a_tag_change_on_a_share_that_renumbers_files(tmp_path, new_id_after_rename):
    """Green on 0.8.65."""
    store, manifest, source = _in_place_manifest(tmp_path, "share")
    original = source.read_bytes()
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    assert source.read_bytes() != original
    mutation.MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == original


def test_a_failed_write_is_put_back_on_a_share_that_renumbers_files(tmp_path, new_id_after_rename):
    """Green on 0.8.65."""
    source, backup = tmp_path / "song.mp3", tmp_path / "backup.mp3"
    source.write_bytes(b"the original")
    before = _identity(source)
    backup.write_bytes(source.read_bytes())
    source.write_bytes(b"the written file")
    assert mutation._restore_from_backup(
        source=source, backup=backup, before=before, current=_identity(source)
    )
    assert source.read_bytes() == b"the original"


def test_an_exact_leftover_rollback_copy_does_not_stop_a_later_put_back(tmp_path):
    """A leftover ".song.mp3.rollback" with exactly the original's bytes. Green on 0.8.65."""
    source, backup = tmp_path / "song.mp3", tmp_path / "backup.mp3"
    source.write_bytes(b"the original")
    before = _identity(source)
    backup.write_bytes(source.read_bytes())
    rollback_copy_path(source).write_bytes(source.read_bytes())
    source.write_bytes(b"the written file")
    assert mutation._restore_from_backup(
        source=source, backup=backup, before=before, current=_identity(source)
    )
    assert source.read_bytes() == b"the original"


def _slow(seconds):
    list_root = volume_reachability._list

    def answer(root):
        time.sleep(seconds)
        list_root(root)

    return answer


@pytest.mark.parametrize("through", ["start", "button"])
def test_a_drive_that_wakes_up_slowly_is_still_recovered(tmp_path, monkeypatch, through):
    """A sleeping disk or a first look at a share takes longer than 0.1 s. Green on 0.8.65."""
    store, event, _ = tags._cut(tmp_path, monkeypatch, undo=False)
    monkeypatch.setattr(
        volume_reachability.volume_answers,
        "__kwdefaults__",
        {**volume_reachability.volume_answers.__kwdefaults__, "lister": _slow(0.3)},
    )
    file_recovery.recover_file_transactions(store)
    if through == "button" and waiting_entries(store.session_factory):
        for _ in range(3):
            answer = retry_file_recovery(store.session_factory, event.operation_id)
            if answer["outcome"] != "waiting":
                break
        assert answer["outcome"] == "rolled_back", answer["detail"]
    assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"


def test_a_cover_whose_album_folder_was_renamed_does_not_wait_for_ever(tmp_path, monkeypatch):
    """The drive answers, the folder has another name now. 0.8.65 asked for a check."""
    store, event, source = covers._cut(tmp_path, monkeypatch, False, "INTENT_RECORDED")
    factory = store.session_factory
    source.parent.rename(source.parent.with_name("renamed"))
    artwork_recovery.recover_artwork_transactions(store)
    waiting = waiting_entries(factory)
    assert not waiting, retry_file_recovery(factory, event.operation_id)["detail"]
    assert store.list_events(event.operation_id)[-1].event_type == "RECOVERY_REQUIRED"


def test_try_again_now_says_that_the_file_is_locked(tmp_path, monkeypatch):
    """The drive is there. Another program holds the song or Windows denies it."""
    store, event, _ = tags._cut(tmp_path, monkeypatch, undo=False)

    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(file_recovery, "_identity", denied)
    file_recovery.recover_file_transactions(store)
    answer = retry_file_recovery(store.session_factory, event.operation_id)
    assert answer["outcome"] == "waiting"
    words = answer["detail"].lower()
    assert any(word in words for word in ("in use", "another program", "access", "locked")), words


def test_a_dead_drive_does_not_slow_every_write_to_other_drives(tmp_path, monkeypatch):
    """The waiting song is on a dead share, its backup is on the drive all backups are on."""
    store, _, path = tags._cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    share, disk = Path("//nas/music/"), Path(path.anchor)

    def roots(paths):
        found = [share if Path(p).is_relative_to(path.parent) else disk for p in paths]
        return list(dict.fromkeys(found))

    looks = []

    def answers(root, *, timeout, **_kwargs):
        looks.append((root, timeout))
        return root != share

    monkeypatch.setattr(volume_reachability, "volume_roots", roots)
    monkeypatch.setattr(volume_reachability, "volume_answers", answers)
    file_recovery.recover_file_transactions(store)
    assert waiting_entries(factory)
    looks.clear()
    for index in range(20):
        # An ordinary write names its song on the disk and its backup on the disk.
        guard_file_paths(factory, (disk / "other" / f"{index}.mp3", disk / "backups" / "x.mp3"))
    waits = sum(timeout for root, timeout in looks if root == share)
    assert waits <= 1.0, f"20 writes wait up to {waits:.1f} s for a drive none of them uses"


def test_an_old_cover_undo_is_not_read_again_at_every_start(tmp_path, monkeypatch):
    """0.8.65 never read it. Two starts over unchanged files should read it once."""
    from beatneat.application.recovery_memo import RecoveryMemo

    store, event, source = covers._cut(tmp_path, monkeypatch, True, "PROMOTION_INTENT")
    store.append(
        operation_id=event.operation_id,
        parent_operation_id=event.parent_operation_id,
        transaction_kind=event.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=event.payload,
    )
    source.write_bytes(source.read_bytes() + b"changed since")
    reads = []
    identity = artwork_recovery._identity
    monkeypatch.setattr(
        artwork_recovery, "_identity", lambda path: (reads.append(path), identity(path))[1]
    )
    counts = []
    for _ in range(3):
        memo = RecoveryMemo(tmp_path / "memo.json")
        artwork_recovery.recover_artwork_transactions(store, memo=memo)
        memo.save()
        counts.append(len(reads))
        reads.clear()
    assert counts[1:] == [0, 0], f"whole files hashed at each of three starts: {counts}"


def test_a_waiting_change_of_a_folder_that_never_comes_back_can_be_closed(tmp_path, monkeypatch):
    """The music folder has another name now (or its NAS was sold). 0.8.65 closed the entry as
    "recovery required", which the person can mark as resolved."""
    from beatneat.application.recovery_check import RecoveryCheckService

    store, event, path = tags._cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    path.parent.rename(path.parent.with_name("renamed library"))
    for _ in range(3):
        file_recovery.recover_file_transactions(store)
    assert waiting_entries(factory)
    assert retry_file_recovery(factory, event.operation_id)["outcome"] == "waiting"
    check = RecoveryCheckService(factory).check(event.operation_id)
    assert check.can_mark_resolved, "a Home line and a notice that nothing can end"


def test_a_share_lost_after_the_first_look_keeps_a_tag_change_waiting(tmp_path, monkeypatch):
    """Windows reports a lost mapped drive as "path not found" (WinError 3)."""
    store, event, _path = tags._cut(tmp_path, monkeypatch, undo=False, cut="PROMOTION_INTENT")
    lost = False

    def read(where):
        nonlocal lost
        lost = True
        raise OSError(22, "The system cannot find the path specified", str(where), 3)

    with monkeypatch.context() as patch:
        patch.setattr(file_recovery, "_identity", read)
        patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: not lost)
        file_recovery.recover_file_transactions(store)
    head = store.load_transaction(event.operation_id)[-1].event_type
    assert head != "RECOVERY_REQUIRED", "judged from files on a drive that was gone"
