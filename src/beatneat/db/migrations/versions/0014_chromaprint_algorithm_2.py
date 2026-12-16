"""Invalidate current projections built from unsupported Chromaprint algorithms.

Revision ID: 0014_chromaprint_algorithm_2
Revises: 0013_history_anchor_guards
Create Date: 2026-07-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014_chromaprint_algorithm_2"
down_revision: str | None = "0013_history_anchor_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Require regeneration while retaining immutable fingerprint and run history."""
    op.execute(
        """
        update inventory_records
        set fingerprint_state = 'not_started',
            fingerprint = null,
            fingerprint_duration_seconds = null,
            fingerprinted_at = null,
            current_fingerprint_id = null,
            provider_lookup_state = 'not_started',
            current_identification_run_id = null,
            identification_state = 'not_started',
            confidence_score = null,
            recording_confidence_band = 'unmatched',
            release_confidence_score = null,
            release_confidence_band = 'unmatched',
            review_state = 'not_ready',
            unresolved_reason = null,
            candidate_count = 0,
            identified_at = null,
            pipeline_updated_at = CURRENT_TIMESTAMP
        where current_fingerprint_id in (
            select id
            from fingerprints
            where algorithm <> 'chromaprint'
               or algorithm_version <> '2'
        )
        """
    )


def downgrade() -> None:
    """Retain the safe reset; historical rows remain available for audit."""
