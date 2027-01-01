"""Close a recovery-required Apply that got past its intent, then a later write superseded (0.8.61).

The 0.7.51 and 0.7.55 superseded rules (``superseded_apply``, ``artwork_recovery``) close only an
Apply that never got past its intent. Two production entries stayed in Activity's recovery list
from 2026-09-06 with nothing able to close them:

* a tag Apply that renamed "066 - Easybeats - Friday On My Mind.mp3" to "The Easybeats - Friday
  on My Mind.mp3" stopped after its ``PROMOTION_INTENT``. Its new name never appeared; two days
  later a committed tag write of the original name started from exactly the Apply's recorded
  before bytes, and later writes followed under that name;
* a cover Apply of "09 The Night Will Only Know.mp3" stopped after its ``ROLLBACK_INTENT`` (its
  promotion failed verification and it was putting the original back). Its journal spells the file
  by its UNC path (``\\\\nas\\share\\Music\\...``); ten weeks later a committed tag write of the
  mapped drive's spelling (``M:\\Music\\...``) of the same file started from exactly its before
  bytes.

Both are closed now, append-only and without writing media, when all of this holds:

1. The Apply's journal is one ``INTENT_RECORDED`` and then only the steps an Apply records before
   its write can stand: a tag Apply ``PREPARED`` and perhaps ``PROMOTION_INTENT``; a cover Apply
   also ``ROLLBACK_INTENT`` (it was putting the original back). Then only recovery events, the
   latest ``RECOVERY_REQUIRED`` and unresolved.
2. What its write could have left is not there, or is its own: a renamed tag Apply's new name does
   not exist (or holds the file a later write moved there), and its staged copy is absent or holds
   exactly its recorded after bytes (its own verified copy, set aside into the recovery folder with
   a receipt, never deleted).
3. A later committed, not undone write of the same file (a tag write, a cover write or a
   truncated-frame repair) started from exactly the Apply's recorded before bytes on its source
   path, and started after the Apply's first recovery event (so the process that ran the Apply had
   stopped). Paths are compared as one file whether the journal spells it by a mapped drive or its
   UNC path (``filesystem.path_identity.path_key``). The file held exactly its original bytes when
   that write began, so the Apply's write did not stand and the later write owns the file.

The resolution is the auditable ``superseded`` one: ``RECOVERY_INTENT`` (a cover Apply:
``RECOVERY_CLEANUP_INTENT``), the evidence read again, the staged copy set aside, then
``RECOVERY_REQUIRED`` with ``recovery_resolution`` ``superseded`` and the superseding write (a tag
Apply: ``superseded_by_file_operation_id`` and ``superseded_by_kind``; a cover Apply:
``superseded_by_operation_id`` and ``superseded_by_kind``). The backup stays where it is.

Startup recovery and Activity's Reconcile inventory apply it after the earlier rules; this module
is one of ``recovery_memo``'s rule modules, so a start re-judges every entry an older build had
judged and left as it was.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import (
    InterruptedStageDisposal,
    set_aside_interrupted_stage,
)
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.file_transaction_repository import (
    INTERRUPTED_STAGE_KEY,
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.filesystem.path_identity import path_key
from beatneat.media_reads import read_slot

# The steps after the intent an Apply records before its write can stand.
_FILE_STEPS: tuple[tuple[str, ...], ...] = (
    ("INTENT_RECORDED", "PREPARED"),
    ("INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"),
)
_COVER_STEPS: tuple[tuple[str, ...], ...] = (
    ("INTENT_RECORDED", "PREPARED"),
    ("INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"),
    ("INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT", "ROLLBACK_INTENT"),
)
_FILE_RECOVERY_EVENTS = frozenset({"RECOVERY_INTENT", "RECOVERY_REQUIRED"})
_COVER_RECOVERY_EVENTS = frozenset({"RECOVERY_CLEANUP_INTENT", "RECOVERY_REQUIRED"})
STAGE_REASON = "superseded_after_promotion"


@dataclass(frozen=True, slots=True)
class SupersedingLaterWrite:
    """The later committed write that superseded an Apply past its intent (0.8.61).

    ``checkpoint`` is the Apply's last step (``PREPARED``, ``PROMOTION_INTENT`` or, a cover Apply,
    ``ROLLBACK_INTENT``); ``staged_copy`` its own staged copy still left (exactly its after
    bytes), set aside before the record is closed.
    """

    operation_id: str
    superseded_by: str
    superseded_by_kind: str
    checkpoint: str
    started_at: datetime
    staged_copy: Path | None = None


def find_write_superseding_file_apply(
    event_store: FileTransactionEventStore, events: Sequence[FileTransactionEvent]
) -> SupersedingLaterWrite | None:
    """The proof that a tag Apply past its intent was superseded (see the module), read-only."""

    steps = _steps(events, kind="file_apply", recovery=_FILE_RECOVERY_EVENTS, shapes=_FILE_STEPS)
    if steps is None:
        return None
    intent, checkpoint, first_recovery = steps
    try:
        document = intent.payload.get("manifest_document")
        if not isinstance(document, str):
            return None
        manifest = deserialize_mutation_manifest(document)
        before = _identity(intent.payload.get("before"), sha_field="sha256_hex")
        after = _identity(checkpoint.payload.get("after"), sha_field="sha256_hex")
        if (
            before is None
            or after is None
            or before != (manifest.source.size_bytes, manifest.source.sha256_hex.lower())
        ):
            return None
        source = manifest.source.path
        target = manifest.target_path
        source_key = path_key(source)
        target_key = path_key(target)
        own, staged_copy = _own_staged_copy(manifest.staging_path, after)
        if not own:
            return None
        write = _earliest_later_write(
            event_store.committed_writes_from(*before),
            artwork_store=ArtworkTransactionEventStore(event_store.session_factory),
            file_store=event_store,
            own_operation=intent.operation_id,
            source_key=source_key,
            after=first_recovery.occurred_at,
        )
        if write is None:
            return None
        # Its new name holds a file: only the later write's own move there accounts for it.
        if (
            target_key != source_key
            and os.path.lexists(target)
            and path_key(write[0].after.path or "") != target_key
        ):
            return None
        return SupersedingLaterWrite(
            operation_id=intent.operation_id,
            superseded_by=write[0].operation_id,
            superseded_by_kind=str(write[0].kind),
            checkpoint=checkpoint.event_type,
            started_at=write[1],
            staged_copy=staged_copy,
        )
    except (OSError, TypeError, ValueError):
        return None


def supersede_file_apply_after_promotion(
    event_store: FileTransactionEventStore, operation_id: str
) -> SupersedingLaterWrite | None:
    """Close a tag Apply past its intent as superseded when the journal proves it (0.8.61).

    Appends ``RECOVERY_INTENT``, reads the evidence again, sets aside the Apply's own staged copy
    if one is left, and appends ``RECOVERY_REQUIRED`` with the superseded resolution (or, the
    evidence changed in between or the copy could not be set aside, ``RECOVERY_REQUIRED`` as it
    was). Returns ``None``, appending nothing, when it is not provable. Writes no media.
    """

    events = event_store.load_transaction(operation_id)
    evidence = find_write_superseding_file_apply(event_store, events)
    if evidence is None:
        return None
    latest = events[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    again = find_write_superseding_file_apply(event_store, events)
    payload: dict[str, object] = dict(latest.payload)
    if again == evidence and evidence.staged_copy is not None:
        manifest = deserialize_mutation_manifest(str(events[0].payload["manifest_document"]))
        disposal = _set_aside(
            evidence.staged_copy,
            backup_root=manifest.backup_path.parent.parent,
            operation_id=operation_id,
            manifest_id=manifest.manifest_id,
            source=manifest.source.path,
        )
        if disposal is None:
            again = None
        else:
            payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    if again == evidence:
        payload.update(
            recovery_resolution="superseded",
            superseded_by_file_operation_id=evidence.superseded_by,
            superseded_by_chain=[],
            superseded_by_kind=evidence.superseded_by_kind,
        )
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=payload,
        occurred_at=datetime.now(UTC),
    )
    return evidence if again == evidence else None


def find_write_superseding_cover_apply(
    event_store: ArtworkTransactionEventStore, events: Sequence[ArtworkTransactionEvent]
) -> SupersedingLaterWrite | None:
    """The proof that a cover Apply past its intent was superseded (see the module), read-only."""

    steps = _steps(
        events, kind="artwork_apply", recovery=_COVER_RECOVERY_EVENTS, shapes=_COVER_STEPS
    )
    if steps is None:
        return None
    intent, checkpoint, first_recovery = steps
    try:
        payload = intent.payload
        source_value = payload.get("source_path")
        staged_value = payload.get("staged_path")
        if (
            payload.get("schema_version") != 2
            or not isinstance(source_value, str)
            or not isinstance(staged_value, str)
            or not source_value
            or not staged_value
        ):
            return None
        source = Path(source_value)
        staged = Path(staged_value)
        if (
            not source.is_absolute()
            or staged.parent != source.parent
            or intent.operation_id not in staged.name
        ):
            return None
        before = _identity(payload.get("before"), sha_field="sha256")
        after = _identity(checkpoint.payload.get("after"), sha_field="sha256")
        if before is None or after is None:
            return None
        own, staged_copy = _own_staged_copy(staged, after)
        if not own:
            return None
        write = _earliest_later_write(
            event_store.committed_writes_from(*before),
            artwork_store=event_store,
            file_store=None,
            own_operation=intent.operation_id,
            source_key=path_key(source),
            after=first_recovery.occurred_at,
        )
        if write is None:
            return None
        return SupersedingLaterWrite(
            operation_id=intent.operation_id,
            superseded_by=write[0].operation_id,
            superseded_by_kind=str(write[0].kind),
            checkpoint=checkpoint.event_type,
            started_at=write[1],
            staged_copy=staged_copy,
        )
    except (OSError, TypeError, ValueError):
        return None


def supersede_cover_apply_after_promotion(
    event_store: ArtworkTransactionEventStore, operation_id: str
) -> SupersedingLaterWrite | None:
    """Close a cover Apply past its intent as superseded when the journal proves it (0.8.61).

    Appends ``RECOVERY_CLEANUP_INTENT`` (the one transition out of a recovery-required cover
    Apply), reads the evidence again, sets aside its own staged copy if one is left, and appends
    ``RECOVERY_REQUIRED`` with the superseded resolution (or as it was). Writes no media.
    """

    events = event_store.list_events(operation_id)
    evidence = find_write_superseding_cover_apply(event_store, events)
    if evidence is None:
        return None
    latest = events[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_CLEANUP_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    again = find_write_superseding_cover_apply(event_store, events)
    payload: dict[str, object] = dict(latest.payload)
    if again == evidence and evidence.staged_copy is not None:
        intent = events[0].payload
        disposal = _set_aside(
            evidence.staged_copy,
            backup_root=Path(str(intent["backup_path"])).parent.parent,
            operation_id=operation_id,
            manifest_id=str(intent.get("review_decision_id") or operation_id),
            source=Path(str(intent["source_path"])),
        )
        if disposal is None:
            again = None
        else:
            payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    if again == evidence:
        payload.update(
            recovery_resolution="superseded",
            superseded_by_operation_id=evidence.superseded_by,
            superseded_by_kind=evidence.superseded_by_kind,
        )
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=payload,
        occurred_at=datetime.now(UTC),
    )
    return evidence if again == evidence else None


# -- helpers --------------------------------------------------------------------------------------


def _steps(
    events: Sequence[Any],
    *,
    kind: str,
    recovery: frozenset[str],
    shapes: tuple[tuple[str, ...], ...],
) -> tuple[Any, Any, Any] | None:
    """(intent, last step, first recovery event) of an unresolved recovery-required Apply whose
    steps are one of ``shapes`` followed only by recovery events; else None."""

    if not events:
        return None
    latest = events[-1]
    if (
        latest.transaction_kind != kind
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
    ):
        return None
    operative = [event for event in events if event.event_type not in recovery]
    first_recovery = next((event for event in events if event.event_type in recovery), None)
    if first_recovery is None or tuple(event.event_type for event in operative) not in shapes:
        return None
    if any(event.sequence > first_recovery.sequence for event in operative):
        return None
    return operative[0], operative[-1], first_recovery


def _identity(value: object, *, sha_field: str) -> tuple[int, str] | None:
    if not isinstance(value, dict):
        return None
    size = value.get("size_bytes")
    sha = value.get(sha_field)
    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or size < 0
        or not isinstance(sha, str)
        or len(sha) != 64
    ):
        return None
    return size, sha.lower()


@read_slot()
def _own_staged_copy(staged: Path, after: tuple[int, str]) -> tuple[bool, Path | None]:
    """(True, the Apply's own staged copy: exactly its after bytes), (True, None) when there is
    none, (False, None) when something else is there."""

    if not os.path.lexists(staged):
        return True, None
    try:
        metadata = staged.lstat()
        attributes = getattr(metadata, "st_file_attributes", 0)
        if not stat.S_ISREG(metadata.st_mode) or attributes & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            return False, None
        if metadata.st_size != after[0]:
            return False, None
        digest = hashlib.sha256()
        with staged.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    except OSError:
        return False, None
    return (True, staged) if digest.hexdigest() == after[1] else (False, None)


def _earliest_later_write(
    writes: Sequence[Any],
    *,
    artwork_store: ArtworkTransactionEventStore,
    file_store: FileTransactionEventStore | None,
    own_operation: str,
    source_key: str,
    after: datetime,
) -> tuple[Any, datetime] | None:
    """The earliest committed write of ``source_key`` that started after ``after``, and when."""

    found: list[tuple[datetime, int, Any]] = []
    for write in writes:
        if (
            write.operation_id == own_operation
            or not write.before.path
            or path_key(Path(write.before.path)) != source_key
            or not _operation_id(write.operation_id)
        ):
            continue
        started = _started(write, artwork_store=artwork_store, file_store=file_store)
        if started is not None and started > after:
            found.append((started, int(write.order), write))
    if not found:
        return None
    started, _order, write = min(found, key=lambda item: (item[0], item[1]))
    return write, started


def _started(
    write: Any,
    *,
    artwork_store: ArtworkTransactionEventStore,
    file_store: FileTransactionEventStore | None,
) -> datetime | None:
    """When a later write began: its intent (a tag or cover write), its receipt (a repair)."""

    if write.kind == "repair":
        value = write.occurred_at
        return value if isinstance(value, datetime) else None
    if write.kind == "metadata" and file_store is not None:
        events = file_store.load_transaction(write.operation_id)
        return events[0].occurred_at if events else None
    kind = "metadata" if write.kind == "metadata" else "artwork"
    return artwork_store.first_event_time(kind, write.operation_id)


def _operation_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(character in "0123456789abcdef" for character in value)
    )


def _set_aside(
    staged: Path, *, backup_root: Path, operation_id: str, manifest_id: str, source: Path
) -> InterruptedStageDisposal | None:
    return set_aside_interrupted_stage(
        staged=staged,
        backup_root=backup_root,
        operation_id=operation_id,
        manifest_id=manifest_id,
        source=source,
        reason=STAGE_REASON,
        remove=remove_verified_file_by_handle,
        kind="staged_copy",
    )


__all__ = [
    "STAGE_REASON",
    "SupersedingLaterWrite",
    "find_write_superseding_cover_apply",
    "find_write_superseding_file_apply",
    "supersede_cover_apply_after_promotion",
    "supersede_file_apply_after_promotion",
]
