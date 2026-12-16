"""Resumable tranche jobs (0.7.82 part A).

Revision ID: 0071_tranche_jobs
Revises: 0070_foreign_key_child_indexes

A tranche job (``library.tranche.execute``) runs a reviewed decisions document end to end:
freeze the sources, record the reviewer decisions of a pilot subset, write it with Full Auto,
verify it and stop at the gate when it fails, record and write the rest in internal batches,
check Plex, finish the deferred and cover-retry items, hash-compare every file the decisions did
not write, and keep one receipt. Until 0.7.82 external scripts chained these steps
with receipts on disk.

``tranche_jobs`` keeps one row per job: its normalized decisions document's digest, the settings
bound when it was created, its status (``ready``, ``running``, ``paused``, ``gate_failed``, then
``completed``, ``failed``), the next step, every step's state and summary, the receipt and the
error. ``tranche_job_items`` keeps one row per decided track: the path the document named, its
current path and inventory record, the decision kind, whether it is in the pilot, its state, the
Full Auto outcome, the pilot verification, the unwritten check and the per-item receipt. A step
that finished is never repeated; a batch whose items have their outcome is not written again.

Guards: a completed job and its items never change; only a completed or failed job may be
deleted (its items go with it). ``inventory_record_id`` is indexed (0.7.81: every foreign-key
child column has an index).

0.7.81 added ``0070_foreign_key_child_indexes`` first; part B of 0.7.82 adds no migration.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0071_tranche_jobs"
down_revision = "0070_foreign_key_child_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "'ready','running','paused','gate_failed','completed','failed'"
_DECISIONS = "'automatic','candidate','values','keep','hold'"
_ITEM_STATES = "'pending','recorded','written','not_written','failed','skipped'"


def _json_object(column: str, maximum: int, *, nullable: bool = False) -> str:
    check = (
        f"length({column}) BETWEEN 2 AND {maximum} AND json_valid({column}) AND "
        f"json_type({column}) = 'object'"
    )
    return f"({column} IS NULL OR ({check}))" if nullable else f"({check})"


def upgrade() -> None:
    """Create the job and job-item tables with their guards."""

    op.create_table(
        "tranche_jobs",
        sa.Column("tranche_id", sa.String(length=32), primary_key=True),
        sa.Column("name", sa.String(length=200)),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("document_sha256", sa.String(length=64), nullable=False),
        sa.Column("settings_document", sa.Text(), nullable=False),
        sa.Column("steps_document", sa.Text(), nullable=False),
        sa.Column("receipt_document", sa.Text()),
        sa.Column("error_document", sa.Text()),
        sa.Column("stop_reason", sa.String(length=64)),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=40), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.Column("finished_at", sa.String(length=40)),
        sa.CheckConstraint(
            "length(tranche_id) = 32 AND tranche_id NOT GLOB '*[^0-9a-f]*' AND "
            "(name IS NULL OR length(name) BETWEEN 1 AND 200) AND "
            f"status IN ({_STATUSES}) AND "
            "length(step) BETWEEN 1 AND 32 AND step NOT GLOB '*[^a-z_]*' AND "
            "length(document_sha256) = 64 AND document_sha256 NOT GLOB '*[^0-9a-f]*' AND "
            f"{_json_object('settings_document', 65_536)} AND "
            f"{_json_object('steps_document', 4_194_304)} AND "
            f"{_json_object('receipt_document', 33_554_432, nullable=True)} AND "
            f"{_json_object('error_document', 1_048_576, nullable=True)} AND "
            "(stop_reason IS NULL OR (length(stop_reason) BETWEEN 1 AND 64 AND "
            "stop_reason NOT GLOB '*[^a-z0-9_]*')) AND "
            "item_count >= 1 AND "
            "length(created_at) BETWEEN 19 AND 40 AND length(updated_at) BETWEEN 19 AND 40 AND "
            "((status IN ('completed','failed')) = (finished_at IS NOT NULL)) AND "
            "(status != 'failed' OR error_document IS NOT NULL) AND "
            "(status != 'completed' OR receipt_document IS NOT NULL)",
            name="ck_tranche_job_shape",
        ),
    )
    op.create_index("ix_tranche_job_status", "tranche_jobs", ["status", "created_at"])
    op.create_index("ix_tranche_job_document", "tranche_jobs", ["document_sha256"])
    op.create_table(
        "tranche_job_items",
        sa.Column(
            "tranche_id",
            sa.String(length=32),
            sa.ForeignKey("tranche_jobs.tranche_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("item_index", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("current_path", sa.Text(), nullable=False),
        sa.Column(
            "inventory_record_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="SET NULL"),
        ),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("pilot", sa.Integer(), nullable=False),
        sa.Column("batch", sa.Integer()),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=128)),
        sa.Column("verification", sa.String(length=16)),
        sa.Column("unwritten_check", sa.String(length=16)),
        sa.Column("frozen_sha256", sa.String(length=64)),
        sa.Column("decision_document", sa.Text(), nullable=False),
        sa.Column("detail_document", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("tranche_id", "item_index"),
        sa.CheckConstraint(
            "item_index >= 0 AND length(path) BETWEEN 1 AND 32767 AND "
            "length(current_path) BETWEEN 1 AND 32767 AND "
            f"decision IN ({_DECISIONS}) AND pilot IN (0, 1) AND "
            "(batch IS NULL OR batch >= 1) AND "
            f"state IN ({_ITEM_STATES}) AND "
            "(outcome IS NULL OR length(outcome) BETWEEN 1 AND 128) AND "
            "(verification IS NULL OR verification IN ('passed','failed')) AND "
            "(unwritten_check IS NULL OR unwritten_check IN ('unchanged','changed','missing')) "
            "AND (frozen_sha256 IS NULL OR (length(frozen_sha256) = 64 AND "
            "frozen_sha256 NOT GLOB '*[^0-9a-f]*')) AND "
            f"{_json_object('decision_document', 1_048_576)} AND "
            f"{_json_object('detail_document', 1_048_576)} AND "
            "length(updated_at) BETWEEN 19 AND 40",
            name="ck_tranche_job_item_shape",
        ),
    )
    op.create_index("ix_tranche_job_item_state", "tranche_job_items", ["tranche_id", "state"])
    op.create_index(
        "ix_tranche_job_item_inventory_record", "tranche_job_items", ["inventory_record_id"]
    )
    op.execute(
        """
        CREATE TRIGGER tranche_jobs_update_guard BEFORE UPDATE ON tranche_jobs
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN OLD.status = 'completed'
                THEN RAISE(ABORT, 'a completed tranche job never changes') END;
            SELECT CASE WHEN NEW.tranche_id != OLD.tranche_id
                OR NEW.document_sha256 != OLD.document_sha256
                OR NEW.created_at != OLD.created_at OR NEW.item_count != OLD.item_count
                THEN RAISE(ABORT, 'a tranche job keeps its identity') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER tranche_jobs_delete_guard BEFORE DELETE ON tranche_jobs
        FOR EACH ROW WHEN OLD.status NOT IN ('completed','failed')
        BEGIN SELECT RAISE(ABORT, 'only a completed or failed tranche job may be deleted'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER tranche_job_items_update_guard BEFORE UPDATE ON tranche_job_items
        FOR EACH ROW
        WHEN EXISTS (SELECT 1 FROM tranche_jobs job WHERE job.tranche_id = OLD.tranche_id
                     AND job.status = 'completed')
        BEGIN SELECT RAISE(ABORT, 'the items of a completed tranche job never change'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER tranche_job_items_delete_guard BEFORE DELETE ON tranche_job_items
        FOR EACH ROW
        WHEN EXISTS (SELECT 1 FROM tranche_jobs job WHERE job.tranche_id = OLD.tranche_id
                     AND job.status NOT IN ('completed','failed'))
        BEGIN SELECT RAISE(ABORT, 'the items of a tranche job in progress are kept'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard kept tranche jobs; empty tables are dropped."""

    existing = op.get_bind().execute(sa.text("SELECT tranche_id FROM tranche_jobs LIMIT 1")).first()
    if existing is not None:
        raise RuntimeError(
            "Tranche jobs are present; downgrade would discard their per-item results and "
            "receipts (keep the database at this revision)."
        )
    for name in (
        "tranche_job_items_delete_guard",
        "tranche_job_items_update_guard",
        "tranche_jobs_delete_guard",
        "tranche_jobs_update_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_tranche_job_item_inventory_record", table_name="tranche_job_items")
    op.drop_index("ix_tranche_job_item_state", table_name="tranche_job_items")
    op.drop_table("tranche_job_items")
    op.drop_index("ix_tranche_job_document", table_name="tranche_jobs")
    op.drop_index("ix_tranche_job_status", table_name="tranche_jobs")
    op.drop_table("tranche_jobs")
