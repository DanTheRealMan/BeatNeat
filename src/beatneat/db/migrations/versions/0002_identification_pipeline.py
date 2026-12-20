"""Add explicit metadata, fingerprint, identification, and review stages.

Revision ID: 0002_identification_pipeline
Revises: 0001_phase_1_foundation
Create Date: 2026-07-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_identification_pipeline"
down_revision = "0001_phase_1_foundation"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add independent pipeline stages with conservative existing-row defaults."""
    with op.batch_alter_table("inventory_records") as batch:
        batch.add_column(
            sa.Column("metadata_state", sa.String(32), nullable=False, server_default="pending")
        )
        batch.add_column(
            sa.Column(
                "fingerprint_state", sa.String(32), nullable=False, server_default="not_started"
            )
        )
        batch.add_column(sa.Column("fingerprint", sa.Text(), nullable=True))
        batch.add_column(sa.Column("fingerprint_duration_seconds", sa.Float(), nullable=True))
        batch.add_column(sa.Column("fingerprinted_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column(
                "identification_state",
                sa.String(32),
                nullable=False,
                server_default="not_started",
            )
        )
        batch.add_column(sa.Column("confidence_score", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column("review_state", sa.String(32), nullable=False, server_default="not_ready")
        )
        batch.add_column(sa.Column("unresolved_reason", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("candidate_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("identified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Remove only the pipeline columns owned by this revision."""
    with op.batch_alter_table("inventory_records") as batch:
        for column in (
            "identified_at",
            "candidate_count",
            "unresolved_reason",
            "review_state",
            "confidence_score",
            "identification_state",
            "fingerprinted_at",
            "fingerprint_duration_seconds",
            "fingerprint",
            "fingerprint_state",
            "metadata_state",
        ):
            batch.drop_column(column)
