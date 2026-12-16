"""Add append-only artwork transaction events.

Revision ID: 0018_artwork_transaction_events
Revises: 0017_review_decision_history
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0018_artwork_transaction_events"
down_revision = "0017_review_decision_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = (
    "'INTENT_RECORDED','PREPARED','PROMOTION_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
    "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'"
)


def upgrade() -> None:
    """Create immutable ordered execution evidence without weakening plan history."""

    op.create_table(
        "artwork_transaction_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(length=32), nullable=True),
        sa.Column("transaction_kind", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_artwork_event_operation_index"),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('artwork_apply','artwork_undo') AND "
            f"event_type IN ({_EVENT_TYPES}) AND "
            "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 65536",
            name="ck_artwork_event_identity_shape",
        ),
    )
    op.create_index(
        "ix_artwork_event_operation_sequence",
        "artwork_transaction_events",
        ["operation_id", "event_index"],
        unique=False,
    )
    op.create_index(
        "ix_artwork_event_type_sequence",
        "artwork_transaction_events",
        ["event_type", "sequence"],
        unique=False,
    )
    op.execute(
        """
        CREATE TRIGGER artwork_transaction_event_insert_guard
        BEFORE INSERT ON artwork_transaction_events
        FOR EACH ROW
        WHEN
            NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM artwork_transaction_events
                 WHERE operation_id = NEW.operation_id), 1
            )
            OR (NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED')
            OR (NEW.event_index > 1 AND NOT EXISTS (
                SELECT 1 FROM artwork_transaction_events previous
                 WHERE previous.operation_id = NEW.operation_id
                   AND previous.event_index = NEW.event_index - 1
                   AND previous.transaction_kind = NEW.transaction_kind
                   AND COALESCE(previous.parent_operation_id, '') =
                       COALESCE(NEW.parent_operation_id, '')
                   AND (
                       (previous.event_type = 'INTENT_RECORDED' AND
                        NEW.event_type IN ('PREPARED','ABORTED','RECOVERED_NOT_PROMOTED',
                                           'RECOVERY_REQUIRED'))
                       OR
                       (previous.event_type = 'PREPARED' AND
                        NEW.event_type IN ('PROMOTION_INTENT','ABORTED','RECOVERED_NOT_PROMOTED',
                                           'RECOVERY_REQUIRED'))
                       OR
                       (previous.event_type = 'PROMOTION_INTENT' AND
                        NEW.event_type IN (
                            'ABORTED','COMMITTED','ROLLED_BACK','RECOVERED_COMMITTED',
                                           'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                   )
            ))
        BEGIN
            SELECT RAISE(ABORT, 'invalid artwork transaction event transition');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_transaction_event_update_guard
        BEFORE UPDATE ON artwork_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'artwork transaction events are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_transaction_event_delete_guard
        BEFORE DELETE ON artwork_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'artwork transaction events are immutable');
        END
        """
    )


def downgrade() -> None:
    """Remove the append-only artwork event store."""

    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_update_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_insert_guard")
    op.drop_index("ix_artwork_event_type_sequence", table_name="artwork_transaction_events")
    op.drop_index("ix_artwork_event_operation_sequence", table_name="artwork_transaction_events")
    op.drop_table("artwork_transaction_events")
