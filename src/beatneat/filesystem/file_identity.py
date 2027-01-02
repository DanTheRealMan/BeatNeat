"""What the file system says about one file object and its volume (0.9.6, T1177).

A move without a copy needs proof that the file at the new name is the very object that left the
old one. On Windows that proof is the 128-bit ``FILE_ID_INFO`` (volume serial and file ID) read
through a handle, never ``os.stat``'s shortened number. The volume is named by what the handle
reports: the volume GUID of a local volume, or the server and share of an SMB file (from the
handle's final path). A drive letter proves nothing either way: two letters can name one volume,
and one server can export two shares that refuse a rename between them (a share reached through
another share name, or the same share under another server name, both answer
``ERROR_NOT_SAME_DEVICE``).

Where FILE_ID_INFO is not supported (a Samba share answers error 87), the 32-bit volume serial
and 64-bit file index of BY_HANDLE_FILE_INFORMATION serve, cross-checked with
FileInternalInformation. Each ID names its source (``id128:``, ``index64:``, ``inode:``), so IDs
from two sources never match. A share's file system name is not trusted: Samba reports NTFS
whatever it stores.

**Never a verdict from a failed question.** Only "not supported" (errors 1, 50, 87) chooses the
other source, and only while a file is first captured. Proving a file against a recorded identity
asks the recorded source (``source=``); any failure there, an unreadable final path or a failed
remote query raises :class:`IdentityUnavailable`: the caller waits and asks again later.

On Linux the device and inode numbers serve, with the file system type from the process mount
table. Other systems report nothing here and their files are never eligible.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.application.volume_reachability import _LinuxMountTable

# Local Windows volumes whose file IDs survive a rename. ReFS, FAT and exFAT are not trusted.
LOCAL_WINDOWS_FILE_SYSTEMS: Final = frozenset({"NTFS"})
# What an SMB server may report for a share that is never trusted with a move.
REFUSED_SHARE_FILE_SYSTEMS: Final = frozenset({"FAT", "FAT12", "FAT16", "FAT32", "EXFAT", "REFS"})
# Linux file systems with a stable inode and renameat2(RENAME_NOREPLACE).
LINUX_FILE_SYSTEMS: Final = frozenset({"ext4", "xfs", "btrfs", "tmpfs", "f2fs"})

ID_SOURCES: Final = frozenset({"id128", "index64", "inode"})

_NOT_FOUND_WINERRORS: Final = frozenset({2, 3, 18, 123, 161})
# ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED, ERROR_INVALID_PARAMETER: the question has no answer
# on this file system or share (as opposed to a drive that did not answer now).
_NOT_SUPPORTED_WINERRORS: Final = frozenset({1, 50, 87})
_FILE_ID_INFO_CLASS: Final = 18
_FILE_STANDARD_INFO_CLASS: Final = 1
_FILE_BASIC_INFO_CLASS: Final = 0
_FILE_REMOTE_PROTOCOL_INFO_CLASS: Final = 13
_REPARSE_POINT: Final = 0x400
_INVALID_HANDLE: Final = ctypes.c_void_p(-1).value


class IdentityUnavailable(OSError):
    """The drive did not answer a question about a file's identity now. Nothing may be decided
    from it: wait and ask again."""


class ContentChanged(IdentityUnavailable):
    """The file changed while its bytes were read."""


def id_source(file_id: str) -> str:
    """``id128``, ``index64`` or ``inode`` (empty for an unknown ID)."""
    source, _, _number = file_id.partition(":")
    return source if source in ID_SOURCES else ""


@dataclass(frozen=True, slots=True)
class VolumeFacts:
    """``serial``: decimal text. ``name``: the volume GUID path (local Windows), ``\\\\server\\
    share`` (SMB), the mount point (Linux), or empty when unknown."""

    serial: str
    name: str
    file_system: str
    remote: bool

    @property
    def key(self) -> tuple[str, str, bool]:
        return self.serial, self.name.casefold(), self.remote

    def same(self, other: VolumeFacts) -> bool:
        """One volume, proved by what both handles report. An unknown name proves nothing."""
        return bool(self.name and self.serial) and self.key == other.key


@dataclass(frozen=True, slots=True)
class ObjectFacts:
    volume: VolumeFacts
    file_id: str
    size: int
    modified_ns: int
    changed_ns: int
    links: int
    regular: bool
    directory: bool
    delete_pending: bool

    @property
    def stable_id(self) -> bool:
        """A nonzero number from a known source: ``id128:`` (FILE_ID_INFO), ``index64:``
        (BY_HANDLE_FILE_INFORMATION, where FILE_ID_INFO fails, as on Samba shares) or
        ``inode:``. Two numbers from different sources never match."""
        source, _, number = self.file_id.partition(":")
        return source in ID_SOURCES and bool(number.strip("0"))

    def same_object(self, other: ObjectFacts) -> bool:
        """The same file on the same volume. Never true without a nonzero number."""
        return (
            self.stable_id
            and self.file_id == other.file_id
            and self.volume.serial == other.volume.serial
        )

    @property
    def changed_unix_ns(self) -> int:
        """``changed_ns`` as ``modified_ns`` counts. Windows gives 100 ns units since 1601."""
        if os.name != "nt":
            return self.changed_ns
        return (self.changed_ns - 116_444_736_000_000_000) * 100

    @property
    def stamp(self) -> tuple[int, int]:
        """Size and modification time: what a write moves. The change time is left out on
        purpose: an attribute change (the archive bit, backup software) moves it without
        touching the bytes."""
        return self.size, self.modified_ns


def supported(volume: VolumeFacts) -> bool:
    """Whether a move on this volume can be proved by its file numbers.

    A share's file system name proves nothing (Samba reports NTFS): there the stable number and
    the server's own rename by handle decide. Only a name that is surely unfit refuses it.
    """
    if os.name == "nt":
        name = volume.file_system.upper()
        if volume.remote:
            return name not in REFUSED_SHARE_FILE_SYSTEMS
        return name in LOCAL_WINDOWS_FILE_SYSTEMS
    if sys.platform.startswith("linux"):
        return not volume.remote and volume.file_system in LINUX_FILE_SYSTEMS
    return False


def handle_facts(fd: int, path: Path, *, source: str = "") -> ObjectFacts:
    """Facts of an open file. ``path``: the name it is bound to (Linux reads the mount there).
    ``source``: the ID source a recorded identity used; empty while a file is first captured."""
    if os.name == "nt":
        return _windows_facts(fd, source)
    return _posix_facts(os.fstat(fd), path)


def path_facts(path: Path, *, source: str = "") -> ObjectFacts | None:
    """Facts of whatever entry has this name, without following a link. None: no entry."""
    if os.name == "nt":
        try:
            fd = _windows_open(path, access=0x80)  # FILE_READ_ATTRIBUTES
        except OSError as error:
            if getattr(error, "winerror", None) in _NOT_FOUND_WINERRORS:
                return None
            raise
        try:
            return _windows_facts(fd, source)
        finally:
            os.close(fd)
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    return _posix_facts(info, path)


def require_conversion_access(folder: Path) -> None:
    """Request file and directory creation rights without creating a probe file."""
    if os.name == "nt":
        # FILE_ADD_FILE | FILE_ADD_SUBDIRECTORY. OPEN_EXISTING, no reparse traversal.
        os.close(_windows_open(folder, access=0x2 | 0x4))
    elif not os.access(folder, os.W_OK | os.X_OK):
        raise PermissionError(folder)


def open_shared_read(path: Path) -> int:
    """A fresh read handle that shares everything, so it works beside a protected handle."""
    if os.name == "nt":
        return _windows_open(path, access=0x80000000)  # GENERIC_READ
    return os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


@read_slot()
def descriptor_digest(fd: int, path: Path, *, source: str = "") -> tuple[ObjectFacts, str]:
    """The SHA-256 of an open regular file and its facts after the read. It must keep its number,
    size and modification time meanwhile (:class:`ContentChanged`); the change time may move (an
    attribute change touches no byte)."""
    before = handle_facts(fd, path, source=source)
    if not before.regular:
        raise ContentChanged(f'"{path.name}" is not a regular file.')
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(fd, "rb", closefd=False) as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = handle_facts(fd, path, source=source)
    if after.stamp != before.stamp or not after.same_object(before):
        raise ContentChanged(f'"{path.name}" changed while it was read.')
    return after, digest


def fresh_content(path: Path, *, source: str = "") -> tuple[ObjectFacts, str]:
    """Open the name afresh and hash what it holds (:func:`descriptor_digest`)."""
    fd = open_shared_read(path)
    try:
        return descriptor_digest(fd, path, source=source)
    finally:
        os.close(fd)


def final_path(fd: int) -> str:
    """Where an open file really is, every folder spelled as the drive stores it: a drive path
    (``D:\\Library\\a.mp3``), a share path (``\\\\server\\share\\a.mp3``) or, on Linux, the
    kernel's path. Raises :class:`IdentityUnavailable` when the drive does not say."""
    if os.name == "nt":
        import msvcrt

        handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])(fd)
        return _dos_path(_final_path(handle, 0))
    try:
        return os.readlink(f"/proc/self/fd/{fd}")
    except OSError as error:
        raise IdentityUnavailable(f"The path of an open file cannot be read: {error}") from error


