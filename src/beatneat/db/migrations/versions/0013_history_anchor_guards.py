"""Protect normalized fingerprint and identification-run history anchors.

Revision ID: 0013_history_anchor_guards
Revises: 0012_no_id3_metadata_backfill
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0013_history_anchor_guards"
down_revision: str | None = "0012_no_id3_metadata_backfill"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Block hard deletion of normalized fingerprint and run history anchors."""
    op.execute("drop trigger if exists protect_fingerprint_history")
    op.execute("drop trigger if exists protect_identification_run_history")
    op.execute(
        """
        create trigger protect_fingerprint_history
        before delete on fingerprints
        begin
            select raise(abort, 'normalized fingerprint history prevents deletion');
        end
        """
    )
    op.execute(
        """
        create trigger protect_identification_run_history
        before delete on identification_runs
        begin
            select raise(abort, 'normalized identification run history prevents deletion');
        end
        """
    )


def downgrade() -> None:
    """Restore the conditional run guard used by revision 0012."""
    op.execute("drop trigger if exists protect_fingerprint_history")
    op.execute("drop trigger if exists protect_identification_run_history")
    op.execute(
        """
        create trigger protect_identification_run_history
        before delete on identification_runs
        when exists (
            select 1 from provider_lookup_attempts where identification_run_id = old.id
        ) or exists (
            select 1 from provider_results where identification_run_id = old.id
        ) or exists (
            select 1 from identification_candidates where identification_run_id = old.id
        )
        begin
            select raise(abort, 'normalized provider history prevents run deletion');
        end
        """
    )
