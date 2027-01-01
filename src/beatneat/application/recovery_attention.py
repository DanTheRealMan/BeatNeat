"""Read-only, cross-transaction explanation of states that need recovery attention."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from beatneat.application import filesystem_safety
from beatneat.application import recovery_availability as availability
from beatneat.application.artwork_recovery import (
    ArtworkRollForward,
    CoverIntentEvidence,
    CoverIntentRecheck,
    SupersedingCoverWrite,
    artwork_apply_write_is_complete,
    cover_intent_not_promoted,
    find_superseding_cover_write,
    recheck_intent_stage_artwork_apply,
    roll_forward_artwork_apply,
    supersede_never_promoted_cover_apply,
)
from beatneat.application.batch_settlement import (
    BatchSettlement,
    judge_stopped_batch,
    settle_stopped_batch,
    waiting_playlists,
)
from beatneat.application.batch_undo_runs import counts_as_running, running_mark
from beatneat.application.file_recovery import (
    FileRollForward,
    IntentRecheck,
    IntentStageEvidence,
    file_apply_write_is_complete,
    intent_stage_not_promoted,
    left_undo_stage,
    recheck_intent_stage_apply,
    recheck_stopped_apply,
    roll_forward_file_apply,
    stopped_apply_not_promoted,
)
from beatneat.application.superseded_after_promotion import (
    SupersedingLaterWrite,
    find_write_superseding_cover_apply,
    find_write_superseding_file_apply,
    supersede_cover_apply_after_promotion,
    supersede_file_apply_after_promotion,
)
from beatneat.application.superseded_apply import (
    SupersedingWrite,
    find_superseding_write,
    supersede_never_promoted_apply,
)
from beatneat.application.unwritten_playlists import UnwrittenPlaylists
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.filename_rename_repository import (
    FilenameRenameEvent,
    FilenameRenameEventStore,
    StoppedRename,
)
from beatneat.db.pending_file_recovery import marked_changes
from beatneat.db.recovery_resolution_fields import MARKED_RESOLVED, is_closed
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.application.filename_recovery import _Move
    from beatneat.db.engine import SessionFactory

_CONVERSION_KINDS = frozenset({"format_conversion", "audio_leveling", "lossless_conversion"})

RecoveryCategory = Literal["file", "artwork", "batch", "filename"]
RecoverySeverity = Literal["attention", "failure"]
RecoveryResolution = Literal["reconcile_inventory", "open_in_review"]
RecoveryReconciliationOutcome = Literal["reconciled", "blocked", "review_required"]
# 0.7.51: what a reconciliation recorded.
ReconcileResolution = Literal[
    "rolled_forward",
    "not_promoted",
    "superseded",
    "managed_duplicate",
    "settled_partial",
    "projected",
]


@dataclass(frozen=True, slots=True)
class RecoveryAttention:
    """One latest transaction state requiring inspection without authorizing a write.

    0.7.51: ``superseded_by_operation_id`` names the later committed write that supersedes a
    never-promoted file Apply (Reconcile inventory closes it), and ``interrupted_stage_path`` the
    incomplete staged copy Reconcile inventory moves into the recovery folder when it records an
    Apply interrupted at its intent as not promoted.
    """

    category: RecoveryCategory
    operation_id: str
    transaction_kind: str
    event_type: str
    stage: str
    severity: RecoverySeverity
    occurred_at: datetime
    path: str
    detail: str
    affected_paths: tuple[str, ...] = ()
    resolution_options: tuple[RecoveryResolution, ...] = ()
    superseded_by_operation_id: str | None = None
    interrupted_stage_path: str | None = None

    @property
    def album_move(self) -> bool:
        """The album journal owns recovery. File checks cannot settle it."""
        return self.transaction_kind in {"album_move", "album_move_undo"}

    @property
    def journal_settles(self) -> bool:
        """0.9.10: a journal of its own owns recovery, as for an album move. File checks can't
        settle it: ``detail`` says what a person can do."""
        return (
            self.album_move
            or self.transaction_kind in _CONVERSION_KINDS
            or (
                self.transaction_kind == "file_undo"
                and not _needs_attention(self.event_type)
                and self.interrupted_stage_path is not None
            )
        )


@dataclass(frozen=True, slots=True)
class RecoveryAttentionReport:
    """Current recovery-attention operations across every managed write service.

    0.8.61: ``marked_resolved`` lists the entries the user checked and marked as resolved
    (``application/recovery_check``): they need no attention and count in no total, and Check
    and resolve can undo each mark.
    """

    items: tuple[RecoveryAttention, ...] = ()
    marked_resolved: tuple[RecoveryAttention, ...] = ()

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def projection_blocked(self) -> int:
        return sum(item.severity == "attention" and not item.journal_settles for item in self.items)

    @property
    def recovery_required(self) -> int:
        return sum(item.severity == "failure" for item in self.items)


@dataclass(frozen=True, slots=True)
class RecoveryReconciliationItem:
    """Outcome for one exact selected operation without authorizing a media write.

    0.7.51: ``resolution`` says what was recorded (``rolled_forward``, ``not_promoted``,
    ``superseded``, ``managed_duplicate``, ``settled_partial``, ``projected``; ``None`` when
    nothing was), ``superseded_by_operation_id`` the superseding write, and
    ``interrupted_stage_recovery_path`` where an interrupted Apply's staged copy was moved.
    """

    operation_id: str
    category: RecoveryCategory
    outcome: RecoveryReconciliationOutcome
    detail: str
    resolution: ReconcileResolution | None = None
    superseded_by_operation_id: str | None = None
    interrupted_stage_recovery_path: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryReconciliationResult:
    """Count-aware result for an exact single- or multi-operation reconciliation request."""

    items: tuple[RecoveryReconciliationItem, ...]

    @property
    def reconciled(self) -> int:
        return sum(item.outcome == "reconciled" for item in self.items)

    @property
    def blocked(self) -> int:
        return sum(item.outcome == "blocked" for item in self.items)

    @property
    def review_required(self) -> int:
        return sum(item.outcome == "review_required" for item in self.items)

    @property
    def resolutions(self) -> dict[str, int]:
        """How many items each kind of resolution closed (0.7.51)."""

        counts: dict[str, int] = {}
        for item in self.items:
            if item.resolution is not None:
                counts[item.resolution] = counts.get(item.resolution, 0) + 1
        return counts


def _waiting_rename(event: FilenameRenameEvent) -> RecoveryAttention:
    """A Rename that a drive, a file in use or a locked library holds up. No path is read."""

    return replace(
        _rename_notice(event, ()),
        stage=WAITING_STAGE,
        severity="attention",
        detail=(
            "This Rename was interrupted and is waiting for a drive, a file or the library. "
            "Choose Try again now on Home."
        ),
    )


def album_move_notices(factory: SessionFactory, *, limit: int) -> list[RecoveryAttention]:
    """Name interrupted albums without opening the music drive or loading all their members."""
    from beatneat.application.move_without_copy import MoveWithoutCopy
    from beatneat.db.move_journal import OPEN_PHASES

    with factory() as session:
        # Activity can also read an older, read-only library before its next upgrade.
        db = session.connection()
        if not db.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE name='album_move_events'"
        ).first():
            return []
    moves = MoveWithoutCopy(factory)
    ids = set(moves.pending()) | set(moves.needing_attention())
    ids = {op for op in ids if not availability.is_running(op)}
    if not ids:
        return []
    # Recheck the head: the writer can finish a move between these reads. An interrupted
    # Undo has its own plan and no batch receipt, so it must not depend on that receipt.
    with factory() as session:
        rows = (
            session.connection()
            .exec_driver_sql(
                """
            SELECT p.operation_id, p.kind, e.phase, e.occurred_at,
                   json_extract(p.plan_document, '$.plan.members[0].source'),
                   json_extract(p.plan_document, '$.plan.members[0].target'),
                   json_extract(e.details, '$.reason')
            FROM album_move_plans p JOIN album_move_events e USING(operation_id)
            WHERE p.operation_id IN (SELECT value FROM json_each(?))
              AND e.event_index=(SELECT max(head.event_index) FROM album_move_events head
                                 WHERE head.operation_id=p.operation_id)
            ORDER BY e.sequence DESC LIMIT ?
            """,
                (json.dumps(sorted(ids)), limit),
            )
            .all()
        )
    items = []
    for op, kind, phase, stamp, source, target, reason in rows:
        stopped = phase == "RECOVERY_REQUIRED"
        if (not stopped and phase not in OPEN_PHASES) or availability.is_running(op):
            continue
        action = "Undo of an album move" if kind == "undo" else "Album move"
        path = source if isinstance(source, str) else ""
        names = f"{path} → {target}" if path and isinstance(target, str) else path or op
        if stopped:
            why = reason if isinstance(reason, str) and reason else "Check the files at both paths."
            detail = f"{action} needs attention. {names}. {why}"
        else:
            detail = (
                f"{action} is waiting. {names}. Reconnect the drive or close the program using "
                "the files. BeatNeat tries again at the next start."
            )
        items.append(
            RecoveryAttention(
                category="filename",
                operation_id=op,
                transaction_kind="album_move_undo" if kind == "undo" else "album_move",
                event_type=phase,
                stage="Recovery required" if stopped else WAITING_STAGE,
                severity="failure" if stopped else "attention",
                occurred_at=datetime.fromtimestamp(stamp / 1e9, UTC),
                path=path,
                detail=detail,
            )
        )
    return items


def conversion_notices(factory: SessionFactory, *, limit: int) -> list[RecoveryAttention]:
    """0.9.10: the conversions and levelings that no start can settle by itself. What their journal
    says names the files and what a person can do."""
    from beatneat.application.format_conversion_transactions import waits_for_a_person
    from beatneat.application.lossless_conversion import conversions_to_settle

    with factory() as session:
        # Activity can also read an older, read-only library before its next upgrade.
        found = session.connection().exec_driver_sql(
            "SELECT count(*) FROM sqlite_master "
            "WHERE name IN ('format_conversion_events', 'lossless_conversion_events')"
        )
        if found.scalar() != 2:
            return []
    items = [
        RecoveryAttention(
            category="file",
            operation_id=entry.entry_id,
            transaction_kind=(
                "audio_leveling"
                if entry.started.get("write_kind") == "audio_leveling"
                else "format_conversion"
            ),
            event_type=entry.state,
            stage="Recovery required",
            severity="failure",
            occurred_at=entry.updated_at,
            path=entry.scope,
            detail=entry.message,
        )
        for entry in waits_for_a_person(factory, limit=limit)
    ]
    items.extend(
        RecoveryAttention(
            category="file",
            operation_id=event.operation_id,
            transaction_kind="lossless_conversion",
            event_type=event.event_type,
            stage="Recovery required",
            severity="failure",
            occurred_at=event.occurred_at,
            path=event.source_path,
            detail=said,
        )
        for event, said in conversions_to_settle(factory, limit=limit)
    )
    return items


_FILES_NAMED = 5
_SAME = "same bytes"


def _rename_problem(move: _Move, row: Mapping[str, object]) -> str | None:
    """What a person has to look at for one file of a stopped Rename, or None when it is whole.

    ``row`` is what the recovery found when it stopped. Nothing is read again.
    """
    found = [(row.get("old"), move.old), (row.get("new"), move.new)]
    for state, path in found:
        if state == "different bytes":
            return f"{path} now has different contents."
    for state, path in found:
        if state not in (_SAME, "absent"):
            return f"{path} could not be checked."
    places = [path for state, path in found if state == _SAME]
    if not places:
        kept = f" Its backup is {move.backup}." if row.get("backup") == _SAME else ""
        return f"{move.old} is missing, also under its new name.{kept}"
    if len(places) == 2 and not move.copy:
        return f"{move.old} is there a second time as {move.new}."
    if row.get("stage", "absent") != "absent":
        return f"{places[0]} is whole. An unfinished copy is left at {move.stage}."
    return None if row.get("backup") == _SAME else f"The backup of {places[0]} is gone or changed."


def _rename_notice(
    event: FilenameRenameEvent, report: Sequence[dict[str, object]]
) -> RecoveryAttention:
    """A stopped Rename in a few sentences. ``affected_paths`` keeps every path for the check."""
    from beatneat.application.filename_recovery import _moves
    from beatneat.application.filename_rename import FilenameRenameError, _deserialize_plan

    undo = event.transaction_kind == "filename_undo"
    lines = [
        f"{'An Undo of a Rename' if undo else 'A Rename'} stopped in the middle and could not be "
        "finished or taken back."
    ]
    reason = str(report[0].get("reason") or "") if report else ""
    to_check: list[str] = []
    whole: list[str] = []
    problems: list[str] = []
    moved = 0
    try:
        plan = _deserialize_plan(str(event.payload.get("plan_document")))
        rows = {row.get("index"): row for row in report}
        moves = _moves(plan, event)
        for move in moves:
            row = rows.get(move.index, {})
            names = [
                str(getattr(move, role))
                for role in ("old", "new", "backup", "stage", "held")
                if role not in ("stage", "held") or row.get(role, "absent") != "absent"
            ]
            if problem := _rename_problem(move, row):
                problems.append(problem)
                to_check.extend(names)
            else:
                moved += row.get("new") == _SAME
                whole.extend(names)
        # The list below names the file anyway.
        if reason and not any(path in reason for path in to_check):
            lines.append(reason)
        lines.extend(problems[:_FILES_NAMED])
        if (more := len(problems) - _FILES_NAMED) > 0:
            lines.append(f"{more:,} more need a look. Check and resolve lists them first.")
        if rest := len(moves) - len(problems):
            done, left = ("original", "new") if undo else ("new", "old")
            lines.append(
                f"{rest:,} {'other ' if problems else ''}file{' is' if rest == 1 else 's are'} "
                f"whole: {moved:,} under the {done} name and {rest - moved:,} under the {left} one."
            )
        if playlists := [str(edit.path) for edit in plan.playlist_edits]:
            more = len(playlists) - 1
            lines.append(
                f"Check the playlist {playlists[0]}{f' and {more:,} more' if more else ''}."
            )
            whole.extend(playlists)
    except (FilenameRenameError, ValueError, TypeError, KeyError):
        lines.extend((reason, "The saved list of its files can't be read."))
    paths = (*to_check, *whole)
    lines.append(
        "Keep every copy and the backups until you have checked the files. Then rescan their "
        "folders before a new preview."
    )
    return RecoveryAttention(
        category="filename",
        operation_id=event.operation_id,
        transaction_kind=event.transaction_kind,
        event_type=event.event_type,
        stage="Recovery required",
        severity="failure",
        occurred_at=event.occurred_at,
        path=paths[0] if paths else "",
        affected_paths=paths,
        detail=" ".join(line for line in lines if line),
    )


def _judge_rename(stopped: StoppedRename) -> RecoveryAttention:
    item = _rename_notice(stopped.event, stopped.report)
    return _marked_resolved(item) if stopped.marked_resolved else item


def _copy_warning(path: Path) -> str:
    from beatneat.ui.messages_pages import ACTIVITY_UNDO_COPY

    return ACTIVITY_UNDO_COPY(path=str(path))


def _undo_copy_notice(event: FileTransactionEvent) -> RecoveryAttention | None:
    path = left_undo_stage(event)
    if path is None:
        return None
    return RecoveryAttention(
        category="file",
        operation_id=event.operation_id,
        transaction_kind=event.transaction_kind,
        event_type=event.event_type,
        stage="Recovery required",
        severity="failure",
        occurred_at=event.occurred_at,
        path=str(path),
        detail=_copy_warning(path),
        affected_paths=(str(path),),
        interrupted_stage_path=str(path),
    )


class RecoveryAttentionService:
    """Inspect current append-only transaction heads without retrying or changing files."""

    def __init__(
        self,
        *,
        file_store: FileTransactionEventStore,
        artwork_store: ArtworkTransactionEventStore,
        bulk_store: BulkFileTransactionEventStore,
        duplicate_recovery_store: DuplicateRecoveryEventStore | None = None,
    ) -> None:
        self._file_store = file_store
        self._artwork_store = artwork_store
        self._bulk_store = bulk_store
        self._duplicate_recovery_store = duplicate_recovery_store
        factory = getattr(file_store, "session_factory", None)
        self._renames = FilenameRenameEventStore(factory) if factory is not None else None
        self._factory = factory

    def inspect(self, *, limit: int = 1000) -> RecoveryAttentionReport:
        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Recovery attention limit must be between 1 and 1000.")
        items: list[RecoveryAttention] = []
        resolved = self._given_up()
        if self._factory is not None:
            items.extend(album_move_notices(self._factory, limit=limit))
            items.extend(conversion_notices(self._factory, limit=limit))
            for undo in self._file_store.stopped_undos():
                if not _needs_attention(undo.event_type) and (notice := _undo_copy_notice(undo)):
                    items.append(notice)
        if self._renames is not None:
            items.extend(
                _waiting_rename(event)
                for event in self._renames.list_incomplete(deferred_only=True)
            )
            for stopped in self._renames.stopped(limit=limit):
                (resolved if stopped.marked_resolved else items).append(_judge_rename(stopped))
        heads: list[tuple[RecoveryCategory, object]] = [
            *(("file", event) for event in self._file_store.list_attention(limit=limit)),
            *(("artwork", event) for event in self._artwork_store.list_attention(limit=limit)),
            *(("batch", event) for event in self._bulk_store.list_attention(limit=limit)),
        ]
        for category, event in heads:
            item = self._judge(category, event)
            if item is None:
                continue
            (resolved if item.stage == MARKED_RESOLVED_STAGE else items).append(item)
        items.sort(key=lambda item: item.occurred_at, reverse=True)
        resolved.sort(key=lambda item: item.occurred_at, reverse=True)
        return RecoveryAttentionReport(tuple(items[:limit]), tuple(resolved[:limit]))

    def inspect_one(self, operation_id: str) -> RecoveryAttention | None:
        """One operation as ``inspect`` reports it (0.8.61: Check and resolve), else None: an
        operation that needs no attention, or that no journal knows. Read-only."""

        if not isinstance(operation_id, str) or not operation_id:
            return None
        if given_up := self._given_up(operation_id):
            return given_up[0]
        file_events = self._file_store.load_transaction(operation_id)
        if file_events and _needs_attention(file_events[-1].event_type):
            return self._judge("file", file_events[-1])
        if (
            file_events
            and any(
                event.event_type
                in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED", "RECOVERY_REQUIRED"}
                for event in file_events
            )
            and (notice := _undo_copy_notice(file_events[-1]))
        ):
            return notice
        artwork_events = self._artwork_store.list_events(operation_id)
        if artwork_events and _needs_attention(artwork_events[-1].event_type):
            return self._judge("artwork", artwork_events[-1])
        bulk_events = self._bulk_store.load_transaction(operation_id)
        if bulk_events and _needs_attention(bulk_events[-1].event_type):
            return self._judge("batch", bulk_events[-1])
        if self._renames is not None:
            stopped = self._renames.stopped_one(operation_id)
            if stopped is not None:
                return _judge_rename(stopped)
            for waiting in self._renames.list_incomplete(deferred_only=True):
                if waiting.operation_id == operation_id:
                    return _waiting_rename(waiting)
        return None

    def _given_up(self, operation_id: str | None = None) -> list[RecoveryAttention]:
        """The waiting changes a person marked as resolved. Their journals stay as they are."""

        if self._renames is None or self._factory is None:
            return []
        items = []
        for mark in marked_changes(self._factory, operation_id):
            op = mark.operation_id
            if mark.family == "rename":
                item = _waiting_rename(self._renames.load_transaction(op)[-1])
            elif mark.family == "file":
                item = _from_file(self._file_store.load_transaction(op)[-1])
            elif mark.family == "artwork":
                item = _from_artwork(self._artwork_store.list_events(op)[-1])
            else:
                item = _from_bulk(self._bulk_store.load_transaction(op)[-1], self._file_store)
            items.append(
                replace(
                    _marked_resolved(item),
                    detail=(
                        "You marked this waiting change as resolved, so BeatNeat stopped "
                        "trying. No file was changed. Check and resolve can undo the mark; then "
                        "the change waits again."
                    ),
                )
            )
        return items

    def _judge(self, category: RecoveryCategory, event: object) -> RecoveryAttention | None:
        """One journal head as an attention item, a marked-resolved item, or None (closed)."""

        if category == "file":
            return self._judge_file(cast(FileTransactionEvent, event))
        if category == "artwork":
            return self._judge_artwork(cast(ArtworkTransactionEvent, event))
        return self._judge_bulk(cast(BulkFileTransactionEvent, event))

    def _judge_file(self, file_event: FileTransactionEvent) -> RecoveryAttention | None:
        if file_event.payload.get("recovery_resolution") == MARKED_RESOLVED:
            return _marked_resolved(_from_file(file_event))
        if is_closed(file_event.payload):
            return None
        write_complete = self._file_write_is_complete(file_event)
        not_promoted: IntentStageEvidence | None = None
        stopped = False
        superseding: SupersedingWrite | None = None
        later: SupersedingLaterWrite | None = None
        if (
            not write_complete
            and file_event.event_type == "RECOVERY_REQUIRED"
            and file_event.transaction_kind in {"file_apply", "file_undo"}
        ):
            # 0.7.51: an Apply interrupted at its intent that its files prove not promoted,
            # else one a later committed write of its file superseded (0.7.55: an Undo
            # interrupted at its intent too; supersession is an Apply rule).
            events = self._file_store.load_transaction(file_event.operation_id)
            not_promoted = intent_stage_not_promoted(events)
            # 0.8.65 (ASF3): one that stopped after its staged copy while its files did not
            # answer, and that left nothing in its file.
            stopped = (
                not_promoted is None
                and file_event.transaction_kind == "file_apply"
                and stopped_apply_not_promoted(events)
            )
            if not_promoted is None and not stopped and file_event.transaction_kind == "file_apply":
                superseding = find_superseding_write(self._file_store, events)
                if superseding is None:
                    # 0.8.61: an Apply past its intent a later write of its file superseded.
                    later = find_write_superseding_file_apply(self._file_store, events)
        can_reconcile = (
            write_complete
            or not_promoted is not None
            or stopped
            or superseding is not None
            or later is not None
            or _managed_duplicate_resolution(file_event, self._duplicate_recovery_store) is not None
        )
        item = _from_file(
            file_event,
            can_reconcile_required=can_reconcile,
            write_complete=write_complete,
            not_promoted=not_promoted,
            stopped=stopped,
            superseding=superseding,
            later=later,
        )
        if not_promoted is None and (path := left_undo_stage(file_event)) is not None:
            return replace(
                item,
                detail=f"{item.detail} {_copy_warning(path)}",
                interrupted_stage_path=str(path),
                affected_paths=(*item.affected_paths, str(path)),
            )
        return item

    def _judge_bulk(self, bulk_event: BulkFileTransactionEvent) -> RecoveryAttention | None:
        if bulk_event.payload.get("recovery_resolution") == MARKED_RESOLVED:
            return _marked_resolved(_from_bulk(bulk_event, self._file_store))
        if is_closed(bulk_event.payload, batch=True):
            return None
        if counts_as_running(bulk_event.payload, _sessions_of(self._bulk_store)):
            # 0.8.65 review: its batch Undo runs; Activity shows it as being undone, and the run
            # closes it when it ends. Nothing is wrong with it meanwhile. In the process that
            # writes, only its own run counts (a reused process number blocks nothing).
            return None
        settlement, waiting = judge_stopped_batch(bulk_event, self._file_store)
        if waiting is not None:
            # 0.9.9: its files are settled, but a playlist still names songs it moved. Only the
            # songs' way back or right lines close it, so it is not offered as settled.
            return replace(_from_bulk(bulk_event, self._file_store), detail=waiting.detail())
        return _from_bulk(
            bulk_event,
            self._file_store,
            can_reconcile_required=settlement is not None,
            undo_interrupted=running_mark(bulk_event.payload) is not None,
        )

    def _judge_artwork(self, artwork_event: ArtworkTransactionEvent) -> RecoveryAttention | None:
        if artwork_event.payload.get("recovery_resolution") == MARKED_RESOLVED:
            return _marked_resolved(_from_artwork(artwork_event))
        if is_closed(artwork_event.payload):
            return None
        artwork_complete = self._artwork_write_is_complete(artwork_event)
        cover_not_promoted: CoverIntentEvidence | None = None
        cover_superseding: SupersedingCoverWrite | None = None
        cover_later: SupersedingLaterWrite | None = None
        if (
            not artwork_complete
            and artwork_event.event_type == "RECOVERY_REQUIRED"
            and artwork_event.transaction_kind == "artwork_apply"
        ):
            # 0.7.55: a cover Apply interrupted at its intent, as for file Applies.
            cover_events = self._artwork_store.list_events(artwork_event.operation_id)
            cover_not_promoted = cover_intent_not_promoted(cover_events)
            if cover_not_promoted is None:
                cover_superseding = find_superseding_cover_write(self._artwork_store, cover_events)
                if cover_superseding is None:
                    # 0.8.61: a cover Apply past its intent (a rollback started, too).
                    cover_later = find_write_superseding_cover_apply(
                        self._artwork_store, cover_events
                    )
        return _from_artwork(
            artwork_event,
            write_complete=artwork_complete,
            not_promoted=cover_not_promoted,
            superseding=cover_superseding,
            later=cover_later,
        )

    def reconcile_inventory(
        self,
        operation_ids: Sequence[str],
        *,
        project_file: Callable[[str], object],
        project_artwork: Callable[[str], object],
    ) -> RecoveryReconciliationResult:
        """Reconcile already-durable projections; never retry or authorize a media write."""

        requested = tuple(dict.fromkeys(operation_ids))
        if not requested or len(requested) > 256:
            raise ValueError("Select between 1 and 256 recovery operations.")
        current = {item.operation_id: item for item in self.inspect().items}
        # 0.8.65: a batch is judged after the files selected with it, and judged again at
        # its turn, so selecting a stopped batch together with its files closes all of them
        # at once. The results keep the order they were asked in.
        batches = {
            operation_id
            for operation_id in requested
            if (item := current.get(operation_id)) is not None and item.category == "batch"
        }
        ordered = (
            *(operation_id for operation_id in requested if operation_id not in batches),
            *(operation_id for operation_id in requested if operation_id in batches),
        )
        results: list[RecoveryReconciliationItem] = []
        for operation_id in ordered:
            attention = (
                self.inspect_one(operation_id)
                if operation_id in batches
                else current.get(operation_id)
            )
            if attention is None and self._batch_undo_runs(operation_id):
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="batch",
                        outcome="blocked",
                        detail=(
                            "Its Undo is running and closes the batch when it ends; nothing "
                            "was changed."
                        ),
                    )
                )
                continue
            if attention is None:
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="file",
                        outcome="reconciled",
                        detail="The operation no longer requires recovery attention.",
                    )
                )
                continue
            waiting = self._waiting_playlists(operation_id) if operation_id in batches else None
            if waiting is not None:
                # 0.9.9: right lines close it. Nothing is put back from here: that writes files.
                closed = self._resolve_settled_partial_batch(operation_id)
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="batch",
                        outcome="blocked" if closed is None else "reconciled",
                        detail=(
                            waiting.undo_refusal() or waiting.detail()
                            if closed is None
                            else f"The stopped batch was closed: {closed.sentence()}. No playlist "
                            "names a song at its old place any more; no media file was written."
                        ),
                        resolution=None if closed is None else "settled_partial",
                    )
                )
                continue
            if (
                "reconcile_inventory" not in attention.resolution_options
                and attention.category == "batch"
                and attention.event_type == "RECOVERY_REQUIRED"
            ):
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="batch",
                        outcome="blocked",
                        detail=(
                            "A file of this batch still needs recovery, so the batch stays "
                            "open. Reconcile that file first; no media write was attempted."
                        ),
                    )
                )
                continue
            if attention.journal_settles:
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category=attention.category,
                        outcome="blocked",
                        detail=attention.detail,
                    )
                )
                continue
            if "reconcile_inventory" not in attention.resolution_options:
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category=attention.category,
                        outcome="review_required",
                        detail=(
                            "This state cannot be resolved from Activity. Open the affected file "
                            "in Review to create fresh authority."
                        ),
                    )
                )
                continue
            if (
                attention.category == "file"
                and attention.event_type == "RECOVERY_REQUIRED"
                and attention.transaction_kind == "file_undo"
            ):
                # 0.7.55: an Undo interrupted at its intent (its own copy set aside).
                undo_recheck = recheck_intent_stage_apply(self._file_store, operation_id)
                if undo_recheck is not None:
                    results.append(_rechecked_item(operation_id, undo_recheck, operation="Undo"))
                else:
                    results.append(
                        RecoveryReconciliationItem(
                            operation_id=operation_id,
                            category="file",
                            outcome="blocked",
                            detail=(
                                "The file evidence no longer proves this state; it was left as "
                                "it is and no media write was attempted."
                            ),
                        )
                    )
                continue
            if attention.category == "file" and attention.event_type == "RECOVERY_REQUIRED":
                rolled_forward = roll_forward_file_apply(self._file_store, operation_id)
                if rolled_forward is not None:
                    results.append(_rolled_forward_item(operation_id, rolled_forward, project_file))
                    continue
                # 0.7.51: an Apply interrupted at its intent that its files prove not promoted
                # (its own incomplete staged copy goes to the recovery folder), else one a later
                # committed write of its file superseded. Neither writes media.
                recheck = recheck_intent_stage_apply(self._file_store, operation_id)
                if recheck is not None:
                    results.append(_rechecked_item(operation_id, recheck))
                    continue
                # 0.8.65 (ASF3): stopped after its staged copy, and nothing of it in its file.
                stopped = recheck_stopped_apply(self._file_store, operation_id)
                if stopped is not None:
                    results.append(_stopped_item(operation_id, stopped))
                    continue
                superseded = supersede_never_promoted_apply(self._file_store, operation_id)
                if superseded is not None:
                    results.append(_superseded_item(operation_id, superseded))
                    continue
                # 0.8.61: an Apply past its intent that a later write of its file superseded.
                later = supersede_file_apply_after_promotion(self._file_store, operation_id)
                if later is not None:
                    results.append(_superseded_later_item(operation_id, "file", later))
                    continue
                resolved = self._resolve_managed_duplicate(operation_id)
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="file",
                        outcome="reconciled" if resolved else "blocked",
                        detail=(
                            "The obsolete transaction was closed using its exact managed-recovery "
                            "copy and current duplicate target; no media write was attempted."
                            if resolved
                            else "The file evidence no longer proves this state; it was left as "
                            "it is and no media write was attempted."
                        ),
                        resolution="managed_duplicate" if resolved else None,
                    )
                )
                continue
            if attention.category == "artwork" and attention.event_type == "RECOVERY_REQUIRED":
                # 0.7.39: only an Apply whose exact bytes prove its cover write offers this.
                rolled_artwork = roll_forward_artwork_apply(self._artwork_store, operation_id)
                if rolled_artwork is None:
                    # 0.7.55: a cover Apply interrupted at its intent: not promoted (its own
                    # incomplete copy set aside), else superseded by a later committed write.
                    cover_recheck = recheck_intent_stage_artwork_apply(
                        self._artwork_store, operation_id
                    )
                    if cover_recheck is not None:
                        results.append(_rechecked_cover_item(operation_id, cover_recheck))
                        continue
                    cover_superseded = supersede_never_promoted_cover_apply(
                        self._artwork_store, operation_id
                    )
                    if cover_superseded is not None:
                        results.append(_superseded_cover_item(operation_id, cover_superseded))
                        continue
                    # 0.8.61: past its intent (a rollback started, too), then superseded.
                    cover_later = supersede_cover_apply_after_promotion(
                        self._artwork_store, operation_id
                    )
                    if cover_later is not None:
                        results.append(_superseded_later_item(operation_id, "artwork", cover_later))
                        continue
                results.append(
                    _rolled_forward_artwork_item(operation_id, rolled_artwork, project_artwork)
                )
                continue
            if attention.category == "batch" and attention.event_type == "RECOVERY_REQUIRED":
                # 0.8.65: the counts say what became of each file (written, put back, not
                # started): a file the batch put back is no longer counted as written.
                settlement = self._resolve_settled_partial_batch(operation_id)
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category="batch",
                        outcome="reconciled" if settlement is not None else "blocked",
                        detail=(
                            f"The stopped batch was closed: {settlement.sentence()}. Each "
                            "written file keeps its own Undo; no media file was written."
                            if settlement is not None
                            else (
                                "A file of this batch still needs recovery, so the batch "
                                "stays open; no media write was attempted."
                            )
                        ),
                        resolution="settled_partial" if settlement is not None else None,
                    )
                )
                continue
            project = project_file if attention.category == "file" else project_artwork
            try:
                project(operation_id)
            except (OSError, RuntimeError, TypeError, ValueError):
                results.append(
                    RecoveryReconciliationItem(
                        operation_id=operation_id,
                        category=attention.category,
                        outcome="blocked",
                        detail=(
                            "Exact file revalidation still blocks inventory reconciliation; "
                            "no media write was attempted."
                        ),
                    )
                )
            else:
                results.append(self._recorded_item(operation_id, attention.category))
        by_operation = {item.operation_id: item for item in results}
        return RecoveryReconciliationResult(
            tuple(by_operation[operation_id] for operation_id in requested)
        )

    def _recorded_item(
        self, operation_id: str, category: RecoveryCategory
    ) -> RecoveryReconciliationItem:
        """What recording a finished write came to (0.9.11: its song may have changed since)."""

        events = self._file_store.load_transaction(operation_id) if category == "file" else ()
        closed = bool(events) and is_closed(events[-1].payload)
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category=category,
            outcome="reconciled",
            detail=(
                "Something else changed the file after BeatNeat wrote it. The Library shows the "
                "file as it is now, so this change was closed and has no Undo; no media file was "
                "written."
                if closed
                else "The durable file state was reconciled into Library and Review."
            ),
            resolution="superseded" if closed else "projected",
        )

    def _file_write_is_complete(self, event: FileTransactionEvent) -> bool:
        """A recovery-required Apply whose exact bytes prove the write (0.7.38, read-only)."""

        if event.event_type != "RECOVERY_REQUIRED" or event.transaction_kind != "file_apply":
            return False
        return file_apply_write_is_complete(self._file_store.load_transaction(event.operation_id))

    def _artwork_write_is_complete(self, event: ArtworkTransactionEvent) -> bool:
        """A recovery-required cover Apply whose exact bytes prove it (0.7.39, read-only)."""

        if event.event_type != "RECOVERY_REQUIRED" or event.transaction_kind != "artwork_apply":
            return False
        return artwork_apply_write_is_complete(self._artwork_store.list_events(event.operation_id))

    def _resolve_managed_duplicate(self, operation_id: str) -> bool:
        events = self._file_store.load_transaction(operation_id)
        if not events:
            return False
        latest = events[-1]
        recovery_operation_id = _managed_duplicate_resolution(
            latest, self._duplicate_recovery_store
        )
        if recovery_operation_id is None:
            return False
        self._file_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_INTENT",
            payload=latest.payload,
        )
        payload = {
            **latest.payload,
            "recovery_resolution": "superseded",
            "superseded_by_recovery_operation_id": recovery_operation_id,
        }
        self._file_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_REQUIRED",
            payload=payload,
        )
        return True

    def _resolve_settled_partial_batch(self, operation_id: str) -> BatchSettlement | None:
        return settle_stopped_batch(self._bulk_store, self._file_store, operation_id)

    def _waiting_playlists(self, operation_id: str) -> UnwrittenPlaylists | None:
        """0.9.9: the playlists a stopped batch never updated for songs it moved, or None."""

        events = self._bulk_store.load_transaction(operation_id)
        return waiting_playlists(events[-1], self._file_store) if events else None

    def _batch_undo_runs(self, operation_id: str) -> bool:
        """Whether ``operation_id`` is a batch whose batch Undo may be running (0.8.65 review)."""

        events = self._bulk_store.load_transaction(operation_id)
        return bool(events) and counts_as_running(
            events[-1].payload, _sessions_of(self._bulk_store)
        )


def _sessions_of(store: object) -> object:
    """The sessions a journal store reads through, if it says (a stand-in may not): whether this
    process writes that database decides how a batch Undo's running mark counts."""

    return getattr(store, "session_factory", None)


