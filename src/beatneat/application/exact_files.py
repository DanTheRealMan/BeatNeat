"""File changes bound to the object and bytes approved by the caller.

Transactions own authorization, intent, backup and recovery. A name (even with an
unchanged timestamp) is never sufficient permission to change its current occupant.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from beatneat.application import comparison_access
from beatneat.application import filesystem_safety as safety
from beatneat.application.mutation_plan import PathIdentity
from beatneat.domain.work_folders import work_folder_id
from beatneat.filesystem import no_replace
from beatneat.media_reads import read_slot
from beatneat.writing_authority import changes_files

type Content = tuple[int, str]
type Expected = PathIdentity | Content


# Two changes closer than this can carry the same time (a step is up to 16 ms on Windows).
CLOCK_STEP_NS = 50_000_000


class Changed(OSError):
    """The file is no longer the one that the transaction verified."""


class NoSafeMove(OSError):
    """The drive offers no move that refuses an occupied name. Nothing was moved."""


def content(expected: Expected) -> Content:
    if isinstance(expected, tuple):
        return expected
    return expected.size_bytes, expected.sha256_hex


def _regular(path: Path) -> None:
    from beatneat.application.metadata_mutation import (
        MetadataMutationError,
        _assert_no_reparse_components,
    )

    try:
        _assert_no_reparse_components(path)
    except MetadataMutationError as exc:
        raise Changed(f'Check "{path}". A link appeared in its path.') from exc


def same_id(one: os.stat_result, other: os.stat_result) -> bool:
    """Only a nonzero file number can be evidence that two observations agree."""
    return bool(one.st_ino and os.path.samestat(one, other))


class Opened(int):
    """A descriptor that remembers what the system said right after the open.

    A name may be compared only with that. Never ask again for the number of an open file: on a
    WSL drive, once anybody looks at the name, the open file reports the number of whatever file
    is there by now. It still reads the old bytes. So a later answer "proves" a file that is gone.
    """

    info: os.stat_result
    # What the last whole read of this file found (``descriptor_content``).
    seen: Content | None

    def __new__(cls, fd: int) -> Opened:
        if isinstance(fd, cls):
            return fd
        opened = super().__new__(cls, fd)
        opened.info = os.fstat(fd)
        opened.seen = None
        return opened

    def at(self, path: Path) -> bool:
        """The last look: whether the drive proves that this very file is at the name."""
        return same_id(self.info, path.lstat())


def stamp(info: os.stat_result) -> tuple[int, int, int]:
    """Shows any later change through the same open file."""
    # This stamp is compared on one open descriptor. Some shares return a
    # different file number even on successive reads of that same descriptor.
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def version(info: os.stat_result) -> tuple[int, int]:
    return info.st_size, info.st_mtime_ns


def marks(info: os.stat_result) -> tuple[int, int, int]:
    """Size, time, and the time that shows an exchange: creation on Windows, change elsewhere."""
    born = getattr(info, "st_birthtime_ns", 0) if os.name == "nt" else info.st_ctime_ns
    return info.st_size, info.st_mtime_ns, born


def looks_same(one: os.stat_result, other: os.stat_result) -> bool:
    """Two looks at one file, as far as the drive can tell without a read.

    Enough for an early answer or for our own hidden copy. Never the last look before a change
    to a person's file: without an ID its bytes have to be compared.
    """
    return _regular_pair(one, other) and (same_id(one, other) or marks(one) == marks(other))


def _regular_pair(one: os.stat_result, other: os.stat_result) -> bool:
    return stat.S_ISREG(one.st_mode) and stat.S_ISREG(other.st_mode)


def clock_step() -> int:
    """The start of the drive clock's present step. Take it before the first look at a file.

    A file's time before it cannot also belong to a change made after that look.
    """
    return time.time_ns() - CLOCK_STEP_NS


def named_content(path: Path) -> Content:
    """Read a fresh, regular file at this name when an ID cannot bind it.

    Never recurse into hold. A drive may give every read a fresh number.
    Share deletes so the original verified descriptor can remain open on Windows.
    """
    _regular(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise Changed(f'"{path}" is not a regular file.')
    fd = safety.open_for_change(path, delete=False, share_delete=True)
    try:
        opened, name = os.fstat(fd), _system_name(fd)
        if name is not None:
            # Another program may have put its file here before the system was asked. Windows even
            # gives that file the old creation time. The name has to open the same file again.
            again = safety.open_for_change(path, delete=False, share_delete=True)
            try:
                if _system_name(again) != name:
                    raise Changed(f'"{path}" changed while it was being read.')
            finally:
                os.close(again)
        result = descriptor_content(fd, opened=opened)
        _regular(path)
        after = path.lstat()
        # Another file of the same size and time still has its own third time, or the open file
        # has lost this name.
        if not (
            _regular_pair(after, opened)
            and not _another(before, after, path)
            and marks(before) == marks(after)
            and version(opened) == version(after)
            and _system_name(fd) == name
        ):
            raise Changed(f'"{path}" changed while it was being read.')
        return result
    finally:
        os.close(fd)


def still_there(path: Path, before: os.stat_result) -> bool:
    """Whether one more look at this name shows the file of an earlier look. Nothing is read.

    Size and time have to agree: some programs save into the same file. The lasting number decides
    where there is one: Windows can give a new file the old creation time. Elsewhere size and
    times have to do, so this is never enough to remove a last original.
    """
    now = path.lstat()
    return (
        version(before) == version(now)
        and looks_same(before, now)
        and not _another(before, now, path)
    )


def _another(before: os.stat_result, after: os.stat_result, path: Path) -> bool:
    """Two looks at one name: whether the drive, with steady numbers, shows another file now."""
    return not same_id(before, after) and same_id(after, path.lstat())


def matches_name(
    path: Path, observed: os.stat_result, data: Content, *, named: os.stat_result | None = None
) -> bool:
    """Fast on stable drives. Otherwise require the exact size and digest at the name.

    ``observed``: from the open of the file (``Opened``) or an earlier look at a name.
    """
    current = named if named is not None else path.lstat()
    return (
        stat.S_ISREG(current.st_mode)
        and current.st_size == data[0]
        and (same_id(observed, current) or named_content(path) == data)
    )


def readable_version(path: Path, opened: os.stat_result) -> bool:
    """Preflight only. The digest of this read still has to be bound to the name."""
    named = path.lstat()
    return _regular_pair(opened, named) and version(opened) == version(named)


def _system_name(fd: int) -> str | None:
    """Under which name the system knows this open file now, or None."""
    if sys.platform.startswith("linux"):
        # A file whose name went to another file reads as "(deleted)".
        with suppress(OSError):
            return os.readlink(f"/proc/self/fd/{fd}")
        return None
    if os.name != "nt":
        return None
    import ctypes
    import msvcrt
    from ctypes import wintypes

    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    ask = win_dll("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    ask.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    ask.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    get_handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
    # The name as it was opened, below the device. That also answers for a mapped drive.
    length = ask(get_handle(fd), buffer, len(buffer), 0x8 | 0x2)
    return buffer.value if 0 < length < len(buffer) else None


def _has_name(fd: int, path: Path) -> bool:
    known, wanted = _system_name(fd), os.path.abspath(path)
    if known is None:
        return False
    if os.name == "nt":
        # "\\Device\\Mup\\server\\share\\song.mp3" for "N:\\song.mp3".
        return os.path.normcase(known).endswith(os.path.normcase(os.path.splitdrive(wanted)[1]))
    return known == wanted


def still_named(path: Path, fd: Opened) -> bool:
    """Whether this name leads to the open file. Nothing is read.

    A lasting file number is the only proof. A drive without one gives an early answer at best:
    the same size and times at the name and in the open file, and the name under which the system
    knows the open file now. That saves reads on the way. The last look before a change never
    relies on it (``Opened.at``, ``Held.check``).
    False only means that the bytes at the name have to be compared.
    """
    named = path.lstat()
    if not _regular_pair(fd.info, named):
        return False
    if same_id(fd.info, named):
        return True
    if same_id(named, path.lstat()):
        # The drive gives this name a steady number, and it is not the one of the open file. No
        # equal size, time or name outweighs that. On a WSL drive all three can agree.
        return False
    return marks(os.fstat(fd)) == marks(named) and _has_name(fd, path)


def bound(path: Path, fd: Opened, *, data: Content | None = None) -> bool:
    """Bind the name to the open file. ``data``: what the caller has read from that file."""
    if still_named(path, fd):
        return True
    if not _regular_pair(fd.info, path.lstat()):
        return False
    if data is not None:
        return named_content(path) == data
    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        return descriptor_content(fd) == named_content(path)
    finally:
        os.lseek(fd, offset, os.SEEK_SET)


@read_slot()
def descriptor_content(fd: int, *, opened: os.stat_result | None = None) -> Content:
    """Hash the open object, including when POSIX retirement moved it to a private name."""
    before = os.fstat(fd) if opened is None else opened
    if not stat.S_ISREG(before.st_mode):
        raise Changed("The file could not be identified. Check the drive and try again.")
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(fd, "rb", closefd=False) as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if stamp(before) != stamp(os.fstat(fd)):
        raise Changed("The file changed while it was being read. Check the file and try again.")
    result = before.st_size, digest
    if isinstance(fd, Opened):
        fd.seen = result
    return result


@dataclass(slots=True)
class Held:
    """A file that stays open. ``info``: from right after its open (``Opened``)."""

    path: Path
    fd: int
    info: os.stat_result
    data: Content
    opened: Opened

    def close(self) -> None:
        if self.fd >= 0:
            fd, self.fd = self.fd, -1
            os.close(fd)

    def release_for_replace(self) -> None:
        """Windows needs the handle closed. The last look is at the name after that."""
        self.close()
        current = self.path.lstat()
        if version(current) != version(self.info) or not matches_name(
            self.path, self.info, self.data, named=current
        ):
            raise Changed(f'Another file appeared at "{self.path}". Check it before trying again.')

    def reaches(self, path: Path) -> bool:
        """Whether this name leads to the bytes that were read. Compare them only if in doubt."""
        named = path.lstat()
        if not stat.S_ISREG(named.st_mode) or named.st_size != self.data[0]:
            return False
        return (
            same_id(self.info, named)
            or (
                self.fd >= 0
                and version(os.fstat(self.fd)) == version(self.info)
                and still_named(path, self.opened)
            )
            or named_content(path) == self.data
        )

    def unchanged(self) -> bool:
        """The file is as it was read, and its name still leads to it."""
        # On Windows lstat and fstat can report different meanings of ctime.
        return stamp(self.info) == stamp(os.fstat(self.fd)) and self.reaches(self.path)

    def check(self, *, last_original: bool = False) -> None:
        """The last look before a change that can cost this file or the other copy.

        ``last_original``: the other copy can be the last one. Then only a lasting file number
        counts, never a second read: another save can arrive during that read.

        Without a lasting file number the bytes at the name are read once more. That we hold the
        file open proves nothing there, also on Windows: a program on the server, or in Linux
        behind a WSL drive, is never asked.
        """
        if stamp(self.info) != stamp(os.fstat(self.fd)) or not (
            self.provable() if last_original else matches_name(self.path, self.info, self.data)
        ):
            raise Changed(f'"{self.path}" changed. Check the file before trying again.')

    def provable(self) -> bool:
        """Whether the drive can prove that the name still has this very file.

        Only then may the last other copy of an original go. Elsewhere another program's save can
        arrive during the last read itself.
        """
        return self.opened.at(self.path)


@contextmanager
def hold(
    path: Path,
    expected: Expected | None = None,
    *,
    move: bool = False,
    share_delete: bool = False,
    attributes: bool = False,
) -> Iterator[Held]:
    """Keep the surviving copy intact while another copy is being retired."""
    _regular(path)
    try:
        fd = Opened(
            safety.open_for_change(
                path, delete=move, share_delete=share_delete, attributes=attributes
            )
        )
    except PermissionError as error:
        if error.filename is None:  # CreateFileW reports only a Windows error code.
            error.filename = str(path)
        raise
    held = None
    try:
        held = Held(path, fd, fd.info, descriptor_content(fd, opened=fd.info), fd)
        if (expected is not None and held.data != content(expected)) or not held.reaches(path):
            raise Changed(f'"{path}" changed. Check the file before trying again.')
        yield held
    finally:
        if held is None:
            os.close(fd)
        else:
            held.close()


@changes_files
def retire(
    path: Path,
    expected: Expected,
    *,
    approved: os.stat_result | None = None,
    modified: int | None = None,
    protect_streams: bool = False,
    readonly_picture: bool = False,
    keep: Held | None = None,
    last_original: bool = False,
    require_object: bool = False,
    release: Callable[[], None] | None = None,
) -> None:
    """Retire only the verified object, keeping the other copy where it belongs.

    ``last_original``: nothing but ``keep`` may have these bytes afterwards (``Held.check``).
    ``release`` closes what the caller has open of this file, where a drive needs that.
    """
    _regular(path)

    def verify(fd: int) -> bool:
        current = os.fstat(fd)
        # A share can change its file number. The digest below still has to
        # match the exact approved bytes, including on a drive with no number.
        if require_object and (
            approved is None or not same_id(current, approved) or current.st_nlink != 1
        ):
            return False
        if approved is not None and current.st_size != approved.st_size:
            return False
        if modified is not None and current.st_mtime_ns != modified:
            return False
        if descriptor_content(fd, opened=current) != content(expected):
            return False
        if protect_streams:
            from beatneat.application.sidecar_streams import require_safe_streams

            require_safe_streams(path, descriptor=fd)
        if keep is not None:
            # A file already in a private folder keeps its name even at the final check.
            if (
                os.name == "nt"
                or work_folder_id(path.parent.name) is not None
                or not _present(path)
            ):
                keep.check(last_original=last_original)
            elif not keep.unchanged():
                return False
        return True

    if not safety.remove_verified_file_by_handle(
        path, verify, readonly_picture=readonly_picture, release=release
    ):
        raise Changed(
            f'Another program changed, moved or replaced "{path}". BeatNeat removed nothing there.'
        )


def _rename_handle(fd: int, target: Path) -> None:
    """FileRenameInfo, with ReplaceIfExists false. The source is never looked up again."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    encoded = str(target.absolute()).encode("utf-16-le", "surrogatepass")

    class RenameInfo(ctypes.Structure):
        _fields_ = (
            ("replace", wintypes.BOOL),
            ("root", wintypes.HANDLE),
            ("length", wintypes.DWORD),
            ("name", ctypes.c_char * (len(encoded) + 2)),
        )

    info = RenameInfo()
    info.length = len(encoded)
    ctypes.memmove(ctypes.addressof(info) + RenameInfo.name.offset, encoded, len(encoded))
    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    rename = win_dll("kernel32", use_last_error=True).SetFileInformationByHandle
    rename.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    rename.restype = wintypes.BOOL
    get_handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
    if not rename(get_handle(fd), 3, ctypes.byref(info), ctypes.sizeof(info)):
        last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
        win_error = cast(Callable[[int], OSError], vars(ctypes)["WinError"])
        raise win_error(last_error())


