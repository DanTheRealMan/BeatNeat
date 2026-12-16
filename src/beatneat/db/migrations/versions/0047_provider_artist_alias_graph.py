"""Persist provider-backed artist display aliases.

Revision ID: 0047_provider_artist_alias_graph
Revises: 0046_provider_retry_fingerprint_queue
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0047_provider_artist_alias_graph"
down_revision = "0046_provider_retry_fingerprint_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the stable provider-artist alias graph."""

    op.create_table(
        "provider_artist_aliases",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("provider_artist_id", sa.String(length=128), nullable=False),
        sa.Column("normalized_alias", sa.String(length=500), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "provider",
            "provider_artist_id",
            "normalized_alias",
            name="pk_provider_artist_aliases",
        ),
    )


def downgrade() -> None:
    """Remove derived provider alias facts without touching media or provider evidence."""

    op.drop_table("provider_artist_aliases")
