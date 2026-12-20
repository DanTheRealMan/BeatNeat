"""Keep repeat-removal confirmation and recovery evidence separate.

Revision ID: 0132_plex_playlist_repeats
Revises: 0131_playlist_file_checkpoints
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0132_plex_playlist_repeats"
down_revision = "0131_playlist_file_checkpoints"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_EVENTS = (
    "'STARTED','SCRATCH_CREATED','VERIFY_STEP','SCRATCH_DELETE','VERIFIED',"
    "'VERIFY_FAILED','EDIT_STEP','EDITED','UNDO_STARTED','UNDO_STEP','UNDONE'"
)
_OPEN_REMOVAL = "'STARTED','EDIT_STEP','UNDO_STARTED','UNDO_STEP'"
_TRANSITIONS = (
    "'STARTED>SCRATCH_CREATED','STARTED>VERIFY_FAILED','STARTED>EDIT_STEP','STARTED>UNDO_STARTED',"
    "'SCRATCH_CREATED>VERIFY_STEP','SCRATCH_CREATED>SCRATCH_DELETE',"
    "'SCRATCH_CREATED>VERIFY_FAILED','VERIFY_STEP>VERIFY_FAILED',"
    "'VERIFY_STEP>VERIFY_STEP','VERIFY_STEP>SCRATCH_DELETE',"
    "'SCRATCH_DELETE>VERIFIED','SCRATCH_DELETE>VERIFY_FAILED',"
    "'EDIT_STEP>EDIT_STEP','EDIT_STEP>EDITED','EDIT_STEP>UNDO_STARTED',"
    "'EDITED>UNDO_STARTED','UNDO_STARTED>UNDO_STEP','UNDO_STARTED>UNDONE',"
    "'UNDO_STEP>UNDO_STEP','UNDO_STEP>UNDONE'"
)


def upgrade() -> None:
    op.create_table(
        "plex_playlist_repeat_confirmations",
        sa.Column("kind", sa.Text(), primary_key=True),
        sa.Column("server_scope", sa.Text(), primary_key=True),
        sa.Column("playlist_key", sa.Text(), primary_key=True),
        sa.Column("confirmation_id", sa.Text(), nullable=False, unique=True),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('remove','verify') AND length(server_scope) = 64 "
            "AND server_scope NOT GLOB '*[^0-9a-f]*' "
            "AND length(playlist_key) BETWEEN 1 AND 20 AND playlist_key NOT GLOB '*[^0-9]*' "
            "AND substr(playlist_key, 1, 1) != '0' "
            "AND length(confirmation_id) = 97 AND substr(confirmation_id, 33, 1) = '.' "
            "AND substr(confirmation_id, 1, 32) NOT GLOB '*[^0-9a-f]*' "
            "AND substr(confirmation_id, 34, 64) NOT GLOB '*[^0-9a-f]*' AND expires_at > 0",
            name="ck_plex_playlist_repeat_confirmation",
        ),
    )
    op.create_table(
        "plex_playlist_repeat_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("edit_id", sa.String(32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("run_id", sa.String(32), nullable=False),
        sa.Column("server_scope", sa.String(64), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("edit_id", "event_index", name="uq_plex_playlist_repeat_event"),
        sa.CheckConstraint(
            "length(edit_id) = 32 AND edit_id NOT GLOB '*[^0-9a-f]*' AND run_id = edit_id "
            "AND length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*' "
            f"AND event_index >= 1 AND event_type IN ({_EVENTS}) "
            "AND length(CAST(payload_document AS BLOB)) BETWEEN 2 AND 65536 "
            "AND json_valid(payload_document) AND json_type(payload_document) = 'object' "
            "AND COALESCE(json_type(payload_document, '$.message'), '') = 'text' "
            "AND length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096 "
            "AND COALESCE(json_type(payload_document, '$.details'), 'object') = 'object'",
            name="ck_plex_playlist_repeat_event",
        ),
    )
    op.create_index(
        "ix_plex_playlist_repeat_events_scope",
        "plex_playlist_repeat_events",
        ["server_scope", "event_type", "sequence"],
    )
    op.execute(
        f"""
        CREATE TRIGGER plex_playlist_repeat_events_insert_guard
        BEFORE INSERT ON plex_playlist_repeat_events
        FOR EACH ROW BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM plex_playlist_repeat_events
                 WHERE edit_id = NEW.edit_id), 1)
                THEN RAISE(ABORT, 'Plex repeat event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND (
                NEW.event_type != 'STARTED' OR
                COALESCE(json_extract(NEW.payload_document, '$.details.kind'), '')
                    NOT IN ('remove','verify')
            ) THEN RAISE(ABORT, 'Plex repeat history needs a valid STARTED event') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
                SELECT 1 FROM plex_playlist_repeat_events previous
                WHERE previous.edit_id = NEW.edit_id AND previous.event_index = NEW.event_index - 1
                  AND previous.server_scope = NEW.server_scope
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS})
            ) THEN RAISE(ABORT, 'Illegal Plex repeat transition') END;
            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS (
                SELECT 1 FROM plex_playlist_repeat_events start
                WHERE start.edit_id = NEW.edit_id AND start.event_index = 1
                  AND (
                    (json_extract(start.payload_document, '$.details.kind') = 'verify') !=
                    (NEW.event_type IN (
                        'SCRATCH_CREATED','VERIFY_STEP','SCRATCH_DELETE','VERIFIED','VERIFY_FAILED'
                    ))
                  )
            ) THEN RAISE(ABORT, 'Plex repeat event does not match the approved action') END;
            SELECT CASE WHEN (
                NEW.event_type = 'UNDO_STARTED' OR (
                    NEW.event_type = 'STARTED'
                    AND json_extract(NEW.payload_document, '$.details.kind') = 'remove'
                )
            ) AND EXISTS (
                SELECT 1 FROM plex_playlist_repeat_events current
                JOIN plex_playlist_repeat_events start
                  ON start.edit_id = current.edit_id AND start.event_index = 1
                WHERE current.server_scope = NEW.server_scope AND current.edit_id != NEW.edit_id
                  AND json_extract(start.payload_document, '$.details.kind') = 'remove'
                  AND current.event_type IN ({_OPEN_REMOVAL}) AND NOT EXISTS (
                    SELECT 1 FROM plex_playlist_repeat_events newer
                    WHERE newer.edit_id = current.edit_id
                      AND newer.event_index > current.event_index
                  )
            ) THEN RAISE(ABORT, 'Resolve another Plex repeat change on this server first') END;
        END
        """  # nosec B608 # only migration-owned event literals are interpolated
    )
    op.execute("""
        CREATE TRIGGER plex_playlist_repeat_events_update_guard
        BEFORE UPDATE ON plex_playlist_repeat_events
        BEGIN SELECT RAISE(ABORT, 'Plex repeat events are append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER plex_playlist_repeat_events_delete_guard
        BEFORE DELETE ON plex_playlist_repeat_events
        BEGIN SELECT RAISE(ABORT, 'Plex repeat events are append-only'); END
        """)


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM plex_playlist_repeat_events LIMIT 1")).first():
        raise RuntimeError(
            "Downgrading would discard Plex repeat verification or restoration evidence."
        )
    op.drop_table("plex_playlist_repeat_events")
    op.drop_table("plex_playlist_repeat_confirmations")
