"""Add durable bounded multi-file Apply and Undo coordination events.

Revision ID: 0026_bulk_file_transactions
Revises: 0025_audio_integrity_audits
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0026_bulk_file_transactions"
down_revision = "0025_audio_integrity_audits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create an immutable coordination stream for bounded batch writes."""

    op.create_table(
        "bulk_file_transaction_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(length=32), nullable=True),
        sa.Column("transaction_kind", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('bulk_file_apply','bulk_file_undo') AND "
            "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','COMPENSATION_INTENT',"
            "'MEMBER_ROLLED_BACK','MEMBER_UNDONE','COMMITTED','ROLLED_BACK',"
            "'RECOVERED_ROLLED_BACK','RECOVERED_COMMITTED','RECOVERY_REQUIRED') AND "
            "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 131072 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "json_type(payload_document, '$.plan_id') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_id')) = 64 AND "
            "json_extract(payload_document, '$.plan_id') NOT GLOB '*[^0-9a-f]*' AND "
            "json_type(payload_document, '$.manifest_ids') = 'array' AND "
            "json_array_length(payload_document, '$.manifest_ids') BETWEEN 2 AND 256 AND "
            "json_type(payload_document, '$.member_operation_ids') = 'array' AND "
            "json_array_length(payload_document, '$.member_operation_ids') = "
            "json_array_length(payload_document, '$.manifest_ids') AND "
            "json_extract(payload_document, '$.member_count') = "
            "json_array_length(payload_document, '$.manifest_ids')",
            name="ck_bulk_file_event_identity_shape",
        ),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_bulk_file_event_operation_index"
        ),
    )
    op.create_index(
        "ix_bulk_file_event_operation_sequence",
        "bulk_file_transaction_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_bulk_file_event_type_sequence",
        "bulk_file_transaction_events",
        ["event_type", "sequence"],
    )
    op.execute(
        """
        CREATE TRIGGER bulk_file_transaction_events_insert_guard
        BEFORE INSERT ON bulk_file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM bulk_file_transaction_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'bulk file event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
                THEN RAISE(ABORT, 'bulk file transaction must begin with intent') END;
            SELECT CASE WHEN NEW.event_index = 1 AND (
                (NEW.transaction_kind = 'bulk_file_apply' AND NEW.parent_operation_id IS NOT NULL)
                OR (NEW.transaction_kind = 'bulk_file_undo' AND NEW.parent_operation_id IS NULL))
                THEN RAISE(ABORT, 'bulk file transaction parent shape is invalid') END;
            SELECT CASE WHEN EXISTS(
                SELECT 1 FROM json_each(NEW.payload_document, '$.manifest_ids') member
                WHERE member.type != 'text' OR length(member.value) != 64
                   OR member.value GLOB '*[^0-9a-f]*')
                THEN RAISE(ABORT, 'bulk file manifest identity is invalid') END;
            SELECT CASE WHEN EXISTS(
                SELECT 1 FROM json_each(NEW.payload_document, '$.member_operation_ids') member
                WHERE member.type != 'text' OR length(member.value) != 32
                   OR member.value GLOB '*[^0-9a-f]*')
                THEN RAISE(ABORT, 'bulk member operation identity is invalid') END;
            SELECT CASE WHEN NEW.event_index = 1
                AND NEW.transaction_kind = 'bulk_file_undo'
                AND NOT EXISTS(
                    SELECT 1 FROM bulk_file_transaction_events parent
                    WHERE parent.operation_id = NEW.parent_operation_id
                      AND parent.transaction_kind = 'bulk_file_apply'
                      AND parent.event_index = (
                          SELECT MAX(candidate.event_index)
                          FROM bulk_file_transaction_events candidate
                          WHERE candidate.operation_id = NEW.parent_operation_id)
                      AND parent.event_type IN ('COMMITTED','RECOVERED_COMMITTED'))
                THEN RAISE(ABORT, 'bulk Undo parent is not committed') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM bulk_file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND (
                    (NEW.transaction_kind = 'bulk_file_apply' AND (
                      (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN
                        ('MEMBER_COMMITTED','COMPENSATION_INTENT','ROLLED_BACK',
                         'RECOVERY_REQUIRED'))
                      OR (previous.event_type = 'MEMBER_COMMITTED' AND NEW.event_type IN
                        ('MEMBER_COMMITTED','COMMITTED','RECOVERED_COMMITTED','COMPENSATION_INTENT',
                         'RECOVERY_REQUIRED'))
                      OR (previous.event_type = 'COMPENSATION_INTENT' AND NEW.event_type IN
                        ('MEMBER_ROLLED_BACK','ROLLED_BACK','RECOVERY_REQUIRED'))
                      OR (previous.event_type = 'MEMBER_ROLLED_BACK' AND NEW.event_type IN
                        ('MEMBER_ROLLED_BACK','ROLLED_BACK','RECOVERED_ROLLED_BACK',
                         'RECOVERY_REQUIRED'))))
                    OR (NEW.transaction_kind = 'bulk_file_undo' AND (
                      (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN
                        ('MEMBER_UNDONE','RECOVERED_COMMITTED','RECOVERY_REQUIRED'))
                      OR (previous.event_type = 'MEMBER_UNDONE' AND NEW.event_type IN
                        ('MEMBER_UNDONE','COMMITTED','RECOVERED_COMMITTED',
                         'RECOVERY_REQUIRED'))))))
                THEN RAISE(ABORT, 'illegal bulk file transaction transition') END;
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM bulk_file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND (previous.transaction_kind != NEW.transaction_kind
                       OR previous.parent_operation_id IS NOT NEW.parent_operation_id
                       OR json_extract(previous.payload_document, '$.plan_id')
                          IS NOT json_extract(NEW.payload_document, '$.plan_id')
                       OR json(json_extract(previous.payload_document, '$.manifest_ids'))
                          IS NOT json(json_extract(NEW.payload_document, '$.manifest_ids'))))
                THEN RAISE(ABORT, 'bulk file transaction identity changed') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER bulk_file_transaction_events_update_guard
        BEFORE UPDATE ON bulk_file_transaction_events
        FOR EACH ROW BEGIN
            SELECT RAISE(ABORT, 'bulk file transaction events are append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER bulk_file_transaction_events_delete_guard
        BEFORE DELETE ON bulk_file_transaction_events
        FOR EACH ROW BEGIN
            SELECT RAISE(ABORT, 'bulk file transaction events are append-only');
        END
        """
    )


def downgrade() -> None:
    """Remove batch coordination only when explicitly downgrading the schema."""

    op.execute("DROP TRIGGER IF EXISTS bulk_file_transaction_events_insert_guard")
    op.execute("DROP TRIGGER IF EXISTS bulk_file_transaction_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS bulk_file_transaction_events_delete_guard")
    op.drop_index("ix_bulk_file_event_type_sequence", table_name="bulk_file_transaction_events")
    op.drop_index(
        "ix_bulk_file_event_operation_sequence", table_name="bulk_file_transaction_events"
    )
    op.drop_table("bulk_file_transaction_events")
