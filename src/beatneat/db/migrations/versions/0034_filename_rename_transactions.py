"""Add append-only filename-only Apply and Undo transactions.

Revision ID: 0034_filename_rename_transactions
Revises: 0033_researched_credit_metadata
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0034_filename_rename_transactions"
down_revision = "0033_researched_credit_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "filename_rename_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(length=32), nullable=True),
        sa.Column("transaction_kind", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_filename_rename_operation_event"
        ),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('filename_apply','filename_undo') AND "
            "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','MEMBER_RESTORED',"
            "'COMMITTED','ROLLED_BACK','RECOVERY_REQUIRED') AND "
            "event_index BETWEEN 1 AND 1024 AND length(payload_document) BETWEEN 2 AND 131072 "
            "AND json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "json_type(payload_document, '$.plan_id') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_id')) = 64 AND "
            "json_type(payload_document, '$.plan_document') = 'text' AND "
            "length(json_extract(payload_document, '$.plan_document')) BETWEEN 2 AND 131072",
            name="ck_filename_rename_event_shape",
        ),
    )
    op.create_index(
        "ix_filename_rename_operation_sequence",
        "filename_rename_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_filename_rename_type_sequence",
        "filename_rename_events",
        ["event_type", "sequence"],
    )
    op.execute(
        """
        CREATE TRIGGER filename_rename_events_update_guard
        BEFORE UPDATE ON filename_rename_events
        BEGIN SELECT RAISE(ABORT, 'filename rename events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER filename_rename_events_delete_guard
        BEFORE DELETE ON filename_rename_events
        BEGIN SELECT RAISE(ABORT, 'filename rename events are append-only'); END
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS filename_rename_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS filename_rename_events_update_guard")
    op.drop_index("ix_filename_rename_type_sequence", table_name="filename_rename_events")
    op.drop_index("ix_filename_rename_operation_sequence", table_name="filename_rename_events")
    op.drop_table("filename_rename_events")
