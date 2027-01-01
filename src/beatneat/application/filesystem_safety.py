"""File-object checks and verified removal on Windows, Linux and macOS."""

from __future__ import annotations

import ctypes
import os
import stat as stat_module
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from ctypes import wintypes
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, cast

from beatneat.writing_authority import changes_files

if TYPE_CHECKING:
    from beatneat.application.exact_files import Opened

type DescriptorVerifier = Callable[[Opened], bool]


def discard_partial_copy(path: Path, stream: BinaryIO) -> bool:
    """Discard only the unfinished file created by this writer's exclusive open."""
    created = os.fstat(stream.fileno())
    if os.name == "nt":
        # A normal Windows stream denies delete access until it is closed.
        stream.close()
    # On POSIX keep the descriptor open so its inode cannot be recycled.
    return discard_created_file(path, created)


def discard_created_file(path: Path, created: os.stat_result) -> bool:
    """Only the name still bound to our file can be cleaned up."""
    if not created.st_ino:
        return False
    if os.name == "nt":
        return remove_verified_file_by_handle(
            path, lambda fd: os.path.samestat(created, os.fstat(fd))
        )
    try:
        if not os.path.samestat(created, path.lstat()):
            return False
        path.unlink()
    except FileNotFoundError:
        return False
    return True


@cache
def _file_basic_info_reader() -> tuple[Any, type[Any]]:
    import ctypes
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = (
            ("creation_time", ctypes.c_longlong),
            ("last_access_time", ctypes.c_longlong),
            ("last_write_time", ctypes.c_longlong),
            ("change_time", ctypes.c_longlong),
            ("file_attributes", wintypes.DWORD),
        )

    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    read_info = win_dll("kernel32", use_last_error=True).GetFileInformationByHandleEx
    read_info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    read_info.restype = wintypes.BOOL
    return read_info, FileBasicInfo


def restore_windows_picture_attributes(descriptor: int, attributes: int) -> None:
    """Set only Hidden and System on an exclusively created restore stage, by handle."""
    mask = stat_module.FILE_ATTRIBUTE_HIDDEN | stat_module.FILE_ATTRIBUTE_SYSTEM
    if os.name != "nt" or type(attributes) is not int or not attributes or attributes & ~mask:
        raise ValueError("Invalid Windows picture attributes.")
    _write_attributes(descriptor, attributes, mask)


def set_folder_art_attributes(descriptor: int, attributes: int) -> None:
    mask = (
        stat_module.FILE_ATTRIBUTE_READONLY
        | stat_module.FILE_ATTRIBUTE_HIDDEN
        | stat_module.FILE_ATTRIBUTE_SYSTEM
        | stat_module.FILE_ATTRIBUTE_ARCHIVE
        | stat_module.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED
    )
    _write_attributes(descriptor, attributes & mask, mask)


def _write_attributes(descriptor: int, attributes: int, mask: int) -> None:
    import msvcrt

    read, basic_info = _file_basic_info_reader()
    get_handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
    handle = get_handle(descriptor)
    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    write = win_dll("kernel32", use_last_error=True).SetFileInformationByHandle
    write.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    write.restype = wintypes.BOOL
    info = basic_info()
    info.file_attributes = attributes or stat_module.FILE_ATTRIBUTE_NORMAL
    size = ctypes.sizeof(info)
    if not write(handle, 0, ctypes.byref(info), size):
        raise OSError("Could not restore the picture attributes.")
    checked = basic_info()
    if (
        not read(handle, 0, ctypes.byref(checked), size)
        or checked.file_attributes & mask != attributes
    ):
        raise OSError("Could not verify the restored picture attributes.")


# What decides whether a person sees a file. A new version of a song keeps these.
_VISIBILITY = stat_module.FILE_ATTRIBUTE_HIDDEN | stat_module.FILE_ATTRIBUTE_SYSTEM
# FILE_ATTRIBUTE_VALID_SET_FLAGS: Windows refuses the others, such as Compressed.
_SETTABLE = 0x31A7
# The bits that this program gave a file, by drive and file number, and when. Windows answers from
# what it remembers of a share, even for a newly opened file. For about ten seconds that can be the
# Hidden of the prepared copy, and the next write would give it to the song for good.
_given: dict[tuple[int, int], tuple[float, int]] = {}
_given_lock = threading.Lock()
_GIVEN_SECONDS = 60.0
# 100 ns steps from 1601 to 1970.
_WINDOWS_EPOCH = 116_444_736_000_000_000