def final_folder(path: Path) -> str:
    """:func:`final_path` of a folder, following links on the way (the library root may be one)."""
    if os.name == "nt":
        fd = _windows_open(path, access=0x80, follow=True)
        try:
            return final_path(fd)
        finally:
            os.close(fd)
    return os.path.realpath(path, strict=True)


def full_path_name(text: str) -> str:
    """What Windows makes of a path before it reaches the drive (GetFullPathNameW): trailing dots
    and spaces dropped, ``..`` and ``.`` folded. The same text elsewhere. Opens nothing."""
    if os.name != "nt":
        return text
    api = _windows()
    size = 1024
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        length = api.full_path(text, size, buffer, None)
        if length == 0:
            raise _win_error(_last_error())
        if length < size:
            return buffer.value
        size = length + 1


# Device names Windows opens instead of a file, with or without an extension. Superscript digits
# count as digits here (COM¹ is a port).
_DEVICE_NAMES: Final = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"})
_PORT_DIGITS: Final = "0123456789\u00b9\u00b2\u00b3"
_WINDOWS_FORBIDDEN: Final = frozenset('<>:"|?*')
_DEVICE_PREFIXES: Final = ("\\\\?\\", "\\\\.\\", "\\??\\", "//?/", "//./")


def name_problem(path: Path) -> str | None:
    """Why ``path`` is not a name the drive keeps exactly as written, or None. Opens nothing.

    Every part after the drive or share counts. Everywhere: text UTF-8 can store, no control
    character, no ``.`` or ``..`` part. On Windows also: no trailing dot or space, no device name
    (``CON``, ``NUL``, ``COM1``, ``LPT1``, also with an extension), no ``:`` (a data stream), no
    ``<>"|?*``, no device path prefix, and nothing GetFullPathNameW would change.
    """
    text = str(path)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        shown = text.encode("utf-8", "replace").decode("utf-8")
        return f'"{shown}" holds characters that cannot be stored.'
    parts = path.parts[1:] if path.anchor else path.parts
    for part in parts:
        if part in {".", ".."}:
            return f'"{text}" goes through "{part}".'
        if any(ord(character) < 32 or ord(character) == 127 for character in part):
            return f'"{part}" holds a control character.'
    if os.name != "nt":
        return None
    if text.startswith(_DEVICE_PREFIXES):
        return f'"{text}" uses a device path.'
    for part in parts:
        if part.endswith((".", " ")):
            return f'"{part}" ends with a dot or a space, which Windows drops.'
        if _WINDOWS_FORBIDDEN.intersection(part):
            return f'"{part}" holds a character Windows does not allow in a name.'
        base = part.split(".", 1)[0].rstrip(" ").upper()
        if base in _DEVICE_NAMES or (
            len(base) == 4 and base[:3] in {"COM", "LPT"} and base[3] in _PORT_DIGITS
        ):
            return f'"{part}" is the name of a Windows device.'
    if full_path_name(text) != text:
        return f'Windows would change "{text}" before it reaches the drive.'
    return None


