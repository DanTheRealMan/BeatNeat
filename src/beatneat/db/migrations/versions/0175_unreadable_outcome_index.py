"""Index the failed measurement outcomes used by Unreadable files.

Revision ID: 0175_unreadable_outcome_index
Revises: 0174_review_spelling_index

Most retained batch results measured successfully and never enter this list. Keep only
the three read-failure outcomes in the index. Downgrade drops only the index.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

NUMBER = "0175"
NAME = "unreadable_outcome_index"
revision = f"{NUMBER}_{NAME}"
down_revision = "0174_review_spelling_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "tempo_key_batch_tracks"
INDEX = "ix_tempo_key_batch_unreadable_outcome"


def upgrade() -> None:
    op.create_index(
        INDEX,
        TABLE,
        ["outcome", "inventory_id", "run_id"],
        sqlite_where=sa.text("outcome IN ('decode_failed', 'read_failed', 'tag_read_failed')"),
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
