"""The pending projection is an index into the journals, never write authority."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path

from sqlalchemy import func, select, text, true
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import TextClause

from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.engine import SessionFactory
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    BulkFileTransactionEventModel,
    FileTransactionEventModel,
    WaitingChangeMarkModel,
)
from beatneat.db.models import PendingFileRecoveryModel as Pending


def attention_heads(
    model: type[FileTransactionEventModel]
    | type[ArtworkTransactionEventModel]
    | type[BulkFileTransactionEventModel],
) -> TextClause:
    """Use the open projection and seek terminal heads before applying the page limit.

    Only the three journal constants below determine SQL names. The covering type index
    avoids walking every completed operation. CROSS JOIN looks up each candidate by rowid.
    """
    family, prefix = {
        FileTransactionEventModel: ("file", "file"),
        ArtworkTransactionEventModel: ("artwork", "artwork"),
        BulkFileTransactionEventModel: ("bulk", "bulk_file"),
    }[model]
    table = f"{prefix}_transaction_events"
    # Bulk events store plain JSON. File and artwork events may store compressed documents.
    decoded_document = (
        "candidate.payload_document" if family == "bulk" else journal_document_sql("candidate")
    )
    return text(f"""
        SELECT candidate.*
        FROM (
            SELECT event_sequence AS sequence FROM pending_file_recovery
            WHERE family = '{family}' AND volume = ''
            UNION ALL
            SELECT sequence FROM {table} INDEXED BY ix_{prefix}_event_type_sequence
            WHERE event_type = 'RECOVERY_REQUIRED'
            LIMIT -1
        ) AS attention
        CROSS JOIN {table} AS candidate ON candidate.sequence = attention.sequence
        WHERE candidate.event_type <> 'RECOVERY_REQUIRED' OR (
            NOT EXISTS (
                SELECT 1 FROM {table} AS later INDEXED BY ix_{prefix}_event_operation_sequence
                WHERE later.operation_id = candidate.operation_id
                  AND later.event_index > candidate.event_index
            )
            AND COALESCE(json_extract({decoded_document}, '$.recovery_resolution'), '')
                <> 'superseded'
        )
        ORDER BY candidate.sequence DESC
        LIMIT :limit
        """)  # nosec B608 - journal names and aliases are constants


@dataclass(frozen=True, slots=True)
class PendingRecovery:
    family: str
    operation_id: str
    event_sequence: int
    volumes: tuple[str, ...]


def pending_recoveries(
    factory: SessionFactory, *, include_active_renames: bool = False, include_open: bool = False
) -> tuple[PendingRecovery, ...]:
    """The changes that wait, or () for a library from before 0181, which can't record any."""
    condition = Pending.volume != ""
    if include_active_renames:
        condition = condition | (Pending.family == "rename")
    groups: dict[tuple[str, str, int], list[str]] = {}
    try:
        with factory() as session:
            rows = session.execute(
                select(Pending.family, Pending.operation_id, Pending.event_sequence, Pending.volume)
                .where(true() if include_open else condition)
                .order_by(Pending.family, Pending.operation_id, Pending.volume)
            )
            for family, op, head, volume in rows:
                values = groups.setdefault((family, op, head), [])
                if volume:
                    values.append(volume)
    except OperationalError:
        # Look at the schema only after this read failed. A current library never pays for it,
        # and an upgrade in the same session needs no reset.
        if keeps_recovery_records(factory):
            raise
        return ()
    return tuple(PendingRecovery(*key, tuple(values)) for key, values in groups.items())


def keeps_recovery_records(factory: SessionFactory) -> bool:
    """Whether this library has the tables of 0181. Ask only after one of them failed."""
    with factory() as session:
        return (
            session.scalar(
                text("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = :name"),
                {"name": Pending.__tablename__},
            )
            is not None
        )


@dataclass(frozen=True, slots=True)
class MarkedChange:
    """A waiting change that a person marked as resolved, at the event where it waited."""

    family: str
    operation_id: str
    event_sequence: int
    position: int


def marked_changes(
    factory: SessionFactory, operation_id: str | None = None
) -> tuple[MarkedChange, ...]:
    """The waiting changes a person gave up, newest mark first. Their journals are still open."""
    mark, newer = WaitingChangeMarkModel, aliased(WaitingChangeMarkModel)
    statement = select(mark.family, mark.operation_id, mark.event_sequence, mark.position).where(
        mark.phase == "MARKED",
        ~select(newer.position)
        .where(
            newer.family == mark.family,
            newer.operation_id == mark.operation_id,
            newer.position > mark.position,
        )
        .exists(),
    )
    if operation_id is not None:
        statement = statement.where(mark.operation_id == operation_id)
    try:
        with factory() as session:
            rows = session.execute(statement.order_by(mark.event_sequence.desc())).all()
    except OperationalError:
        if keeps_recovery_records(factory):
            raise
        return ()
    return tuple(MarkedChange(*row) for row in rows)


