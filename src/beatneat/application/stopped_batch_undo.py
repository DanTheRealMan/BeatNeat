"""Undo everything a stopped Bulk Apply wrote (0.8.65).

A Bulk Apply that stops at one file keeps the files it already wrote (``when_stopped=
"keep_written"`` in ``bulk_metadata_mutation``), and each of them has its own Undo. This puts
all of them back in one go. ``plan_batch_undo`` (the preview) lists every file the batch wrote
that is still written, newest first; ``undo_stopped_batch`` runs each one's own Undo through the
caller's ``undo_one`` (the automation service's ``review.undo``, which also moves the file's
Plex playlist entries back and updates the Library).

* Per file, never all or nothing: a file changed since the batch wrote it is refused and listed
  with the reason, and the others are still put back. A file whose Undo fails part-way is listed
  with its reason too (its own journal keeps the evidence), and the run goes on.
* Idempotent: a file already put back (by this, by its own Undo, or by the batch when it
  stopped) has a committed Undo and is skipped, so running again, or continuing after Cancel,
  only does what is left. The confirmation binds the batch and the files the preview offered
  (0.8.65 review): a file the preview listed as left out, or as changed since, is never put back
  under it, even when it could be by then; it is listed instead.
* One run at a time (0.8.65 review): a second run of a batch is refused with the reason while
  one runs (``batch_undo_runs``), and a file another Undo put back meanwhile is counted so, never
  as changed or failed.
* Recorded on the batch: the run appends ``batch_undo`` to the batch's own journal, first
  ``running`` (the batch is open again while it runs, and is shown as being undone), then the
  counts and each file refused or failed with its reason, with the batch's settlement counted
  again (``batch_settlement``). Start-up, or Reconcile inventory in Activity, closes a run that
  stopped with the program (``close_interrupted_run``) once every file is settled.
* Repairs (0.8.65 review): a file Apply repaired before its tags keeps the repair unless the
  run undoes the repairs too (``undo_one`` with repairs, as ``review.undo`` offers); the preview
  counts them.
* No backup (0.8.65 review): a file whose backup is no longer kept is listed as having no
  backup to go back to, not as changed. Why it went is not recorded (the backup setting, backup
  retention or a hand), so the words don't name a cause (0.8.65 verification). A file whose
  backup folder does not answer (a share that is away) is listed as its backup could not be
  reached, never as changed.
* A batch that was fully written (its whole-batch Undo applies), was fully put back, never
  wrote a file, or did not stop keeping its files offers nothing.
* 0.9.9: a batch that moved songs and stopped before it updated their playlists
  (``unwritten_playlists``) offers its Undo too, although it did not mean to keep the files: the
  playlists still name the old places, so its songs go back by themselves. It offers nothing
  while a playlist names songs at their new places, or can't be read. A run that leaves such a
  song keeps the batch in Needs you.

Example: a batch of 48 stopped at file 37 and kept 36 written files. The owner changes one of
them in another program, then runs this: 35 are put back, newest first, and the changed one is
listed ("the committed target has changed"); the batch then counts 1 written, 35 put back and
12 not started (11 never started and the file set aside, which wrote nothing). Running it again
puts back nothing and changes nothing.

Grouped Review writes use the same checks and runner. Their row has no Bulk Apply transaction,
so the individual file journals record the Undos and there is no bulk settlement to update.
The group ID binds every member in order. Rebuild it from Activity before preview and execution.

Nothing here writes a file itself: ``undo_one`` does, one file at a time.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from os import scandir
from pathlib import Path
from stat import S_ISDIR
from typing import Final
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application.apply_failure_text import (
    failure_reason,
    left_copy_note,
    member_name,
)
from beatneat.application.batch_settlement import (
    BatchSettlement,
    settle_members,
    settle_stopped_batch,
    waiting_playlists,
)
from beatneat.application.batch_undo_runs import (
    ALREADY_RUNNING,
    BATCH_UNDO_KEY,
    RUNNING,
    claim,
    counts_as_running,
    live_here,
    process_fields,
    running_mark,
)
from beatneat.application.metadata_mutation import (
    ChangedUndoTarget,
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    _identity,
    receipt_from_event,
)
from beatneat.application.playlists_left import (
    LEFT_REASONS,
    PLAYLISTS_LEFT,
    PlaylistLeft,
    playlists_left_from,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.recovery_resolution_fields import MARKED_RESOLUTION_KEYS, is_closed

FINISHED: Final = "finished"
CANCELLED: Final = "cancelled"
INTERRUPTED: Final = "interrupted"

_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
_PUT_BACK_BATCH: Final = frozenset({"ROLLED_BACK", "RECOVERED_ROLLED_BACK"})
_FULLY_WRITTEN_BATCH: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
# The journal keeps at most this many listed files per list (the counts are always complete):
# a batch has at most 256 files, and its journal events are bounded.
_LISTED: Final = 100
_MAX_TEXT: Final = 200
# The confirmation: a SHA-256 of the batch and the offered files, then the offered files' places
# in the batch as a mask (at least 256 bits, wider only for a large Activity row).
_MASK_DIGITS: Final = 64

# Why a batch offers nothing, in plain words.
NOT_A_BATCH: Final = "No Bulk Apply has this operation ID."
STILL_RUNNING: Final = (
    "This Bulk Apply has not finished. Wait for it, or restart BeatNeat to recover it."
)
FULLY_WRITTEN: Final = (
    "Every file of this Bulk Apply was written; its own Undo puts the whole batch back."
)
PUT_BACK: Final = "This Bulk Apply put every file back when it stopped; nothing is left to undo."
NOT_KEPT: Final = (
    "Only a Bulk Apply that stopped in 0.8.65 or later and kept the files it wrote can be undone "
    "in one go. Use Check and resolve in Activity for this one's files."
)
NOTHING_WRITTEN: Final = (
    "This Bulk Apply stopped before it wrote any file; nothing is left to undo."
)
ALL_PUT_BACK: Final = "Every file this Bulk Apply wrote is already put back."
ONLY_LEFT_OUT: Final = (
    "No file of this Bulk Apply can be put back until its recovery has run. Restart BeatNeat "
    "or use Reconcile inventory in Activity first."
)
ONLY_CHANGED: Final = (
    "Every file this Bulk Apply wrote and kept has changed since, so none can be put back."
)
NO_BACKUPS: Final = (
    "No file this Bulk Apply wrote has a backup to go back to. Each file keeps what the Bulk "
    "Apply wrote."
)
BACKUPS_AWAY: Final = (
    "The backup folder does not answer, so no file this Bulk Apply wrote can be put back now. "
    "Try again when it answers."
)
NONE_CAN_BE_PUT_BACK: Final = (
    "No file this Bulk Apply wrote can be put back now: each has changed since, has no backup to "
    "go back to, or its backup could not be reached."
)
# Why one file is left out, in plain words.
NEEDS_RECOVERY: Final = (
    "Its write still needs transaction recovery. Restart BeatNeat or use Reconcile inventory "
    "in Activity first."
)
UNDO_UNFINISHED: Final = (
    "An Undo of it is unfinished. Restart BeatNeat to finish it, then try again."
)
CONFIRMATION_CHANGED: Final = (
    "The files this Bulk Apply wrote changed since the preview. Preview it again."
)
NO_BACKUP: Final = "Its backup is no longer kept, so there is no backup to go back to."
BACKUP_AWAY: Final = (
    "Its backup could not be reached: the backup folder does not answer. It is left as it is; "
    "try again when the folder answers."
)
NOT_OFFERED: Final = (
    "The preview you confirmed did not offer it. Preview the Undo again to include it."
)
NEWER_STANDS: Final = "Its newer change wasn't put back, so this earlier one stays too."
BEING_UNDONE: Final = "Being undone now: its Undo is running."
# What kind of reason a file note gives.
CHANGED: Final = "changed"
NO_BACKUP_KIND: Final = "no_backup"
BACKUP_AWAY_KIND: Final = "backup_unreachable"
SONG_MISSING: Final = "song_missing"
SONG_AWAY: Final = "song_unreachable"


@dataclass(frozen=True, slots=True)
class BatchFile:
    """One file the batch wrote that is still written: ``target`` is where it is now and
    ``source`` where its Undo puts it back (equal for a write in place)."""

    member_index: int
    member_operation_id: str
    name: str
    source: str
    target: str

    def document(self) -> dict[str, object]:
        return {
            "member_index": self.member_index,
            "member_position": self.member_index + 1,
            "member_operation_id": self.member_operation_id,
            "name": self.name,
            "source": self.source,
            "target": self.target,
        }


@dataclass(frozen=True, slots=True)
class FileNote:
    """A file left as it is, with the reason in plain words."""

    member_index: int
    member_operation_id: str
    name: str
    reason: str
    # ``changed`` or ``no_backup`` for a file refused before its Undo; "" otherwise.
    kind: str = ""

    def document(self) -> dict[str, object]:
        document: dict[str, object] = {
            "member_index": self.member_index,
            "member_position": self.member_index + 1,
            "member_operation_id": self.member_operation_id,
            "name": _bounded(self.name),
            "reason": _bounded(self.reason),
        }
        if self.kind:
            document["kind"] = self.kind
        return document


@dataclass(frozen=True, slots=True)
class BatchUndoPlan:
    """What undoing a stopped batch would do now (read-only).

    ``files`` are put back, newest first. ``changed`` (only when the files were checked) are
    among them but would be refused as they stand (changed since, or no backup to go back to).
    ``left_out`` need recovery first. ``repairs`` counts, per file, the repairs Apply ran before
    the batch wrote it (when asked). ``unavailable`` says why the batch offers nothing at all;
    ``confirmation_id`` is None then.
    """

    operation_id: str
    member_count: int
    files: tuple[BatchFile, ...]
    changed: tuple[FileNote, ...]
    left_out: tuple[FileNote, ...]
    put_back_count: int
    not_started_count: int
    confirmation_id: str | None
    unavailable: str | None
    # Each file's committed Apply, read once (for the checks before its Undo).
    receipts: Mapping[str, MetadataMutationReceipt] = field(
        default_factory=dict, compare=False, repr=False
    )
    member_ids: tuple[str, ...] = field(default=(), compare=False, repr=False)
    repairs: Mapping[str, int] = field(default_factory=dict, compare=False, repr=False)

    @property
    def offered(self) -> bool:
        """Whether the batch has a file the Undo can put back now."""

        return self.unavailable is None and len(self.files) > len(self.changed)

    @property
    def reason(self) -> str | None:
        """Why nothing is offered, in plain words (None when something is)."""

        if self.offered:
            return None
        if self.unavailable is not None:
            return self.unavailable
        if self.operation_id.startswith("activity-"):
            if self.files:
                return "No file can be put back. " + self.changed[0].reason
            if self.left_out:
                return "No file can be put back. " + self.left_out[0].reason
            return "All the files in this group are already back."
        if self.files:
            kinds = {note.kind for note in self.changed}
            if kinds == {NO_BACKUP_KIND}:
                return NO_BACKUPS
            if kinds == {BACKUP_AWAY_KIND}:
                return BACKUPS_AWAY
            if kinds <= {SONG_MISSING, SONG_AWAY}:
                return "No song can be put back. " + self.changed[0].reason
            return ONLY_CHANGED if kinds == {CHANGED} else NONE_CAN_BE_PUT_BACK
        return ONLY_LEFT_OUT + left_copy_note() if self.left_out else ALL_PUT_BACK

    @property
    def repairs_note(self) -> str | None:
        """What stays when the repairs are not undone too, in a line (None without any)."""

        offered = {item.member_operation_id for item in self.files} - {
            note.member_operation_id for note in self.changed
        }
        files = sum(1 for member in offered if self.repairs.get(member))
        if not files:
            return None
        noun = "file keeps" if files == 1 else "files keep"
        writer = "Review" if self.operation_id.startswith("activity-") else "the Bulk Apply"
        return (
            f"{files:,} {noun} the repair Apply ran before {writer} wrote its tags: "
            "unless you undo the repairs too, the audio stays repaired and only the tags and "
            "names are put back."
        )

    def document(self) -> dict[str, object]:
        changed = {note.member_operation_id: note for note in self.changed}
        return {
            "operation_id": self.operation_id,
            "offered": self.offered,
            "reason": self.reason,
            "member_count": self.member_count,
            "files": [
                {
                    **item.document(),
                    "refused_reason": (
                        note.reason
                        if (note := changed.get(item.member_operation_id)) is not None
                        else None
                    ),
                    "refused_kind": note.kind if note is not None else None,
                    "repair_count": self.repairs.get(item.member_operation_id, 0),
                }
                for item in self.files
            ],
            "file_count": len(self.files),
            "ready_count": len(self.files) - len(changed) if self.offered else 0,
            "changed_count": len(self.changed),
            "no_backup_count": sum(1 for note in self.changed if note.kind == NO_BACKUP_KIND),
            "backup_unreachable_count": sum(
                1 for note in self.changed if note.kind == BACKUP_AWAY_KIND
            ),
            "left_out": [note.document() for note in self.left_out],
            "left_out_count": len(self.left_out),
            "put_back_count": self.put_back_count,
            "not_started_count": self.not_started_count,
            "repair_count": sum(self.repairs.values()),
            "repairs_note": self.repairs_note,
            "confirmation_id": self.confirmation_id,
            # Continue passes these back: the songs already back took places in Activity's window.
            **(
                {"group_members": list(self.member_ids)}
                if self.operation_id.startswith("activity-") and self.member_ids
                else {}
            ),
        }


@dataclass(slots=True)
class BatchUndoOutcome:
    """What one run did: each file put back, refused (changed since) or failed, and the files a
    Cancel left for Continue."""

    operation_id: str
    run_id: str | None
    undone: list[BatchFile] = field(default_factory=list)
    refused: list[FileNote] = field(default_factory=list)
    failed: list[FileNote] = field(default_factory=list)
    left_out: tuple[FileNote, ...] = ()
    not_attempted: list[BatchFile] = field(default_factory=list)
    already_put_back: int = 0
    cancelled: bool = False
    settlement: BatchSettlement | None = None
    # 0.8.65 review: files the confirmed preview did not offer (left as they are), files another
    # Undo put back while this ran, and the repairs undone with the files (or left in place).
    not_offered: list[FileNote] = field(default_factory=list)
    put_back_meanwhile: int = 0
    with_repairs: bool = False
    repairs_undone: int = 0
    repair_problems: list[FileNote] = field(default_factory=list)
    group_members: tuple[str, ...] = ()
    # 0.9.10: the playlists that something else changed since, by their path. They stay as they
    # are, although the songs in them are back.
    playlists_left: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def undone_songs(self) -> int:
        """How many songs came back: the Undos of one song written twice are one song."""

        places: set[str] = set()
        songs = 0
        for item in self.undone:
            if item.target in places:
                places.discard(item.target)
            else:
                songs += 1
            places.add(item.source)
        return songs

    def sentence(self) -> str:
        """The run in plain words: "35 put back, 1 left as it is, 0 failed"."""

        no_backup = sum(1 for note in self.refused if note.kind == NO_BACKUP_KIND)
        away = sum(1 for note in self.refused if note.kind == BACKUP_AWAY_KIND)
        missing = sum(1 for note in self.refused if note.kind == SONG_MISSING)
        unreachable = sum(1 for note in self.refused if note.kind == SONG_AWAY)
        changed = len(self.refused) - no_backup - away - missing - unreachable
        parts = [f"{len(self.undone):,} put back"]
        if self.group_members and self.undone_songs < len(self.undone):
            # A song written more than once has an Undo for each write.
            parts = [f"{len(self.undone):,} changes put back"]
        if changed:
            parts.append(f"{changed:,} left as it is (changed since)")
        if missing:
            parts.append(f"{missing:,} missing")
        if unreachable:
            parts.append(f"{unreachable:,} could not be reached")
        if no_backup:
            parts.append(f"{no_backup:,} left as it is (no backup to go back to)")
        if away:
            parts.append(f"{away:,} left as it is (its backup could not be reached)")
        if self.failed:
            parts.append(f"{len(self.failed):,} failed")
        if self.put_back_meanwhile:
            parts.append(f"{self.put_back_meanwhile:,} put back meanwhile by another Undo")
        if self.not_offered:
            parts.append(f"{len(self.not_offered):,} not in the preview you confirmed")
        if self.left_out:
            parts.append(f"{len(self.left_out):,} waiting for recovery")
        if self.not_attempted:
            parts.append(f"{len(self.not_attempted):,} not started (cancelled)")
        if self.repairs_undone:
            noun = "repair" if self.repairs_undone == 1 else "repairs"
            parts.append(f"{self.repairs_undone:,} {noun} undone")
        if self.repair_problems:
            parts.append(f"{len(self.repair_problems):,} with a repair still in place")
        if self.playlists_left:
            noun = "playlist" if len(self.playlists_left) == 1 else "playlists"
            parts.append(f"{len(self.playlists_left):,} {noun} not changed back")
        if self.already_put_back and not (self.undone or self.refused or self.failed):
            parts.append(f"{self.already_put_back:,} already put back")
        return ", ".join(parts) + "."

    def document(self) -> dict[str, object]:
        return {
            "operation_id": self.operation_id,
            "run_id": self.run_id,
            **({"group_members": list(self.group_members)} if self.group_members else {}),
            "undone": [item.document() for item in self.undone],
            "undone_count": len(self.undone),
            "undone_song_count": self.undone_songs,
            "refused": [note.document() for note in self.refused],
            "refused_count": len(self.refused),
            "failed": [note.document() for note in self.failed],
            "failed_count": len(self.failed),
            "left_out": [note.document() for note in self.left_out],
            "left_out_count": len(self.left_out),
            "not_attempted": [item.document() for item in self.not_attempted],
            "not_attempted_count": len(self.not_attempted),
            "not_offered": [note.document() for note in self.not_offered],
            "not_offered_count": len(self.not_offered),
            "already_put_back_count": self.already_put_back,
            "put_back_meanwhile_count": self.put_back_meanwhile,
            "with_repairs": self.with_repairs,
            "repairs_undone_count": self.repairs_undone,
            "repair_problems": [note.document() for note in self.repair_problems],
            **({PLAYLISTS_LEFT: list(self.playlists_left.values())} if self.playlists_left else {}),
            "cancelled": self.cancelled,
            "settlement": None if self.settlement is None else self.settlement.sentence(),
            "message": self.sentence(),
        }


def plan_batch_undo(
    operation_id: str,
    *,
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    check_files: bool = True,
    check_playlists: bool | None = None,
    continuing: tuple[str, ...] | None = None,
    count_repairs: Callable[[Mapping[str, tuple[str, str]]], Mapping[str, int]] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> BatchUndoPlan:
    """What undoing the stopped batch ``operation_id`` would do now. Read-only.

    ``check_files`` reads each still-written file (its bytes against the batch's write, its
    backup, its old path) the way its own Undo will, so a file changed since, or one without a
    backup to go back to, is named before anything is done; ``progress`` hears (checked, total,
    path) meanwhile. ``count_repairs`` (each file's own Apply id -> its source path and SHA-256)
    answers how many repairs each sits on (``application/repair_chain``). ``check_playlists``
    (as ``check_files`` when None) reads the playlists of a batch that never updated them.
    """

    if operation_id.startswith("activity-"):
        from beatneat.application.activity_feed import review_group_members

        members = review_group_members(
            file_store.session_factory, operation_id, continuing=continuing
        )
        if not members:
            return _nothing(
                operation_id,
                "This group changed or is no longer in Activity. Open Activity again.",
            )
        # A batch in progress has no committed head in Activity yet. Its writes must
        # never be treated as independent, even if it stops during the preview.
        attention = bulk_store.list_attention(limit=1000)
        member_set = set(members)
        if len(attention) == 1000 or any(
            not member_set.isdisjoint(_member_ids(event)) for event in attention
        ):
            return _nothing(
                operation_id,
                "Check the Bulk Apply in Activity before undoing these files.",
            )
        return _plan_members(
            operation_id, members, file_store, check_files, count_repairs, progress
        )

    events = _batch_events(bulk_store, operation_id)
    if not events or events[-1].transaction_kind != "bulk_file_apply":
        return _nothing(operation_id, NOT_A_BATCH)
    head = events[-1]
    member_ids = _member_ids(head)
    if live_here(head.payload):
        return _nothing(operation_id, ALREADY_RUNNING, len(member_ids))
    if head.event_type in _FULLY_WRITTEN_BATCH:
        return _nothing(operation_id, FULLY_WRITTEN, len(member_ids))
    if head.event_type in _PUT_BACK_BATCH:
        return _nothing(operation_id, PUT_BACK, len(member_ids))
    if head.event_type != "RECOVERY_REQUIRED":
        return _nothing(operation_id, STILL_RUNNING, len(member_ids))
    if not _stopped_keeping_written(head.payload):
        waiting = waiting_playlists(head, file_store)
        if waiting is None:
            none_left = is_closed(head.payload, batch=True) and (
                head.payload.get("written_member_count") == 0
                and bool(head.payload.get("put_back_member_count"))
            )
            return _nothing(operation_id, ALL_PUT_BACK if none_left else NOT_KEPT, len(member_ids))
        if check_files if check_playlists is None else check_playlists:
            refusal = waiting.undo_refusal()
            if refusal is not None:
                return _nothing(operation_id, refusal, len(member_ids))
    return _plan_members(operation_id, member_ids, file_store, check_files, count_repairs, progress)


def _plan_members(
    operation_id: str,
    member_ids: Sequence[str],
    file_store: FileTransactionEventStore,
    check_files: bool,
    count_repairs: Callable[[Mapping[str, tuple[str, str]]], Mapping[str, int]] | None,
    progress: Callable[[int, int, str], None] | None,
) -> BatchUndoPlan:
    files: list[BatchFile] = []
    receipts: dict[str, MetadataMutationReceipt] = {}
    left_out: list[FileNote] = []
    written: list[str] = []
    put_back = not_started = 0
    for index, member_id in enumerate(member_ids):
        member_events = file_store.load_transaction(member_id)
        if not member_events or member_events[-1].event_type in _NOT_WRITTEN:
            not_started += 1
            continue
        last = member_events[-1]
        if last.event_type not in _COMMITTED:
            words = NEEDS_RECOVERY + left_copy_note()
            left_out.append(FileNote(index, member_id, _name_of(last), words))
            continue
        written.append(member_id)
        heads = file_store.undo_heads(member_id)
        if any(undo.event_type in _COMMITTED for undo in heads):
            put_back += 1
            continue
        if any(undo.event_type not in _NOT_WRITTEN for undo in heads):
            left_out.append(FileNote(index, member_id, _name_of(last), UNDO_UNFINISHED))
            continue
        # The files are compared below (``check_files``) and again by the file's own Undo.
        receipt = receipt_from_event(last, verify_current_files=False)
        receipts[member_id] = receipt
        files.append(
            BatchFile(
                member_index=index,
                member_operation_id=member_id,
                name=member_name(receipt.manifest),
                source=str(receipt.source_path),
                target=str(receipt.target_path),
            )
        )
    if not written:
        return BatchUndoPlan(
            operation_id=operation_id,
            member_count=len(member_ids),
            files=(),
            changed=(),
            left_out=tuple(left_out),
            put_back_count=put_back,
            not_started_count=not_started,
            confirmation_id=None,
            unavailable=None if left_out else NOTHING_WRITTEN,
            member_ids=tuple(member_ids),
        )
    files.sort(key=lambda item: item.member_index, reverse=True)
    changed: list[FileNote] = []
    if check_files:
        if progress is not None:
            progress(0, len(files), "")
        restored: dict[Path, tuple[int, str] | None] = {}
        held: set[Path] = set()
        for done, item in enumerate(files, start=1):
            receipt = receipts[item.member_operation_id]
            stay: list[PlaylistLeft] = []
            note = _layout_refusal(item, receipt, file_store, restored, held, stay)
            if note is not None:
                changed.append(note)
                if receipt.source_path != receipt.target_path:
                    held.add(receipt.source_path)
            else:
                # Only an offered song can account for a difference on disk.
                expect_restored(restored, receipt, stay)
            if progress is not None:
                progress(done, len(files), item.target)
    repairs = (
        {
            member: count
            for member, count in count_repairs(
                {
                    item.member_operation_id: (
                        str(receipts[item.member_operation_id].manifest.source.path),
                        receipts[item.member_operation_id].manifest.source.sha256_hex,
                    )
                    for item in files
                }
            ).items()
            if count
        }
        if count_repairs is not None
        else {}
    )
    refused = {note.member_operation_id for note in changed}
    offered = [item.member_index for item in files if item.member_operation_id not in refused]
    return BatchUndoPlan(
        operation_id=operation_id,
        member_count=len(member_ids),
        files=tuple(files),
        changed=tuple(changed),
        left_out=tuple(left_out),
        put_back_count=put_back,
        not_started_count=not_started,
        confirmation_id=_confirmation(operation_id, member_ids, offered),
        unavailable=None,
        receipts=receipts,
        member_ids=tuple(member_ids),
        repairs=repairs,
    )


def undo_stopped_batch(
    operation_id: str,
    confirmation_id: str,
    *,
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    undo_one: Callable[[str], object],
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    with_repairs: bool = False,
    previous_result: Mapping[str, object] | None = None,
) -> BatchUndoOutcome:
    """Put back every file the confirmed preview offered that is still written, newest first.

    ``undo_one`` undoes one file by its own Apply's operation id (the per-file Undo; with its
    repairs when ``with_repairs``, which is recorded). A file it refuses before recording
    anything (changed since) is ``refused``; one whose Undo started and did not finish is
    ``failed``; either way the next file is tried. A file the confirmed preview did not offer is
    left as it is and listed. ``is_cancelled`` is asked before each file: the rest are left for
    Continue. ``progress`` hears (done, total, path). Raises ``ValueError`` when the batch offers
    nothing, the confirmation no longer matches, or another run of the batch is going.
    """

    members = () if previous_result is None else previous_result.get("group_members", ())
    if not isinstance(members, (list, tuple)) or not all(isinstance(op, str) for op in members):
        raise ValueError("The previous Undo has no usable song list. Preview these changes again.")
    run_id = uuid4().hex
    with claim(operation_id, run_id):
        return _undo_claimed(
            operation_id,
            confirmation_id,
            run_id,
            continuing=tuple(members),
            bulk_store=bulk_store,
            file_store=file_store,
            undo_one=undo_one,
            is_cancelled=is_cancelled,
            progress=progress,
            with_repairs=with_repairs,
        )


def _undo_claimed(
    operation_id: str,
    confirmation_id: str,
    run_id: str,
    *,
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    undo_one: Callable[[str], object],
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
    with_repairs: bool,
    continuing: tuple[str, ...],
) -> BatchUndoOutcome:
    plan = plan_batch_undo(
        operation_id,
        bulk_store=bulk_store,
        file_store=file_store,
        check_files=False,
        check_playlists=True,
        continuing=continuing,
    )
    if plan.confirmation_id is None:
        raise ValueError(plan.reason or NOT_A_BATCH)
    confirmed = _confirmed_indexes(confirmation_id, operation_id, plan.member_ids)
    if confirmed is None:
        if operation_id.startswith("activity-"):
            raise ValueError("The confirmation does not match these Review changes. Preview again.")
        raise ValueError(CONFIRMATION_CHANGED)
    outcome = BatchUndoOutcome(
        operation_id=operation_id,
        group_members=plan.member_ids if operation_id.startswith("activity-") else (),
        run_id=None,
        left_out=plan.left_out,
        already_put_back=plan.put_back_count,
        with_repairs=with_repairs,
    )
    to_do = [item for item in plan.files if item.member_index in confirmed]
    restored: dict[Path, tuple[int, str] | None] = {}
    held: set[Path] = set()
    for item in plan.files:
        receipt = plan.receipts[item.member_operation_id]
        if item.member_index in confirmed:
            expect_restored(restored, receipt)
            continue
        # Not offered by the confirmed preview: never put back under it. Listed with the reason
        # it has now (still changed, no backup), else as not offered. The newer writes of the
        # same song count as put back, as in the preview: they go first.
        refusal = _layout_refusal(item, receipt, file_store, restored, held)
        if receipt.source_path != receipt.target_path:
            held.add(receipt.source_path)
        if refusal is not None:
            outcome.refused.append(refusal)
        else:
            outcome.not_offered.append(
                FileNote(item.member_index, item.member_operation_id, item.name, NOT_OFFERED)
            )
    total = len(to_do)
    if progress is not None:
        progress(0, total, "")
    if not to_do:
        # Nothing is left to put back: a second run changes nothing and records nothing.
        return outcome
    outcome.run_id = run_id
    started_at = datetime.now(UTC)
    has_bulk_journal = not operation_id.startswith("activity-")
    if has_bulk_journal:
        _record(bulk_store, operation_id, _run_document(outcome, RUNNING, started_at, total))
    ended = False
    try:
        for position, item in enumerate(to_do):
            if is_cancelled is not None and is_cancelled():
                outcome.cancelled = True
                outcome.not_attempted = list(to_do[position:])
                break
            if _put_back(file_store, item.member_operation_id):
                # Another Undo (the file's own) put it back since this run's preview.
                outcome.put_back_meanwhile += 1
            else:
                _undo_file(outcome, item, plan, file_store, undo_one)
            if progress is not None:
                progress(position + 1, total, item.target)
        ended = True
    finally:
        # Counted again from each file's own journal, also when an error ends the run.
        if has_bulk_journal:
            outcome.settlement = _settlement(bulk_store, file_store, operation_id)
            state = INTERRUPTED if not ended else CANCELLED if outcome.cancelled else FINISHED
            _record(
                bulk_store,
                operation_id,
                _run_document(outcome, state, started_at, total),
                settlement=outcome.settlement,
            )
    return outcome


def _undo_file(
    outcome: BatchUndoOutcome,
    item: BatchFile,
    plan: BatchUndoPlan,
    file_store: FileTransactionEventStore,
    undo_one: Callable[[str], object],
) -> None:
    """One file through its own Undo, after the same check as the preview's first: a file
    changed since, or without its backup, is left as it is with the same reason, before its
    Undo records anything."""

    refusal = _layout_refusal(item, plan.receipts[item.member_operation_id], file_store)
    if (
        refusal is not None
        and refusal.kind == SONG_MISSING
        and _newer_write_stands(item, plan, file_store)
    ):
        refusal = replace(refusal, reason=NEWER_STANDS, kind=CHANGED)
    if refusal is not None:
        outcome.refused.append(refusal)
        return
    before = len(file_store.undo_heads(item.member_operation_id))
    try:
        result = undo_one(item.member_operation_id)
    except Exception as exc:
        if _put_back(file_store, item.member_operation_id):
            # The file is back (its Undo committed before the error, or another Undo put it
            # back meanwhile): never called changed or failed.
            outcome.undone.append(item)
            return
        reason = failure_reason(exc, paths=_paths(item))
        if len(file_store.undo_heads(item.member_operation_id)) > before:
            # Its Undo started and did not finish: its own journal keeps the evidence.
            outcome.failed.append(
                FileNote(item.member_index, item.member_operation_id, item.name, reason)
            )
        else:
            outcome.refused.append(
                FileNote(item.member_index, item.member_operation_id, item.name, reason, CHANGED)
            )
        return
    outcome.undone.append(item)
    if isinstance(result, dict):
        undone = result.get("repairs_undone")
        outcome.repairs_undone += len(undone) if isinstance(undone, list) else 0
        problems = result.get("repairs_undo_problems")
        if isinstance(problems, list) and problems:
            outcome.repair_problems.append(
                FileNote(
                    item.member_index,
                    item.member_operation_id,
                    item.name,
                    " ".join(str(problem) for problem in problems),
                )
            )
        for each in result.get(PLAYLISTS_LEFT, ()):
            outcome.playlists_left[each["path"]] = each


@dataclass(frozen=True, slots=True)
class BatchUndoRowState:
    """What a stopped Bulk Apply's row in Activity says about undoing it (0.8.65 review).

    ``blocked`` is why "Undo everything this batch wrote" is not offered now (None: offered);
    ``result`` is the last run's counts in a sentence ("" before any run); ``notes`` are the
    files that run left, each with what became of it and why."""

    blocked: str | None
    result: str = ""
    notes: tuple[tuple[str, str], ...] = ()


def row_state(
    operation_id: str,
    *,
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
) -> BatchUndoRowState:
    """The row state of the stopped batch ``operation_id``. Reads the journals and whether each
    still-written file's backup is still kept (one look per file); reads no file's contents."""

    events = _batch_events(bulk_store, operation_id)
    if not events:
        return BatchUndoRowState(NOT_A_BATCH)
    payload = events[-1].payload
    if counts_as_running(payload, getattr(bulk_store, "session_factory", None)):
        return BatchUndoRowState(BEING_UNDONE)
    result, notes = _recorded_run(payload.get(BATCH_UNDO_KEY))
    plan = plan_batch_undo(
        operation_id, bulk_store=bulk_store, file_store=file_store, check_files=False
    )
    blocked = plan.reason
    if blocked is None and all(
        _released(plan.receipts[item.member_operation_id], file_store) for item in plan.files
    ):
        blocked = NO_BACKUPS
    return BatchUndoRowState(blocked, result, notes)


def _recorded_run(run: object) -> tuple[str, tuple[tuple[str, str], ...]]:
    """A finished, cancelled or interrupted run's sentence and its files left, with why."""

    if not isinstance(run, dict) or run.get("state") == RUNNING:
        return "", ()
    message = run.get("message")
    if not isinstance(message, str) or not message:
        message = (
            f"{_count(run, 'undone_count'):,} put back, "
            f"{_count(run, 'refused_count'):,} left as it is, "
            f"{_count(run, 'failed_count'):,} failed."
        )
    state = run.get("state")
    if state == CANCELLED:
        message = f"Cancelled: {message}"
    elif state == INTERRUPTED:
        message = f"Stopped when BeatNeat closed: {message}"
    notes: list[tuple[str, str]] = []
    for key, prefix in (
        ("failed", "Not put back"),
        ("refused", "Left as it is"),
        ("not_offered", "Left as it is"),
        ("left_out", "Waiting for recovery"),
        ("repair_problems", "Put back; its repair is still in place"),
    ):
        listed = run.get(key)
        for note in listed if isinstance(listed, list) else []:
            if isinstance(note, dict):
                notes.append(
                    (str(note.get("name") or "A file"), f"{prefix}: {note.get('reason') or ''}")
                )
    for each in playlists_left_from(run.get(PLAYLISTS_LEFT)):
        notes.append((each.path.name, LEFT_REASONS[each.code]))
    return message, tuple(notes)


