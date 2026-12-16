"""Repair artwork-event schema drift in previously migrated databases.

Revision ID: 0031_artwork_event_schema_compatibility
Revises: 0030_workflow_activity_transitions
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0031_artwork_event_schema_compatibility"
down_revision = "0030_workflow_activity_transitions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = (
    "'INTENT_RECORDED','PREPARED','PROMOTION_INTENT','FILESYSTEM_COMMITTED',"
    "'PROJECTION_INTENT','PROJECTION_UPDATED','ROLLBACK_INTENT','CLEANUP_INTENT',"
    "'RECOVERY_CLEANUP_INTENT','COMMITTED','ABORTED','ROLLED_BACK',"
    "'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'"
)


def upgrade() -> None:
    """Accept current v2 events while preserving immutable legacy v1 history."""

    _rebuild(allow_legacy=True)


def downgrade() -> None:
    """Restore the v2-only artwork-event shape used by a fresh prior revision."""

    _rebuild(allow_legacy=False)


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


def _common_payload_shape(schema_version: int) -> str:
    return (
        "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
        "json_type(payload_document, '$.schema_version') = 'integer' AND "
        f"json_extract(payload_document, '$.schema_version') = {schema_version} AND "
        "json_type(payload_document, '$.source_path') = 'text' AND "
        "length(json_extract(payload_document, '$.source_path')) > 0 AND "
        "json_type(payload_document, '$.backup_path') = 'text' AND "
        "length(json_extract(payload_document, '$.backup_path')) > 0 AND "
        "json_type(payload_document, '$.staged_path') = 'text' AND "
        "length(json_extract(payload_document, '$.staged_path')) > 0 AND "
        + _identity_check("before")
        + " AND (json_type(payload_document, '$.after') = 'null' OR ("
        + _identity_check("after")
        + "))"
    )


def _provenance_shape(*, nullable: bool) -> str:
    shape = (
        "json_type(payload_document, '$.artwork_provenance') = 'object' AND "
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
        "NOT GLOB '*[^0-9a-f]*'"
    )
    if nullable:
        return "(json_type(payload_document, '$.artwork_provenance') = 'null' OR (" + shape + "))"
    return shape


def _payload_check(*, allow_legacy: bool) -> str:
    current = (
        "("
        + _common_payload_shape(2)
        + " AND "
        + _provenance_shape(nullable=False)
        + " AND json_type(payload_document, '$.review_decision_id') = 'text' AND "
        "length(json_extract(payload_document, '$.review_decision_id')) = 36 AND "
        "json_type(payload_document, '$.review_candidate_id') = 'text' AND "
        "length(json_extract(payload_document, '$.review_candidate_id')) BETWEEN 1 AND 200 AND "
        "json_extract(payload_document, '$.review_candidate_id') = "
        "json_extract(payload_document, '$.artwork_provenance.context_id') AND "
        "json_type(payload_document, '$.apply_authorized') = 'true')"
    )
    if not allow_legacy:
        return current
    legacy = "(" + _common_payload_shape(1) + " AND " + _provenance_shape(nullable=True) + ")"
    return f"({legacy} OR {current})"


def _rebuild(*, allow_legacy: bool) -> None:
    name = "artwork_transaction_events_0031"
    checks = (
        "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
        "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
        "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
        "transaction_kind IN ('artwork_apply','artwork_undo') AND "
        f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
        "length(payload_document) BETWEEN 2 AND 65536 AND "
        f"COALESCE({_payload_check(allow_legacy=allow_legacy)}, 0)"
    )
    _drop_table_guards()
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
    op.execute(
        """
        INSERT INTO artwork_transaction_events_0031 (
            sequence, operation_id, event_index, parent_operation_id,
            transaction_kind, event_type, payload_document, occurred_at
        )
        SELECT sequence, operation_id, event_index, parent_operation_id,
               transaction_kind, event_type, payload_document, occurred_at
        FROM artwork_transaction_events
        """
    )
    for index_name in (
        "uq_artwork_apply_review_decision",
        "ix_artwork_event_type_sequence",
        "ix_artwork_event_operation_sequence",
    ):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
    op.drop_table("artwork_transaction_events")
    op.rename_table(name, "artwork_transaction_events")
    op.create_index(
        "ix_artwork_event_operation_sequence",
        "artwork_transaction_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_artwork_event_type_sequence",
        "artwork_transaction_events",
        ["event_type", "sequence"],
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_artwork_apply_review_decision
        ON artwork_transaction_events (
            json_extract(payload_document, '$.review_decision_id')
        )
        WHERE transaction_kind = 'artwork_apply' AND event_index = 1
        """
    )
    authority_migration = importlib.import_module(
        "mp3_cleaner.db.migrations.versions.0027_artwork_only_authority"
    )
    authority_migration._replace_transaction_guards(artwork_only_authority=True)
    _create_table_guards()


def _drop_table_guards() -> None:
    for name in (
        "artwork_event_execution_snapshot_guard",
        "artwork_event_provider_policy_guard",
        "artwork_transaction_event_delete_guard",
        "artwork_transaction_event_update_guard",
        "artwork_transaction_event_insert_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")


def _create_table_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER artwork_event_provider_policy_guard
        BEFORE INSERT ON artwork_transaction_events
        FOR EACH ROW
        WHEN mp3_cleaner_artwork_provenance_valid(NEW.payload_document) != 1
        BEGIN
            SELECT RAISE(ABORT, 'artwork provenance violates provider URL policy');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER artwork_event_execution_snapshot_guard
        BEFORE INSERT ON artwork_transaction_events
        WHEN NEW.transaction_kind = 'artwork_apply'
         AND NEW.event_index = 1
         AND json_valid(NEW.payload_document)
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM artwork_execution_snapshots AS s
                WHERE s.decision_id = json_extract(
                    NEW.payload_document, '$.review_decision_id'
                )
                  AND mp3_cleaner_artwork_snapshot_matches_event(
                      s.snapshot_document, NEW.payload_document
                  ) = 1
            ) THEN RAISE(ABORT, 'artwork Apply lacks exact execution snapshot') END;
        END
        """
    )