def entry_spelling(path: Path) -> str | None:
    """The exact spelling of the directory entry this name finds, or None when there is none.

    On a case-insensitive folder ``Song.mp3`` finds ``song.mp3``: the answer is ``song.mp3``. Two
    spellings of one entry are one occupant.
    """
    if os.name != "nt":
        try:
            path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return path.name
    if any(character in path.name for character in "*?"):
        return None
    api = _windows()
    data = _find_data()
    handle = api.find_first(str(path), 1, ctypes.byref(data), 0, None, 0)
    if handle == _INVALID_HANDLE:
        code = _last_error()
        if code in _NOT_FOUND_WINERRORS:
            return None
        raise _win_error(code)
    try:
        return str(data.cFileName)
    finally:
        api.find_close(handle)


def simple_fold(text: str) -> str:
    """Compare names as a case-insensitive file system does: one character for one character
    (``ß`` stays ``ß``; it is never ``ss``)."""
    return "".join(
        upper if len(upper := character.upper()) == 1 else character for character in text
    )


# -- Windows ---------------------------------------------------------------------------------------


class _FileIdInfo(ctypes.Structure):
    _fields_ = (("volume_serial", ctypes.c_ulonglong), ("file_id", ctypes.c_ubyte * 16))


class _FileStandardInfo(ctypes.Structure):
    _fields_ = (
        ("allocation_size", ctypes.c_longlong),
        ("end_of_file", ctypes.c_longlong),
        ("links", ctypes.c_ulong),
        ("delete_pending", ctypes.c_ubyte),
        ("directory", ctypes.c_ubyte),
    )


