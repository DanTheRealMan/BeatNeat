"""Index artwork and file transaction events by time for History and recovery.

Revision ID: 0055_transaction_event_time_indexes
Revises: 0054_audio_repair_receipts
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0055_transaction_event_time_indexes"
down_revision = "0054_audio_repair_receipts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """History lists the newest events first (0.7.15).

    Without an index SQLite read every event, payload included, to sort by time: 4.5 s for the
    newest 500 artwork events on a 365,000-event production history, once per History refresh
    and once per blocked artwork projection at startup.
    """

    op.create_index(
        "ix_artwork_event_occurred_sequence",
        "artwork_transaction_events",
        ["occurred_at", "sequence"],
    )
    op.create_index(
        "ix_file_event_occurred_sequence",
        "file_transaction_events",
        ["occurred_at", "sequence"],
    )


def downgrade() -> None:
    op.drop_index("ix_file_event_occurred_sequence", table_name="file_transaction_events")
    op.drop_index("ix_artwork_event_occurred_sequence", table_name="artwork_transaction_events")
