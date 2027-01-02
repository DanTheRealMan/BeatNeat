"""The proposals whose newest Apply an Undo reverted (0.8.65).

Review shows them as undone, so every queue read asks for them. They are a module of their own:
the queue's first read in a new process (the server's first Review page, a worker) imported
``application/saved_covers`` for these two reads, and with it 135 modules it doesn't use (the
cover and tag writers, the audio checks, the console and logging libraries), about 0.1 s.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import case, func, literal, select, text
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.selectable import ScalarSelect

from beatneat.db.models import (
    FileTransactionEventModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)

# The newest committed Apply of a proposal's approvals (``ix_review_decisions_candidate``, then
# ``ix_file_event_apply_decision_id``), and the Undos of one Apply (``ix_file_event_undo_parent``).
_NEWEST_APPLY_SQL: Final = (
    "SELECT event.operation_id FROM review_decisions AS decision "
    "INDEXED BY ix_review_decisions_candidate "
    "CROSS JOIN file_transaction_events AS event INDEXED BY ix_file_event_apply_decision_id "
    "ON event.manifest_decision_id = decision.id "
    "WHERE decision.candidate_id = :candidate AND event.transaction_kind = 'file_apply' "
    "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') "
    "ORDER BY event.sequence DESC LIMIT 1"
)
_UNDOS_SQL: Final = (
    "SELECT operation_id, event_type FROM file_transaction_events "
    "INDEXED BY ix_file_event_undo_parent "
    "WHERE transaction_kind = 'file_undo' AND parent_operation_id = :operation ORDER BY sequence"
)
# The proposals whose Apply any Undo names, read from the Undos (each step by an index).
_UNDONE_CANDIDATES_SQL: Final = (
    "SELECT DISTINCT decision.candidate_id FROM (SELECT DISTINCT parent_operation_id AS applied "
    "FROM file_transaction_events INDEXED BY ix_file_event_undo_parent "
    "WHERE transaction_kind = 'file_undo' AND parent_operation_id IS NOT NULL) AS undone "
    "CROSS JOIN file_transaction_events AS event INDEXED BY ix_file_event_operation_sequence "
    "ON event.operation_id = undone.applied AND event.manifest_decision_id IS NOT NULL "
    "CROSS JOIN review_decisions AS decision ON decision.id = event.manifest_decision_id"
)
# The two reads above for several proposals at once, each with the same index steps: their newest
# committed Applies, and the Undos of those Applies.
_NEWEST_APPLIES_SQL: Final = (
    "SELECT wanted.value, (SELECT event.operation_id FROM review_decisions AS decision "
    "INDEXED BY ix_review_decisions_candidate "
    "CROSS JOIN file_transaction_events AS event INDEXED BY ix_file_event_apply_decision_id "
    "ON event.manifest_decision_id = decision.id "
    "WHERE decision.candidate_id = wanted.value AND event.transaction_kind = 'file_apply' "
    "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') "
    "ORDER BY event.sequence DESC LIMIT 1) FROM json_each(:candidates) AS wanted"
)
_UNDOS_OF_SQL: Final = (
    "SELECT event.parent_operation_id, event.operation_id, event.event_type, event.occurred_at "
    "FROM json_each(:operations) AS wanted "
    "CROSS JOIN file_transaction_events AS event INDEXED BY ix_file_event_undo_parent "
    "ON event.transaction_kind = 'file_undo' AND event.parent_operation_id = wanted.value "
    "ORDER BY event.sequence"
)
_READ_BY_PROPOSAL: Final = 250
# An Undo that ended so failed before it changed the file (``db/written_twin_repository``).
_FAILED_UNDO_EVENTS: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


def awaiting_review_after_undo(session: Session, records: Sequence[int]) -> set[int]:
    """Songs restored since their last personal approval, across research runs.

    Follow Undo to the exact Apply and its inventory record. An automatic approval or a
    tool's single-write decision cannot release the hold. Covers have their own consents.
    A rename Undo puts each member back at the source in the original plan. Both name the
    song by its place, so the ones from before its folder moved count too (0.9.13).
    """
    from beatneat.db.moved_places import earlier_places
    from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS

    if not records:
        return set()
    wanted = json.dumps(list(records))
    songs = session.execute(
        text(
            "SELECT id, path FROM inventory_records "
            "WHERE id IN (SELECT value FROM json_each(:records))"
        ),
        {"records": wanted},
    )
    places = earlier_places(session, {int(record): str(path) for record, path in songs})
    rows = session.execute(
        text("""
            WITH songs AS (
                SELECT i.id, (
                    SELECT d.decided_at FROM review_decisions d
                    WHERE d.inventory_record_id = i.id AND d.origin = 'manual'
                    AND d.decision = 'approved'
                    AND d.provider NOT IN (SELECT value FROM json_each(:tools))
                    ORDER BY d.sequence DESC LIMIT 1
                ) AS approved
                FROM json_each(:records) r JOIN inventory_records i ON i.id = r.value
            ), places AS (
                SELECT json_extract(value, '$[0]') AS id, json_extract(value, '$[1]') AS path
                FROM json_each(:places)
            ), restored AS (
                SELECT s.id, u.occurred_at FROM songs s
                CROSS JOIN review_decisions d ON d.inventory_record_id = s.id
                CROSS JOIN file_transaction_events a INDEXED BY ix_file_event_apply_decision_id
                    ON a.manifest_decision_id = d.id AND a.transaction_kind = 'file_apply'
                CROSS JOIN file_transaction_events u INDEXED BY ix_file_event_undo_parent
                    ON u.parent_operation_id = a.operation_id AND u.transaction_kind = 'file_undo'
                WHERE a.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                AND u.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                UNION ALL
                SELECT p.id, u.occurred_at FROM places p
                CROSS JOIN artwork_execution_snapshots c ON c.source_path = p.path
                CROSS JOIN artwork_transaction_events a
                    INDEXED BY uq_artwork_apply_review_decision_id
                    ON a.review_decision_id = c.decision_id AND a.transaction_kind = 'artwork_apply'
                    AND a.event_index = 1
                CROSS JOIN artwork_transaction_events u INDEXED BY ix_artwork_event_undo_parent
                    ON u.parent_operation_id = a.operation_id
                    AND u.transaction_kind = 'artwork_undo'
                WHERE u.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                UNION ALL
                SELECT p.id, u.occurred_at FROM filename_rename_events u
                JOIN json_each(
                    json_extract(mp3_cleaner_document(u.payload_document), '$.plan_document'),
                    '$.members'
                ) m
                JOIN places p ON p.path = json_extract(m.value, '$.source.path')
                WHERE u.transaction_kind = 'filename_undo' AND u.event_type = 'COMMITTED'
            )
            SELECT DISTINCT s.id FROM songs s JOIN restored r ON r.id = s.id
            WHERE s.approved IS NULL OR r.occurred_at >= s.approved
        """),
        {
            "records": wanted,
            "places": json.dumps(
                [(record, path) for record, known in places.items() for path in sorted(known)]
            ),
            "tools": json.dumps(sorted(TRANSACTION_ONLY_PROVIDERS)),
        },
    )
    return {int(row[0]) for row in rows}


def latest_applied_id() -> ScalarSelect[str]:
    """One standing Apply per song, or the last reversed one for Review's Undone row.

    Order by the journal, never by a random proposal id. As in undo_times, use only the
    newest committed Apply per proposal and the final event of each attempt to undo it.
    """
    candidate = aliased(IdentificationCandidateModel)
    decision = ReviewDecisionModel
    event = FileTransactionEventModel
    write, undo, last = aliased(event), aliased(event), aliased(event)
    newest = (
        select(func.max(event.sequence))
        .join(decision, event.manifest_decision_id == decision.id)
        .where(
            decision.candidate_id == candidate.id,
            event.transaction_kind == literal("file_apply", literal_execute=True),
            event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
        )
        .correlate(candidate)
        .scalar_subquery()
    )
    reversed_write = (
        select(1)
        .where(
            undo.transaction_kind == literal("file_undo", literal_execute=True),
            undo.parent_operation_id == write.operation_id,
            undo.sequence
            == select(func.max(last.sequence))
            .where(last.operation_id == undo.operation_id)
            .correlate(undo)
            .scalar_subquery(),
            undo.event_type.not_in(_FAILED_UNDO_EVENTS),
        )
        .correlate(write)
        .exists()
    )
    scope = (
        candidate.inventory_record_id == InventoryRecordModel.id,
        candidate.status == "applied",
    )
    latest = (
        select(candidate.id)
        .outerjoin(write, write.sequence == newest)
        .where(*scope)
        .order_by(
            reversed_write, write.sequence.desc(), candidate.retrieved_at.desc(), candidate.id
        )
        .limit(1)
        .correlate(InventoryRecordModel)
        .scalar_subquery()
    )
    # Only read the journal to break a tie. The common single proposal fits in the scope index.
    return (
        select(case((func.count() > 1, latest), else_=func.min(candidate.id)))
        .where(*scope)
        .correlate(InventoryRecordModel)
        .scalar_subquery()
    )


def newest_apply(session: Session, candidate_id: str) -> tuple[str, bool] | None:
    """The newest committed Apply of the approvals of ``candidate_id`` and whether an Undo
    reverted it (or may have: any Undo that did not fail before changing the file); None when
    none is journaled. Two indexed reads."""

    operation = session.execute(text(_NEWEST_APPLY_SQL), {"candidate": candidate_id}).scalar()
    if operation is None:
        return None
    return str(operation), _undone(session, str(operation))


def decision_apply_undone(session: Session, decision_id: str) -> bool | None:
    """None without a committed Apply of this exact approval, even on a reused candidate."""

    operation = session.execute(
        text(
            "SELECT operation_id FROM file_transaction_events "
            "INDEXED BY ix_file_event_apply_decision_id "
            "WHERE manifest_decision_id = :decision AND transaction_kind = 'file_apply' "
            "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') "
            "ORDER BY sequence DESC LIMIT 1"
        ),
        {"decision": decision_id},
    ).scalar()
    return None if operation is None else _undone(session, str(operation))


def _undone(session: Session, operation: str) -> bool:
    latest: dict[str, str] = {}
    for undo, event_type in session.execute(text(_UNDOS_SQL), {"operation": str(operation)}):
        latest[str(undo)] = str(event_type)
    return any(event not in _FAILED_UNDO_EVENTS for event in latest.values())


def all_undone_candidates(session: Session) -> frozenset[str]:
    """0.9.10: every proposal whose newest Apply an Undo reverted. The work grows with the Undos."""

    touched = session.execute(text(_UNDONE_CANDIDATES_SQL)).scalars()
    return undone_candidates(session, [str(row) for row in touched])


def undone_candidates(session: Session, candidate_ids: Sequence[str]) -> frozenset[str]:
    return frozenset(undo_times(session, candidate_ids))


def undo_times(session: Session, candidate_ids: Sequence[str]) -> dict[str, datetime | None]:
    """The proposals among ``candidate_ids`` whose newest Apply an Undo reverted, in two reads.
    For more than a page of them, the proposals of every Undo in the journal are read first, so
    the work grows with the Undos made, never with the applied tracks of the library."""

    asked: Iterable[str] = candidate_ids
    if len(candidate_ids) > _READ_BY_PROPOSAL:
        touched = {str(row) for row in session.execute(text(_UNDONE_CANDIDATES_SQL)).scalars()}
        asked = touched.intersection(candidate_ids)
    wanted = sorted(set(asked))
    if not wanted:
        return {}
    newest = {
        str(candidate): str(operation)
        for candidate, operation in session.execute(
            text(_NEWEST_APPLIES_SQL), {"candidates": json.dumps(wanted)}
        )
        if operation is not None
    }
    if not newest:
        return {}
    latest: dict[tuple[str, str], tuple[str, str]] = {}
    for parent, undo, event_type, occurred in session.execute(
        text(_UNDOS_OF_SQL), {"operations": json.dumps(sorted(set(newest.values())))}
    ):
        latest[str(parent), str(undo)] = str(event_type), str(occurred)
    # A started but uncertain Undo still blocks reuse. Only claim a time for a verified result.
    undone: dict[str, datetime | None] = {}
    for (parent, _), (last, occurred) in latest.items():
        if last not in _FAILED_UNDO_EVENTS:
            undone.setdefault(parent, None)
        if last in {"COMMITTED", "RECOVERED_COMMITTED"}:
            at = datetime.fromisoformat(occurred)
            undone[parent] = at if at.tzinfo else at.replace(tzinfo=UTC)
    return {candidate: undone[op] for candidate, op in newest.items() if op in undone}
