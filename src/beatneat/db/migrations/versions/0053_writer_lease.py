"""Record which process may write the database (writer lease).

Revision ID: 0053_writer_lease
Revises: 0052_candidate_release_positions
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0053_writer_lease"
down_revision = "0052_candidate_release_positions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """One row: the long-running writer (API, MCP server) and its heartbeat (0.7.9).

    A second server started while the lease is fresh opens read-only instead of becoming a
    concurrent writer.
    """

    op.create_table(
        "writer_leases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("holder", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("process_id", sa.Integer(), nullable=False),
        sa.Column("acquired_at", sa.Text(), nullable=False),
        sa.Column("heartbeat_at", sa.Text(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_writer_leases_single_row"),
    )


def downgrade() -> None:
    """Drop the lease; servers then run without one."""

    op.drop_table("writer_leases")
