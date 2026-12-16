"""Enforce artwork event payload, parent, and Undo invariants in SQLite.

Revision ID: 0021_artwork_event_guards
Revises: 0020_file_projection_and_event_guards
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0021_artwork_event_guards"
down_revision = "0020_file_projection_and_event_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = (
    "'INTENT_RECORDED','PREPARED','PROMOTION_INTENT','FILESYSTEM_COMMITTED',"
    "'PROJECTION_INTENT','PROJECTION_UPDATED','ROLLBACK_INTENT','CLEANUP_INTENT',"
    "'RECOVERY_CLEANUP_INTENT',"
    "'COMMITTED','ABORTED','ROLLED_BACK',"
    "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'"
)


def upgrade() -> None:
    """Rebuild artwork events with non-bypassable JSON and authority guards."""

    _drop_guards()
    _rebuild("artwork_transaction_events_0021", strict=True)
    _create_indexes()
    _create_guards(strict=True)


def downgrade() -> None:
    """Restore the 0018-compatible table and transition guards."""

    _drop_guards()
    _rebuild("artwork_transaction_events_0018", strict=False)
    _create_indexes()
    _create_guards(strict=False)


def _rebuild(name: str, *, strict: bool) -> None:
    checks = (
        "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
        "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
        "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
        "transaction_kind IN ('artwork_apply','artwork_undo') AND "
        f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
        "length(payload_document) BETWEEN 2 AND 65536"
    )
    if strict:
        checks += (
            " AND json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE((json_type(payload_document, '$.schema_version') = 'integer' AND "
            "json_extract(payload_document, '$.schema_version') = 2 AND "
            "json_type(payload_document, '$.source_path') = 'text' AND "
            "length(json_extract(payload_document, '$.source_path')) > 0 AND "
            "json_type(payload_document, '$.backup_path') = 'text' AND "
            "length(json_extract(payload_document, '$.backup_path')) > 0 AND "
            "json_type(payload_document, '$.staged_path') = 'text' AND "
            "length(json_extract(payload_document, '$.staged_path')) > 0 AND "
            + _identity_check("before")
            + " AND (json_type(payload_document, '$.after') = 'null' OR ("
            + _identity_check("after")
            + ")) AND json_type(payload_document, '$.artwork_provenance') = 'object' AND "
            "json_type(payload_document, '$.artwork_provenance.provider_key') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.provider_name') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.candidate_id') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.context_id') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.expected_url') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.final_url') = 'text' AND "
            "json_type(payload_document, '$.artwork_provenance.payload_sha256') = 'text' AND "
            "length(json_extract(payload_document, "
            "'$.artwork_provenance.payload_sha256')) = 64 AND "
            "json_extract(payload_document, '$.artwork_provenance.payload_sha256') "
            "NOT GLOB '*[^0-9a-f]*' AND "
            "json_type(payload_document, '$.review_decision_id') = 'text' AND "
            "length(json_extract(payload_document, '$.review_decision_id')) = 36 AND "
            "json_type(payload_document, '$.review_candidate_id') = 'text' AND "
            "length(json_extract(payload_document, '$.review_candidate_id')) BETWEEN 1 AND 200 AND "
            "json_extract(payload_document, '$.review_candidate_id') = "
            "json_extract(payload_document, '$.artwork_provenance.context_id') AND "
            "json_type(payload_document, '$.apply_authorized') = 'true'), 0)"
        )
    op.create_table(
        name,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(length=32), nullable=True),
        sa.Column("transaction_kind", sa.String(length=20), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name=f"uq_{name}_operation_index"),
        sa.CheckConstraint(checks, name=f"ck_{name}_identity_shape"),
    )
    column_names = (
        "sequence",
        "operation_id",
        "event_index",
        "parent_operation_id",
        "transaction_kind",
        "event_type",
        "payload_document",
        "occurred_at",
    )
    source = sa.table("artwork_transaction_events", *(sa.column(column) for column in column_names))
    target = sa.table(name, *(sa.column(column) for column in column_names))
    statement = sa.insert(target).from_select(
        column_names,
        sa.select(*(source.c[column] for column in column_names)).order_by(source.c.sequence),
    )
    op.get_bind().execute(statement)
    op.drop_index("ix_artwork_event_type_sequence", table_name="artwork_transaction_events")
    op.drop_index("ix_artwork_event_operation_sequence", table_name="artwork_transaction_events")
    op.drop_table("artwork_transaction_events")
    op.rename_table(name, "artwork_transaction_events")


def _identity_check(key: str) -> str:
    prefix = f"$.{key}"
    return (
        f"json_type(payload_document, '{prefix}') = 'object' AND "
        f"json_type(payload_document, '{prefix}.size_bytes') = 'integer' AND "
        f"json_extract(payload_document, '{prefix}.size_bytes') >= 0 AND "
        f"json_type(payload_document, '{prefix}.modified_time_ns') = 'integer' AND "
        f"json_type(payload_document, '{prefix}.sha256') = 'text' AND "
        f"length(json_extract(payload_document, '{prefix}.sha256')) = 64 AND "
        f"json_extract(payload_document, '{prefix}.sha256') NOT GLOB '*[^0-9a-f]*' AND "
        f"json_type(payload_document, '{prefix}.device_id') = 'integer' AND "
        f"json_type(payload_document, '{prefix}.file_id') = 'integer'"
    )


def _create_indexes() -> None:
    op.create_index(
        "ix_artwork_event_operation_sequence",
        "artwork_transaction_events",
        ["operation_id", "event_index"],
        unique=False,
    )
    op.create_index(
        "ix_artwork_event_type_sequence",
        "artwork_transaction_events",
        ["event_type", "sequence"],
        unique=False,
    )


def _create_guards(*, strict: bool) -> None:
    identity_guard = ""
    parent_guard = ""
    if strict:
        identity_guard = """
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM artwork_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND (
                    json_extract(previous.payload_document, '$.source_path')
                      IS NOT json_extract(NEW.payload_document, '$.source_path')
                    OR json_extract(previous.payload_document, '$.backup_path')
                      IS NOT json_extract(NEW.payload_document, '$.backup_path')
                    OR json_extract(previous.payload_document, '$.staged_path')
                      IS NOT json_extract(NEW.payload_document, '$.staged_path')
                    OR json(json_extract(previous.payload_document, '$.before'))
                      IS NOT json(json_extract(NEW.payload_document, '$.before'))
                    OR json(json_extract(previous.payload_document, '$.artwork_provenance'))
                      IS NOT json(json_extract(NEW.payload_document, '$.artwork_provenance'))
                    OR (json_type(previous.payload_document, '$.after') = 'object'
                        AND json(json_extract(previous.payload_document, '$.after'))
                          IS NOT json(json_extract(NEW.payload_document, '$.after')))
                  )
            ) THEN RAISE(ABORT, 'artwork transaction identity changed') END;
        """
        parent_guard = """
            SELECT CASE WHEN
                (NEW.transaction_kind = 'artwork_apply' AND NEW.parent_operation_id IS NOT NULL)
                OR (NEW.transaction_kind = 'artwork_undo' AND NEW.parent_operation_id IS NULL)
            THEN RAISE(ABORT, 'invalid artwork transaction parent shape') END;
            SELECT CASE WHEN NEW.transaction_kind = 'artwork_undo'
                AND NOT EXISTS(
                    SELECT 1 FROM artwork_transaction_events parent
                    WHERE parent.operation_id = NEW.parent_operation_id
                      AND parent.transaction_kind = 'artwork_apply'
                      AND parent.event_index = (
                        SELECT MAX(last_parent.event_index)
                        FROM artwork_transaction_events last_parent
                        WHERE last_parent.operation_id = NEW.parent_operation_id
                      )
                      AND parent.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                )
            THEN RAISE(ABORT, 'artwork undo parent is not committed') END;
            SELECT CASE WHEN NEW.transaction_kind = 'artwork_undo' AND NEW.event_index = 1
                AND EXISTS(
                    SELECT 1 FROM artwork_transaction_events claimed
                    WHERE claimed.transaction_kind = 'artwork_undo'
                      AND claimed.parent_operation_id = NEW.parent_operation_id
                      AND claimed.operation_id != NEW.operation_id
                      AND claimed.event_index = (
                        SELECT MAX(last_claim.event_index)
                        FROM artwork_transaction_events last_claim
                        WHERE last_claim.operation_id = claimed.operation_id
                      )
                      AND claimed.event_type NOT IN (
                        'ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED'
                      )
                )
            THEN RAISE(ABORT, 'artwork apply already has an active or completed undo') END;
            SELECT CASE WHEN NEW.transaction_kind = 'artwork_apply' AND NEW.event_index = 1
                AND NOT EXISTS(
                    SELECT 1 FROM review_decisions approved
                    WHERE approved.id = json_extract(
                        NEW.payload_document, '$.review_decision_id'
                    )
                      AND approved.candidate_id = json_extract(
                        NEW.payload_document, '$.review_candidate_id'
                      )
                      AND approved.path = json_extract(NEW.payload_document, '$.source_path')
                      AND approved.decision = 'approved'
                )
            THEN RAISE(ABORT, 'artwork apply lacks durable review approval') END;
            SELECT CASE WHEN NEW.transaction_kind = 'artwork_undo' AND NEW.event_index = 1
                AND NOT EXISTS(
                    SELECT 1 FROM artwork_transaction_events parent
                    WHERE parent.operation_id = NEW.parent_operation_id
                      AND parent.event_index = (
                        SELECT MAX(last_parent.event_index)
                        FROM artwork_transaction_events last_parent
                        WHERE last_parent.operation_id = NEW.parent_operation_id
                      )
                      AND mp3_cleaner_artwork_undo_parent_valid(
                        NEW.operation_id,
                        NEW.payload_document,
                        parent.payload_document
                      ) = 1
                )
            THEN RAISE(ABORT, 'artwork undo does not match durable parent evidence') END;
        """
    trigger_sql = sa.DDL(  # type: ignore[no-untyped-call]
        """
        CREATE TRIGGER artwork_transaction_event_insert_guard
        BEFORE INSERT ON artwork_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT json_valid(NEW.payload_document)
                THEN RAISE(ABORT, 'artwork transaction payload is not valid JSON') END;
            %(parent_guard)s
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM artwork_transaction_events
                 WHERE operation_id = NEW.operation_id), 1
            ) THEN RAISE(ABORT, 'invalid artwork transaction event index') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
                THEN RAISE(ABORT, 'artwork transaction must begin with intent') END;
            %(identity_guard)s
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM artwork_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.transaction_kind = NEW.transaction_kind
                  AND previous.parent_operation_id IS NEW.parent_operation_id
                  AND (
                    (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN (
                        'PREPARED','CLEANUP_INTENT','RECOVERY_CLEANUP_INTENT',
                        'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PREPARED' AND NEW.event_type IN (
                        'PROMOTION_INTENT','CLEANUP_INTENT','RECOVERY_CLEANUP_INTENT',
                        'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event_type IN (
                        'FILESYSTEM_COMMITTED','ROLLBACK_INTENT','CLEANUP_INTENT',
                        'RECOVERY_CLEANUP_INTENT','RECOVERED_COMMITTED',
                        'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'FILESYSTEM_COMMITTED' AND NEW.event_type IN (
                        'PROJECTION_INTENT','ROLLBACK_INTENT'))
                    OR (previous.event_type = 'PROJECTION_INTENT' AND NEW.event_type IN (
                        'PROJECTION_UPDATED','ROLLBACK_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROJECTION_UPDATED' AND NEW.event_type = 'COMMITTED')
                    OR (previous.event_type = 'ROLLBACK_INTENT' AND NEW.event_type IN (
                        'ROLLED_BACK','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'CLEANUP_INTENT' AND NEW.event_type IN (
                        'ABORTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'RECOVERY_CLEANUP_INTENT' AND NEW.event_type IN (
                        'FILESYSTEM_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                  )
            ) THEN RAISE(ABORT, 'invalid artwork transaction event transition') END;
        END
        """,
        context={"parent_guard": parent_guard, "identity_guard": identity_guard},
    )
    op.get_bind().execute(trigger_sql)
    op.execute(
        """
        CREATE TRIGGER artwork_transaction_event_update_guard
        BEFORE UPDATE ON artwork_transaction_events FOR EACH ROW
        BEGIN SELECT RAISE(ABORT, 'artwork transaction events are immutable'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_transaction_event_delete_guard
        BEFORE DELETE ON artwork_transaction_events FOR EACH ROW
        BEGIN SELECT RAISE(ABORT, 'artwork transaction events are immutable'); END
        """
    )


def _drop_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_update_guard")
    op.execute("DROP TRIGGER IF EXISTS artwork_transaction_event_insert_guard")
