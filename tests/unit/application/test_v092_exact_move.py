"""Filesystems that cannot rename without replacing an existing file."""

from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files, filename_rename
from beatneat.automation.recovery_transaction import words
from beatneat.filesystem import no_replace

_DATA = b"the approved song"
_EXPECTED = len(_DATA), hashlib.sha256(_DATA).hexdigest()


class _Drive:
    name = "posix"

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)


def _fail(number: int) -> Any:
    def fail(*args: object, **kwargs: object) -> None:
        raise OSError(number, "drive refused")

    return fail


@pytest.fixture
def drive(monkeypatch: pytest.MonkeyPatch) -> _Drive:
    simulated = _Drive()
    monkeypatch.setattr(exact_files, "os", simulated)
    monkeypatch.setattr(no_replace, "move_posix", _fail(errno.EINVAL))
    if os.name == "nt":
        # Keep the real descriptor and hard links. POSIX permits another process
        # to rename a file while the reader holds it.
        original = exact_files.safety.open_for_change

        def shared(
            path: Path, *, delete: bool, share_delete: bool, attributes: bool = False
        ) -> int:
            return original(path, delete=delete, share_delete=True, attributes=attributes)

        monkeypatch.setattr(exact_files.safety, "open_for_change", shared)
    return simulated


def _pair(directory: Path) -> tuple[Path, Path]:
    source, target = directory / "song.mp3", directory / "new.mp3"
    source.write_bytes(_DATA)
    return source, target


