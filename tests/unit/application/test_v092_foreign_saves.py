"""Another program saves a song while BeatNeat changes it, on a share that can't tell files apart.

The share gives files no number and no change time, and it lets others replace an open file. The
other program's version has the same size and time. Two missing numbers say nothing. Only the bytes
show that this is another file, so BeatNeat has to read them right before the change.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application import test_artwork_mutation as art
from tests.unit.application import test_filename_rename as names
from tests.unit.application import test_v0865_apply_safety as tags

from beatneat.application import (
    artwork_mutation,
    bulk_undo_recovery,
    filesystem_safety,
    metadata_mutation,
)
from beatneat.application import filename_rename as rename
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.db.engine import create_database, create_session_factory


def _numberless(original: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
    def look(path: Any, *args: Any, **options: Any) -> os.stat_result:
        info = original(path, *args, **options)
        if not stat.S_ISREG(info.st_mode):
            return info
        fields, more = info.__reduce__()[1]
        times = {
            name: 0 if name.endswith("_ns") else 0.0
            for name in more
            if name.startswith(("st_ctime", "st_birthtime"))
        }
        return os.stat_result((*fields[:1], 0, *fields[2:9], 0), {**more, **times})

    return look


@pytest.fixture
def share(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("stat", "lstat", "fstat"):
        monkeypatch.setattr(os, name, _numberless(getattr(os, name)))
    if os.name != "nt":
        return monkeypatch
    import _winapi
    import msvcrt

    opened = os.open
    changing = os.O_WRONLY | os.O_RDWR | os.O_CREAT

    def ignoring(path: Any, flags: int, *args: Any, **options: Any) -> int:
        if flags & changing or not os.path.isfile(path):
            return opened(path, flags, *args, **options)
        # As Windows' own open for reading, but others may rename or replace the file as well.
        handle = _winapi.CreateFile(os.fspath(path), _winapi.GENERIC_READ, 7, 0, 3, 0, 0)
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)

    monkeypatch.setattr(os, "open", ignoring)
    if (held := getattr(filesystem_safety, "open_for_change", None)) is not None:
        monkeypatch.setattr(
            filesystem_safety,
            "open_for_change",
            lambda path, **options: held(path, **{**options, "share_delete": True}),
        )
    return monkeypatch


def _save_over(path: Path) -> bytes:
    """The other program's version: one byte differs, the size and the time do not."""
    data, times = path.read_bytes(), path.stat()
    edited = data[:-1] + bytes([data[-1] ^ 1])
    saved = path.with_name("saving.tmp")
    saved.write_bytes(edited)
    os.utime(saved, ns=(times.st_atime_ns, times.st_mtime_ns))
    path.rename(path.with_name("replaced.tmp"))
    saved.rename(path)
    return edited


def _tags(folder: Path, *, move: bool, undo: bool) -> tuple[Callable[[], object], Path, Path]:
    store, manifest, source = (tags._move_manifest if move else tags._in_place_manifest)(
        folder, "share"
    )
    if not undo:
        return lambda: tags._apply(store, manifest), source, manifest.target_path
    receipt = tags._apply(store, manifest)
    tags._complete_projection(store, receipt.operation_id)
    executor = MetadataMutationExecutor(event_store=store)
    return lambda: executor.undo(receipt), manifest.target_path, source


def _cover(folder: Path, *, undo: bool) -> tuple[Callable[[], object], Path, Path]:
    song = art._source_mp3(folder / "music" / "song.mp3")
    executor, proof, authorization, store = art._authorized_executor(folder, song)

    def apply() -> Any:
        return executor.apply(
            source=song,
            artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
            backup_directory=folder / "backups",
            provenance=proof,
            authorization=authorization,
        )

    if not undo:
        return apply, song, song
    receipt = apply()
    art._finalize_projection(store, receipt.operation_id)
    return lambda: executor.undo(receipt.operation_id), song, song


def _rename(folder: Path, *, undo: bool) -> tuple[Callable[[], object], Path, Path]:
    factory = create_session_factory(create_database(folder / "inventory.sqlite3"))
    source = names._seed_track(factory, folder / "library")
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=folder / "backups",
    ).plan
    target = plan.members[0].target_path
    if not undo:
        return lambda: service.execute(plan, confirmation_id=plan.plan_id), source, target
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    return lambda: service.undo(receipt.operation_id), target, source


