"""Index recoverable-removal events by source path and folder-art batch (0.7.43).

Revision ID: 0060_duplicate_recovery_lookup_indexes
Revises: 0059_duplicate_recovery_event_shape

Undo of a duplicate removal and the managed-duplicate recovery check used to search only the 1,000
newest events, so a library-wide folder-art quarantine (about 3,000 events) would have hidden the
older Library Delete receipts from them. They now look an operation up by its id (the existing
``ix_duplicate_recovery_event_operation_sequence``) or a completed removal by its source path; a
folder-art Undo finds its batch by id. Additive expression indexes only; no row changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0060_duplicate_recovery_lookup_indexes"
down_revision = "0059_duplicate_recovery_event_shape"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_duplicate_recovery_event_kind_source ON duplicate_recovery_events "
        "(transaction_kind, event_type, json_extract(payload_document, '$.source_path'))"
    )
    op.execute(
        "CREATE INDEX ix_duplicate_recovery_event_batch ON duplicate_recovery_events "
        "(json_extract(payload_document, '$.details.batch_operation_id'))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_duplicate_recovery_event_batch")
    op.execute("DROP INDEX IF EXISTS ix_duplicate_recovery_event_kind_source")
