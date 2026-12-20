"""Record whether a Review approval was manual or created by Full Auto.

Revision ID: 0049_review_decision_origin
Revises: 0048_backfill_provider_artist_aliases
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0049_review_decision_origin"
down_revision = "0048_backfill_provider_artist_aliases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Default historical decisions to protected manual authority."""

    op.add_column(
        "review_decisions",
        sa.Column(
            "origin",
            sa.String(length=32),
            sa.CheckConstraint("origin IN ('manual', 'full_auto')"),
            nullable=False,
            server_default="manual",
        ),
    )


def downgrade() -> None:
    """Remove decision provenance without changing any decision snapshots."""

    op.drop_column("review_decisions", "origin")
