"""Add normalized fingerprint, provider lookup, and identification run storage.

Revision ID: 0006_normalized_identification
Revises: 0005_backfill_metadata_state
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_normalized_identification"
down_revision: str | None = "0005_backfill_metadata_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add durable, deduplicated identification work records."""
    op.create_table(
        "fingerprints",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("algorithm", sa.String(length=32), nullable=False),
        sa.Column("algorithm_version", sa.String(length=32), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("fingerprint_payload", sa.Text(), nullable=False),
        sa.Column("fingerprint_digest", sa.String(length=64), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "algorithm",
            "algorithm_version",
            "duration_ms",
            "fingerprint_digest",
            name="uq_fingerprints_content",
        ),
    )
    op.create_index("ix_fingerprints_digest", "fingerprints", ["fingerprint_digest"])

    op.create_table(
        "identification_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "inventory_record_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "fingerprint_id",
            sa.Integer(),
            sa.ForeignKey("fingerprints.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_size_bytes", sa.Integer(), nullable=False),
        sa.Column("source_modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("resolver_version", sa.String(length=32), nullable=False),
        sa.Column("scoring_policy_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("final_disposition", sa.String(length=32), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_identification_runs_inventory", "identification_runs", ["inventory_record_id", "id"]
    )
    op.create_index("ix_identification_runs_status", "identification_runs", ["status", "id"])

    op.create_table(
        "provider_lookup_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "fingerprint_id",
            sa.Integer(),
            sa.ForeignKey("fingerprints.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("lookup_kind", sa.String(length=64), nullable=False),
        sa.Column("lookup_key", sa.String(length=64), nullable=False),
        sa.Column("request_summary", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "cache_entry_id",
            sa.Integer(),
            sa.ForeignKey("provider_cache_entries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "provider", "lookup_kind", "lookup_key", name="uq_provider_lookup_work"
        ),
    )
    op.create_index(
        "ix_provider_lookup_jobs_queue",
        "provider_lookup_jobs",
        ["status", "next_attempt_at", "id"],
    )

    op.add_column(
        "inventory_records",
        sa.Column(
            "provider_lookup_state",
            sa.String(length=32),
            nullable=False,
            server_default="not_started",
        ),
    )
    op.add_column(
        "inventory_records", sa.Column("current_fingerprint_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "inventory_records",
        sa.Column("current_identification_run_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "inventory_records",
        sa.Column(
            "recording_confidence_band",
            sa.String(length=32),
            nullable=False,
            server_default="unmatched",
        ),
    )
    op.add_column(
        "inventory_records", sa.Column("release_confidence_score", sa.Float(), nullable=True)
    )
    op.add_column(
        "inventory_records",
        sa.Column(
            "release_confidence_band",
            sa.String(length=32),
            nullable=False,
            server_default="unmatched",
        ),
    )
    op.add_column(
        "inventory_records",
        sa.Column("pipeline_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_inventory_records_provider_lookup",
        "inventory_records",
        ["provider_lookup_state", "id"],
    )

    op.add_column(
        "identification_candidates",
        sa.Column("identification_run_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "identification_candidates",
        sa.Column("recording_confidence_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "identification_candidates",
        sa.Column("recording_confidence_band", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "identification_candidates",
        sa.Column("release_confidence_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "identification_candidates",
        sa.Column("release_confidence_band", sa.String(length=32), nullable=True),
    )
    op.create_index(
        "ix_identification_candidates_run_rank",
        "identification_candidates",
        ["identification_run_id", "rank"],
    )


def downgrade() -> None:
    """Remove only normalized identification structures owned by this revision."""
    op.drop_index("ix_identification_candidates_run_rank", table_name="identification_candidates")
    for column in (
        "release_confidence_band",
        "release_confidence_score",
        "recording_confidence_band",
        "recording_confidence_score",
        "identification_run_id",
    ):
        op.drop_column("identification_candidates", column)

    op.drop_index("ix_inventory_records_provider_lookup", table_name="inventory_records")
    for column in (
        "pipeline_updated_at",
        "release_confidence_band",
        "release_confidence_score",
        "recording_confidence_band",
        "current_identification_run_id",
        "current_fingerprint_id",
        "provider_lookup_state",
    ):
        op.drop_column("inventory_records", column)

    op.drop_index("ix_provider_lookup_jobs_queue", table_name="provider_lookup_jobs")
    op.drop_table("provider_lookup_jobs")
    op.drop_index("ix_identification_runs_status", table_name="identification_runs")
    op.drop_index("ix_identification_runs_inventory", table_name="identification_runs")
    op.drop_table("identification_runs")
    op.drop_index("ix_fingerprints_digest", table_name="fingerprints")
    op.drop_table("fingerprints")