def _count(run: Mapping[str, object], key: str) -> int:
    value = run.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _released(receipt: MetadataMutationReceipt, file_store: FileTransactionEventStore) -> bool:
    """Whether nothing is left to go back to: no backup, and no old tags in the history."""

    return backup_released(receipt.backup_path) and not _in_history(receipt, file_store)


def _in_history(receipt: MetadataMutationReceipt, file_store: FileTransactionEventStore) -> bool:
    from beatneat.application.review_tag_history import recorded

    return bool(recorded(file_store.session_factory, [receipt.operation_id]))


@dataclass(slots=True)
class _RecoveryFolder:
    """What was found beneath one recovery folder, for as long as its own entries stay the same
    (each write and each clean-up changes them)."""

    stamp: int
    gone: set[Path] = field(default_factory=set)
    looks: int = 0
    listed: bool = False
    names: frozenset[str] | None = None


# Activity reads the same rows again every few seconds, and one row can hold a thousand songs
# whose originals lie on a network drive.
_FOLDERS: Final[dict[Path, _RecoveryFolder]] = {}
_LOOKS_BEFORE_LISTING: Final = 32
_LARGEST_LISTING: Final = 20_000


def no_backup_left(
    backups: Iterable[Path], folders: dict[Path, _RecoveryFolder | None] | None = None
) -> bool:
    """Whether every one of these backups was released. Ends at the first one still kept, or
    when a recovery folder does not answer. ``folders``: what the recovery folders answered, for
    the rows of one page, so that a share that is away is waited for only once."""

    folders = {} if folders is None else folders
    try:
        for recorded in backups:
            backup = platform_paths.managed_path(recorded)
            root = backup.parent.parent
            folder = folders.get(root)
            if folder is None:
                if root in folders:
                    return False
                folders[root] = None
                status = root.stat()
                if not S_ISDIR(status.st_mode):
                    return False
                folder = _FOLDERS.get(root)
                if folder is None or folder.stamp != status.st_mtime_ns:
                    folder = _FOLDERS[root] = _RecoveryFolder(status.st_mtime_ns)
                folders[root] = folder
            if backup in folder.gone:
                continue
            if folder.looks == _LOOKS_BEFORE_LISTING and not folder.listed:
                folder.listed = True
                folder.names = _entry_names(root)
            if folder.names is None or backup.parent.name in folder.names:
                folder.looks += 1
                try:
                    backup.stat()
                    return False
                except FileNotFoundError:
                    pass
            folder.gone.add(backup)
    except OSError:
        return False
    return True


