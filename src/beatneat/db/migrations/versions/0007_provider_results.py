"""Add immutable normalized provider result records.

Revision ID: 0007_provider_results
Revises: 0006_normalized_identification
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_provider_results"
down_revision: str | None = "0006_normalized_identification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist provider facts separately from candidate evaluation."""
    op.create_table(
        "provider_results",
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
            sa.ForeignKey("provider_lookup_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("result_kind", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("from_cache", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "identification_run_id",
            "provider",
            "result_kind",
            "external_id",
            name="uq_provider_result_run_identity",
        ),
    )
    op.create_index(
        "ix_provider_results_run_provider",
        "provider_results",
        ["identification_run_id", "provider"],
    )
    op.create_index(
        "ix_provider_results_external",
        "provider_results",
        ["provider", "external_id"],
    )


def downgrade() -> None:
    """Remove provider results while retaining lookup jobs and run history."""
    op.drop_index("ix_provider_results_external", table_name="provider_results")
    op.drop_index("ix_provider_results_run_provider", table_name="provider_results")
    op.drop_table("provider_results")
