"""Truncated-frame receipts a stop left open: settle them, and let the Library follow (0.8.64).

The truncated-frame trim (``application/truncated_frame_repair``) writes its receipt as
``pending`` before anything moves and finishes it after the swap (migration 0165). Its Undo does
the same with ``undo_pending``. A stop in the middle leaves the receipt open. Two callers settle
it, both from the receipt's own evidence (:func:`~beatneat.application.truncated_frame_repair
.resolve_pending_trim` and ``resolve_pending_undo``):

* start-up recovery ("Recover interrupted work", the desktop and the servers):
  :func:`recover_pending_frame_trims`;
* Undo of that repair (``AutomationService.undo_truncated_frame_repair``), and a swap refused in
  the middle.

**One intent per file.** :func:`active_intent` lets one trim, Undo or settling of a file run at a
time in this process (no other process writes while this one holds the writer lease), and the
database allows one open receipt per file. A receipt whose swap still runs is never settled. A
swap at the name belongs to one receipt: when the journal says another finished repair made it,
a trim that can't show it moved the original aside is rolled back.

**The projection.** A settled receipt owes its projection (``projection_pending``) from the same
transaction that settles it until :func:`complete_receipt` is done, so a stop in between is
retried at the next start:

1. the bytes at the name are proven to be the ones the receipt names, through one open file whose
   identity is the name's (``proven_identity``). Another file can have the same size and time, so
   each step below that relies on the proof first checks that the name still holds that very file
   (its device and file number: ``still_proven``);
2. the Library row follows the file (its size and time; evidence, decisions and identification
   runs stay) only when it still knows the file as the receipt recorded it (before the repair,
   or before its Undo), and the file is audited again, told which file was proven. A file with
   no Library row (not scanned, outside the Library folders, another spelling of its name), or
   whose row knows another snapshot (a touched file; a folder no scan visits any more), is
   audited in memory the same way, nothing is saved, and the row is left to the scan. The audit
   counts only when it judged the file through every read it needed (``fully_judged``);
3. the original a finished trim moved aside is deleted (it was kept until the finish was
   recorded, as the receipt's proof), when the judged file at the name rebuilds it: the repaired
   file with the trimmed bytes, or after an Undo the original;
4. the backup the Backup strategy does not keep is released. A backup kept on purpose closes the
   debt.

**No copy goes without a judged audit** (0.8.64, the sixth review): steps 3 and 4 run only after
step 2 judged the file. Anything else keeps both copies and the debt: an audit that did not
judge the file, or a name that no longer holds the proven file (written again, replaced, gone).
The owner sees the debt in Needs you and can keep both copies (:func:`keep_copies`).

Either copy may be the last full copy of the original. Each release relies on the judged file at
the name, and happens only while that file is proven and held (``held_proof``: on Windows no
other program can change it until the copy is gone). Where files can't be held, both copies stay.
A drive without a lasting file number proves nothing on Windows either. There the backup stays, also
under "Database history only", and the copy beside the song goes once that backup is verified.

An error, a folder or file that can't be reached now, or a copy that can't be looked at or deleted
now leaves the debt for the next start too.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, Literal, cast

from beatneat.application import filesystem_safety
from beatneat.application.backup_policy import BackupPolicyError, release_committed_backup
from beatneat.application.restored_file import kept_copy_notice
from beatneat.application.truncated_frame_repair import (
    HoldNotProvenError,
    PendingTrimResolution,
    ProvenFile,
    held_proof,
    moved_aside,
    proven_identity,
    release_beside_backup,
    release_moved_aside,
    resolve_pending_trim,
    resolve_pending_undo,
    still_proven,
    undo_token,
)
from beatneat.config import UserSettings
from beatneat.db.audio_repair_repository import (
    DONE,
    OPEN_STATES,
    PENDING,
    ROLLED_BACK,
    UNDO_PENDING,
    AudioRepairReceipt,
    AudioRepairRepository,
)
from beatneat.db.engine import SessionFactory
from beatneat.logging import diagnostic_event

_ACTIVE: Final[set[str]] = set()
_ACTIVE_LOCK = threading.Lock()


class SourceBusyError(RuntimeError):
    """A repair or an Undo of this file is still running in this process; nothing was changed."""


class FileInUseError(RuntimeError):
    """Another program has the repaired file open without sharing it, so it can't be read now;
    nothing was changed (0.8.64: Keep both copies)."""


# Keep both copies tries again a few times, briefly, while another program holds the file, then
# refuses (``FileInUseError``).
_KEEP_PROOF_ATTEMPTS: Final = 4


def _source_key(path: Path) -> str:
    """One key for every spelling of the file's name: its folder (by its identity, so a mapped
    drive and its network name are one) and its name."""

    source = Path(os.path.abspath(path.expanduser()))
    folder = os.path.normcase(str(source.parent))
    with suppress(OSError):
        found = source.parent.stat()
        if found.st_ino:
            folder = f"{found.st_dev}:{found.st_ino}"
    return f"{folder}|{os.path.normcase(source.name)}"


@contextmanager
def active_intent(path: Path) -> Iterator[None]:
    """The one trim, Undo or settling of this file that runs now (:class:`SourceBusyError` when
    another does): held from before its receipt is written until its projection is done."""

    key = _source_key(path)
    with _ACTIVE_LOCK:
        if key in _ACTIVE:
            raise SourceBusyError(
                "A repair or an Undo of this file is still running; nothing was changed."
            )
        _ACTIVE.add(key)
    try:
        yield
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.discard(key)


def source_is_busy(path: Path) -> bool:
    key = _source_key(path)
    with _ACTIVE_LOCK:
        return key in _ACTIVE


@dataclass(frozen=True, slots=True)
class BackupRule:
    """What Settings say about a repair's backup: kept for Undo, and the folder it is in."""

    keep: bool
    root: Path | None


