"""Record workflow outcomes that occur before a media transaction begins.

Revision ID: 0029_workflow_activity_events
Revises: 0028_duplicate_recovery_events
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0029_workflow_activity_events"
down_revision = "0028_duplicate_recovery_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_activity_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False, unique=True),
        sa.Column("operation_kind", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "operation_kind IN ('metadata_apply','bulk_apply','artwork_embed','research') AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "length(source_path) BETWEEN 1 AND 32767 AND length(message) BETWEEN 1 AND 4096",
            name="ck_workflow_activity_event_shape",
        ),
    )
    op.create_index(
        "ix_workflow_activity_kind_sequence",
        "workflow_activity_events",
        ["operation_kind", "sequence"],
    )
    op.execute(
        """
        CREATE TRIGGER workflow_activity_events_update_guard
        BEFORE UPDATE ON workflow_activity_events
        BEGIN SELECT RAISE(ABORT, 'workflow activity events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER workflow_activity_events_delete_guard
        BEFORE DELETE ON workflow_activity_events
        BEGIN SELECT RAISE(ABORT, 'workflow activity events are append-only'); END
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_update_guard")
    op.drop_index("ix_workflow_activity_kind_sequence", table_name="workflow_activity_events")
    op.drop_table("workflow_activity_events")
