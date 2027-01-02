"""0.9.11: a write never hides a song, and a song that a person hid stays hidden.

On a NAS, songs were left with the Windows attribute Hidden after BeatNeat wrote their tags, their
cover or the letter case of their name. Each route here gives a song a new file or a new name on a
share that hides names with a leading dot (``dot_name_share``).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

if os.name != "nt":
    pytest.skip("Hidden is a Windows attribute", allow_module_level=True)

from tests.unit.application import test_artwork_mutation as covers
from tests.unit.application import test_filename_rename as names
from tests.unit.application import test_format_conversion_transactions as formats
from tests.unit.application import test_move_without_copy as albums
from tests.unit.application import test_v0742_lossless_conversion_service as lossless
from tests.unit.application import test_v0865_apply_safety as apply
from tests.unit.application.dot_name_share import (
    HIDDEN,
    READ_ONLY,
    SYSTEM,
    Share,
    mark,
    share,
    shown,
)
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_duplicate_recycle import _record_current_path
from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt
from tests.unit.automation import repair_bench
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded

import beatneat.application.filename_rename as rename
from beatneat.application import duplicate_recycle, exact_files
from beatneat.application import filesystem_safety as safety
from beatneat.application import metadata_mutation as mutation
from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.automation import recovery_transaction
from beatneat.db.engine import create_database, create_session_factory

__all__ = ["share"]

# The song, and each change with the name where the song is afterwards.
type Route = tuple[Path, list[tuple[Callable[[], object], Path]]]
type Making = Callable[[Path, pytest.MonkeyPatch], Iterator[Route]]
ROUTES: dict[str, Making] = {}


def _route(name: str) -> Callable[[Making], Making]:
    def keep(make: Making) -> Making:
        ROUTES[name] = make
        return make

    return keep


def _apply_and_undo(tmp_path: Path, manifest: Callable[..., Any]) -> Iterator[Route]:
    store, plan, source = manifest(tmp_path, "stay-visible")
    receipts: list[Any] = []

    def undo() -> None:
        apply._complete_projection(store, receipts[0].operation_id)
        mutation.MetadataMutationExecutor(event_store=store).undo(receipts[0])

    yield (
        source,
        [
            (lambda: receipts.append(apply._apply(store, plan)), plan.target_path),
            (undo, source),
        ],
    )


@_route("tags in place")
def _tags(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _apply_and_undo(tmp_path, apply._in_place_manifest)


@_route("tags and a new name")
def _tags_and_name(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _apply_and_undo(tmp_path, apply._move_manifest)


def _refused(action: Callable[[], object]) -> Callable[[], None]:
    def run() -> None:
        with pytest.raises(mutation.MetadataMutationError):
            action()

    return run


@_route("tags that could not be recorded")
def _put_back(tmp_path: Path, patch: pytest.MonkeyPatch) -> Iterator[Route]:
    store, plan, source = apply._in_place_manifest(tmp_path, "not-recorded")
    apply._fail_the_commit(store, patch, kind="file_apply")
    yield source, [(_refused(lambda: apply._apply(store, plan)), source)]


@_route("Undo that could not be recorded")
def _undo_put_back(tmp_path: Path, patch: pytest.MonkeyPatch) -> Iterator[Route]:
    store, plan, source = apply._move_manifest(tmp_path, "undo-not-recorded")
    receipts: list[Any] = []

    def undo() -> None:
        apply._complete_projection(store, receipts[0].operation_id)
        apply._fail_the_commit(store, patch, kind="file_undo")
        mutation.MetadataMutationExecutor(event_store=store).undo(receipts[0])

    yield (
        source,
        [
            (lambda: receipts.append(apply._apply(store, plan)), plan.target_path),
            (_refused(undo), plan.target_path),
        ],
    )


@_route("cover")
def _cover(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    source = covers._source_mp3(tmp_path / "music" / "song.mp3")
    receipts: list[Any] = []

    def write() -> None:
        executor, provenance, authorization, store = covers._authorized_executor(tmp_path, source)
        receipt = executor.apply(
            source=source,
            artwork=EmbeddedArtwork(covers._PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )
        covers._finalize_projection(store, receipt.operation_id)
        receipts.append((executor, receipt.operation_id))

    def undo() -> None:
        executor, operation_id = receipts[0]
        executor.undo(operation_id)

    yield source, [(write, source), (undo, source)]


def _rename_plan(tmp_path: Path, source: Path, target: Path, root: Path) -> Any:
    member = rename.FilenameRenameMember(rename.capture_source_identity(source), target, root)
    arguments: dict[str, Any] = {
        "naming_template": "{title}.mp3",
        "include_disc_when_single": False,
        "backup_root": tmp_path / "backups",
        "members": (member,),
    }
    return rename.FilenameRenamePlan(plan_id=rename._calculate_plan_id(**arguments), **arguments)


def _rename(tmp_path: Path, name: str, title: str) -> tuple[Any, Any, Path, Path]:
    root = tmp_path / "music"
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    source = names._seed_track(factory, root, name=name, title=title)
    return factory, rename.FilenameRenameService(factory), source, root / f"{title}.mp3"


def _rename_and_undo(tmp_path: Path, name: str, title: str) -> Iterator[Route]:
    _factory, service, source, target = _rename(tmp_path, name, title)
    plan = _rename_plan(tmp_path, source, target, source.parent)
    receipts: list[Any] = []
    yield (
        source,
        [
            (
                lambda: receipts.append(service.execute(plan, confirmation_id=plan.plan_id)),
                target,
            ),
            (lambda: service.undo(receipts[0].operation_id), source),
        ],
    )


@_route("letter case of the name")
def _letter_case(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _rename_and_undo(tmp_path, "song.mp3", "SONG")


@_route("new name")
def _new_name(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _rename_and_undo(tmp_path, "old.mp3", "Other")


@_route("letter case that could not be finished")
def _letter_case_put_back(tmp_path: Path, patch: pytest.MonkeyPatch) -> Iterator[Route]:
    _factory, service, source, target = _rename(tmp_path, "song.mp3", "SONG")
    plan = _rename_plan(tmp_path, source, target, source.parent)
    publish = rename._publish_without_replace

    def refuse(old: Path, new: Path, **proof: Any) -> None:
        if new.name == target.name:
            raise OSError("synthetic refusal")
        publish(old, new, **proof)

    patch.setattr(rename, "_publish_without_replace", refuse)

    def attempt() -> None:
        with pytest.raises(rename.FilenameRenameError):
            service.execute(plan, confirmation_id=plan.plan_id)
        assert os.listdir(source.parent) == [source.name]

    yield source, [(attempt, source)]


def _converted(tmp_path: Path, name: str) -> Iterator[Route]:
    codec = formats.FakeCodec()
    _factory, root, item, transaction = formats._setup(tmp_path, name, codec)
    entries: list[str] = []

    def convert() -> None:
        outcome = transaction.execute(
            item,
            options=formats._OPTIONS,
            recovery_root=root,
            run_id="a" * 32,
            codec=codec,
            apply_tags=lambda *_: None,
        )
        assert outcome.state == "COMMITTED"
        entries.append(outcome.entry_id)

    def undo() -> None:
        assert transaction.undo(entries[0]).state == "UNDONE"

    yield item.source, [(convert, item.target), (undo, item.source)]


@_route("another format")
def _format(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _converted(tmp_path, "Track.wav")


@_route("another format at the same name")
def _same_format(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    yield from _converted(tmp_path, "Track.flac")


@_route("lossless conversion")
def _lossless(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    harness = lossless.Harness(tmp_path)
    source = harness.media / "Song.wav"
    write_wav(source)
    service = harness.service()
    entries: list[str] = []

    def convert() -> None:
        entries.append(lossless._convert(service, source)["items"][0]["operation_id"])

    def undo() -> None:
        assert service.undo(entries[0])["outcome"] == "undone"

    yield source, [(convert, source.with_suffix(".flac")), (undo, source)]
    harness.engine.dispose()


@_route("end of a cut-off song")
def _frame(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    seeded, service = _seeded(tmp_path, "stay-visible")
    song = seeded.source_path
    receipts: list[str] = []
    with closing(service):
        _truncate_seeded(service, seeded)

        def repair() -> None:
            preview = service.preview_truncated_frame_repair([song])
            (item,) = service.execute_truncated_frame_repair([song], preview["preview_id"])["items"]
            assert item["outcome"] == "repaired"
            receipts.append(item["operation_id"])

        yield (
            song,
            [
                (repair, song),
                (lambda: service.undo_truncated_frame_repair(receipts[0]), song),
            ],
        )


@_route("repair of the file")
def _repair(tmp_path: Path, patch: pytest.MonkeyPatch) -> Iterator[Route]:
    with repair_bench.opened("riff", tmp_path, patch) as bench:

        def undo() -> None:
            assert bench.undo()["state"] == "UNDONE"

        yield bench.song, [(bench.repair, bench.song), (undo, bench.song)]


@_route("letter case of an album")
def _album(tmp_path: Path, _patch: pytest.MonkeyPatch) -> Iterator[Route]:
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / albums.ROOT
    song = albums._song(root / "The Alders" / "coastlines.mp3", "c")
    albums._require_eligible(song)
    target = song.with_name("Coastlines.mp3")
    mover = MoveWithoutCopy(create_session_factory(engine), projection=None)
    operation_id = uuid4().hex

    def move() -> None:
        plan = albums._plan(root, [("song", song, target)])
        assert mover.execute(plan, operation_id=operation_id).outcome == "committed"

    def undo() -> None:
        assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "committed"

    yield song, [(move, target), (undo, song)]
    engine.dispose()


@pytest.mark.parametrize("bits", [0, HIDDEN, HIDDEN | SYSTEM], ids=["visible", "hidden", "system"])
@pytest.mark.parametrize("name", list(ROUTES))
def test_a_song_is_shown_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: Share, name: str, bits: int
) -> None:
    for song, changes in ROUTES[name](tmp_path, monkeypatch):
        if bits:
            mark(song, bits)
        for step, (change, now) in enumerate(changes):
            change()
            assert now.name in os.listdir(now.parent)
            assert shown(now) == bits, f"step {step + 1} of {name}"


def test_changes_right_after_each_other_do_not_hide_the_song(tmp_path: Path, share: Share) -> None:
    """Windows still remembers Hidden from the name in between. It is not the song's own mark."""
    song, other = tmp_path / "song.mp3", tmp_path / "Song.mp3"
    song.write_bytes(b"a song")
    for turn in range(3):
        stage = tmp_path / f".song.{turn}.stage.mp3"
        stage.write_bytes(b"version %d" % turn)
        _save(song, stage)
        for old, new in ((song, other), (other, song)):
            member = rename.FilenameRenameMember(mutation._identity(old), new, tmp_path)
            rename.FilenameRenameService._move_member(
                member, operation_id=uuid4().hex, folders=rename.MoveFolders([tmp_path])
            )
            assert os.listdir(tmp_path) == [new.name]
            assert shown(new) == 0


