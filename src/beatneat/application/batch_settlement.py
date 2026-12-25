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

0.9.9: a batch that moved songs, but stopped before it wrote a playlist that names them, is not
settled by its files alone (``unwritten_playlists``). It is closed once the playlist's lines are
right, or once the songs are back; until then it keeps its entry in Needs you.

A batch whose batch Undo (``stopped_batch_undo``) runs in this process is not settled here: the
run closes it. A ``running`` mark that no run of this process holds is over (the program stopped
during it); closing such a batch also marks its run ``interrupted``.

``settle_members`` and ``waiting_playlists`` only read the journals. ``settle_stopped_batch``
appends the closing resolution to the batch's journal, and reads the playlists of a batch that
waits for them; nothing here ever writes a file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, cast

from beatneat.application.batch_undo_runs import BATCH_UNDO_KEY, live_here, running_mark
from beatneat.application.unwritten_playlists import (
    PlaylistLines,
    UnwrittenPlaylists,
    unwritten_playlists,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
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


@dataclass(frozen=True, slots=True)
class _Members:
    """How each file of a settled batch ended: the last event of each written one, and the
    place in the batch and last event (None: never started) of each other one."""

    written: tuple[FileTransactionEvent, ...]
    others: tuple[tuple[int, FileTransactionEvent | None], ...]
    put_back: int

    def settlement(self) -> BatchSettlement:
        return BatchSettlement(
            written=len(self.written),
            put_back=self.put_back,
            not_started=len(self.others) - self.put_back,
        )


def settle_members(
    member_operation_ids: Sequence[object], file_store: FileTransactionEventStore
) -> BatchSettlement | None:
    """The settlement of a batch's files, or None while any of them is not settled."""

    members = _settled_members(member_operation_ids, file_store)
    return None if members is None else members.settlement()


def _settled_members(
    member_operation_ids: Sequence[object], file_store: FileTransactionEventStore
) -> _Members | None:
    if len(member_operation_ids) < 2:
        return None
    written: list[FileTransactionEvent] = []
    others: list[tuple[int, FileTransactionEvent | None]] = []
    put_back = 0
    for index, operation_id in enumerate(member_operation_ids):
        if not isinstance(operation_id, str):
            return None
        events = file_store.load_transaction(operation_id)
        if not events or events[-1].event_type in _NOT_WRITTEN:
            others.append((index, events[-1] if events else None))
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
            others.append((index, events[-1]))
        else:
            written.append(events[-1])
    return _Members(tuple(written), tuple(others), put_back)


def _waiting(
    head: BulkFileTransactionEvent, members: _Members, file_store: FileTransactionEventStore
) -> UnwrittenPlaylists | None:
    saved = head.payload.get("manifest_ids")
    plans = saved if isinstance(saved, list) else []
    return unwritten_playlists(
        members.written,
        [(plans[index] if index < len(plans) else None, event) for index, event in members.others],
        file_store,
    )


def judge_stopped_batch(
    head: BulkFileTransactionEvent, file_store: FileTransactionEventStore
) -> tuple[BatchSettlement | None, UnwrittenPlaylists | None]:
    """The settlement a recovery-required Bulk Apply can be closed with now, and (0.9.9) the
    playlist changes it never made for songs it moved. At most one of them; both None: not such
    a batch, closed, a file of it is not settled yet, or its batch Undo runs in this process
    (``stopped_batch_undo``: the run closes it). A ``running`` mark that no run of this process
    holds is over and does not keep the batch open (0.8.65 review). Reads the journals and, for
    the second answer, the settings; no file and no media server."""

    ids = head.payload.get("member_operation_ids")
    if not _stopped_open(head) or not isinstance(ids, list):
        return None, None
    members = _settled_members(ids, file_store)
    if members is None:
        return None, None
    waiting = _waiting(head, members, file_store)
    return (members.settlement(), None) if waiting is None else (None, waiting)


def waiting_playlists(
    head: BulkFileTransactionEvent, file_store: FileTransactionEventStore
) -> UnwrittenPlaylists | None:
    """The second answer of :func:`judge_stopped_batch`."""

    return judge_stopped_batch(head, file_store)[1]


def _stopped_open(head: BulkFileTransactionEvent) -> bool:
    return (
        head.event_type == "RECOVERY_REQUIRED"
        and head.transaction_kind == "bulk_file_apply"
        and not is_closed(head.payload, batch=True)
        and not live_here(head.payload)
    )


def settle_stopped_batch(
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    operation_id: str,
) -> BatchSettlement | None:
    """Close one recovery-required Bulk Apply whose every file is settled (0.8.65).

    Appends the batch's closing resolution with the counts (``BatchSettlement.fields``) and
    returns them; returns None, appending nothing, while the batch cannot be closed
    (``judge_stopped_batch``). Start-up recovery and Reconcile inventory both use it, so a batch
    that stopped is no longer left needing attention after its files were settled. 0.9.9: the
    playlists of a batch that waits for them are read here; right lines close it too.
    """

    events = bulk_store.load_transaction(operation_id)
    if not events:
        return None
    head = events[-1]
    settlement, waiting = judge_stopped_batch(head, file_store)
    if waiting is not None and waiting.lines() is PlaylistLines.RIGHT:
        settlement = settle_members(
            cast(list[object], head.payload["member_operation_ids"]), file_store
        )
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
    "judge_stopped_batch",
    "settle_members",
    "settle_stopped_batch",
    "waiting_playlists",
]
