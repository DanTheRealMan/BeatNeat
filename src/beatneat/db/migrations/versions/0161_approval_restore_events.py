"""Journal the approvals put back after a failed Apply.

Revision ID: 0161_approval_restore_events
Revises: 0160_genre_history_index

0.8.63 (``review.rolled_back_approvals.*``; ``db/rolled_back_approvals``). Before 0.8.62, a Bulk
Apply that stopped part-way put every written file back from its verified backup, but the files'
approvals stayed marked as used: Review showed them as applied and its Approved queue no longer
offered them. The repair gives each such file its approval back, in the database only, and keeps
one append-only history per file in ``approval_restore_events``
(``db/rolled_back_approvals.APPROVAL_RESTORE_SPEC``):

``STARTED`` (what the record held, what it gets back, and the journal evidence that its write was
put back) and ``RESTORED`` in the transaction that changes the record; ``RESTORED`` ->
``UNDONE`` when Undo puts back what the record held. Each event carries its run (one execute,
32 hex) and the file's path as it was, which never change within an entry.

The table is append-only (update and delete refused) and its insert guard agrees with the spec.
A downgrade is refused while the journal holds an entry: its Undo needs it. Plain SQL only
(SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0161_approval_restore_events"
down_revision = "0160_genre_history_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# A new table without foreign keys: no references change.
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "approval_restore_events"
EVENT_TYPES = ("STARTED", "RESTORED", "UNDONE")
TRANSITIONS = ("STARTED>RESTORED", "RESTORED>UNDONE")
_LABEL = "approval restore"
_INDEX = "ix_approval_restore_event"
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"
_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096 AND "
    "COALESCE(json_type(payload_document, '$.details'), 'object') = 'object'"
)


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    """Create the append-only journal with its transition guards."""

    op.create_table(
        TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("restore_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column="restore_id")
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_quoted(EVENT_TYPES)}) AND event_index >= 1 AND "
            "length(source_path) BETWEEN 1 AND 32767 AND " + _PAYLOAD_SHAPE,
            name=f"ck_{TABLE}_shape",
        ),
        sa.UniqueConstraint("restore_id", "event_index", name=f"uq_{TABLE}_index"),
    )
    op.create_index(f"{_INDEX}_entry", TABLE, ["restore_id", "sequence"])
    op.create_index(f"{_INDEX}_run", TABLE, ["run_id", "sequence"])
    op.create_index(f"{_INDEX}_type", TABLE, ["event_type", "sequence"])
    op.execute(
        f"""
        CREATE TRIGGER {TABLE}_insert_guard
        BEFORE INSERT ON {TABLE}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {TABLE} WHERE restore_id = NEW.restore_id), 1)
                THEN RAISE(ABORT, '{_LABEL} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{_LABEL} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {TABLE} previous
                WHERE previous.restore_id = NEW.restore_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.source_path = NEW.source_path
                  AND previous.event_type || '>' || NEW.event_type IN ({_quoted(TRANSITIONS)}))
                THEN RAISE(ABORT, 'illegal {_LABEL} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for suffix, statement in (
        ("update_guard", "BEFORE UPDATE"),
        ("delete_guard", "BEFORE DELETE"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {TABLE}_{suffix}
            {statement} ON {TABLE}
            BEGIN SELECT RAISE(ABORT, '{_LABEL} events are append-only'); END
            """  # nosec B608 # only fixed module literals are interpolated
        )


def refuse_downgrade(bind: Connection) -> None:
    """A kept entry refuses the downgrade (its Undo needs the journal); an empty journal goes."""

    if bind.execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:  # nosec B608
        raise RuntimeError(
            "The approval restore journal holds entries (their Undo needs it); downgrade would "
            "discard that history."
        )


def downgrade() -> None:
    """Drop the empty journal (a kept entry refuses first, see ``refuse_downgrade``)."""

    refuse_downgrade(op.get_bind())
    for suffix in ("delete_guard", "update_guard", "insert_guard"):
        op.execute(f"DROP TRIGGER IF EXISTS {TABLE}_{suffix}")
    for name in (f"{_INDEX}_type", f"{_INDEX}_run", f"{_INDEX}_entry"):
        op.drop_index(name, table_name=TABLE)
    op.drop_table(TABLE)
