"""Journal the Various Artists split repairs and the duplicate-removal playlist repairs (0.7.89).

Revision ID: 0074_plex_repair_journals
Revises: 0073_audio_quality_profiles

``plex_various_artists_split_events``: one repair per track of a Various Artists album that Plex
filed under another artist (``plex.various_artists_splits.repair.execute``). ``STARTED`` is
written before the track's Plex sync with what Plex showed (its item, album container and artist);
``REPAIRED`` when the check afterwards finds it under Various Artists, ``UNVERIFIED`` when it does
not, ``FAILED`` when the sync failed. Every event carries the run and the track's path.

``plex_playlist_repair_events``: one edit per playlist entry that pointed to a removed duplicate
copy (``plex.playlists.duplicate_removals.repair.execute``). ``STARTED`` is written before the
playlist is changed with the entry as it was (position, entry id, item, neighbours) and the
retained copy it goes to; ``EDITED`` records the new entry (or the removed stale entry) after the
playlist was read back, ``FAILED`` a refused change; ``UNDONE`` / ``UNDO_FAILED`` the undo
(``plex.playlists.duplicate_removals.repair.undo``).

Both journals are append-only; the transition guards below must agree with
``db/plex_repair_journal.VA_SPLIT_SPEC`` and ``PLAYLIST_REPAIR_SPEC``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0074_plex_repair_journals"
down_revision = "0073_audio_quality_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VA_TABLE = "plex_various_artists_split_events"
_VA_EVENT_TYPES = "'STARTED','REPAIRED','UNVERIFIED','FAILED'"
_VA_TRANSITIONS = "'STARTED>REPAIRED','STARTED>UNVERIFIED','STARTED>FAILED'"
_PLAYLIST_TABLE = "plex_playlist_repair_events"
_PLAYLIST_EVENT_TYPES = "'STARTED','EDITED','FAILED','UNDONE','UNDO_FAILED'"
_PLAYLIST_TRANSITIONS = (
    "'STARTED>EDITED','STARTED>FAILED','EDITED>UNDONE','EDITED>UNDO_FAILED',"
    "'UNDO_FAILED>UNDONE','UNDO_FAILED>UNDO_FAILED'"
)
_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"


def _guards(table: str, entry: str, scope: str, transitions: str, label: str) -> None:
    op.execute(
        f"""
        CREATE TRIGGER {table}_insert_guard
        BEFORE INSERT ON {table}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {table} WHERE {entry} = NEW.{entry}), 1)
                THEN RAISE(ABORT, '{label} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{label} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {table} previous
                WHERE previous.{entry} = NEW.{entry}
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.{scope} = NEW.{scope}
                  AND previous.event_type || '>' || NEW.event_type IN ({transitions}))
                THEN RAISE(ABORT, 'illegal {label} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    op.execute(
        f"""
        CREATE TRIGGER {table}_update_guard
        BEFORE UPDATE ON {table}
        BEGIN SELECT RAISE(ABORT, '{label} events are append-only'); END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    op.execute(
        f"""
        CREATE TRIGGER {table}_delete_guard
        BEFORE DELETE ON {table}
        BEGIN SELECT RAISE(ABORT, '{label} events are append-only'); END
        """  # nosec B608 # only fixed module literals are interpolated
    )


def upgrade() -> None:
    """Create both append-only journals with their transition guards."""

    op.create_table(
        _VA_TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("repair_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column="repair_id")
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_VA_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(path) BETWEEN 1 AND 4096 AND " + _PAYLOAD_SHAPE,
            name="ck_plex_various_artists_split_event_shape",
        ),
        sa.UniqueConstraint(
            "repair_id", "event_index", name="uq_plex_various_artists_split_event_index"
        ),
    )
    op.create_index(
        "ix_plex_various_artists_split_event_repair", _VA_TABLE, ["repair_id", "sequence"]
    )
    op.create_index("ix_plex_various_artists_split_event_run", _VA_TABLE, ["run_id", "sequence"])
    op.create_index(
        "ix_plex_various_artists_split_event_type", _VA_TABLE, ["event_type", "sequence"]
    )
    _guards(_VA_TABLE, "repair_id", "path", _VA_TRANSITIONS, "plex various artists split repair")

    op.create_table(
        _PLAYLIST_TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("edit_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("playlist_key", sa.String(length=128), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column="edit_id")
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_PLAYLIST_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(playlist_key) BETWEEN 1 AND 128 AND " + _PAYLOAD_SHAPE,
            name="ck_plex_playlist_repair_event_shape",
        ),
        sa.UniqueConstraint("edit_id", "event_index", name="uq_plex_playlist_repair_event_index"),
    )
    op.create_index("ix_plex_playlist_repair_event_edit", _PLAYLIST_TABLE, ["edit_id", "sequence"])
    op.create_index("ix_plex_playlist_repair_event_run", _PLAYLIST_TABLE, ["run_id", "sequence"])
    op.create_index(
        "ix_plex_playlist_repair_event_type", _PLAYLIST_TABLE, ["event_type", "sequence"]
    )
    _guards(
        _PLAYLIST_TABLE, "edit_id", "playlist_key", _PLAYLIST_TRANSITIONS, "plex playlist repair"
    )


def downgrade() -> None:
    """Refuse to discard a repair's journal; empty journals are dropped."""

    bind = op.get_bind()
    for table, what in (
        (_VA_TABLE, "Various Artists split repairs"),
        (_PLAYLIST_TABLE, "playlist repairs (the undo of each playlist edit)"),
    ):
        existing = bind.execute(
            sa.text(f"SELECT 1 FROM {table} LIMIT 1")  # nosec B608 # fixed table names
        ).first()
        if existing is not None:
            raise RuntimeError(f"Plex {what} are journaled; downgrade would discard that history.")
    for table, indexes in (
        (
            _PLAYLIST_TABLE,
            (
                "ix_plex_playlist_repair_event_type",
                "ix_plex_playlist_repair_event_run",
                "ix_plex_playlist_repair_event_edit",
            ),
        ),
        (
            _VA_TABLE,
            (
                "ix_plex_various_artists_split_event_type",
                "ix_plex_various_artists_split_event_run",
                "ix_plex_various_artists_split_event_repair",
            ),
        ),
    ):
        for suffix in ("delete_guard", "update_guard", "insert_guard"):
            op.execute(f"DROP TRIGGER IF EXISTS {table}_{suffix}")
        for index in indexes:
            op.drop_index(index, table_name=table)
        op.drop_table(table)
