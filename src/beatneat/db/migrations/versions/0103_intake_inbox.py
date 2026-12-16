"""Remember intake paths and the file snapshots assessed for Review."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0103_intake_inbox"
down_revision = "0102_ai_provider_choices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "intake_entries",
        sa.Column("normalized_path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("verdict", sa.String(length=16)),
        sa.Column("library_path", sa.Text()),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 32767 AND size_bytes >= 0 AND "
            "(verdict IS NULL AND library_path IS NULL OR "
            "verdict IN ('new', 'uncertain') AND library_path IS NULL OR "
            "verdict IS NOT NULL AND verdict IN ('duplicate', 'better_copy') AND "
            "library_path IS NOT NULL AND length(library_path) BETWEEN 1 AND 32767)",
            name="ck_intake_entries_shape",
        ),
    )


def downgrade() -> None:
    op.drop_table("intake_entries")