def own_visibility(path: Path, info: os.stat_result) -> int:
    """The Hidden and System bits that a file has itself. 0: a plain visible file.

    A Samba share reports Hidden for every name with a leading dot, so such a name says nothing.
    """
    if path.name.startswith("."):
        return 0
    with _given_lock:
        when, bits = _given.get((info.st_dev, info.st_ino), (0.0, 0))
    if when and time.monotonic() - when < _GIVEN_SECONDS:
        return bits
    return getattr(info, "st_file_attributes", 0) & _VISIBILITY


def visibility_at(path: Path) -> int:
    """``own_visibility`` of the file at this name now. A file that is not there says nothing."""
    if os.name != "nt" or path.name.startswith("."):
        return 0
    try:
        descriptor = _open_for_attributes(path, write=False)
        try:
            return own_visibility(path, os.fstat(descriptor))
        finally:
            os.close(descriptor)
    except OSError:
        return 0


def finish_file(
    path: Path,
    published: os.stat_result,
    visibility: int,
    *,
    replaced: os.stat_result | None = None,
) -> None:
    """Give a file at its final name its Hidden and System bits, and the creation date of the file
    that it ``replaced``. ``published``: the look at the file that BeatNeat put there.

    Never do this to the prepared copy (0.9.11). While a name has a leading dot, a Samba share
    stores Hidden with the first date or attribute that is set, and with a rename to such a name.
    The song then keeps Hidden under its final name, and Explorer and players no longer show it.

    The song is written and proven whatever happens here, so a refusal is a line in the
    diagnostic log, never an error.
    """
    if os.name != "nt" or path.name.startswith("."):
        return
    try:
        descriptor = _open_for_attributes(path, write=True)
        try:
            now = os.fstat(descriptor)
            if not _same_file(published, now):
                return  # another program's file by now
            seen = now.st_file_attributes
            created = 0
            if replaced is not None:
                born = getattr(replaced, "st_birthtime_ns", 0)
                created = born // 100 + _WINDOWS_EPOCH if born else 0
            _set_basic_info(descriptor, created, (seen & _SETTABLE & ~_VISIBILITY) | visibility)
            _remember_given(now, visibility)
        finally:
            os.close(descriptor)
    except (OSError, ValueError) as error:
        with suppress(OSError):
            if path.lstat().st_file_attributes & _VISIBILITY == visibility:
                return
        from beatneat.logging import diagnostic_event

        diagnostic_event("song_visibility_not_restored", path=str(path), error=str(error))


def _remember_given(info: os.stat_result, visibility: int) -> None:
    if not info.st_ino:
        return
    now, number = time.monotonic(), (info.st_dev, info.st_ino)
    with _given_lock:
        _given.pop(number, None)
        while _given and now - next(iter(_given.values()))[0] >= _GIVEN_SECONDS:
            del _given[next(iter(_given))]
        _given[number] = now, visibility


def _same_file(one: os.stat_result, other: os.stat_result) -> bool:
    """The caller has just proven the file at this name. A drive without lasting file numbers can
    only show here that nobody has saved it since."""
    return bool(one.st_ino and os.path.samestat(one, other)) or (
        (one.st_size, one.st_mtime_ns) == (other.st_size, other.st_mtime_ns)
    )


