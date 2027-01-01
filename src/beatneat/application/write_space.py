"""Recognise full drives and explain a refused write without exposing private paths."""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import PurePath

from beatneat.db import sqlite_library
from beatneat.domain.byte_sizes import size_text


class UnfinishedCopy(OSError):
    """A full drive stopped a new copy, and something is still at its name. BeatNeat can't prove
    that this is the empty file it made, so it stays and the message names it."""

    def __init__(self, path: PurePath, error: OSError) -> None:
        super().__init__(error.errno or errno.ENOSPC, error.strerror or "The drive is full")
        self.path = path

    def __str__(self) -> str:
        return " ".join(filter(None, (f"{super().__str__()}.", self.sentence())))

    def sentence(self) -> str:
        """Nothing once the file is gone: a settlement can prove more than the failed copy did."""
        try:
            os.lstat(self.path)
        except (FileNotFoundError, NotADirectoryError):
            return ""
        except OSError:
            pass  # the drive doesn't answer now, so the file may still be there
        return f'An unfinished file may be left at "{self.path}". Check it before you delete it.'


def _causes(error: BaseException) -> Iterator[BaseException]:
    cause: BaseException | None = error
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        yield cause
        # A settled move can deliberately suppress the original error after a rename.
        # In that case its advice already describes where the library is now.
        cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)


def unfinished_copy(error: BaseException) -> str:
    """The sentence about a file that stayed after a full drive, or nothing."""
    for cause in _causes(error):
        if isinstance(cause, UnfinishedCopy):
            return cause.sentence()
    return ""


def drive_full(error: BaseException) -> bool:
    """Follow OS failures through staging, including a tag library's implicit exception chain."""
    for cause in _causes(error):
        if isinstance(cause, OSError) and (
            cause.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", -1)}
            or getattr(cause, "winerror", None) in {39, 112}
        ):
            return True
        if isinstance(cause, sqlite_library.error_types()):
            code = getattr(cause, "sqlite_errorcode", None)
            if isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_FULL:
                return True
            if code is None and str(cause).casefold() == "database or disk is full":
                return True
    return False


def free_bytes(folder: PurePath) -> int | None:
    """Measure again after the refusal. An earlier estimate may no longer hold."""
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def space_status(
    folder: PurePath,
    needed: int | None = None,
    *,
    backup: bool = False,
    error: BaseException | None = None,
) -> str:
    """Only for a copy that stopped before publication. Never name a share or a staging path,
    except for a file that had to stay (``error``: ``UnfinishedCopy``)."""
    drive = folder.drive
    if len(drive) == 2 and drive[1] == ":" and drive[0].isascii() and drive[0].isalpha():
        where = f"Drive {drive} is full."
    elif backup:
        where = "The drive for the backup folder is full."
    else:
        where = "The drive for the destination folder is full."
    parts = [where]
    if needed is not None:
        parts.append(f"This copy needs at least {size_text(needed)}.")
    free = free_bytes(folder)
    if free is None:
        parts.append("BeatNeat couldn't check the free space.")
    else:
        parts.append(f"{size_text(free)} free.")
    parts.append("Nothing changed.")
    if error is not None and (left := unfinished_copy(error)):
        parts.append(left)
    return " ".join(parts)