def _move_by_link(held: Held, target: Path) -> None:
    """Give the open file a free name before retiring the old name by verified handle."""
    source = held.path
    _regular(source)
    _regular(target)
    if not held.unchanged():
        raise Changed(f'"{source}" changed. Check the file before trying again.')
    try:
        os.link(source, target, follow_symlinks=False)
    except (OSError, NotImplementedError) as error:
        if isinstance(error, OSError) and error.errno not in no_replace.NO_EXCLUSIVE_MOVE | {
            errno.EPERM
        }:
            raise
        raise NoSafeMove(
            f'This folder cannot move "{source}" without the risk of replacing another file. '
            "The original file is still in place."
        ) from None

    # A file in a hidden work folder is asked about once. That answer decides.
    first = work_folder_id(source.parent.name) is None

    def verified(fd: Opened) -> bool:
        nonlocal first
        early, first = first, False
        _regular(target)
        if (
            early
            and sys.platform != "win32"
            and _present(source)
            and held.reaches(source)
            and (held.opened.at(target) or marks(os.fstat(held.fd)) == marks(target.lstat()))
        ):
            # Linux and macOS ask twice. At the old name nothing is removed yet. The second
            # answer decides, when the old copy waits in the private retirement folder.
            fd.seen = held.data  # read already, through ``held``
            return True
        # Linking changed the ctime. Read the bytes again, also at the destination.
        return descriptor_content(fd) == held.data and matches_name(target, held.info, held.data)

    _regular(source)
    if not held.reaches(source) or not safety.remove_verified_file_by_handle(
        source, verified, release=held.close
    ):
        raise Changed(f'The file changed during the move. Check "{source}" and "{target}".')