def _entry_names(root: Path) -> frozenset[str] | None:
    """The folder's entries in one look; None when it holds too many to be worth it."""

    names: set[str] = set()
    with scandir(root) as entries:
        for entry in entries:
            names.add(entry.name)
            if len(names) > _LARGEST_LISTING:
                return None
    return frozenset(names)


def backup_released(backup: Path) -> bool:
    """Whether a file's backup was released: its folder answers and the backup is gone."""

    backup = platform_paths.managed_path(backup)
    try:
        return not backup.exists() and backup.parent.parent.is_dir()
    except OSError:
        return False


def _backup_away(receipt: MetadataMutationReceipt) -> bool:
    """Whether a file's backup folder does not answer (a share that is away, or gone)."""

    try:
        return not platform_paths.managed_path(receipt.backup_path).parent.parent.is_dir()
    except OSError:
        return True


def close_interrupted_run(
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    head: BulkFileTransactionEvent,
) -> BatchSettlement | None:
    """Close a batch Undo that stopped with the program (start-up after file recovery, and
    Reconcile inventory in Activity through ``batch_settlement``).

    Only for a batch whose last event says ``batch_undo`` is running and no run of this process
    holds it: the run is marked ``interrupted`` and the batch is counted again and closed, once
    every file is settled. Returns the settlement, or None while a file is not settled (the
    batch stays open and is looked at again). Writes no file.
    """

    if running_mark(head.payload) is None or live_here(head.payload):
        return None
    return settle_stopped_batch(bulk_store, file_store, head.operation_id)