@pytest.mark.parametrize("undo", [False, True])
def test_a_rename_that_stopped_halfway_ends_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: Share, undo: bool
) -> None:
    factory, service, source, target = _rename(tmp_path, "song.mp3", "SONG")
    plan = _rename_plan(tmp_path, source, target, source.parent)
    receipt = service.execute(plan, confirmation_id=plan.plan_id) if undo else None
    publish = rename._publish_without_replace

    def stop(old: Path, new: Path, **proof: Any) -> None:
        publish(old, new, **proof)
        if new.name.startswith("."):
            raise SystemExit("power cut")

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_publish_without_replace", stop)
        with pytest.raises(SystemExit):
            if receipt is None:
                service.execute(plan, confirmation_id=plan.plan_id)
            else:
                service.undo(receipt.operation_id)
    (left,) = source.parent.iterdir()
    assert left.name.startswith(".") and shown(left) == HIDDEN
    recover_media_transactions(factory)
    (song,) = source.parent.iterdir()
    assert song.name == (target if undo else source).name
    assert shown(song) == 0


def test_an_album_that_stopped_halfway_ends_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: Share
) -> None:
    for song, changes in _album(tmp_path, monkeypatch):
        with monkeypatch.context() as patch:
            albums._stop_after(patch, "rename")
            with pytest.raises(albums.PowerLoss):
                changes[0][0]()
        engine = create_database(tmp_path / "library.sqlite3")
        MoveWithoutCopy(create_session_factory(engine), projection=None).recover_pending()
        engine.dispose()
        (now,) = song.parent.iterdir()
        assert not now.name.startswith(".") and shown(now) == 0


