"""Record Full Auto batches in immutable workflow History.

Revision ID: 0041_full_auto_workflow_history
Revises: 0040_inventory_researched_credits
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0041_full_auto_workflow_history"
down_revision = "0040_inventory_researched_credits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PREVIOUS_KINDS = "'metadata_apply','bulk_apply','artwork_embed','research','plex_sync'"
_FULL_AUTO_KINDS = f"{_PREVIOUS_KINDS},'full_auto'"


def upgrade() -> None:
    _rebuild(_FULL_AUTO_KINDS, suffix="v40")


def downgrade() -> None:
    existing = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT operation_id FROM workflow_activity_events "
                "WHERE operation_kind = 'full_auto' LIMIT 1"
            )
        )
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Full Auto workflow history is present; downgrade would invalidate immutable History."
        )
    _rebuild(_PREVIOUS_KINDS, suffix="v41")


def _rebuild(kinds: str, *, suffix: str) -> None:
    _drop_guards()
    previous = f"workflow_activity_events_{suffix}"
    op.rename_table("workflow_activity_events", previous)
    op.create_table(
        "workflow_activity_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("operation_kind", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_workflow_activity_operation_event"
        ),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "event_index BETWEEN 0 AND 1024 AND "
            f"operation_kind IN ({kinds}) AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "length(source_path) BETWEEN 1 AND 32767 AND length(message) BETWEEN 1 AND 4096",
            name="ck_workflow_activity_event_shape",
        ),
    )
    copy_statement = f"""
        INSERT INTO workflow_activity_events (
            sequence, operation_id, event_index, operation_kind, event_type,
            source_path, message, occurred_at
        )
        SELECT sequence, operation_id, event_index, operation_kind, event_type,
               source_path, message, occurred_at
        FROM {previous}
        """  # nosec B608 -- previous is generated solely from a UUID hex suffix above.
    op.execute(copy_statement)
    op.drop_table(previous)
    _create_guards()


def _drop_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_update_guard")
    op.drop_index("ix_workflow_activity_kind_sequence", table_name="workflow_activity_events")


def _create_guards() -> None:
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
