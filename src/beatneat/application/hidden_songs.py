"""Inspect Windows directory entries in bulk. Only a held, identified file may change."""

from __future__ import annotations

import ctypes
import hashlib
import os
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final, cast

from beatneat.application import exact_files, filesystem_safety, gui_yield
from beatneat.filesystem import file_identity
from beatneat.writing_authority import changes_files

WINDOWS: Final = os.name == "nt"
HIDDEN: Final = stat.FILE_ATTRIBUTE_HIDDEN
SYSTEM: Final = stat.FILE_ATTRIBUTE_SYSTEM
# A cloud drive has such a file only on its server. Opening or reading it would download it.
ONLINE: Final = stat.FILE_ATTRIBUTE_OFFLINE | 0x0004_0000 | 0x0040_0000
_NORMAL: Final = stat.FILE_ATTRIBUTE_NORMAL
# The marks that a program may write. The last two are a cloud drive's "keep on this device" and
# "free up space". Windows keeps the others, such as Compressed, by itself.
_SETTABLE: Final = 0x31A7 | 0x0008_0000 | 0x0010_0000
_CHANGED: Final = "This file changed. Check it again."
_UNSAFE: Final = "BeatNeat could not check the file and its Windows marks."
_REFUSED: Final = "Windows could not change the Hidden mark."


class NoOrdinaryFile(OSError):
    """A link, or a song with a second name: its marks belong to more than this one song."""


def folder_marks(folder: Path) -> int:
    return folder.lstat().st_file_attributes


def listed_marks(path: Path) -> int:
    """What its folder says of a file, also while the file is open. Asked about the file itself,
    Windows answers from what it remembers of a share: on a NAS that was the old Hidden mark for
    about ten seconds after every second change, while the folder was right each time."""
    from ctypes import wintypes

    api, found = file_identity._windows(), wintypes.WIN32_FIND_DATAW()
    search = api.find_first(str(path), 1, ctypes.byref(found), 0, None, 0)
    if search == file_identity._INVALID_HANDLE:
        raise file_identity._win_error(file_identity._last_error())
    api.find_close(search)
    return int(found.dwFileAttributes)


def listing(folder: Path, stop: Callable[[], bool]) -> dict[str, int]:
    """On Windows, DirEntry already holds the attributes from FindFirst/NextFile."""
    found = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            gui_yield.pause_for_gui()
            if stop():
                break
            found[entry.name] = entry.stat(follow_symlinks=False).st_file_attributes
    return found


class FolderScan:
    """One per pass. Keep directory answers even across selection and database batches."""

    def __init__(self, stop: Callable[[], bool]) -> None:
        self.stop = stop
        self._names: dict[Path, dict[str, int]] = {}
        self._folded: dict[Path, dict[str, int]] = {}
        self._hidden: dict[Path, bool] = {}

    def hidden_parent(self, folder: Path) -> bool:
        if folder == folder.parent:
            return False
        if folder not in self._hidden:
            self._hidden[folder] = (
                folder.name.startswith(".")
                or bool(folder_marks(folder) & HIDDEN)
                or self.hidden_parent(folder.parent)
            )
        return self._hidden[folder]

    def marks(self, path: Path) -> tuple[int, bool]:
        folder = path.parent
        if folder not in self._names:
            self._names[folder] = {}  # A failed listing is not retried for every song.
            self._names[folder] = listing(folder, self.stop)
        marks = self._names[folder].get(path.name)
        if marks is None:  # Somebody changed the letter case since the last scan.
            if folder not in self._folded:
                names = self._names[folder].items()
                self._folded[folder] = {os.path.normcase(name): found for name, found in names}
            marks = self._folded[folder].get(os.path.normcase(path.name))
        if marks is None:
            raise FileNotFoundError(_UNSAFE)
        return marks, path.name.startswith(".") or self.hidden_parent(folder)


