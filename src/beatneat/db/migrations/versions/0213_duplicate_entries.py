"""A saved decision can own several independent pairs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0213_duplicate_entries"
down_revision = "0212_playlist_additions"
branch_labels = None
depends_on = None


FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    op.add_column("duplicate_exclusions", sa.Column("entry_id", sa.String(64)))
    # The bits name the first and second copy respectively. Old pairs protect both.
    op.execute(
        "ALTER TABLE duplicate_exclusions ADD COLUMN kept_mask INTEGER NOT NULL DEFAULT 3 "
        "CONSTRAINT ck_duplicate_entry CHECK ("
        "(entry_id IS NULL AND kept_mask = 3) OR "
        "(entry_id IS NOT NULL AND typeof(entry_id) = 'text' AND length(entry_id) = 64 "
        "AND entry_id NOT GLOB '*[^0-9a-f]*' AND kept_mask IN (1, 2, 3)))"
    )
    op.create_index("ix_duplicate_entry", "duplicate_exclusions", ["entry_id"])


def refuse_downgrade(bind: Connection) -> None:
    if bind.execute(
        sa.text("SELECT 1 FROM duplicate_exclusions WHERE entry_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("Cannot split saved duplicate decisions. Forget those entries first.")


@atomic_step
def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_index("ix_duplicate_entry", table_name="duplicate_exclusions")
    op.drop_column("duplicate_exclusions", "kept_mask")
    op.drop_column("duplicate_exclusions", "entry_id")
