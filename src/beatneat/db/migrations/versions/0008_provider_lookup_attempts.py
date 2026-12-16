"""Add immutable per-run provider lookup attempts.

Revision ID: 0008_provider_lookup_attempts
Revises: 0007_provider_results
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_provider_lookup_attempts"
down_revision: str | None = "0007_provider_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist every provider attempt independently from its deduplicated job."""
    op.create_table(
        "provider_lookup_attempts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "identification_run_id",
            sa.String(length=36),
            sa.ForeignKey("identification_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "provider_lookup_job_id",
            sa.String(length=36),
            sa.ForeignKey("provider_lookup_jobs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_provider_lookup_attempts_run",
        "provider_lookup_attempts",
        ["identification_run_id", "id"],
    )
    op.create_index(
        "ix_provider_lookup_attempts_job",
        "provider_lookup_attempts",
        ["provider_lookup_job_id", "id"],
    )


def downgrade() -> None:
    """Remove per-run attempt history while retaining deduplicated jobs."""
    op.drop_index("ix_provider_lookup_attempts_job", table_name="provider_lookup_attempts")
    op.drop_index("ix_provider_lookup_attempts_run", table_name="provider_lookup_attempts")
    op.drop_table("provider_lookup_attempts")
