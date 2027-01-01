"""The Windows folder handed to a Linux container, using synthetic files on either host."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import zlib
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from beatneat.application import (
    database_maintenance,
    exact_files,
    filesystem_safety,
    volume_reachability,
)
from beatneat.application import recovery_retirement as retirement
from beatneat.filesystem import no_replace, work_folder_notes

SONG = b"one song"


class Share:
    """Emulate directory descriptors on Windows. Only the moved file goes missing."""

    def __init__(self, patch):
        self.directories = {}
        self.files = {}
        self.blocked = {}
        self.moves = []
        self.on_close = None
        self.on_move = None
        self.numbers = "steady"
        self.opened_at = {}
        self.answers_after_move = False
        self.slow_times = False
        self.late = {}
        self.links = True
        self.public = None
        self.locked = None
        system = SimpleNamespace(**vars(os))
        system.O_DIRECTORY = getattr(os, "O_DIRECTORY", 1 << 28)
        system.O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
        system.O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
        system.geteuid = getattr(os, "geteuid", lambda: 0)
        self.system = system
        for name in (
            "open",
            "close",
            "fstat",
            "stat",
            "rename",
            "link",
            "mkdir",
            "rmdir",
            "unlink",
        ):
            setattr(system, name, getattr(self, name))
        patch.setattr(retirement, "os", system)
        reader = SimpleNamespace(**vars(os))
        reader.fstat = self.fstat
        patch.setattr(exact_files, "os", reader)
        patch.setattr(database_maintenance, "os", reader)
        patch.setattr(no_replace, "move_posix", self.exclusive)

    def exclusive(self, *args, **kwargs):
        raise OSError(errno.EINVAL, "No exclusive move")

    def path(self, name, dir_fd):
        return Path(name) if dir_fd is None else self.directories[dir_fd] / name

    def open(self, name, flags, mode=0o777, *, dir_fd=None):
        path = self.path(name, dir_fd)
        if flags & self.system.O_DIRECTORY:
            fd = -1 - len(self.directories)
            self.directories[fd] = path
            return fd
        if path in self.blocked.values():
            raise FileNotFoundError(errno.ENOENT, "Still open", path)
        if flags & os.O_CREAT:
            fd = os.open(path, flags, mode)
        else:
            fd = filesystem_safety.open_for_change(path, delete=False, share_delete=True)
        self.files[fd] = self.opened_at[fd] = path
        return fd

    def close(self, fd):
        if self.directories.pop(fd, None) is not None:
            return
        self.files.pop(fd, None)
        os.close(fd)
        moved = self.blocked.pop(fd, None)
        if moved and self.on_close:
            self.on_close(moved)

    def stat(self, name, *, dir_fd=None, follow_symlinks=False):
        path = self.path(name, dir_fd)
        if path in self.blocked.values():
            raise FileNotFoundError(errno.ENOENT, "Still open", path)
        self.late.clear()
        info = path.lstat()
        if self.numbers == "steady" or not stat.S_ISREG(info.st_mode):
            return info
        fields = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
        fields["st_ino"] = self.number(path)
        return SimpleNamespace(**fields)

    def number(self, path):
        if self.numbers == "none":
            return 0
        if self.numbers == "changing":  # another one for each question
            self.asked = getattr(self, "asked", 0) + 1
            return self.asked
        return zlib.crc32(str(path).encode()) + 1  # it comes from the place

    def fstat(self, fd):
        if fd in self.blocked:
            raise FileNotFoundError(errno.ENOENT, "Moved while open")
        if fd in self.directories:
            info = self.directories[fd].stat()
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | (0o755 if self.directories[fd] == self.public else 0o700),
                st_ino=info.st_ino,
                st_dev=info.st_dev,
                st_uid=self.system.geteuid(),
            )
        info = os.fstat(fd)
        steady = self.numbers == "steady" or fd not in self.files
        if not steady or fd in self.late or (os.name == "nt" and fd in self.files):
            fields = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
            if not steady:
                fields["st_ino"] = self.number(self.opened_at[fd])
            if os.name == "nt" and fd in self.files:
                # Windows lstat uses creation time, fstat uses change time. POSIX agrees.
                fields["st_ctime_ns"] = self.files[fd].lstat().st_ctime_ns
            if fd in self.late:
                fields["st_ctime_ns"] = self.late[fd]
            return SimpleNamespace(**fields)
        return info

    def rename(self, name, target, *, src_dir_fd, dst_dir_fd):
        source, held = self.path(name, src_dir_fd), self.path(target, dst_dir_fd)
        assert not held.exists()
        if self.on_move:
            self.on_move(source)
        source.rename(held)
        self.moves.append(held)
        for fd, path in self.files.items():
            if path == source:
                if self.answers_after_move:
                    self.files[fd] = held
                    if self.slow_times:
                        self.late[fd] = held.lstat().st_ctime_ns - 1
                else:
                    self.blocked[fd] = held

    def link(self, name, target, *, src_dir_fd, dst_dir_fd, follow_symlinks):
        if not self.links:
            raise OSError(errno.EPERM, "No links")
        os.link(self.path(name, src_dir_fd), self.path(target, dst_dir_fd))

    def mkdir(self, name, mode, *, dir_fd):
        self.path(name, dir_fd).mkdir(mode=mode)

    def rmdir(self, name, *, dir_fd):
        self.path(name, dir_fd).rmdir()

    def unlink(self, name, *, dir_fd):
        path = self.path(name, dir_fd)
        if path == self.locked:
            raise PermissionError(errno.EACCES, "File in use", path)
        path.unlink()


@pytest.fixture
def share(monkeypatch):
    monkeypatch.setattr(work_folder_notes, "_folder", None)
    return Share(monkeypatch)


def _song(fd):
    return os.read(fd, 100) == SONG


def _on_9p(path):
    """Whether ``path`` lies on a real Windows folder that a Linux container sees."""
    table = volume_reachability._linux_mount_table()
    return table is not None and table.mount_for(PurePosixPath(path)).filesystem == b"9p"


def test_reopens_the_file_after_a_plain_move(tmp_path, share):
    path = tmp_path / "song"
    path.write_bytes(SONG)
    checks = []

    def verify(fd):
        checks.append(share.files[fd])
        return _song(fd)

    assert retirement.retire_posix_copy(path, verify)
    assert checks == [path, *share.moves] and len(checks) == 2
    assert not share.blocked and not share.directories and not list(tmp_path.iterdir())


def test_a_drive_that_shows_the_new_time_late(tmp_path, share):
    """After a move the open file still has the old time there until somebody looks at the name."""
    if _on_9p(tmp_path):
        pytest.skip("Imitates a drive that finds a moved open file. The 9p folder below doesn't.")
    path = tmp_path / "song"
    path.write_bytes(SONG)
    share.answers_after_move = share.slow_times = True
    assert retirement.retire_posix_copy(path, _song)
    assert len(share.moves) == 1 and not list(tmp_path.iterdir())


def test_a_save_right_before_the_move_is_a_changed_file(tmp_path, share, monkeypatch):
    """Not a drive that went away: the person reads what happened, and nothing waits for it."""
    path = tmp_path / "song"
    path.write_bytes(SONG)
    os.utime(path, ns=(10**18, 10**18))  # so another save has another time

    def saved_meanwhile(*_args, **_kwargs):
        path.rename(tmp_path / "earlier")
        path.write_bytes(b"new save")
        raise OSError(errno.EINVAL, "No exclusive move")

    monkeypatch.setattr(no_replace, "move_posix", saved_meanwhile)
    assert not retirement.retire_posix_copy(path, _song)
    assert not share.moves and path.read_bytes() == b"new save"
    assert not any(tmp_path.glob(".beatneat-recovery-*"))


@pytest.mark.parametrize("change", ["same bytes", "same file", "occupied", "no links"])
def test_a_disputed_move_never_costs_a_save(tmp_path, share, change):
    path = tmp_path / "song"
    path.write_bytes(SONG)
    os.utime(path, ns=(10**18, 10**18))  # so another save has another time
    saved = tmp_path / "saved"

    def intervene(held):
        if change == "same bytes":
            held.rename(saved)
            held.write_bytes(SONG)
        elif change == "occupied":
            path.write_bytes(b"new save")
        else:
            old = held.stat()
            held.write_bytes(b"new save")
            os.utime(held, ns=(old.st_atime_ns, old.st_mtime_ns))

    share.on_close = intervene
    share.links = change != "no links"
    if change == "occupied":
        with pytest.raises(OSError) as error:
            retirement.retire_posix_copy(path, _song)
        (held,) = share.moves
        assert str(held) in str(error.value) and held.read_bytes() == SONG
    else:
        # Even a caller checking only the file number or size must not lose the new bytes.
        assert not retirement.retire_posix_copy(path, lambda fd: os.fstat(fd).st_size == len(SONG))
        assert not any(tmp_path.glob(".beatneat-recovery-*"))
    if change == "same bytes":
        assert path.read_bytes() == saved.read_bytes() == SONG
        assert not os.path.samestat(path.stat(), saved.stat())
    else:
        assert path.read_bytes() == b"new save"


@pytest.mark.parametrize("numbers", ["none", "changing", "place"])
@pytest.mark.parametrize("answers", [False, True], ids=["hides moved files", "open file answers"])
def test_a_drive_without_steady_numbers_removes_by_the_bytes(tmp_path, share, numbers, answers):
    path = tmp_path / "song"
    path.write_bytes(SONG)
    share.numbers, share.answers_after_move = numbers, answers
    assert retirement.retire_posix_copy(path, _song)
    assert len(share.moves) == 1 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("numbers", ["none", "changing", "place"])
def test_other_bytes_go_back_without_steady_numbers(tmp_path, share, numbers):
    """Also when size and time are the same and the caller asks for nothing more."""
    path = tmp_path / "song"
    path.write_bytes(SONG)
    share.numbers = numbers

    def save(held):
        share.on_close, old = None, held.stat()
        held.write_bytes(b"new save")
        os.utime(held, ns=(old.st_atime_ns, old.st_mtime_ns))

    share.on_close = save
    assert not retirement.retire_posix_copy(path, lambda fd: os.fstat(fd).st_size == len(SONG))
    assert len(share.moves) == 1 and list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"new save"


@pytest.mark.parametrize("check", ["bytes", "size"])
@pytest.mark.parametrize("exclusive", [False, True], ids=["plain move", "exclusive move"])
@pytest.mark.parametrize("numbers", ["steady", "none", "changing", "place"])
def test_a_save_after_the_last_look_goes_back(
    tmp_path, share, monkeypatch, numbers, exclusive, check
):
    """Another program swaps the file right before the move, with the same size and times. The
    open file still answers, with the old bytes. Only the file that was moved shows the save."""
    path, earlier = tmp_path / "song", tmp_path / "earlier"
    path.write_bytes(SONG)
    share.numbers, share.answers_after_move = numbers, True

    def save(source):
        share.on_move, old = None, source.stat()
        source.rename(earlier)
        source.write_bytes(b"new save")
        os.utime(source, ns=(old.st_atime_ns, old.st_mtime_ns))

    share.on_move = save
    if exclusive:
        monkeypatch.setattr(
            no_replace, "move_posix", lambda one, two, _system, **at: share.rename(one, two, **at)
        )
    monkeypatch.setattr(retirement, "_unchanged", lambda _before, _after: True)

    def verify(fd):
        if check == "size":
            return os.fstat(fd).st_size == len(SONG)
        return exact_files.descriptor_content(fd) == (len(SONG), hashlib.sha256(SONG).hexdigest())

    assert not retirement.retire_posix_copy(path, verify)
    assert path.read_bytes() == b"new save" and earlier.read_bytes() == SONG
    assert sorted(tmp_path.iterdir()) == [earlier, path]


@pytest.mark.skipif(os.name == "nt", reason="Windows lets nobody write into the open file.")
@pytest.mark.parametrize("numbers", ["steady", "none", "changing", "place"])
def test_an_earlier_reading_never_counts_after_the_move(tmp_path, share, monkeypatch, numbers):
    """Another program writes into the same file right before the move, and no time shows it."""
    path = tmp_path / "song"
    path.write_bytes(SONG)
    share.numbers, share.answers_after_move = numbers, True
    share.on_move = lambda source: source.write_bytes(b"new save")
    monkeypatch.setattr(retirement, "_unchanged", lambda _before, _after: True)
    assert not retirement.retire_posix_copy(path, lambda fd: os.fstat(fd).st_size == len(SONG))
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == b"new save"


@pytest.mark.parametrize("numbers", ["steady", "none"])
def test_a_file_that_can_not_be_read_again_is_kept(tmp_path, share, monkeypatch, numbers):
    """It goes back to its place. That needs its number or its bytes: else both places are named."""
    path = tmp_path / "song"
    path.write_bytes(SONG)
    share.numbers = numbers
    real = exact_files.descriptor_content

    def read(fd, **options):
        if share.moves and share.files.get(fd) == share.moves[0]:
            raise OSError(errno.EIO, "Input/output error")
        return real(fd, **options)

    monkeypatch.setattr(exact_files, "descriptor_content", read)
    with pytest.raises(OSError) as error:
        retirement.retire_posix_copy(path, _song)
    (held,) = share.moves
    assert error.value.errno == errno.EIO
    if numbers == "steady":
        assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == SONG
    else:
        assert str(path) in str(error.value) and str(held) in str(error.value)
        assert held.read_bytes() == SONG


@pytest.mark.parametrize("folder_name", [".beatneat-recovery-", ".convert-"])
@pytest.mark.parametrize("change", ["none", "private", "same bytes", "unidentified"])
def test_reuse_needs_a_private_folder_and_a_proven_file(tmp_path, share, folder_name, change):
    """Nothing is moved there, so the file is read once, right before it goes."""
    folder = tmp_path / (folder_name + "b" * 32)
    folder.mkdir(mode=0o700)
    path = folder / "song"
    path.write_bytes(SONG)
    saved = tmp_path / "saved"
    share.numbers = "none" if change == "unidentified" else "steady"
    reads = []

    def verify(fd):
        reads.append(fd)
        if len(reads) == 1:
            if change == "private":
                share.public = folder
            elif change == "same bytes":
                path.rename(saved)
                path.write_bytes(SONG)
        return _song(fd)

    removed = change in {"none", "unidentified"}
    assert retirement.retire_posix_copy(path, verify) is removed
    assert not share.moves
    if removed:
        assert not list(folder.iterdir()) and len(reads) == 1
    else:
        assert path.read_bytes() == SONG and list(folder.iterdir()) == [path]
        if change == "same bytes":
            assert saved.read_bytes() == SONG


@pytest.mark.parametrize("already_back", [False, True])
@pytest.mark.parametrize("folder_state", ["private", "public", "file in use"])
def test_two_starts_leave_the_same_files_folders_and_notes(
    tmp_path, share, monkeypatch, already_back, folder_state
):
    from tests.unit.application.test_v0912_left_folders import Library, _held, _kept, _start

    from beatneat.application.activity_feed import read_activity

    library = Library(tmp_path, monkeypatch, "Track.wav")
    folder, place = _held(library)
    held = folder / place.name
    song = held.read_bytes()
    if already_back:
        place.write_bytes(song)
    if folder_state == "public":
        share.public = folder
    if folder_state == "file in use":
        share.locked = held
    exact_files.os.name = "posix"

    def remove(path, verifier, *, readonly_picture=False, release=None):
        return retirement.retire_posix_copy(path, verifier, release)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", remove)
    if os.name == "nt":
        # POSIX allows a link to an open file to be removed.
        original = filesystem_safety.open_for_change

        def opened(path, *, delete, share_delete, attributes=False):
            return original(path, delete=False, share_delete=True)

        monkeypatch.setattr(filesystem_safety, "open_for_change", opened)

    def snapshot():
        tree = {p: p.read_bytes() if p.is_file() else None for p in library.drive.rglob("*")}
        activity = [(row.title, row.tracks) for row in read_activity(library.factory).entries]
        return tree, _kept(), activity

    first = _start(library)
    state = snapshot()
    second = _start(library)
    assert snapshot() == state
    assert not share.moves
    assert second.held_files_returned == 0 and not second.hidden_folders_left
    assert place.read_bytes() == song
    if folder_state == "private":
        assert first.held_files_returned == 1 and not first.hidden_folders_left
        assert not folder.exists() and not _kept()
    else:
        assert first.hidden_folders_left == (str(folder),)
        assert held.read_bytes() == song and list(folder.iterdir()) == [held]
        (note,) = _kept()
        assert note.place == folder and note.told
        assert sum(str(held) in track.detail for _, tracks in state[2] for track in tracks) == 1
