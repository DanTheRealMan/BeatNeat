"""Folder listings and stats with each entry's change stamp (0.8.61).

The playlist index (``application/playlist_index.py``) tells whether a folder or a playlist
changed since it was indexed from its **stamp**: its file ID, size, write time and change time.
Adding, removing or renaming an entry changes a folder's write and change times, and a copy tool
that puts the write time back still changes the change time. Python's ``os.stat`` and
``os.scandir`` give no change time on Windows (``st_ctime`` is the creation time there).

* :func:`stat_entry` asks for one entry's stamp by name. On Windows it uses
  ``GetFileInformationByName`` (one request, also over a network share), else a read-only handle
  (``GetFileInformationByHandle`` and ``GetFileInformationByHandleEx``); elsewhere ``os.lstat``
  (``st_ctime_ns`` is the change time there).
* :func:`list_folder` lists a folder with each entry's stamp. On Windows it reads the listing
  with ``GetFileInformationByHandleEx`` (``FileIdBothDirectoryInfo``), the directory query
  ``os.scandir`` sends, with change times and file IDs; elsewhere ``os.scandir`` and ``lstat``.

**A parent's listing is not a subfolder's stamp.** On NTFS a folder's entry in its parent's
listing keeps the times it had when the folder was last opened: after a file was added to a
folder, its parent's listing still showed the old write and change times a minute later
(measured on Windows 11, 2026-11-27). The index therefore asks each folder for its own stamp
(:func:`stat_entry`) and uses a listing's stamps only as an older bound.

Nothing is opened for writing: handles ask only to read attributes or list, share everything and
never follow a link (``FILE_FLAG_OPEN_REPARSE_POINT``).
"""

from __future__ import annotations

import ctypes
import os
import stat
import struct
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final, cast

_FILETIME_UNIX_OFFSET: Final = 116_444_736_000_000_000
_REPARSE_POINT: Final = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_DIRECTORY: Final = getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10)
_BUFFER_BYTES: Final = 64 * 1024
# FILE_ID_BOTH_DIR_INFO: NextEntryOffset, FileIndex, CreationTime, LastAccessTime, LastWriteTime,
# ChangeTime, EndOfFile, AllocationSize, FileAttributes, FileNameLength (offsets 0 to 63).
_HEADER: Final = struct.Struct("<IIqqqqqqII")
_FILE_ID_OFFSET: Final = 96
_FILE_NAME_OFFSET: Final = 104
_FILE_ID_BOTH_DIRECTORY_INFO: Final = 10
_FILE_BASIC_INFO: Final = 0
# FILE_STAT_INFORMATION: FileId, CreationTime, LastAccessTime, LastWriteTime, ChangeTime,
# AllocationSize, EndOfFile, FileAttributes, ReparseTag, NumberOfLinks, EffectiveAccess.
_STAT: Final = struct.Struct("<qqqqqqqIIII")
_FILE_STAT_BY_NAME: Final = 0
# BY_HANDLE_FILE_INFORMATION: attributes, three FILETIMEs, volume serial, size high and low,
# number of links, file index high and low.
_BY_HANDLE: Final = struct.Struct("<I8s8s8sIIIIII")
_ERROR_NO_MORE_FILES: Final = 18
# GetFileInformationByName answers these when the file system or the system cannot: the handle
# query answers instead.
_BY_NAME_UNSUPPORTED: Final = frozenset({1, 50, 87, 120, 124})

type Stamp = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class ListedEntry:
    """What a listing or a stat says of one entry (times in nanoseconds since 1970)."""

    name: str
    is_dir: bool
    is_file: bool
    is_link: bool
    size: int
    modified_ns: int
    changed_ns: int
    file_id: int

    @property
    def stamp(self) -> Stamp:
        """The entry's identity and change stamp: file ID, size, write time and change time (a
        folder's size is left out: a share may report one for a folder and not in a listing)."""

        return self.file_id, 0 if self.is_dir else self.size, self.modified_ns, self.changed_ns


def list_folder(path: str) -> list[ListedEntry]:
    """Every entry of ``path`` except ``.`` and ``..``, with its stamp (raises ``OSError``)."""

    functions = _windows_functions()
    if functions is None:
        return _scandir_listing(path)
    return _native_listing(path, functions)


def stat_entry(path: str) -> ListedEntry:
    """``path``'s own stamp, never following a link (raises ``OSError``)."""

    functions = _windows_functions()
    if functions is None:
        info = os.lstat(path)
        return _from_stat(os.path.basename(path), info)
    by_name = _by_name_function()
    if by_name is not None:
        buffer = ctypes.create_string_buffer(_STAT.size)
        if by_name(path, _FILE_STAT_BY_NAME, buffer, _STAT.size):
            fields = _STAT.unpack_from(buffer.raw)
            file_id, _created, _accessed, written, changed, _allocated, size, attributes = fields[
                :8
            ]
            return _entry(os.path.basename(path), attributes, size, written, changed, file_id)
        error = _get_last_error()
        if error not in _BY_NAME_UNSUPPORTED:
            raise _last_error(path, error)
    return _handle_stat(path, functions)


def _from_stat(name: str, info: os.stat_result) -> ListedEntry:
    link = stat.S_ISLNK(info.st_mode)
    if os.name == "nt":
        link = link or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)
    return ListedEntry(
        name=name,
        is_dir=stat.S_ISDIR(info.st_mode),
        is_file=stat.S_ISREG(info.st_mode),
        is_link=link,
        size=info.st_size,
        modified_ns=info.st_mtime_ns,
        changed_ns=info.st_ctime_ns,
        file_id=info.st_ino,
    )


