"""Retain counted tempo and key scopes and read-only measurement checkpoints."""

import sqlalchemy as sa
from alembic import op

revision = "0113_tempo_key_batches"
down_revision = "0112_cover_companion_copies"
branch_labels = None
depends_on = None
# These are empty tables on upgrade, with no copy or rebuild of existing rows.
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "tempo_key_batches",
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("operation_runs.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope_count", sa.Integer(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("scope_count >= 0 AND candidate_count BETWEEN 0 AND scope_count"),
    )
    op.create_table(
        "tempo_key_batch_tracks",
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("tempo_key_batches.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("ordinal", sa.Integer(), primary_key=True),
        sa.Column("inventory_id", sa.Integer(), nullable=False),
        sa.Column("normalized_path", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(32)),
        sa.Column("measurement_document", sa.Text()),
        sa.Column(
            "has_suggestion",
            sa.Boolean(create_constraint=True),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.CheckConstraint("ordinal > 0 AND size_bytes >= 0"),
        sa.CheckConstraint(
            "(outcome IS NULL AND measurement_document IS NULL AND has_suggestion = 0) OR "
            "(outcome IS NOT NULL AND measurement_document IS NOT NULL)"
        ),
        sa.CheckConstraint("has_suggestion = 0 OR outcome IS 'measured'"),
    )


def downgrade() -> None:
    op.drop_table("tempo_key_batch_tracks")
    op.drop_table("tempo_key_batches")
