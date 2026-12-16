"""Allow a safely compensated file Apply to be retried.

Revision ID: 0036_retryable_file_apply
Revises: 0035_retryable_review_execution_snapshots
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0036_retryable_file_apply"
down_revision = "0035_retryable_review_execution_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Replace absolute decision consumption with one-live-or-committed Apply."""

    op.execute("DROP INDEX IF EXISTS uq_file_apply_review_decision")
    _create_guard()


def downgrade() -> None:
    """Restore the original one-attempt-per-decision constraint."""

    op.execute("DROP TRIGGER IF EXISTS trg_file_apply_single_live_decision")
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


def _create_guard() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_file_apply_single_live_decision
        BEFORE INSERT ON file_transaction_events
        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1
        BEGIN
            SELECT CASE WHEN EXISTS (
                SELECT 1
                FROM file_transaction_events AS prior
                WHERE prior.transaction_kind = 'file_apply'
                  AND prior.operation_id != NEW.operation_id
                  AND json_extract(
                      json_extract(prior.payload_document, '$.manifest_document'),
                      '$.decision_id'
                  ) = json_extract(
                      json_extract(NEW.payload_document, '$.manifest_document'),
                      '$.decision_id'
                  )
                  AND prior.event_index = (
                      SELECT MAX(latest.event_index)
                      FROM file_transaction_events AS latest
                      WHERE latest.operation_id = prior.operation_id
                  )
                  AND prior.event_type NOT IN (
                      'ABORTED', 'ROLLED_BACK', 'RECOVERED_NOT_PROMOTED'
                  )
            ) THEN RAISE(ABORT, 'Review decision already has a live or committed file Apply') END;
        END
        """
    )
