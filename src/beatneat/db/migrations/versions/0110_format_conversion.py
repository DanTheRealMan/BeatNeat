"""Journal format conversion and Undo.

Revision ID: 0110_format_conversion
Revises: 0109_review_release_keeps
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0110_format_conversion"
down_revision = "0109_review_release_keeps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "format_conversion_events"
_ENTRY = "conversion_id"
_SCOPE = "source_path"
_LABEL = "format conversion"
_INDEX = "ix_format_conversion_event"
_TYPES = (
    "STARTED",
    "STAGED",
    "COMMITTED",
    "FAILED",
    "RECOVERY_REQUIRED",
    "UNDO_STARTED",
    "UNDONE",
    "UNDO_FAILED",
)
_TRANSITIONS = (
    "STARTED>STAGED",
    "STARTED>FAILED",
    "STARTED>RECOVERY_REQUIRED",
    "STAGED>COMMITTED",
    "STAGED>FAILED",
    "STAGED>RECOVERY_REQUIRED",
    "COMMITTED>UNDO_STARTED",
    "UNDO_STARTED>UNDONE",
    "UNDO_STARTED>UNDO_FAILED",
    "UNDO_FAILED>UNDO_STARTED",
)

_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    """Create the append-only journal with its transition guards."""

    op.create_table(
        "format_conversion_plans",
        sa.Column("confirmation_id", sa.String(length=64), primary_key=True),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("claimed_run", sa.String(length=32), nullable=True),
        sa.CheckConstraint(
            "length(confirmation_id) = 64 AND confirmation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(plan_document) BETWEEN 2 AND 16384000 "
            "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
            "AND (claimed_run IS NULL OR (length(claimed_run) = 32 "
            "AND claimed_run NOT GLOB '*[^0-9a-f]*'))",
            name="ck_format_conversion_plan_shape",
        ),
    )
    op.execute(
        """
        CREATE TRIGGER format_conversion_plan_claim_guard
        BEFORE UPDATE ON format_conversion_plans
        WHEN NEW.confirmation_id IS NOT OLD.confirmation_id
          OR NEW.plan_document IS NOT OLD.plan_document
          OR NEW.created_at IS NOT OLD.created_at
          OR NEW.claimed_run IS NULL
          OR (OLD.claimed_run IS NOT NULL AND OLD.claimed_run IS NOT NEW.claimed_run)
        BEGIN
            SELECT RAISE(ABORT, 'format conversion plan and claim are immutable');
        END
        """
    )
    op.create_table(
        _TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(_ENTRY, sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column(_SCOPE, sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column=_ENTRY)
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_quoted(_TYPES)}) AND event_index >= 1 AND "
            f"length({_SCOPE}) BETWEEN 1 AND 4096 AND " + _PAYLOAD_SHAPE,
            name=f"ck_{_TABLE}_shape",
        ),
        sa.UniqueConstraint(_ENTRY, "event_index", name=f"uq_{_TABLE}_index"),
    )
    op.create_index(f"{_INDEX}_entry", _TABLE, [_ENTRY, "sequence"])
    op.create_index(f"{_INDEX}_run", _TABLE, ["run_id", "sequence"])
    op.create_index(f"{_INDEX}_type", _TABLE, ["event_type", "sequence"])
    op.execute(
        f"""
        CREATE TRIGGER {_TABLE}_insert_guard
        BEFORE INSERT ON {_TABLE}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {_TABLE} WHERE {_ENTRY} = NEW.{_ENTRY}), 1)
                THEN RAISE(ABORT, '{_LABEL} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{_LABEL} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {_TABLE} previous
                WHERE previous.{_ENTRY} = NEW.{_ENTRY}
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.{_SCOPE} = NEW.{_SCOPE}
                  AND previous.event_type || '>' || NEW.event_type IN ({_quoted(_TRANSITIONS)}))
                THEN RAISE(ABORT, 'illegal {_LABEL} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for suffix, statement in (
        ("update_guard", "BEFORE UPDATE"),
        ("delete_guard", "BEFORE DELETE"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {_TABLE}_{suffix}
            {statement} ON {_TABLE}
            BEGIN SELECT RAISE(ABORT, '{_LABEL} events are append-only'); END
            """  # nosec B608 # only fixed module literals are interpolated
        )


def downgrade() -> None:
    """Refuse to discard a journal Undo relies on; an empty journal is dropped."""

    bind = op.get_bind()
    existing = bind.execute(
        sa.text(f"SELECT 1 FROM {_TABLE} LIMIT 1")  # nosec B608 # a fixed table name
    ).first()
    if existing is not None:
        raise RuntimeError(
            f"The {_LABEL} journal holds entries (their Undo needs it); downgrade would discard "
            "that history."
        )
    for suffix in ("delete_guard", "update_guard", "insert_guard"):
        op.execute(f"DROP TRIGGER IF EXISTS {_TABLE}_{suffix}")
    for name in (f"{_INDEX}_type", f"{_INDEX}_run", f"{_INDEX}_entry"):
        op.drop_index(name, table_name=_TABLE)
    op.drop_table(_TABLE)
    op.drop_table("format_conversion_plans")
