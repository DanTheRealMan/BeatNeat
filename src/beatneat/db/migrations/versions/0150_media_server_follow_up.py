"""Journal media server follow-ups and keep a read-only copy of their ratings and plays.

Revision ID: 0150_media_server_follow_up
Revises: 0140_plugins

0.8.63 (JRiver Media Center and Kodi, phase 1 "Keep up with moves"). It was built on 0.8.61's
0135_video_track_checks; 0.8.63 composed it after 0.8.62's last revision, 0140_plugins (its
number stayed 0150, only ``down_revision`` changed). A kept follow-up refuses a downgrade before
its first step (``refuse_downgrade``, like 0136 and 0140):

* ``media_server_follow_up_events``: one append-only history per follow-up (a batch of changes
  to a media server's library after verified file writes): ``STARTED`` (waiting, with its write
  receipts) -> ``PREVIEWED`` (the exact lines and each entry's values now) -> per entry
  ``ENTRY_BACKUP`` (the values read just before the change, read back from here) and
  ``ENTRY_APPLIED`` / ``ENTRY_REFUSED`` / ``ENTRY_FAILED`` -> ``COMPLETED``; ``STOPPED`` when a
  batch stops or the connection drops (Continue picks up at the first unfinished entry);
  ``UNDO_STARTED`` -> ``ENTRY_UNDONE`` / ``ENTRY_UNDO_SKIPPED`` -> ``UNDONE``; ``CANCELLED``.
* ``media_server_history_copies`` and ``media_server_history_entries``: the daily read-only
  copy of each program's ratings and plays for the mapped folders, used when a live entry is
  already gone. Only the newest copies are kept.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0150_media_server_follow_up"
down_revision = "0140_plugins"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_EVENTS = (
    "'STARTED','PREVIEWED','ENTRY_BACKUP','ENTRY_APPLIED','ENTRY_REFUSED','ENTRY_FAILED',"
    "'STOPPED','COMPLETED','CANCELLED','UNDO_STARTED','ENTRY_UNDONE','ENTRY_UNDO_SKIPPED',"
    "'UNDONE'"
)
_STEPS = ("ENTRY_BACKUP", "ENTRY_APPLIED", "ENTRY_REFUSED", "ENTRY_FAILED")
_UNDO_STEPS = ("ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED")
TRANSITIONS = frozenset(
    {
        ("STARTED", "PREVIEWED"),
        ("STARTED", "CANCELLED"),
        ("PREVIEWED", "PREVIEWED"),
        ("PREVIEWED", "STOPPED"),
        ("PREVIEWED", "COMPLETED"),
        ("PREVIEWED", "CANCELLED"),
        *(("PREVIEWED", step) for step in _STEPS),
        # A refused session token: the entry is read again and backed up again.
        ("ENTRY_BACKUP", "ENTRY_BACKUP"),
        ("ENTRY_BACKUP", "ENTRY_APPLIED"),
        ("ENTRY_BACKUP", "ENTRY_REFUSED"),
        ("ENTRY_BACKUP", "ENTRY_FAILED"),
        ("ENTRY_BACKUP", "STOPPED"),
        *(
            (done, following)
            for done in ("ENTRY_APPLIED", "ENTRY_REFUSED", "ENTRY_FAILED")
            for following in (*_STEPS, "STOPPED", "COMPLETED")
        ),
        *(("STOPPED", following) for following in (*_STEPS, "STOPPED", "COMPLETED")),
        ("STOPPED", "CANCELLED"),
        ("STOPPED", "UNDO_STARTED"),
        ("COMPLETED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDO_STARTED"),
        ("UNDO_STARTED", "UNDONE"),
        *(("UNDO_STARTED", step) for step in _UNDO_STEPS),
        *(
            (done, following)
            for done in _UNDO_STEPS
            for following in (*_UNDO_STEPS, "UNDONE", "UNDO_STARTED")
        ),
    }
)
_TRANSITION_TEXT = ",".join(f"'{before}>{after}'" for before, after in sorted(TRANSITIONS))


def upgrade() -> None:
    op.create_table(
        "media_server_follow_up_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("follow_up_id", sa.String(32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("run_id", sa.String(32), nullable=False),
        sa.Column("server_scope", sa.String(64), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("follow_up_id", "event_index", name="uq_media_server_follow_up_event"),
        sa.CheckConstraint(
            "length(follow_up_id) = 32 AND follow_up_id NOT GLOB '*[^0-9a-f]*' "
            "AND run_id = follow_up_id "
            "AND length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*' "
            f"AND event_index >= 1 AND event_type IN ({_EVENTS}) "
            "AND length(CAST(payload_document AS BLOB)) BETWEEN 2 AND 65536 "
            "AND json_valid(payload_document) AND json_type(payload_document) = 'object' "
            "AND COALESCE(json_type(payload_document, '$.message'), '') = 'text' "
            "AND length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096 "
            "AND COALESCE(json_type(payload_document, '$.details'), 'object') = 'object'",
            name="ck_media_server_follow_up_event",
        ),
    )
    op.create_index(
        "ix_media_server_follow_up_events_scope",
        "media_server_follow_up_events",
        ["server_scope", "event_type", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER media_server_follow_up_events_insert_guard
        BEFORE INSERT ON media_server_follow_up_events
        FOR EACH ROW BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM media_server_follow_up_events
                 WHERE follow_up_id = NEW.follow_up_id), 1)
                THEN RAISE(ABORT, 'media server follow-up event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND (
                NEW.event_type != 'STARTED' OR
                COALESCE(json_extract(NEW.payload_document, '$.details.server'), '')
                    NOT IN ('jriver','kodi')
            ) THEN RAISE(ABORT, 'a media server follow-up needs a valid STARTED event') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
                SELECT 1 FROM media_server_follow_up_events previous
                WHERE previous.follow_up_id = NEW.follow_up_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.server_scope = NEW.server_scope
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITION_TEXT})
            ) THEN RAISE(ABORT, 'Illegal media server follow-up transition') END;
        END
        """  # nosec B608 # only migration-owned event literals are interpolated
    )
    op.execute("""
        CREATE TRIGGER media_server_follow_up_events_update_guard
        BEFORE UPDATE ON media_server_follow_up_events
        BEGIN SELECT RAISE(ABORT, 'media server follow-up events are append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER media_server_follow_up_events_delete_guard
        BEFORE DELETE ON media_server_follow_up_events
        BEGIN SELECT RAISE(ABORT, 'media server follow-up events are append-only'); END
        """)
    op.create_table(
        "media_server_history_copies",
        sa.Column("copy_id", sa.String(32), primary_key=True),
        sa.Column("server", sa.Text(), nullable=False),
        sa.Column("server_scope", sa.String(64), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("entry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint(
            "length(copy_id) = 32 AND copy_id NOT GLOB '*[^0-9a-f]*' "
            "AND server IN ('jriver','kodi') "
            "AND length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*' "
            "AND status IN ('running','completed','stopped','failed') AND entry_count >= 0",
            name="ck_media_server_history_copy",
        ),
    )
    op.create_index(
        "ix_media_server_history_copies_scope",
        "media_server_history_copies",
        ["server_scope", "status", "started_at"],
    )
    op.create_table(
        "media_server_history_entries",
        sa.Column("copy_id", sa.String(32), primary_key=True),
        sa.Column("path_key", sa.Text(), primary_key=True),
        sa.Column("local_path", sa.Text(), nullable=False),
        sa.Column("server_path", sa.Text(), nullable=False),
        sa.Column("entry_key", sa.Text(), nullable=False),
        sa.Column("rating", sa.Float()),
        sa.Column("plays", sa.Integer(), nullable=False),
        sa.Column("last_played", sa.Integer()),
        sa.ForeignKeyConstraint(
            ["copy_id"], ["media_server_history_copies.copy_id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "length(path_key) BETWEEN 1 AND 32767 AND length(local_path) BETWEEN 1 AND 32767 "
            "AND length(server_path) BETWEEN 1 AND 32767 AND length(entry_key) BETWEEN 1 AND 64 "
            "AND (rating IS NULL OR (rating > 0 AND rating <= 10)) AND plays >= 0 "
            "AND (last_played IS NULL OR last_played > 0)",
            name="ck_media_server_history_entry",
        ),
        sqlite_with_rowid=False,
    )


def refuse_downgrade(bind: Connection) -> None:
    """What refuses the downgrade (checked before a downgrade's first step too):

    * a kept follow-up: its journal holds the backups Undo needs;
    * (0.8.63, T1002) a copy of ratings and plays still running or paused while its operation
      run can Continue: the run's checkpoint names that copy, which the downgrade would drop
      (Cancel the copy first, or let it finish).

    Completed and failed copies are not protected: a downgrade discards them, and with them the
    history a carry would take from the copy when a program's own entry is already gone."""

    if bind.execute(sa.text("SELECT 1 FROM media_server_follow_up_events LIMIT 1")).first():
        raise RuntimeError(
            "Downgrading would discard the media server follow-up backups that Undo needs."
        )
    paused = bind.execute(
        sa.text(
            "SELECT 1 FROM media_server_history_copies "
            "WHERE status IN ('running', 'stopped') AND EXISTS ("
            "SELECT 1 FROM operation_runs WHERE operation = 'media_servers.history_copy' "
            "AND status IN ('queued', 'running', 'paused', 'interrupted')) LIMIT 1"
        )
    ).first()
    if paused:
        raise RuntimeError(
            "Downgrading would discard a paused copy of ratings and plays that Continue needs. "
            "Cancel the copy in Activity, or let it finish, first."
        )


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_table("media_server_history_entries")
    op.drop_table("media_server_history_copies")
    op.drop_table("media_server_follow_up_events")