class _FileBasicInfo(ctypes.Structure):
    _fields_ = (
        ("creation_time", ctypes.c_longlong),
        ("last_access_time", ctypes.c_longlong),
        ("last_write_time", ctypes.c_longlong),
        ("change_time", ctypes.c_longlong),
        ("attributes", ctypes.c_ulong),
    )


@dataclass(frozen=True, slots=True)
class _Api:
    create_file: Any
    close_handle: Any
    info: Any
    final_path: Any
    volume_info: Any
    find_first: Any
    find_close: Any
    by_handle: Any
    query_file: Any
    full_path: Any


def _find_data() -> Any:
    from ctypes import wintypes

    return wintypes.WIN32_FIND_DATAW()


@cache
def _windows() -> _Api:
    from ctypes import wintypes

    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    kernel32 = win_dll("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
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
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    info = kernel32.GetFileInformationByHandleEx
    info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    info.restype = wintypes.BOOL
    final_path = kernel32.GetFinalPathNameByHandleW
    final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path.restype = wintypes.DWORD
    volume_info = kernel32.GetVolumeInformationByHandleW
    volume_info.argtypes = (
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    )
    volume_info.restype = wintypes.BOOL
    find_first = kernel32.FindFirstFileExW
    find_first.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.LPVOID,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    find_first.restype = wintypes.HANDLE
    find_close = kernel32.FindClose
    find_close.argtypes = (wintypes.HANDLE,)
    find_close.restype = wintypes.BOOL
    by_handle = kernel32.GetFileInformationByHandle
    by_handle.argtypes = (wintypes.HANDLE, wintypes.LPVOID)
    by_handle.restype = wintypes.BOOL
    query_file = win_dll("ntdll").NtQueryInformationFile
    query_file.argtypes = (
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.ULONG,
        ctypes.c_int,
    )
    query_file.restype = ctypes.c_long
    full_path = kernel32.GetFullPathNameW
    full_path.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPVOID)
    full_path.restype = wintypes.DWORD
    return _Api(
        create_file,
        close_handle,
        info,
        final_path,
        volume_info,
        find_first,
        find_close,
        by_handle,
        query_file,
        full_path,
    )


def _last_error() -> int:
    return cast(Callable[[], int], vars(ctypes)["get_last_error"])()


def _win_error(code: int) -> OSError:
    return cast(Callable[[int], OSError], vars(ctypes)["WinError"])(code)