def test_a_repair_that_stopped_halfway_gives_the_song_back_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: Share
) -> None:
    with repair_bench.opened("riff", tmp_path, monkeypatch) as bench:
        bench.stop_after(monkeypatch, "take_off")
        assert bench.files() and not bench.song.exists()
        bench.operations.recover()
        assert bench.song.read_bytes() == bench.original
        assert shown(bench.song) == 0


def test_a_removed_song_comes_back_visible(tmp_path: Path, share: Share) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "library" / "song.mp3"
    song.parent.mkdir()
    song.write_bytes(b"managed recovery bytes")
    _record_current_path(factory, song)
    removal = duplicate_recycle.RecoverableFileRemovalService(factory)
    receipt = _restore_receipt(removal.remove(path=song, recovery_directory=tmp_path / "managed"))
    duplicate_recycle.DuplicateRecycleService(factory).restore(receipt)
    assert song.is_file() and shown(song) == 0


def test_a_picture_that_its_maker_hid_stays_hidden(tmp_path: Path, share: Share) -> None:
    """Windows and Plex hide folder pictures. Only a song gets visible by itself."""
    stage, picture = tmp_path / ".folder.stage.jpg", tmp_path / "folder.jpg"
    stage.write_bytes(b"picture")
    mark(stage, HIDDEN | SYSTEM)
    exact_files.move(stage, picture, exact_files.named_content(stage))
    assert shown(picture) == HIDDEN | SYSTEM