def _open_for_attributes(path: Path, *, write: bool) -> int:
    """Reads and writes no data, so it works while a player or a scanner has the file open."""
    import msvcrt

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
    read_attributes, write_attributes, share_all = 0x0080, 0x0100, 0x1 | 0x2 | 0x4
    open_existing, open_reparse_point = 3, 0x00200000
    handle = create_file(
        str(path),
        read_attributes | write_attributes if write else read_attributes,
        share_all,
        None,
        open_existing,
        open_reparse_point,
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise _last_windows_error()
    try:
        open_osfhandle = cast(Callable[[int, int], int], vars(msvcrt)["open_osfhandle"])
        return open_osfhandle(int(handle), os.O_RDONLY)
    except Exception:
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise


def _set_basic_info(descriptor: int, creation_time: int, attributes: int) -> None:
    """One call for both. 0 leaves the creation date; the other dates stay as they are."""
    import msvcrt

    _read, basic_info = _file_basic_info_reader()
    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    write = win_dll("kernel32", use_last_error=True).SetFileInformationByHandle
    write.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    write.restype = wintypes.BOOL
    info = basic_info()
    info.creation_time = creation_time
    info.file_attributes = attributes or stat_module.FILE_ATTRIBUTE_NORMAL
    get_handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
    if not write(get_handle(descriptor), 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise _last_windows_error()


def _last_windows_error() -> OSError:
    last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
    return cast(Callable[[int], OSError], vars(ctypes)["WinError"])(last_error())


def windows_file_change_time(descriptor: int) -> int:
    """Read the Windows metadata change stamp. Python's Windows st_ctime is creation time."""

    import ctypes
    import msvcrt

    read_info, basic_info = _file_basic_info_reader()
    info = basic_info()
    get_osfhandle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
    if not read_info(get_osfhandle(descriptor), 0, ctypes.byref(info), ctypes.sizeof(info)):
        get_last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
        win_error = cast(Callable[[int], OSError], vars(ctypes)["WinError"])
        raise win_error(get_last_error())
    return int(info.change_time)


class _WindowsFileBasicInfo(ctypes.Structure):
    change_time: int
    file_attributes: int

    _fields_ = (
        ("creation_time", ctypes.c_longlong),
        ("last_access_time", ctypes.c_longlong),
        ("last_write_time", ctypes.c_longlong),
        ("change_time", ctypes.c_longlong),
        ("file_attributes", wintypes.DWORD),
    )


@cache
def _windows_directory_stamp_functions() -> tuple[Any, Any, Any] | None:
    if os.name != "nt":
        return None
    try:
        win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
        kernel32 = win_dll("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        read_info = kernel32.GetFileInformationByHandleEx
        close_handle = kernel32.CloseHandle
    except (AttributeError, KeyError, OSError):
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
    return create_file, read_info, close_handle


def windows_directory_stamp(path: str) -> tuple[int, int] | None:
    """Get the directory change time and attributes from a read-only Windows handle."""
    functions = _windows_directory_stamp_functions()
    if functions is None:
        return None
    create_file, read_info, close_handle = functions
    read_attributes = 0x0080
    share_all = 0x0001 | 0x0002 | 0x0004
    open_existing = 3
    open_directory = 0x02000000  # FILE_FLAG_BACKUP_SEMANTICS
    open_reparse_point = 0x00200000
    handle = create_file(
        path,
        read_attributes,
        share_all,
        None,
        open_existing,
        open_directory | open_reparse_point,
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        return None
    try:
        info = _WindowsFileBasicInfo()
        file_basic_info = 0
        if not read_info(handle, file_basic_info, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        return info.change_time, info.file_attributes
    finally:
        close_handle(handle)


def removes_verified_files() -> bool:
    """Whether a restart can retire a verified copy left by an interrupted Apply."""

    return os.name == "nt" or sys.platform in {"linux", "darwin"}


@changes_files
def remove_verified_file_by_handle(
    path: Path,
    verifier: DescriptorVerifier,
    *,
    readonly_picture: bool = False,
    release: Callable[[], None] | None = None,
) -> bool:
    """Delete only the opened file object accepted by ``verifier``.

    Windows disposition is applied to the handle itself. Linux and macOS move the name into a
    private directory and check it there. A plain move requires reopening the same file and
    matching its bytes to those read before the move. Unsupported platforms fail
    closed because verifying a library pathname and then unlinking it is inherently racy.
    ``release`` closes the caller's own handle of the file, where a drive needs that after the move.

    False: there is no such file, or it is another one. An ``OSError`` (0.8.67) says nothing about
    the file: another program has it open, access is denied, or its drive went away. Before, that
    was False too, and a recovery gave the change up instead of waiting.
    """

    if os.name != "nt":
        if removes_verified_files():
            from beatneat.application.recovery_retirement import retire_posix_copy

            return retire_posix_copy(path, verifier, release)
        return False
    from beatneat.application.exact_files import Opened, bound, still_there

    try:
        metadata = path.lstat()
        reparse_flag = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if not stat_module.S_ISREG(metadata.st_mode) or (
            getattr(metadata, "st_file_attributes", 0) & reparse_flag
        ):
            return False
        descriptor = (
            open_for_change(path, delete=True, share_delete=False, attributes=True)
            if readonly_picture
            else _open_shared_delete_descriptor(path)
        )
    except FileNotFoundError:
        return False
    try:
        opened = Opened(descriptor)
        numbered, named = opened.at(path), path.lstat()
        if not numbered and not bound(path, opened):
            return False
        if not verifier(opened):
            return False
        # The verifier can read a long song. The last look at the name comes after that: a WSL
        # drive deletes whatever file is at the name by now, not the one that is open here.
        # Without a lasting number only another size or time can show it.
        if (numbered and not opened.at(path)) or not still_there(path, named):
            return False
        attrs = getattr(path.lstat(), "st_file_attributes", 0) if readonly_picture else 0
        if attrs & stat_module.FILE_ATTRIBUTE_READONLY:
            try:
                set_folder_art_attributes(descriptor, attrs & ~stat_module.FILE_ATTRIBUTE_READONLY)
                _mark_descriptor_for_deletion(descriptor)
            except OSError:
                set_folder_art_attributes(descriptor, attrs)
                raise
        else:
            _mark_descriptor_for_deletion(descriptor)
        return True
    except FileNotFoundError:
        return False
    finally:
        os.close(descriptor)


def _open_shared_delete_descriptor(path: Path) -> int:
    return open_for_change(path, delete=True, share_delete=True)


def open_for_change(
    path: Path, *, delete: bool, share_delete: bool, attributes: bool = False
) -> int:
    """Read without sharing writes. Allow a name change only where the OS call needs it."""
    if os.name != "nt":
        return os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
    import ctypes
    import msvcrt
    from ctypes import wintypes

    generic_read = 0x80000000
    delete_access = 0x00010000
    # An existing writer must block retirement. No new writer may change the verified
    # bytes between the final digest and setting the disposition on this handle.
    share_read = 0x00000001 | (0x00000004 if share_delete else 0)
    open_existing = 3
    open_reparse_point = 0x00200000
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
    handle = create_file(
        str(path),
        generic_read | (delete_access if delete else 0) | (0x0100 if attributes else 0),
        share_read,
        None,
        open_existing,
        open_reparse_point,
        None,
    )
    invalid_handle = ctypes.c_void_p(-1).value
    if handle == invalid_handle:
        get_last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
        win_error = cast(Callable[[int], OSError], vars(ctypes)["WinError"])
        raise win_error(get_last_error())
    try:
        open_osfhandle = cast(
            Callable[[int, int], int],
            vars(msvcrt)["open_osfhandle"],
        )
        return open_osfhandle(int(handle), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except Exception:
        kernel32.CloseHandle(handle)
        raise


def _mark_descriptor_for_deletion(descriptor: int) -> None:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileDispositionInfo(ctypes.Structure):
        _fields_ = (("delete_file", wintypes.BOOL),)

    disposition = FileDispositionInfo(True)
    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    kernel32 = win_dll("kernel32", use_last_error=True)
    set_information = kernel32.SetFileInformationByHandle
    set_information.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    set_information.restype = wintypes.BOOL
    if not set_information(
        wintypes.HANDLE(cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])(descriptor)),
        4,  # FileDispositionInfo
        ctypes.byref(disposition),
        ctypes.sizeof(disposition),
    ):
        get_last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
        win_error = cast(Callable[[int], OSError], vars(ctypes)["WinError"])
        raise win_error(get_last_error())


def files_can_be_held() -> bool:
    """Whether this system lets a program keep others from changing a file it has open (0.8.64:
    Windows share modes). Elsewhere a file can't be held, so a release that relies on a file
    staying as it is must not happen (``application/frame_trim_receipts``)."""

    return os.name == "nt"


# Windows' "in use" errors: a sharing violation and a lock violation.
IN_USE_WINERRORS = frozenset({32, 33})


def wait_for_tag_access(path: Path, *, replacing: bool) -> OSError | None:
    """Wait out a brief Windows reader before checking a song for a tag operation.

    Return the last open error for Undo's preflight. Other callers retain their usual
    read, write and rollback decisions. No descriptor or identity survives this probe.
    """
    if os.name != "nt":
        return None
    for delay in (0.05, 0.10, 0.20, 0.40, 0.60, 0.65, None):
        try:
            descriptor = open_for_change(path, delete=replacing, share_delete=True)
        except OSError as error:
            if delay is None or getattr(error, "winerror", None) not in IN_USE_WINERRORS:
                return error
            time.sleep(delay)
        else:
            os.close(descriptor)
            return None
    raise AssertionError("The final probe always returns")


def file_in_use(path: Path) -> bool:
    """Whether another program holds the file at ``path`` open without sharing it (0.8.64, Windows:
    a sharing or lock violation). Python's own open reports that as a plain "permission denied",
    like a file the user may not read; this asks the system which one it is. It opens the file
    for reading, shared with everyone, and reads nothing. Other systems: False."""

    if os.name != "nt":  # pragma: no cover - POSIX
        return False
    generic_read = 0x80000000
    share_all = 0x00000001 | 0x00000002 | 0x00000004
    open_existing = 3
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
    handle = create_file(str(path), generic_read, share_all, None, open_existing, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        get_last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
        return get_last_error() in IN_USE_WINERRORS
    kernel32.CloseHandle(handle)
    return False


def open_denying_changes(path: Path) -> int:
    """Open the file at ``path`` for reading so that, until the descriptor is closed, no other
    handle can write it, rename it, replace it or delete it (0.8.64: a file whose proof a release
    relies on). Windows only refuses a program that already has the file open for writing too:
    that is a sharing violation (``PermissionError``), raised. A link is opened as itself, not
    followed. Other systems can't refuse such changes: there it is a plain read-only open."""

    return open_for_change(path, delete=False, share_delete=False)
