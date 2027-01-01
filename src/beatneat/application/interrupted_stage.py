"""Set aside an interrupted Apply's own incomplete staged copy, never deleting it (0.7.51).

Example: the API server was stopped while Full Auto applied a FLAC file. The journal held only
``INTENT_RECORDED``; the source still held exactly the recorded bytes, the verified backup was
intact, the target did not exist, and the staged copy
``.<target>.<manifest>.stage.flac`` was half written. Startup recovery cannot verify a staged copy
before its ``PREPARED`` checkpoint (there is no recorded result yet), so it closed the Apply
``RECOVERY_REQUIRED``, and every later Apply of the decision, ``history.recovery_attention
.reconcile`` and the next startups left it there.

An Apply records ``PREPARED`` only after the staged copy is complete and verified, and
``PROMOTION_INTENT`` before it renames anything, so a staged copy whose Apply never got past its
intent was never published. When recovery has proved that (the source holds exactly the recorded
bytes, the backup exactly the source's or nothing, the target does not exist) and the copy is
provably the operation's own (``file_recovery._intent_stage_reason``), it is moved here instead of
blocking the record forever: copied into ``<backup root>/interrupted-stage/<operation id>/``,
verified by SHA-256, described by a ``receipt.json`` naming the operation, and only then removed
from the library folder through its opened, re-verified file handle (the way the transaction
services remove their own staged copies). It is never deleted permanently; the copy and the
receipt stay until the user removes them. ``Clear all backups`` and backup retention never select
this folder (it is not a transaction backup directory).

0.7.55: the same folder takes the other incomplete copies an operation interrupted at its intent
can leave (``kind``): an artwork (cover) Apply's staged copy, an Undo's staged copy, an Apply's
partial backup and an Undo's partial safety copy (``application/file_recovery``,
``application/artwork_recovery``).

0.8.67: power can also fail while that copy is moved here. A part of it, or of the receipt, then
has the name. Such a part stays where it is, and the next recovery uses the next free name
(``2-<name>``). Before, the part stopped every later recovery of the operation.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat as stat_module
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

from beatneat import platform_paths
from beatneat.application.filesystem_safety import discard_partial_copy
from beatneat.domain.path_limits import bounded_plain_name
from beatneat.media_reads import read_slot

INTERRUPTED_STAGE_FOLDER = "interrupted-stage"
RECEIPT_NAME = "receipt.json"

FileRemover = Callable[[Path, Callable[[int], bool]], bool]


@dataclass(frozen=True, slots=True)
class InspectedCopy:
    """The file and bytes compared with the original before recovery takes a copy aside."""

    identity: os.stat_result
    sha256_hex: str


@dataclass(frozen=True, slots=True)
class InterruptedStageDisposal:
    """Where an interrupted Apply's staged copy went, as the journal records it."""

    staged: str
    recovery_path: str
    receipt_path: str
    size_bytes: int
    sha256_hex: str
    reason: str
    set_aside_at: str

    def document(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_document(cls, value: object) -> InterruptedStageDisposal:
        if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Interrupted-stage record is malformed.")
        text_fields = ("staged", "recovery_path", "receipt_path", "sha256_hex", "reason")
        if (
            any(not isinstance(value[name], str) or not value[name] for name in text_fields)
            or not isinstance(value["set_aside_at"], str)
            or not isinstance(value["size_bytes"], int)
            or isinstance(value["size_bytes"], bool)
            or value["size_bytes"] < 0
            or len(value["sha256_hex"]) != 64
            or any(character not in "0123456789abcdef" for character in value["sha256_hex"])
        ):
            raise ValueError("Interrupted-stage record values are invalid.")
        return cls(**value)


def interrupted_stage_folder(backup_root: Path, operation_id: str) -> Path:
    """The managed recovery folder of one operation's staged copy."""

    return backup_root / INTERRUPTED_STAGE_FOLDER / operation_id


def recorded_disposal(backup_root: Path, operation_id: str) -> InterruptedStageDisposal | None:
    """The receipt an earlier, interrupted recovery wrote for this operation, if its copy is intact.

    Recovery writes the receipt before it removes the staged copy; when the process stops after
    the removal and before the journal records it, the next recovery finds the copy gone and
    records this receipt instead.
    """

    folder = platform_paths.managed_path(interrupted_stage_folder(backup_root, operation_id))
    try:
        _path, document = read_receipt(folder)
        disposal = InterruptedStageDisposal.from_document((document or {}).get("disposal"))
        # Return the unmodified receipt. Only the named copy's lookup follows the
        # admitted root, still bound to this operation and the exact size and hash.
        recovery_path = platform_paths.managed_path(Path(disposal.recovery_path))
        if recovery_path.parent != folder or _content_digest(recovery_path) != (
            disposal.size_bytes,
            disposal.sha256_hex,
        ):
            return None
    except (OSError, ValueError, AttributeError):
        return None
    return disposal


def read_receipt(folder: Path) -> tuple[Path, dict[str, Any] | None]:
    """The operation's receipt, or the first free name for one when none can be read.

    A receipt that a power loss cut off is no JSON. It stays, and the next name counts.
    """

    for path in _names(folder, RECEIPT_NAME):
        if not path.exists() and not path.is_symlink():
            return path, None
        with suppress(ValueError):
            document = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(document, dict):
                return path, document
    raise AssertionError("unreachable")


def _names(folder: Path, name: str) -> Iterator[Path]:
    """``name`` in ``folder``, then ``2-name``, ``3-name`` and so on, within the name limits."""

    yield folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    for number in count(2):
        yield folder / bounded_plain_name(
            prefix=f"{number}-", stem=stem, suffix=suffix, parent=folder
        )


@read_slot()
def _copy_into(folder: Path, staged: Path, size: int, digest: str) -> Path:
    """The verified copy of ``staged`` in ``folder``: one that is there already, or a new one."""

    # The staged copy's own name without its dot: within every name limit, since 0.7.60
    # bounds the staged name (``domain/path_limits``).
    for path in _names(folder, staged.name.lstrip(".") or "staged-copy"):
        if path.exists() or path.is_symlink():
            if not path.is_symlink() and path.is_file() and _content_digest(path) == (size, digest):
                return path
            continue
        with staged.open("rb") as input_stream, path.open("xb") as output_stream:
            try:
                shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)
                output_stream.flush()
                os.fsync(output_stream.fileno())
            except OSError:
                with suppress(OSError):
                    discard_partial_copy(path, output_stream)
                raise
        if _content_digest(path) != (size, digest):
            raise OSError("The recovery copy does not hold the staged copy's bytes.")
        return path
    raise AssertionError("unreachable")


