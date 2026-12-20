"""An index of the research evidence that reopens an approved copy (0.8.37, part SC).

Revision ID: 0097_evidence_reopen_index
Revises: 0096_journal_lookup_columns

``library.approved_contradictions.audit`` reads the approved copies research flagged for
reopening (ruling bi): the evidence rows of one kind, ``va_library_copy_reopen``, of the
proposed and approved candidates. ``candidate_evidence`` had no index on its kind, so the read
walked every proposed candidate's evidence (part RC, 0.8.36: 57 s of the audit's 132 s on
production's copy, 1.2 million evidence rows). The partial index holds only the rows of that one
kind (a handful), so the read is one walk of a tiny index joined to its candidates by key.

The read names the index (``INDEXED BY``): whatever the statistics say, it is never a walk of the
evidence, and a schema without the index refuses the read instead of running it slowly. No row
changes and no foreign key changes (the check after a migration is skipped). The downgrade drops
the index.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0097"
NAME = "evidence_reopen_index"
revision = f"{NUMBER}_{NAME}"
down_revision = "0096_journal_lookup_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# db/engine.py: no row is added, removed or changed.
FOREIGN_KEY_CHECK_AFTER = False

INDEX = "ix_candidate_evidence_reopen"
KIND = "va_library_copy_reopen"
INDEX_SQL = f"CREATE INDEX {INDEX} ON candidate_evidence (candidate_id) WHERE kind = '{KIND}'"


def upgrade() -> None:
    op.execute(INDEX_SQL)


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
