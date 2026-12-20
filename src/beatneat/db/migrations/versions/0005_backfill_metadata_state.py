"""Backfill explicit metadata state from historical inspection facts.

Revision ID: 0005_backfill_metadata_state
Revises: 0004_review_dossiers
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0005_backfill_metadata_state"
down_revision: str | None = "0004_review_dossiers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Classify only rows whose historical inspection outcome is explicit."""
    connection = op.get_bind()
    connection.execute(
        text(
            """
            update inventory_records
            set metadata_state = 'read'
            where metadata_state = 'pending'
              and inspected_at is not null
              and status = 'ok'
            """
        )
    )
    connection.execute(
        text(
            """
            update inventory_records
            set metadata_state = 'failed'
            where metadata_state = 'pending'
              and inspected_at is not null
              and status = 'error'
            """
        )
    )


def downgrade() -> None:
    """Do not destroy truthful inspection classifications on downgrade."""
