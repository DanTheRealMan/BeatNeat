"""Bring the selected library's earlier Plex history into its data folder once.

The store uses SQLite's rollback journal. Copy only a closed, self-contained file.
The previous program can still use the original. Never merge plays between families.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
from contextlib import suppress
from pathlib import Path

from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysStore, verified_plays_copy
from beatneat.file_locations import DataFolderStartupError, _verify_open, location_lock
from beatneat.platform_paths import AppPaths

# One library is admitted for the life of the process. Remember a deferred copy
# only for that library so a later read cannot seed an empty replacement first.
_deferred: AppPaths | None = None


def require_idle(path: Path) -> None:
    """A live or unclean database must not be split from its journals."""
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise DataFolderStartupError(
            "The Plex plays file has unfinished work. Close the other programs and try again."
        )


def _unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        os.path.samestat(before, after)
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and after.st_nlink == 1
    )


def _candidate(paths: AppPaths) -> os.stat_result | None:
    source = paths.cache_dir / STORE_NAME
    if os.path.lexists(paths.data_dir / STORE_NAME):
        return None
    try:
        before = source.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or source.resolve(strict=True) != source
        or paths.data_dir.resolve(strict=True) != paths.data_dir
        or os.path.lexists(paths.data_dir / ".beatneat-library.json")
        or not paths.database_path.is_file()
        or PlexPlaysStore(paths.data_dir).set_aside_copy() is not None
    ):
        return None
    return before


def expected_plays_bytes(paths: AppPaths) -> int:
    """A pending move can offer its backup before the ordinary first start."""
    candidate = _candidate(paths)
    return candidate.st_size if candidate else 0


def _proof(nonce: str, identity: os.stat_result) -> bytes:
    return f"{nonce}:{identity.st_dev}:{identity.st_ino}".encode("ascii")


def _still_a_copy(fd: int, source: Path) -> bool:
    """An interrupted write can leave any prefix of the old store, including zero bytes."""
    staged = os.fstat(fd)
    before = source.lstat()
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or source.resolve(strict=True) != source
        or staged.st_size > before.st_size
    ):
        return False
    require_idle(source)
    with source.open("rb") as reader:
        _verify_open(reader.fileno(), source)
        if not _unchanged(before, os.fstat(reader.fileno())):
            return False
        remaining = staged.st_size
        while remaining:
            block = os.read(fd, min(remaining, 1024 * 1024))
            if not block or block != reader.read(len(block)):
                return False
            remaining -= len(block)
        return _unchanged(staged, os.fstat(fd)) and _unchanged(before, source.lstat())


def _clear_note(note: Path, stamp: os.stat_result, payload: bytes) -> None:
    def unchanged(fd: int) -> bool:
        return _unchanged(stamp, os.fstat(fd)) and os.read(fd, 129) == payload

    remove_verified_file_by_handle(note, unchanged)


def _clear_interrupted(paths: AppPaths, note: Path) -> None:
    """Retire one recorded stage, never a directory of matching names."""
    try:
        stamp = note.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(stamp.st_mode) or stamp.st_nlink != 1 or stamp.st_size > 128:
        return
    with note.open("rb") as stream:
        _verify_open(stream.fileno(), note)
        if not _unchanged(stamp, os.fstat(stream.fileno())):
            return
        payload = stream.read(129)
    match = re.fullmatch(rb"([0-9a-f]{32}):[0-9]+:[0-9]+", payload)
    if not match:
        return
    nonce = match[1].decode("ascii")
    stage = paths.data_dir / f".beatneat-plays-{nonce}"

    def owned(fd: int) -> bool:
        opened = os.fstat(fd)
        if (
            not opened.st_ino
            or _proof(nonce, opened) != payload
            or not _unchanged(stamp, note.lstat())
        ):
            return False
        if opened.st_nlink == 2:
            # The no-replace fallback had published the store but hadn't dropped this name.
            return os.path.samestat(opened, (paths.data_dir / STORE_NAME).lstat())
        return opened.st_nlink == 1 and _still_a_copy(fd, paths.cache_dir / STORE_NAME)

    remove_verified_file_by_handle(stage, owned)
    _clear_note(note, stamp, payload)


def _import(paths: AppPaths) -> None:
    note = paths.data_dir / ".beatneat-plays.pending"
    if not os.path.lexists(note) and _candidate(paths) is None:
        return
    if paths.data_dir.resolve(strict=True) != paths.data_dir:
        return
    # A second desktop or server must never mistake a live copy for an abandoned one.
    with location_lock(note.with_suffix(".lock"), exclusive=True):
        _clear_interrupted(paths, note)
        _copy(paths, note)


def _copy(paths: AppPaths, note: Path) -> None:
    from beatneat.application.data_cutover_state import sync_directory
    from beatneat.data_folders import _staged_file
    from beatneat.installer.layout import move_without_replace

    before = _candidate(paths)
    if before is None:
        return
    source = paths.cache_dir / STORE_NAME
    target = paths.data_dir / STORE_NAME
    require_idle(source)
    require_idle(target)
    nonce = os.urandom(16).hex()
    stage = target.with_name(f".beatneat-plays-{nonce}")
    identity = stamp = None
    try:
        with source.open("rb") as reader:
            _verify_open(reader.fileno(), source)
            if not _unchanged(before, os.fstat(reader.fileno())):
                raise OSError("The Plex plays file changed before copying.")
            fd = os.open(stage, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            with os.fdopen(fd, "w+b") as writer:
                identity = os.fstat(fd)
                _verify_open(fd, stage)
                # Establish ownership before the first byte of saved plays reaches the stage.
                with _staged_file(note, _proof(nonce, identity)) as prepared:
                    stamp = prepared.lstat()
                    move_without_replace(prepared, note)
                    if not _unchanged(stamp, note.lstat()):
                        raise OSError("The receipt for the Plex plays copy changed.")
                sync_directory(target.parent)
                digest = hashlib.sha256()
                while block := reader.read(1024 * 1024):
                    writer.write(block)
                    digest.update(block)
                writer.flush()
                os.fsync(fd)
                writer.seek(0)
                if hashlib.file_digest(writer, "sha256").digest() != digest.digest():
                    raise OSError("The copy of the Plex plays did not verify.")
        staged = stage.lstat()
        if not os.path.samestat(identity, staged) or staged.st_size != before.st_size:
            raise OSError("The copy of the Plex plays changed.")
        if not verified_plays_copy(stage):
            return
        from beatneat.installer.mood_models import publish_directory

        require_idle(source)
        require_idle(target)
        if not _unchanged(before, source.lstat()) or not _unchanged(staged, stage.lstat()):
            raise OSError("The Plex plays changed during copying.")
        # The mover's no-replace rename works for files too. Another start can win.
        try:
            publish_directory(stage, target)
        except AttributeError:
            # Older POSIX libraries without renameat2 or renamex_np.
            os.link(stage, target)
        sync_directory(target.parent)
    finally:
        with suppress(OSError, DataFolderStartupError):
            if identity is not None:
                remove_verified_file_by_handle(
                    stage, lambda fd: os.path.samestat(identity, os.fstat(fd))
                )
                if stamp is not None:
                    _clear_note(note, stamp, _proof(nonce, identity))


def import_legacy_plays(paths: AppPaths, *, before_move: bool = False) -> None:
    """A first start can continue without plays. A move must not strand a busy store."""
    global _deferred
    try:
        _import(paths)
    except (OSError, ValueError, DataFolderStartupError) as exc:
        if before_move:
            from beatneat.application.data_move import (
                TemporaryMoveError,
                _drive_full,
                _space_status,
            )

            if _drive_full(exc):
                size = expected_plays_bytes(paths)
                raise TemporaryMoveError(
                    f"{_space_status(paths.data_dir)} Copying your Plex plays needs "
                    f"{size:,} bytes plus room for the file system. Nothing was moved. "
                    "Free some space on that drive."
                ) from None
            raise TemporaryMoveError(
                "BeatNeat couldn't copy your Plex plays. Close any program using the file "
                "and try again."
            ) from exc
        _deferred = paths
        logging.getLogger(__name__).warning(
            "Could not bring the previous Plex plays into the library."
        )
    else:
        if _deferred == paths:
            _deferred = None


def ready_to_create(data_dir: Path) -> bool:
    """Only a writer retries a deferred import. Status checks stay read-only."""
    pending = _deferred
    if pending is None or pending.data_dir != data_dir:
        return True
    import_legacy_plays(pending)
    return _deferred != pending