def is_batch_undo_running(payload: object) -> bool:
    """Whether a batch's last event says its batch Undo is running (it may have stopped with
    the program: ``batch_undo_runs`` says whether a run still holds it)."""

    return running_mark(payload) is not None


def _batch_events(
    bulk_store: BulkFileTransactionEventStore, operation_id: str
) -> tuple[BulkFileTransactionEvent, ...]:
    try:
        return tuple(bulk_store.load_transaction(operation_id))
    except ValueError:  # not an operation id at all
        return ()


def _member_ids(head: BulkFileTransactionEvent) -> list[str]:
    value = head.payload.get("member_operation_ids")
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return []
    return list(value)


def _stopped_keeping_written(payload: dict[str, object]) -> bool:
    stopped = payload.get("stopped")
    return isinstance(stopped, dict) and stopped.get("mode") == "keep_written"


def _nothing(operation_id: str, reason: str, member_count: int = 0) -> BatchUndoPlan:
    return BatchUndoPlan(
        operation_id=operation_id,
        member_count=member_count,
        files=(),
        changed=(),
        left_out=(),
        put_back_count=0,
        not_started_count=0,
        confirmation_id=None,
        unavailable=reason,
    )


def _name_of(event: object) -> str:
    """A file's name from its own journal's last event (its manifest may not be readable)."""

    payload = getattr(event, "payload", None)
    source = payload.get("source") if isinstance(payload, dict) else None
    if isinstance(source, str) and source:
        return _bounded(source.replace("\\", "/").rsplit("/", 1)[-1])
    return "a file of the batch"


