"""Recover former paths from completed filename transactions.

Revision ID: 0134_filename_rename_history
Revises: 0133_recognition_attempts
"""

import json
import os
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0134_filename_rename_history"
down_revision = "0133_recognition_attempts"
branch_labels = None
depends_on = None
# The only writes append to inventory_path_history, which declares no foreign keys.
# Each appended record id comes from the existing inventory.
FOREIGN_KEY_CHECK_AFTER = False

_BATCH = 500  # Stay below SQLite's lowest supported bind-parameter limit.
_SECOND_NS = 1_000_000_000
_EVENTS = sa.table(
    "filename_rename_events",
    sa.column("sequence", sa.Integer()),
    sa.column("operation_id", sa.String()),
    sa.column("transaction_kind", sa.String()),
    sa.column("event_type", sa.String()),
    sa.column("payload_document", sa.Text()),
    sa.column("occurred_at", sa.DateTime()),
)
_HISTORY = sa.table(
    "inventory_path_history",
    sa.column("sequence", sa.Integer()),
    sa.column("inventory_record_id", sa.Integer()),
    sa.column("normalized_path", sa.Text()),
    sa.column("path", sa.Text()),
    sa.column("reason", sa.String()),
    sa.column("operation_id", sa.String()),
    sa.column("recorded_at", sa.DateTime()),
)
_RECORDS = sa.table(
    "inventory_records",
    sa.column("id", sa.Integer()),
    sa.column("normalized_path", sa.Text()),
    sa.column("discovered_at", sa.DateTime()),
    sa.column("size_bytes", sa.Integer()),
    sa.column("modified_time_ns", sa.Integer()),
)


@dataclass(frozen=True, slots=True)
class _Move:
    source: str
    source_key: str
    target_key: str
    size: int
    modified: int
    operation: str
    when: datetime


@dataclass(frozen=True, slots=True)
class _Owner:
    record_id: int
    discovered: datetime
    size: int
    modified: int


def _same_identity(owner: _Owner, move: _Move) -> bool:
    """The owner holds the moved file: the same size and modification time.

    A network share can later report a file's time to the whole second only (the production
    library's share does once a file is closed), so a time that keeps its second still matches.
    """

    if owner.size != move.size:
        return False
    return owner.modified == move.modified or (
        (owner.modified % _SECOND_NS == 0 or move.modified % _SECOND_NS == 0)
        and owner.modified // _SECOND_NS == move.modified // _SECOND_NS
    )


def _moves(connection: sa.Connection) -> Iterator[_Move]:
    events = connection.execute(
        sa.select(
            _EVENTS.c.operation_id,
            _EVENTS.c.transaction_kind,
            _EVENTS.c.payload_document,
            _EVENTS.c.occurred_at,
        )
        .where(_EVENTS.c.event_type == "COMMITTED")
        .order_by(_EVENTS.c.sequence.desc())
    )
    for operation, kind, payload, when in events:
        try:
            outer = json.loads(payload)
            plan = json.loads(outer["plan_document"])
            members = plan["members"] if outer["plan_id"] == plan["plan_id"] else None
        except (KeyError, RecursionError, TypeError, ValueError):
            continue
        if not isinstance(members, list):
            continue
        for member in members:
            try:
                source = member["source"]["path"]
                target = member["target_path"]
                size = member["source"]["size_bytes"]
                modified = member["source"]["modified_time_ns"]
            except (KeyError, TypeError):
                continue
            if (
                not isinstance(source, str)
                or not isinstance(target, str)
                or not all(
                    0 < len(path) <= 32767 and "\x00" not in path and os.path.isabs(path)
                    for path in (source, target)
                )
                or type(size) is not int
                or type(modified) is not int
            ):
                continue
            if kind == "filename_undo":
                source, target = target, source
            # The same platform-specific key the inventory used at this revision.
            source_key = os.path.normcase(os.path.abspath(source))
            target_key = os.path.normcase(os.path.abspath(target))
            if source_key != target_key:
                yield _Move(source, source_key, target_key, size, modified, operation, when)


def upgrade() -> None:
    connection = op.get_bind()
    moves = list(_moves(connection))
    keys = sorted({key for move in moves for key in (move.source_key, move.target_key)})
    owners: dict[str, _Owner] = {}
    departures: dict[str, list[tuple[datetime, _Owner]]] = defaultdict(list)
    for start in range(0, len(keys), _BATCH):
        chunk = keys[start : start + _BATCH]
        identity = (
            _RECORDS.c.id,
            _RECORDS.c.discovered_at,
            _RECORDS.c.size_bytes,
            _RECORDS.c.modified_time_ns,
        )
        for key, *identity_values in connection.execute(
            sa.select(_RECORDS.c.normalized_path, *identity).where(
                _RECORDS.c.normalized_path.in_(chunk)
            )
        ):
            owners[key] = _Owner(*identity_values)
        for key, moment, *identity_values in connection.execute(
            sa.select(_HISTORY.c.normalized_path, _HISTORY.c.recorded_at, *identity)
            .join(_RECORDS, _RECORDS.c.id == _HISTORY.c.inventory_record_id)
            .where(_HISTORY.c.normalized_path.in_(chunk))
            .order_by(_HISTORY.c.recorded_at, _HISTORY.c.sequence)
        ):
            departures[key].append((moment, _Owner(*identity_values)))

    # Working back from the newest rename links old names even when no inventory row
    # holds the intermediate target anymore. The first later departure of the target
    # is the relevant one when a path has been reused.
    next_move: dict[str, tuple[datetime, _Owner | None]] = {}
    additions: list[dict[str, object]] = []
    already_recorded = set(departures)
    for move in moves:
        later = next_move.get(move.target_key)
        history = departures.get(move.target_key, [])
        index = bisect_right(history, move.when, key=lambda entry: entry[0])
        if index < len(history) and (later is None or history[index][0] <= later[0]):
            later = history[index]
        owner = later[1] if later is not None else owners.get(move.target_key)
        if owner is not None and (owner.discovered > move.when or not _same_identity(owner, move)):
            owner = None
        next_move[move.source_key] = (move.when, owner)
        # Existing history wins. Appending an older owner at an already recorded path
        # would make it the newest row for callers that resolve aliases by sequence.
        if owner is None or move.source_key in already_recorded:
            continue
        already_recorded.add(move.source_key)
        additions.append(
            {
                "inventory_record_id": owner.record_id,
                "normalized_path": move.source_key,
                "path": move.source,
                "reason": "backfill",
                "operation_id": move.operation,
                "recorded_at": move.when,
            }
        )
    if additions:
        connection.execute(_HISTORY.insert(), additions)


def downgrade() -> None:
    """Keep the recovered append-only evidence, which the previous schema already accepts."""