def _windows_open(path: Path, *, access: int, follow: bool = False) -> int:
    import msvcrt

    api = _windows()
    share_all = 0x1 | 0x2 | 0x4
    open_existing = 3
    backup_semantics, open_reparse_point = 0x02000000, 0x00200000
    handle = api.create_file(
        str(path),
        access,
        share_all,
        None,
        open_existing,
        backup_semantics | (0 if follow else open_reparse_point),
        None,
    )
    if handle == _INVALID_HANDLE:
        error = _win_error(_last_error())
        error.filename = str(path)
        raise error
    try:
        open_osfhandle = cast(Callable[[int, int], int], vars(msvcrt)["open_osfhandle"])
        return open_osfhandle(int(handle), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except Exception:
        api.close_handle(handle)
        raise


def _unavailable(code: int, what: str) -> IdentityUnavailable:
    return IdentityUnavailable(code, f"The drive did not say {what} (error {code}).")


def _query(handle: int, kind: int, structure: ctypes.Structure) -> None:
    if not _windows().info(handle, kind, ctypes.byref(structure), ctypes.sizeof(structure)):
        raise _unavailable(_last_error(), "what a file is")


def _final_path(handle: int, flags: int) -> str | None:
    buffer = ctypes.create_unicode_buffer(32768)
    length = _windows().final_path(handle, buffer, len(buffer), flags)
    return buffer.value if 0 < length < len(buffer) else None


def _dos_path(final: str | None) -> str:
    """A final path as a drive or share path: ``\\\\?\\UNC\\server\\share\\x`` as
    ``\\\\server\\share\\x``, ``\\\\?\\D:\\x`` as ``D:\\x``."""
    if final is None:
        raise IdentityUnavailable("The drive did not say where an open file is.")
    if final.upper().startswith("\\\\?\\UNC\\"):
        return "\\\\" + final[8:]
    if final.startswith("\\\\?\\"):
        return final[4:]
    return final


def _share_of(final: str | None) -> str:
    """The server and share of a ``\\\\?\\UNC\\server\\share\\...`` path, or empty."""
    if not final or not final.upper().startswith("\\\\?\\UNC\\"):
        return ""
    parts = final[8:].split("\\")
    return "\\\\" + "\\".join(parts[:2]) if len(parts) >= 2 and all(parts[:2]) else ""


def _guid_of(final: str | None) -> str:
    """The ``\\\\?\\Volume{GUID}\\`` prefix of a local final path, or empty."""
    if not final or not final.startswith("\\\\?\\Volume{"):
        return ""
    end = final.find("}\\")
    return final[: end + 2] if end > 0 else ""


class _ByHandleInfo(ctypes.Structure):
    _pack_ = 4
    _fields_ = (
        ("attributes", ctypes.c_ulong),
        ("creation_time", ctypes.c_ulonglong),
        ("last_access_time", ctypes.c_ulonglong),
        ("last_write_time", ctypes.c_ulonglong),
        ("volume_serial", ctypes.c_ulong),
        ("size_high", ctypes.c_ulong),
        ("size_low", ctypes.c_ulong),
        ("links", ctypes.c_ulong),
        ("index_high", ctypes.c_ulong),
        ("index_low", ctypes.c_ulong),
    )


def _id128(handle: int) -> tuple[int, bytes] | None:
    """FILE_ID_INFO: the 64-bit volume serial and 128-bit file ID. None: the file system or the
    server does not support the question (a Samba share answers error 87). Any other failure
    raises :class:`IdentityUnavailable`."""
    ids = _FileIdInfo()
    if not _windows().info(handle, _FILE_ID_INFO_CLASS, ctypes.byref(ids), ctypes.sizeof(ids)):
        code = _last_error()
        if code in _NOT_SUPPORTED_WINERRORS:
            return None
        raise _unavailable(code, "a file's number")
    return int(ids.volume_serial), bytes(ids.file_id)


def _index64(handle: int) -> tuple[int, int]:
    """BY_HANDLE_FILE_INFORMATION: the 32-bit volume serial and the 64-bit file index."""
    info = _ByHandleInfo()
    if not _windows().by_handle(handle, ctypes.byref(info)):
        raise _unavailable(_last_error(), "a file's index")
    return int(info.volume_serial), (int(info.index_high) << 32) | int(info.index_low)


def _internal_index(handle: int) -> int | None:
    """NtQueryInformationFile FileInternalInformation: the same 64-bit index, or None."""
    index = ctypes.c_ulonglong()
    status_block = (ctypes.c_void_p * 2)()
    status = _windows().query_file(
        handle, ctypes.byref(status_block), ctypes.byref(index), ctypes.sizeof(index), 6
    )
    return int(index.value) if status == 0 else None


def _file_number(handle: int, source: str) -> tuple[str, str]:
    """(volume serial, file ID with its source). ``source``: the one a recorded identity used,
    asked alone; empty while capturing, where FILE_ID_INFO goes first and the 64-bit index
    serves only where FILE_ID_INFO is not supported. An index that FileInternalInformation
    contradicts is no proof: empty while capturing, :class:`IdentityUnavailable` otherwise."""
    if source not in {"", "id128", "index64"}:
        raise IdentityUnavailable(f"A {source} number cannot be read here.")
    if source in {"", "id128"}:
        found = _id128(handle)
        if found is not None:
            serial, file_id = found
            return str(serial), "id128:" + file_id.hex()
        if source:
            raise IdentityUnavailable("FILE_ID_INFO did not answer for a file that had one.")
    serial32, index = _index64(handle)
    internal = _internal_index(handle)
    if index == 0 or (internal is not None and internal != index):
        if source:
            raise IdentityUnavailable("The file's two index answers disagree.")
        return str(serial32), ""
    return str(serial32), f"index64:{index:016x}"


def _windows_facts(fd: int, source: str = "") -> ObjectFacts:
    import msvcrt

    handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])(fd)
    standard, basic = _FileStandardInfo(), _FileBasicInfo()
    serial, file_id = _file_number(handle, source)
    _query(handle, _FILE_STANDARD_INFO_CLASS, standard)
    _query(handle, _FILE_BASIC_INFO_CLASS, basic)
    protocol = (ctypes.c_ubyte * 256)()
    remote = bool(
        _windows().info(handle, _FILE_REMOTE_PROTOCOL_INFO_CLASS, protocol, len(protocol))
    )
    if not remote:
        code = _last_error()
        if code not in _NOT_SUPPORTED_WINERRORS:  # A local file answers 87.
            raise _unavailable(code, "whether a file is on a share")
    # VOLUME_NAME_DOS (0) names a share, VOLUME_NAME_GUID (1) a local volume.
    final = _final_path(handle, 0 if remote else 1)
    name = _share_of(final) if remote else _guid_of(final)
    if not name and source:
        raise IdentityUnavailable("The drive did not say which volume or share a file is on.")
    file_system = ctypes.create_unicode_buffer(64)
    if not _windows().volume_info(handle, None, 0, None, None, None, file_system, 64):
        file_system.value = ""
    info = os.fstat(fd)
    reparse = bool(basic.attributes & _REPARSE_POINT)
    return ObjectFacts(
        volume=VolumeFacts(serial, name, file_system.value, remote),
        file_id=file_id,
        size=info.st_size,
        modified_ns=info.st_mtime_ns,
        changed_ns=int(basic.change_time),
        links=int(standard.links),
        regular=not standard.directory and not reparse,
        directory=bool(standard.directory) and not reparse,
        delete_pending=bool(standard.delete_pending),
    )


