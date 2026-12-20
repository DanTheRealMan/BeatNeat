"""Add immutable, non-executable mutation planning journal.

Revision ID: 0016_mutation_journal
Revises: 0015_normalized_provider_caches
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0016_mutation_journal"
down_revision = "0015_normalized_provider_caches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist immutable plans while execution remains unavailable."""
    op.create_table(
        "mutation_journal",
        sa.Column("manifest_id", sa.String(length=64), primary_key=True),
        sa.Column("decision_id", sa.String(length=200), nullable=False),
        sa.Column("manifest_document", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(status = 'planned' AND cancelled_at IS NULL AND cancellation_reason IS NULL) OR "
            "(status = 'cancelled' AND cancelled_at IS NOT NULL "
            "AND cancellation_reason = trim(cancellation_reason) "
            "AND instr(cancellation_reason, char(0)) = 0 "
            "AND length(cancellation_reason) BETWEEN 1 AND 1000)",
            name="ck_mutation_journal_status_shape",
        ),
        sa.CheckConstraint(
            "length(manifest_id) = 64 AND manifest_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "instr(decision_id, char(0)) = 0 AND "
            "length(manifest_document) BETWEEN 1 AND 65536",
            name="ck_mutation_journal_identity_document",
        ),
        sa.CheckConstraint(
            "typeof(created_at) = 'text' AND length(created_at) = 26 AND "
            "created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(created_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "typeof(updated_at) = 'text' AND length(updated_at) = 26 AND "
            "updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(updated_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND "
            "updated_at >= created_at AND "
            "(cancelled_at IS NULL OR (typeof(cancelled_at) = 'text' AND "
            "length(cancelled_at) = 26 AND cancelled_at GLOB "
            "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] "
            "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
            "[0-9][0-9][0-9][0-9][0-9][0-9]' AND "
            "CAST(substr(cancelled_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 "
            "AND cancelled_at = updated_at)) AND "
            "((status = 'planned' AND updated_at = created_at) OR status = 'cancelled')",
            name="ck_mutation_journal_timestamps",
        ),
    )
    op.create_index(
        "ix_mutation_journal_status_created",
        "mutation_journal",
        ["status", "created_at"],
        unique=False,
    )
    op.execute(
        """
        CREATE TRIGGER mutation_journal_insert_guard
        BEFORE INSERT ON mutation_journal
        FOR EACH ROW
        WHEN mp3_cleaner_manifest_matches_row(
            NEW.manifest_document, NEW.manifest_id, NEW.decision_id
        ) != 1
        BEGIN
            SELECT RAISE(ABORT, 'invalid mutation manifest document');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER mutation_journal_update_guard
        BEFORE UPDATE ON mutation_journal
        FOR EACH ROW
        WHEN NOT (
            OLD.status = 'planned' AND NEW.status = 'cancelled'
            AND NEW.manifest_id = OLD.manifest_id
            AND NEW.decision_id = OLD.decision_id
            AND NEW.manifest_document = OLD.manifest_document
            AND NEW.created_at = OLD.created_at
            AND NEW.cancelled_at = NEW.updated_at
        )
        BEGIN
            SELECT RAISE(ABORT, 'invalid mutation journal transition');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER mutation_journal_delete_guard
        BEFORE DELETE ON mutation_journal
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'mutation journal history is immutable');
        END
        """
    )


def downgrade() -> None:
    """Remove the planning journal and its guards."""
    op.execute("DROP TRIGGER IF EXISTS mutation_journal_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS mutation_journal_update_guard")
    op.execute("DROP TRIGGER IF EXISTS mutation_journal_insert_guard")
    op.drop_index("ix_mutation_journal_status_created", table_name="mutation_journal")
    op.drop_table("mutation_journal")
