"""Persist the per-proposal Keep current filename choice.

Revision ID: 0044_review_filename_choice
Revises: 0043_settled_recovery_resolution
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0044_review_filename_choice"
down_revision = "0043_settled_recovery_resolution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add an immutable filename choice to each Review decision snapshot."""

    op.add_column(
        "review_decisions",
        sa.Column(
            "keep_current_filename",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    """Remove the Review filename choice."""

    # Supported SQLite releases can drop this unreferenced column in place. Rebuilding the
    # append-only Review table would temporarily invalidate transaction guard triggers that
    # deliberately reference it.
    op.drop_column("review_decisions", "keep_current_filename")
