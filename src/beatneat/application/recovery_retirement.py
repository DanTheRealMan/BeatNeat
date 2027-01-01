"""Retire only a recovery copy verified before and after moving it out of the library."""

from __future__ import annotations

import errno
import os
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from io import BufferedReader
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from beatneat.filesystem import no_replace

if TYPE_CHECKING:
    from beatneat.application.exact_files import Content, Opened

# The folder beside a copy in which it waits for its removal.
PRIVATE_FOLDER = ".beatneat-recovery-"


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
        return Opened(os.open(self.name, flags, dir_fd=self.directory))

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
def _private_folder(parent: int) -> Iterator[tuple[Path, int]]:
    folder = Path(f"{PRIVATE_FOLDER}{uuid4().hex}")
    os.mkdir(folder, mode=0o700, dir_fd=parent)
    created = os.stat(folder, dir_fd=parent, follow_symlinks=False)
    with _directory(folder, parent=parent) as directory:
        if not os.path.samestat(created, os.fstat(directory)):
            raise OSError(errno.EIO, "The recovery directory changed", folder)
        try:
            if not _private(directory):
                raise PermissionError(errno.EACCES, "Recovery needs a private folder", folder)
            yield folder, directory
        finally:
            # A failed return leaves the held file here. Never follow a replacement directory.
            with suppress(OSError):
                if _bound(directory, folder, parent=parent):
                    os.rmdir(folder, dir_fd=parent)


def _take(source: _Entry, held: _Entry, descriptor: Opened) -> Content | None:
    """The bytes from before a plain move: the drive may need the file closed and opened again."""
    from beatneat.application.exact_files import descriptor_content

    try:
        source.move_to(held)
        return None
    except OSError as error:
        if error.errno not in no_replace.NO_EXCLUSIVE_MOVE or not held.absent():
            raise
        proof = descriptor_content(descriptor)
        # Only this operation can write into its new private folder. Never use a replacing
        # rename in the other direction, where a writer can take the name.
        held.require_private()
        os.rename(source.name, held.name, src_dir_fd=source.directory, dst_dir_fd=held.directory)
        return proof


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
    from beatneat.application.exact_files import descriptor_content, same_id, version

    proof = _take(source, held, descriptor)
    removed = False
    moved = descriptor
    try:
        # The move changes ctime. From here even a same-length write invalidates the proof.
        try:
            linked = os.fstat(descriptor)
        except FileNotFoundError:
            # A Windows folder shared with a container finds a moved file when nobody has it open.
            if proof is None:
                raise
            close_source()
            if release is not None:
                release()
            moved = held.open_read()
            if (
                not same_id(descriptor.info, moved.info)
                or version(descriptor.info) != version(moved.info)
                or descriptor_content(moved) != proof
            ):
                return False
            linked = moved.info
        if not linked.st_nlink:
            return False
        if moved is descriptor and not same_id(descriptor.info, held.stat()):
            # Nothing says that the file in the private folder is the one opened before. Read
            # the file that will be removed.
            moved = held.open_read()
        before = os.fstat(moved)
        os.lseek(moved, 0, os.SEEK_SET)
        if (
            not _matches(held, moved, look=True)
            or not verifier(moved)
            or not source.absent()
            or not _bound(source.directory, path.parent)
            or not _bound(held.directory, folder, parent=source.directory)
            or not _private(held.directory)
            or not _unchanged(before, os.fstat(moved))
            or not _matches(held, moved, look=True)
        ):
            return False
        os.unlink(held.name, dir_fd=held.directory)
        removed = True
        return True
    finally:
        if moved is not descriptor:
            os.close(moved)
        if not removed:
            try:
                _put_back(held, source)
            except OSError as error:
                raise _return_error(path, source, held, folder, error) from error


def retire_posix_copy(
    path: Path, verifier: Callable[[Opened], bool], release: Callable[[], None] | None = None
) -> bool:
    """Keep the inode and both directories open. Never unlink a name in the shared folder.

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
            if (
                not _unchanged(metadata, os.fstat(descriptor))
                or not _matches(source, descriptor, look=True)
                or not verifier(descriptor)
                or not _unchanged(metadata, os.fstat(descriptor))
                or not _unchanged(metadata, source.stat())
                or not _matches(source, descriptor, look=True)
                or not _bound(parent, path.parent)
            ):
                return False
            with _private_folder(parent) as (folder, directory):
                held = _Entry(directory, source.name)
                return _retire(
                    descriptor, path, source, held, folder, verifier, original.close, release
                )
    except FileNotFoundError:
        return False