# -- POSIX -----------------------------------------------------------------------------------------


_PREVIEW_TABLE: ContextVar[Callable[[], _LinuxMountTable | None] | None] = ContextVar(
    "rename_preview_mounts", default=None
)


class PreviewMounts:
    """Share mount names across a Rename preview, only while capturing its members."""

    def __init__(self) -> None:
        from beatneat.application import volume_reachability

        self._table = cache(volume_reachability._linux_mount_table)

    @contextmanager
    def capturing(self) -> Iterator[None]:
        token = _PREVIEW_TABLE.set(self._table)
        try:
            yield
        finally:
            _PREVIEW_TABLE.reset(token)


def _linux_mount(path: Path) -> tuple[str, str, bool]:
    from beatneat.application import volume_reachability

    preview = _PREVIEW_TABLE.get()
    table = preview() if preview is not None else volume_reachability._linux_mount_table()
    text = os.path.abspath(path)
    if table is None or not text.startswith("/"):
        return "", "", False
    mount = table.mount_for(PurePosixPath(text))
    remote = mount.filesystem in volume_reachability._REMOTE_FILESYSTEMS
    return str(mount.point), mount.filesystem.decode("utf-8", "replace"), remote


def _posix_facts(info: os.stat_result, path: Path) -> ObjectFacts:
    point, file_system, remote = (
        _linux_mount(path) if sys.platform.startswith("linux") else ("", "", False)
    )
    return ObjectFacts(
        volume=VolumeFacts(str(info.st_dev), point, file_system, remote),
        file_id=f"inode:{info.st_ino}" if info.st_ino else "",
        size=info.st_size,
        modified_ns=info.st_mtime_ns,
        changed_ns=info.st_ctime_ns,
        links=info.st_nlink,
        regular=stat.S_ISREG(info.st_mode),
        directory=stat.S_ISDIR(info.st_mode),
        delete_pending=False,
    )


__all__ = [
    "ID_SOURCES",
    "LINUX_FILE_SYSTEMS",
    "LOCAL_WINDOWS_FILE_SYSTEMS",
    "REFUSED_SHARE_FILE_SYSTEMS",
    "ContentChanged",
    "IdentityUnavailable",
    "ObjectFacts",
    "PreviewMounts",
    "VolumeFacts",
    "descriptor_digest",
    "entry_spelling",
    "final_folder",
    "final_path",
    "fresh_content",
    "full_path_name",
    "handle_facts",
    "id_source",
    "name_problem",
    "open_shared_read",
    "path_facts",
    "simple_fold",
    "supported",
]
