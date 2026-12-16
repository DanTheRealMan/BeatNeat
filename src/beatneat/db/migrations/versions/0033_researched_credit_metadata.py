"""Persist sourced genre and credit metadata through Review and Apply.

Revision ID: 0033_researched_credit_metadata
Revises: 0032_original_album_date_authority
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0033_researched_credit_metadata"
down_revision = "0032_original_album_date_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FIELDS = ("genre", "composer", "producer", "publisher")


def upgrade() -> None:
    """Add bounded sourced fields and exact supplemental-tag authority."""

    for field in _FIELDS:
        op.add_column("identification_candidates", sa.Column(field, sa.Text(), nullable=True))
        op.add_column("review_decisions", sa.Column(f"proposed_{field}", sa.Text(), nullable=True))
    op.execute(
        """
        CREATE TRIGGER review_decisions_insert_supplemental_guard
        BEFORE INSERT ON review_decisions
        FOR EACH ROW
        WHEN EXISTS (
            SELECT 1 WHERE
                (NEW.proposed_genre IS NOT NULL AND
                 length(trim(NEW.proposed_genre)) NOT BETWEEN 1 AND 1024) OR
                (NEW.proposed_composer IS NOT NULL AND
                 length(trim(NEW.proposed_composer)) NOT BETWEEN 1 AND 4096) OR
                (NEW.proposed_producer IS NOT NULL AND
                 length(trim(NEW.proposed_producer)) NOT BETWEEN 1 AND 4096) OR
                (NEW.proposed_publisher IS NOT NULL AND
                 length(trim(NEW.proposed_publisher)) NOT BETWEEN 1 AND 4096)
        )
        BEGIN
            SELECT RAISE(ABORT, 'review decision supplemental metadata is invalid');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_review_supplemental_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1
         AND json_valid(NEW.payload_document)
         AND NOT EXISTS (
            SELECT 1 FROM review_decisions AS decision
            WHERE decision.id = json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'), '$.decision_id')
              AND decision.proposed_genre IS json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'), '$.managed_values.genre')
              AND decision.proposed_composer IS json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'),
                '$.managed_values.composer')
              AND decision.proposed_producer IS json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'),
                '$.managed_values.producer')
              AND decision.proposed_publisher IS json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'),
                '$.managed_values.publisher')
         )
        BEGIN
            SELECT RAISE(ABORT, 'file Apply supplemental metadata lacks durable Review authority');
        END
        """
    )


def downgrade() -> None:
    """Remove researched supplemental metadata fields and guards."""

    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_review_supplemental_guard")
    op.execute("DROP TRIGGER IF EXISTS review_decisions_insert_supplemental_guard")
    for field in reversed(_FIELDS):
        op.drop_column("review_decisions", f"proposed_{field}")
        op.drop_column("identification_candidates", field)
