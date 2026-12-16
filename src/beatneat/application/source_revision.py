"""One file's exact identity, and whether it changed since it was read (0.8.63).

Reading a file's SHA-256 takes as long as reading the file, so it happens outside the database's
write transaction. :func:`read_source` takes the file's *revision* around that read: its size,
modification time, volume and file id, and change time (Python's Windows ``st_ctime`` is the
creation time, so the change time is read from a handle there). A writer that puts the size and the
modification time back still changes the change time, and a replaced file has another file id.
:func:`require_unchanged` compares the revision again, cheaply, inside the transaction: at its
start, under the write lock, and just before it commits.

Review's approval batches (``automation/approval_batch``) and the give-back of approvals
(``automation/rolled_back_approval_operations``) share it. Nothing here writes a file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from beatneat.application.filesystem_safety import windows_file_change_time
from beatneat.application.metadata_mutation import (
    capture_source_identity,
    checked_source_status,
)

type Revision = tuple[int, int, int, int, int]


class SourceChangedError(ValueError):
    """The file is not the one that was read."""


def _identity(status: os.stat_result) -> tuple[int, int, int, int]:
    return status.st_size, status.st_mtime_ns, status.st_dev, status.st_ino


def _descriptor_revision(status: os.stat_result, descriptor: int) -> Revision:
    opened = os.fstat(descriptor)
    if _identity(status) != _identity(opened):
        raise SourceChangedError("The file changed while it was read.")
    changed_at = windows_file_change_time(descriptor) if os.name == "nt" else opened.st_ctime_ns
    return (*_identity(opened), changed_at)


def opened_source_revision(path: Path, descriptor: int) -> Revision:
    """Confirm a retained read handle still describes the file at the guarded path."""

    return _descriptor_revision(checked_source_status(path), descriptor)


def source_revision(path: Path) -> Revision:
    """The size, modification time, volume, file id and change time of a regular file (no link
    on the way); the file's content is not read."""

    status = checked_source_status(path)
    if os.name != "nt":
        return (*_identity(status), status.st_ctime_ns)
    descriptor = os.open(path, os.O_RDONLY | os.O_BINARY)
    try:
        return _descriptor_revision(status, descriptor)
    finally:
        os.close(descriptor)


@dataclass(frozen=True, slots=True)
class SourceRead:
    """A file as it was read: its path, its revision and the SHA-256 of its bytes."""

    path: Path
    revision: Revision
    sha256: str

    @property
    def size_bytes(self) -> int:
        return self.revision[0]

    @property
    def modified_time_ns(self) -> int:
        return self.revision[1]

    @property
    def file_id(self) -> str:
        """The file itself, whatever its name: its volume and file id."""

        return f"{self.revision[2]}:{self.revision[3]}"

    def document(self) -> dict[str, Any]:
        return {
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "sha256": self.sha256,
            "file_id": self.file_id,
        }


def read_source(path: Path) -> SourceRead:
    """Read a file's SHA-256; :class:`SourceChangedError` when it changed meanwhile."""

    revision = source_revision(path)
    identity = capture_source_identity(path)
    if (
        source_revision(path) != revision
        or (identity.size_bytes, identity.modified_time_ns) != revision[:2]
    ):
        raise SourceChangedError("The file changed while it was read.")
    return SourceRead(path=path, revision=revision, sha256=identity.sha256_hex)


def require_unchanged(source: SourceRead) -> None:
    """:class:`SourceChangedError` unless the file is still exactly the one that was read."""

    if source_revision(source.path) != source.revision:
        raise SourceChangedError("The file changed since it was read.")


__all__ = [
    "Revision",
    "SourceChangedError",
    "SourceRead",
    "opened_source_revision",
    "read_source",
    "require_unchanged",
    "source_revision",
]
