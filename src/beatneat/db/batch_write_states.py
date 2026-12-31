"""What the file journal says of many confirmed changes at once (0.9.10).

``FileTransactionEventStore`` answers for one change at a time and reads its whole payload. A batch
of 10,000 files needs one word for each, so this module reads only the event names, through the
journal's indexes, a few hundred changes for each query.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Final

from sqlalchemy import TextClause, bindparam, func, select, text
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.models import FileTransactionEventModel

_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
# A change that ended without its write. Every other last event leaves it open.
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
# The file is back and the Library still has to follow: the next Undo or start sees to that.
_LIBRARY_OWED: Final = frozenset({"FILESYSTEM_COMMITTED", "PROJECTION_INTENT"})
_CHUNK: Final = 500

_APPLIES: Final = text(
    "SELECT manifest_decision_id, operation_id, event_type, sequence "
    "FROM file_transaction_events INDEXED BY ix_file_event_apply_decision_id "
    "WHERE transaction_kind = 'file_apply' AND manifest_decision_id IN :names ORDER BY sequence"
).bindparams(bindparam("names", expanding=True))
_APPLIES_BY_NAME: Final = text(
    "SELECT operation_id, operation_id, event_type, sequence FROM file_transaction_events "
    "WHERE operation_id IN :names AND transaction_kind = 'file_apply' ORDER BY sequence"
).bindparams(bindparam("names", expanding=True))
_UNDOS: Final = text(
    "SELECT parent_operation_id, operation_id, event_type "
    "FROM file_transaction_events INDEXED BY ix_file_event_undo_parent "
    "WHERE transaction_kind = 'file_undo' AND parent_operation_id IN :names ORDER BY sequence"
).bindparams(bindparam("names", expanding=True))


@dataclass(frozen=True, slots=True)
class CommittedWrite:
    """One change that was written. ``restored``: its file holds what it held before, although
    the Library may still have to follow (``undone`` is False then)."""

    operation_id: str
    sequence: int
    undone: bool
    restored: bool


@dataclass(frozen=True, slots=True)
class DecisionWrites:
    """``written``: the committed write of each decision. ``unfinished``: the decision of each
    change that the journal left open; its file may be written although its Library entry isn't.
    A decision that wrote nothing is in neither."""

    written: Mapping[str, CommittedWrite]
    unfinished: Mapping[str, str]


def decision_writes(session: Session, decision_ids: Sequence[str]) -> DecisionWrites:
    unfinished: dict[str, str] = {}
    return DecisionWrites(_writes(session, _APPLIES, decision_ids, unfinished), unfinished)


def operation_writes(
    session: Session, operation_ids: Sequence[str]
) -> Mapping[str, CommittedWrite]:
    """The same for writes that are known by their operation."""

    return _writes(session, _APPLIES_BY_NAME, operation_ids)


def write_targets(session: Session, operation_ids: Sequence[str]) -> dict[str, str]:
    """Where each of these committed writes put its file."""

    model = FileTransactionEventModel
    found: dict[str, str] = {}
    for names in batched(operation_ids, _CHUNK):
        pause_for_gui()
        found.update(
            (str(operation), str(target))
            for operation, target in session.execute(
                select(
                    model.operation_id, func.json_extract(model.payload_document, "$.target")
                ).where(
                    model.operation_id.in_(names),
                    # Not an index term: the walk must be by operation (``activity_repository``).
                    model.event_type.concat("").in_(_COMMITTED),
                )
            )
        )
    return found


def _writes(
    session: Session,
    applies_of: TextClause,
    asked: Sequence[str],
    unfinished: dict[str, str] | None = None,
) -> dict[str, CommittedWrite]:
    """By the first column of ``applies_of``: what of them was written and what is undone.
    ``unfinished`` receives the changes that are still open, by their operation."""

    found: dict[str, CommittedWrite] = {}
    for names in batched(asked, _CHUNK):
        pause_for_gui()
        # The last event of each operation tells how it ended.
        applies = {
            operation: (name, event, sequence)
            for name, operation, event, sequence in session.execute(applies_of, {"names": names})
        }
        written = {
            operation: (name, sequence)
            for operation, (name, event, sequence) in applies.items()
            if event in _COMMITTED
        }
        if unfinished is not None:
            unfinished.update(
                (operation, name)
                for operation, (name, event, _sequence) in applies.items()
                if event not in _COMMITTED | _NOT_WRITTEN
            )
        if not written:
            continue
        undos = {
            undo: (parent, event)
            for parent, undo, event in session.execute(_UNDOS, {"names": list(written)})
        }
        undone = {parent for parent, event in undos.values() if event in _COMMITTED}
        owed = {parent for parent, event in undos.values() if event in _LIBRARY_OWED}
        for operation, (name, sequence) in written.items():
            found[name] = CommittedWrite(
                operation, sequence, operation in undone, operation in undone or operation in owed
            )
    return found


__all__ = [
    "CommittedWrite",
    "DecisionWrites",
    "decision_writes",
    "operation_writes",
    "write_targets",
]