def _state(event_type: str) -> tuple[str, RecoverySeverity, str]:
    if event_type == "RECOVERY_REQUIRED":
        return (
            "Recovery required",
            "failure",
            "The latest filesystem state could not be classified safely. No automatic file "
            "change will be attempted from Activity.",
        )
    if event_type == "FILESYSTEM_COMMITTED":
        return (
            "Inventory projection pending",
            "attention",
            "The file write is already durable, but Library and Review have not recorded the "
            "verified result yet.",
        )
    if event_type == "PROJECTION_INTENT":
        return (
            "Inventory projection blocked",
            "attention",
            "The file write is already durable, but source revalidation or MP3 inspection "
            "prevented Library and Review from recording it.",
        )
    if event_type == "PROJECTION_UPDATED":
        return (
            "Commit finalization pending",
            "attention",
            "Library projection was recorded, but the final committed transaction marker is "
            "still pending.",
        )
    return (
        "Interrupted transaction",
        "failure",
        "The operation did not reach a terminal state. Startup recovery could not complete it "
        "without guessing.",
    )


def _rolled_forward_item(
    operation_id: str,
    rolled_forward: FileRollForward,
    project: Callable[[str], object],
) -> RecoveryReconciliationItem:
    """Report one Apply recorded as committed from its exact bytes (0.7.38)."""

    copy_note = {
        "absent": "",
        "removed": (
            f' Its hidden rollback copy "{rolled_forward.rollback_copy.name}", which held '
            "exactly the original bytes the verified backup keeps, was removed."
        ),
        "kept": (
            f' The hidden file "{rolled_forward.rollback_copy}" was kept: it is not exactly '
            "this Apply's original bytes or could not be removed."
        ),
    }[rolled_forward.rollback_copy_outcome]
    try:
        project(operation_id)
    except (OSError, RuntimeError, TypeError, ValueError):
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="file",
            outcome="blocked",
            detail=(
                "The file holds exactly the bytes this Apply wrote, so the write was recorded as "
                "committed, but Library and Review projection is still blocked; no media file "
                "was written." + copy_note
            ),
            resolution="rolled_forward",
        )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="file",
        outcome="reconciled",
        detail=(
            "The file holds exactly the bytes this Apply wrote and its backup the exact "
            "original, so the write was recorded as committed and reconciled into Library and "
            "Review; no media file was written." + copy_note
        ),
        resolution="rolled_forward",
    )


