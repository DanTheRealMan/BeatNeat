"""Native POSIX moves that refuse an occupied destination."""

from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path

NO_EXCLUSIVE_MOVE = frozenset({errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL})


def move_posix(
    staged: Path,
    destination: Path,
    platform: str,
    *,
    src_dir_fd: int | None = None,
    dst_dir_fd: int | None = None,
) -> None:
    """Move a file or directory atomically, or report that the primitive is unavailable."""
    if platform not in {"linux", "darwin"}:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), destination)
    if src_dir_fd is not None or dst_dir_fd is not None:
        if src_dir_fd is None or dst_dir_fd is None or min(src_dir_fd, dst_dir_fd) < 0:
            raise ValueError("A relative move needs both open directories.")
        if any(len(path.parts) != 1 or path.name in {"", ".."} for path in (staged, destination)):
            raise ValueError("A relative move needs single file names.")
    native = ctypes.CDLL(None, use_errno=True)
    source, target = os.fsencode(staged), os.fsencode(destination)
    if b"\0" in source or b"\0" in target:
        raise ValueError("A path contains a null character.")
    try:
        if platform == "linux":
            at_fdcwd, rename_noreplace = -100, 1
            result = native.renameat2(
                at_fdcwd if src_dir_fd is None else src_dir_fd,
                source,
                at_fdcwd if dst_dir_fd is None else dst_dir_fd,
                target,
                rename_noreplace,
            )
        else:
            rename_excl = 4
            if src_dir_fd is None:
                result = native.renamex_np(source, target, rename_excl)
            else:
                result = native.renameatx_np(src_dir_fd, source, dst_dir_fd, target, rename_excl)
    except AttributeError as error:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), destination) from error
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)
