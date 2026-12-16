"""Record truncated-final-frame repairs (audio repair receipts).

Revision ID: 0054_audio_repair_receipts
Revises: 0053_writer_lease
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0054_audio_repair_receipts"
down_revision = "0053_writer_lease"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """One row per repair: exact before/after identity and the kept backup, if any (0.7.11).

    With full-file backups the backup path stays set and Undo restores the exact original; with
    database-history backups it is cleared once the repair committed (no Undo).
    """

    op.create_table(
        "audio_repair_receipts",
        sa.Column("operation_id", sa.Text(), primary_key=True),
        sa.Column("inventory_record_id", sa.Integer(), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("repair_kind", sa.Text(), nullable=False),
        sa.Column("removed_bytes", sa.Integer(), nullable=False),
        sa.Column("before_size", sa.Integer(), nullable=False),
        sa.Column("before_sha256", sa.Text(), nullable=False),
        sa.Column("after_size", sa.Integer(), nullable=False),
        sa.Column("after_sha256", sa.Text(), nullable=False),
        sa.Column("backup_path", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("undone_at", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "repair_kind IN ('truncated_final_frame')", name="ck_audio_repair_receipts_kind"
        ),
    )
    op.create_index("ix_audio_repair_receipts_path", "audio_repair_receipts", ["path"])


def downgrade() -> None:
    op.drop_index("ix_audio_repair_receipts_path", table_name="audio_repair_receipts")
    op.drop_table("audio_repair_receipts")
