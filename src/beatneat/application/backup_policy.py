"""Post-commit physical-backup policy shared by desktop and automation interfaces."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory


class BackupPolicyError(RuntimeError):
    """A committed temporary backup could not be released safely."""


def backup_confirmation(write_id: str, retained: bool) -> str:
    """Bind the preview's retention policy without trusting a caller-supplied flag.

    Preserve the established full-backup ID, including previews from older builds.
    A history-only preview has a separate digest over the complete confirmed scope.
    """
    if retained:
        return write_id
    payload = json.dumps(["database_history", write_id], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def full_backups_are_on(session_factory: SessionFactory) -> bool:
    """Whether the saved settings keep every original now, at the end of a write.

    An original goes only when neither the confirmed question nor the current setting keeps it:
    the person can switch full backups on while a confirmed write still waits or runs. Settings
    that cannot be read keep it too.
    """

    from beatneat.db.settings_repository import UserSettingsRepository

    try:
        with session_factory() as session:
            return UserSettingsRepository(session).load().backup_strategy == "full_file"
    except Exception:
        return True


def release_committed_backup(backup_path: Path, backup_root: Path) -> None:
    """Delete one exact committed backup and empty operation folders beneath its root.

    Callers must invoke this only after the media transaction and durable inventory projection
    have both committed. A missing file is an idempotent success.
    """

    root = backup_root.expanduser().resolve(strict=False)
    candidate = backup_path.expanduser().resolve(strict=False)
    if candidate == root or not candidate.is_relative_to(root):
        raise BackupPolicyError("Temporary backup escaped the configured recovery root.")
    if root.is_symlink() or candidate.is_symlink():
        raise BackupPolicyError("Temporary backup cleanup refuses indirect paths.")
    if not candidate.exists():
        return
    if not candidate.is_file():
        raise BackupPolicyError("Temporary backup is not a regular file.")
    candidate.unlink()
    current = candidate.parent
    while current != root and current.is_relative_to(root):
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent
    # Flush the containing directory where supported. Windows may reject directory handles;
    # deletion has still completed and the transaction journal remains authoritative.
    try:
        descriptor = os.open(root, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
