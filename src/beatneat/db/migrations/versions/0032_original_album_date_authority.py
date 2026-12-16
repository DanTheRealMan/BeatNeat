"""Persist original-album dates as exact Review and Apply authority.

Revision ID: 0032_original_album_date_authority
Revises: 0031_artwork_event_schema_compatibility
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0032_original_album_date_authority"
down_revision = "0031_artwork_event_schema_compatibility"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VALID_PARTIAL_DATE = """
(
    NEW.proposed_date IS NULL OR
    (
        typeof(NEW.proposed_date) = 'text' AND
        (
            (
                length(NEW.proposed_date) = 4 AND
                NEW.proposed_date GLOB '[0-9][0-9][0-9][0-9]'
            ) OR
            (
                length(NEW.proposed_date) = 7 AND
                NEW.proposed_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND
                CAST(substr(NEW.proposed_date, 6, 2) AS INTEGER) BETWEEN 1 AND 12
            ) OR
            (
                length(NEW.proposed_date) = 10 AND
                NEW.proposed_date GLOB
                    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' AND
                CAST(substr(NEW.proposed_date, 6, 2) AS INTEGER) BETWEEN 1 AND 12 AND
                CAST(substr(NEW.proposed_date, 9, 2) AS INTEGER) BETWEEN 1 AND
                    CASE CAST(substr(NEW.proposed_date, 6, 2) AS INTEGER)
                        WHEN 2 THEN CASE WHEN
                            (CAST(substr(NEW.proposed_date, 1, 4) AS INTEGER) % 4 = 0 AND
                             (CAST(substr(NEW.proposed_date, 1, 4) AS INTEGER) % 100 != 0 OR
                              CAST(substr(NEW.proposed_date, 1, 4) AS INTEGER) % 400 = 0))
                            THEN 29 ELSE 28 END
                        WHEN 4 THEN 30 WHEN 6 THEN 30 WHEN 9 THEN 30 WHEN 11 THEN 30
                        ELSE 31
                    END
            )
        ) AND
        CAST(substr(NEW.proposed_date, 1, 4) AS INTEGER) BETWEEN 1 AND 9999
    )
)
"""


def upgrade() -> None:
    """Add validated date snapshots and bind file Apply to their exact value."""

    op.add_column("review_decisions", sa.Column("proposed_date", sa.String(32), nullable=True))
    op.execute(
        f"""
        CREATE TRIGGER review_decisions_insert_date_guard
        BEFORE INSERT ON review_decisions
        FOR EACH ROW
        WHEN NOT {_VALID_PARTIAL_DATE}
        BEGIN
            SELECT RAISE(ABORT, 'review decision proposed date is invalid');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_review_date_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        WHEN NEW.transaction_kind = 'file_apply'
         AND NEW.event_index = 1
         AND json_valid(NEW.payload_document)
         AND NOT EXISTS (
            SELECT 1 FROM review_decisions AS decision
            WHERE decision.id = json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'), '$.decision_id'
            )
              AND decision.proposed_date IS json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'),
                '$.managed_values.date'
              )
         )
        BEGIN
            SELECT RAISE(ABORT, 'file Apply album date lacks durable Review authority');
        END
        """
    )


def downgrade() -> None:
    """Remove original-album date authority and restore immutable history guards."""

    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_review_date_guard")
    op.execute("DROP TRIGGER IF EXISTS review_decisions_insert_date_guard")
    op.execute("DROP TRIGGER IF EXISTS review_decisions_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS review_decisions_update_guard")
    dependent_triggers = _drop_dependent_review_triggers()
    with op.batch_alter_table("review_decisions") as batch:
        batch.drop_column("proposed_date")
    _create_review_immutability_guards()
    for statement in dependent_triggers:
        op.execute(statement)


def _drop_dependent_review_triggers() -> tuple[str, ...]:
    rows = op.get_bind().execute(
        sa.text(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'trigger' AND sql LIKE '%review_decisions%' ORDER BY name"
        )
    )
    definitions: list[str] = []
    for name, statement in rows:
        if not isinstance(name, str) or not isinstance(statement, str):
            raise RuntimeError("SQLite returned an invalid dependent trigger definition.")
        definitions.append(statement)
        op.execute(f'DROP TRIGGER IF EXISTS "{name.replace(chr(34), chr(34) * 2)}"')
    return tuple(definitions)


def _create_review_immutability_guards() -> None:
    op.execute(
        """
        CREATE TRIGGER review_decisions_update_guard
        BEFORE UPDATE ON review_decisions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'review decision history is immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_decisions_delete_guard
        BEFORE DELETE ON review_decisions
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'review decision history is immutable');
        END
        """
    )
