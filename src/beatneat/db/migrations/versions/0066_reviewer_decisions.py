"""Durable reviewer decisions and the inventory path history (0.7.70).

Revision ID: 0066_reviewer_decisions
Revises: 0065_plex_artist_repair_events

``reviewer_decisions`` holds one row per explicit reviewer decision about a track, keyed by its
inventory record (which follows the file through renames): ``keep`` (the current tags are
right), ``hold`` (never write it automatically), ``values`` (reviewer-supplied values),
``candidate`` (research's candidate of a MusicBrainz release, by release id, not by the volatile
candidate id), ``reject`` (never propose or approve automatically a candidate of that release)
and ``cover`` (the track's reviewed cover). A row is immutable; what happens to it later is an
append-only ``reviewer_decision_events`` row: ``approved`` (it became the track's Review
approval), ``closed`` (it closed a Review row research reopened), ``stale`` (it no longer fits:
the audio changed, the kept tags changed, the release is no longer among the evidence, the
written values are gone), ``superseded`` and ``revoked``. A stale decision can only be revoked
or superseded; a superseded or revoked one takes no more events. The guards below must agree with
``db/reviewer_decision_repository.TRANSITIONS``.

``inventory_path_history`` records each path an inventory record left (an Apply's rename or move,
a filename-only rename, an artwork projection's other spelling, a committed target that replaced
its source row), so a former path resolves to the record that now holds the file. It is
backfilled here from the committed file transactions.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0066_reviewer_decisions"
down_revision = "0065_plex_artist_repair_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = "'keep','hold','values','candidate','reject','cover'"
_EVENTS = "'approved','closed','stale','superseded','revoked'"
_UUID = (
    "length({column}) = 36 AND substr({column}, 9, 1) = '-' AND substr({column}, 14, 1) = '-' "
    "AND substr({column}, 19, 1) = '-' AND substr({column}, 24, 1) = '-' AND "
    "{column} = lower({column}) AND replace({column}, '-', '') NOT GLOB '*[^0-9a-f]*'"
)


def _uuid(column: str) -> str:
    return _UUID.format(column=column)


def upgrade() -> None:
    """Create the decision tables with their append-only guards, then backfill the history."""

    op.create_table(
        "reviewer_decisions",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(length=36), nullable=False, unique=True),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("release_id", sa.String(length=36)),
        sa.Column("recording_id", sa.String(length=36)),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("source_size_bytes", sa.Integer(), nullable=False),
        sa.Column("source_modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("fingerprint_algorithm", sa.String(length=32)),
        sa.Column("fingerprint_digest", sa.String(length=64)),
        sa.Column("supersedes_id", sa.String(length=36)),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"{_uuid('id')} AND inventory_record_id > 0 AND kind IN ({_KINDS}) AND "
            "(release_id IS NULL OR (" + _uuid("release_id") + ")) AND "
            "(recording_id IS NULL OR (" + _uuid("recording_id") + ")) AND "
            "(kind NOT IN ('candidate','reject') OR release_id IS NOT NULL) AND "
            "(kind IN ('candidate','values') OR recording_id IS NULL) AND "
            "(kind IN ('candidate','reject','values') OR release_id IS NULL) AND "
            "(supersedes_id IS NULL OR (" + _uuid("supersedes_id") + ")) AND "
            "length(trim(note)) BETWEEN 1 AND 500 AND note = trim(note) AND "
            "length(path) BETWEEN 1 AND 32767 AND source_size_bytes >= 0 AND "
            "(fingerprint_digest IS NULL) = (fingerprint_algorithm IS NULL) AND "
            "length(document) BETWEEN 2 AND 65536 AND json_valid(document) AND "
            "json_type(document) = 'object'",
            name="ck_reviewer_decision_shape",
        ),
    )
    op.create_index(
        "ix_reviewer_decision_inventory",
        "reviewer_decisions",
        ["inventory_record_id", "sequence"],
    )
    op.create_index(
        "ix_reviewer_decision_kind_release",
        "reviewer_decisions",
        ["inventory_record_id", "kind", "release_id"],
    )
    op.create_table(
        "reviewer_decision_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "decision_id",
            sa.String(length=36),
            sa.ForeignKey("reviewer_decisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("event", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"event IN ({_EVENTS}) AND length(reason) BETWEEN 1 AND 64 AND "
            "reason NOT GLOB '*[^a-z0-9_]*' AND length(message) BETWEEN 1 AND 4096 AND "
            "length(details) BETWEEN 2 AND 65536 AND json_valid(details) AND "
            "json_type(details) = 'object'",
            name="ck_reviewer_decision_event_shape",
        ),
    )
    op.create_index(
        "ix_reviewer_decision_event_decision",
        "reviewer_decision_events",
        ["decision_id", "event", "sequence"],
    )
    op.create_table(
        "inventory_path_history",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("normalized_path", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("operation_id", sa.String(length=64)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "inventory_record_id > 0 AND length(normalized_path) BETWEEN 1 AND 32767 AND "
            "length(path) BETWEEN 1 AND 32767 AND reason IN "
            "('apply','filename_rename','artwork','superseded_row','backfill')",
            name="ck_inventory_path_history_shape",
        ),
    )
    op.create_index(
        "ix_inventory_path_history_path",
        "inventory_path_history",
        ["normalized_path", "sequence"],
    )
    for table, label in (
        ("reviewer_decisions", "reviewer decisions"),
        ("reviewer_decision_events", "reviewer decision events"),
        ("inventory_path_history", "inventory path history"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {table}_update_guard BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT, '{label} are append-only'); END
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_delete_guard BEFORE DELETE ON {table}
            BEGIN SELECT RAISE(ABORT, '{label} are append-only'); END
            """
        )
    op.execute(
        """
        CREATE TRIGGER reviewer_decision_events_insert_guard
        BEFORE INSERT ON reviewer_decision_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN EXISTS(
                SELECT 1 FROM reviewer_decision_events previous
                WHERE previous.decision_id = NEW.decision_id
                  AND previous.event IN ('superseded','revoked'))
                THEN RAISE(ABORT, 'the reviewer decision is no longer in force') END;
            SELECT CASE WHEN NEW.event NOT IN ('superseded','revoked') AND EXISTS(
                SELECT 1 FROM reviewer_decision_events previous
                WHERE previous.decision_id = NEW.decision_id AND previous.event = 'stale')
                THEN RAISE(ABORT, 'a stale reviewer decision is only revoked or superseded')
                END;
            SELECT CASE WHEN NEW.event IN ('approved','closed') AND NOT EXISTS(
                SELECT 1 FROM reviewer_decisions decision
                WHERE decision.id = NEW.decision_id
                  AND (decision.kind IN ('candidate','values')
                       OR (NEW.event = 'closed' AND decision.kind = 'keep')))
                THEN RAISE(ABORT, 'this reviewer decision kind is never approved or closed')
                END;
        END
        """
    )
    _backfill_path_history()


