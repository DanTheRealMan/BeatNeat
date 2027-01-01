"""0.9.12: a song in a Windows folder that Docker hands to a Linux container.

There a file that was moved while anything has it open isn't found at its new name until everything
is closed, and the open file itself answers "No such file". The folder has no move that refuses a
taken name either. So each rename and each save failed, and a second copy of the song stayed in a
hidden folder. ``moved_files_hide`` makes any Linux folder behave like that.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files, file_recovery, recovery_retirement
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.filesystem import no_replace, work_folder_notes

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux moves files this way")

SONG = b"a song of the person"
SAVED = b"another save the same"


class MovedFilesHide:
    """Names of files that were moved while this program had them open."""

    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.hidden: dict[str, set[int]] = {}
        self.when_found: Callable[[Path], None] | None = None
        self.real = {
            name: getattr(os, name) for name in ("stat", "fstat", "open", "close", "rename")
        }
        self.real["replace"] = os.replace
        for name in ("stat", "fstat", "open", "close"):
            patch.setattr(os, name, getattr(self, name))
        patch.setattr(os, "rename", self._moves("rename"))
        patch.setattr(os, "replace", self._moves("replace"))
        patch.setattr(no_replace, "move_posix", self._no_exclusive_move)

    @staticmethod
    def _no_exclusive_move(*_args: Any, **_options: Any) -> None:
        raise OSError(errno.EINVAL, "Invalid argument")

    @staticmethod
    def _name(path: Any, folder: int | None) -> str:
        if folder is not None:
            return os.path.join(os.readlink(f"/proc/self/fd/{folder}"), os.fspath(path))
        return os.path.abspath(path)

    def _look(self, path: Any, folder: int | None) -> None:
        if not isinstance(path, int) and self._name(path, folder) in self.hidden:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(path))

    def stat(self, path: Any, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> Any:
        self._look(path, dir_fd)
        return self.real["stat"](path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    def fstat(self, fd: int) -> os.stat_result:
        if any(fd in open_files for open_files in self.hidden.values()):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory")
        found: os.stat_result = self.real["fstat"](fd)
        return found

    def open(self, path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        self._look(path, dir_fd)
        opened: int = self.real["open"](path, flags, mode, dir_fd=dir_fd)
        return opened

    def close(self, fd: int) -> None:
        self.real["close"](fd)
        for name, open_files in list(self.hidden.items()):
            open_files.discard(int(fd))
            if not open_files:
                del self.hidden[name]
                if self.when_found is not None:
                    self.when_found(Path(name))

    def _moves(self, name: str) -> Callable[..., None]:
        def move(
            source: Any, target: Any, *, src_dir_fd: Any = None, dst_dir_fd: Any = None
        ) -> None:
            there = self._name(source, src_dir_fd)
            facts = self.real["stat"](there, follow_symlinks=False)
            open_files = set()
            for entry in os.listdir("/proc/self/fd"):
                try:
                    seen = self.real["fstat"](int(entry))
                except OSError:
                    continue
                if os.path.samestat(seen, facts):
                    open_files.add(int(entry))
            self.real[name](source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            if open_files:
                self.hidden[self._name(target, dst_dir_fd)] = open_files

        return move


@pytest.fixture
def moved_files_hide(monkeypatch: pytest.MonkeyPatch) -> Iterator[MovedFilesHide]:
    monkeypatch.setattr(work_folder_notes, "_folder", None)
    with monkeypatch.context() as patch:
        yield MovedFilesHide(patch)


@pytest.fixture
def song(tmp_path: Path) -> Path:
    path = tmp_path / "Song.mp3"
    path.write_bytes(SONG)
    return path


def _files(folder: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def _in_a_hidden_folder(folder: Path) -> list[bytes]:
    return [path.read_bytes() for path in folder.glob(".beatneat-recovery-*/*")]


@pytest.mark.parametrize("known", [True, False], ids=["checked bytes", "seen before"])
def test_a_song_gets_its_new_name(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide, known: bool
) -> None:
    expected = capture_file_identity(song) if known else None
    exact_files.move(song, tmp_path / "New name.mp3", expected, approved=song.lstat())
    assert _files(tmp_path) == {"New name.mp3": SONG}
    assert not moved_files_hide.hidden and [path.name for path in tmp_path.iterdir()] == [
        "New name.mp3"
    ]


@pytest.mark.parametrize("where", ["new name", "old name", "same file"])
def test_a_save_while_a_song_gets_its_new_name_is_noticed(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide, where: str
) -> None:
    """Another program saves right after our last handle is closed, before we open it again."""

    target = tmp_path / "New name.mp3"

    def save(held: Path) -> None:
        moved_files_hide.when_found = None
        if where == "new name":
            other = tmp_path / "other"
            other.write_bytes(SAVED)
            other.replace(target)
        elif where == "old name":
            song.write_bytes(SAVED)
        else:
            facts = held.stat()
            held.write_bytes(SAVED[: len(SONG)])
            os.utime(held, ns=(facts.st_atime_ns, facts.st_mtime_ns))

    moved_files_hide.when_found = save
    with pytest.raises(OSError, match="Check") as told:
        exact_files.move(song, target, None, approved=song.lstat())

    if where == "new name":
        assert _files(tmp_path) == {"New name.mp3": SAVED, "Song.mp3": SONG}
    elif where == "old name":
        assert song.read_bytes() == SAVED and target.read_bytes() == SONG
        assert _in_a_hidden_folder(tmp_path) == [SONG] and ".beatneat-recovery-" in str(told.value)
    else:
        assert _files(tmp_path) == dict.fromkeys(("New name.mp3", "Song.mp3"), SAVED[: len(SONG)])


def test_a_checked_version_takes_the_place_of_a_song(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide
) -> None:
    stage = tmp_path / "stage.tmp"
    stage.write_bytes(SAVED)
    exact_files.replace(
        stage, song, current=capture_file_identity(song), incoming=capture_file_identity(stage)
    )
    assert _files(tmp_path) == {"Song.mp3": SAVED} and not moved_files_hide.hidden


@pytest.mark.parametrize("how", ["another file", "same file"])
def test_a_save_while_a_version_takes_its_place_is_noticed(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide, how: str
) -> None:
    stage = tmp_path / "stage.tmp"
    stage.write_bytes(SAVED)
    newest = SAVED[::-1]

    def save(place: Path) -> None:
        moved_files_hide.when_found = None
        facts = place.stat()
        if how == "another file":
            other = tmp_path / "other"
            other.write_bytes(newest)
            other.replace(place)
        else:
            place.write_bytes(newest)
        os.utime(place, ns=(facts.st_atime_ns, facts.st_mtime_ns))

    moved_files_hide.when_found = save
    with pytest.raises(exact_files.Changed, match="Another file appeared"):
        exact_files.replace(
            stage, song, current=capture_file_identity(song), incoming=capture_file_identity(stage)
        )
    assert _files(tmp_path) == {"Song.mp3": newest}


def test_a_song_goes_to_the_trash(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide
) -> None:
    trash = tmp_path / ".Trash-1000" / "files"
    trash.mkdir(parents=True)
    exact_files.recycle(
        song, lambda path: os.rename(path, trash / "Song.mp3"), approved=song.lstat()
    )
    assert _files(tmp_path) == {".Trash-1000/files/Song.mp3": SONG}


def test_a_song_that_went_elsewhere_is_not_in_the_trash(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide
) -> None:
    with pytest.raises(exact_files.Changed, match="did not confirm"):
        exact_files.recycle(
            song, lambda path: os.rename(path, tmp_path / "elsewhere"), approved=song.lstat()
        )


def test_the_other_steps_need_no_closed_file(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide
) -> None:
    """They look at no name of a file that was moved while it was open."""

    facts = song.lstat()
    assert not exact_files.move_by_number(
        song, tmp_path / "New name.mp3", (facts.st_size, facts.st_mtime_ns)
    )
    assert _files(tmp_path) == {"Song.mp3": SONG}  # nothing was moved

    with exact_files.hold(song) as held:
        exact_files.publish_link(held, tmp_path / "Published.mp3")
    assert _files(tmp_path) == {"Published.mp3": SONG}

    copy = tmp_path / "Copy.mp3"
    copy.write_bytes(SONG)
    same = capture_file_identity(copy)
    exact_files.retire_after_restore(tmp_path / "Published.mp3", same, copy, same)
    assert _files(tmp_path) == {"Published.mp3": SONG}


@pytest.mark.parametrize("step", ["rename", "remove"])
def test_a_song_that_another_program_reads_for_a_moment(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide, step: str
) -> None:
    reads = os.open(song, os.O_RDONLY)
    done = threading.Timer(0.3, os.close, [reads])
    done.start()
    try:
        if step == "rename":
            exact_files.move(
                song, tmp_path / "New name.mp3", capture_file_identity(song), approved=song.lstat()
            )
        else:
            exact_files.retire(song, capture_file_identity(song))
    finally:
        done.join()
    assert _files(tmp_path) == ({"New name.mp3": SONG} if step == "rename" else {})


def test_a_song_that_another_program_keeps_open_is_not_lost(
    tmp_path: Path, song: Path, moved_files_hide: MovedFilesHide, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recovery_retirement, "_READ_SECONDS", 0.1)
    reads = os.open(song, os.O_RDONLY)
    try:
        with pytest.raises(OSError, match="held for recovery at"):
            exact_files.retire(song, capture_file_identity(song))
    finally:
        os.close(reads)
    (kept,) = _files(tmp_path).items()
    assert kept[0].endswith("/Song.mp3") and kept[1] == SONG


def test_a_start_takes_back_the_new_name_of_an_apply_that_stopped(
    tmp_path: Path, moved_files_hide: MovedFilesHide
) -> None:
    """The start has read the song itself when it removes it. So it has to let go of it too."""
    song = tmp_path / "New name.mp3"
    song.write_bytes(SONG)
    file_recovery._retire_recovered_destination(
        song, capture_file_identity(song), operation_id="1" * 32
    )
    assert not list(tmp_path.iterdir()) and not moved_files_hide.hidden


def test_one_start_settles_a_conversion_that_stopped_without_its_song(
    tmp_path: Path, moved_files_hide: MovedFilesHide
) -> None:
    """It took two: the first start put the song back, and its second copy into a hidden folder."""

    from tests.unit.application import test_v0912_left_folders as left

    left.test_a_killed_conversion_leaves_no_hidden_folder(tmp_path, "original")