def _rechecked_cover_item(
    operation_id: str, recheck: CoverIntentRecheck
) -> RecoveryReconciliationItem:
    """Report one cover Apply interrupted at its intent, re-evaluated from its files (0.7.55)."""

    stage = recheck.interrupted_stage
    stage_note = (
        ""
        if stage is None
        else f' Its incomplete copy was moved to "{stage.recovery_path}" (receipt '
        f'"{stage.receipt_path}"); nothing was deleted.'
    )
    if recheck.outcome != "RECOVERED_NOT_PROMOTED":
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="artwork",
            outcome="blocked",
            detail=(
                "The file or its backup changed while the interrupted cover Apply was checked "
                "again, so it stays recovery-required; no media write was attempted." + stage_note
            ),
            interrupted_stage_recovery_path=None if stage is None else stage.recovery_path,
        )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="artwork",
        outcome="reconciled",
        detail=(
            "This cover Apply stopped before it prepared its staged copy and published nothing: "
            "the file still holds exactly its original bytes, so it was recorded as not promoted "
            "and the cover can be applied again; no media file was written." + stage_note
        ),
        resolution="not_promoted",
        interrupted_stage_recovery_path=None if stage is None else stage.recovery_path,
    )


def _superseded_cover_item(
    operation_id: str, superseded: SupersedingCoverWrite
) -> RecoveryReconciliationItem:
    """Report one never-promoted cover Apply closed as superseded by a later write (0.7.55)."""

    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="artwork",
        outcome="reconciled",
        detail=(
            "This cover Apply stopped at its intent and never changed the file; the later "
            f"committed {superseded.superseded_by_kind} write {superseded.superseded_by} "
            "started from exactly its recorded bytes, so it was closed as superseded; no media "
            "file was written."
        ),
        resolution="superseded",
        superseded_by_operation_id=superseded.superseded_by,
    )


