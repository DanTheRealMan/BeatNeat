"""A delete the storage is still settling is not a failure (0.8.65).

Example (production, 2026-12-06): a Bulk Apply of 48 files renamed its 37th file. The new file
was written and verified, the original's delete was accepted, and the very next look at the old
name still found it: another program had the original open, so the NAS kept the name listed
until that program let go. The Apply said "The authorized source removal did not complete",
its rollback failed too, and the batch stopped. The original was gone moments later.

After a delete the file system accepted, ``settle_removal`` looks again for about five
seconds, waiting a little longer each time:

* the name disappears: ``gone`` (the usual case, at the first look);
* the name is still listed but the file can no longer be opened: ``delete_pending``. The
  delete is accepted and finishes when the other program closes the file, so the caller
  records the removal with a note;
* the name is still listed and the file opens: ``present``. The removal did not complete,
  and the caller fails as it did before.

On Windows the last look opens only the file's attributes, sharing everything. Windows does not
check sharing for such an open, so a file another program holds without sharing still opens
(``present``), while a file whose delete is pending is refused ("access denied" or "delete
pending"). An ordinary open cannot tell the two apart: the C runtime reports both as the same
"permission denied", with no Windows error code.

Nothing is deleted or written here: it only looks.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, Literal, cast

RemovalState = Literal["gone", "delete_pending", "present"]

# The journal's note for a removal recorded while its delete was still pending.
SOURCE_REMOVAL_KEY: Final = "source_removal"
DELETE_PENDING: Final = "delete_pending"

# The waits between looks: 5 seconds in all.
SETTLE_DELAYS: Final = (0.05, 0.10, 0.20, 0.40, 0.75, 1.00, 1.25, 1.25)
# The last look on Windows (see the module); tests switch it to try either look anywhere.
_WINDOWS: Final = os.name == "nt"
# What Windows answers an open of only the attributes with: a pending delete is refused with
# "access denied" (5) or "delete pending" (303); a name gone meanwhile is "not found" (2, 3).
_WINDOWS_PENDING: Final = frozenset({5, 303})
_WINDOWS_GONE: Final = frozenset({2, 3})
_FILE_READ_ATTRIBUTES: Final = 0x80
_FILE_SHARE_ALL: Final = 0x1 | 0x2 | 0x4
_OPEN_EXISTING: Final = 3
_FILE_FLAG_BACKUP_SEMANTICS: Final = 0x02000000


def settle_removal(path: Path, *, present: Callable[[Path], bool] | None = None) -> RemovalState:
    """What became of ``path`` after a delete the file system accepted (see the module).

    ``present`` says whether the name is still listed (default: ``Path.exists``).
    """

    listed = present if present is not None else _listed
    for delay in SETTLE_DELAYS:
        if not listed(path):
            return "gone"
        time.sleep(delay)
    if not listed(path):
        return "gone"
    return _probe(path)


def name_state(path: Path) -> RemovalState:
    """One look at ``path``, without waiting (0.8.65 review): ``gone``, ``delete_pending`` (a
    delete is pending on it) or ``present`` (a file there opens)."""

    return "gone" if not _listed(path) else _probe(path)


def _listed(path: Path) -> bool:
    return path.exists()


def _probe(path: Path) -> RemovalState:
    """Open a name that stayed listed: only a refused open means its delete is pending."""

    if _WINDOWS:
        error = _open_attributes(path)
        if error in _WINDOWS_PENDING:
            return "delete_pending"
        if error in _WINDOWS_GONE:
            return "gone"
        # It opened, held by another program or not; or an answer that proves nothing.
        return "present"
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return "gone"
    except PermissionError:
        return "delete_pending"
    except OSError:
        return "present"
    os.close(descriptor)
    return "present"


def _open_attributes(path: Path) -> int:
    """Windows only: open ``path`` for its attributes, sharing everything, and close it again.
    Returns 0 when it opened, else the Windows error code."""

    import ctypes
    from ctypes import wintypes

    win_dll = cast(Callable[..., Any], vars(ctypes)["WinDLL"])
    get_last_error = cast(Callable[[], int], vars(ctypes)["get_last_error"])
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
    handle = create_file(
        str(path),
        _FILE_READ_ATTRIBUTES,
        _FILE_SHARE_ALL,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return int(get_last_error())
    close_handle(handle)
    return 0


__all__ = [
    "DELETE_PENDING",
    "SETTLE_DELAYS",
    "SOURCE_REMOVAL_KEY",
    "RemovalState",
    "name_state",
    "settle_removal",
]
