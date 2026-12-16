"""Cache lossy-origin measurements and verdicts separately from duplicate profiles."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0104_lossy_origin"
down_revision = "0103_intake_inbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "lossy_origin_results",
        sa.Column("normalized_path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("analysis_version", sa.String(32), nullable=False),
        sa.Column("sensitivity", sa.String(16), nullable=False),
        sa.Column("verdict", sa.String(24), nullable=False),
        sa.Column("confidence", sa.String(12), nullable=False),
        sa.Column("cutoff_hz", sa.Float()),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("profile_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 32767 AND size_bytes >= 0 AND "
            "length(analysis_version) BETWEEN 1 AND 32 AND "
            "sensitivity IN ('off','conservative','balanced','aggressive') AND "
            "verdict IN ('genuine_lossless','probably_lossy_origin','upsampled',"
            "'padded_bit_depth','uncertain') AND confidence IN ('high','moderate','low') AND "
            "(cutoff_hz IS NULL OR cutoff_hz >= 0) AND length(evidence) BETWEEN 1 AND 500 AND "
            "length(profile_document) BETWEEN 2 AND 32768 AND "
            "json_valid(profile_document) AND json_type(profile_document) = 'object'",
            name="ck_lossy_origin_results_shape",
        ),
    )


def downgrade() -> None:
    op.drop_table("lossy_origin_results")
