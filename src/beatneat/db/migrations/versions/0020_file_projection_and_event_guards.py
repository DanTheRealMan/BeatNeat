"""Add file projection lifecycle and database-enforced event invariants.

Revision ID: 0020_file_projection_and_event_guards
Revises: 0019_file_transaction_events
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0020_file_projection_and_event_guards"
down_revision = "0019_file_transaction_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = (
    "'INTENT_RECORDED','PREPARED','PROMOTION_INTENT','TARGET_PROMOTED',"
    "'SOURCE_REMOVAL_INTENT','FILESYSTEM_COMMITTED','PROJECTION_INTENT',"
    "'PROJECTION_UPDATED','RECOVERY_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
    "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'"
)


def upgrade() -> None:
    """Expand the lifecycle while preserving deployed 0019 events."""

    _drop_guards()
    _create_table("file_transaction_events_v2", event_types=_EVENT_TYPES)
    op.execute(
        """
        INSERT INTO file_transaction_events_v2 (
            sequence, operation_id, event_index, parent_operation_id,
            transaction_kind, event_type, payload_document, occurred_at
        )
        SELECT sequence, operation_id, event_index, parent_operation_id,
               transaction_kind, event_type, payload_document, occurred_at
        FROM file_transaction_events
        ORDER BY sequence
        """
    )
    op.drop_table("file_transaction_events")
    op.execute("ALTER TABLE file_transaction_events_v2 RENAME TO file_transaction_events")
    _create_indexes()
    _create_guards()


def downgrade() -> None:
    """Restore the 0019 schema when no 0020-only events exist."""

    projection_events = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT COUNT(*) FROM file_transaction_events WHERE event_type IN "
                "('FILESYSTEM_COMMITTED','PROJECTION_INTENT','PROJECTION_UPDATED','RECOVERY_INTENT')"
            )
        )
        .scalar_one()
    )
    if projection_events:
        raise RuntimeError("Cannot downgrade a database containing file projection events.")
    _drop_guards()
    legacy_types = (
        "'INTENT_RECORDED','PREPARED','PROMOTION_INTENT','TARGET_PROMOTED',"
        "'SOURCE_REMOVAL_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
        "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'"
    )
    _create_table("file_transaction_events_v1", event_types=legacy_types)
    op.execute(
        """
        INSERT INTO file_transaction_events_v1 (
            sequence, operation_id, event_index, parent_operation_id,
            transaction_kind, event_type, payload_document, occurred_at
        )
        SELECT sequence, operation_id, event_index, parent_operation_id,
               transaction_kind, event_type, payload_document, occurred_at
        FROM file_transaction_events
        ORDER BY sequence
        """
    )
    op.drop_table("file_transaction_events")
    op.execute("ALTER TABLE file_transaction_events_v1 RENAME TO file_transaction_events")
    _create_indexes()
    _create_legacy_guards()


def _create_table(name: str, *, event_types: str) -> None:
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
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
            "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
            "transaction_kind IN ('file_apply','file_undo') AND "
            f"event_type IN ({event_types}) AND event_index >= 1 AND "
            "length(payload_document) BETWEEN 2 AND 65536 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE((json_type(payload_document, '$.manifest_document') = 'text' AND "
            "json_valid(json_extract(payload_document, '$.manifest_document')) AND "
            "mp3_cleaner_file_payload_valid(payload_document, transaction_kind) = 1 AND "
            "json_type(payload_document, '$.review_candidate_id') = 'text' AND "
            "length(json_extract(payload_document, '$.review_candidate_id')) BETWEEN 1 AND 200 AND "
            "json_type(payload_document, '$.apply_authorized') = 'true' AND "
            "json_type(payload_document, '$.source_removal_authorized') IN ('true','false') AND "
            "json_type(payload_document, '$.source') = 'text' AND "
            "length(json_extract(payload_document, '$.source')) > 0 AND "
            "json_type(payload_document, '$.target') = 'text' AND "
            "length(json_extract(payload_document, '$.target')) > 0 AND "
            "json_type(payload_document, '$.backup') = 'text' AND "
            "length(json_extract(payload_document, '$.backup')) > 0 AND "
            "json_type(payload_document, '$.staged') = 'text' AND "
            "length(json_extract(payload_document, '$.staged')) > 0 AND "
            "json_type(payload_document, '$.before') = 'object' AND "
            "json_type(payload_document, '$.before.path') = 'text' AND "
            "json_type(payload_document, '$.before.size_bytes') = 'integer' AND "
            "json_extract(payload_document, '$.before.size_bytes') >= 0 AND "
            "json_type(payload_document, '$.before.modified_time_ns') = 'integer' AND "
            "json_type(payload_document, '$.before.sha256_hex') = 'text' AND "
            "length(json_extract(payload_document, '$.before.sha256_hex')) = 64 AND "
            "json_extract(payload_document, '$.before.sha256_hex') NOT GLOB '*[^0-9a-f]*' AND "
            "(json_type(payload_document, '$.after') IS NULL OR ("
            "json_type(payload_document, '$.after') = 'object' AND "
            "json_type(payload_document, '$.after.path') = 'text' AND "
            "json_type(payload_document, '$.after.size_bytes') = 'integer' AND "
            "json_extract(payload_document, '$.after.size_bytes') >= 0 AND "
            "json_type(payload_document, '$.after.modified_time_ns') = 'integer' AND "
            "json_type(payload_document, '$.after.sha256_hex') = 'text' AND "
            "length(json_extract(payload_document, '$.after.sha256_hex')) = 64 AND "
            "json_extract(payload_document, '$.after.sha256_hex') NOT GLOB '*[^0-9a-f]*')) AND "
            "(json_type(payload_document, '$.filesystem_committed_at') IS NULL OR "
            "json_type(payload_document, '$.filesystem_committed_at') = 'text')), 0)",
            name=f"ck_{name}_identity_shape",
        ),
        sa.UniqueConstraint("operation_id", "event_index", name=f"uq_{name}_operation_index"),
    )


def _create_indexes() -> None:
    op.create_index(
        "ix_file_event_operation_sequence",
        "file_transaction_events",
        ["operation_id", "event_index"],
        unique=False,
    )
    op.create_index(
        "ix_file_event_type_sequence",
        "file_transaction_events",
        ["event_type", "sequence"],
        unique=False,
    )


def _drop_guards() -> None:
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_insert_guard")
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_delete_guard")


def _create_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_insert_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT json_valid(NEW.payload_document)
                THEN RAISE(ABORT, 'file transaction payload is not valid JSON') END;
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM file_transaction_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'file transaction event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
                THEN RAISE(ABORT, 'file transaction must begin with intent') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = 'file_apply'
                AND NOT EXISTS (
                    SELECT 1 FROM review_decisions decision
                    WHERE decision.id = json_extract(
                        json_extract(NEW.payload_document, '$.manifest_document'), '$.decision_id')
                      AND decision.candidate_id = json_extract(
                        NEW.payload_document, '$.review_candidate_id')
                      AND decision.path = json_extract(NEW.payload_document, '$.source')
                      AND decision.decision = 'approved'
                      AND decision.proposed_title = json_extract(
                        json_extract(NEW.payload_document, '$.manifest_document'),
                        '$.managed_values.title')
                      AND decision.proposed_artist = json_extract(
                        json_extract(NEW.payload_document, '$.manifest_document'),
                        '$.managed_values.artist')
                      AND decision.proposed_album IS json_extract(
                        json_extract(NEW.payload_document, '$.manifest_document'),
                        '$.managed_values.album')
                ) THEN RAISE(ABORT, 'file Apply lacks durable Review authority') END;
            SELECT CASE WHEN NEW.event_index = 1 AND (
                (NEW.transaction_kind = 'file_apply' AND NEW.parent_operation_id IS NOT NULL)
                OR (NEW.transaction_kind = 'file_undo' AND NEW.parent_operation_id IS NULL))
                THEN RAISE(ABORT, 'file transaction parent shape is invalid') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = 'file_undo'
                AND NOT EXISTS (
                    SELECT 1 FROM file_transaction_events parent
                    WHERE parent.operation_id = NEW.parent_operation_id
                      AND parent.transaction_kind = 'file_apply'
                      AND parent.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                      AND parent.event_index = (
                          SELECT MAX(last.event_index) FROM file_transaction_events last
                          WHERE last.operation_id = NEW.parent_operation_id
                      )
                ) THEN RAISE(ABORT, 'file Undo parent is not committed') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = 'file_undo'
                AND EXISTS (
                    SELECT 1 FROM file_transaction_events claim
                    WHERE claim.transaction_kind = 'file_undo'
                      AND claim.parent_operation_id = NEW.parent_operation_id
                      AND claim.event_index = (
                          SELECT MAX(last.event_index) FROM file_transaction_events last
                          WHERE last.operation_id = claim.operation_id
                      )
                      AND claim.event_type NOT IN
                          ('ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED')
                ) THEN RAISE(ABORT, 'file Apply already has an active or completed Undo') END;
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND (previous.transaction_kind != NEW.transaction_kind
                       OR previous.parent_operation_id IS NOT NEW.parent_operation_id
                       OR json_extract(previous.payload_document, '$.manifest_document')
                          IS NOT json_extract(NEW.payload_document, '$.manifest_document')
                       OR json_extract(previous.payload_document, '$.source')
                          IS NOT json_extract(NEW.payload_document, '$.source')
                       OR json_extract(previous.payload_document, '$.target')
                          IS NOT json_extract(NEW.payload_document, '$.target')
                       OR json_extract(previous.payload_document, '$.backup')
                          IS NOT json_extract(NEW.payload_document, '$.backup')
                       OR json_extract(previous.payload_document, '$.staged')
                          IS NOT json_extract(NEW.payload_document, '$.staged')
                       OR json(json_extract(previous.payload_document, '$.before'))
                          IS NOT json(json_extract(NEW.payload_document, '$.before'))
                       OR (json_type(previous.payload_document, '$.after') IS NOT NULL
                           AND json(json_extract(previous.payload_document, '$.after'))
                               IS NOT json(json_extract(NEW.payload_document, '$.after')))))
                THEN RAISE(ABORT, 'file transaction identity changed') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND (
                    (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN
                      ('PREPARED','ABORTED','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PREPARED' AND NEW.event_type IN
                      ('PROMOTION_INTENT','ABORTED','RECOVERY_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event_type IN
                      ('FILESYSTEM_COMMITTED','TARGET_PROMOTED','ROLLED_BACK',
                       'RECOVERY_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'TARGET_PROMOTED' AND NEW.event_type IN
                      ('SOURCE_REMOVAL_INTENT','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'SOURCE_REMOVAL_INTENT' AND NEW.event_type IN
                      ('FILESYSTEM_COMMITTED','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'FILESYSTEM_COMMITTED' AND NEW.event_type IN
                      ('PROJECTION_INTENT','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROJECTION_INTENT' AND NEW.event_type IN
                      ('PROJECTION_UPDATED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROJECTION_UPDATED' AND NEW.event_type IN
                      ('COMMITTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'RECOVERY_INTENT' AND NEW.event_type IN
                      ('FILESYSTEM_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                  ))
                THEN RAISE(ABORT, 'illegal file transaction transition') END;
        END
        """
    )
    _create_immutable_guards()