def _entry(
    name: str, attributes: int, size: int, written: int, changed: int, file_id: int
) -> ListedEntry:
    return ListedEntry(
        name=name,
        is_dir=bool(attributes & _DIRECTORY),
        is_file=not attributes & _DIRECTORY,
        is_link=bool(attributes & _REPARSE_POINT),
        size=size,
        modified_ns=_unix_ns(written),
        changed_ns=_unix_ns(changed),
        file_id=file_id & 0xFFFF_FFFF_FFFF_FFFF,
    )


def _scandir_listing(path: str) -> list[ListedEntry]:
    listed: list[ListedEntry] = []
    with os.scandir(path) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            listed.append(_from_stat(entry.name, info))
    return listed


def _open_handle(path: str, access: int, functions: tuple[Any, ...]) -> Any:
    create_file = functions[0]
    share_all = 0x0001 | 0x0002 | 0x0004
    open_existing = 3
    backup_semantics = 0x02000000  # needed to open a directory
    open_reparse_point = 0x00200000
    handle = create_file(
        path, access, share_all, None, open_existing, backup_semantics | open_reparse_point, None
    )
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise _last_error(path)
    return handle


def _native_listing(path: str, functions: tuple[Any, ...]) -> list[ListedEntry]:
    _create_file, read_info, close_handle, _by_handle = functions
    list_directory = 0x0001  # FILE_LIST_DIRECTORY
    synchronize = 0x00100000
    handle = _open_handle(path, list_directory | synchronize, functions)
    listed: list[ListedEntry] = []
    try:
        buffer = ctypes.create_string_buffer(_BUFFER_BYTES)
        while True:
            if not read_info(handle, _FILE_ID_BOTH_DIRECTORY_INFO, buffer, _BUFFER_BYTES):
                error = _get_last_error()
                if error == _ERROR_NO_MORE_FILES:
                    break
                raise _last_error(path, error)
            listed.extend(_parse(buffer.raw))
    finally:
        close_handle(handle)
    return listed


def _handle_stat(path: str, functions: tuple[Any, ...]) -> ListedEntry:
    _create_file, read_info, close_handle, by_handle = functions
    read_attributes = 0x0080  # FILE_READ_ATTRIBUTES
    handle = _open_handle(path, read_attributes, functions)
    try:
        basic = ctypes.create_string_buffer(40)
        if not read_info(handle, _FILE_BASIC_INFO, basic, 40):
            raise _last_error(path)
        _created, _accessed, written, changed, attributes = struct.unpack_from("<qqqqI", basic.raw)
        information = ctypes.create_string_buffer(_BY_HANDLE.size)
        if not by_handle(handle, information):
            raise _last_error(path)
        fields = _BY_HANDLE.unpack_from(information.raw)
        size = (fields[5] << 32) | fields[6]
        file_id = (fields[8] << 32) | fields[9]
    finally:
        close_handle(handle)
    return _entry(os.path.basename(path), attributes, size, written, changed, file_id)


def _parse(data: bytes) -> list[ListedEntry]:
    entries: list[ListedEntry] = []
    offset = 0
    while True:
        (
            next_offset,
            _index,
            _created,
            _accessed,
            written,
            changed,
            size,
            _allocated,
            attributes,
            name_bytes,
        ) = _HEADER.unpack_from(data, offset)
        (file_id,) = struct.unpack_from("<q", data, offset + _FILE_ID_OFFSET)
        start = offset + _FILE_NAME_OFFSET
        name = data[start : start + name_bytes].decode("utf-16-le", errors="surrogatepass")
        if name not in {".", ".."}:
            entries.append(_entry(name, attributes, size, written, changed, file_id))
        if next_offset == 0:
            return entries
        offset += next_offset


def _unix_ns(filetime: int) -> int:
    return (filetime - _FILETIME_UNIX_OFFSET) * 100 if filetime > 0 else 0


def _get_last_error() -> int:
    return cast(Callable[[], int], vars(ctypes)["get_last_error"])()


def _last_error(path: str, error: int | None = None) -> OSError:
    code = _get_last_error() if error is None else error
    win_error = cast(Callable[[int], OSError], vars(ctypes)["WinError"])
    failure = win_error(code)
    return OSError(failure.errno, failure.strerror, path, code)


@lru_cache(maxsize=1)
def _windows_functions() -> tuple[Any, Any, Any, Any] | None:
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
        kernel32 = win_dll("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        read_info = kernel32.GetFileInformationByHandleEx
        close_handle = kernel32.CloseHandle
        by_handle = kernel32.GetFileInformationByHandle
    except (AttributeError, KeyError, OSError, ImportError):
        return None
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    read_info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    read_info.restype = wintypes.BOOL
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    by_handle.argtypes = (wintypes.HANDLE, wintypes.LPVOID)
    by_handle.restype = wintypes.BOOL
    return create_file, read_info, close_handle, by_handle


@lru_cache(maxsize=1)
def _by_name_function() -> Any | None:
    """``GetFileInformationByName`` (Windows 11 24H2 and later), or None."""

    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
        function = win_dll("kernel32", use_last_error=True).GetFileInformationByName
    except (AttributeError, KeyError, OSError, ImportError):
        return None
    function.argtypes = (wintypes.LPCWSTR, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG)
    function.restype = wintypes.BOOL
    return function


__all__ = ["ListedEntry", "Stamp", "list_folder", "stat_entry"]
