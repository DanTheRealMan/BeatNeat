"""Separate artwork consent from metadata proposal approval.

Revision ID: 0027_artwork_only_authority
Revises: 0026_bulk_file_transactions
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0027_artwork_only_authority"
down_revision = "0026_bulk_file_transactions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create artwork-only approvals and rebind exact artwork snapshots to them."""

    op.create_table(
        "artwork_authorizations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(id) = 36 AND id = trim(id) AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767",
            name="ck_artwork_authorization_shape",
        ),
    )
    op.create_index(
        "ix_artwork_authorization_candidate",
        "artwork_authorizations",
        ["candidate_id", "source_path"],
    )
    op.execute(
        """
        INSERT INTO artwork_authorizations (id, candidate_id, source_path, authorized_at)
        SELECT s.decision_id, s.candidate_id, s.source_path, s.created_at
        FROM artwork_execution_snapshots AS s
        """
    )
    _drop_snapshot_guards()
    _rebuild_snapshot_table(foreign_table="artwork_authorizations")
    _create_guards(authority_table="artwork_authorizations", path_column="source_path")
    _create_authorization_guards()
    _replace_transaction_guards(artwork_only_authority=True)


def downgrade() -> None:
    """Restore Review-bound snapshots when no standalone artwork approvals exist."""

    connection = op.get_bind()
    standalone = connection.scalar(
        sa.text(
            "SELECT COUNT(*) FROM artwork_authorizations AS a "
            "LEFT JOIN review_decisions AS d ON d.id = a.id WHERE d.id IS NULL"
        )
    )
    if standalone:
        raise RuntimeError("Cannot downgrade while standalone artwork authorizations are retained.")
    _drop_authorization_guards()
    _drop_snapshot_guards()
    _replace_transaction_guards(artwork_only_authority=False)
    _rebuild_snapshot_table(foreign_table="review_decisions")
    _create_guards(authority_table="review_decisions", path_column="path")
    op.drop_index("ix_artwork_authorization_candidate", table_name="artwork_authorizations")
    op.drop_table("artwork_authorizations")


def _rebuild_snapshot_table(*, foreign_table: str) -> None:
    op.create_table(
        "artwork_execution_snapshots_new",
        sa.Column("decision_id", sa.String(length=200), primary_key=True),
        sa.Column("candidate_id", sa.String(length=200), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("snapshot_document", sa.Text(), nullable=False),
        sa.Column("apply_authorized", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["decision_id"], [f"{foreign_table}.id"]),
        sa.CheckConstraint(
            "length(decision_id) BETWEEN 1 AND 200 AND decision_id = trim(decision_id) AND "
            "length(candidate_id) BETWEEN 1 AND 200 AND candidate_id = trim(candidate_id) AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(snapshot_document) BETWEEN 2 AND 65536 AND apply_authorized = 1",
            name="ck_artwork_execution_snapshot_shape",
        ),
    )
    op.execute(
        """
        INSERT INTO artwork_execution_snapshots_new
            (decision_id, candidate_id, source_path, snapshot_document,
             apply_authorized, created_at)
        SELECT decision_id, candidate_id, source_path, snapshot_document,
               apply_authorized, created_at
        FROM artwork_execution_snapshots
        """
    )
    op.drop_index(
        "ix_artwork_execution_snapshot_candidate", table_name="artwork_execution_snapshots"
    )
    op.drop_table("artwork_execution_snapshots")
    op.rename_table("artwork_execution_snapshots_new", "artwork_execution_snapshots")
    op.create_index(
        "ix_artwork_execution_snapshot_candidate",
        "artwork_execution_snapshots",
        ["candidate_id", "source_path"],
    )


def _create_authorization_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER artwork_authorization_update_guard
        BEFORE UPDATE ON artwork_authorizations
        BEGIN
            SELECT RAISE(ABORT, 'artwork authorizations are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_authorization_delete_guard
        BEFORE DELETE ON artwork_authorizations
        BEGIN
            SELECT RAISE(ABORT, 'artwork authorizations are immutable');
        END
        """
    )


def _drop_authorization_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS artwork_authorization_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_authorization_update_guard")


def _create_guards(*, authority_table: str, path_column: str) -> None:
    approved_clause = "AND d.decision = 'approved'" if authority_table == "review_decisions" else ""
    trigger_sql = sa.DDL(  # type: ignore[no-untyped-call]
        """
        CREATE TRIGGER artwork_execution_snapshot_insert_guard
        BEFORE INSERT ON artwork_execution_snapshots
        BEGIN
            SELECT CASE WHEN mp3_cleaner_artwork_snapshot_valid(
                NEW.snapshot_document
            ) != 1 THEN RAISE(ABORT, 'invalid artwork execution snapshot') END;
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM %(authority_table)s AS d
                WHERE d.id = NEW.decision_id
                  %(approved_clause)s
                  AND d.candidate_id = NEW.candidate_id
                  AND d.%(path_column)s = NEW.source_path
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
            ) THEN RAISE(ABORT, 'artwork snapshot lacks exact artwork authority') END;
        END
        """,
        context={
            "authority_table": authority_table,
            "approved_clause": approved_clause,
            "path_column": path_column,
        },
    )
    op.get_bind().execute(trigger_sql)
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


def _drop_snapshot_guards() -> None:
    for name in (
        "artwork_event_execution_snapshot_guard",
        "artwork_execution_snapshot_delete_guard",
        "artwork_execution_snapshot_update_guard",
        "artwork_execution_snapshot_insert_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")


def _replace_transaction_guards(*, artwork_only_authority: bool) -> None:
    guards = importlib.import_module("mp3_cleaner.db.migrations.versions.0021_artwork_event_guards")
    guards._drop_guards()
    guards._create_guards(strict=True)
    if not artwork_only_authority:
        return
    connection = op.get_bind()
    trigger_sql = connection.scalar(
        sa.text(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'trigger' AND name = 'artwork_transaction_event_insert_guard'"
        )
    )
    if not isinstance(trigger_sql, str):
        raise RuntimeError("Artwork transaction guard SQL is unavailable during migration.")
    expected_fragments = (
        "FROM review_decisions approved",
        "approved.path = json_extract(NEW.payload_document, '$.source_path')",
        "AND approved.decision = 'approved'",
        "artwork apply lacks durable review approval",
    )
    if not all(fragment in trigger_sql for fragment in expected_fragments):
        raise RuntimeError("Artwork transaction guard SQL did not match the prior revision.")
    artwork_guard_sql = (
        trigger_sql.replace(
            "FROM review_decisions approved", "FROM artwork_authorizations approved"
        )
        .replace(
            "approved.path = json_extract(NEW.payload_document, '$.source_path')",
            "approved.source_path = json_extract(NEW.payload_document, '$.source_path')",
        )
        .replace("AND approved.decision = 'approved'", "")
        .replace(
            "artwork apply lacks durable review approval",
            "artwork apply lacks durable artwork authorization",
        )
    )
    op.execute("DROP TRIGGER artwork_transaction_event_insert_guard")
    op.execute(sa.text(artwork_guard_sql))