def _rechecked_item(
    operation_id: str, recheck: IntentRecheck, *, operation: str = "Apply"
) -> RecoveryReconciliationItem:
    """Report one Apply (0.7.55: or Undo) interrupted at its intent, re-evaluated (0.7.51)."""

    stage = recheck.interrupted_stage
    stage_note = (
        ""
        if stage is None
        else f' Its incomplete staged copy was moved to "{stage.recovery_path}" (receipt '
        f'"{stage.receipt_path}"); nothing was deleted.'
    )
    if recheck.outcome != "RECOVERED_NOT_PROMOTED":
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="file",
            outcome="blocked",
            detail=(
                f"The file, its backup or its target changed while the interrupted {operation} "
                "was checked again, so it stays recovery-required; no media write was attempted."
                + stage_note
            ),
            interrupted_stage_recovery_path=None if stage is None else stage.recovery_path,
        )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="file",
        outcome="reconciled",
        detail=(
            f"This {operation} stopped before it prepared its staged copy and published nothing: "
            "the file still holds exactly the bytes it started from, so it was recorded as not "
            "promoted and it can be run again; no media file was written." + stage_note
        ),
        resolution="not_promoted",
        interrupted_stage_recovery_path=None if stage is None else stage.recovery_path,
    )


def _stopped_item(operation_id: str, outcome: str) -> RecoveryReconciliationItem:
    """Report one Apply that stopped after its staged copy, checked again (0.8.65, ASF3)."""

    if outcome != "RECOVERED_NOT_PROMOTED":
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="file",
            outcome="blocked",
            detail=(
                "The song, its backup or the copy this Apply left changed while it was checked "
                "again, so it stays recovery-required; no media write was attempted."
            ),
        )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="file",
        outcome="reconciled",
        detail=(
            "The song still holds exactly its original bytes, so this Apply was recorded as not "
            "written and it can be applied again. The copy it had prepared was moved to the "
            "recovery folder, or, for a new name, removed; no song was written."
        ),
        resolution="not_promoted",
    )


