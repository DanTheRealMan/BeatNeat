"""Allow retryable immutable execution snapshots for one Review decision.

Revision ID: 0035_retryable_review_execution_snapshots
Revises: 0034_filename_rename_transactions
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0035_retryable_review_execution_snapshots"
down_revision = "0034_filename_rename_transactions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Key snapshots by manifest so a failed preflight can be retried safely."""

    _drop_guards()
    op.create_table(
        "review_execution_snapshots_new",
        sa.Column("manifest_id", sa.String(length=64), primary_key=True),
        sa.Column("decision_id", sa.String(length=200), nullable=False),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("manifest_document", sa.Text(), nullable=False),
        sa.Column("apply_authorized", sa.Boolean(), nullable=False),
        sa.Column("source_removal_authorized", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["decision_id"], ["review_decisions.id"]),
        sa.CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(manifest_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_review_execution_snapshot_shape",
        ),
    )
    op.execute(
        """
        INSERT INTO review_execution_snapshots_new (
            manifest_id, decision_id, candidate_id, source_path, manifest_document,
            apply_authorized, source_removal_authorized, created_at
        )
        SELECT manifest_id, decision_id, candidate_id, source_path, manifest_document,
               apply_authorized, source_removal_authorized, created_at
        FROM review_execution_snapshots
        """
    )
    op.drop_table("review_execution_snapshots")
    op.rename_table("review_execution_snapshots_new", "review_execution_snapshots")
    _create_indexes()
    _create_guards()


def downgrade() -> None:
    """Restore one snapshot per decision, retaining its newest snapshot."""

    _drop_guards()
    op.create_table(
        "review_execution_snapshots_old",
        sa.Column("decision_id", sa.String(length=200), primary_key=True),
        sa.Column("manifest_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("manifest_document", sa.Text(), nullable=False),
        sa.Column("apply_authorized", sa.Boolean(), nullable=False),
        sa.Column("source_removal_authorized", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["decision_id"], ["review_decisions.id"]),
        sa.CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(manifest_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_review_execution_snapshot_shape",
        ),
    )
    op.execute(
        """
        INSERT INTO review_execution_snapshots_old (
            decision_id, manifest_id, candidate_id, source_path, manifest_document,
            apply_authorized, source_removal_authorized, created_at
        )
        SELECT decision_id, manifest_id, candidate_id, source_path, manifest_document,
               apply_authorized, source_removal_authorized, created_at
        FROM review_execution_snapshots AS current
        WHERE rowid = (
            SELECT candidate.rowid
            FROM review_execution_snapshots AS candidate
            WHERE candidate.decision_id = current.decision_id
            ORDER BY candidate.created_at DESC, candidate.rowid DESC
            LIMIT 1
        )
        """
    )
    op.drop_table("review_execution_snapshots")
    op.rename_table("review_execution_snapshots_old", "review_execution_snapshots")
    op.create_index(
        "ix_review_execution_snapshot_candidate",
        "review_execution_snapshots",
        ["candidate_id", "source_path"],
    )
    _create_guards()


def _create_indexes() -> None:
    op.create_index(
        "ix_review_execution_snapshot_candidate",
        "review_execution_snapshots",
        ["candidate_id", "source_path"],
    )
    op.create_index(
        "ix_review_execution_snapshot_decision",
        "review_execution_snapshots",
        ["decision_id"],
    )


def _create_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_review_execution_snapshot_insert
        BEFORE INSERT ON review_execution_snapshots
        BEGIN
            SELECT CASE WHEN mp3_cleaner_manifest_matches_row(
                NEW.manifest_document, NEW.manifest_id, NEW.decision_id
            ) != 1 THEN RAISE(ABORT, 'invalid review execution manifest') END;
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM review_decisions AS d
                WHERE d.id = NEW.decision_id
                  AND d.decision = 'approved'
                  AND d.candidate_id = NEW.candidate_id
                  AND d.path = NEW.source_path
            ) THEN RAISE(ABORT, 'review execution snapshot lacks approved decision') END;
            SELECT CASE WHEN NEW.source_removal_authorized != json_extract(
                NEW.manifest_document, '$.requires_source_removal'
            ) THEN RAISE(ABORT, 'review execution authorization mismatch') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_review_execution_snapshot_update
        BEFORE UPDATE ON review_execution_snapshots
        BEGIN
            SELECT RAISE(ABORT, 'review execution snapshots are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_review_execution_snapshot_delete
        BEFORE DELETE ON review_execution_snapshots
        BEGIN
            SELECT RAISE(ABORT, 'review execution snapshots are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_file_event_execution_snapshot_insert
        BEFORE INSERT ON file_transaction_events
        WHEN NEW.transaction_kind = 'file_apply'
         AND json_valid(NEW.payload_document)
         AND mp3_cleaner_file_payload_valid(
             NEW.payload_document, NEW.transaction_kind
         ) = 1
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM review_execution_snapshots AS s
                WHERE s.decision_id = json_extract(
                    json_extract(NEW.payload_document, '$.manifest_document'), '$.decision_id'
                )
                  AND s.manifest_id = json_extract(
                    json_extract(NEW.payload_document, '$.manifest_document'), '$.manifest_id'
                  )
                  AND s.candidate_id = json_extract(
                    NEW.payload_document, '$.review_candidate_id'
                  )
                  AND s.source_path = json_extract(
                    json_extract(NEW.payload_document, '$.manifest_document'), '$.source.path'
                  )
                  AND s.manifest_document = json_extract(
                    NEW.payload_document, '$.manifest_document'
                  )
                  AND s.apply_authorized = json_extract(
                    NEW.payload_document, '$.apply_authorized'
                  )
                  AND s.source_removal_authorized = json_extract(
                    NEW.payload_document, '$.source_removal_authorized'
                  )
            ) THEN RAISE(ABORT, 'file Apply lacks exact Review execution snapshot') END;
        END
        """
    )


def _drop_guards() -> None:
    for name in (
        "trg_file_event_execution_snapshot_insert",
        "trg_review_execution_snapshot_delete",
        "trg_review_execution_snapshot_update",
        "trg_review_execution_snapshot_insert",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
