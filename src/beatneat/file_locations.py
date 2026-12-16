"""Verify a Windows file's actual location, including in a packaged application's view.

Kept independent of the application and third-party packages for the standalone bridge.
"""

import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

_CHECK_FINAL_PATH = os.name == "nt"
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
DAMAGED_LIBRARY_HELP = (
    "If a library is damaged, close all BeatNeat programs and repair, rename or move that folder."
)


class DataFolderStartupError(RuntimeError):
    """The selected data folder cannot be used safely."""


def _opened_path(fd: int, requested: Path) -> Path:
    """Ask about this file handle. A directory handle can hide package redirection."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    final_path = kernel.GetFinalPathNameByHandleW
    final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    handle = msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined,unused-ignore]
    length = final_path(handle, buffer, len(buffer), 0)
    if not 0 < length < len(buffer):
        raise OSError(f"Windows could not identify {requested}.")
    return Path(_plain_windows_path(buffer.value))


def _plain_windows_path(value: str) -> str:
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[8:]
    return value.removeprefix("\\\\?\\")


def _long_name(folder: Path) -> Path:
    """Expand DOS short directory names without resolving the file's final location."""
    import ctypes
    from ctypes import wintypes

    expand = ctypes.WinDLL("kernel32", use_last_error=True).GetLongPathNameW
    expand.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    expand.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = expand(str(folder), buffer, len(buffer))
    return Path(_plain_windows_path(buffer.value)) if 0 < length < len(buffer) else folder


def _expected_path(path: Path) -> Path:
    # Only a short component may expand. A private prefix, an extra parent or a
    # different drive must not be accepted as an alias.
    if "~" in str(path.parent):
        long = _long_name(path.parent)
        original = path.parent.parts
        if len(original) == len(long.parts) and all(
            "~" in left or left.casefold() == right.casefold()
            for left, right in zip(original, long.parts, strict=True)
        ):
            path = long / path.name
    # Resolve explicit directory links only. Resolving the whole requested path
    # would also follow the very redirection this check is meant to detect.
    for parent in path.parents:
        if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
            return parent.resolve(strict=True) / path.relative_to(parent)
    return path


def _verify_open(fd: int, path: Path) -> None:
    if not _CHECK_FINAL_PATH:
        return
    actual = _opened_path(fd, path)
    requested = Path(_plain_windows_path(os.path.abspath(path)))
    if actual != requested and actual != _expected_path(requested):
        raise DataFolderStartupError(
            f"Windows redirected files away from {path.parent}. "
            "Open BeatNeat once from the Start menu first."
        )


def verify_file_location(path: Path) -> None:
    """Check an existing database, connection or token file without reading its contents."""
    if not _CHECK_FINAL_PATH:
        return
    try:
        with path.open("rb") as stream:
            _verify_open(stream.fileno(), path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise DataFolderStartupError(f"Windows could not check the file at {path}.") from exc


def _probe(folder: Path) -> None:
    # O_TEMPORARY deletes the exact file at close, including in the private
    # redirected view. The fallback supports tests on non-Windows hosts.
    temporary = getattr(os, "O_TEMPORARY", 0)
    path = folder / f".beatneat-check-{os.urandom(16).hex()}"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary, 0o600)
    identity = None
    try:
        identity = os.fstat(fd)
        _verify_open(fd, path)
    finally:
        os.close(fd)
        if not temporary and identity is not None and os.path.samestat(identity, path.lstat()):
            path.unlink()


def _directory(path: Path) -> bool:
    try:
        try:
            info = path.stat()
        except FileNotFoundError:
            # A broken junction (including an application parent) is still a library.
            # Walk up to the nearest existing entry without following the final link.
            for candidate in (path, *path.parents):
                try:
                    candidate.lstat()
                except FileNotFoundError:
                    continue
                try:
                    candidate.stat()
                except FileNotFoundError as exc:
                    target = candidate
                    with suppress(OSError):
                        target = candidate.parent / _plain_windows_path(os.readlink(candidate))
                    raise DataFolderStartupError(
                        f"Your library is at {target / path.relative_to(candidate)}, and that "
                        "drive isn't connected. Connect it and start BeatNeat again."
                    ) from exc
                # A name appeared between the two calls. Never decide against it.
                if candidate == path:
                    raise DataFolderStartupError(
                        f"The folder changed at {path}. Try again."
                    ) from None
                return False
            raise DataFolderStartupError(
                f"BeatNeat could not check the drive for {path}."
            ) from None
    except OSError as exc:
        raise DataFolderStartupError(f"BeatNeat could not check the folder at {path}.") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise DataFolderStartupError(f"BeatNeat needs a folder at {path}.")
    return True


def choice_note(path: Path, payload: bytes, purpose: str) -> Path:
    """A note only applies to this publication of a particular automatic answer."""
    from hashlib import sha256

    return path.with_name(f"{path.name}.{purpose}-{sha256(payload).hexdigest()}")


def choice_reset_hint(path: Path, *, before_save: bool = False) -> str:
    """Only the main choice file resets a decision and all notes tied to it."""
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            if not before_save:
                return ""
        else:
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
            ):
                return ""
            with path.open("rb") as stream:
                _verify_open(stream.fileno(), path)
                if not os.path.samestat(info, os.fstat(stream.fileno())) or (
                    stream.read(16) == b"SQLite format 3\x00"
                ):
                    return ""
    except (OSError, DataFolderStartupError):
        return ""
    return (
        f"To reset, close all BeatNeat programs and delete only the choice file {path} "
        "so BeatNeat checks again and may choose automatically."
    )