def backup_rule(settings: UserSettings) -> BackupRule:
    folder = settings.backup_directory
    return BackupRule(
        keep=True,
        root=Path(folder).expanduser().resolve(strict=False) if folder else None,
    )


@dataclass(frozen=True, slots=True)
class FrameTrimRecovery:
    """What start-up recovery did with the open receipts it found."""

    examined: int = 0
    resolved: int = 0
    unresolved: int = 0


def settle_receipt(
    session_factory: SessionFactory,
    receipt: AudioRepairReceipt,
    rule: BackupRule,
    *,
    put_back_from_copies: bool = False,
    swap_refused: bool = False,
) -> PendingTrimResolution:
    """Settle one open receipt and complete it (the caller holds its :func:`active_intent`). A
    receipt settled meanwhile is reported as it is now."""

    with session_factory() as session:
        repository = AudioRepairRepository(session)
        current = repository.get(receipt.operation_id)
        owner = None if current is None else repository.swap_owner(current)
    if current is None or current.state not in OPEN_STATES:
        undone = current is not None and current.undone_at is not None
        done = current is not None and current.state == DONE
        return PendingTrimResolution(
            "undone" if done and undone else "finished" if done else "rolled_back",
            "This repair was already settled.",
        )
    resolution = (
        resolve_pending_trim(
            current.path,
            operation_id=current.operation_id,
            before_sha256=current.before_sha256,
            after_sha256=current.after_sha256,
            removed_offset=current.removed_offset,
            removed_data=current.removed_data,
            backup_path=current.backup_path,
            put_back_from_copies=put_back_from_copies,
            swap_refused=swap_refused,
            swap_owner=owner,
        )
        if current.state == PENDING
        else resolve_pending_undo(
            current.path,
            operation_id=current.operation_id,
            before_sha256=current.before_sha256,
            after_sha256=current.after_sha256,
            backup_path=current.backup_path,
            put_back_from_copies=put_back_from_copies,
            swap_refused=swap_refused,
        )
    )
    if resolution.outcome == "unresolved":
        return resolution
    with session_factory.begin() as session:
        repository = AudioRepairRepository(session)
        if resolution.outcome == "finished":
            repository.finish(current.operation_id)
        elif resolution.outcome == "rolled_back":
            # Without the original at its name there is nothing to project, and the backup is the
            # only copy of the bytes the trim read: it stays.
            repository.roll_back(current.operation_id, project=resolution.original_at_name)
        elif resolution.outcome == "undone":
            repository.finish_undo(current.operation_id)
        else:
            repository.cancel_undo(current.operation_id)
    with suppress(Exception):  # owed: the next start retries it
        complete_receipt(session_factory, current.operation_id, rule)
    return resolution