def _superseded_item(operation_id: str, superseded: SupersedingWrite) -> RecoveryReconciliationItem:
    """Report one never-promoted Apply closed as superseded by a later write (0.7.51)."""

    between = (
        ""
        if not superseded.chain
        else f" after {len(superseded.chain)} other journaled write(s) of the file"
    )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="file",
        outcome="reconciled",
        detail=(
            "This Apply stopped at its intent and never changed the file; the later committed "
            f"write {superseded.superseded_by}{between} started from bytes the journal accounts "
            "for, so it was closed as superseded; no media file was written."
        ),
        resolution="superseded",
        superseded_by_operation_id=superseded.superseded_by,
    )


def _left_copies_step(event: FileTransactionEvent) -> str:
    """Name a stopped Apply's verified copies on systems without safe removal of those files."""

    source, target, staged = (event.payload.get(key) for key in ("source", "target", "staged"))
    left = [
        str(path)
        for path in (staged, None if target == source else target)
        if isinstance(path, str) and path and Path(path).exists()
    ]
    named = " and ".join(f'"{path}"' for path in left)
    which = "the copy it left" if len(left) < 2 else "the copies it left"
    return (
        f"On this system BeatNeat can't remove {which}"
        + (f": {named}" if named else "")
        + ". Remove only what is named here, never the song itself. Reconcile inventory then "
        "records the Apply as not written, and it can be applied again."
    )