def _invalid_choice(path: Path) -> DataFolderStartupError:
    if hint := choice_reset_hint(path):
        return DataFolderStartupError(f"BeatNeat cannot verify the library choice. {hint}")
    return DataFolderStartupError(
        f"BeatNeat cannot verify the library choice at {path}. Check that it is a plain file."
    )


def read_library_choice(path: Path, legacy: Path, current: Path) -> tuple[Path, str, bytes] | None:
    answer = _parse_choice(path, legacy, current)
    if answer is None or not answer[1]:
        return answer
    manual = _parse_choice(choice_note(path, answer[2], "picked"), legacy, current, main=path)
    if manual is None:
        return answer
    if manual[1]:
        raise _invalid_choice(path)
    return manual


def _parse_choice(
    path: Path, legacy: Path, current: Path, *, main: Path | None = None
) -> tuple[Path, str, bytes] | None:
    """One bounded, verified parser for the desktop, setup, servers and exported client."""
    try:
        try:
            before = path.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISREG(before.st_mode) and before.st_size <= 64 and before.st_nlink == 1:
            with path.open("rb") as stream:
                _verify_open(stream.fileno(), path)
                if os.path.samestat(before, os.fstat(stream.fileno())):
                    payload = stream.read(65)
                    for tag, folder in ((b"current", current), (b"legacy", legacy)):
                        if payload == tag:
                            return folder, "", payload
                        if payload == tag + b":history":
                            return folder, "one_history", payload
                        for reason in ("one_history", "one_settings"):
                            prefix = tag + b":" + reason.encode("ascii") + b":"
                            nonce = payload.removeprefix(prefix)
                            if (
                                payload.startswith(prefix)
                                and len(nonce) == 32
                                and all(value in b"0123456789abcdef" for value in nonce)
                            ):
                                return folder, reason, payload
    except OSError as exc:
        raise DataFolderStartupError(f"BeatNeat cannot read the library choice at {path}.") from exc
    raise _invalid_choice(main or path)


def ensure_folder_location(path: Path) -> None:
    """Create missing parents and prove where a new file actually lands on Windows."""
    created: list[tuple[Path, os.stat_result]] = []
    try:
        missing = []
        folder = path
        while not _directory(folder):
            if folder == folder.parent:
                raise DataFolderStartupError(f"The folder at {path} is unavailable.")
            missing.append(folder)
            folder = folder.parent
        for folder in reversed(missing):
            try:
                folder.mkdir(mode=0o700)
            except FileExistsError:
                if not _directory(folder):
                    raise
            else:
                created.append((folder, folder.lstat()))
        if _CHECK_FINAL_PATH:
            _probe(path)
    except (OSError, DataFolderStartupError) as exc:
        for folder, identity in reversed(created):
            # Never remove an existing folder, a replacement or another process's files.
            with suppress(OSError):
                if identity.st_ino and os.path.samestat(identity, folder.lstat()):
                    folder.rmdir()
        if isinstance(exc, DataFolderStartupError):
            raise
        raise DataFolderStartupError(f"BeatNeat could not prepare the folder at {path}.") from exc


def _lock_handle(fd: int, *, exclusive: bool) -> None:
    """Lock a single byte beyond EOF. Closing this same handle releases the claim."""
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        class Overlapped(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
        lock.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(Overlapped),
        )
        lock.restype = wintypes.BOOL
        flags = 1 | (2 if exclusive else 0)  # FAIL_IMMEDIATELY, optionally EXCLUSIVE_LOCK
        handle = msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined,unused-ignore]
        if not lock(handle, flags, 0, 1, 0, ctypes.byref(Overlapped())):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        import fcntl

        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(fd, mode | fcntl.LOCK_NB)


@contextmanager
def location_lock(lock: Path, *, exclusive: bool, create: bool = True) -> Iterator[None]:
    """Keep the chosen name stable from before selection through the last database close."""
    if not create and not _directory(lock.parent):
        yield
        return
    ensure_folder_location(lock.parent)
    fd = None
    try:
        try:
            try:
                before = lock.lstat()
            except FileNotFoundError:
                before = None
            if before is not None and (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1):
                raise DataFolderStartupError(f"Unexpected file at {lock}.")
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            _verify_open(fd, lock)
            opened = os.fstat(fd)
            if (
                not stat.S_ISREG(opened.st_mode)
                or opened.st_nlink != 1
                or opened.st_size
                or (before is not None and not os.path.samestat(before, opened))
            ):
                raise DataFolderStartupError(f"Could not verify the library lock at {lock}.")
            _lock_handle(fd, exclusive=exclusive)
            if not os.path.samestat(opened, lock.lstat()):
                raise DataFolderStartupError(f"The library lock at {lock} changed. Try again.")
        except OSError as exc:
            raise DataFolderStartupError(
                f"BeatNeat could not lock the library location at {lock}. "
                "Wait for other changes to finish, then try again."
            ) from exc
        yield
    finally:
        if fd is not None:
            os.close(fd)