@changes_files
def move(
    source: Path,
    target: Path,
    expected: Expected | None,
    *,
    approved: os.stat_result | None = None,
    picture_attributes: int = 0,
    require_object: bool = False,
) -> None:
    """Move verified bytes only to a free name. Never undo a race by overwriting a file.

    A song that had a prepared copy's name gets visible (``keep_visibility`` for one that a person
    hid). Any other file stays as its maker left it."""
    _regular(target)
    with hold(source, expected, move=True, attributes=bool(picture_attributes)) as held:
        # Exported lyrics belong to an exact file object, even when another file has
        # the same bytes and dates. Ordinary moves can also work on shares without IDs.
        if require_object and (
            approved is None
            or not same_id(held.info, approved)
            or held.info.st_nlink != 1
            or held.info.st_mtime_ns != approved.st_mtime_ns
        ):
            raise Changed(f'"{source}" was replaced. Check it before trying again.')
        if expected is None and approved is not None and not same_id(held.info, approved):
            raise Changed(f'"{source}" was replaced. Check it before trying again.')
        if os.name == "nt":
            try:
                _rename_handle(held.fd, target)
            except PermissionError as error:
                if error.filename is None:
                    error.filename = str(source)
                raise
            if picture_attributes:
                safety.set_folder_art_attributes(held.fd, picture_attributes)
            if not held.reaches(target):
                raise Changed(f'Check the file at "{target}". The move could not be verified.')
            if not picture_attributes:
                _show_song(held, target)
        else:
            try:
                no_replace.move_posix(source, target, sys.platform)
            except OSError as error:
                if error.errno not in no_replace.NO_EXCLUSIVE_MOVE:
                    raise
                _move_by_link(held, target)
                if not held.reaches(target):
                    raise Changed(
                        f'Check the file at "{target}". The move could not be verified.'
                    ) from None
            else:
                # Another program may have saved its own version at the destination
                # immediately after the rename. A mismatch cannot tell us which side
                # changed. Reversing this move could hide that save under a stage name.
                if not held.reaches(target):
                    raise Changed(
                        f'The file moved during the change. Check "{source}" and "{target}".'
                    )


