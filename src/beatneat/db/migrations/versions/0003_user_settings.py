"""Create durable non-secret user settings storage.

Revision ID: 0003_user_settings
Revises: 0002_identification_pipeline
Create Date: 2026-07-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_user_settings"
down_revision = "0002_identification_pipeline"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the versioned settings document table."""
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    """Drop only the settings table owned by this revision."""
    op.drop_table("app_settings")
