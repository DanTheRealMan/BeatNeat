"""Remember unfinished Back up first copies. A name alone never authorizes cleanup."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application.data_move import _directory, _stamp, _write
from beatneat.application.duplicate_recycle import is_network_path, send2trash
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.file_locations import DataFolderStartupError as MoveError
from beatneat.installer.mood_models import publish_directory

if TYPE_CHECKING:
    from beatneat.application.data_move import FileStamp, MovePlan

_PREFIX = ".beatneat-pending-copy-"
_MARKER = ".beatneat-copy-id"
_STAGE = ".beatneat-incomplete-"
_RETIRING = ".beatneat-recycling-"
_CHANGED = "The incomplete backup changed or could not be checked. Review it again."
_RECEIPT_LIMIT = 32_768


@dataclass(frozen=True, slots=True)
class PendingCopy:
    receipt: Path
    stamp: FileStamp
    content: bytes


@dataclass(frozen=True, slots=True)
class ReviewedCopy:
    note: PendingCopy
    path: Path
    size: int
    count: int
    digest: bytes

    @property
    def receipt(self) -> Path:
        return self.note.receipt


def remember(plan: MovePlan, stage: Path, nonce: str) -> PendingCopy:
    """Write both proofs before the first byte of a backup can be left behind."""
    receipt = plan.source / f"{_PREFIX}{nonce}.json"
    content = json.dumps(
        {
            "source": plan.source_id,
            "folder": _directory(stage),
            "parent": str(stage.parent),
            "parent_id": _directory(stage.parent),
            "nonce": nonce,
        },
        sort_keys=True,
    ).encode()
    if len(content) > _RECEIPT_LIMIT:
        raise MoveError("Choose a backup folder with a shorter path.")
    _write(stage / _MARKER, hashlib.sha256(content).hexdigest().encode())
    from beatneat.application.data_move_backup import library_note_space

    with library_note_space(plan.source, len(content)):
        _write(receipt, content)
    return PendingCopy(receipt, _stamp(receipt), content)


def forget(note: PendingCopy) -> None:
    """Retire only our own note after publishing or recycling its directory."""
    with suppress(OSError, MoveError):
        if _stamp(note.receipt) != note.stamp:
            return
        original = note.receipt.lstat()
        if os.name == "nt":
            remove_verified_file_by_handle(
                note.receipt,
                lambda fd: (
                    os.path.samestat(original, os.fstat(fd))
                    and os.read(fd, _RECEIPT_LIMIT + 1) == note.content
                ),
            )
        elif note.receipt.read_bytes() == note.content and _stamp(note.receipt) == note.stamp:
            note.receipt.unlink()


def has_pending(root: Path) -> bool:
    """No backup drive or file contents are consulted to place the review button."""
    return any(root.glob(f"{_PREFIX}*.json"))


def _local_folder(folder: Path) -> tuple[int, int]:
    if not folder.is_absolute() or ".." in folder.parts or is_network_path(folder):
        raise MoveError(_CHANGED)
    for path in reversed((folder, *folder.parents)):
        _directory(path)
        if getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise MoveError(_CHANGED)
    if folder.resolve(strict=True) != folder:
        raise MoveError(_CHANGED)
    return _directory(folder)


def _regular(path: Path, limit: int) -> tuple[FileStamp, bytes]:
    stamp = _stamp(path)
    if stamp[2] > limit:
        raise MoveError(_CHANGED)
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
        if len(content) != stamp[2] or not os.path.samestat(
            path.lstat(), os.fstat(stream.fileno())
        ):
            raise MoveError(_CHANGED)
    if _stamp(path) != stamp:
        raise MoveError(_CHANGED)
    return stamp, content


def _allowed(root: Path, relative: Path) -> bool:
    """A killed SQLite backup may still have its unique temporary name."""
    if relative.as_posix() in {_MARKER, "inventory.sqlite3"}:
        return True
    if re.fullmatch(
        r"\.inventory\.sqlite3\.[0-9a-f]{32}\.tmp(?:-journal|-wal|-shm)?", relative.as_posix()
    ):
        return True
    if re.fullmatch(
        r"database-backup-receipts/backup-[0-9TZ]+-[0-9a-f]{32}\.json", relative.as_posix()
    ):
        return True
    from beatneat.application.data_cutover_copy import _DURABLE_DIRECTORIES, _DURABLE_FILES
    from beatneat.application.data_move_backup import _EXTRA_STATE

    if relative.parts[0] not in _DURABLE_DIRECTORIES | _DURABLE_FILES | _EXTRA_STATE:
        return False
    source = root / relative
    if source.resolve(strict=True) != source:
        return False
    _stamp(source)
    return True


def _fingerprint(root: Path, stage: Path) -> tuple[int, int, bytes]:
    digest = hashlib.sha256()
    total = count = 0
    todo = [stage]
    while todo:
        folder = todo.pop()
        for entry in sorted(folder.iterdir()):
            relative = entry.relative_to(stage)
            info = entry.lstat()
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise MoveError(_CHANGED)
            digest.update(os.fsencode(relative) + b"\0")
            if stat.S_ISDIR(info.st_mode):
                if relative.as_posix() != "database-backup-receipts":
                    _local_folder(root / relative)
                digest.update(repr(_directory(entry)).encode())
                todo.append(entry)
                continue
            if not _allowed(root, relative):
                raise MoveError(_CHANGED)
            stamp = _stamp(entry)
            with entry.open("rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise MoveError(_CHANGED)
                digest.update(hashlib.file_digest(stream, "sha256").digest())
            if _stamp(entry) != stamp:
                raise MoveError(_CHANGED)
            digest.update(repr(stamp).encode())
            count += 1
            total += stamp[2]
    return total, count, digest.digest()


def _inspect(receipt: Path) -> ReviewedCopy:
    root = receipt.parent
    nonce = receipt.stem.removeprefix(_PREFIX)
    if not re.fullmatch("[0-9a-f]{32}", nonce) or receipt.name != f"{_PREFIX}{nonce}.json":
        raise MoveError(_CHANGED)
    note = PendingCopy(receipt, *_regular(receipt, _RECEIPT_LIMIT))
    data = json.loads(note.content)
    if (
        not isinstance(data, dict)
        or data["nonce"] != nonce
        or data["source"] != list(_directory(root))
    ):
        raise MoveError(_CHANGED)
    parent = Path(data["parent"])
    if list(_local_folder(parent)) != data["parent_id"] or parent.is_relative_to(root):
        raise MoveError(_CHANGED)
    stage = parent / f"{_STAGE}{nonce}"
    retiring = parent / f"{_RETIRING}{nonce}"
    if os.path.lexists(retiring):
        if os.path.lexists(stage):
            raise MoveError(_CHANGED)
        stage = retiring
    if stage in root.parents or list(_local_folder(stage)) != data["folder"]:
        raise MoveError(_CHANGED)
    expected = hashlib.sha256(note.content).hexdigest().encode()
    if _regular(stage / _MARKER, len(expected))[1] != expected:
        raise MoveError(_CHANGED)
    result = ReviewedCopy(note, stage, *_fingerprint(root, stage))
    if list(_directory(stage)) != data["folder"] or _stamp(receipt) != note.stamp:
        raise MoveError(_CHANGED)
    return result


def review(root: Path) -> tuple[ReviewedCopy, ...]:
    """Only offer copies with both original identities and a complete readable tree."""
    result = []
    for receipt in sorted(root.glob(f"{_PREFIX}*.json")):
        with suppress(MoveError, OSError, ValueError, TypeError, KeyError, RecursionError):
            result.append(_inspect(receipt))
    return tuple(result)


def recycle(copy: ReviewedCopy) -> None:
    """A fresh review is required for any change. There is no permanent delete fallback."""
    stage = copy.path
    nonce = copy.receipt.stem.removeprefix(_PREFIX)
    retiring = stage.with_name(f"{_RETIRING}{nonce}")
    moved = False
    try:
        if _inspect(copy.receipt) != copy:
            raise MoveError(_CHANGED)
        if stage != retiring:
            publish_directory(stage, retiring)
            moved = True
        if _inspect(copy.receipt) != replace(copy, path=retiring):
            raise MoveError(_CHANGED)
        send2trash(str(retiring))
    except Exception as error:
        if moved:
            with suppress(OSError, MoveError, ValueError, KeyError):
                if list(_directory(retiring)) == json.loads(copy.note.content)["folder"]:
                    publish_directory(retiring, stage)
        raise MoveError(
            "BeatNeat couldn't send this incomplete backup to the Recycle Bin. "
            "Check the folder and review it again."
        ) from error
    forget(copy.note)