# What a projection did: an audit judged the file (the row follows it and the audit was recorded,
# or it has no row, or one that knows another snapshot, and was judged in memory); the audit did
# not judge the file yet; the name no longer holds the proven file.
Projection = Literal["judged", "audit_pending", "changed"]


def complete_receipt(session_factory: SessionFactory, operation_id: str, rule: BackupRule) -> bool:
    """Do what a settled receipt owes (see the module). True when nothing is owed any more;
    False when it is still owed, with both copies kept (the folder can't be reached, no audit
    judged the file, the name no longer holds the proven file). Any other error leaves it owed
    too (a file or copy that can't be read or deleted now is one)."""

    with session_factory() as session:
        receipt = AudioRepairRepository(session).get(operation_id)
    if receipt is None or not receipt.projection_pending:
        return True
    if not receipt.path.parent.is_dir():
        return False
    undone = receipt.state == DONE and receipt.undone_at is not None
    restored = undone or receipt.state == ROLLED_BACK
    at_name = receipt.before_sha256 if restored else receipt.after_sha256
    identity = proven_identity(receipt.path, at_name)
    if identity is None:
        # The name no longer holds this receipt's file (written again, replaced, gone): no audit
        # can judge it, so both copies stay, and the debt waits for the owner's choice.
        diagnostic_event("frame_trim_copies_kept", reason="not_proven")
        return False
    # Both sides are this receipt's own bytes: after an Undo the row may still know the original
    # (its projection of the repair was owed), or the repaired file.
    priors = (
        (receipt.before_size, receipt.before_modified_time_ns),
        (receipt.after_size, receipt.after_modified_time_ns),
    )
    if _project(session_factory, receipt.path, identity, priors) != "judged":
        return False
    if receipt.state == DONE and not _release_moved_aside(
        receipt, identity, at_name, undone=undone
    ):
        return False
    backup = receipt.backup_path
    if backup is not None and (restored or not rule.keep) and rule.root is not None:
        # It may be the last full copy of the original: it goes only while the file at the name
        # is proven and held. Where files can't be held, it stays.
        if not filesystem_safety.files_can_be_held():
            diagnostic_event("frame_trim_copies_kept", reason="cannot_hold")
        else:
            try:
                with held_proof(receipt.path, at_name, identity) as held:
                    if held is None or not release_committed_backup(
                        backup, rule.root, still=partial(still_proven, receipt.path, held)
                    ):
                        return False
            except BackupPolicyError:
                pass  # kept on purpose: the policy refuses to delete it
            except HoldNotProvenError:
                # A later start would find the same drive. The backup stays, and nothing is owed.
                diagnostic_event("frame_trim_copies_kept", reason="cannot_hold")
            else:
                backup = None if not backup.exists() else backup
    with session_factory.begin() as session:
        AudioRepairRepository(session).projected(operation_id, backup_path=backup)
    return True