def _normalize(path: str) -> str:
    # The inventory's key (db.repositories.normalize_path as of 0.7.70).
    return os.path.normcase(os.path.abspath(path))


def _backfill_path_history() -> None:
    """Record every path a committed file transaction moved a record away from.

    Each committed Apply or Undo whose target differs from its source moved one inventory record.
    Chains (A -> B, then B -> C) are followed to the record that now holds the last path; a path
    that leads nowhere (the file was removed since) is left out.
    """

    connection = op.get_bind()
    tables = set(sa.inspect(connection).get_table_names())
    if not {"file_transaction_events", "inventory_records"} <= tables:
        return
    moves: dict[str, tuple[str, str, str]] = {}
    rows = connection.execute(
        sa.text(
            "SELECT operation_id, json_extract(payload_document, '$.source'), "
            "json_extract(payload_document, '$.target') FROM file_transaction_events "
            "WHERE event_type = 'COMMITTED' AND json_valid(payload_document) "
            "AND json_type(payload_document, '$.source') = 'text' "
            "AND json_type(payload_document, '$.target') = 'text' "
            "AND json_extract(payload_document, '$.source') != "
            "json_extract(payload_document, '$.target') ORDER BY sequence"
        )
    )
    for operation_id, source, target in rows:
        if not isinstance(source, str) or not isinstance(target, str) or not source or not target:
            continue
        source_key = _normalize(source)
        target_key = _normalize(target)
        if source_key != target_key:
            moves[source_key] = (source, target_key, str(operation_id))
    if not moves:
        return
    holders = {
        str(key): int(record_id)
        for record_id, key in connection.execute(
            sa.text(
                "SELECT id, normalized_path FROM inventory_records WHERE status != 'unavailable'"
            )
        )
    }
    recorded_at = datetime.now(UTC).replace(tzinfo=None)
    history = sa.table(
        "inventory_path_history",
        sa.column("inventory_record_id", sa.Integer()),
        sa.column("normalized_path", sa.Text()),
        sa.column("path", sa.Text()),
        sa.column("reason", sa.String()),
        sa.column("operation_id", sa.String()),
        sa.column("recorded_at", sa.DateTime()),
    )
    batch: list[dict[str, object]] = []
    for source_key, (source, target_key, operation_id) in moves.items():
        if source_key in holders:
            continue  # another file holds the former path now
        key, seen = target_key, {source_key}
        while key in moves and key not in holders and key not in seen and len(seen) < 64:
            seen.add(key)
            key = moves[key][1]
        record_id = holders.get(key)
        if record_id is None:
            continue
        batch.append(
            {
                "inventory_record_id": record_id,
                "normalized_path": source_key,
                "path": source,
                "reason": "backfill",
                "operation_id": operation_id[:64],
                "recorded_at": recorded_at,
            }
        )
        if len(batch) >= 2000:
            op.bulk_insert(history, batch)
            batch = []
    if batch:
        op.bulk_insert(history, batch)


def downgrade() -> None:
    """Refuse to discard reviewer decisions; empty decision tables and the history are dropped."""

    existing = op.get_bind().execute(sa.text("SELECT id FROM reviewer_decisions LIMIT 1")).first()
    if existing is not None:
        raise RuntimeError(
            "Reviewer decisions are present; downgrade would discard the reviewers' keep, "
            "hold, values, candidate, reject and cover decisions."
        )
    op.execute("DROP TRIGGER IF EXISTS reviewer_decision_events_insert_guard")
    for table in ("inventory_path_history", "reviewer_decision_events", "reviewer_decisions"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_delete_guard")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_update_guard")
    op.drop_index("ix_inventory_path_history_path", table_name="inventory_path_history")
    op.drop_table("inventory_path_history")
    op.drop_index("ix_reviewer_decision_event_decision", table_name="reviewer_decision_events")
    op.drop_table("reviewer_decision_events")
    op.drop_index("ix_reviewer_decision_kind_release", table_name="reviewer_decisions")
    op.drop_index("ix_reviewer_decision_inventory", table_name="reviewer_decisions")
    op.drop_table("reviewer_decisions")