def _from_file(
    event: FileTransactionEvent,
    *,
    can_reconcile_required: bool = False,
    write_complete: bool = False,
    not_promoted: IntentStageEvidence | None = None,
    stopped: bool = False,
    superseding: SupersedingWrite | None = None,
    later: SupersedingLaterWrite | None = None,
) -> RecoveryAttention:
    stage, severity, detail = _state(event.event_type)
    if write_complete:
        # 0.7.38: a recovery-required Apply whose exact bytes prove the write.
        stage = "Committed write not recorded"
        severity = "attention"
        detail = (
            "The file holds exactly the bytes this Apply wrote and its backup holds the exact "
            "original. Reconcile inventory records the write as committed and updates Library "
            "and Review; no media file is written."
        )
    elif not_promoted is not None:
        # 0.7.51: an Apply interrupted at its intent whose files prove nothing was published.
        # It stays a recovery-required ("failure") item until reconciled: nothing is left to
        # finish on its file, so it holds no file from a rescan (``stale_inventory``).
        stage = "Interrupted before promotion"
        staged_copy = not_promoted.staged_copy
        operation = "Undo" if event.transaction_kind == "file_undo" else "Apply"
        detail = (
            f"This {operation} stopped before it prepared its staged copy: the file still holds "
            "exactly the bytes it started from, its backup the expected bytes or (an Apply) "
            "nothing or an interrupted partial copy, and its destination does not exist. "
            "Reconcile inventory records it as not promoted"
            + (
                f" and moves its incomplete {_copy_kind(staged_copy)} "
                f'"{staged_copy.name}" into the recovery '
                "folder (never deleted)"
                if staged_copy is not None
                else ""
            )
            + "; no media file is written, and it can be run again."
        )
    elif stopped:
        # 0.8.65 (ASF3): it stopped after its staged copy while its files did not answer.
        stage = "Stopped before it wrote the song"
        detail = (
            "This Apply stopped while its files did not answer (a share outage, say), after it "
            "had prepared its copy and before the song was written. The song still holds "
            "exactly its original bytes. "
            + (
                "Reconcile inventory records it as not written and moves the copy it left into "
                "the recovery folder (for a new name, the copy there is removed); no song is "
                "written, and it can be applied again."
                if filesystem_safety.removes_verified_files()
                else _left_copies_step(event)
            )
        )
    elif superseding is not None:
        # 0.7.51: a never-promoted Apply a later committed write of the file superseded.
        stage = "Superseded by a later write"
        detail = (
            "This Apply stopped at its intent and never changed the file. The later committed "
            f"write {superseding.superseded_by} of the same file started from bytes the journal "
            "accounts for. Reconcile inventory closes it as superseded; no media file is written."
        )
    elif later is not None:
        # 0.8.61: an Apply past its intent a later write of its file superseded.
        stage = "Superseded by a later write"
        detail = _later_detail(later, operation="Apply")
    target = event.payload.get("target")
    source = event.payload.get("source")
    path = (
        target if isinstance(target, str) and target else source if isinstance(source, str) else ""
    )
    return RecoveryAttention(
        category="file",
        operation_id=event.operation_id,
        transaction_kind=event.transaction_kind,
        event_type=event.event_type,
        stage=stage,
        severity=severity,
        occurred_at=event.occurred_at,
        path=path,
        detail=detail,
        affected_paths=tuple(
            value for value in dict.fromkeys((target, source)) if isinstance(value, str) and value
        ),
        resolution_options=_resolution_options(
            event.event_type, can_reconcile_required=can_reconcile_required
        ),
        superseded_by_operation_id=_superseding_id(superseding, later),
        interrupted_stage_path=(
            str(not_promoted.staged_copy)
            if not_promoted is not None and not_promoted.staged_copy is not None
            else _later_stage(later)
        ),
    )


