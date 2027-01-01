"""How often one change reads a song from a drive that gives files no lasting number.

Such a drive cannot say "this is still the same file". The bytes have to, and each read of a long
recording over a network takes many seconds. The figures are whole reads of one song, counted by
the operating system, as measured for 0.9.1.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_artwork_mutation as art
from tests.unit.application import test_filename_rename as names
from tests.unit.application import test_v0865_apply_safety as tags
from tests.unit.application.test_duplicate_recycle import _record_current_path
from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt

from beatneat.application import duplicate_recycle as removal
from beatneat.application import exact_files
from beatneat.application import filename_rename as rename
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.db.engine import create_database, create_session_factory
from beatneat.filesystem import no_replace

_FRAME = (b"\xff\xfb\x90\x64" + b"audio" * 82)[:417]
_MB = 6

# Reads in 0.9.1. Its Undo of a moved song read it 13 times.
BEFORE = {
    "apply": 9,
    "apply undo": 9,
    "apply with a new name": 11,
    "undo of a new name": 13,
    "cover": 10,
    "cover undo": 8,
    "rename": 11,
    "rename undo": 10,
    "removal": 5,
    "restore": 7,
}


def _bytes_read() -> int:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("reads", "writes", "others", "read", "written", "other")
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessIoCounters.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        counters = Counters()
        assert kernel.GetProcessIoCounters(kernel.GetCurrentProcess(), ctypes.byref(counters))
        return int(counters.read)
    for line in Path("/proc/self/io").read_text().splitlines():
        if line.startswith("rchar: "):
            return int(line[7:])
    raise AssertionError("The system does not count reads.")


@contextmanager
def _drive(monkeypatch: pytest.MonkeyPatch, kind: str) -> Iterator[None]:
    numbers = count(2**60)
    known: dict[tuple[int, int], str] = {}
    renamed: dict[tuple[int, int], int] = {}

    def number(path: object, info: os.stat_result) -> int:
        if kind == "no number":
            return 0
        if kind == "a new number at every look":
            return next(numbers)
        key = info.st_dev, info.st_ino
        if not isinstance(path, int):
            name = os.path.normcase(os.path.abspath(os.fsdecode(path)))  # type: ignore[arg-type]
            if known.setdefault(key, name) != name:
                known[key], renamed[key] = name, next(numbers)
        return renamed.get(key, info.st_ino)

    def report(original: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
        def look(path: Any, *args: Any, **options: Any) -> os.stat_result:
            info = original(path, *args, **options)
            if not stat.S_ISREG(info.st_mode):
                return info
            fields, more = info.__reduce__()[1]
            return os.stat_result((*fields[:1], number(path, info), *fields[2:]), more)

        return look

    with monkeypatch.context() as patch:
        if kind != "lasting numbers":
            for name in ("stat", "lstat", "fstat"):
                patch.setattr(os, name, report(getattr(os, name)))
        yield


def _grow(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(_FRAME * (_MB * 1_000_000 // len(_FRAME)))


def _tag_change(tmp_path: Path, *, move: bool, undo: bool) -> Callable[[], object]:
    store, manifest, _source = (tags._move_manifest if move else tags._in_place_manifest)(
        tmp_path, "drive"
    )
    if not undo:
        return lambda: tags._apply(store, manifest)
    receipt = tags._apply(store, manifest)
    tags._complete_projection(store, receipt.operation_id)
    return lambda: MetadataMutationExecutor(event_store=store).undo(receipt)


def _cover(tmp_path: Path, *, undo: bool) -> Callable[[], object]:
    source = art._source_mp3(tmp_path / "music" / "song.mp3")
    executor, proof, authorization, store = art._authorized_executor(tmp_path, source)

    def apply() -> Any:
        return executor.apply(
            source=source,
            artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=proof,
            authorization=authorization,
        )

    if not undo:
        return apply
    receipt = apply()
    art._finalize_projection(store, receipt.operation_id)
    return lambda: executor.undo(receipt.operation_id)


def _rename(tmp_path: Path, *, undo: bool) -> Callable[[], object]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = names._seed_track(factory, tmp_path / "library")
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    if not undo:
        return lambda: service.execute(plan, confirmation_id=plan.plan_id)
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    return lambda: service.undo(receipt.operation_id)


def _removal(tmp_path: Path, *, restore: bool) -> Callable[[], object]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "library" / "song.mp3"
    source.parent.mkdir()
    _grow(source)
    _record_current_path(factory, source)
    service = removal.RecoverableFileRemovalService(factory)
    if not restore:
        return lambda: service.remove(path=source, recovery_directory=tmp_path / "managed")
    receipt = _restore_receipt(service.remove(path=source, recovery_directory=tmp_path / "managed"))
    return lambda: removal.DuplicateRecycleService(factory).restore(receipt)


def _needs_exclusive_rename(folder: Path) -> None:
    """The figures are for drives that can rename a file only to a free name."""
    if os.name == "nt":
        return
    probe = folder / "probe"
    probe.touch()
    try:
        no_replace.move_posix(probe, folder / "moved", sys.platform)
    except OSError:
        pytest.skip("This drive moves files by hard link. See the next test.")


OPERATIONS: dict[str, Callable[[Path], Callable[[], object]]] = {
    "apply": lambda path: _tag_change(path, move=False, undo=False),
    "apply undo": lambda path: _tag_change(path, move=False, undo=True),
    "apply with a new name": lambda path: _tag_change(path, move=True, undo=False),
    "undo of a new name": lambda path: _tag_change(path, move=True, undo=True),
    "cover": lambda path: _cover(path, undo=False),
    "cover undo": lambda path: _cover(path, undo=True),
    "rename": lambda path: _rename(path, undo=False),
    "rename undo": lambda path: _rename(path, undo=True),
    "removal": lambda path: _removal(path, restore=False),
    "restore": lambda path: _removal(path, restore=True),
}


@pytest.mark.skipif(
    sys.platform not in {"win32", "linux"}, reason="Only Windows and Linux count a program's reads."
)
@pytest.mark.parametrize("operation", list(OPERATIONS))
@pytest.mark.parametrize(
    "drive", ["lasting numbers", "no number", "a new number at every look", "renumbers on rename"]
)
def test_a_change_reads_a_song_at_most_half_as_often_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, drive: str
) -> None:
    from mutagen.id3 import ID3

    _needs_exclusive_rename(tmp_path)
    for module, maker in ((tags, "_write_source"), (art, "_source_mp3")):
        make = getattr(module, maker)

        def grown(path: Path, *args: Any, _make: Any = make, **options: Any) -> Any:
            made = _make(path, *args, **options)
            _grow(path)
            return made

        monkeypatch.setattr(module, maker, grown)
    seed, save = names._seed_track, ID3.save

    def seeded(*args: Any, **options: Any) -> Path:
        def saved(self: ID3, path: Any, *rest: Any, **more: Any) -> None:
            save(self, path, *rest, **more)
            _grow(Path(path))

        with monkeypatch.context() as patch:
            patch.setattr(ID3, "save", saved)
            return seed(*args, **options)

    monkeypatch.setattr(names, "_seed_track", seeded)
    change = OPERATIONS[operation](tmp_path)
    size = max(path.stat().st_size for path in tmp_path.rglob("*.mp3"))
    assert size > _MB * 900_000
    # A song in a library is older than one step of the drive's clock.
    time.sleep(0.2)
    with _drive(monkeypatch, drive):
        started = _bytes_read()
        change()
        reads = (_bytes_read() - started) / size
    # One read more than 0.9.1 is the price of the second look before a removal on Linux. The
    # fraction leaves room for the database.
    allowed = BEFORE[operation] + 1 if drive == "lasting numbers" else BEFORE[operation] * 1.5
    assert reads <= allowed + 0.4, f"{operation}, {drive}: read {reads:.1f} times"


@pytest.mark.skipif(sys.platform != "linux", reason="Windows always has an exclusive rename.")
@pytest.mark.parametrize("drive", ["lasting numbers", "no number", "a new number at every look"])
def test_a_move_by_hard_link_reads_only_what_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    """First the file that moves, then the old copy right before it goes.

    Without a number the new name is read twice as well: before the old copy goes, and at the end.
    """

    def refuse(*_args: object, **_options: object) -> None:
        raise OSError(errno.EINVAL, "no exclusive rename")

    source, target = tmp_path / "song.mp3", tmp_path / "new.mp3"
    _grow(source)
    data = source.stat().st_size, hashlib.sha256(source.read_bytes()).hexdigest()
    move = no_replace.move_posix
    monkeypatch.setattr(
        no_replace,
        "move_posix",
        lambda *names, **folders: move(*names, **folders) if folders else refuse(),
    )
    with _drive(monkeypatch, drive):
        started = _bytes_read()
        exact_files.move(source, target, data)
        reads = (_bytes_read() - started) / data[0]
    assert not source.exists() and target.stat().st_size == data[0]
    assert reads <= (2 if drive == "lasting numbers" else 4) + 0.2, f"read {reads:.1f} times"


def _only_plain_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    """Some shares and merged drives can only rename a file over whatever has the name."""

    def refuse(*_args: object, **_options: object) -> None:
        raise OSError(errno.EINVAL, "no exclusive rename")

    monkeypatch.setattr(no_replace, "move_posix", refuse)


@pytest.mark.skipif(sys.platform != "linux", reason="Windows always has an exclusive rename.")
@pytest.mark.parametrize("place", ["library", "work folder"])
@pytest.mark.parametrize("moves", ["exclusive", "plain"])
@pytest.mark.parametrize(
    "drive", ["lasting numbers", "no number", "a new number at every look", "renumbers on rename"]
)
def test_a_removal_reads_a_song_before_its_last_look_and_at_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str, moves: str, place: str
) -> None:
    """A hidden work folder needs no move, so the last look is the only one. Without a number the
    copy that stays is read once more as well, right before the other one goes."""

    folder = tmp_path / (f".convert-{'b' * 32}" if place == "work folder" else "Music")
    folder.mkdir(mode=0o700)
    path, kept = folder / "song.mp3", tmp_path / "kept.mp3"
    _grow(path)
    kept.write_bytes(path.read_bytes())
    data = path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()
    time.sleep(0.05)
    if moves == "plain":
        _only_plain_moves(monkeypatch)
    with _drive(monkeypatch, drive), exact_files.hold(kept, data) as keep:
        started = _bytes_read()
        exact_files.retire(path, data, keep=keep)
        reads = (_bytes_read() - started) / data[0]
    assert not path.exists() and kept.stat().st_size == data[0]
    allowed = 2 if place == "library" else 1
    if drive in {"no number", "a new number at every look"}:
        allowed += 1
    assert reads <= allowed + 0.2, f"read {reads:.1f} times"


@pytest.mark.skipif(sys.platform != "linux", reason="Windows always has an exclusive rename.")
@pytest.mark.parametrize(
    "drive", ["lasting numbers", "no number", "a new number at every look", "renumbers on rename"]
)
def test_a_finished_song_leaves_its_work_folder_with_two_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    """On a drive that moves files by hard link: once to open it, once before the old name goes.
    Without a number the new name is read twice as well, as after any move by link."""

    folder = tmp_path / f".convert-{'b' * 32}"
    folder.mkdir(mode=0o700)
    source, target = folder / "song.mp3", tmp_path / "song.mp3"
    _grow(source)
    data = source.stat().st_size, hashlib.sha256(source.read_bytes()).hexdigest()
    _only_plain_moves(monkeypatch)
    with _drive(monkeypatch, drive):
        started = _bytes_read()
        exact_files.move(source, target, data)
        reads = (_bytes_read() - started) / data[0]
    assert not source.exists() and target.stat().st_size == data[0]
    assert reads <= (2 if drive == "lasting numbers" else 4) + 0.2, f"read {reads:.1f} times"