def _release_moved_aside(
    receipt: AudioRepairReceipt, identity: ProvenFile, at_name: str, *, undone: bool
) -> bool:
    """Delete the original a finished trim moved aside (only after an audit judged the file at
    the name) when that file rebuilds the original: after an Undo it is the original; else the
    repaired file, with the trimmed bytes. It is proven again and held while the original goes.
    Otherwise the moved-aside original stays: a file that is no longer the proven one, a receipt
    without the trimmed bytes, or a system that can't hold files (0.8.64, the sixth review: no
    other copy stands in for the judged file)."""

    if not filesystem_safety.files_can_be_held():
        diagnostic_event("frame_trim_copies_kept", reason="cannot_hold")
        return True
    if not (undone or (receipt.removed_data is not None and receipt.removed_offset is not None)):
        diagnostic_event("frame_trim_moved_aside_kept", reason="no_trimmed_bytes")
        return True
    try:
        with held_proof(receipt.path, at_name, identity) as held:
            if held is None:
                diagnostic_event("frame_trim_moved_aside_kept", reason="not_proven")
                return False
            _delete_moved_aside(receipt, held)
    except HoldNotProvenError:
        if receipt.backup_path is not None:
            release_beside_backup(
                receipt.path, receipt.operation_id, receipt.before_sha256, receipt.backup_path
            )
    return True


def _delete_moved_aside(receipt: AudioRepairReceipt, held: ProvenFile) -> None:
    if not release_moved_aside(
        receipt.path, receipt.operation_id, receipt.before_sha256, keep=held
    ):
        diagnostic_event("frame_trim_moved_aside_kept", reason="other_file")


def kept_copies_notice(receipt: AudioRepairReceipt, rule: BackupRule) -> dict[str, str]:
    """What the person is told about the copies that had to stay, as a part of the result.

    A backup that the settings keep for Undo is no news. Activity names its place in any case."""

    undone = receipt.undone_at is not None
    data = (
        (receipt.before_size, receipt.before_sha256)
        if undone
        else (receipt.after_size, receipt.after_sha256)
    )
    beside = moved_aside(receipt.path, undo_token(receipt.operation_id))
    kept = [(beside, "its copy of the repaired song")] if os.path.lexists(beside) else []
    if receipt.backup_path is not None and (undone or not rule.keep):
        kept.append((receipt.backup_path, "the original"))
    texts = [kept_copy_notice(receipt.path, data, copy, what=what) for copy, what in kept]
    return {"notice": " ".join(texts)} if texts else {}


def _project(
    session_factory: SessionFactory,
    path: Path,
    identity: ProvenFile,
    priors: tuple[tuple[int, int | None], ...],
) -> Projection:
    """Move the file's Library row to ``identity`` (its proven size and time), keeping its
    evidence, when the row still knows it as one of ``priors``, and audit it (see
    :data:`Projection`). A file with no row, or a row that knows another snapshot, is audited
    in memory and the row is left to the scan. The name must still hold the proven file before
    the row changes, before the audit and after it."""

    from beatneat.application.audio_integrity import AudioIntegrityAuditService
    from beatneat.db.identification_repository import IdentificationWorkRepository
    from beatneat.db.repositories import InventoryRepository

    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        record = inventory.get_by_path(path)
        if not still_proven(path, identity):
            return "changed"
        known = None if record is None else (record.size_bytes, record.modified_time_ns)
        in_memory = record is None or (known != identity and known not in priors)
        if record is not None and not in_memory and known != identity:
            projected = inventory.project_artwork_source_identity(
                path=path,
                size_bytes=identity[0],
                modified_time_ns=identity[1],
                status="ok",
                previous=(record.size_bytes, record.modified_time_ns),
            )
            if projected is None:
                return "changed"
            IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
                inventory_record_id=record.id,
                previous_size_bytes=record.size_bytes,
                previous_modified_time_ns=record.modified_time_ns,
                size_bytes=identity[0],
                modified_time_ns=identity[1],
            )
    if in_memory:  # audited after the transaction: the read takes a while
        return _judged_in_memory(path, identity)
    with session_factory() as session:
        refreshed = InventoryRepository(session).get_by_path(path)
    if refreshed is None or (refreshed.size_bytes, refreshed.modified_time_ns) != identity:
        return _judged_in_memory(path, identity)  # the row changed meanwhile: the scan reads it
    if not still_proven(path, identity):
        return "changed"
    auditor = AudioIntegrityAuditService(
        session_factory, expected_files={refreshed.id: (identity.device, identity.file_id)}
    )
    audited = auditor.audit([refreshed], _NeverCancelled())
    if not still_proven(path, identity):
        return "changed"
    # Only a positive answer counts: the audit judged the file through every read it needed
    # (``fully_judged``). Anything else (nothing recorded, another file, a read that failed,
    # here or in the parser) keeps the debt and both copies.
    judged = len(audited.results) == 1 and audited.results[0].fully_judged
    return "judged" if judged else "audit_pending"


