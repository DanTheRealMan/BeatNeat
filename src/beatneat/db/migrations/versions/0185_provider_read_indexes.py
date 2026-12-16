"""Count provider jobs and cached answers without reading request or cache keys."""

from __future__ import annotations

from alembic import op

revision = "0185_provider_read_indexes"
down_revision = "0184_reviewed_sidecar_settlement"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_JOBS = "ix_provider_lookup_jobs_outcome"
_CACHE = "ix_provider_cache_entries_provider"


def upgrade() -> None:
    # SQLite can commit DDL before Alembic records the revision. Allow either
    # step to resume after interruption, in the same order in both directions.
    op.create_index(_JOBS, "provider_lookup_jobs", ["provider", "status"], if_not_exists=True)
    op.create_index(_CACHE, "provider_cache_entries", ["provider"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index(_CACHE, table_name="provider_cache_entries", if_exists=True)
    op.drop_index(_JOBS, table_name="provider_lookup_jobs", if_exists=True)
