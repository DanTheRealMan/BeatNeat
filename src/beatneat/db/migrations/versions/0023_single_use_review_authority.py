"""Consume Review authority once and harden parent-derived Undo.

Revision ID: 0023_single_use_review_authority
Revises: 0022_review_execution_snapshots
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0023_single_use_review_authority"
down_revision = "0022_review_execution_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Prevent one approved Review decision from authorizing multiple Apply operations."""

    op.execute(
        """
        CREATE UNIQUE INDEX uq_file_apply_review_decision
        ON file_transaction_events (
            json_extract(
                json_extract(payload_document, '$.manifest_document'),
                '$.decision_id'
            )
        )
        WHERE transaction_kind = 'file_apply' AND event_index = 1
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_artwork_apply_review_decision
        ON artwork_transaction_events (
            json_extract(payload_document, '$.review_decision_id')
        )
        WHERE transaction_kind = 'artwork_apply' AND event_index = 1
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_event_provider_policy_guard
        BEFORE INSERT ON artwork_transaction_events
        FOR EACH ROW
        WHEN mp3_cleaner_artwork_provenance_valid(NEW.payload_document) != 1
        BEGIN
            SELECT RAISE(ABORT, 'artwork provenance violates provider URL policy');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_undo_parent_payload_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        WHEN NEW.transaction_kind = 'file_undo' AND NEW.event_index = 1
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1
                FROM file_transaction_events AS parent
                WHERE parent.operation_id = NEW.parent_operation_id
                  AND parent.transaction_kind = 'file_apply'
                  AND parent.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                  AND mp3_cleaner_file_undo_parent_valid(
                      NEW.operation_id,
                      NEW.payload_document,
                      parent.payload_document
                  ) = 1
            ) THEN RAISE(ABORT, 'file Undo payload does not match committed Apply parent') END;
        END
        """
    )


def downgrade() -> None:
    """Remove single-use Review authority enforcement."""

    op.execute("DROP TRIGGER IF EXISTS file_undo_parent_payload_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_event_provider_policy_guard")
    op.execute("DROP INDEX IF EXISTS uq_artwork_apply_review_decision")
    op.execute("DROP INDEX IF EXISTS uq_file_apply_review_decision")