def _info(fd: int) -> tuple[int, Any]:
    import msvcrt

    read, basic = filesystem_safety._file_basic_info_reader()
    handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])(fd)
    info = basic()
    if not read(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(_UNSAFE)
    return handle, info


@contextmanager
def held(path: Path, *, write: bool) -> Iterator[int]:
    if not WINDOWS:
        raise OSError(_UNSAFE)
    try:
        exact_files._regular(path)
    except exact_files.Changed as error:
        raise NoOrdinaryFile(_UNSAFE) from error
    fd = filesystem_safety.open_for_change(path, delete=False, share_delete=False, attributes=write)
    try:
        yield fd
    finally:
        os.close(fd)


def _permissions(handle: int) -> str:
    """Compare the owner, group and access rules without keeping any account identifiers."""
    from ctypes import wintypes

    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    read = win_dll("advapi32", use_last_error=True).GetKernelObjectSecurity
    read.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    read.restype = wintypes.BOOL
    owner_group_dacl = 1 | 2 | 4
    needed = wintypes.DWORD()
    read(handle, owner_group_dacl, None, 0, ctypes.byref(needed))
    if not 0 < needed.value <= 128 * 1024:
        raise OSError(_UNSAFE)
    descriptor = ctypes.create_string_buffer(needed.value)
    if not read(handle, owner_group_dacl, descriptor, len(descriptor), ctypes.byref(needed)):
        raise OSError(_UNSAFE)
    return hashlib.sha256(descriptor.raw[: needed.value]).hexdigest()


def facts(path: Path, fd: int) -> dict[str, Any]:
    """The number, size, times, access rules and marks of the open file, which must still be the one
    at its name, even on a share. Not a byte of the song is read."""
    opened = os.fstat(fd)
    handle, info = _info(fd)
    marks = info.file_attributes & ~(HIDDEN | SYSTEM) | listed_marks(path) & (HIDDEN | SYSTEM)
    if opened.st_nlink != 1 or marks & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise NoOrdinaryFile(_UNSAFE)
    if not stat.S_ISREG(opened.st_mode) or marks & SYSTEM:
        raise OSError(_UNSAFE)
    if not exact_files.same_id(opened, path.lstat()):
        raise OSError(_CHANGED)
    return {
        "device": opened.st_dev,
        "number": opened.st_ino,
        "mode": opened.st_mode,
        "permissions": _permissions(handle),
        "created": info.creation_time,
        "written": info.last_write_time,
        "changed": info.change_time,
        "marks": marks,
        "modified_time_ns": opened.st_mtime_ns,
        "size_bytes": opened.st_size,
    }


def identity(path: Path, fd: int) -> dict[str, Any]:
    """``facts`` and the digest of the bytes that belong to them."""
    before = facts(path, fd)
    size, digest = exact_files.descriptor_content(fd)
    if size != before["size_bytes"] or facts(path, fd) != before:
        raise OSError(_CHANGED)
    return {**before, "sha256": digest}


@changes_files
def change(path: Path, fd: int, expected: Mapping[str, Any], *, hide: bool) -> dict[str, Any]:
    """Set or clear the Hidden mark through the very handle that was checked, and nothing else:
    the handle has no right to write bytes or access rules. The song is not read again. Its change
    time, which moves with every change of a file, must still be the one that the check saw.
    Returns what the file shows afterwards."""
    from ctypes import wintypes

    now = facts(path, fd)
    marks = now["marks"]
    if any(now[name] != expected[name] for name in now) or bool(marks & HIDDEN) == hide:
        raise OSError(_CHANGED)
    if not hide and (
        path.name.startswith(".") or FolderScan(lambda: False).hidden_parent(path.parent)
    ):
        raise OSError(_CHANGED)
    # Every time stays 0, which leaves it as it is. The file system notes the change itself, so
    # backup programs see it. Old times written back would hide it from them.
    info = filesystem_safety._file_basic_info_reader()[1]()
    info.file_attributes = ((marks ^ HIDDEN) & _SETTABLE & ~_NORMAL) or _NORMAL
    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    write = win_dll("kernel32", use_last_error=True).SetFileInformationByHandle
    write.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    write.restype = wintypes.BOOL
    if not write(_info(fd)[0], 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(_REFUSED)
    after = facts(path, fd)
    if bool(after["marks"] & HIDDEN) != hide:  # some shares accept the change and ignore it
        raise OSError(_REFUSED)
    # A write of this program within a minute gives the song the mark that it has now.
    filesystem_safety._remember_given(os.fstat(fd), after["marks"] & (HIDDEN | SYSTEM))
    return {**expected, **after}
