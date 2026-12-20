"""The proposals whose newest Apply an Undo reverted (0.8.65).

Review shows them as undone, so every queue read asks for them. They are a module of their own:
the queue's first read in a new process (the server's first Review page, a worker) imported
``application/saved_covers`` for these two reads, and with it 135 modules it doesn't use (the
cover and tag writers, the audio checks, the console and logging libraries), about 0.1 s.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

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
    "SELECT event.parent_operation_id, event.operation_id, event.event_type "
    "FROM json_each(:operations) AS wanted "
    "CROSS JOIN file_transaction_events AS event INDEXED BY ix_file_event_undo_parent "
    "ON event.transaction_kind = 'file_undo' AND event.parent_operation_id = wanted.value "
    "ORDER BY event.sequence"
)
_READ_BY_PROPOSAL: Final = 250
# An Undo that ended so failed before it changed the file (``db/written_twin_repository``).
_FAILED_UNDO_EVENTS: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


def newest_apply(session: Session, candidate_id: str) -> tuple[str, bool] | None:
    """The newest committed Apply of the approvals of ``candidate_id`` and whether an Undo
    reverted it (or may have: any Undo that did not fail before changing the file); None when
    none is journaled. Two indexed reads."""

    operation = session.execute(text(_NEWEST_APPLY_SQL), {"candidate": candidate_id}).scalar()
    if operation is None:
        return None
    latest: dict[str, str] = {}
    for undo, event_type in session.execute(text(_UNDOS_SQL), {"operation": str(operation)}):
        latest[str(undo)] = str(event_type)
    undone = any(event not in _FAILED_UNDO_EVENTS for event in latest.values())
    return str(operation), undone


def undone_candidates(session: Session, candidate_ids: Sequence[str]) -> frozenset[str]:
    """The proposals among ``candidate_ids`` whose newest Apply an Undo reverted, in two reads.
    For more than a page of them, the proposals of every Undo in the journal are read first, so
    the work grows with the Undos made, never with the applied tracks of the library."""

    asked: Iterable[str] = candidate_ids
    if len(candidate_ids) > _READ_BY_PROPOSAL:
        touched = {str(row) for row in session.execute(text(_UNDONE_CANDIDATES_SQL)).scalars()}
        asked = touched.intersection(candidate_ids)
    wanted = sorted(set(asked))
    if not wanted:
        return frozenset()
    newest = {
        str(candidate): str(operation)
        for candidate, operation in session.execute(
            text(_NEWEST_APPLIES_SQL), {"candidates": json.dumps(wanted)}
        )
        if operation is not None
    }
    if not newest:
        return frozenset()
    latest: dict[tuple[str, str], str] = {}
    for parent, undo, event_type in session.execute(
        text(_UNDOS_OF_SQL), {"operations": json.dumps(sorted(set(newest.values())))}
    ):
        latest[str(parent), str(undo)] = str(event_type)
    undone = {parent for (parent, _), last in latest.items() if last not in _FAILED_UNDO_EVENTS}
    return frozenset(candidate for candidate, applied in newest.items() if applied in undone)
