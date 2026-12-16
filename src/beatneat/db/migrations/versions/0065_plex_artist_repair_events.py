"""Journal Plex artist-item repairs (0.7.62).

Revision ID: 0065_plex_artist_repair_events
Revises: 0064_file_apply_decision_index

Each repair of one Plex artist item is one operation: ``STARTED`` (the durable intent, written
before any Plex request: the item's rating key, title, sort title, guid, field locks and exact
track rating keys, the class and every planned step), one ``STEP`` per Plex change it made (the
unmatch, the title edit, the re-filed tracks, each with what Plex showed before and after), then
``VERIFIED`` or ``UNVERIFIED`` (a fresh read of the item and its tracks), or ``FAILED`` (Plex
refused a step; the steps before it are journaled). Its Undo appends ``UNDO_STARTED`` and then
``UNDONE`` or ``UNDO_FAILED`` (an Undo can be retried). The journal is append-only; the
transition guard below must agree with ``db/plex_artist_repair_repository.TRANSITIONS``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0065_plex_artist_repair_events"
down_revision = "0064_file_apply_decision_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = (
    "'STARTED','STEP','VERIFIED','UNVERIFIED','FAILED','UNDO_STARTED','UNDONE','UNDO_FAILED'"
)
_TRANSITIONS = (
    "'STARTED>STEP','STARTED>FAILED','STEP>STEP','STEP>VERIFIED','STEP>UNVERIFIED',"
    "'STEP>FAILED','VERIFIED>UNDO_STARTED','UNVERIFIED>UNDO_STARTED','FAILED>UNDO_STARTED',"
    "'UNDO_STARTED>UNDONE','UNDO_STARTED>UNDO_FAILED','UNDO_FAILED>UNDO_STARTED'"
)


def upgrade() -> None:
    """Create the append-only artist repair journal with its transition guard."""

    op.create_table(
        "plex_artist_repair_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("artist_rating_key", sa.String(length=128), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
            f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(artist_rating_key) BETWEEN 1 AND 128 AND "
            "artist_rating_key NOT GLOB '*[^0-9A-Za-z_-]*' AND "
            "length(payload_document) BETWEEN 2 AND 1048576 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_plex_artist_repair_event_shape",
        ),
        sa.UniqueConstraint(
            "operation_id", "event_index", name="uq_plex_artist_repair_event_operation_index"
        ),
    )
    op.create_index(
        "ix_plex_artist_repair_event_operation",
        "plex_artist_repair_events",
        ["operation_id", "event_index"],
    )
    op.create_index(
        "ix_plex_artist_repair_event_artist",
        "plex_artist_repair_events",
        ["artist_rating_key", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER plex_artist_repair_events_insert_guard
        BEFORE INSERT ON plex_artist_repair_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM plex_artist_repair_events
                 WHERE operation_id = NEW.operation_id), 1)
                THEN RAISE(ABORT, 'plex artist repair event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, 'plex artist repair has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM plex_artist_repair_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.artist_rating_key = NEW.artist_rating_key
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS}))
                THEN RAISE(ABORT, 'illegal plex artist repair transition') END;
        END
        """  # nosec B608 # only the fixed _TRANSITIONS module literal is interpolated
    )
    op.execute(
        """
        CREATE TRIGGER plex_artist_repair_events_update_guard
        BEFORE UPDATE ON plex_artist_repair_events
        BEGIN SELECT RAISE(ABORT, 'plex artist repair events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER plex_artist_repair_events_delete_guard
        BEFORE DELETE ON plex_artist_repair_events
        BEGIN SELECT RAISE(ABORT, 'plex artist repair events are append-only'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard repair history; an empty journal is dropped."""

    existing = (
        op.get_bind()
        .execute(sa.text("SELECT operation_id FROM plex_artist_repair_events LIMIT 1"))
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Plex artist repair history is present; downgrade would discard the journal that "
            "records each item's previous title, lock and match (what its Undo restores)."
        )
    op.execute("DROP TRIGGER IF EXISTS plex_artist_repair_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_artist_repair_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_artist_repair_events_insert_guard")
    op.drop_index("ix_plex_artist_repair_event_artist", table_name="plex_artist_repair_events")
    op.drop_index("ix_plex_artist_repair_event_operation", table_name="plex_artist_repair_events")
    op.drop_table("plex_artist_repair_events")
