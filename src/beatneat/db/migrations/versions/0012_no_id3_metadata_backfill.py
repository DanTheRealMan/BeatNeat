"""Correct historical no-ID3 rows to an inspected metadata state.

Revision ID: 0012_no_id3_metadata_backfill
Revises: 0011_leaf_history_guards
"""

from __future__ import annotations

from alembic import op

revision = "0012_no_id3_metadata_backfill"
down_revision = "0011_leaf_history_guards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Mark successfully inspected files without ID3 containers as read."""
    op.execute(
        """
        UPDATE inventory_records
        SET metadata_state = 'read'
        WHERE status = 'no_id3'
          AND inspected_at IS NOT NULL
          AND metadata_state = 'pending'
        """
    )


def downgrade() -> None:
    """Restore the pre-correction projection for historical no-ID3 rows."""
    op.execute(
        """
        UPDATE inventory_records
        SET metadata_state = 'pending'
        WHERE status = 'no_id3'
          AND inspected_at IS NOT NULL
          AND metadata_state = 'read'
        """
    )