def _rolled_forward_artwork_item(
    operation_id: str,
    rolled_forward: ArtworkRollForward | None,
    project: Callable[[str], object],
) -> RecoveryReconciliationItem:
    """Report one cover Apply recorded as committed from its exact bytes, or why not (0.7.39)."""

    if rolled_forward is None:
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="artwork",
            outcome="blocked",
            detail=(
                "The file or its backup no longer holds exactly the bytes this cover write "
                "recorded, so it was left as it is; no media write was attempted."
            ),
        )
    stage_note = {
        "absent": "",
        "removed": (" Its staged copy, which held exactly the written bytes, was removed."),
        "kept": " Its staged copy was kept: it could not be removed as exactly the written bytes.",
    }[rolled_forward.staged_copy_outcome]
    try:
        project(operation_id)
    except (OSError, RuntimeError, TypeError, ValueError):
        return RecoveryReconciliationItem(
            operation_id=operation_id,
            category="artwork",
            outcome="blocked",
            detail=(
                "The file holds exactly the bytes this cover write produced, so the write was "
                "recorded as committed, but Library projection is still blocked; no media file "
                "was written." + stage_note
            ),
            resolution="rolled_forward",
        )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category="artwork",
        outcome="reconciled",
        detail=(
            "The file holds exactly the bytes this cover write produced and its backup the exact "
            "original, so the write was recorded as committed and reconciled into Library; no "
            "media file was written." + stage_note
        ),
        resolution="rolled_forward",
    )


# 0.8.61: what superseded an Apply past its intent, and where it stopped, in plain words.
_LATER_WRITE_KINDS = {"metadata": "tag write", "artwork": "cover write", "repair": "repair"}
_LATER_STEPS = {
    "PREPARED": "after it prepared its copy",
    "PROMOTION_INTENT": "as it was about to put its copy in place",
    "ROLLBACK_INTENT": "while it was putting the original back",
}


def on_day(moment: datetime) -> str:
    """A day in plain words, in this computer's time zone ("8 September 2026")."""

    local = moment.astimezone()
    return f"{local.day} {local:%B %Y}"


def _superseding_id(
    superseding: SupersedingWrite | SupersedingCoverWrite | None,
    later: SupersedingLaterWrite | None,
) -> str | None:
    if superseding is not None:
        return superseding.superseded_by
    return None if later is None else later.superseded_by


def _later_stage(later: SupersedingLaterWrite | None) -> str | None:
    return None if later is None or later.staged_copy is None else str(later.staged_copy)


def _later_detail(later: SupersedingLaterWrite, *, operation: str) -> str:
    """The plain explanation of an Apply past its intent that a later write superseded."""

    kind = _LATER_WRITE_KINDS.get(later.superseded_by_kind, "write")
    step = _LATER_STEPS.get(later.checkpoint, "before it finished")
    return (
        f"This {operation} stopped {step}. A later {kind} of the same file, on "
        f"{on_day(later.started_at)}, started from exactly the bytes this {operation} started "
        "from, so its change did not stand and later work owns the file. Reconcile inventory "
        "closes it as superseded; no media file is written."
    )


def _superseded_later_item(
    operation_id: str, category: RecoveryCategory, later: SupersedingLaterWrite
) -> RecoveryReconciliationItem:
    """Report one Apply past its intent closed as superseded by a later write (0.8.61)."""

    operation = "cover Apply" if category == "artwork" else "Apply"
    kind = _LATER_WRITE_KINDS.get(later.superseded_by_kind, "write")
    stage_note = (
        ""
        if later.staged_copy is None
        else " Its own staged copy was moved into the recovery folder; nothing was deleted."
    )
    return RecoveryReconciliationItem(
        operation_id=operation_id,
        category=category,
        outcome="reconciled",
        detail=(
            f"This {operation} stopped before its change could stand; a later {kind} of the "
            f"same file on {on_day(later.started_at)} started from exactly its original bytes, "
            "so it was closed as superseded; no media file was written." + stage_note
        ),
        resolution="superseded",
        superseded_by_operation_id=later.superseded_by,
        interrupted_stage_recovery_path=_later_stage(later),
    )


MARKED_RESOLVED_STAGE = "Marked as resolved"
RESTORED_BATCH_STAGE = "All songs are back"
WAITING_STAGE = "Waiting"
# The latest events that close a transaction: each journal's terminal states but
# RECOVERY_REQUIRED, which needs attention unless a resolution closed it.
_CLOSED_EVENTS = frozenset(
    {
        "COMMITTED",
        "ABORTED",
        "ROLLED_BACK",
        "RECOVERED_COMMITTED",
        "RECOVERED_NOT_PROMOTED",
        "RECOVERED_ROLLED_BACK",
    }
)


def _needs_attention(event_type: str) -> bool:
    """Whether a journal head is one ``list_attention`` returns (0.8.61, ``inspect_one``)."""

    return event_type not in _CLOSED_EVENTS


def _marked_resolved(item: RecoveryAttention) -> RecoveryAttention:
    """An entry the user marked as resolved (0.8.61): listed apart, needing no attention."""

    return replace(
        item,
        stage=MARKED_RESOLVED_STAGE,
        severity="attention",
        detail=(
            "You checked this entry's files and marked it as resolved; no file was changed. "
            "Check and resolve can undo the mark."
        ),
        resolution_options=(),
    )


def _copy_kind(path: Path) -> str:
    """How History names an operation's own incomplete copy: a hidden staged copy beside the
    file, or (0.7.55) a partial backup or Undo safety copy in the backup folder."""

    return "staged copy" if path.name.startswith(".") else "copy"


def _from_artwork(
    event: ArtworkTransactionEvent,
    *,
    write_complete: bool = False,
    not_promoted: CoverIntentEvidence | None = None,
    superseding: SupersedingCoverWrite | None = None,
    later: SupersedingLaterWrite | None = None,
) -> RecoveryAttention:
    stage, severity, detail = _state(event.event_type)
    if write_complete:
        # 0.7.39: a recovery-required cover Apply whose exact bytes prove the write.
        stage = "Committed write not recorded"
        severity = "attention"
        detail = (
            "The file holds exactly the bytes this cover write produced and its backup holds the "
            "exact original. Reconcile inventory records the write as committed and updates "
            "Library; no media file is written."
        )
    elif not_promoted is not None:
        # 0.7.55: a cover Apply interrupted at its intent whose files prove nothing published.
        stage = "Interrupted before promotion"
        copy = not_promoted.copy
        detail = (
            "This cover Apply stopped before it prepared its staged copy: the file still holds "
            "exactly its original bytes and its backup the same bytes, nothing or an "
            "interrupted partial copy. Reconcile inventory records it as not promoted"
            + (
                f' and moves its incomplete {_copy_kind(copy)} "{copy.name}" into the '
                "recovery folder (never deleted)"
                if copy is not None
                else ""
            )
            + "; no media file is written, and the cover can be applied again."
        )
    elif superseding is not None:
        # 0.7.55: a never-promoted cover Apply a later committed write of the file superseded.
        stage = "Superseded by a later write"
        detail = (
            "This cover Apply stopped at its intent and never changed the file. The later "
            f"committed {superseding.superseded_by_kind} write {superseding.superseded_by} "
            "started from exactly its recorded bytes. Reconcile inventory closes it as "
            "superseded; no media file is written."
        )
    elif later is not None:
        # 0.8.61: past its intent (a rollback started, too), then superseded.
        stage = "Superseded by a later write"
        detail = _later_detail(later, operation="cover Apply")
    source = event.payload.get("source_path")
    return RecoveryAttention(
        category="artwork",
        operation_id=event.operation_id,
        transaction_kind=event.transaction_kind,
        event_type=event.event_type,
        stage=stage,
        severity=severity,
        occurred_at=event.occurred_at,
        path=source if isinstance(source, str) else "",
        detail=detail,
        affected_paths=(source,) if isinstance(source, str) and source else (),
        resolution_options=_resolution_options(
            event.event_type,
            can_reconcile_required=write_complete
            or not_promoted is not None
            or superseding is not None
            or later is not None,
        ),
        superseded_by_operation_id=_superseding_id(superseding, later),
        interrupted_stage_path=(
            str(not_promoted.copy)
            if not_promoted is not None and not_promoted.copy is not None
            else _later_stage(later)
        ),
    )