def expect_restored(
    restored: dict[Path, tuple[int, str] | None],
    receipt: MetadataMutationReceipt,
    left: Iterable[PlaylistLeft] = (),
) -> None:
    """What one Undo leaves: the old song, companions and playlists in place, the new names free.
    ``left`` (0.9.10): the playlists that it does not touch."""

    restored[receipt.target_path] = None
    restored[receipt.source_path] = (receipt.before.size_bytes, receipt.before.sha256_hex)
    for move in receipt.manifest.companions:
        restored[move.target_path] = None
        if not move.copy:
            restored[move.source.path] = (move.source.size_bytes, move.source.sha256_hex)
    stay = {each.path for each in left}
    for edit in receipt.manifest.playlist_edits:
        original = edit.original.identity
        if edit.path not in stay:
            restored[edit.path] = (original.size_bytes, original.sha256_hex)


def _newer_write_stands(
    item: BatchFile, plan: BatchUndoPlan, file_store: FileTransactionEventStore
) -> bool:
    """Whether a newer write of the same row moved this song on and was not put back."""

    here = plan.receipts[item.member_operation_id].target_path
    for other in plan.files:
        receipt = plan.receipts[other.member_operation_id]
        if (
            other.member_index > item.member_index
            and receipt.source_path == here != receipt.target_path
            and not _put_back(file_store, other.member_operation_id)
        ):
            return True
    return False


