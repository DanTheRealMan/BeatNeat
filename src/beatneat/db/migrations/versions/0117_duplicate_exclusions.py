"""Keep the exact pairs the reviewer chose to keep apart.

Revision ID: 0117_duplicate_exclusions
Revises: 0116_tag_editor_authority
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0117_duplicate_exclusions"
down_revision = "0116_tag_editor_authority"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "duplicate_exclusions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("first_key", sa.Text(), nullable=False),
        sa.Column("second_key", sa.Text(), nullable=False),
        sa.Column("first_path", sa.Text(), nullable=False),
        sa.Column("second_path", sa.Text(), nullable=False),
        sa.Column("first_size", sa.BigInteger(), nullable=False),
        sa.Column("second_size", sa.BigInteger(), nullable=False),
        sa.Column("first_sha256", sa.String(64), nullable=False),
        sa.Column("second_sha256", sa.String(64), nullable=False),
        sa.Column("first_record_id", sa.Integer()),
        sa.Column("second_record_id", sa.Integer()),
        sa.Column("remembered_at", sa.String(40), nullable=False),
        sa.CheckConstraint(
            "first_key < second_key AND length(first_key) > 0 "
            "AND length(first_path) > 0 AND length(second_path) > 0 "
            "AND first_size >= 0 AND second_size >= 0 "
            "AND (first_record_id IS NULL OR first_record_id > 0) "
            "AND (second_record_id IS NULL OR second_record_id > 0) "
            "AND (first_record_id IS NULL OR second_record_id IS NULL "
            "OR first_record_id <> second_record_id) "
            "AND length(id) = 64 AND id NOT GLOB '*[^0-9a-f]*' "
            "AND length(first_sha256) = 64 AND first_sha256 NOT GLOB '*[^0-9a-f]*' "
            "AND length(second_sha256) = 64 AND second_sha256 NOT GLOB '*[^0-9a-f]*'",
            name="ck_duplicate_exclusions_shape",
        ),
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM duplicate_exclusions LIMIT 1")).first():
        raise RuntimeError("Downgrading would discard saved duplicate exclusions.")
    op.drop_table("duplicate_exclusions")
