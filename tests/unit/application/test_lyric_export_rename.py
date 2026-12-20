"""Only the plain text BeatNeat saved may follow a song as its lyrics."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, USLT
from tests.unit.application.test_filename_rename import _seed_track

from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.local_lyrics import plan_lyric_export
from beatneat.application.lyric_exports import LyricExports
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.local_lyrics import LocalLyricsError


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = create_database(tmp_path / "library.sqlite")
    factory = create_session_factory(engine)
    root = tmp_path / "Music"

    def create(words, *, publish=True):
        def tags():
            doc = ID3()
            doc.add(USLT(encoding=3, lang="eng", text=words))
            return doc

        with monkeypatch.context() as patch:
            patch.setattr("tests.unit.application.test_filename_rename.ID3", tags)
            song = _seed_track(factory, root)
        exports = LyricExports(factory)
        check = plan_lyric_export(capture_source_identity(song))
        op = uuid4().hex
        if publish:
            exports.publish(
                check, library_root=root, backup_root=tmp_path / "Recovery", operation_id=op
            )
        else:
            check.path.write_bytes(check.words.content)
        service = FilenameRenameService(factory)

        def plan():
            return service.preview(
                (song,),
                naming_template="{artist} - {title}.mp3",
                include_disc_when_single=False,
                backup_root=tmp_path / "Recovery",
            ).plan

        return song, exports, op, service, plan

    try:
        yield create
    finally:
        engine.dispose()


@pytest.mark.parametrize("words", ["Light", "[00:01]Light"])
@pytest.mark.parametrize("reverse", [False, True])
def test_undo_follows_an_export_through_rename_and_its_undo(setup, words, reverse):
    song, exports, op, service, preview = setup(words)
    before = exports.store.latest(op)
    plan = preview()
    target = plan.members[0].target_path.with_suffix(before.target.suffix)
    assert [item.target_path for item in plan.companion_moves] == [target]
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    current = LyricExports(exports.factory)
    assert current.store.latest(op).target == target
    assert target.read_bytes() == words.encode()
    assert not before.target.exists()
    if reverse:
        service.undo(receipt.operation_id)
        assert current.store.latest(op).target == before.target
        assert before.target.read_bytes() == words.encode()
    current.undo(op)
    assert not before.target.exists() and not target.exists()
    assert (song if reverse else plan.members[0].target_path).is_file()


@pytest.mark.parametrize("case", ["other", "different", "replaced", "links"])
def test_a_text_file_is_never_inferred_from_the_stem(setup, case):
    song, exports, op, service, preview = setup("Light", publish=case != "other")
    path = song.with_suffix(".txt")
    if case == "different":
        path.write_bytes(b"North")
    if case == "replaced":
        _replace(path)
    if case == "links":
        os.link(path, path.with_name("Another.txt"))
    before = path.read_bytes()
    plan = preview()
    assert not plan.companion_moves
    service.execute(plan, confirmation_id=plan.plan_id)
    assert path.read_bytes() == before
    with pytest.raises(LocalLyricsError):
        exports.undo(op)
    assert path.read_bytes() == before


def _replace(path):
    stamp = path.stat().st_mtime_ns
    path.rename(path.with_name("Original copy.txt"))
    path.write_bytes(b"Light")
    os.utime(path, ns=(stamp, stamp))


def test_an_exchange_after_review_never_moves_the_new_file(setup):
    song, exports, op, service, preview = setup("Light")
    plan = preview()
    path = song.with_suffix(".txt")
    _replace(path)
    with pytest.raises(FilenameRenameError):
        service.execute(plan, confirmation_id=plan.plan_id)
    assert path.read_bytes() == b"Light" and song.exists()
    with pytest.raises(LocalLyricsError):
        exports.undo(op)


def test_an_outside_move_does_not_transfer_ownership(setup):
    song, exports, op, _service, preview = setup("Light")
    original = song.with_suffix(".txt")
    target = preview().members[0].target_path.with_suffix(".txt")
    original.rename(target)
    with pytest.raises(LocalLyricsError, match=original.name.replace(".", r"\.")):
        exports.undo(op)
    assert target.read_bytes() == b"Light"


def test_rename_undo_leaves_an_identical_replacement(setup):
    song, exports, op, service, preview = setup("Light")
    plan = preview()
    result = service.execute(plan, confirmation_id=plan.plan_id)
    target = plan.members[0].target_path.with_suffix(".txt")
    assert target.exists()
    _replace(target)
    check = service.preview_undo(result.operation_id)
    assert target.name in " ".join(check.lyrics_notes)
    assert not check.restored_companions
    assert service.undo(result.operation_id).lyrics_notes == check.lyrics_notes
    with pytest.raises(LocalLyricsError):
        exports.undo(op)
    assert target.read_bytes() == b"Light"
    assert song.exists()


@pytest.mark.parametrize("keep", [False, True])
@pytest.mark.parametrize("words", ["Light", "[00:01]Light"])
def test_rename_undo_leaves_the_export_after_interrupted_copy_undo(setup, monkeypatch, keep, words):
    from beatneat.application import exact_files

    class Stopped(BaseException):
        pass

    def stop(*args, **kwargs):
        raise Stopped()

    song, exports, op, service, preview = setup(words)
    original = song.read_bytes()
    plan = preview()
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    lyrics = exports.store.latest(op).target
    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(exact_files, "retire", stop)
        exports.undo(op)
    lyrics.write_bytes(b"My words")
    exports.recover_pending()
    held = exports.store.latest(op)
    assert held.phase == "RECOVERY_REQUIRED"
    if keep:
        held = exports.keep(op, held.event_index)
    check = service.preview_undo(receipt.operation_id)
    assert str(lyrics) in " ".join(check.lyrics_notes) and not check.restored_companions
    assert service.undo(receipt.operation_id).lyrics_notes == check.lyrics_notes
    assert song.read_bytes() == original and not plan.members[0].target_path.exists()
    assert not song.with_suffix(lyrics.suffix).exists() and lyrics.read_bytes() == b"My words"
    assert exports.store.latest(op) == held


def test_second_rename_undo_reports_the_completed_undo_before_checking_lyrics(setup):
    song, exports, op, service, preview = setup("Light")
    plan = preview()
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    service.undo(receipt.operation_id)
    earlier = exports.store.latest(op)
    for action in (service.preview_undo, service.undo):
        with pytest.raises(FilenameRenameError, match="has already been undone"):
            action(receipt.operation_id)
    assert song.is_file() and song.with_suffix(".txt").read_bytes() == b"Light"
    assert exports.store.latest(op) == earlier


@pytest.mark.parametrize("reverse", [False, True])
def test_outage_before_rename_receipt_recovers_the_same_lyrics_object(setup, reverse, monkeypatch):
    from beatneat.application.filename_recovery import recover_filename_move
    from beatneat.db.filename_rename_repository import FilenameRenameEventStore

    class Stopped(BaseException):
        pass

    song, exports, op, service, preview = setup("Light")
    plan = preview()
    place = plan.members[0].target_path.with_suffix(".txt")
    pending = []

    def stop(plan, checkpoint, outcome, payload):
        assert outcome == "COMMITTED"
        pending.append(checkpoint)
        raise Stopped()

    if reverse:
        result = service.execute(plan, confirmation_id=plan.plan_id)
    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(service, "_close", stop)
        if reverse:
            service.undo(result.operation_id)
        else:
            service.execute(plan, confirmation_id=plan.plan_id)
    factory = exports.factory
    recover_filename_move(plan, pending[0], FilenameRenameEventStore(factory), factory)
    current = exports.store.latest(op)
    assert current.target == (song.with_suffix(".txt") if reverse else place)
    assert current.rename_id == pending[0].operation_id
    exports.undo(op)
    assert not place.exists() and not song.with_suffix(".txt").exists()


def test_occupied_text_destination_protects_both_files(setup):
    song, exports, op, service, preview = setup("Light")
    plan = preview()
    target = plan.members[0].target_path.with_suffix(".txt")
    target.write_bytes(b"My text")
    with pytest.raises(FilenameRenameError):
        service.execute(plan, confirmation_id=plan.plan_id)
    assert target.read_bytes() == b"My text"
    assert song.exists()
    assert exports.store.latest(op).target.read_bytes() == b"Light"


def test_a_live_rename_never_allows_substitution_of_a_different_lyrics_file(setup, monkeypatch):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    _song, exports, op, service, preview = setup("Light")
    plan = preview()
    close = service._close

    def closing(plan, checkpoint, outcome, payload):
        sql = text("""
            INSERT INTO lyric_export_events(
              operation_id,event_index,phase,occurred_at,owner_path,owner_size,owner_time,owner_hash,
              library_root,backup_root,target_path,byte_count,digest,device,inode,modified_ns,rename_id)
            SELECT operation_id,event_index+1,'MOVED',occurred_at,owner_path,owner_size,owner_time,
              owner_hash,library_root,backup_root,:target,byte_count,digest,device,'999999999',
              modified_ns,:rename FROM lyric_export_events
              WHERE operation_id=:op AND phase='COMMITTED'
        """)
        with pytest.raises(IntegrityError), exports.factory.begin() as session:
            session.execute(
                sql,
                dict(
                    op=op,
                    target=str(plan.companion_moves[0].target_path),
                    rename=checkpoint.operation_id,
                ),
            )
        close(plan, checkpoint, outcome, payload)

    monkeypatch.setattr(service, "_close", closing)
    service.execute(plan, confirmation_id=plan.plan_id)
    exports.undo(op)


@pytest.mark.parametrize("words", ["Light", "[00:01]Light"])
@pytest.mark.parametrize("occupied", ["", "old", "new", "unproved"])
def test_export_undo_can_precede_rename_undo_only_with_two_empty_names(setup, words, occupied):
    song, exports, op, service, preview = setup(words)
    plan = preview()
    move = plan.companion_moves[0]
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    if occupied == "unproved":
        away = move.target_path.with_name("Moved away.txt")
        move.target_path.rename(away)
        restored = service.undo(receipt.operation_id)
        assert move.target_path.name in " ".join(restored.lyrics_notes)
        assert song.exists() and away.read_bytes() == words.encode()
        return
    exports.undo(op)
    if not occupied:
        service.undo(receipt.operation_id)
        assert song.exists()
        assert not move.source.path.exists() and not move.target_path.exists()
        assert exports.store.latest(op).phase == "UNDONE"
        return
    path = move.source.path if occupied == "old" else move.target_path
    path.write_bytes(words.encode())
    with pytest.raises(FilenameRenameError) as refused:
        service.undo(receipt.operation_id)
    assert path.name in str(refused.value)
    assert plan.members[0].target_path.exists() and not song.exists()
    assert path.read_bytes() == words.encode()


def test_stopped_rename_undo_keeps_an_undone_lyrics_file_absent(setup, monkeypatch):
    from beatneat.application.filename_recovery import recover_filename_move
    from beatneat.db.filename_rename_repository import FilenameRenameEventStore

    class Stopped(BaseException):
        pass

    song, exports, op, service, preview = setup("Light")
    plan = preview()
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    exports.undo(op)
    pending = []

    def stop(plan, checkpoint, outcome, payload):
        assert outcome == "COMMITTED"
        pending.append(checkpoint)
        raise Stopped()

    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(service, "_close", stop)
        service.undo(receipt.operation_id)
    store = FilenameRenameEventStore(exports.factory)
    recover_filename_move(plan, pending[0], store, exports.factory)
    assert store.load_transaction(pending[0].operation_id)[-1].event_type == "COMMITTED"
    assert song.is_file() and not song.with_suffix(".txt").exists()
    assert exports.store.latest(op).phase == "UNDONE"


@pytest.mark.parametrize("words", ["Light", "[00:01]Light"])
@pytest.mark.parametrize("change", ["edited", "deleted"])
def test_changed_export_does_not_trap_the_song(setup, words, change):
    song, exports, op, service, preview = setup(words)
    plan = preview()
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    lyrics = exports.store.latest(op).target
    if change == "edited":
        lyrics.write_bytes(b"My new words")
    else:
        lyrics.unlink()
    undo = service.undo(receipt.operation_id)
    assert song.is_file() and not plan.members[0].target_path.exists()
    assert lyrics.name in " ".join(undo.lyrics_notes)
    assert not song.with_suffix(lyrics.suffix).exists()
    if change == "edited":
        assert lyrics.read_bytes() == b"My new words"
    else:
        assert not lyrics.exists()


def test_rename_names_the_changed_text_it_leaves_behind(setup):
    song, exports, op, service, preview = setup("Light")
    path = exports.store.latest(op).target
    path.write_bytes(b"My new words")
    plan = preview()
    assert path.name in " ".join(plan.lyrics_notes)
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    assert path.read_bytes() == b"My new words" and not song.exists()
    assert receipt.lyrics_notes == plan.lyrics_notes


def test_export_name_conflict_does_not_stop_the_song(setup):
    song, exports, op, service, preview = setup("Light")
    target = preview().members[0].target_path.with_suffix(".txt")
    target.write_bytes(b"My notes")
    plan = preview()
    assert not plan.companion_moves
    assert target.name in " ".join(plan.lyrics_notes)
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    assert not song.exists() and plan.members[0].target_path.exists()
    assert target.read_bytes() == b"My notes"
    assert exports.store.latest(op).target.read_bytes() == b"Light"
    assert receipt.lyrics_notes == plan.lyrics_notes


def test_no_exports_journal_is_asked_once_for_a_rename(setup, monkeypatch):
    from sqlalchemy import event

    song, exports, _, _, preview = setup("Light", publish=False)
    queries = []
    with exports.factory() as session:
        engine = session.get_bind()

    def observe(conn, cursor, sql, args, context, many):
        if "lyric_export_events" in sql:
            queries.append(sql)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        preview()
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert len(queries) == 1 and "target_path=" not in queries[0]
    assert song.with_suffix(".txt").read_bytes() == b"Light"


def test_playlist_rename_updates_the_export_and_undo_leaves_changed_text(setup):
    from beatneat.db.settings_repository import UserSettingsRepository

    song, exports, op, service, _ = setup("Light")
    with exports.factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update={"playlist_index_enabled": False}))
    playlist = song.with_name("List.m3u8")
    content = f"#EXTM3U\n./{song.name}\n".encode()
    playlist.write_bytes(content)
    plan = service.preview(
        (song,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=song.parent.parent / "Recovery",
        include_playlist_files=True,
    ).plan
    assert plan.playlist_edits
    applied = service.execute(plan, confirmation_id=plan.plan_id)
    target = plan.companion_moves[0].target_path
    assert exports.store.latest(op).target == target
    target.write_bytes(b"Edited after Rename")
    undo = service.undo(applied.operation_id)
    assert target.name in " ".join(undo.lyrics_notes)
    assert song.is_file() and playlist.read_bytes() == content
    assert target.read_bytes() == b"Edited after Rename"


def test_interrupted_undo_keeps_the_decision_to_leave_changed_lyrics(setup, monkeypatch):
    from beatneat.application.filename_recovery import recover_filename_move
    from beatneat.db.filename_rename_repository import FilenameRenameEventStore

    class Stopped(BaseException):
        pass

    song, exports, op, service, preview = setup("Light")
    plan = preview()
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    target = exports.store.latest(op).target
    target.write_bytes(b"Edited")
    pending = []

    def stop(plan, checkpoint, outcome, payload):
        assert outcome == "COMMITTED"
        pending.append(checkpoint)
        raise Stopped()

    with monkeypatch.context() as patch, pytest.raises(Stopped):
        patch.setattr(service, "_close", stop)
        service.undo(receipt.operation_id)
    target.write_bytes(b"Later edit")
    store = FilenameRenameEventStore(exports.factory)
    recover_filename_move(plan, pending[0], store, exports.factory)
    assert store.load_transaction(pending[0].operation_id)[-1].event_type == "COMMITTED"
    assert song.is_file() and target.read_bytes() == b"Later edit"


@pytest.mark.parametrize("case", ["changed", "occupied"])
def test_full_auto_names_the_export_but_still_renames_the_song(setup, tmp_path, case):
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    song, exports, op, _, preview = setup("Light")
    planned = preview().members[0].target_path
    text = exports.store.latest(op).target
    if case == "changed":
        text.write_bytes(b"Edited")
    else:
        planned.with_suffix(".txt").write_bytes(b"Occupied")
    with exports.factory() as session:
        engine = session.get_bind()
    service = AutomationService(
        paths=AppPaths.from_base(tmp_path / "App"), engine=engine, session_factory=exports.factory
    )
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "Recovery"),
            "playlist_index_enabled": False,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "full_auto_processing_enabled": True,
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
        }
    )
    options = dict(naming_template="{artist} - {title}.mp3", path_update_mode="standardized")
    checked = service.preview_full_auto([song], **options)
    assert text.name in " ".join(checked["lyrics_notes"])
    result = service._apply_full_auto_filename_only(song, **options)
    assert result["changed"] and planned.exists()
    assert result["lyrics_notes"] == checked["lyrics_notes"]
    assert text.read_bytes() == (b"Edited" if case == "changed" else b"Light")
