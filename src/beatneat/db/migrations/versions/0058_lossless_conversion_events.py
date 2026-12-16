"""Journal lossless WAV/SHN to FLAC conversions (0.7.42).

Revision ID: 0058_lossless_conversion_events
Revises: 0057_artwork_recovery_roll_forward
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0058_lossless_conversion_events"
down_revision = "0057_artwork_recovery_roll_forward"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The event types and legal transitions of one conversion operation. This literal snapshot must
# stay equal to ``db/lossless_conversion_repository.py`` (a test inserts every pair).
_EVENT_TYPES = (
    "'STARTED','BLOCKED','VERIFIED','PROMOTED','ORIGINAL_RECOVERY_INTENT',"
    "'ORIGINAL_RECOVERED','COMPLETED','FAILED','UNDO_STARTED','ORIGINAL_RESTORED',"
    "'FLAC_RECOVERED','UNDONE','UNDO_FAILED'"
)
_TRANSITIONS = (
    "'STARTED>VERIFIED','STARTED>FAILED','VERIFIED>PROMOTED','VERIFIED>FAILED',"
    "'PROMOTED>ORIGINAL_RECOVERY_INTENT','PROMOTED>COMPLETED',"
    "'ORIGINAL_RECOVERY_INTENT>ORIGINAL_RECOVERED','ORIGINAL_RECOVERY_INTENT>COMPLETED',"
    "'ORIGINAL_RECOVERED>COMPLETED','COMPLETED>UNDO_STARTED',"
    "'UNDO_STARTED>ORIGINAL_RESTORED','UNDO_STARTED>FLAC_RECOVERED','UNDO_STARTED>UNDO_FAILED',"
    "'ORIGINAL_RESTORED>FLAC_RECOVERED','ORIGINAL_RESTORED>UNDO_FAILED',"
    "'FLAC_RECOVERED>UNDONE','UNDO_FAILED>UNDO_STARTED'"
)


def upgrade() -> None:
    """Create the append-only conversion journal with its transition guard."""

    op.create_table(
        "lossless_conversion_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(source_path) BETWEEN 1 AND 32767 AND "
            "length(payload_document) BETWEEN 2 AND 65536 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_lossless_conversion_event_shape",
        ),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_lossless_conversion_event_operation_index"
        ),
    )
    op.create_index(
        "ix_lossless_conversion_event_operation",
        "lossless_conversion_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_lossless_conversion_event_type_sequence",
        "lossless_conversion_events",
        ["event_type", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER lossless_conversion_events_insert_guard
        BEFORE INSERT ON lossless_conversion_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM lossless_conversion_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'lossless conversion event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1
                AND NEW.event_type NOT IN ('STARTED','BLOCKED')
                THEN RAISE(ABORT, 'lossless conversion has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM lossless_conversion_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.source_path = NEW.source_path
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS}))
                THEN RAISE(ABORT, 'illegal lossless conversion transition') END;
        END
        """  # nosec B608 # only the fixed _TRANSITIONS module literal is interpolated
    )
    op.execute(
        """
        CREATE TRIGGER lossless_conversion_events_update_guard
        BEFORE UPDATE ON lossless_conversion_events
        BEGIN SELECT RAISE(ABORT, 'lossless conversion events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER lossless_conversion_events_delete_guard
        BEFORE DELETE ON lossless_conversion_events
        BEGIN SELECT RAISE(ABORT, 'lossless conversion events are append-only'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard conversion history; an empty journal is dropped."""

    existing = (
        op.get_bind()
        .execute(sa.text("SELECT operation_id FROM lossless_conversion_events LIMIT 1"))
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Lossless conversion history is present; downgrade would discard the journal that "
            "Undo and recovery of converted files rely on."
        )
    op.execute("DROP TRIGGER IF EXISTS lossless_conversion_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS lossless_conversion_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS lossless_conversion_events_insert_guard")
    op.drop_index(
        "ix_lossless_conversion_event_type_sequence", table_name="lossless_conversion_events"
    )
    op.drop_index("ix_lossless_conversion_event_operation", table_name="lossless_conversion_events")
    op.drop_table("lossless_conversion_events")
