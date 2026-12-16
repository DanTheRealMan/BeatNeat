"""Protect normalized leaf audit rows from direct hard deletion.

Revision ID: 0011_leaf_history_guards
Revises: 0010_legacy_fingerprint_integrity
Create Date: 2026-07-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0011_leaf_history_guards"
down_revision: str | None = "0010_legacy_fingerprint_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Reject direct deletion of immutable normalized provider and review facts."""
    op.execute(
        """
        create trigger protect_provider_lookup_attempt_history
        before delete on provider_lookup_attempts
        begin
            select raise(abort, 'normalized provider attempt history prevents deletion');
        end
        """
    )
    op.execute(
        """
        create trigger protect_provider_result_history
        before delete on provider_results
        begin
            select raise(abort, 'normalized provider result history prevents deletion');
        end
        """
    )
    op.execute(
        """
        create trigger protect_identification_candidate_history
        before delete on identification_candidates
        when old.identification_run_id is not null
        begin
            select raise(abort, 'normalized candidate history prevents deletion');
        end
        """
    )
    op.execute(
        """
        create trigger protect_candidate_evidence_history
        before delete on candidate_evidence
        when exists (
            select 1 from identification_candidates
            where id = old.candidate_id and identification_run_id is not null
        )
        begin
            select raise(abort, 'normalized candidate evidence history prevents deletion');
        end
        """
    )


def downgrade() -> None:
    """Remove leaf guards without deleting historical records."""
    op.execute("drop trigger if exists protect_candidate_evidence_history")
    op.execute("drop trigger if exists protect_identification_candidate_history")
    op.execute("drop trigger if exists protect_provider_result_history")
    op.execute("drop trigger if exists protect_provider_lookup_attempt_history")