def _create_legacy_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_insert_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT json_valid(NEW.payload_document)
                THEN RAISE(ABORT, 'file transaction payload is not valid JSON') END;
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM file_transaction_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'file transaction event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
                THEN RAISE(ABORT, 'file transaction must begin with intent') END;
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM file_transaction_events
                WHERE operation_id = NEW.operation_id
                  AND (transaction_kind != NEW.transaction_kind
                       OR parent_operation_id IS NOT NEW.parent_operation_id))
                THEN RAISE(ABORT, 'file transaction identity changed') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND (
                    (previous.event_type = 'INTENT_RECORDED' AND NEW.event_type IN
                      ('PREPARED','ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PREPARED' AND NEW.event_type IN
                      ('PROMOTION_INTENT','ABORTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event_type IN
                      ('COMMITTED','TARGET_PROMOTED','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'TARGET_PROMOTED' AND NEW.event_type IN
                      ('SOURCE_REMOVAL_INTENT','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                    OR (previous.event_type = 'SOURCE_REMOVAL_INTENT' AND NEW.event_type IN
                      ('COMMITTED','ROLLED_BACK','RECOVERED_COMMITTED',
                       'RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))
                  ))
                THEN RAISE(ABORT, 'illegal file transaction transition') END;
        END
        """
    )
    _create_immutable_guards()


def _create_immutable_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_update_guard
        BEFORE UPDATE ON file_transaction_events
        FOR EACH ROW BEGIN
            SELECT RAISE(ABORT, 'file transaction events are append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_delete_guard
        BEFORE DELETE ON file_transaction_events
        FOR EACH ROW BEGIN
            SELECT RAISE(ABORT, 'file transaction events are append-only');
        END
        """
    )