@pytest.mark.parametrize(
    "number", sorted({errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.ENOTSUP})
)
def test_rename_keeps_the_approved_file_on_a_link_only_drive(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    source, target = _pair(tmp_path)
    before = source.stat()
    monkeypatch.setattr(no_replace, "move_posix", _fail(number))
    filename_rename._publish_without_replace(source, target, expected=_EXPECTED, approved=before)
    assert not source.exists()
    assert target.read_bytes() == _DATA and os.path.samestat(before, target.stat())


@pytest.mark.parametrize("number", [errno.EOPNOTSUPP, errno.EPERM, errno.EINVAL])
def test_neither_move_available_leaves_source_in_place(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    source, target = _pair(tmp_path)
    monkeypatch.setattr(drive, "link", _fail(number))
    with pytest.raises(OSError, match="without the risk of replacing"):
        exact_files.move(source, target, _EXPECTED)
    assert source.read_bytes() == _DATA and not target.exists()


def test_link_never_replaces_a_late_arrival(tmp_path: Path, drive: _Drive) -> None:
    source, target = _pair(tmp_path)
    target.write_bytes(b"mine")
    with pytest.raises(FileExistsError):
        exact_files.move(source, target, _EXPECTED)
    assert source.read_bytes() == _DATA and target.read_bytes() == b"mine"


@pytest.mark.parametrize("number", [errno.EACCES, errno.EXDEV, errno.EIO, errno.ENOENT])
def test_no_fallback_for_other_move_errors(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    source, target = _pair(tmp_path)
    monkeypatch.setattr(no_replace, "move_posix", _fail(number))
    with pytest.raises(OSError) as caught:
        exact_files.move(source, target, _EXPECTED)
    assert caught.value.errno == number
    assert source.read_bytes() == _DATA and not target.exists()


@pytest.mark.parametrize("which", ["source", "target"])
@pytest.mark.parametrize("same", [True, False])
def test_exchanged_name_compares_the_bytes_before_retiring_the_original(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, which: str, same: bool
) -> None:
    source, target = _pair(tmp_path)
    replaced = source if which == "source" else target

    def exchange(old: Path, new: Path, **kwargs: Any) -> None:
        os.link(old, new, **kwargs)
        replaced.rename(tmp_path / "saved")
        replaced.write_bytes(_DATA if same else b"x" * len(_DATA))

    monkeypatch.setattr(drive, "link", exchange)
    if same:
        exact_files.move(source, target, _EXPECTED)
        assert not source.exists() and target.read_bytes() == _DATA
    else:
        with pytest.raises(exact_files.Changed):
            exact_files.move(source, target, _EXPECTED)
        assert replaced.read_bytes() == b"x" * len(_DATA)
        other = source if replaced == target else target
        assert other.read_bytes() == _DATA and not source.samefile(target)
    assert (tmp_path / "saved").read_bytes() == _DATA


def test_bytes_rechecked_during_retirement(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(tmp_path)
    digest = exact_files.descriptor_content

    def changed(fd: int, **kwargs: Any) -> exact_files.Content:
        return (5, "other") if target.exists() else digest(fd, **kwargs)

    monkeypatch.setattr(exact_files, "descriptor_content", changed)
    with pytest.raises(exact_files.Changed):
        exact_files.move(source, target, _EXPECTED)
    assert source.read_bytes() == target.read_bytes() == _DATA


def test_unidentified_source_is_verified_by_bytes_before_linking(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(tmp_path)

    def unidentified(fd: int) -> os.stat_result:
        original = os.fstat(fd)
        info = list(original)
        info[1] = 0
        fields = {k: getattr(original, k) for k in dir(original) if k.startswith("st_")}
        return os.stat_result(info, {**fields, "st_ino": 0})

    monkeypatch.setattr(drive, "fstat", unidentified)
    exact_files.move(source, target, _EXPECTED)
    assert target.read_bytes() == _DATA and not source.exists()


def test_windows_open_failure_names_the_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(tmp_path)
    monkeypatch.setattr(exact_files.safety, "open_for_change", _fail(errno.EACCES))
    with pytest.raises(PermissionError) as caught:
        exact_files.move(source, target, _EXPECTED)
    assert str(source) in words(caught.value)
    assert source.read_bytes() == _DATA and not target.exists()


@pytest.mark.parametrize("links", [True, False])
def test_first_case_only_step_uses_the_same_method_as_the_return(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, links: bool
) -> None:
    source, _ = _pair(tmp_path)
    target = source.with_name("Song.mp3")
    member = filename_rename.FilenameRenameMember(
        filename_rename.capture_source_identity(source), target, tmp_path
    )
    monkeypatch.setattr(filename_rename, "_path_key", lambda p: str(p).casefold())
    move = filename_rename.FilenameRenameService._move_member
    folders = filename_rename.MoveFolders([tmp_path])
    if links:
        move(member, operation_id="case-change", folders=folders)
        assert os.listdir(tmp_path) == [target.name] and target.read_bytes() == _DATA
    else:
        monkeypatch.setattr(drive, "link", _fail(errno.EOPNOTSUPP))
        with pytest.raises(OSError, match="without the risk of replacing"):
            move(member, operation_id="case-change", folders=folders)
        assert os.listdir(tmp_path) == [source.name] and source.read_bytes() == _DATA


@pytest.mark.skipif(os.name != "nt", reason="Windows names a held file through its handle.")
def test_windows_rename_failure_names_the_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(tmp_path)
    monkeypatch.setattr(exact_files, "_rename_handle", _fail(errno.EACCES))
    with pytest.raises(PermissionError) as caught:
        exact_files.move(source, target, _EXPECTED)
    assert str(source) in words(caught.value)
    assert source.read_bytes() == _DATA and not target.exists()


def test_new_arrival_after_link_retirement_is_never_moved_back(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _pair(tmp_path)
    retire = exact_files.safety.remove_verified_file_by_handle
    attempts = []

    def no_move(old: Path, new: Path, *args: Any, **kwargs: Any) -> None:
        if not kwargs:
            attempts.append((old, new))
        raise OSError(errno.EINVAL, "unsupported")

    def arrival(*args: Any, **kwargs: Any) -> bool:
        assert retire(*args, **kwargs)
        target.rename(tmp_path / "saved")
        target.write_bytes(b"a new arrival")
        return True

    monkeypatch.setattr(no_replace, "move_posix", no_move)
    monkeypatch.setattr(exact_files.safety, "remove_verified_file_by_handle", arrival)
    with pytest.raises(exact_files.Changed):
        exact_files.move(source, target, _EXPECTED)
    assert attempts == [(source, target)]
    assert target.read_bytes() == b"a new arrival" and not source.exists()
    assert (tmp_path / "saved").read_bytes() == _DATA


@pytest.mark.parametrize("same_size", [False, True])
def test_arrival_after_native_move_is_never_hidden_at_the_stage_name(
    tmp_path: Path, drive: _Drive, monkeypatch: pytest.MonkeyPatch, same_size: bool
) -> None:
    source, target = tmp_path / ".operation.stage", tmp_path / "song.mp3"
    source.write_bytes(_DATA)
    rival = b"!" * len(_DATA) if same_size else _DATA + b"my tags"
    saved = tmp_path / "other.tmp"
    saved.write_bytes(rival)
    stamp = source.stat().st_mtime_ns
    os.utime(saved, ns=(stamp, stamp))
    attempts = []

    def publish(old: Path, new: Path, _platform: str) -> None:
        attempts.append((old, new))
        old.rename(new)
        if new == target:
            # On Windows an open target permits a rename but not replacement.
            new.rename(tmp_path / "displaced.mp3")
            saved.rename(new)

    monkeypatch.setattr(no_replace, "move_posix", publish)
    with pytest.raises(exact_files.Changed, match=r"song\.mp3"):
        exact_files.move(source, target, _EXPECTED)
    assert attempts == [(source, target)]
    assert target.read_bytes() == rival
    assert not source.exists()
