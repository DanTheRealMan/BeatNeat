"""Index committed media writes by the exact bytes they started from (written twins).

Revision ID: 0056_written_twin_lookup_indexes
Revises: 0055_transaction_event_time_indexes
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0056_written_twin_lookup_indexes"
down_revision = "0055_transaction_event_time_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (name, table, CREATE INDEX statement). The expressions and partial-index conditions are the
# exact ones ``db/written_twin_repository.py`` queries with (literal kinds, so SQLite can prove the
# partial condition); an edit to one side must change the other.
_INDEXES: tuple[tuple[str, str, str], ...] = (
    (
        "ix_file_event_committed_apply_source",
        "file_transaction_events",
        "CREATE INDEX ix_file_event_committed_apply_source ON file_transaction_events ("
        "json_extract(payload_document, '$.before.size_bytes'), "
        "json_extract(payload_document, '$.before.sha256_hex')) "
        "WHERE transaction_kind = 'file_apply' AND event_type = 'COMMITTED'",
    ),
    (
        "ix_file_event_undo_parent",
        "file_transaction_events",
        "CREATE INDEX ix_file_event_undo_parent ON file_transaction_events "
        "(parent_operation_id, sequence) WHERE transaction_kind = 'file_undo'",
    ),
    (
        "ix_artwork_event_committed_apply_source",
        "artwork_transaction_events",
        "CREATE INDEX ix_artwork_event_committed_apply_source ON artwork_transaction_events ("
        "json_extract(payload_document, '$.before.size_bytes'), "
        "json_extract(payload_document, '$.before.sha256')) "
        "WHERE transaction_kind = 'artwork_apply' AND event_type = 'COMMITTED'",
    ),
    (
        "ix_artwork_event_undo_parent",
        "artwork_transaction_events",
        "CREATE INDEX ix_artwork_event_undo_parent ON artwork_transaction_events "
        "(parent_operation_id, sequence) WHERE transaction_kind = 'artwork_undo'",
    ),
    (
        "ix_audio_repair_receipts_before",
        "audio_repair_receipts",
        "CREATE INDEX ix_audio_repair_receipts_before ON audio_repair_receipts "
        "(before_size, before_sha256)",
    ),
)


def upgrade() -> None:
    """A byte-identical copy follows the reviewed values written to its twin (0.7.36).

    Research asks, for a file's size and then its whole-file SHA-256, which committed metadata
    write, artwork write or truncated-frame repair of another file started from exactly those
    bytes, and whether that write was undone. Without these indexes each question read every
    transaction event, payload included (141,000 file and 420,000 artwork events in production).
    The indexes are derived data only: no event, payload or receipt changes.
    """

    for _name, _table, statement in _INDEXES:
        op.execute(statement)


def downgrade() -> None:
    for name, table, _statement in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
