"""Reviewed exports create one new UTF-8 file. Undo only retires that exact file."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
from tests.unit.application.test_local_lyrics_plan import _song

from beatneat.application import lyric_exports as copies
from beatneat.application.local_lyrics import plan_lyric_export
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.local_lyrics import LocalLyricsError


@pytest.fixture
def exports(tmp_path):
    engine = create_database(tmp_path / "library.db")
    try:
        yield copies.LyricExports(create_session_factory(engine))
    finally:
        engine.dispose()


def export(exports, song):
    plan = plan_lyric_export(capture_source_identity(song))
    return exports.publish(
        plan,
        library_root=song.parent,
        backup_root=song.parent / "Recovery",
        operation_id=uuid4().hex,
    )


@pytest.mark.parametrize("words", ["[00:07]Café\n[00:11]Rain", "Snow\n雪"])
def test_restart_preserves_a_verified_copy_and_only_retires_the_export(exports, tmp_path, words):
    song = _song(tmp_path, words)
    before = song.read_bytes()
    event = export(exports, song)
    path = song.with_suffix(".lrc" if words.startswith("[") else ".txt")
    assert path.read_bytes() == event.backup.read_bytes() == words.encode()
    assert event.phase == "COMMITTED"
    assert song.read_bytes() == before
    # Editing the song later must never synchronize the two copies, or defeat export Undo.
    _song(tmp_path, "New words")
    changed = song.read_bytes()
    reopened = copies.LyricExports(exports.factory)
    assert reopened.undo(event.operation_id).phase == "UNDONE"
    assert not path.exists() and song.read_bytes() == changed
    assert event.backup.read_bytes() == words.encode()
    with pytest.raises(LocalLyricsError):
        reopened.undo(event.operation_id)


@pytest.mark.parametrize("fault", ["replace", "rewrite", "move", "link", "backup"])
def test_a_changed_or_replaced_export_is_never_retired(exports, tmp_path, fault):
    event = export(exports, _song(tmp_path, "Rain"))
    path = tmp_path / "Snow.txt"
    info = path.stat()
    if fault in ("move", "replace"):
        path.rename(tmp_path / "Mine.txt")
    if fault == "replace":
        path.write_bytes(b"Rain")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    elif fault == "rewrite":
        path.write_bytes(b"Snow")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    elif fault == "link":
        os.link(path, tmp_path / "Link.txt")
    elif fault == "backup":
        event.backup.write_bytes(b"Snow")
    before = {p.name: p.read_bytes() for p in tmp_path.glob("*.txt")}
    with pytest.raises(LocalLyricsError, match=r"Snow\.txt"):
        exports.undo(event.operation_id)
    assert before == {p.name: p.read_bytes() for p in tmp_path.glob("*.txt")}


def test_no_replacement_even_after_the_stage_is_verified(exports, tmp_path, monkeypatch):
    path = tmp_path / "Snow.txt"
    promote = copies.exact_files.move

    def race(*args, **kwargs):
        path.write_bytes(b"my notes")
        promote(*args, **kwargs)

    monkeypatch.setattr(copies.exact_files, "move", race)
    with pytest.raises(LocalLyricsError):
        export(exports, _song(tmp_path, "Rain"))
    assert path.read_bytes() == b"my notes"
    exports.recover_pending()
    assert path.read_bytes() == b"my notes"


class Outage(BaseException):
    pass


@pytest.mark.parametrize("when", ["before", "after", "undo"])
def test_recover_the_exact_phase_without_repeating_a_write(exports, tmp_path, monkeypatch, when):
    song = _song(tmp_path, "Light")
    path = tmp_path / "Snow.txt"
    op = uuid4().hex
    plan = plan_lyric_export(capture_source_identity(song))
    promote, retire = copies.exact_files.move, copies.exact_files.retire

    def interrupted(*args, **kwargs):
        if when == "after":
            promote(*args, **kwargs)
        elif when == "undo":
            retire(*args, **kwargs)
        raise Outage()

    with monkeypatch.context() as patch, pytest.raises(Outage):
        if when != "undo":
            patch.setattr(copies.exact_files, "move", interrupted)
        exports.publish(
            plan, library_root=tmp_path, backup_root=tmp_path / "Saved", operation_id=op
        )
        patch.setattr(copies.exact_files, "retire", interrupted)
        exports.undo(op)
    reopened = copies.LyricExports(exports.factory)
    assert reopened.recover_pending() == 1
    assert reopened.recover_pending() == 0
    assert (
        reopened.store.latest(op).phase
        == {"before": "ABORTED", "after": "COMMITTED", "undo": "UNDONE"}[when]
    )
    if when == "after":
        assert path.read_bytes() == b"Light"
        reopened.undo(op)
    assert not path.exists()
    assert not list(tmp_path.glob("*lyrics-stage*"))


def test_the_wrong_root_and_a_stale_song_have_no_authority(exports, tmp_path: Path):
    song = _song(tmp_path, "Quiet")
    plan = plan_lyric_export(capture_source_identity(song))
    for root in (tmp_path / "Elsewhere", tmp_path):
        if root == tmp_path:
            _song(tmp_path, "Noise")
        with pytest.raises(LocalLyricsError):
            exports.publish(
                plan, library_root=root, backup_root=tmp_path / "Saved", operation_id=uuid4().hex
            )
    assert not plan.path.exists()


def test_same_bytes_swapped_at_last_undo_check_are_left_in_place(exports, tmp_path, monkeypatch):
    event = export(exports, _song(tmp_path, "Rain"))
    path = event.target
    retire = copies.exact_files.retire

    def substituted(*args, **kwargs):
        stamp = path.stat().st_mtime_ns
        path.rename(tmp_path / "Earlier.txt")
        path.write_bytes(b"Rain")
        os.utime(path, ns=(stamp, stamp))
        return retire(*args, **kwargs)

    monkeypatch.setattr(copies.exact_files, "retire", substituted)
    with pytest.raises(LocalLyricsError, match=r"Snow\.txt"):
        exports.undo(event.operation_id)
    assert path.read_bytes() == b"Rain"
    assert (tmp_path / "Earlier.txt").read_bytes() == b"Rain"


def test_changed_stage_is_never_published(exports, tmp_path, monkeypatch):
    promote = copies.exact_files.move

    def changed(source, target, *args, **kwargs):
        before = source.stat()
        source.write_bytes(b"Snow")
        os.utime(source, ns=(before.st_mtime_ns, before.st_mtime_ns))
        return promote(source, target, *args, **kwargs)

    monkeypatch.setattr(copies.exact_files, "move", changed)
    with pytest.raises((OSError, LocalLyricsError)):
        export(exports, _song(tmp_path, "Rain"))
    assert not (tmp_path / "Snow.txt").exists()


def test_restart_recovers_a_lyrics_export_as_a_companion(exports, tmp_path, monkeypatch):
    from beatneat.application.transaction_recovery import recover_media_transactions

    def stop(*args, **kwargs):
        raise Outage()

    with monkeypatch.context() as patch, pytest.raises(Outage):
        patch.setattr(copies.exact_files, "move", stop)
        export(exports, _song(tmp_path, "Rain"))
    assert len(exports.store.pending()) == 1
    report = recover_media_transactions(exports.factory)
    assert report.companion_creations_examined == 1
    assert not exports.store.pending()
    assert not (tmp_path / "Snow.txt").exists()


@pytest.mark.parametrize("change", ["audio", "second_owner", "backup"])
def test_last_writer_check_must_not_publish_an_orphan_or_an_unbacked_copy(
    exports, tmp_path, change
):
    song = _song(tmp_path, "Winter")
    plan = plan_lyric_export(capture_source_identity(song))
    op = uuid4().hex
    recovery = tmp_path / "Recovery"
    called = 0

    def admit():
        nonlocal called
        called += 1
        if called != 2:
            return
        if change == "audio":
            song.write_bytes(song.read_bytes()[:-1] + b"z")
        elif change == "second_owner":
            song.with_suffix(".flac").write_bytes(b"Second song")
        else:
            backup = exports.store.latest(op).backup
            backup.write_bytes(b"Other")

    exports.admit = admit
    with pytest.raises(LocalLyricsError):
        exports.publish(plan, library_root=tmp_path, backup_root=recovery, operation_id=op)
    assert called == 2
    assert not plan.path.exists()
    assert exports.store.latest(op).phase == "ABORTED"


def _interrupted(exports, song, monkeypatch, phase="COMMITTED"):
    real = exports.store.advance

    def stop(event, state, **kwargs):
        if state == phase:
            raise Outage()
        return real(event, state, **kwargs)

    with monkeypatch.context() as patch, pytest.raises(Outage):
        patch.setattr(exports.store, "advance", stop)
        event = export(exports, song)
        exports.undo(event.operation_id)
    return exports.store.pending()[-1]


@pytest.mark.parametrize("phase", ["COMMITTED", "UNDONE"])
def test_absent_drive_never_decides_the_export(exports, tmp_path, monkeypatch, phase):
    from beatneat.application import recovery_availability

    event = _interrupted(exports, _song(tmp_path, "Sun"), monkeypatch, phase)
    with monkeypatch.context() as patch:
        patch.setattr(recovery_availability, "drives_answer", lambda *a, **kw: False)
        exports.recover_pending()
        assert exports.store.latest(event.operation_id) == event
    exports.recover_pending()
    assert exports.store.latest(event.operation_id).phase == phase


@pytest.mark.parametrize("phase", ["PREPARED", "COMMITTED", "UNDONE"])
@pytest.mark.parametrize("during", [False, True])
def test_recovery_waits_for_the_music_folder_on_an_answering_drive(
    exports, tmp_path, monkeypatch, phase, during
):
    music = tmp_path / "Music"
    album = music / "Album"
    album.mkdir(parents=True)
    song = _song(album, "Sun")
    operation = uuid4().hex
    advance = exports.store.advance

    def stop(event, state, **kwargs):
        if state == phase:
            raise Outage()
        return advance(event, state, **kwargs)

    with monkeypatch.context() as patch, pytest.raises(Outage):
        patch.setattr(exports.store, "advance", stop)
        exports.publish(
            plan_lyric_export(capture_source_identity(song)),
            library_root=music,
            backup_root=tmp_path / "Recovery",
            operation_id=operation,
        )
        exports.undo(operation)
    (pending,) = exports.store.pending()
    away = tmp_path / "Away"
    settle = copies._settle

    def move_during_check(event):
        outcome = settle(event)
        album.rename(away)
        return outcome

    with monkeypatch.context() as patch:
        if during:
            patch.setattr(copies, "_settle", move_during_check)
        else:
            album.rename(away)
        exports.recover_pending()
    assert away.is_dir() and exports.store.latest(operation) == pending
    if phase == "PREPARED" and not during:
        assert copies._stage(pending).read_bytes() == b"Sun"
    away.rename(album)
    exports.recover_pending()
    assert exports.store.latest(operation).phase == ("ABORTED" if phase == "PREPARED" else phase)
    assert not copies._stage(pending).exists()


def test_edited_interrupted_export_only_blocks_its_own_entry(exports, tmp_path, monkeypatch):
    from beatneat.application.transaction_recovery import recover_media_transactions

    first = _interrupted(exports, _song(tmp_path, "Sun"), monkeypatch)
    first.target.write_bytes(b"my changes")
    second = _interrupted(exports, _song(tmp_path, "[00:01]Rain"), monkeypatch)
    recover_media_transactions(exports.factory)
    assert exports.store.latest(second.operation_id).phase == "COMMITTED"
    (held,) = exports.store.unresolved()
    assert held.phase == "RECOVERY_REQUIRED" and held.operation_id == first.operation_id
    assert exports.keep(first.operation_id, held.event_index).phase == "KEPT"
    assert not exports.store.unresolved()
    with pytest.raises(LocalLyricsError):
        exports.keep(first.operation_id, held.event_index)
    with pytest.raises(LocalLyricsError):
        exports.undo(first.operation_id)
    assert first.target.read_bytes() == b"my changes"
    assert first.backup.read_bytes() == b"Sun"


def test_interrupted_stage_is_verified_and_removed_outside_music(exports, tmp_path, monkeypatch):
    music = tmp_path / "Music"
    music.mkdir()
    song = _song(music, "Light")
    op = uuid4().hex
    real = exports.store.advance

    def stop(event, state, **kwargs):
        if state == "PREPARED":
            raise Outage()
        return real(event, state, **kwargs)

    with monkeypatch.context() as patch, pytest.raises(Outage):
        patch.setattr(exports.store, "advance", stop)
        exports.publish(
            plan_lyric_export(capture_source_identity(song)),
            library_root=music,
            backup_root=tmp_path / "Recovery",
            operation_id=op,
        )
    stage = copies._stage(exports.store.latest(op))
    assert stage.read_bytes() == b"Light" and not stage.is_relative_to(music)
    exports.recover_pending()
    assert not stage.exists() and exports.store.latest(op).phase == "ABORTED"


def test_last_moment_link_is_left_alone_and_named(exports, tmp_path, monkeypatch):
    foreign = tmp_path / "My notes"
    foreign.write_bytes(b"Personal")
    original = copies.exact_files.move

    def link(source, target, *args, **kwargs):
        os.link(foreign, target)
        original(source, target, *args, **kwargs)

    monkeypatch.setattr(copies.exact_files, "move", link)
    with pytest.raises(LocalLyricsError):
        export(exports, _song(tmp_path, "Song"))
    exports.recover_pending()
    (held,) = exports.store.unresolved()
    assert held.target.samefile(foreign)
    assert held.phase == "RECOVERY_REQUIRED"
    assert not copies._stage(held).exists()
    assert foreign.read_bytes() == b"Personal"