def _layout_refusal(
    item: BatchFile,
    receipt: MetadataMutationReceipt,
    file_store: FileTransactionEventStore,
    restored: Mapping[Path, tuple[int, str] | None] | None = None,
    held: Set[Path] = frozenset(),
    stay: list[PlaylistLeft] | None = None,
) -> FileNote | None:
    """Why this file can't be put back now, or None. ``restored``: what the newer Undos of the
    row leave; ``held``: the names newer writes took songs from that stay as they are; ``stay``
    gets the playlists that its Undo leaves as they are."""

    from beatneat.application.artwork_mutation import ArtworkMutationError

    if restored is None or receipt.target_path not in restored:
        try:
            receipt.target_path.stat()
        except OSError as exc:
            try:
                missing = isinstance(exc, FileNotFoundError) and receipt.target_path.parent.is_dir()
            except OSError:
                missing = False
            if missing and receipt.target_path in held:
                return FileNote(
                    item.member_index, item.member_operation_id, item.name, NEWER_STANDS, CHANGED
                )
            if missing:
                return FileNote(
                    item.member_index,
                    item.member_operation_id,
                    item.name,
                    "The song is missing from its folder.",
                    SONG_MISSING,
                )
            return FileNote(
                item.member_index,
                item.member_operation_id,
                item.name,
                "The song could not be reached. Reconnect the folder and try again.",
                SONG_AWAY,
            )
    if _backup_away(receipt):
        # 0.8.65 verification: a backup folder that does not answer (a share that is away) is
        # neither released nor a sign the file changed.
        return FileNote(
            item.member_index, item.member_operation_id, item.name, BACKUP_AWAY, BACKUP_AWAY_KIND
        )
    from_history = backup_released(receipt.backup_path) and _in_history(receipt, file_store)
    if not from_history and backup_released(receipt.backup_path):
        # The backup is gone while its folder answers: the backup setting, backup retention or
        # a hand removed it (which is not recorded).
        return FileNote(
            item.member_index, item.member_operation_id, item.name, NO_BACKUP, NO_BACKUP_KIND
        )
    shared_lines = file_store.shared_playlist_lines
    try:
        try:
            left = MetadataMutationExecutor.check_undo_preview(
                receipt, restored or {}, shared_lines=shared_lines, from_history=from_history
            )
        except ChangedUndoTarget:
            layout = _before_saved_cover(receipt, file_store, restored or {})
            if layout is None:
                raise
            left = MetadataMutationExecutor.check_undo_preview(
                receipt, layout, shared_lines=shared_lines, from_history=from_history
            )
    except (ArtworkMutationError, MetadataMutationError, OSError) as exc:
        return FileNote(
            item.member_index,
            item.member_operation_id,
            item.name,
            failure_reason(exc, paths=_paths(item)),
            CHANGED,
        )
    if stay is not None:
        stay.extend(left)
    return None


