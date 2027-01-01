"""Why a recovery copy stays, and where, in one sentence for each reason."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v092_foreign_saves import share  # noqa: F401

from beatneat.application import exact_files, restored_file

_SONG, _RIVAL = b"the approved song", b"somebody's edits!"
_DATA = len(_SONG), hashlib.sha256(_SONG).hexdigest()
windows = pytest.mark.skipif(os.name != "nt", reason="Windows keeps open files from others")
posix = pytest.mark.skipif(os.name == "nt", reason="Linux and macOS use a private folder")


def _pair(folder: Path) -> tuple[Path, Path]:
    song, copy = folder / "song.mp3", folder / "recovery" / "song.mp3"
    copy.parent.mkdir()
    for path in (song, copy):
        path.write_bytes(_SONG)
        os.utime(path, ns=(10**18,) * 2)
    return song, copy


def _replace(path: Path) -> None:
    rival = path.with_name("rival.tmp")
    rival.write_bytes(_RIVAL)
    os.utime(rival, ns=(10**18,) * 2)
    path.rename(path.with_name("before.mp3"))
    rival.rename(path)


def _release(song: Path, copy: Path) -> str | None:
    return restored_file.release_recovery_copy(song, _DATA, copy)


def test_a_lasting_number_lets_the_copy_go(tmp_path: Path) -> None:
    song, copy = _pair(tmp_path)
    assert _release(song, copy) is None and not copy.exists()


def test_a_copy_that_the_caller_needs_stays_without_a_word(tmp_path: Path) -> None:
    song, copy = _pair(tmp_path)
    assert restored_file.release_recovery_copy(song, _DATA, copy, retain=True) is None
    assert copy.read_bytes() == _SONG


@pytest.mark.parametrize("numbers", ["missing", "new at every look"])
def test_windows_refusing_a_conflicting_open_is_no_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, numbers: str
) -> None:
    """A real WSL drive refused it before and after Linux replaced the open file."""
    song, copy = _pair(tmp_path)
    actual, count = exact_files.same_id, iter(range(1, 10**6))

    def look(one: os.stat_result, other: os.stat_result) -> bool:
        number = [0, 0] if numbers == "missing" else [next(count), next(count)]
        fields = [
            os.stat_result((info.st_mode, new, *info[2:10]))
            for info, new in zip((one, other), number, strict=True)
        ]
        return actual(*fields)

    monkeypatch.setattr(exact_files, "same_id", look)
    notice = _release(song, copy)
    assert copy.read_bytes() == _SONG
    assert notice == (
        f'This drive can\'t prove that "{song}" stays unchanged, so BeatNeat keeps the recovery '
        f'copy at "{copy}".'
    )


@windows
def test_another_program_holding_the_new_version_is_no_proof(
    tmp_path: Path,
    share: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    import _winapi

    song, copy = _pair(tmp_path)
    digest, reads, theirs = exact_files.descriptor_content, [], []

    def read(fd: int, **options: Any) -> exact_files.Content:
        data = digest(fd, **options)
        reads.append(fd)
        if len(reads) == 1:
            _replace(song)
            # Open without delete sharing, as a program that still shows its version.
            theirs.append(_winapi.CreateFile(str(song), _winapi.GENERIC_READ, 1, 0, 3, 0, 0))
        return data

    share.setattr(exact_files, "descriptor_content", read)
    try:
        notice = _release(song, copy)
    finally:
        for handle in theirs:
            _winapi.CloseHandle(handle)
    assert theirs and song.read_bytes() == _RIVAL
    assert copy.read_bytes() == _SONG and notice is not None and str(copy) in notice


@windows
@pytest.mark.parametrize("program", ["reads alone", "writes"])
def test_a_song_that_is_only_open_elsewhere_has_not_changed(tmp_path: Path, program: str) -> None:
    import _winapi

    song, copy = _pair(tmp_path)
    access, shared = _winapi.GENERIC_READ, 0
    if program == "writes":
        access, shared = access | _winapi.GENERIC_WRITE, 3
    handle = _winapi.CreateFile(str(song), access, shared, 0, 3, 0, 0)
    try:
        notice = _release(song, copy)
    finally:
        _winapi.CloseHandle(handle)
    assert notice == (
        f'"{song}" is open in another program, so BeatNeat keeps the recovery copy at "{copy}".'
    )


@windows
def test_the_place_is_named_even_if_the_copy_cannot_be_read(tmp_path: Path) -> None:
    import _winapi

    song, copy = _pair(tmp_path)
    _replace(song)
    handle = _winapi.CreateFile(
        str(copy), _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, 0, 3, 0, 0
    )
    try:
        notice = _release(song, copy)
    finally:
        _winapi.CloseHandle(handle)
    assert notice == (
        f'Another program changed or moved "{song}", so BeatNeat keeps the recovery copy at '
        f'"{copy}".'
    )


@posix
def test_the_private_folder_is_named_if_the_copy_cannot_return(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import recovery_retirement

    song, copy = _pair(tmp_path)
    take = recovery_retirement._take

    def taken(*names: Any) -> Any:
        proof = take(*names)
        _replace(song)
        copy.write_bytes(b"another file")  # a sync program takes the name meanwhile
        return proof

    monkeypatch.setattr(recovery_retirement, "_take", taken)
    notice = _release(song, copy)
    (kept,) = [
        path for path in copy.parent.rglob("*") if path.is_file() and path.read_bytes() == _SONG
    ]
    assert kept != copy and notice is not None and f'"{kept}"' in notice


def test_a_long_list_of_notices_is_cut_but_says_so() -> None:
    notices = [f"copy {number}" for number in range(8)]
    shown = restored_file.shown_notices(notices)
    assert shown[:5] == notices[:5] and shown[5:] == [
        "3 more copies are kept. Activity lists each place."
    ]
    assert restored_file.shown_notices(notices[:5]) == notices[:5]


@pytest.mark.parametrize("many", [6, 400])
def test_the_rest_of_a_long_list_is_in_one_named_folder(tmp_path: Path, many: int) -> None:
    root = tmp_path / "recovery" / "library-delete-recovery"
    texts = [
        f'Another program changed "x", so BeatNeat keeps the recovery copy at "{root / str(n)}".'
        for n in range(many)
    ]
    shown = restored_file.shown_notices(texts)
    assert shown[:5] == texts[:5] and len(shown) == 6
    assert shown[5].startswith("1 more copy is" if many == 6 else "395 more copies are")
    assert f'All of them are in "{root}"' in shown[5]


def test_the_restore_tool_shows_the_first_notices_only() -> None:
    from types import SimpleNamespace

    from beatneat.ui.backup_compare_tool import BackupCompareTool

    rows = [
        {"path": f"C:/{n}.mp3", "notice": f'BeatNeat keeps the copy at "C:/recovery/{n}/{n}.mp3".'}
        for n in range(400)
    ]
    service = SimpleNamespace(
        execute_recovery_restore=lambda **_: {
            "restored": rows,
            "restored_count": 400,
            "failed": [{"path": "C:/x.mp3", "message": "refused"}],
        }
    )
    out = BackupCompareTool.apply(
        BackupCompareTool.__new__(BackupCompareTool),
        service,
        SimpleNamespace(context={"confirmation_id": "x"}),  # type: ignore[arg-type]
        lambda *_a, **_k: None,
    )
    assert len(out.problems) == 7 and "395 more copies are kept" in out.problems[-1]