def _judged_in_memory(path: Path, identity: ProvenFile) -> Projection:
    """Audit a file the Library has no row for (not scanned, outside the Library folders, another
    spelling of its name), or whose row knows another snapshot (a touched file; a folder no scan
    visits any more), in memory, told which file was proven. Nothing is saved: the Library reads
    the file when it scans it."""

    from beatneat.application import audio_integrity

    stand_in = SimpleNamespace(
        id=0,
        path=path,
        size_bytes=identity[0],
        modified_time_ns=identity[1],
        fingerprint_duration_seconds=None,
    )
    result = audio_integrity.inspect_audio_integrity(
        cast(Any, stand_in), expected_file=(identity.device, identity.file_id)
    )
    if not still_proven(path, identity):
        return "changed"
    return "judged" if result.fully_judged else "audit_pending"


def recover_pending_frame_trims(session_factory: SessionFactory) -> FrameTrimRecovery:
    """Start-up recovery: settle every open receipt and complete what a settled one owes (the
    writer runs this once it holds the lease, before any write). One that cannot be settled stays
    open for Undo; a failure on one never stops the others or the start."""

    from beatneat.db.settings_repository import UserSettingsRepository

    with session_factory() as session:
        found = AudioRepairRepository(session).open_receipts()
    if not found:
        return FrameTrimRecovery()
    with session_factory() as session:
        rule = backup_rule(UserSettingsRepository(session).load())
    examined = resolved = unresolved = 0
    for receipt in found:
        try:
            with active_intent(receipt.path):
                examined += 1
                if _settled(session_factory, receipt, rule):
                    resolved += 1
                else:
                    unresolved += 1
        except SourceBusyError:  # its swap still runs in this process: no stop
            continue
        except Exception:  # recovery must never keep the application from starting
            unresolved += 1
    return FrameTrimRecovery(examined=examined, resolved=resolved, unresolved=unresolved)


def _settled(
    session_factory: SessionFactory, receipt: AudioRepairReceipt, rule: BackupRule
) -> bool:
    if receipt.state in OPEN_STATES:
        resolution = settle_receipt(session_factory, receipt, rule)
        if resolution.outcome == "unresolved":
            return False
    return complete_receipt(session_factory, receipt.operation_id, rule)


