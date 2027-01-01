"""Retire only a recovery copy verified before and after moving it out of the library."""

from __future__ import annotations

import errno
import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from io import BufferedReader
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from beatneat.domain.work_folders import work_folder_id
from beatneat.filesystem import no_replace, work_folder_notes
from beatneat.filesystem.work_folder_notes import WorkFolderNote

if TYPE_CHECKING:
    from beatneat.application.exact_files import Content, Opened

# The folder beside a copy in which it waits for its removal.
PRIVATE_FOLDER = ".beatneat-recovery-"
# How long a player or a scan may still read a song that such a drive hides until then.
_READ_SECONDS = 2.0


@dataclass(frozen=True, slots=True)
class _Entry:
    """A single name relative to a directory held open throughout retirement."""

    directory: int
    name: Path

    def stat(self) -> os.stat_result:
        return os.stat(self.name, dir_fd=self.directory, follow_symlinks=False)

    def absent(self) -> bool:
        try:
            self.stat()
        except FileNotFoundError:
            return True
        return False

    def open_read(self) -> Opened:
        from beatneat.application.exact_files import Opened

        flags = os.O_RDONLY | vars(os)["O_NOFOLLOW"] | vars(os)["O_NONBLOCK"]
        descriptor = os.open(self.name, flags, dir_fd=self.directory)
        try:
            return Opened(descriptor)
        except OSError:
            os.close(descriptor)
            raise

    def open_moved(self) -> Opened:
        """Some drives hide a moved file as long as any program has it open. Most only read it
        for a moment."""

        until = time.monotonic() + _READ_SECONDS
        while True:
            try:
                return self.open_read()
            except FileNotFoundError:
                if time.monotonic() >= until:
                    raise
            time.sleep(0.05)

    def move_to(self, other: _Entry) -> None:
        no_replace.move_posix(
            self.name,
            other.name,
            sys.platform,
            src_dir_fd=self.directory,
            dst_dir_fd=other.directory,
        )

    def require_private(self) -> None:
        if not _private(self.directory):
            raise PermissionError(errno.EACCES, "Recovery needs a private folder", self.name)


def _bound(directory: int, path: Path, *, parent: int | None = None) -> bool:
    try:
        entry = os.stat(path, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(os.fstat(directory), entry)


@contextmanager
def _directory(path: Path, *, parent: int | None = None) -> Iterator[int]:
    flags = os.O_RDONLY | vars(os)["O_DIRECTORY"] | vars(os)["O_NOFOLLOW"]
    descriptor = os.open(path, flags, dir_fd=parent)
    try:
        if not os.fstat(descriptor).st_ino or not _bound(descriptor, path, parent=parent):
            raise OSError(errno.EIO, "The recovery directory changed", path)
        yield descriptor
    finally:
        os.close(descriptor)


def _private(directory: int) -> bool:
    opened = os.fstat(directory)
    return not opened.st_mode & 0o077 and opened.st_uid == vars(os)["geteuid"]()


@contextmanager
def _private_folder(parent: int, path: Path, status: os.stat_result) -> Iterator[tuple[Path, int]]:
    """0.9.12: a note says where the folder will be and what for, before it is made. It goes when
    the folder is gone. So the next start finds what a stopped program left
    (``application/left_folders``)."""

    folder = Path(f"{PRIVATE_FOLDER}{uuid4().hex}")
    place = Path(os.path.abspath(path.parent)) / folder
    work_folder_notes.write(WorkFolderNote(place, path.name, status.st_size, status.st_mtime_ns))
    try:
        with _made(folder, parent) as directory:
            yield folder, directory
    finally:
        try:
            os.stat(folder, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            work_folder_notes.forget(place)
        except OSError:
            pass  # nobody can tell now: the next start looks


@contextmanager
def _made(folder: Path, parent: int) -> Iterator[int]:
    os.mkdir(folder, mode=0o700, dir_fd=parent)
    created = os.stat(folder, dir_fd=parent, follow_symlinks=False)
    with _directory(folder, parent=parent) as directory:
        if not os.path.samestat(created, os.fstat(directory)):
            raise OSError(errno.EIO, "The recovery directory changed", folder)
        try:
            if not _private(directory):
                raise PermissionError(errno.EACCES, "Recovery needs a private folder", folder)
            yield directory
        finally:
            # A failed return leaves the held file here. Never follow a replacement directory.
            with suppress(OSError):
                if _bound(directory, folder, parent=parent):
                    os.rmdir(folder, dir_fd=parent)


def _still_held(
    entry: _Entry, opened: Opened, before: os.stat_result, *, identified: bool = False
) -> bool:
    """Check the open file and the private name against the same post-move stamp."""
    from beatneat.application.exact_files import same_id

    current = os.fstat(opened)
    if not current.st_nlink or not _unchanged(before, current):
        return False
    named = entry.stat()
    return (
        stat.S_ISREG(named.st_mode)
        and named.st_nlink > 0
        and (not identified or same_id(opened.info, named))
        and _unchanged(before, named)
    )


def _bytes(opened: Opened) -> Content:
    """What the last check read of this open file. Only a check that did not read it all, such as
    one of the file number, leaves that to us: a long song on a share takes many seconds."""
    from beatneat.application.exact_files import descriptor_content

    return opened.seen or descriptor_content(opened)


def _take(
    source: _Entry, held: _Entry, descriptor: Opened, path: Path
) -> tuple[bool, Content | None]:
    """Whether the file was still the one opened and was moved, and the proof a plain move needs.

    A plain move can invalidate the open handle. Save its proof while we can.
    """
    try:
        source.move_to(held)
    except OSError as error:
        if error.errno not in no_replace.NO_EXCLUSIVE_MOVE:
            raise
    else:
        return True, None

    proof = _bytes(descriptor)
    if not _still_held(source, descriptor, descriptor.info) or not _bound(
        source.directory, path.parent
    ):
        return False, None
    # Only this operation can write into its new private folder. Never use a replacing
    # rename in the other direction, where a writer can take the name.
    held.require_private()
    if not held.absent():
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), held.name)
    os.rename(source.name, held.name, src_dir_fd=source.directory, dst_dir_fd=held.directory)
    return True, proof


