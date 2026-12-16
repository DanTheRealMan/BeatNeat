"""Journal the Plex playlist entries carried from a moved file to its successor (0.7.45).

Revision ID: 0062_plex_playlist_carry_events
Revises: 0061_plex_album_merge_events

One carry is one playlist entry of a file that is about to move: ``CAPTURED`` (written before the
file is renamed, replaced or removed, with the entry's playlist, position, entry id, item and
neighbours), ``RETARGETED`` (the successor file is known or changed: the written target, the
lossless copy, the kept duplicate, a later rename of that successor), then ``CARRIED`` (the
successor's Plex item holds the entry's place, or Plex already relinked it), ``FAILED``
(retryable: the successor is not in Plex yet or Plex refused) or ``ABANDONED`` (the file did not
move, or a reviewer dismissed the carry). The journal is append-only; the transition guard below
must agree with ``db/plex_playlist_carry_repository.TRANSITIONS``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0062_plex_playlist_carry_events"
down_revision = "0061_plex_album_merge_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES = "'CAPTURED','RETARGETED','CARRIED','FAILED','ABANDONED'"
_TRANSITIONS = (
    "'CAPTURED>RETARGETED','CAPTURED>CARRIED','CAPTURED>FAILED','CAPTURED>ABANDONED',"
    "'RETARGETED>RETARGETED','RETARGETED>CARRIED','RETARGETED>FAILED','RETARGETED>ABANDONED',"
    "'FAILED>FAILED','FAILED>RETARGETED','FAILED>CARRIED','FAILED>ABANDONED'"
)


def upgrade() -> None:
    """Create the append-only carry journal with its transition guard."""

    op.create_table(
        "plex_playlist_carry_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("carry_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("successor_path", sa.Text(), nullable=True),
        sa.Column("playlist_key", sa.String(length=128), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(carry_id) = 32 AND carry_id NOT GLOB '*[^0-9a-f]*' AND "
            f"event_type IN ({_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(source_path) BETWEEN 1 AND 4096 AND "
            "(successor_path IS NULL OR length(successor_path) BETWEEN 1 AND 4096) AND "
            "length(playlist_key) BETWEEN 1 AND 128 AND "
            "length(payload_document) BETWEEN 2 AND 65536 AND "
            "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
            "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
            "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096",
            name="ck_plex_playlist_carry_event_shape",
        ),
        sa.UniqueConstraint(
            "carry_id", "event_index", name="uq_plex_playlist_carry_event_carry_index"
        ),
    )
    op.create_index(
        "ix_plex_playlist_carry_event_carry",
        "plex_playlist_carry_events",
        ["carry_id", "sequence"],
    )
    op.create_index(
        "ix_plex_playlist_carry_event_type",
        "plex_playlist_carry_events",
        ["event_type", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER plex_playlist_carry_events_insert_guard
        BEFORE INSERT ON plex_playlist_carry_events
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM plex_playlist_carry_events
                 WHERE carry_id = NEW.carry_id), 1)
                THEN RAISE(ABORT, 'plex playlist carry event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'CAPTURED'
                THEN RAISE(ABORT, 'plex playlist carry has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM plex_playlist_carry_events previous
                WHERE previous.carry_id = NEW.carry_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.source_path = NEW.source_path
                  AND previous.playlist_key = NEW.playlist_key
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS}))
                THEN RAISE(ABORT, 'illegal plex playlist carry transition') END;
            SELECT CASE WHEN NEW.event_type = 'CARRIED' AND NEW.successor_path IS NULL
                THEN RAISE(ABORT, 'a carried plex playlist entry needs its successor') END;
        END
        """  # nosec B608 # only the fixed _TRANSITIONS module literal is interpolated
    )
    op.execute(
        """
        CREATE TRIGGER plex_playlist_carry_events_update_guard
        BEFORE UPDATE ON plex_playlist_carry_events
        BEGIN SELECT RAISE(ABORT, 'plex playlist carry events are append-only'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER plex_playlist_carry_events_delete_guard
        BEFORE DELETE ON plex_playlist_carry_events
        BEGIN SELECT RAISE(ABORT, 'plex playlist carry events are append-only'); END
        """
    )


def downgrade() -> None:
    """Refuse to discard captured memberships; an empty journal is dropped."""

    existing = (
        op.get_bind()
        .execute(sa.text("SELECT carry_id FROM plex_playlist_carry_events LIMIT 1"))
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Plex playlist carry history is present; downgrade would discard the captured "
            "playlist memberships of moved files."
        )
    op.execute("DROP TRIGGER IF EXISTS plex_playlist_carry_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_playlist_carry_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS plex_playlist_carry_events_insert_guard")
    op.drop_index("ix_plex_playlist_carry_event_type", table_name="plex_playlist_carry_events")
    op.drop_index("ix_plex_playlist_carry_event_carry", table_name="plex_playlist_carry_events")
    op.drop_table("plex_playlist_carry_events")