def set_aside_interrupted_stage(
    *,
    staged: Path,
    backup_root: Path,
    operation_id: str,
    manifest_id: str,
    source: Path,
    reason: str,
    remove: FileRemover,
    kind: str = "staged_copy",
    inspected: InspectedCopy | None = None,
    made_at: Path | None = None,
) -> InterruptedStageDisposal | None:
    """Move one proven staged copy into the managed recovery folder; ``None`` when it cannot.

    The copy is written with ``open("xb")`` (never over another file), verified by size and
    SHA-256 against the staged copy, the receipt is written, and the staged copy is removed only
    through ``remove`` with a verifier that accepts exactly the bytes that were copied. Any
    failure leaves the staged copy where it is (a recovery copy already written stays too).
    0.8.67: a recovery that meets a copy in use waits and goes on from here at the next try. A
    part that an earlier recovery left in the folder stays, and the copy gets the next free name.
    ``made_at``: the place that the receipt names, when a recovery that stopped moved the copy to
    a folder of its own since (0.9.9).
    """

    try:
        metadata = staged.lstat()
        reparse_flag = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if not stat_module.S_ISREG(metadata.st_mode) or (
            getattr(metadata, "st_file_attributes", 0) & reparse_flag
        ):
            return None
        if inspected is None:
            size, digest = _content_digest(staged)
        else:
            if not os.path.samestat(inspected.identity, metadata):
                return None
            size, digest = inspected.identity.st_size, inspected.sha256_hex
        folder = interrupted_stage_folder(backup_root, operation_id)
        folder.mkdir(parents=True, exist_ok=True)
        recovery_path = _copy_into(folder, staged, size, digest)
        receipt_path, earlier = read_receipt(folder)
        disposal = InterruptedStageDisposal(
            staged=str(made_at or staged),
            recovery_path=str(recovery_path),
            receipt_path=str(receipt_path),
            size_bytes=size,
            sha256_hex=digest,
            reason=reason,
            set_aside_at=datetime.now(UTC).isoformat(),
        )
        _write_receipt(
            receipt_path,
            disposal,
            earlier=earlier,
            operation_id=operation_id,
            manifest_id=manifest_id,
            source=source,
            kind=kind,
        )

        def still_ours(descriptor: int) -> bool:
            return os.path.samestat(metadata, os.fstat(descriptor)) and _descriptor_holds(
                descriptor, size, digest
            )

        if not remove(staged, still_ours):
            return None
        if staged.exists() or staged.is_symlink():
            return None
    except (OSError, ValueError) as error:
        from beatneat.application.recovery_availability import check_read

        check_read(error)
        return None
    return disposal


def _write_receipt(
    path: Path,
    disposal: InterruptedStageDisposal,
    *,
    earlier: dict[str, Any] | None,
    operation_id: str,
    manifest_id: str,
    source: Path,
    kind: str = "staged_copy",
) -> None:
    named = {
        "staged_copy": "incomplete staged copy",
        "partial_backup": "incomplete (partial) backup copy",
        "partial_undo_safety": "incomplete (partial) Undo safety copy",
    }.get(kind, "incomplete copy")
    document = {
        "kind": "interrupted_stage",
        "copy_kind": kind,
        "operation_id": operation_id,
        "manifest_id": manifest_id,
        "source": str(source),
        "disposal": disposal.document(),
        "explanation": (
            f"BeatNeat moved this {named} of an interrupted operation (an Apply, a cover "
            "Apply or an Undo) out of its folder. The operation never published it; the file "
            "it started from was unchanged. Remove this folder when it is no longer needed."
        ),
    }
    if earlier is not None:
        previous = InterruptedStageDisposal.from_document(earlier.get("disposal"))
        if (previous.staged, previous.size_bytes, previous.sha256_hex) != (
            disposal.staged,
            disposal.size_bytes,
            disposal.sha256_hex,
        ):
            raise ValueError("Another staged copy was already set aside for this operation.")
        return
    with path.open("x", encoding="utf-8") as stream:
        json.dump(document, stream, indent=2, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


@read_slot()
def _content_digest(path: Path) -> tuple[int, str]:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        before = os.fstat(descriptor)
        if not stat_module.S_ISREG(before.st_mode):
            raise OSError("Not a regular file.")
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        after = os.fstat(descriptor)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("The file changed while it was read.")
        return after.st_size, digest.hexdigest()
    finally:
        os.close(descriptor)


@read_slot()
def _descriptor_holds(descriptor: int, size: int, sha256_hex: str) -> bool:
    before = os.fstat(descriptor)
    os.lseek(descriptor, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    with os.fdopen(descriptor, "rb", closefd=False) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    after = os.fstat(descriptor)
    return (
        (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        and after.st_size == size
        and digest.hexdigest() == sha256_hex
    )