@availability.recovery_run()
def _from_bulk(
    event: BulkFileTransactionEvent,
    file_store: FileTransactionEventStore,
    *,
    can_reconcile_required: bool = False,
    undo_interrupted: bool = False,
) -> RecoveryAttention:
    stage, severity, detail = _state(event.event_type)
    if undo_interrupted:
        # 0.8.65 review: a batch Undo that stopped with the program, with no run left behind it.
        stage, severity = "Undo interrupted", "attention"
        detail = (
            "Its Undo of the files this Bulk Apply wrote stopped before it ended (BeatNeat "
            "closed during it). Reconcile inventory closes it once each file is settled; "
            "no media file is written."
            if can_reconcile_required
            else "Its Undo of the files this Bulk Apply wrote stopped before it ended ("
            "BeatNeat closed during it), and a file of it still needs recovery. Reconcile that "
            "file first; no media file is written."
        )
    count = event.payload.get("member_count")
    scope = f"{count} selected files" if isinstance(count, int) else "Selected batch"
    if (
        event.transaction_kind == "bulk_file_undo"
        and event.event_type in {"RECOVERY_REQUIRED", "COMMITTED", "RECOVERED_COMMITTED"}
        and isinstance(count, int)
    ):
        from beatneat.db.bulk_file_transaction_repository import restored_members

        with file_store.session_factory() as session:
            restored = restored_members(session, event)
        if restored == count:
            # Older journals may still refuse the final group entry. The individual
            # receipts prove the work was done and authorize no further file changes.
            return RecoveryAttention(
                category="batch",
                operation_id=event.operation_id,
                transaction_kind=event.transaction_kind,
                event_type=event.event_type,
                stage=RESTORED_BATCH_STAGE,
                severity="attention",
                occurred_at=event.occurred_at,
                path=scope,
                detail=f"All songs are back. Bulk Undo restored {count} of {count} songs.",
            )
    member_ids = event.payload.get("member_operation_ids")
    affected_paths: list[str] = []
    outstanding: list[str] = []
    returned: list[str] = []
    if isinstance(member_ids, list):
        for index, operation_id in enumerate(member_ids[:256]):
            if not isinstance(operation_id, str):
                continue
            events = file_store.load_transaction(operation_id)
            if not events:
                continue
            target = events[-1].payload.get("target")
            source = events[-1].payload.get("source")
            value = target if isinstance(target, str) and target else source
            if isinstance(value, str) and value:
                affected_paths.append(value)
            if event.transaction_kind == "bulk_file_undo":
                from beatneat.application.bulk_file_recovery import _current_restore, _restores
                from beatneat.application.bulk_undo_recovery import describe_member
                from beatneat.application.metadata_mutation import receipt_from_event

                try:
                    if not isinstance(value, str):
                        raise availability.RecoveryUnavailable
                    restore = _restores(event)[index]
                    _, entries = _current_restore(file_store, restore, operation_id)
                    done, message = describe_member(
                        file_store,
                        receipt_from_event(events[-1], verify_current_files=False),
                        entries[-1] if entries else None,
                        stopped=event.event_type == "RECOVERY_REQUIRED",
                    )
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    IndexError,
                    KeyError,
                    availability.RecoveryUnavailable,
                ) as error:
                    if isinstance(value, str) and isinstance(error, OSError):
                        availability.accessible([Path(value)], again=True)
                    done = False
                    message = f'Check access to "{value}" and start BeatNeat again.'
                (returned if done else outstanding).append(message)
    # The listener needs the names still to check, even for a 256-song album.
    descriptions = outstanding or returned
    if descriptions:
        prefix = "Bulk Undo is waiting."
        if event.event_type == "RECOVERY_REQUIRED" and isinstance(count, int):
            descriptions = outstanding + returned
            restored = min(restored, len(returned))
            prefix = (
                f"Bulk Undo restored {restored} of {count} songs. "
                f"{count - restored} still to check. No remaining restore will start automatically."
            )
        elif returned and outstanding and isinstance(count, int):
            prefix = f"Bulk Undo restored {len(returned)} of {count} songs."
        # The first line is also the notice in Needs you. Lead with a song to check.
        detail = prefix + " " + "\n".join(descriptions)
    return RecoveryAttention(
        category="batch",
        operation_id=event.operation_id,
        transaction_kind=event.transaction_kind,
        event_type=event.event_type,
        stage=stage,
        severity=severity,
        occurred_at=event.occurred_at,
        path=scope,
        detail=detail,
        affected_paths=tuple(dict.fromkeys(affected_paths)),
        resolution_options=(
            ("reconcile_inventory", "open_in_review")
            if can_reconcile_required
            else ("open_in_review",)
        ),
    )


def _resolution_options(
    event_type: str, *, can_reconcile_required: bool = False
) -> tuple[RecoveryResolution, ...]:
    if event_type in {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"} or (
        event_type == "RECOVERY_REQUIRED" and can_reconcile_required
    ):
        return ("reconcile_inventory", "open_in_review")
    return ("open_in_review",)


def _managed_duplicate_resolution(
    event: FileTransactionEvent,
    recovery_store: DuplicateRecoveryEventStore | None,
) -> str | None:
    """Return the exact managed-removal operation proving an obsolete duplicate source."""

    if (
        recovery_store is None
        or event.event_type != "RECOVERY_REQUIRED"
        or event.transaction_kind != "file_apply"
        or event.payload.get("source_removal_authorized") is not True
    ):
        return None
    source_value = event.payload.get("source")
    target_value = event.payload.get("target")
    if not isinstance(source_value, str) or not isinstance(target_value, str):
        return None
    source = Path(source_value)
    target = Path(target_value)
    if source == target or source.exists() or not target.is_file() or target.is_symlink():
        return None
    # 0.7.43: every completed Library Delete of this source (indexed by source path), not only
    # those among the newest 1,000 events.
    for recovery in recovery_store.completed_for_source(
        transaction_kind="library_delete", source_path=source_value
    ):
        if (
            recovery.transaction_kind != "library_delete"
            or recovery.event_type != "COMPLETED"
            or Path(str(recovery.payload.get("source_path", ""))) != source
        ):
            continue
        details = recovery.payload.get("details")
        if not isinstance(details, dict):
            continue
        recovery_value = details.get("recovery_path")
        digest = details.get("recovery_sha256")
        size = details.get("size_bytes")
        if (
            not isinstance(recovery_value, str)
            or not isinstance(digest, str)
            or not isinstance(size, int)
        ):
            continue
        from beatneat.platform_paths import managed_path

        managed_copy = managed_path(Path(recovery_value))
        if (
            not managed_copy.is_file()
            or managed_copy.is_symlink()
            or managed_copy.stat().st_size != size
            or target.stat().st_size != size
        ):
            continue
        if _sha256(managed_copy) == digest and _sha256(target) == digest:
            return recovery.operation_id
    return None


@read_slot()
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
