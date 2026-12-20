"""A stopped Bulk Undo must not cost the listener a song, a playlist or the next write."""

import os
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application import filename_rename, playlist_file_transactions
from beatneat.application.pending_file_recovery import guard_file_paths
from beatneat.application.recovery_attention import _from_bulk
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


class _Album:
    def __init__(
        self, tmp_path, patch, *, extras=True, playlist=False, count=2, mode="standardized"
    ):
        seeded, self.service = _seeded(
            tmp_path,
            "undo-move",
            path_update_mode=mode,
            naming_template="Albums/{title}.mp3",
            backup_strategy="database_history" if extras or playlist else "full_file",
        )
        self.patch = patch
        self.backups = seeded.backup_directory
        self.factory = self.service.session_factory
        self.groups = BulkFileTransactionEventStore(self.factory)
        self.files = FileTransactionEventStore(self.factory)
        self.root = seeded.source_path.parent
        self.songs = [seeded.source_path]
        picks = [{"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}]
        for number in range(2, count + 1):
            path, candidate = _second_track(
                self.service, seeded, f"Song {number}.mp3", f"Track {number}"
            )
            self.songs.append(path)
            picks.append({"path": str(path), "candidate_id": candidate})
        self.art = self.root / "back.png"
        self.lyrics = self.songs[-1].with_suffix(".lrc")
        self.playlist = self.root / "My list.m3u8"
        if extras:
            self.art.write_bytes(b"back cover")
            self.lyrics.write_bytes(b"lyrics")
        if playlist:
            self.playlist.write_bytes(
                ("#EXTM3U\n" + "".join(f"{p.name}\n" for p in self.songs)).encode()
            )
        self.original = self.disk()
        preview = self.service.preview_bulk_review_apply(picks)
        result = self.service.execute_bulk_review_apply(
            picks,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        self.parent = result["operation_id"]
        self.targets = [Path(item["target_path"]) for item in result["member_receipts"]]
        self.members = [item["operation_id"] for item in result["member_receipts"]]

    def disk(self):
        return {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def start(self):
        recover_media_transactions(self.factory)

    def stop(self, patch):
        with self.patch.context() as interrupted, pytest.raises(SystemExit):
            patch(interrupted)
            self.service.undo_bulk_review_apply(self.parent)
        [group] = self.groups.list_incomplete()
        self.id = group.operation_id

    def cut(self, checkpoint, *, after=True):
        append = FileTransactionEventStore.append

        def stop(store, **kw):
            hit = kw["transaction_kind"] == "file_undo" and kw["event_type"] == checkpoint
            if hit and not after:
                raise SystemExit
            event = append(store, **kw)
            if hit:
                raise SystemExit
            return event

        self.stop(lambda m: m.setattr(FileTransactionEventStore, "append", stop))

    def head(self):
        return self.groups.load_transaction(self.id)[-1]

    def detail(self):
        return _from_bulk(self.head(), self.files).detail

    def finished(self):
        assert self.head().event_type == "RECOVERED_COMMITTED"
        assert self.disk() == self.original


@pytest.fixture
def make_album(tmp_path, monkeypatch):
    made = []

    def make(**kw):
        album = _Album(tmp_path, monkeypatch, **kw)
        made.append(album)
        return album

    yield make
    for album in made:
        album.service.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows reader denies delete")
@pytest.mark.parametrize("extras", [False, True])
@pytest.mark.parametrize("cut", ["RECOVERY_INTENT", "before outcome"])
def test_stop_during_a_busy_songs_rollback(make_album, extras, cut):
    a = make_album(extras=extras)
    with a.targets[-1].open("rb"):
        if cut == "before outcome":
            a.cut("RECOVERED_NOT_PROMOTED", after=False)
        else:
            a.cut(cut)
    a.start()
    a.finished()


@pytest.mark.parametrize("name", [".png", ".lrc", ".m3u8"])
@pytest.mark.parametrize("after", [False, True])
def test_stop_either_side_of_each_publication(make_album, name, after):
    a = make_album(playlist=True)
    module = playlist_file_transactions if name == ".m3u8" else filename_rename
    publish = module._publish_without_replace

    def cut(source, target, **kw):
        if target.suffix != name:
            return publish(source, target, **kw)
        if after:
            publish(source, target, **kw)
        raise SystemExit

    a.stop(lambda m: m.setattr(module, "_publish_without_replace", cut))
    a.start()
    a.finished()


@pytest.mark.parametrize("step", ["PROMOTION_INTENT", "TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"])
@pytest.mark.parametrize("extras", [False, True])
def test_person_removed_the_other_copy_after_publication(make_album, step, extras):
    a = make_album(extras=extras)
    if step == "PROMOTION_INTENT":
        a.cut("TARGET_PROMOTED", after=False)
    else:
        a.cut(step)
    assert a.songs[-1].read_bytes() == a.original[a.songs[-1]]
    a.targets[-1].unlink()
    a.start()
    a.finished()


@pytest.mark.parametrize("change", ["picture", "lyrics", "new song", "new file at applied name"])
def test_completed_song_is_independent_of_later_saves(make_album, change):
    a = make_album()
    a.cut("COMMITTED")
    path = {
        "picture": a.art,
        "lyrics": a.lyrics,
        "new song": a.root / "Another.mp3",
        "new file at applied name": a.targets[-1],
    }[change]
    path.write_bytes(b"someone else's changes")
    a.original[path] = path.read_bytes()
    a.start()
    a.finished()


@pytest.mark.parametrize("mode", ["keep_current", "standardized"])
@pytest.mark.parametrize("change", ["edit", "rename", "delete"])
def test_a_restored_song_stays_done_after_the_listener_changes_it(make_album, mode, change):
    a = make_album(extras=False, mode=mode, count=3)
    a.cut("COMMITTED")
    song = a.songs[-1]
    assert song.read_bytes() == a.original[song]
    if change == "edit":
        song.write_bytes(a.original[song] + b"new rating")
        a.original[song] = song.read_bytes()
    elif change == "rename":
        later = song.with_name("My own name.mp3")
        song.rename(later)
        a.original[later] = a.original.pop(song)
    else:
        song.unlink()
        del a.original[song]
    for _ in range(2):
        a.start()
        a.finished()
        assert not a.groups.list_attention()
        assert len(a.files.undo_heads(a.members[-1])) == 1
        assert "All songs are back" in a.detail()


def test_already_projected_song_needs_only_the_final_journal_entry(make_album):
    a = make_album()
    a.cut("COMMITTED", after=False)
    op = a.head().payload["undo_operation_ids"][-1]
    assert a.files.load_transaction(op)[-1].event_type == "PROJECTION_UPDATED"
    song = a.songs[-1]
    song.unlink()
    del a.original[song]
    a.start()
    assert a.files.load_transaction(op)[-1].event_type == "COMMITTED"
    a.finished()


def test_missing_song_does_not_block_others_and_user_can_stop_recovery(make_album):
    a = make_album(count=3)
    a.cut("PROJECTION_INTENT")
    a.songs[-1].unlink()
    a.start()
    assert not a.songs[-1].exists() and a.groups.list_incomplete()
    for song in a.songs[:-1]:
        assert song.read_bytes() == a.original[song]
        guard_file_paths(a.factory, [song])
    check = a.service.check_recovery_attention(a.id)
    assert check["can_mark_resolved"]
    assert "Keep the songs as they are now" in check["summary"]
    assert a.songs[-1].name in check["summary"]
    before = a.disk()
    a.service.resolve_recovery_attention(a.id, check["facts_token"])
    a.start()
    assert a.disk() == before
    guard_file_paths(a.factory, a.songs)
    a.service.undo_recovery_attention_resolution(a.id)
    assert a.disk() == before
    a.songs[-1].write_bytes(a.original[a.songs[-1]])
    a.start()
    a.finished()


@pytest.mark.parametrize("extras", [False, True])
def test_busy_first_song_is_tried_again_without_blocking_the_album(make_album, extras, monkeypatch):
    a = make_album(extras=extras, count=3)
    a.cut("INTENT_RECORDED")
    real = os.stat

    def busy(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path) == a.targets[-1]:
            raise PermissionError("busy")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", busy)
        a.start()
    assert a.songs[0].read_bytes() == a.original[a.songs[0]]
    a.start()
    a.finished()


@pytest.mark.skipif(os.name != "nt", reason="Windows missing drive errors")
@pytest.mark.parametrize("code", [3, 53, 67, 64, 21])
def test_inaccessible_folder_is_never_absence(make_album, monkeypatch, code):
    import ctypes

    a = make_album(extras=False)
    a.cut("SOURCE_REMOVAL_INTENT")
    real = os.stat

    def offline(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path) == a.targets[-1]:
            raise ctypes.WinError(code)
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", offline)
        a.start()
        assert a.groups.list_incomplete()
        assert "Put the song back" not in a.detail()
    assert a.targets[-1].exists()
    a.start()
    a.finished()


def test_no_request_for_applied_bytes_from_an_original_backup(make_album):
    a = make_album(extras=False)
    a.cut("COMMITTED")
    a.targets[0].unlink()
    a.start()
    detail = a.detail()
    assert a.targets[0].name in detail
    assert "Put the song back" not in detail and "Verified copies at" not in detail.splitlines()[0]
    assert not a.songs[0].exists()


@pytest.mark.parametrize("step", ["TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT", "PREPARED"])
def test_mark_includes_the_open_file_and_undo_resumes_it(make_album, step):
    a = make_album(extras=False)
    a.cut(step)
    gone = a.targets[-1] if step == "PREPARED" else a.songs[-1]
    saved = gone.with_suffix(".saved")
    gone.rename(saved)
    a.start()
    check = a.service.check_recovery_attention(a.id)
    assert check["can_mark_resolved"] and gone.name in check["summary"]
    snapshot = a.disk()
    a.service.resolve_recovery_attention(a.id, check["facts_token"])
    assert a.disk() == snapshot
    assert not a.files.list_incomplete()
    assert not a.groups.list_incomplete()
    saved.rename(gone)
    snapshot = a.disk()
    a.start()
    guard_file_paths(a.factory, a.songs + a.targets)
    assert a.disk() == snapshot
    a.service.undo_recovery_attention_resolution(a.id)
    assert a.disk() == snapshot and a.files.list_incomplete()
    a.start()
    a.finished()


def test_both_verified_playlist_stages_are_needed_to_fill_a_gap(make_album):
    a = make_album(playlist=True)

    def stop(source, target, **kw):
        raise SystemExit

    a.stop(lambda m: m.setattr(playlist_file_transactions, "_publish_without_replace", stop))
    assert not a.playlist.exists()
    [prior] = a.root.glob("*.playlist-prior*.part")
    prior.write_bytes(b"another save")
    a.start()
    assert prior.read_bytes() == b"another save"
    assert not a.playlist.exists() and a.groups.list_incomplete()


def test_modified_picture_stage_stays_at_its_own_name(make_album):
    a = make_album()
    publish = filename_rename._publish_without_replace

    def stop(source, target, **kw):
        if target == a.art:
            raise SystemExit
        publish(source, target, **kw)

    a.stop(lambda m: m.setattr(filename_rename, "_publish_without_replace", stop))
    [stage] = a.root.glob("*.rename-stage.png")
    stage.write_bytes(b"somebody else's picture")
    a.start()
    assert stage.read_bytes() == b"somebody else's picture"
    assert not a.art.exists() and a.groups.list_incomplete()


def test_unplugged_start_and_notice_probe_once_each(make_album, monkeypatch):
    from beatneat.application import volume_reachability

    a = make_album(count=4)
    a.cut("SOURCE_REMOVAL_INTENT")
    real = os.stat
    probes = []

    def fail(root, **kw):
        probes.append(root)
        return False

    def unavailable(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path).is_relative_to(a.root):
            pytest.fail("inspected a missing drive")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", fail)
        patch.setattr(os, "stat", unavailable)
        a.start()
        assert len(probes) == 1
        detail = a.detail()
        assert len(probes) == 2
        assert "Put the song back" not in detail and "access" in detail
    a.start()
    a.finished()


def test_drive_disappears_partway_through_recovery(make_album, monkeypatch):
    from beatneat.application import volume_reachability

    a = make_album(count=5, extras=False)
    a.cut("SOURCE_REMOVAL_INTENT")
    real = os.stat
    failed = []

    def away(path, *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path).is_relative_to(a.root):
            failed.append(path)
            raise ConnectionError("drive away")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: not failed)
        patch.setattr(os, "stat", away)
        a.start()
        assert 0 < len(failed) <= 2
        n = len(failed)
        assert "Put the song back" not in a.detail()
        assert len(failed) == n
    a.start()
    a.finished()


def test_finished_members_do_not_need_another_read_while_one_is_missing(make_album, monkeypatch):
    from beatneat.application import metadata_mutation as mm

    a = make_album(count=5, extras=False)
    a.cut("COMMITTED")
    missing = a.targets[0]
    saved = missing.with_suffix(".saved")
    missing.rename(saved)
    a.start()
    captured = []
    real = mm._capture_identity

    def record(path, *args):
        captured.append(path)
        return real(path, *args)

    with monkeypatch.context() as patch:
        patch.setattr(mm, "_capture_identity", record)
        a.start()
        a.detail()
        assert not set(captured).intersection(a.songs[1:])
        changed = a.songs[1]
        before = changed.stat()
        changed.write_bytes(a.original[changed][:-1] + b"Z")
        os.utime(changed, ns=(before.st_atime_ns, before.st_mtime_ns))
        a.original[changed] = changed.read_bytes()
        detail = a.detail()
        assert "4 of 5" in detail and changed.name not in detail
        missing.write_bytes(saved.read_bytes())
        saved.unlink()
        a.start()
        assert not set(captured).intersection(a.songs[1:])
    a.finished()
    a.start()
    a.finished()


def test_no_space_while_resuming_keeps_the_undo_retryable(make_album, monkeypatch):
    import errno

    from beatneat.application import metadata_mutation as mm

    a = make_album(extras=False, count=3)
    a.cut("COMMITTED")

    def full(*args, **kw):
        raise OSError(errno.ENOSPC, "No space")

    with monkeypatch.context() as patch:
        patch.setattr(mm, "_durable_copy", full)
        for _ in range(2):
            a.start()
            assert a.groups.list_incomplete()
    a.start()
    a.finished()


def test_missing_safety_copy_does_not_authorize_removal(make_album):
    a = make_album(extras=False)
    a.cut("SOURCE_REMOVAL_INTENT")
    [file] = a.files.list_incomplete()
    Path(file.payload["undo_safety"]).unlink()
    before = a.targets[-1].read_bytes()
    a.start()
    assert a.groups.list_incomplete()
    assert a.targets[-1].read_bytes() == before
    assert a.songs[-1].read_bytes() == a.original[a.songs[-1]]


def test_listener_returned_original_from_backup_before_publication(make_album):
    a = make_album(extras=False)
    a.cut("PROMOTION_INTENT")
    a.songs[-1].write_bytes(a.original[a.songs[-1]])
    original_id = a.songs[-1].stat().st_ino
    a.start()
    assert a.songs[-1].stat().st_ino == original_id
    a.finished()


@pytest.mark.parametrize("replaced", [False, True])
def test_prepared_playlist_copies_before_first_receipt(make_album, replaced):
    a = make_album(playlist=True)
    a.cut("PREPARED", after=False)
    [prior] = a.root.glob("*.playlist-prior*.part")
    if replaced:
        prior.write_bytes(b"somebody else's data")
    a.start()
    if replaced:
        assert a.groups.list_incomplete() and prior.read_bytes() == b"somebody else's data"
    else:
        a.finished()


@pytest.mark.skipif(os.name != "nt", reason="Windows reader denies delete")
def test_busy_rollback_then_deleted_second_copy(make_album):
    a = make_album(extras=False)
    with a.targets[-1].open("rb"):
        a.cut("RECOVERY_INTENT")
    a.targets[-1].unlink()
    a.start()
    a.finished()


def test_cancel_between_songs_leaves_unfinished_members_retryable(make_album, monkeypatch):
    from beatneat.application import recovery_availability as availability

    a = make_album(extras=False, count=3)
    a.cut("COMMITTED")
    append = BulkFileTransactionEventStore.append

    def cancel(store, **kw):
        e = append(store, **kw)
        if e.event_type == "MEMBER_UNDONE":
            availability.ask_to_stop()
        return e

    try:
        with monkeypatch.context() as patch:
            patch.setattr(BulkFileTransactionEventStore, "append", cancel)
            a.start()
            assert a.groups.list_incomplete()
            assert a.targets[0].exists()
    finally:
        availability.allow_again()
    a.start()
    a.finished()


def test_undo_uses_the_playlist_it_checked_before_preparing_the_stage(make_album):
    a = make_album(playlist=True)
    # Another program saved the same bytes before the listener asked for Undo.
    previous = a.playlist.with_suffix(".old")
    a.playlist.rename(previous)
    a.playlist.write_bytes(previous.read_bytes())
    previous.unlink()
    a.cut("PREPARED", after=False)
    a.start()
    a.finished()
