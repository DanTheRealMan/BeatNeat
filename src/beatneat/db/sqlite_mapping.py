"""Map a local SQLite database file into memory for one read (SQLite's ``mmap_size``).

0.8.8 (Analytics): SQLite then reads the pages already in the operating system's file cache in
place instead of copying each one; a full scan of production's inventory (650 MB of cached
pages) took about 0.05 s instead of 0.5 s. 0.8.65 (Review): the whole queue's worker ranges, each
on its own new connection, copied every page they touched while the other workers did the same;
two dozen of them at once spent most of their time there (a range's statement and evidence 1.8 s
instead of 0.2 s mapped on the history library).

Only a database on a local drive is mapped: an I/O error in a mapped file on a network share stops
the process instead of failing the read. A bad block on a local drive does the same, so Review maps
it only in its worker processes: one that ends is replaced by an unmapped read, and the window and
the server go on. The databases have no auto-vacuum, so nothing truncates
the file while it is mapped, and a read transaction holds no page beyond its end.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Final

from sqlalchemy.engine import Connection

from beatneat.application.volume_reachability import linux_mount_locality

MMAP_LIMIT_BYTES: Final = 1 << 40


def local_database(connection: Connection, *, platform: str = sys.platform) -> bool:
    """Whether ``connection``'s main database file is on a local drive (a fixed disk or a RAM
    disk on Windows, a local filesystem on Linux); False when that cannot be told."""

    try:
        rows = connection.exec_driver_sql("PRAGMA database_list").all()
    except Exception:  # a diagnostic read; without it nothing is mapped
        return False
    path = next((str(row[2] or "") for row in rows if row[1] == "main"), "")
    if not path or path.startswith(("\\\\", "//")):
        return False
    if platform == "linux":
        # Use the pathname reported by SQLite's Unix VFS, which resolves symlinks when opening.
        return linux_mount_locality(path) == "local"
    if platform == "win32":
        import ctypes

        drive = os.path.splitdrive(os.path.abspath(path))[0]
        try:
            # DRIVE_FIXED (3) or DRIVE_RAMDISK (6); never DRIVE_REMOTE (4) or removable media.
            kind = int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")) if drive else 0
        except (AttributeError, OSError, ValueError):
            kind = 0
        return kind in {3, 6}
    return True


@contextmanager
def mapped_read(connection: Connection) -> Iterator[bool]:
    """Map ``connection``'s local database file while the block reads, then restore the
    connection's own setting; yields whether the file is mapped. A connection whose setting
    cannot be restored is invalidated, so nothing reuses it mapped. The read's transaction is
    left as it is."""

    previous: int | None = None
    if local_database(connection):
        with suppress(Exception):
            current = int(connection.exec_driver_sql("PRAGMA mmap_size").scalar_one())
            connection.exec_driver_sql(f"PRAGMA mmap_size={MMAP_LIMIT_BYTES}")
            previous = current
    try:
        yield previous is not None
    finally:
        if previous is not None:
            restored = False
            with suppress(Exception):
                restored = (
                    connection.exec_driver_sql(f"PRAGMA mmap_size={previous}").scalar_one()
                    == previous
                )
            if not restored:
                with suppress(Exception):
                    connection.invalidate()
