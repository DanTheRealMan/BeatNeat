"""Bind artwork Apply to immutable exact Review snapshots.

Revision ID: 0024_artwork_execution_snapshots
Revises: 0023_single_use_review_authority
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0024_artwork_execution_snapshots"
down_revision = "0023_single_use_review_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create immutable artwork snapshots and require them before Apply intent."""

    op.create_table(
        "artwork_execution_snapshots",
        sa.Column("decision_id", sa.String(length=200), primary_key=True),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("snapshot_document", sa.Text(), nullable=False),
        sa.Column("apply_authorized", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["decision_id"], ["review_decisions.id"]),
        sa.CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(snapshot_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_artwork_execution_snapshot_shape",
        ),
    )
    op.create_index(
        "ix_artwork_execution_snapshot_candidate",
        "artwork_execution_snapshots",
        ["candidate_id", "source_path"],
    )
    _create_guards()


def downgrade() -> None:
    """Remove exact artwork snapshot enforcement and its immutable records."""

    _drop_guards()
    op.drop_index(
        "ix_artwork_execution_snapshot_candidate", table_name="artwork_execution_snapshots"
    )
    op.drop_table("artwork_execution_snapshots")


def _create_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER artwork_execution_snapshot_insert_guard
        BEFORE INSERT ON artwork_execution_snapshots
        BEGIN
            SELECT CASE WHEN mp3_cleaner_artwork_snapshot_valid(
                NEW.snapshot_document
            ) != 1 THEN RAISE(ABORT, 'invalid artwork execution snapshot') END;
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM review_decisions AS d
                WHERE d.id = NEW.decision_id
                  AND d.decision = 'approved'
                  AND d.candidate_id = NEW.candidate_id
                  AND d.path = NEW.source_path
                  AND NEW.decision_id = json_extract(
                      NEW.snapshot_document, '$.review_decision_id'
                  )
                  AND NEW.candidate_id = json_extract(
                      NEW.snapshot_document, '$.review_candidate_id'
                  )
                  AND NEW.source_path = json_extract(
                      NEW.snapshot_document, '$.source_path'
                  )
                  AND NEW.apply_authorized = json_extract(
                      NEW.snapshot_document, '$.apply_authorized'
                  )
            ) THEN RAISE(ABORT, 'artwork snapshot lacks exact approved Review authority') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_execution_snapshot_update_guard
        BEFORE UPDATE ON artwork_execution_snapshots
        BEGIN
            SELECT RAISE(ABORT, 'artwork execution snapshots are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_execution_snapshot_delete_guard
        BEFORE DELETE ON artwork_execution_snapshots
        BEGIN
            SELECT RAISE(ABORT, 'artwork execution snapshots are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_event_execution_snapshot_guard
        BEFORE INSERT ON artwork_transaction_events
        WHEN NEW.transaction_kind = 'artwork_apply'
         AND NEW.event_index = 1
         AND json_valid(NEW.payload_document)
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM artwork_execution_snapshots AS s
                WHERE s.decision_id = json_extract(
                    NEW.payload_document, '$.review_decision_id'
                )
                  AND mp3_cleaner_artwork_snapshot_matches_event(
                      s.snapshot_document, NEW.payload_document
                  ) = 1
            ) THEN RAISE(ABORT, 'artwork Apply lacks exact execution snapshot') END;
        END
        """
    )


def _drop_guards() -> None:
    for name in (
        "artwork_event_execution_snapshot_guard",
        "artwork_execution_snapshot_delete_guard",
        "artwork_execution_snapshot_update_guard",
        "artwork_execution_snapshot_insert_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