def mark_waiting(factory: SessionFactory, waiting: PendingRecovery, facts: str) -> None:
    """Give a waiting change up. The trigger takes it out of the open ones in the same step."""
    if waiting.family not in {"rename", "file", "artwork", "bulk"}:
        raise ValueError("A sidecar requires its own recovery journal.")
    batch = [waiting]
    if waiting.family == "bulk":
        with factory() as session:
            group = session.get(BulkFileTransactionEventModel, waiting.event_sequence)
            if (
                group
                and group.transaction_kind == "bulk_file_undo"
                and group.operation_id == waiting.operation_id
            ):
                # Bind by the original Apply parent even if the retry has a new
                # id. A planned id alone must never mark a foreign file.
                intent = session.scalar(
                    select(BulkFileTransactionEventModel).where(
                        BulkFileTransactionEventModel.operation_id == waiting.operation_id,
                        BulkFileTransactionEventModel.event_index == 1,
                    )
                )
                if intent is None:
                    raise ValueError("Missing Bulk Undo intent.")
                applies = json.loads(intent.payload_document)["member_operation_ids"]
                file = FileTransactionEventModel
                members = set(
                    session.scalars(
                        select(file.operation_id).where(
                            file.parent_operation_id.in_(applies),
                            file.transaction_kind == "file_undo",
                            file.event_index == 1,
                        )
                    )
                )
                batch.extend(
                    item
                    for item in pending_recoveries(factory, include_open=True)
                    if item.family == "file" and item.operation_id in members
                )
    with factory.begin() as session:
        for item in batch:
            # Pausing the batch must also pause any unfinished file it owns.
            # Record its volumes before the mark, in this same transaction.
            if not item.volumes:
                for root in waiting.volumes:
                    session.execute(
                        insert(Pending).values(
                            family=item.family,
                            operation_id=item.operation_id,
                            event_sequence=item.event_sequence,
                            volume=root,
                        )
                    )
                item = PendingRecovery(
                    item.family, item.operation_id, item.event_sequence, waiting.volumes
                )
            _mark_one(session, item, facts)


def _mark_one(session: Session, waiting: PendingRecovery, facts: str) -> None:
    mark = WaitingChangeMarkModel
    last = session.scalar(
        select(func.max(mark.position)).where(
            mark.family == waiting.family, mark.operation_id == waiting.operation_id
        )
    )
    session.add(
        WaitingChangeMarkModel(
            family=waiting.family,
            operation_id=waiting.operation_id,
            position=(last or 0) + 1,
            event_sequence=waiting.event_sequence,
            phase="MARKED",
            evidence_document=json.dumps(
                {"volumes": waiting.volumes, "resolution_facts": facts, "at": _now()},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ),
        )
    )


def reopen_marked(factory: SessionFactory, marked: MarkedChange) -> None:
    """Take that back. The change waits again, at the same event and for the same volumes.

    A batch takes its marked songs with it. It could not go on while one of them stays given up.
    """
    marks = [marked]
    if marked.family == "bulk" and (others := marked_changes(factory)):
        members = _members(factory, {marked.operation_id})
        marks.extend(
            mark for mark in others if mark.family == "file" and mark.operation_id in members
        )
    with factory.begin() as session:
        session.add_all(
            WaitingChangeMarkModel(
                family=mark.family,
                operation_id=mark.operation_id,
                position=mark.position + 1,
                event_sequence=mark.event_sequence,
                phase="REOPENED",
                evidence_document=json.dumps({"at": _now()}),
            )
            for mark in marks
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def open_group_members(factory: SessionFactory, *, given_up: bool = True) -> frozenset[str]:
    """The songs' own operations in every Bulk Apply or Bulk Undo that has not ended.

    A song's own write can be finished while its group is not. A group that a person gave up
    counts too (``given_up``), because the mark can be undone.
    """
    try:
        with factory() as session:
            opened = set(
                session.scalars(select(Pending.operation_id).where(Pending.family == "bulk"))
            )
    except OperationalError:
        if keeps_recovery_records(factory):
            raise
        return frozenset()
    if given_up:
        opened.update(
            mark.operation_id for mark in marked_changes(factory) if mark.family == "bulk"
        )
    return _members(factory, opened)


def _members(factory: SessionFactory, groups: set[str]) -> frozenset[str]:
    """The groups' original operations and every restore of one of their Applies.

    An interrupted Apply can start putting its songs back after the group intent.
    An interrupted Undo can retry a restore under a new id. Both are file Undos
    whose parent is the recorded Apply, found through ix_file_event_undo_parent.
    """
    if not groups:
        return frozenset()
    group, file = BulkFileTransactionEventModel, FileTransactionEventModel
    applies: set[str] = set()
    restores: set[str] = set()
    with factory() as session:
        for batch in batched(groups, 256):
            documents = session.scalars(
                select(group.payload_document).where(
                    group.operation_id.in_(batch), group.event_index == 1
                )
            )
            for document in documents:
                payload = json.loads(document)
                applies.update(payload["member_operation_ids"])
                restores.update(payload.get("undo_operation_ids") or ())
        for batch in batched(applies, 256):
            restores.update(
                session.scalars(
                    select(file.operation_id).where(
                        file.transaction_kind == "file_undo",
                        file.parent_operation_id.in_(batch),
                        file.event_index == 1,
                    )
                )
            )
    return frozenset(applies | restores)


def defer_recovery(
    factory: SessionFactory,
    family: str,
    operation_id: str,
    event_sequence: int,
    roots: Iterable[Path],
) -> None:
    """The trigger rejects a stale receipt, including a racing terminal decision."""
    with factory.begin() as session:
        for root in set(roots):
            if not root.is_absolute():
                raise ValueError("A waiting volume must be absolute.")
            session.execute(
                insert(Pending)
                .values(
                    family=family,
                    operation_id=operation_id,
                    event_sequence=event_sequence,
                    volume=str(root),
                )
                .on_conflict_do_nothing()
            )