def _show_song(held: Held, target: Path) -> None:
    """No look can spare this. Windows remembers what a share said about a file for some seconds,
    so a song that has just become hidden still looks visible here."""
    if held.path.name.startswith(".") and _is_song(target):
        safety.finish_file(target, held.info, 0)


def keep_visibility(target: Path, visibility: int) -> None:
    """Right after a file got its name: the Hidden and System bits of the file whose place it took
    (``safety.own_visibility``). ``move`` and ``publish_link`` have already shown a song."""
    if visibility or not _is_song(target):
        with suppress(OSError):
            safety.finish_file(target, target.lstat(), visibility)


def _is_song(path: Path) -> bool:
    from beatneat.audio.media import is_supported_media_path

    return is_supported_media_path(path)


@changes_files
def move_by_number(source: Path, target: Path, facts: tuple[int, int]) -> bool:
    """Move a file to a free name without reading it. False: this drive can't prove that, and
    nothing was moved.

    ``facts`` are the size and the modification time the caller has seen. A lasting file number
    proves that the open file had the old name and has the new one. Its bytes are not compared.
    """
    _regular(source)
    _regular(target)
    fd = safety.open_for_change(source, delete=True, share_delete=False)
    try:
        opened = os.fstat(fd)
        if (opened.st_size, opened.st_mtime_ns) != facts:
            raise Changed(f'"{source}" changed. Check the file before trying again.')
        if not same_id(opened, source.lstat()):
            return False
        if os.name == "nt":
            _rename_handle(fd, target)
        else:
            try:
                no_replace.move_posix(source, target, sys.platform)
            except OSError as error:
                if error.errno not in no_replace.NO_EXCLUSIVE_MOVE:
                    raise
                return False
        if not same_id(os.fstat(fd), target.lstat()):
            raise Changed(f'Check the file at "{target}". The move could not be verified.')
        return True
    finally:
        os.close(fd)


