"""Require a message and a source path in every recoverable-removal event (0.7.43).

Revision ID: 0059_duplicate_recovery_event_shape
Revises: 0058_lossless_conversion_events

``ck_duplicate_recovery_event_shape`` compared ``json_type(payload_document, '$.message')`` and
``'$.source_path'`` with ``'text'``. For a payload without the key ``json_type`` is NULL, the whole
CHECK is NULL and SQLite accepts the row, so an event without a message or a source path passed.
The rebuilt table wraps both in ``COALESCE(..., '')`` as ``0058_lossless_conversion_events`` does.
0.7.43 journals folder-art quarantines in this table. Existing rows are copied unchanged (the
repository always wrote both keys); the append-only guards are recreated as they were.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0059_duplicate_recovery_event_shape"
down_revision = "0058_lossless_conversion_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = "'duplicate_remove','duplicate_restore','library_delete'"
_STRICT_TEXT = (
    "COALESCE(json_type(payload_document, '$.source_path'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.source_path')) BETWEEN 1 AND 32767 AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_PREVIOUS_TEXT = (
    "json_type(payload_document, '$.source_path') = 'text' AND "
    "length(json_extract(payload_document, '$.source_path')) BETWEEN 1 AND 32767 AND "
    "json_type(payload_document, '$.message') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)


def upgrade() -> None:
    # History is never rewritten: a row the stricter shape would refuse stops the upgrade with a
    # clear message instead of a constraint error halfway through the copy (the repository has
    # always written both keys, so no such row is expected).
    invalid = (
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT count(*) FROM duplicate_recovery_events WHERE NOT ({_STRICT_TEXT})"  # nosec B608
            )
        )
        .scalar_one()
    )
    if invalid:
        raise RuntimeError(
            f"{invalid} recoverable-removal history event(s) have no message or source path; "
            "the stricter journal shape cannot be applied without rewriting History."
        )
    _rebuild(_STRICT_TEXT, suffix="v58")


def downgrade() -> None:
    _rebuild(_PREVIOUS_TEXT, suffix="v59")


def _rebuild(text_checks: str, *, suffix: str) -> None:
    _drop_guards()
    previous = f"duplicate_recovery_events_{suffix}"
    op.rename_table("duplicate_recovery_events", previous)
    op.create_table(
        "duplicate_recovery_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("transaction_kind", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_duplicate_recovery_event_operation_index"
        ),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"transaction_kind IN ({_KINDS}) AND "
            "event_type IN ('STARTED','COMPLETED','FAILED','CANCELLED','BLOCKED') AND "
            "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 65536 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            f"{text_checks}",
            name="ck_duplicate_recovery_event_shape",
        ),
    )
    copy_statement = f"""
        INSERT INTO duplicate_recovery_events (
            sequence, operation_id, event_index, transaction_kind, event_type,
            payload_document, occurred_at
        )
        SELECT sequence, operation_id, event_index, transaction_kind, event_type,
               payload_document, occurred_at
        FROM {previous}
        ORDER BY sequence
        """  # nosec B608 -- previous is generated solely from a closed migration suffix.
    op.execute(copy_statement)
    op.drop_table(previous)
    _create_guards()


def _drop_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS duplicate_recovery_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS duplicate_recovery_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS duplicate_recovery_events_insert_guard")
    op.drop_index(
        "ix_duplicate_recovery_event_type_sequence",
        table_name="duplicate_recovery_events",
    )
    op.drop_index(
        "ix_duplicate_recovery_event_operation_sequence",
        table_name="duplicate_recovery_events",
    )


def _create_guards() -> None:
    op.create_index(
        "ix_duplicate_recovery_event_operation_sequence",
        "duplicate_recovery_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_duplicate_recovery_event_type_sequence",
        "duplicate_recovery_events",
        ["event_type", "sequence"],
    )
    op.execute(
        """
        CREATE TRIGGER duplicate_recovery_events_insert_guard
        BEFORE INSERT ON duplicate_recovery_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM duplicate_recovery_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'duplicate recovery event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1
                AND NEW.event_type NOT IN ('STARTED','CANCELLED','BLOCKED')
                THEN RAISE(ABORT, 'duplicate recovery operation has invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM duplicate_recovery_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.event_type = 'STARTED'
                  AND NEW.event_type IN ('COMPLETED','FAILED')
                  AND previous.transaction_kind = NEW.transaction_kind
                  AND json_extract(previous.payload_document, '$.source_path') =
                      json_extract(NEW.payload_document, '$.source_path'))
                THEN RAISE(ABORT, 'illegal duplicate recovery transition') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER duplicate_recovery_events_update_guard
        BEFORE UPDATE ON duplicate_recovery_events
        BEGIN SELECT RAISE(ABORT, 'duplicate recovery events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER duplicate_recovery_events_delete_guard
        BEFORE DELETE ON duplicate_recovery_events
        BEGIN SELECT RAISE(ABORT, 'duplicate recovery events are append-only'); END
        """
    )