def _matches(entry: _Entry, descriptor: Opened, *, look: bool = False) -> bool:
    """Verify the directory-relative name without following a redirected path.

    ``look``: equal size, time and change time are enough. Only for a name that is checked
    again before anything is removed, or that was just opened in our private folder.
    """
    from beatneat.application.exact_files import descriptor_content, same_id, version

    named, now = entry.stat(), os.fstat(descriptor)
    if not stat.S_ISREG(named.st_mode) or named.st_size != now.st_size:
        return False
    if same_id(descriptor.info, named) or (look and _unchanged(now, named)):
        return True
    position = os.lseek(descriptor, 0, os.SEEK_CUR)
    fresh = entry.open_read()
    try:
        if descriptor_content(fresh) != descriptor_content(descriptor):
            return False
        after = entry.stat()
        return stat.S_ISREG(after.st_mode) and version(named) == version(after)
    finally:
        os.close(fresh)
        os.lseek(descriptor, position, os.SEEK_SET)


def _unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_ctime_ns == after.st_ctime_ns
    )


def _copy_back(
    held: _Entry, source: _Entry, stream: BufferedReader, opened: Opened, before: os.stat_result
) -> None:
    from beatneat.application.database_maintenance import write_verified_copy_bytes
    from beatneat.application.exact_files import Opened

    # Both descriptors remain open until the copy and both names have been checked. A failed
    # copy never justifies unlinking by name in the shared folder. Keep and report both names.
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | vars(os)["O_NOFOLLOW"]
    descriptor = Opened(os.open(source.name, flags, 0o600, dir_fd=source.directory))
    with os.fdopen(descriptor, "w+b") as output:
        if not _matches(source, descriptor):
            raise OSError(errno.EIO, "The returned copy could not be identified", source.name)
        copied = write_verified_copy_bytes(stream, output, before, source.name)
        held.require_private()
        if (
            not _unchanged(before, held.stat())
            or not _unchanged(copied, source.stat())
            or not _matches(held, opened)
            or not _matches(source, descriptor)
        ):
            raise OSError(errno.EIO, "The returned copy changed", source.name)
        os.unlink(held.name, dir_fd=held.directory)


def _put_back(held: _Entry, source: _Entry) -> None:
    held.require_private()
    try:
        held.move_to(source)
        return
    except OSError as error:
        if error.errno not in no_replace.NO_EXCLUSIVE_MOVE or not stat.S_ISREG(held.stat().st_mode):
            raise

    opened = held.open_read()
    with os.fdopen(opened, "rb") as stream:
        before = opened.info
        if (
            not stat.S_ISREG(before.st_mode)
            or not _matches(held, opened)
            or not _unchanged(before, held.stat())
        ):
            raise OSError(errno.EIO, "The file held for recovery changed", held.name)
        try:
            os.link(
                held.name,
                source.name,
                src_dir_fd=held.directory,
                dst_dir_fd=source.directory,
                follow_symlinks=False,
            )
        except FileExistsError:
            raise
        except (OSError, NotImplementedError):
            _copy_back(held, source, stream, opened, before)
        else:
            held.require_private()
            if not _matches(held, opened) or not _matches(source, opened):
                raise OSError(errno.EIO, "The returned link changed", source.name)
            os.unlink(held.name, dir_fd=held.directory)


def _return_error(
    path: Path, source: _Entry, held: _Entry, folder: Path, error: OSError
) -> OSError:
    # A missing private entry after the move requires attention too. Never let the caller
    # mistake it for a source that was already absent when retirement began.
    code = errno.EIO if isinstance(error, FileNotFoundError) else error.errno or errno.EIO
    with suppress(OSError):
        if _bound(source.directory, path.parent) and _bound(
            held.directory, folder, parent=source.directory
        ):
            kept = path.parent / folder / held.name
            return OSError(
                code, f'Check "{path}" and the copy held for recovery at "{kept}".', kept
            )
    return OSError(
        code,
        f'A folder moved or changed during recovery. Look for "{held.name}" in the '
        f'recovery folder originally created as "{path.parent / folder}".',
    )


