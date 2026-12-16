"""Add immutable Review decision history snapshots.

Revision ID: 0017_review_decision_history
Revises: 0016_mutation_journal
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0017_review_decision_history"
down_revision = "0016_mutation_journal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist immutable decision snapshots without enabling media mutation."""

    op.create_table(
        "review_decisions",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(length=36), nullable=False, unique=True),
        sa.Column("batch_id", sa.String(length=36), nullable=False),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.String(length=200), nullable=False, unique=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("provider_recording_id", sa.String(length=200), nullable=True),
        sa.Column("provider_release_id", sa.String(length=200), nullable=True),
        sa.Column("proposed_title", sa.Text(), nullable=False),
        sa.Column("proposed_artist", sa.Text(), nullable=False),
        sa.Column("proposed_album", sa.Text(), nullable=True),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(decision = 'approved' AND reason IS NULL) OR "
            "(decision = 'kept_unresolved' AND "
            "length(trim(reason)) BETWEEN 1 AND 500)",
            name="ck_review_decisions_shape",
        ),
        sa.CheckConstraint(
            "length(id) = 36 AND "
            "substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' AND "
            "substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-' AND "
            "length(replace(id, '-', '')) = 32 AND id = lower(id) AND "
            "lower(replace(id, '-', '')) NOT GLOB '*[^0-9a-f]*' AND "
            "length(batch_id) = 36 AND "
            "substr(batch_id, 9, 1) = '-' AND substr(batch_id, 14, 1) = '-' AND "
            "substr(batch_id, 19, 1) = '-' AND substr(batch_id, 24, 1) = '-' AND "
            "length(replace(batch_id, '-', '')) = 32 AND batch_id = lower(batch_id) AND "
            "lower(replace(batch_id, '-', '')) NOT GLOB '*[^0-9a-f]*' AND "
            "typeof(decided_at) = 'text' AND ((length(decided_at) = 19 AND "
            "decided_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]') OR "
            "(length(decided_at) = 26 AND decided_at GLOB "
            "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]')) AND "
            "CAST(substr(decided_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "CAST(substr(decided_at, 6, 2) AS INTEGER) BETWEEN 1 AND 12 AND "
            "CAST(substr(decided_at, 9, 2) AS INTEGER) BETWEEN 1 AND "
            "CASE CAST(substr(decided_at, 6, 2) AS INTEGER) "
            "WHEN 2 THEN CASE WHEN "
            "(CAST(substr(decided_at, 1, 4) AS INTEGER) % 4 = 0 AND "
            "(CAST(substr(decided_at, 1, 4) AS INTEGER) % 100 != 0 OR "
            "CAST(substr(decided_at, 1, 4) AS INTEGER) % 400 = 0)) "
            "THEN 29 ELSE 28 END WHEN 4 THEN 30 WHEN 6 THEN 30 "
            "WHEN 9 THEN 30 WHEN 11 THEN 30 ELSE 31 END AND "
            "CAST(substr(decided_at, 12, 2) AS INTEGER) BETWEEN 0 AND 23 AND "
            "CAST(substr(decided_at, 15, 2) AS INTEGER) BETWEEN 0 AND 59 AND "
            "CAST(substr(decided_at, 18, 2) AS INTEGER) BETWEEN 0 AND 59",
            name="ck_review_decisions_identity_time",
        ),
        sa.CheckConstraint(
            "inventory_record_id > 0 AND "
            "length(trim(batch_id)) BETWEEN 1 AND 36 AND "
            "length(trim(candidate_id)) BETWEEN 1 AND 200 AND "
            "length(trim(path)) BETWEEN 1 AND 32767 AND "
            "length(trim(provider)) BETWEEN 1 AND 64 AND "
            "(provider_recording_id IS NULL OR "
            "length(trim(provider_recording_id)) BETWEEN 1 AND 200) AND "
            "(provider_release_id IS NULL OR "
            "length(trim(provider_release_id)) BETWEEN 1 AND 200) AND "
            "length(trim(proposed_title)) BETWEEN 1 AND 4096 AND "
            "length(trim(proposed_artist)) BETWEEN 1 AND 4096 AND "
            "(proposed_album IS NULL OR length(trim(proposed_album)) BETWEEN 1 AND 4096) AND "
            "confidence_score BETWEEN 0.0 AND 1.0",
            name="ck_review_decisions_valid_snapshot",
        ),
    )
    op.create_index(
        "ix_review_decisions_decided_at",
        "review_decisions",
        ["decided_at"],
        unique=False,
    )
    op.create_index(
        "ix_review_decisions_batch_id",
        "review_decisions",
        ["batch_id"],
        unique=False,
    )
    op.execute(
        """
        CREATE TRIGGER review_decisions_update_guard
        BEFORE UPDATE ON review_decisions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'review decision history is immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_decisions_delete_guard
        BEFORE DELETE ON review_decisions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'review decision history is immutable');
        END
        """
    )


def downgrade() -> None:
    """Remove Review history and its guards."""

    op.execute("DROP TRIGGER IF EXISTS review_decisions_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS review_decisions_update_guard")
    op.drop_index("ix_review_decisions_batch_id", table_name="review_decisions")
    op.drop_index("ix_review_decisions_decided_at", table_name="review_decisions")
    op.drop_table("review_decisions")