@pytest.mark.parametrize("bits", [0, HIDDEN | SYSTEM])
def test_the_letter_case_of_a_picture_leaves_it_as_it_was(
    tmp_path: Path, share: Share, bits: int
) -> None:
    picture, target = tmp_path / "folder.jpg", tmp_path / "Folder.jpg"
    picture.write_bytes(b"picture")
    mark(picture, bits)
    move = rename.CompanionMove(rename.capture_file_identity(picture), target)
    rename.FilenameRenameService._move_member(
        move, operation_id=uuid4().hex, folders=rename.MoveFolders([tmp_path])
    )
    assert os.listdir(tmp_path) == [target.name]
    assert shown(target) == bits


def test_a_song_with_a_name_like_38_special_gets_visible(tmp_path: Path, share: Share) -> None:
    """The share says Hidden for its present name. That is not what a person chose."""
    source, target = tmp_path / ".38 Song.mp3", tmp_path / "38 Song.mp3"
    source.write_bytes(b"a song")
    mark(source, HIDDEN)
    exact_files.move(source, target, mutation._identity(source))
    assert shown(target) == 0


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    song, stage = tmp_path / "song.mp3", tmp_path / ".song.stage.mp3"
    song.write_bytes(b"before")
    stage.write_bytes(b"after!")
    return song, stage


def _save(song: Path, stage: Path) -> None:
    exact_files.replace(
        stage, song, current=mutation._identity(song), incoming=mutation._identity(stage)
    )


def test_a_song_keeps_its_creation_date_and_other_marks(tmp_path: Path, share: Share) -> None:
    import stat

    song, stage = _pair(tmp_path)
    created = song.stat().st_birthtime_ns
    mark(stage, stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED)
    modified = stage.stat().st_mtime_ns
    _save(song, stage)
    now = song.stat()
    assert (now.st_birthtime_ns, now.st_mtime_ns) == (created, modified)
    assert now.st_file_attributes & stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED
    assert [name.name for name in share.set] == [song.name]  # asked once


def test_a_read_only_song_is_neither_written_nor_unlocked(tmp_path: Path, share: Share) -> None:
    song, stage = _pair(tmp_path)
    mark(song, READ_ONLY | HIDDEN)
    try:
        with pytest.raises(OSError):
            _save(song, stage)
        assert song.read_bytes() == b"before"
        assert shown(song) == READ_ONLY | HIDDEN
    finally:
        os.chmod(song, 0o600)


@pytest.mark.parametrize("route", ["replace", "move", "link"])
def test_a_share_that_refuses_the_mark_gets_a_note_not_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: Share, route: str
) -> None:
    """The song is written and proven by then. A failure here would write it twice."""
    notes: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "beatneat.logging.diagnostic_event", lambda name, **more: notes.append((name, more))
    )
    asked: list[Path] = []

    def refuse(path: Path, *, write: bool) -> int:
        asked.append(path)
        raise PermissionError("synthetic refusal")

    monkeypatch.setattr(safety, "_open_for_attributes", refuse)
    song, stage = _pair(tmp_path)
    mark(stage, HIDDEN)
    if route == "replace":
        _save(song, stage)
    else:
        song.unlink()
        if route == "move":
            exact_files.move(stage, song, mutation._identity(stage))
        else:
            with exact_files.hold(stage, mutation._identity(stage), move=True) as held:
                exact_files.publish_link(held, song)
    assert song.read_bytes() == b"after!"
    assert not stage.exists()
    assert asked == [song]
    assert [(name, more["path"]) for name, more in notes] == [
        ("song_visibility_not_restored", str(song))
    ]


def test_a_name_costs_one_mark_and_only_after_a_dot(tmp_path: Path, share: Share) -> None:
    song, stage = _pair(tmp_path)
    exact_files.move(song, tmp_path / "other.mp3", mutation._identity(song))
    assert not share.set
    exact_files.move(stage, song, mutation._identity(stage))
    assert [name.name for name in share.set] == [song.name]


def test_another_programs_file_at_the_name_keeps_its_marks(tmp_path: Path, share: Share) -> None:
    song, stage = _pair(tmp_path)
    ours = stage.lstat()
    song.write_bytes(b"saved by another program")
    mark(song, HIDDEN)
    safety.finish_file(song, ours, 0)
    assert shown(song) == HIDDEN


def test_the_repairs_give_a_file_the_bits_they_are_told(tmp_path: Path, share: Share) -> None:
    for bits in (0, HIDDEN):
        incoming, place = tmp_path / ".song.new.mp3", tmp_path / f"song {bits}.mp3"
        incoming.write_bytes(b"a song")
        mark(incoming, HIDDEN)
        recovery_transaction._publish_without_replace(incoming, place, bits)
        assert shown(place) == bits
