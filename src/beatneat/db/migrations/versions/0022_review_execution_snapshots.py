"""Bind approved Review decisions to exact executable manifests.

Revision ID: 0022_review_execution_snapshots
Revises: 0021_artwork_event_guards
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0022_review_execution_snapshots"
down_revision = "0021_artwork_event_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create immutable snapshots and enforce them for every file Apply event."""

    bind = op.get_bind()
    conflicts = bind.execute(
        sa.text(
            """
            SELECT COUNT(*) FROM (
                SELECT json_extract(payload_document, '$.manifest_document') AS document
                FROM file_transaction_events
                WHERE transaction_kind = 'file_apply'
                GROUP BY json_extract(
                    json_extract(payload_document, '$.manifest_document'), '$.decision_id'
                )
                HAVING COUNT(DISTINCT json_extract(payload_document, '$.manifest_document')) > 1
            )
            """
        )
    ).scalar_one()
    if conflicts:
        raise RuntimeError(
            "Cannot bind multiple historical execution manifests to one Review decision."
        )

    op.create_table(
        "review_execution_snapshots",
        sa.Column("decision_id", sa.String(length=200), primary_key=True),
        sa.Column("manifest_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("manifest_document", sa.Text(), nullable=False),
        sa.Column("apply_authorized", sa.Boolean(), nullable=False),
        sa.Column("source_removal_authorized", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(manifest_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_review_execution_snapshot_shape",
        ),
    )
    op.create_index(
        "ix_review_execution_snapshot_candidate",
        "review_execution_snapshots",
        ["candidate_id", "source_path"],
    )
    _create_guards()
    op.execute(
        """
        INSERT INTO review_execution_snapshots (
            decision_id, manifest_id, candidate_id, source_path, manifest_document,
            apply_authorized, source_removal_authorized, created_at
        )
        SELECT
            json_extract(json_extract(e.payload_document, '$.manifest_document'), '$.decision_id'),
            json_extract(json_extract(e.payload_document, '$.manifest_document'), '$.manifest_id'),
            json_extract(e.payload_document, '$.review_candidate_id'),
            json_extract(json_extract(e.payload_document, '$.manifest_document'), '$.source.path'),
            json_extract(e.payload_document, '$.manifest_document'),
            1,
            json_extract(e.payload_document, '$.source_removal_authorized'),
            MIN(e.occurred_at)
        FROM file_transaction_events AS e
        WHERE e.transaction_kind = 'file_apply'
        GROUP BY json_extract(
            json_extract(e.payload_document, '$.manifest_document'), '$.decision_id'
        )
        """
    )


def downgrade() -> None:
    """Remove execution-snapshot enforcement and data."""

    _drop_guards()
    op.drop_index("ix_review_execution_snapshot_candidate", table_name="review_execution_snapshots")
    op.drop_table("review_execution_snapshots")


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
