"""Allow one append-only lifecycle to retain start and terminal workflow events.

Revision ID: 0030_workflow_activity_transitions
Revises: 0029_workflow_activity_events
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0030_workflow_activity_transitions"
down_revision = "0029_workflow_activity_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _create_event_table(*, transition_aware: bool) -> None:
    columns: list[Any] = [
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
    ]
    constraints: list[Any] = []
    event_index_shape = ""
    if transition_aware:
        columns.append(sa.Column("event_index", sa.Integer(), nullable=False))
        constraints.append(
            sa.UniqueConstraint(
                "operation_id",
                "event_index",
                name="uq_workflow_activity_operation_event",
            )
        )
        event_index_shape = "event_index BETWEEN 0 AND 1024 AND "
    else:
        columns[1] = sa.Column("operation_id", sa.String(length=32), nullable=False, unique=True)
    columns.extend(
        [
            sa.Column("operation_kind", sa.String(length=24), nullable=False),
            sa.Column("event_type", sa.String(length=16), nullable=False),
            sa.Column("source_path", sa.Text(), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        ]
    )
    constraints.append(
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"{event_index_shape}"
            "operation_kind IN ('metadata_apply','bulk_apply','artwork_embed','research') AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "length(source_path) BETWEEN 1 AND 32767 AND length(message) BETWEEN 1 AND 4096",
            name="ck_workflow_activity_event_shape",
        )
    )
    op.create_table("workflow_activity_events", *columns, *constraints)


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


def _drop_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS workflow_activity_events_update_guard")
    op.drop_index("ix_workflow_activity_kind_sequence", table_name="workflow_activity_events")


def upgrade() -> None:
    _drop_guards()
    op.rename_table("workflow_activity_events", "workflow_activity_events_v1")
    _create_event_table(transition_aware=True)
    op.execute(
        """
        INSERT INTO workflow_activity_events (
            sequence, operation_id, event_index, operation_kind, event_type,
            source_path, message, occurred_at
        )
        SELECT sequence, operation_id, 0, operation_kind, event_type,
               source_path, message, occurred_at
        FROM workflow_activity_events_v1
        """
    )
    op.drop_table("workflow_activity_events_v1")
    _create_guards()


def downgrade() -> None:
    duplicate_operation = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT operation_id FROM workflow_activity_events "
                "GROUP BY operation_id HAVING COUNT(*) > 1 LIMIT 1"
            )
        )
        .first()
    )
    if duplicate_operation is not None:
        raise RuntimeError(
            "Workflow activity transitions are present; downgrade would discard immutable History."
        )
    _drop_guards()
    op.rename_table("workflow_activity_events", "workflow_activity_events_v2")
    _create_event_table(transition_aware=False)
    op.execute(
        """
        INSERT INTO workflow_activity_events (
            sequence, operation_id, operation_kind, event_type,
            source_path, message, occurred_at
        )
        SELECT sequence, operation_id, operation_kind, event_type,
               source_path, message, occurred_at
        FROM workflow_activity_events_v2
        """
    )
    op.drop_table("workflow_activity_events_v2")
    _create_guards()
