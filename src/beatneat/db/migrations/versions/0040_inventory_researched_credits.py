"""Persist researched-credit tags in the current inventory snapshot.

Revision ID: 0040_inventory_researched_credits
Revises: 0039_plex_workflow_history
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0040_inventory_researched_credits"
down_revision = "0039_plex_workflow_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inventory_records", sa.Column("metadata_inspection_version", sa.Integer(), nullable=True)
    )
    op.add_column("inventory_records", sa.Column("composer", sa.Text(), nullable=True))
    op.add_column("inventory_records", sa.Column("producer", sa.Text(), nullable=True))
    op.add_column("inventory_records", sa.Column("publisher", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("inventory_records", "publisher")
    op.drop_column("inventory_records", "producer")
    op.drop_column("inventory_records", "composer")
    op.drop_column("inventory_records", "metadata_inspection_version")