def _retire(
    descriptor: Opened,
    path: Path,
    source: _Entry,
    held: _Entry,
    folder: Path,
    verifier: Callable[[Opened], bool],
    close_source: Callable[[], None],
    release: Callable[[], None] | None,
) -> bool:
    from beatneat.application.exact_files import same_id, version

    taken, proof = _take(source, held, descriptor, path)
    if not taken:
        return False
    removed = False
    reopened = None
    try:
        before: os.stat_result | None
        try:
            os.fstat(descriptor)  # fails first on a folder shared with a container
            named = held.stat()
            # Some drives show the open file's new change time only after a look at the name.
            before = os.fstat(descriptor)
        except OSError:
            if proof is None:
                raise
            before = None
        if before is None:
            # On a Windows folder shared with a container even fstat and lookup by the new
            # name can fail until close. The OS may reuse the descriptor number immediately.
            close_source()
            try:
                reopened = held.open_read()
            except FileNotFoundError:
                if release is not None:
                    release()  # the caller has the same file open
                reopened = held.open_moved()
            before = reopened.info
            named = held.stat()
            # Only this operation writes into its private folder. So size and bytes decide here,
            # also on a drive without steady file numbers.
            if version(descriptor.info) != version(before):
                return False
        else:
            if not before.st_nlink or not _unchanged(before, named):
                return False
            if not same_id(descriptor.info, named):
                # Nothing says that the file in the private folder is the one opened before. The
                # last check gets the file that goes, and that has to have the same bytes.
                proof = proof or _bytes(descriptor)
                reopened = held.open_read()
                before = os.fstat(reopened)
                if not _unchanged(before, named):
                    return False
        moved = descriptor if reopened is None else reopened
        # The move changes ctime. From here even a same-length write invalidates the proof.
        moved.seen = None
        os.lseek(moved, 0, os.SEEK_SET)
        if (
            not _matches(held, moved, look=True)
            or not verifier(moved)
            or (proof is not None and _bytes(moved) != proof)
            or not source.absent()
            or not _bound(source.directory, path.parent)
            or not _bound(held.directory, folder, parent=source.directory)
            or not _private(held.directory)
            or not _still_held(held, moved, before, identified=same_id(moved.info, named))
        ):
            return False
        os.unlink(held.name, dir_fd=held.directory)
        removed = True
        return True
    finally:
        if reopened is not None:
            os.close(reopened)
        if not removed:
            try:
                _put_back(held, source)
            except OSError as error:
                raise _return_error(path, source, held, folder, error) from error


def _retire_held(
    path: Path, held: _Entry, descriptor: Opened, verifier: Callable[[Opened], bool]
) -> bool:
    """A stopped removal or conversion already has a private folder. Never nest another.

    The name alone grants no permission. Require the same private directory, the original
    open file and the caller's final check of the bytes and any surviving copy.
    Nothing is moved here, so one check is the first and the last.
    """
    from beatneat.application.exact_files import same_id

    if not _private(held.directory) or not _still_held(held, descriptor, descriptor.info):
        return False
    identified = same_id(descriptor.info, held.stat())
    if (
        not verifier(descriptor)
        or not _bound(held.directory, path.parent)
        or not _private(held.directory)
        or not _still_held(held, descriptor, descriptor.info, identified=identified)
    ):
        return False
    os.unlink(held.name, dir_fd=held.directory)
    return True


def retire_posix_copy(
    path: Path, verifier: Callable[[Opened], bool], release: Callable[[], None] | None = None
) -> bool:
    """Keep both directories open. Never unlink a name in the shared folder.

    ``release`` closes what the caller has open of this file. It is only called after a plain
    move, on a drive that finds a moved file again when nobody has it open."""
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode):
            return False
        with _directory(path.parent) as parent, ExitStack() as original:
            source = _Entry(parent, Path(path.name))
            descriptor = source.open_read()
            original.callback(os.close, descriptor)
            if not _unchanged(metadata, os.fstat(descriptor)) or not _matches(
                source, descriptor, look=True
            ):
                return False
            if work_folder_id(path.parent.name) is not None:
                return _retire_held(path, source, descriptor, verifier)
            if (
                not verifier(descriptor)
                or not _unchanged(metadata, os.fstat(descriptor))
                or not _unchanged(metadata, source.stat())
                or not _matches(source, descriptor, look=True)
                or not _bound(parent, path.parent)
            ):
                return False
            with _private_folder(parent, path, metadata) as (folder, directory):
                held = _Entry(directory, source.name)
                return _retire(
                    descriptor, path, source, held, folder, verifier, original.close, release
                )
    except FileNotFoundError:
        return False
