"""Journal Plex duplicate-album merges (0.7.44).

Revision ID: 0061_plex_album_merge_events
Revises: 0060_duplicate_recovery_lookup_indexes

Each consolidation of one duplicate-album group is one operation: ``STARTED`` (the durable intent
with the primary, every duplicate container and their exact track rating keys, written before the
Plex request), then ``MERGED`` (Plex accepted the merge) and ``VERIFIED`` (one container remains
and holds the union of the tracks, artist and title unchanged) or ``UNVERIFIED``, or ``FAILED``
(the request was refused). The journal is append-only; the transition guard below must agree with
``db/plex_album_merge_repository.TRANSITIONS``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0061_plex_album_merge_events"
down_revision = "0060_duplicate_recovery_lookup_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = "'STARTED','MERGED','VERIFIED','UNVERIFIED','FAILED'"
_TRANSITIONS = "'STARTED>MERGED','STARTED>FAILED','MERGED>VERIFIED','MERGED>UNVERIFIED'"


def upgrade() -> None:
    """Create the append-only merge journal with its transition guard."""

    op.create_table(
        "plex_album_merge_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("group_id", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(group_id) BETWEEN 3 AND 1100 AND "
            "length(payload_document) BETWEEN 2 AND 262144 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_plex_album_merge_event_shape",
        ),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_plex_album_merge_event_operation_index"
        ),
    )
    op.create_index(
        "ix_plex_album_merge_event_operation",
        "plex_album_merge_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_plex_album_merge_event_group",
        "plex_album_merge_events",
        ["group_id", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER plex_album_merge_events_insert_guard
        BEFORE INSERT ON plex_album_merge_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM plex_album_merge_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'plex album merge event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, 'plex album merge has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM plex_album_merge_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.group_id = NEW.group_id
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS}))
                THEN RAISE(ABORT, 'illegal plex album merge transition') END;
        END
        """  # nosec B608 # only the fixed _TRANSITIONS module literal is interpolated
    )
    op.execute(
        """
        CREATE TRIGGER plex_album_merge_events_update_guard
        BEFORE UPDATE ON plex_album_merge_events
        BEGIN SELECT RAISE(ABORT, 'plex album merge events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER plex_album_merge_events_delete_guard
        BEFORE DELETE ON plex_album_merge_events
        BEGIN SELECT RAISE(ABORT, 'plex album merge events are append-only'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard merge history; an empty journal is dropped."""

    existing = (
        op.get_bind()
        .execute(sa.text("SELECT operation_id FROM plex_album_merge_events LIMIT 1"))
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Plex album merge history is present; downgrade would discard the journal that "
            "records which containers were merged into which album."
        )
    op.execute("DROP TRIGGER IF EXISTS plex_album_merge_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_album_merge_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_album_merge_events_insert_guard")
    op.drop_index("ix_plex_album_merge_event_group", table_name="plex_album_merge_events")
    op.drop_index("ix_plex_album_merge_event_operation", table_name="plex_album_merge_events")
    op.drop_table("plex_album_merge_events")