@changes_files
def publish_link(held: Held, target: Path) -> None:
    """Give a prepared copy its final name. Losing the extra link is only cleanup."""
    if not held.unchanged():
        raise Changed(f'"{held.path}" changed. Check the file before trying again.')
    os.link(held.path, target)
    if not held.reaches(target):
        raise Changed(f'Check "{target}". A different file appeared during publication.')
    _show_song(held, target)
    with suppress(OSError):
        # Where the system asks nobody, another file can be at the staged name by now.
        if not held.reaches(held.path):
            return
        if os.name == "nt":
            # The original staging link is still held with DELETE and without delete sharing.
            safety._mark_descriptor_for_deletion(held.fd)
        else:
            held.path.unlink()


@changes_files
def retire_after_restore(kept: Path, restored: Expected, removed: Path, expected: Expected) -> None:
    with hold(kept, restored) as survivor:
        retire(removed, expected, keep=survivor)


def _present(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _replace_checked(staged: Path, target: Path, old: Held, new: Held) -> None:
    """Replace in one filesystem call. Never move the existing file out of the way."""
    if os.name == "nt":
        for held in (new, old):
            if stamp(held.info) != stamp(os.fstat(held.fd)):
                raise Changed(f'"{held.path}" changed. Check the file before trying again.')
        # A Windows replace can fail even with delete sharing when the destination
        # is open. Keep writes excluded until the last look at each name.
        new.release_for_replace()
        old.release_for_replace()
    else:
        new.check()
        old.check()
    os.replace(staged, target)
    # There is no file-ID precondition on this call. We can detect a changed
    # stage or a second save here, but cannot recover an intervening overwrite.
    try:
        saved = matches_name(target, new.info, new.data)
    except FileNotFoundError:
        # A Windows folder shared with a container finds a moved file when nobody has it open.
        # From then on another program can save into the same file. So its bytes decide.
        new.close()
        old.close()
        saved = named_content(target) == new.data
    if not saved:
        raise Changed(
            f'Another file appeared at "{target}" during the save. Check it and the backup.'
        )
    # The song's own creation date and Hidden bit. Only now: see ``finish_file``.
    safety.finish_file(target, new.info, safety.own_visibility(target, old.info), replaced=old.info)


@changes_files
def replace(
    staged: Path,
    target: Path,
    *,
    current: Expected,
    incoming: Expected,
    held_current: Held | None = None,
    held_stage: Held | None = None,
    current_mtime: int | None = None,
) -> None:
    """Replace only this version. Supplied proofs stay open from the caller's final reads."""
    with comparison_access.replacing(target), ExitStack() as stack:
        old = held_current or stack.enter_context(hold(target))
        new = held_stage or stack.enter_context(hold(staged))
        if (
            old.path != target
            or new.path != staged
            or old.data != content(current)
            or new.data != content(incoming)
            or staged == target
            or same_id(old.info, new.info)
            or (current_mtime is not None and current_mtime != old.info.st_mtime_ns)
        ):
            raise Changed(f'Check "{target}" and "{staged}". One of the files changed.')
        _replace_checked(staged, target, old, new)


def _recycled(held: Held) -> bool:
    # The shell may remove a link or rename the file to the volume's recycle folder.
    try:
        if os.fstat(held.fd).st_nlink < held.info.st_nlink:
            return True
    except FileNotFoundError:
        # A Windows folder shared with a container answers like this for a file that was moved
        # while it is open. Its new place is still known below.
        if os.name == "nt":
            raise
    if os.name == "nt":
        from beatneat.file_locations import _opened_path

        final = _opened_path(held.fd, held.path)
        return any(part.casefold() in {"$recycle.bin", "recycler"} for part in final.parent.parts)
    elif sys.platform.startswith("linux"):
        final = Path(os.readlink(f"/proc/self/fd/{held.fd}"))
        return any(
            part.casefold() in {"$recycle.bin", ".trash", "trash"} or part.startswith(".Trash-")
            for part in final.parent.parts
        )
    else:
        # No portable way to get the path of an open file. Still check absence below.
        return True


@changes_files
def recycle(
    path: Path,
    send: Callable[[str], None],
    *,
    approved: os.stat_result,
    expected: Expected | None = None,
    start: Callable[[], None] | None = None,
) -> None:
    """The shell needs the original name for Restore. It cannot accept a file handle."""
    with hold(path, expected, share_delete=True) as held:
        if version(held.info) != version(approved):
            raise Changed(f'"{path}" changed. Check the file before trying again.')
        if start is not None:
            start()
        held.check()
        send(str(path))
        confirmed = _recycled(held)
    if not confirmed or _present(path):
        raise Changed(
            f'Windows did not confirm removal of "{path}". '
            "Check the folder and the Recycle Bin before trying again."
        )
