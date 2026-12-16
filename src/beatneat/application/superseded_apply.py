"""Close a never-promoted recovery-required Apply that a later committed write superseded (0.7.51).

Example: a Full Auto Apply of a FLAC file was interrupted at its intent and stayed
``RECOVERY_REQUIRED``. Afterwards two cover writes changed the file (the second a no-op) and a
renewed approval wrote it (committed, the file moved to its new name), yet History
listed the first Apply as needing recovery forever: nothing could close it, as its recorded
``before`` bytes no longer exist anywhere but in its backup.

An Apply is closed as superseded only when all of this holds (conservative by design):

1. It never got past its intent: its journal is one ``INTENT_RECORDED`` followed only by
   ``RECOVERY_INTENT``/``RECOVERY_REQUIRED`` events, unresolved. The executor records
   ``PREPARED`` only after its staged copy is complete and ``PROMOTION_INTENT`` before it renames
   anything, so such an Apply never published a byte at its source or target.
2. Its staged copy (the immutable manifest's staging path) does not exist.
3. A later committed metadata write ``L`` of the same file exists: ``L`` started after the
   Apply's intent (journal order), committed, was not undone, and started from the Apply's own
   ``before`` bytes on the Apply's source path, or from bytes the journal reaches from them on
   that path through committed, not undone cover writes and truncated-frame repairs (each
   committed after the Apply's intent, oldest first, at most 32 steps). Every change of the
   file between the Apply's intent and ``L`` is then a journaled write of somebody else, which
   proves again that the Apply did not change it.

The resolution is append-only and writes no media: ``RECOVERY_INTENT``, the evidence read again,
then ``RECOVERY_REQUIRED`` with ``recovery_resolution`` ``superseded``,
``superseded_by_file_operation_id`` (``L``) and ``superseded_by_chain`` (the writes between). The
Apply's backup in the recovery folder is left as it is.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.filesystem.path_identity import path_key as file_path_key

_NEVER_PROMOTED_EVENTS = frozenset({"INTENT_RECORDED", "RECOVERY_INTENT", "RECOVERY_REQUIRED"})
MAX_SUPERSEDING_CHAIN = 32


@dataclass(frozen=True, slots=True)
class SupersedingWrite:
    """The later committed write that supersedes a never-promoted Apply, and the writes between."""

    operation_id: str
    superseded_by: str
    chain: tuple[str, ...]
    staged_copy: Path


def find_superseding_write(
    event_store: FileTransactionEventStore, events: Sequence[FileTransactionEvent]
) -> SupersedingWrite | None:
    """The proof that a recovery-required Apply was superseded (see the module), read-only."""

    if not events:
        return None
    latest = events[-1]
    intent = events[0]
    if (
        latest.transaction_kind != "file_apply"
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
        or intent.event_type != "INTENT_RECORDED"
        or any(event.event_type not in _NEVER_PROMOTED_EVENTS for event in events)
        or sum(event.event_type == "INTENT_RECORDED" for event in events) != 1
    ):
        return None
    try:
        document = intent.payload.get("manifest_document")
        if not isinstance(document, str):
            return None
        manifest = deserialize_mutation_manifest(document)
        before = intent.payload.get("before")
        if not isinstance(before, dict):
            return None
        size = before.get("size_bytes")
        sha256 = before.get("sha256_hex")
        if (
            isinstance(size, bool)
            or not isinstance(size, int)
            or not isinstance(sha256, str)
            or size != manifest.source.size_bytes
            or sha256 != manifest.source.sha256_hex
        ):
            return None
        staged = manifest.staging_path
        if os.path.lexists(staged):
            return None
        # 0.7.55: cover writes journal the UNC spelling of a mapped drive's file.
        path_key = file_path_key(manifest.source.path)
        state = (size, sha256.lower())
        cursor = intent.occurred_at
        chain: list[str] = []
        seen: set[str] = set()
        for _step in range(MAX_SUPERSEDING_CHAIN):
            candidates = [
                write
                for write in event_store.committed_writes_from(*state)
                if write.operation_id not in seen
                and write.occurred_at > cursor
                and write.before.path
                and file_path_key(Path(write.before.path)) == path_key
            ]
            if not candidates:
                return None
            write = min(candidates, key=lambda item: (item.occurred_at, item.order))
            seen.add(write.operation_id)
            if write.kind == "metadata":
                later = event_store.load_transaction(write.operation_id)
                if not later or later[0].sequence <= intent.sequence:
                    return None
                return SupersedingWrite(
                    operation_id=intent.operation_id,
                    superseded_by=write.operation_id,
                    chain=tuple(chain),
                    staged_copy=staged,
                )
            chain.append(write.operation_id)
            state = write.after.key
            cursor = write.occurred_at
    except (OSError, TypeError, ValueError):
        return None
    return None


def supersede_never_promoted_apply(
    event_store: FileTransactionEventStore, operation_id: str
) -> SupersedingWrite | None:
    """Record a never-promoted Apply as superseded when ``find_superseding_write`` proves it.

    Appends ``RECOVERY_INTENT``, reads the evidence again and appends ``RECOVERY_REQUIRED`` with
    the superseded resolution, or (the evidence changed in between) ``RECOVERY_REQUIRED`` as it
    was. Returns ``None``, appending nothing, when it is not provable.
    """

    events = event_store.load_transaction(operation_id)
    evidence = find_superseding_write(event_store, events)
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
    again = find_superseding_write(event_store, events)
    if again != evidence:
        event_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_REQUIRED",
            payload=latest.payload,
            occurred_at=datetime.now(UTC),
        )
        return None
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload={
            **latest.payload,
            "recovery_resolution": "superseded",
            "superseded_by_file_operation_id": evidence.superseded_by,
            "superseded_by_chain": list(evidence.chain),
        },
        occurred_at=datetime.now(UTC),
    )
    return evidence
