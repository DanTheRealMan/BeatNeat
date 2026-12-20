"""A share that lets others replace a file that BeatNeat holds open.

Windows keeps an open file at its name if BeatNeat does not share deletes. The server of a share
has to enforce that. Some do not, and a program on the server itself is never asked. Without a
file number and a change time nothing but the bytes tells the two files apart.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files, filesystem_safety

_SONG, _RIVAL = b"the approved song", b"somebody's edits!"
_DATA = len(_SONG), hashlib.sha256(_SONG).hexdigest()


@pytest.fixture
def share(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """No file number, no change time, and nobody is kept from replacing an open file."""

    def report(original: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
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

    for name in ("stat", "lstat", "fstat"):
        monkeypatch.setattr(os, name, report(getattr(os, name)))
    actual = filesystem_safety.open_for_change

    def ignoring(path: Path, **options: Any) -> int:
        return actual(path, **{**options, "share_delete": True})

    monkeypatch.setattr(filesystem_safety, "open_for_change", ignoring)
    return monkeypatch


def _songs(folder: Path) -> tuple[Path, Path]:
    kept, other = folder / "kept.mp3", folder / "other.mp3"
    for path in (kept, other):
        path.write_bytes(_SONG)
        os.utime(path, ns=(10**18, 10**18))
    return kept, other


def _replace(path: Path) -> None:
    """Another program saves its version, with the same size and times."""
    rival = path.with_name("rival.tmp")
    rival.write_bytes(_RIVAL)
    os.utime(rival, ns=(10**18, 10**18))
    path.rename(path.with_name("before.mp3"))
    rival.rename(path)


def test_the_last_look_finds_another_file_at_the_name(
    tmp_path: Path, share: pytest.MonkeyPatch
) -> None:
    kept, _other = _songs(tmp_path)
    with exact_files.hold(kept) as held:
        held.check()
        _replace(kept)
        with pytest.raises(exact_files.Changed):
            held.check()
    assert kept.read_bytes() == _RIVAL


def test_the_other_copy_stays_if_the_kept_one_was_replaced(
    tmp_path: Path, share: pytest.MonkeyPatch
) -> None:
    kept, other = _songs(tmp_path)
    with exact_files.hold(kept) as held:
        _replace(kept)
        with pytest.raises(exact_files.Changed):
            exact_files.retire(other, _DATA, keep=held)
    assert other.read_bytes() == _SONG and kept.read_bytes() == _RIVAL


def test_a_first_read_does_not_count_for_a_file_that_came_meanwhile(
    tmp_path: Path, share: pytest.MonkeyPatch
) -> None:
    kept, _other = _songs(tmp_path)
    digest, replaced = exact_files.descriptor_content, []

    def read(fd: int, **options: Any) -> exact_files.Content:
        data = digest(fd, **options)
        if not replaced:
            replaced.append(kept)
            _replace(kept)
        return data

    share.setattr(exact_files, "descriptor_content", read)
    with pytest.raises(exact_files.Changed), exact_files.hold(kept):
        raise AssertionError("The file at the name has other bytes.")


def test_moves_still_work_on_such_a_share(tmp_path: Path, share: pytest.MonkeyPatch) -> None:
    kept, _other = _songs(tmp_path)
    exact_files.move(kept, tmp_path / "new.mp3", _DATA)
    assert not kept.exists() and (tmp_path / "new.mp3").read_bytes() == _SONG


def test_a_hold_proves_nothing_without_a_lasting_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses a conflicting open here. It did so on a WSL drive, too, before and after
    Linux replaced the open file. So every last look reads the bytes at the name."""
    kept, _other = _songs(tmp_path)
    digest, reads = exact_files.descriptor_content, []

    def read(fd: int, **options: Any) -> exact_files.Content:
        reads.append(fd)
        return digest(fd, **options)

    monkeypatch.setattr(exact_files, "descriptor_content", read)
    with exact_files.hold(kept) as held:
        held.check()
        assert held.provable() and len(reads) == 1
        monkeypatch.setattr(exact_files, "same_id", lambda *_: False)
        for looks in (2, 3):
            held.check()
            assert not held.provable() and len(reads) == looks
