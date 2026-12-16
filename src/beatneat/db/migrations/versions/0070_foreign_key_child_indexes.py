"""Index the child columns of the two foreign keys that had no index (0.7.81).

Revision ID: 0070_foreign_key_child_indexes
Revises: 0069_research_retention_log

SQLite finds the child rows of a deleted parent row (an ``ON DELETE`` action, or the check that
none is left) with an ordinary query on the child table: ``... WHERE child_column = ?``. Without
an index whose leading column is that child column, every deleted parent row scans the whole
child table.

* ``provider_lookup_jobs.cache_entry_id`` references ``provider_cache_entries(id)`` ``ON DELETE
  SET NULL``. 0.7.78's prune (``maintenance.database.prune``) deletes the expired provider cache:
  on a large database (about 480,000 lookup jobs, 260,000 expired cache rows) each deleted cache
  row scanned every lookup job, about 10,000 rows in 1.5 hours with the server CPU-bound, so the
  cache phase would have taken about 39 hours. No job has a cache entry; the index finds that at
  once.
* ``provider_results.provider_lookup_job_id`` references ``provider_lookup_jobs(id)`` ``ON DELETE
  SET NULL``. No code deletes a lookup job today, but the guard ``protect_provider_lookup_history``
  (0009) allows deleting a job that no attempt or result names, and both that guard and the
  foreign-key action look the job up in ``provider_results``. 0.7.78's prune leaves many jobs
  without attempts or results; a later job retention would otherwise scan every provider result
  per job.

After this revision every foreign key of the schema has an index whose leading columns are its
child columns (``tests/integration/test_v0781_foreign_key_indexes.py`` checks that for the whole
schema). Derived data only: no row changes. The downgrade drops both indexes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0070_foreign_key_child_indexes"
down_revision = "0069_research_retention_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (index, child table, child columns), in creation order.
INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_provider_lookup_jobs_cache_entry", "provider_lookup_jobs", ("cache_entry_id",)),
    ("ix_provider_results_lookup_job", "provider_results", ("provider_lookup_job_id",)),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, list(columns))


def downgrade() -> None:
    for name, table, _columns in reversed(INDEXES):
        op.drop_index(name, table_name=table)