_Operation = Callable[[Path], tuple[Callable[[], object], Path, Path]]
IN_PLACE: dict[str, _Operation] = {
    "apply": lambda path: _tags(path, move=False, undo=False),
    "apply undo": lambda path: _tags(path, move=False, undo=True),
    "apply with a new name": lambda path: _tags(path, move=True, undo=False),
    "cover": lambda path: _cover(path, undo=False),
    "cover undo": lambda path: _cover(path, undo=True),
}
MOVES: dict[str, _Operation] = {
    "apply with a new name": IN_PLACE["apply with a new name"],
    "undo of a new name": lambda path: _tags(path, move=True, undo=True),
    "rename": lambda path: _rename(path, undo=False),
    "rename undo": lambda path: _rename(path, undo=True),
}


@pytest.mark.parametrize("operation", list(IN_PLACE))
def test_a_version_saved_before_the_change_stays(
    tmp_path: Path, share: pytest.MonkeyPatch, operation: str
) -> None:
    change, song, _target = IN_PLACE[operation](tmp_path)
    saved: list[bytes] = []
    for module in (metadata_mutation, artwork_mutation):
        flush = module._fsync_file

        def flushed(path: Path, _flush: Any = flush) -> None:
            # The new version is ready beside the song. The change comes next.
            if not saved and path != song and path.parent == song.parent:
                saved.append(_save_over(song))
            _flush(path)

        share.setattr(module, "_fsync_file", flushed)
    if operation == "apply with a new name":
        promote = metadata_mutation._promote_without_replace

        def promoted(*args: Any) -> None:
            if not saved:
                saved.append(_save_over(song))
            promote(*args)

        share.setattr(metadata_mutation, "_promote_without_replace", promoted)
    with pytest.raises((RuntimeError, OSError)):
        change()
    assert saved and song.read_bytes() == saved[0]


@pytest.mark.parametrize("operation", list(MOVES))
def test_the_old_copy_stays_if_the_new_one_was_replaced(
    tmp_path: Path, share: pytest.MonkeyPatch, operation: str
) -> None:
    change, old, new = MOVES[operation](tmp_path)
    song, saved = old.read_bytes(), []

    def replaced_first(path: Path) -> None:
        if path.name == old.name and new.exists() and not saved:
            saved.append(_save_over(new))

    if os.name == "nt":
        remove = filesystem_safety._open_shared_delete_descriptor

        def opened(path: Path) -> int:
            replaced_first(path)
            return remove(path)

        share.setattr(filesystem_safety, "_open_shared_delete_descriptor", opened)
    else:
        from beatneat.application import recovery_retirement

        take = recovery_retirement._take

        def taken(source: Any, *rest: Any) -> Any:
            replaced_first(old.parent / source.name)
            return take(source, *rest)

        share.setattr(recovery_retirement, "_take", taken)
    unlink = Path.unlink

    def unlinked(self: Path, *args: Any, **options: Any) -> None:
        replaced_first(self)
        unlink(self, *args, **options)

    share.setattr(Path, "unlink", unlinked)
    with pytest.raises((RuntimeError, OSError)):
        change()
    assert saved and new.read_bytes() == saved[0]
    assert old.read_bytes() == song


@pytest.mark.parametrize("replaced", [False, True], ids=["one file", "replaced"])
def test_a_second_name_goes_only_while_the_first_has_the_song(
    tmp_path: Path, share: pytest.MonkeyPatch, replaced: bool
) -> None:
    """An interrupted Undo can leave the song at a hidden name as well."""
    song = tmp_path / "song.mp3"
    song.write_bytes(b"the original song")
    before = metadata_mutation.capture_source_identity(song)
    operation = "0" * 32
    hidden = bulk_undo_recovery.undo_staging_paths(song, operation, song.suffix)[0]
    os.link(song, hidden)
    event: Any = SimpleNamespace(operation_id=operation, payload={"staged": str(hidden)})
    member: Any = SimpleNamespace(source_path=song, before=before)
    if replaced:
        _save_over(song)
        with pytest.raises(metadata_mutation.MetadataMutationError):
            bulk_undo_recovery._drop_stage_link(event, member, song)
        assert hidden.read_bytes() == b"the original song"
    else:
        bulk_undo_recovery._drop_stage_link(event, member, song)
        assert not hidden.exists() and song.read_bytes() == b"the original song"