class _NeverCancelled:
    def is_cancelled(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class OwedCleanup:
    """A settled repair whose Library step, or the release of its copies, is still owed
    (0.8.64): both copies of the original are kept meanwhile."""

    operation_id: str
    path: Path


def owed_cleanups(session_factory: SessionFactory) -> tuple[OwedCleanup, ...]:
    """The settled repairs that still owe their step, oldest first (Needs you shows them)."""

    with session_factory() as session:
        found = AudioRepairRepository(session).open_receipts()
    return tuple(
        OwedCleanup(receipt.operation_id, receipt.path)
        for receipt in found
        if receipt.state not in OPEN_STATES and receipt.projection_pending
    )


def keep_copies(session_factory: SessionFactory, operation_id: str) -> bool:
    """The owner's choice for an owed step (0.8.64): stop trying, and keep both copies of the
    original as they are (the backup, and the original moved aside beside the file). The
    Library row is left to the next scan. A failed check of the receipt's own file, as the row
    knows it, goes back to not checked, so the next audit reads the file again (a check saved
    from a read that failed is no verdict): only while the name holds the file this receipt
    proves, and the row knows that very snapshot. A clean or judged check, or one of a file
    written since, stays. False when nothing is owed, or the repair is still open. A repair or
    Undo of the file that runs now raises ``SourceBusyError``; another program that holds the
    file without sharing it, still after a few short tries, raises ``FileInUseError``. Both
    change nothing: the step still waits."""

    with session_factory() as session:
        receipt = AudioRepairRepository(session).get(operation_id)
    if receipt is None or receipt.state in OPEN_STATES or not receipt.projection_pending:
        return False
    with active_intent(receipt.path):
        # The file is read before the database transaction: on a share that does not answer, a
        # read can take seconds, and no other writer waits for it.
        proven = _receipts_own_file(receipt)
        with session_factory.begin() as session:
            repository = AudioRepairRepository(session)
            current = repository.get(operation_id)
            if current is None or current.state in OPEN_STATES or not current.projection_pending:
                return False
            repository.projected(operation_id, backup_path=current.backup_path)
            if proven is not None:
                _forget_failed_check(session, current.path, proven)
    diagnostic_event("frame_trim_copies_kept", reason="owner")
    return True


def _receipts_own_file(receipt: AudioRepairReceipt) -> ProvenFile | None:
    """The file at the name when it is the one this receipt proves (after an Undo the original,
    else the repaired file); None when it is another file or can't be read (a lasting error:
    its failed check then stays). Another program that holds it without sharing is tried again
    a few times, briefly; then ``FileInUseError``."""

    restored = receipt.state == ROLLED_BACK or (
        receipt.state == DONE and receipt.undone_at is not None
    )
    digest = receipt.before_sha256 if restored else receipt.after_sha256
    for attempt in range(_KEEP_PROOF_ATTEMPTS):
        try:
            return proven_identity(receipt.path, digest)
        except PermissionError as error:
            in_use = _in_use(error, receipt.path)
            if attempt == _KEEP_PROOF_ATTEMPTS - 1:
                if not in_use:
                    return None
                raise FileInUseError(
                    "The repaired file is in use by another program, so nothing changed. Try "
                    "again once it is closed."
                ) from error
            if in_use:
                time.sleep(0.25 * (attempt + 1))
            elif attempt > 0:
                return None  # denied, and not in use: a lasting error keeps its failed check
            # Not in use now: once more at once (the other program may have just let go).
        except OSError:
            return None
    return None  # not reached: the last attempt returns or raises


def _in_use(error: PermissionError, path: Path) -> bool:
    """Whether a refused read means another program holds the file (Windows), not that it may
    not be read."""

    winerror = getattr(error, "winerror", None)
    return winerror in filesystem_safety.IN_USE_WINERRORS or filesystem_safety.file_in_use(path)


def _forget_failed_check(session: Any, path: Path, proven: ProvenFile) -> None:
    """Set the row's failed check back to not checked when the row knows ``proven``."""

    from beatneat.db.repositories import InventoryRepository

    inventory = InventoryRepository(session)
    record = inventory.get_by_path(path)
    if record is not None:
        inventory.forget_failed_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=proven[0],
            expected_modified_time_ns=proven[1],
        )


__all__ = [
    "UNDO_PENDING",
    "BackupRule",
    "FileInUseError",
    "FrameTrimRecovery",
    "OwedCleanup",
    "SourceBusyError",
    "active_intent",
    "backup_rule",
    "complete_receipt",
    "keep_copies",
    "kept_copies_notice",
    "owed_cleanups",
    "recover_pending_frame_trims",
    "settle_receipt",
    "source_is_busy",
]
