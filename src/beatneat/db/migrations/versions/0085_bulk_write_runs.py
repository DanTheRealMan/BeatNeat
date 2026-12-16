"""The chunks of a bulk tool's run: one action, one Undo across chunks (0.8.23).

Revision ID: 0085_bulk_write_runs
Revises: 0084_change_generations

Every long job has Pause, Stop and Continue. The seven bulk tools
(duplicates remove, artist-name unify, release-id repair, credits repair, joint-credit ids,
agent-mismatch ids, various consolidate) wrote up to 256 files as one metadata transaction, so
they could only be stopped before they started. Run with stop hooks (an operation run, a desktop
job with Stop), they now write in chunks of 64 files, each chunk its own bulk transaction with
its own receipt, and a Stop ends a run between two chunks.

**``bulk_write_runs``** ties a run's chunks together, so the tool's Undo and Activity's row treat
the run as one action: one row per written chunk, recorded right after the chunk commits
(``run_id``, its ``position``, the chunk's bulk or single-file transaction id
``chunk_operation_id``, the tool's ``provider`` and the chunk's ``file_count``). A direct,
synchronous call writes no row and behaves exactly as before. The rows hold no names beyond ids
and are kept like the journals.

Additive: nothing else changes. The downgrade drops the table; an older server undoes one chunk
at a time (each chunk's own bulk receipt), as it would any bulk write. Plain SQL only (SQLite
3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0085_bulk_write_runs"
down_revision = "0084_change_generations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE bulk_write_runs (
            run_id TEXT NOT NULL CHECK (length(run_id) = 32),
            position INTEGER NOT NULL CHECK (position >= 0),
            chunk_operation_id TEXT NOT NULL UNIQUE CHECK (length(chunk_operation_id) = 32),
            provider TEXT NOT NULL CHECK (length(provider) BETWEEN 1 AND 64),
            file_count INTEGER NOT NULL CHECK (file_count >= 1),
            created_at TEXT NOT NULL,
            PRIMARY KEY (run_id, position)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS bulk_write_runs")