def _before_saved_cover(
    receipt: MetadataMutationReceipt,
    file_store: FileTransactionEventStore,
    restored: Mapping[Path, tuple[int, str] | None],
) -> Mapping[Path, tuple[int, str] | None] | None:
    """Check the same saved cover that review.undo puts back before undoing tags.

    The preview is read-only, even if the cover committed before its record
    could be settled. The real Undo settles that record and verifies both writes.
    """
    from beatneat.application.artwork_mutation import receipt_from_committed_event
    from beatneat.application.saved_cover_writes import cover_written_with, lost_cover_write
    from beatneat.application.saved_covers import covers_waiting_after_apply
    from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
    from beatneat.db.reviewer_decision_repository import EMBEDDED_BY_KEY

    target = receipt.target_path.absolute()
    with file_store.session_factory() as session:
        written = cover_written_with(session, receipt.operation_id, target)
        embedded = None if written is None else written[1].document[EMBEDDED_BY_KEY]
        waiting = covers_waiting_after_apply(session, [target]) if written is None else []
    store = ArtworkTransactionEventStore(file_store.session_factory)
    if isinstance(embedded, dict):
        event = store.committed_apply(str(embedded["operation_id"]))
        if event is None:
            raise MetadataMutationError("The saved cover's write could not be verified.")
        cover = receipt_from_committed_event(event, verify_current_files=False)
        if store.undo_committed(cover.operation_id):
            return None
    else:
        saved = next((s for s in waiting if s.apply_operation_id == receipt.operation_id), None)
        if saved is None:
            return None
        recovered = lost_cover_write(file_store.session_factory, saved)
        if recovered is None:
            return None
        cover = recovered
    before = (cover.before.size_bytes, cover.before.sha256)
    if cover.source_path != target or before != (
        receipt.after.size_bytes,
        receipt.after.sha256_hex,
    ):
        raise MetadataMutationError("The saved cover does not belong to this write.")
    if target in restored:
        current = restored[target]
    else:
        seen = _identity(target)
        current = (seen.size_bytes, seen.sha256_hex)
    if current != (cover.after.size_bytes, cover.after.sha256):
        raise MetadataMutationError("The song was changed after Review wrote its cover.")
    backup = _identity(cover.backup_path)
    if (backup.size_bytes, backup.sha256_hex) != before:
        raise MetadataMutationError(
            "The backup of the song before its cover was written has changed."
        )
    return {**restored, target: before}


def _put_back(file_store: FileTransactionEventStore, member_id: str) -> bool:
    """Whether an Undo of the file's Apply has committed."""

    return any(undo.event_type in _COMMITTED for undo in file_store.undo_heads(member_id))


