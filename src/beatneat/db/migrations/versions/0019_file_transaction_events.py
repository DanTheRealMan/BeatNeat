"""Add append-only managed-tag and standardized-path transaction events.

Revision ID: 0019_file_transaction_events
Revises: 0018_artwork_transaction_events
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0019_file_transaction_events"
down_revision = "0018_artwork_transaction_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create an immutable event stream for executable tag/path writes."""

    op.create_table(
        "file_transaction_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(length=32), nullable=True),
        sa.Column("transaction_kind", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('file_apply','file_undo') AND "
            "event_type IN ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT','TARGET_PROMOTED',"
            "'SOURCE_REMOVAL_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
            "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED') AND "
            "event_index >= 1 AND "
            "length(payload_document) BETWEEN 2 AND 65536",
            name="ck_file_event_identity_shape",
        ),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_file_event_operation_index"),
    )
    op.create_index(
        "ix_file_event_operation_sequence",
        "file_transaction_events",
        ["operation_id", "event_index"],
        unique=False,
    )
    op.create_index(
        "ix_file_event_type_sequence",
        "file_transaction_events",
        ["event_type", "sequence"],
        unique=False,
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_insert_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM file_transaction_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'file transaction event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
                THEN RAISE(ABORT, 'file transaction must begin with intent') END;
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM file_transaction_events
                WHERE operation_id = NEW.operation_id
                  AND (transaction_kind != NEW.transaction_kind
                       OR parent_operation_id IS NOT NEW.parent_operation_id))
                THEN RAISE(ABORT, 'file transaction identity changed') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND (
                    (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN
                      ('PREPARED','ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PREPARED' AND NEW.event_type IN
                      ('PROMOTION_INTENT','ABORTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event_type IN
                      ('COMMITTED','TARGET_PROMOTED','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'TARGET_PROMOTED' AND NEW.event_type IN
                      ('SOURCE_REMOVAL_INTENT','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'SOURCE_REMOVAL_INTENT' AND NEW.event_type IN
                      ('COMMITTED','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                  ))
                THEN RAISE(ABORT, 'illegal file transaction transition') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_update_guard
        BEFORE UPDATE ON file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'file transaction events are append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_delete_guard
        BEFORE DELETE ON file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'file transaction events are append-only');
        END
        """
    )


def downgrade() -> None:
    """Remove file transaction events and their immutable guards."""

    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_insert_guard")
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_update_guard")
    op.drop_index("ix_file_event_type_sequence", table_name="file_transaction_events")
    op.drop_index("ix_file_event_operation_sequence", table_name="file_transaction_events")
    op.drop_table("file_transaction_events")
