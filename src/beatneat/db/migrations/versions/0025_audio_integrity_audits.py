"""Persist current read-only audio-integrity audit evidence.

Revision ID: 0025_audio_integrity_audits
Revises: 0024_artwork_execution_snapshots
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0025_audio_integrity_audits"
down_revision = "0024_artwork_execution_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add source-bound current audit evidence to inventory rows."""

    with op.batch_alter_table("inventory_records") as batch:
        batch.add_column(
            sa.Column(
                "audio_integrity_state",
                sa.String(length=32),
                nullable=False,
                server_default="not_checked",
            )
        )
        batch.add_column(sa.Column("audio_integrity_summary", sa.Text(), nullable=True))
        batch.add_column(sa.Column("audio_integrity_findings", sa.Text(), nullable=True))
        batch.add_column(sa.Column("audio_integrity_version", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("audio_integrity_checked_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_inventory_records_audio_integrity_state",
        "inventory_records",
        ["audio_integrity_state"],
    )


def downgrade() -> None:
    """Remove current audio-integrity evidence."""

    op.drop_index("ix_inventory_records_audio_integrity_state", table_name="inventory_records")
    with op.batch_alter_table("inventory_records") as batch:
        batch.drop_column("audio_integrity_checked_at")
        batch.drop_column("audio_integrity_version")
        batch.drop_column("audio_integrity_findings")
        batch.drop_column("audio_integrity_summary")
        batch.drop_column("audio_integrity_state")