def _paths(item: BatchFile) -> tuple[Path, Path]:
    return (Path(item.source), Path(item.target))


def _mask_width(member_ids: Sequence[str]) -> int:
    # Keep the existing 256-bit format for Bulk Apply. Activity can fold up to 1,000 files.
    return max(_MASK_DIGITS, (len(member_ids) + 3) // 4)


def _confirmation(operation_id: str, member_ids: Sequence[str], offered: Sequence[int]) -> str:
    """The confirmation of a preview that offered the files at ``offered`` (their places in
    the batch): a SHA-256 of the batch and those files, then the places as a mask, so the run
    knows exactly which files the preview offered (also for Continue, which keeps it)."""

    places = sorted(set(offered))
    mask = sum(1 << place for place in places)
    return _digest(operation_id, [member_ids[place] for place in places]) + format(
        mask, f"0{_mask_width(member_ids)}x"
    )


def preview_scope(operation_id: str, preview: Mapping[str, object]) -> list[str]:
    """The exact changes to show and count, or none for a stale or incomplete reply.

    Older writers do not send ready_count. A Review preview includes all member IDs
    so its offered list can also be checked against the confirmation before asking.
    """
    files = preview.get("files")
    confirmation = preview.get("confirmation_id")
    if (
        preview.get("operation_id") != operation_id
        or preview.get("offered") is not True
        or not isinstance(confirmation, str)
        or not confirmation
        or not isinstance(files, list)
        or len(files) != preview.get("file_count")
    ):
        return []
    ready: list[str] = []
    for item in files:
        if not isinstance(item, dict) or not item.get("name"):
            return []
        member = item.get("member_operation_id")
        if not isinstance(member, str) or not member:
            return []
        if not item.get("refused_reason"):
            ready.append(member)
    if (
        not ready
        or len(set(ready)) != len(ready)
        or len(ready) != preview.get("ready_count", len(ready))
        or len(files) - len(ready) != preview.get("changed_count")
    ):
        return []
    if operation_id.startswith("activity-"):
        members = preview.get("group_members")
        if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
            return []
        indexes = _confirmed_indexes(confirmation, operation_id, members)
        if not indexes or ready != [members[i] for i in sorted(indexes, reverse=True)]:
            return []
    return ready


def _confirmed_indexes(
    confirmation_id: str, operation_id: str, member_ids: Sequence[str]
) -> frozenset[int] | None:
    """The places of the files a confirmation's preview offered, else None (not one of this
    batch's confirmations)."""

    if len(confirmation_id) != 64 + _mask_width(member_ids):
        return None
    try:
        mask = int(confirmation_id[64:], 16)
    except ValueError:
        return None
    if (
        mask <= 0
        or mask.bit_length() > len(member_ids)
        or confirmation_id[64:] != format(mask, f"0{_mask_width(member_ids)}x")
    ):
        return None
    places = [place for place in range(len(member_ids)) if mask >> place & 1]
    if confirmation_id[:64] != _digest(operation_id, [member_ids[place] for place in places]):
        return None
    return frozenset(places)


def _digest(operation_id: str, offered_ids: Sequence[str]) -> str:
    document = json.dumps(
        ["stopped_batch_undo", operation_id, list(offered_ids)], separators=(",", ":")
    )
    return hashlib.sha256(document.encode("utf-8")).hexdigest()


def _settlement(
    bulk_store: BulkFileTransactionEventStore,
    file_store: FileTransactionEventStore,
    operation_id: str,
) -> BatchSettlement | None:
    """The batch's counts once every file is settled, else None: the batch stays open. So does
    one with songs left whose playlists still name the old places (0.9.9)."""

    try:
        head = bulk_store.load_transaction(operation_id)[-1]
        settlement = settle_members(_member_ids(head), file_store)
        if settlement is None or not settlement.written:
            return settlement
        ended = replace(
            head, payload={k: v for k, v in head.payload.items() if k != BATCH_UNDO_KEY}
        )
        return settlement if waiting_playlists(ended, file_store) is None else None
    except Exception:
        return None


def _run_document(
    outcome: BatchUndoOutcome, state: str, started_at: datetime, total: int
) -> dict[str, object]:
    document: dict[str, object] = {
        "run_id": outcome.run_id,
        "state": state,
        "started_at": started_at.isoformat(),
        "file_count": total,
        "undone_count": len(outcome.undone),
        "refused_count": len(outcome.refused),
        "failed_count": len(outcome.failed),
        "left_out_count": len(outcome.left_out),
        "not_attempted_count": len(outcome.not_attempted),
        "undone_member_indexes": [item.member_index for item in outcome.undone][:256],
        "refused": [note.document() for note in outcome.refused[:_LISTED]],
        "failed": [note.document() for note in outcome.failed[:_LISTED]],
        "left_out": [note.document() for note in outcome.left_out[:_LISTED]],
        # 0.8.65 review: what the batch's row in Activity shows after the run.
        "not_offered_count": len(outcome.not_offered),
        "not_offered": [note.document() for note in outcome.not_offered[:_LISTED]],
        "put_back_meanwhile_count": outcome.put_back_meanwhile,
        "with_repairs": outcome.with_repairs,
        "repairs_undone_count": outcome.repairs_undone,
        "repair_problems": [note.document() for note in outcome.repair_problems[:_LISTED]],
        **(
            {PLAYLISTS_LEFT: list(outcome.playlists_left.values())[:_LISTED]}
            if outcome.playlists_left
            else {}
        ),
        "message": outcome.sentence(),
        **process_fields(),
    }
    if state != RUNNING:
        document["finished_at"] = datetime.now(UTC).isoformat()
    return document


def _record(
    bulk_store: BulkFileTransactionEventStore,
    operation_id: str,
    run: dict[str, object],
    *,
    settlement: BatchSettlement | None = None,
) -> None:
    head = bulk_store.load_transaction(operation_id)[-1]
    # While the run goes on the batch is open again (its settlement is no longer true); the
    # closing event counts it again and closes it when every file is settled.
    payload = {
        key: value for key, value in head.payload.items() if key not in MARKED_RESOLUTION_KEYS
    }
    if settlement is not None:
        payload.update(settlement.fields())
    payload[BATCH_UNDO_KEY] = run
    bulk_store.append(
        operation_id=head.operation_id,
        parent_operation_id=head.parent_operation_id,
        transaction_kind=head.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=payload,
    )


def _bounded(text: str) -> str:
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


__all__ = [
    "ALREADY_RUNNING",
    "BATCH_UNDO_KEY",
    "BatchFile",
    "BatchUndoOutcome",
    "BatchUndoPlan",
    "BatchUndoRowState",
    "FileNote",
    "close_interrupted_run",
    "expect_restored",
    "is_batch_undo_running",
    "plan_batch_undo",
    "row_state",
    "undo_stopped_batch",
]
