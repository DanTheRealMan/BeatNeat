"""How the files of a stopped Bulk Apply ended, read from their own journals (0.8.65).

A batch that stopped is closed ("settled") once every one of its files is settled:

* **written**: the file's Apply is committed and no Undo of it has finished;
* **put back**: the file's Apply is committed and an Undo of it is committed (the batch put it
  back when it stopped, or the user undid it later);
* **not started**: the file has no Apply, or its Apply ended without changing the file.

A file whose Apply, or whose Undo, still needs recovery is not settled, and neither is its
batch: start-up recovery and Activity's "Reconcile inventory" settle the file first.

Example (production, 2026-12-06): a batch of 48 stopped at file 37 and put 6 files back before
a put-back failed. Its files ended as 31 written, 6 put back and 11 not started. The count
before this module called every committed Apply "committed" and said 37.

A batch whose batch Undo (``stopped_batch_undo``) runs in this process is not settled here: the
run closes it. A ``running`` mark that no run of this process holds is over (the program stopped
during it); closing such a batch also marks its run ``interrupted``.

``settle_members`` only reads. ``settle_stopped_batch`` appends the closing resolution to the
batch's journal; nothing here ever writes a file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from beatneat.application.batch_undo_runs import BATCH_UNDO_KEY, live_here, running_mark
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.recovery_resolution_fields import SETTLED_PARTIAL, is_closed

_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


@dataclass(frozen=True, slots=True)
class BatchSettlement:
    """How many of a settled batch's files were written, put back and never started."""

    written: int
    put_back: int
    not_started: int

    def fields(self) -> dict[str, object]:
        """The journal fields that close the batch (``committed_member_count`` stays, equal
        to the files written, for readers of batches settled before 0.8.65)."""

        return {
            "recovery_resolution": SETTLED_PARTIAL,
            "written_member_count": self.written,
            "put_back_member_count": self.put_back,
            "not_started_member_count": self.not_started,
            "committed_member_count": self.written,
        }

    def sentence(self) -> str:
        """The counts in plain words: "31 written, 6 put back, 11 not started"."""

        return (
            f"{self.written:,} written, {self.put_back:,} put back, "
            f"{self.not_started:,} not started"
        )


def settle_members(
    member_operation_ids: Sequence[object], file_store: FileTransactionEventStore
) -> BatchSettlement | None:
    """The settlement of a batch's files, or None while any of them is not settled."""

    if len(member_operation_ids) < 2:
        return None
    written = put_back = not_started = 0
    for operation_id in member_operation_ids:
        if not isinstance(operation_id, str):
            return None
        events = file_store.load_transaction(operation_id)
        if not events or events[-1].event_type in _NOT_WRITTEN:
            not_started += 1
            continue
        if events[-1].event_type not in _COMMITTED:
            return None
        undone = False
        for head in file_store.undo_heads(operation_id):
            if head.event_type in _COMMITTED:
                undone = True
            elif head.event_type not in _NOT_WRITTEN:
                return None  # an Undo of this file is unfinished or needs recovery
        if undone:
            put_back += 1
        else:
            written += 1
    return BatchSettlement(written=written, put_back=put_back, not_started=not_started)


def batch_settlement(
    head: BulkFileTransactionEvent, file_store: FileTransactionEventStore
) -> BatchSettlement | None:
    """The settlement a recovery-required Bulk Apply can be closed with now, else None: not
    such a batch, already closed, a file of it is not settled yet, or its batch Undo runs in
    this process (``stopped_batch_undo``: the run closes it). A ``running`` mark that no run of
    this process holds is over and does not keep the batch open (0.8.65 review). Read-only."""

    if (
        head.event_type != "RECOVERY_REQUIRED"
        or head.transaction_kind != "bulk_file_apply"
        or is_closed(head.payload, batch=True)
        or live_here(head.payload)
    ):
        return None
    operation_ids = head.payload.get("member_operation_ids")
    if not isinstance(operation_ids, list):
        return None
    return settle_members(operation_ids, file_store)


def settle_stopped_batch(
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    operation_id: str,
) -> BatchSettlement | None:
    """Close one recovery-required Bulk Apply whose every file is settled (0.8.65).

    Appends the batch's closing resolution with the counts (``BatchSettlement.fields``) and
    returns them; returns None, appending nothing, while the batch cannot be closed
    (``batch_settlement``). Start-up recovery and Reconcile inventory both use it, so a batch
    that stopped is no longer left needing attention after its files were settled.
    """

    events = bulk_store.load_transaction(operation_id)
    if not events:
        return None
    head = events[-1]
    settlement = batch_settlement(head, file_store)
    if settlement is None:
        return None
    payload = {**head.payload, **settlement.fields()}
    run = running_mark(head.payload)
    if run is not None:
        # A batch Undo that stopped with the program (no run of this process holds it).
        payload[BATCH_UNDO_KEY] = {
            **run,
            "state": "interrupted",
            "finished_at": datetime.now(UTC).isoformat(),
            "put_back_member_count": settlement.put_back,
            "written_member_count": settlement.written,
        }
    bulk_store.append(
        operation_id=head.operation_id,
        parent_operation_id=head.parent_operation_id,
        transaction_kind=head.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=payload,
    )
    return settlement


__all__ = [
    "BatchSettlement",
    "batch_settlement",
    "settle_members",
    "settle_stopped_batch",
]
