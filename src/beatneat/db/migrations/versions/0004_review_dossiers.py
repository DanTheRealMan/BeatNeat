"""Add explainable identification candidates and evidence.

Revision ID: 0004_review_dossiers
Revises: 0003_user_settings
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_review_dossiers"
down_revision: str | None = "0003_user_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create candidate and evidence tables without touching current file tags."""
    op.create_table(
        "identification_candidates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("provider_recording_id", sa.String(length=128), nullable=True),
        sa.Column("provider_release_id", sa.String(length=128), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("artist", sa.Text(), nullable=False),
        sa.Column("album", sa.Text(), nullable=True),
        sa.Column("release_group_id", sa.String(length=128), nullable=True),
        sa.Column("release_date", sa.String(length=32), nullable=True),
        sa.Column("original_release_date", sa.String(length=32), nullable=True),
        sa.Column("edition", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("query_summary", sa.Text(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["inventory_record_id"], ["inventory_records.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_identification_candidates_inventory_rank",
        "identification_candidates",
        ["inventory_record_id", "rank"],
        unique=False,
    )
    op.create_index(
        "ix_identification_candidates_status",
        "identification_candidates",
        ["status"],
        unique=False,
    )
    op.create_table(
        "candidate_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.String(length=36), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("supports", sa.Boolean(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["identification_candidates.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_candidate_evidence_candidate",
        "candidate_evidence",
        ["candidate_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove review data without changing the inventory itself."""
    op.drop_index("ix_candidate_evidence_candidate", table_name="candidate_evidence")
    op.drop_table("candidate_evidence")
    op.drop_index("ix_identification_candidates_status", table_name="identification_candidates")
    op.drop_index(
        "ix_identification_candidates_inventory_rank",
        table_name="identification_candidates",
    )
    op.drop_table("identification_candidates")
