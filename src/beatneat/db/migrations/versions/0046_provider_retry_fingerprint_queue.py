"""Index provider retry work by current fingerprint.

Revision ID: 0046_provider_retry_fingerprint_queue
Revises: 0045_backup_clear_workflow_history
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0046_provider_retry_fingerprint_queue"
down_revision = "0045_backup_clear_workflow_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Accelerate current-Inventory retry counts and queue projection."""

    op.create_index(
        "ix_provider_lookup_jobs_fingerprint_queue",
        "provider_lookup_jobs",
        ["fingerprint_id", "status", "next_attempt_at", "id"],
    )


def downgrade() -> None:
    """Remove the retry projection index without changing durable work."""

    op.drop_index(
        "ix_provider_lookup_jobs_fingerprint_queue",
        table_name="provider_lookup_jobs",
    )
