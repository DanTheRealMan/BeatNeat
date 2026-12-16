"""Protect normalized identification history from hard deletion.

Revision ID: 0009_history_delete_guards
Revises: 0008_provider_lookup_attempts
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0009_history_delete_guards"
down_revision: str | None = "0008_provider_lookup_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Abort hard deletes that would cascade or detach normalized audit rows."""
    op.execute(
        """
        create trigger protect_inventory_identification_history
        before delete on inventory_records
        when exists (
            select 1 from identification_runs where inventory_record_id = old.id
        ) or exists (
            select 1 from identification_candidates where inventory_record_id = old.id
        )
        begin
            select raise(abort, 'normalized identification history prevents inventory deletion');
        end
        """
    )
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
    op.execute(
        """
        create trigger protect_provider_lookup_history
        before delete on provider_lookup_jobs
        when exists (
            select 1 from provider_lookup_attempts where provider_lookup_job_id = old.id
        ) or exists (
            select 1 from provider_results where provider_lookup_job_id = old.id
        )
        begin
            select raise(abort, 'normalized provider history prevents job deletion');
        end
        """
    )


def downgrade() -> None:
    """Remove hard-delete guards without deleting any historical records."""
    op.execute("drop trigger if exists protect_provider_lookup_history")
    op.execute("drop trigger if exists protect_identification_run_history")
    op.execute("drop trigger if exists protect_inventory_identification_history")
