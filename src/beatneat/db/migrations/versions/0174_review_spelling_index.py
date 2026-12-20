"""Index normalized Review spellings without changing the underlying inventory."""

from collections.abc import Sequence

from alembic import op

from mp3_cleaner.db.review_spelling_index import (
    SPELLING_INDEXES,
    rebuild_mismatched_spelling_indexes,
)

revision = "0174_review_spelling_index"
down_revision = "0173_review_choice_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    for index in SPELLING_INDEXES:
        op.execute(index.create_sql)
    rebuild_mismatched_spelling_indexes(op.get_bind())


def downgrade() -> None:
    for index in reversed(SPELLING_INDEXES):
        op.drop_index(index.name, table_name="inventory_records")
