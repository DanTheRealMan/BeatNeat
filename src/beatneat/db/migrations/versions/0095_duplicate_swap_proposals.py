"""The reviewed list of the duplicates re-audit's swap proposals (0.8.36 part DQ).

Revision ID: 0095_duplicate_swap_proposals
Revises: 0094_plain_sql_checks

The music-loss audit of 2026-11-21 found 1,764 past duplicate removals that kept a clearly worse
copy and 17 that removed another recording. The owner approved re-auditing the past removals with
the corrected ranking and proof, with every swap sent to review and never written without
approval. ``library.duplicates.reaudit.propose`` records each actionable re-audit item here;
``.decide`` approves or rejects it; ``.execute`` carries out only approved proposals whose plan
(``authority_digest``: the item's restores, removals, kept copies and repairs with their file
identities) is unchanged.

One row per proposal (``proposal_key``: the re-audit item's key). ``state``: ``proposed``,
``approved``, ``rejected``, ``applied``, ``failed`` (the execute did not complete it) or
``stale`` (a later propose no longer finds it actionable, or its plan changed before a
decision). ``document``: the item as the reviewed list shows it (the copies kept and recycled
with their quality, the planned repairs, the proof checks, the reason), JSON. A mutable state
table, not a journal: the restores and removals themselves are journaled by the duplicates
transactions. Plain SQL types only (SQLite 3.37.2, the portability floor). The downgrade refuses
while a proposal is approved or applied (a reviewer's decisions are not discarded).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0095_duplicate_swap_proposals"
down_revision = "0094_plain_sql_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A new empty table: no row and no foreign key changes (the start skips the check after it).
FOREIGN_KEY_CHECK_AFTER = False

STATES = ("proposed", "approved", "rejected", "applied", "failed", "stale")
VERDICTS = ("swap", "restore_keep_both", "album_swap", "different_recording")


def upgrade() -> None:
    states = ", ".join(f"'{state}'" for state in STATES)
    verdicts = ", ".join(f"'{verdict}'" for verdict in VERDICTS)
    op.create_table(
        "duplicate_swap_proposals",
        sa.Column("proposal_key", sa.String(128), primary_key=True),
        sa.Column("verdict", sa.String(32), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("authority_digest", sa.String(64), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("proposed_at", sa.String(40), nullable=False),
        sa.Column("decided_at", sa.String(40), nullable=True),
        sa.Column("applied_at", sa.String(40), nullable=True),
        sa.Column("apply_run_id", sa.String(32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            f"state IN ({states}) AND verdict IN ({verdicts}) "
            "AND length(proposal_key) BETWEEN 1 AND 128 "
            "AND length(authority_digest) = 64 "
            "AND length(document) BETWEEN 2 AND 1048576 AND json_valid(document) "
            "AND (note IS NULL OR length(note) <= 2000)",
            name="ck_duplicate_swap_proposals_shape",
        ),
    )
    op.create_index(
        "ix_duplicate_swap_proposals_state", "duplicate_swap_proposals", ["state", "verdict"]
    )


def downgrade() -> None:
    connection = op.get_bind()
    decided = connection.execute(
        sa.text(
            "SELECT count(*) FROM duplicate_swap_proposals WHERE state IN ('approved', 'applied')"
        )
    ).scalar_one()
    if decided:
        raise RuntimeError(
            f"{decided} duplicate swap proposal(s) are approved or applied; downgrading would "
            "discard that history."
        )
    op.drop_index("ix_duplicate_swap_proposals_state", table_name="duplicate_swap_proposals")
    op.drop_table("duplicate_swap_proposals")
