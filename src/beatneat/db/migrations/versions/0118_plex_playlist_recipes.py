"""Save Plex playlist recipes and journal the exact playlist changes they authorize.

Revision ID: 0118_plex_playlist_recipes
Revises: 0117_duplicate_exclusions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0118_plex_playlist_recipes"
down_revision = "0117_duplicate_exclusions"
branch_labels = None
depends_on = None
# Upgrade adds columns and empty tables. It changes no foreign keys on existing rows.
FOREIGN_KEY_CHECK_AFTER = False

_JOURNAL = "plex_playlist_recipe_events"
_EVENTS = "'STARTED','CREATED','EDIT_STEP','EDITED','ABANDONED','UNDO_STARTED','UNDO_STEP','UNDONE'"
_OPEN = "'STARTED','CREATED','EDIT_STEP','UNDO_STARTED','UNDO_STEP'"
_TRANSITIONS = (
    "'STARTED>CREATED','STARTED>EDIT_STEP','STARTED>EDITED','STARTED>ABANDONED',"
    "'CREATED>EDIT_STEP','CREATED>EDITED','CREATED>UNDO_STARTED',"
    "'EDIT_STEP>EDIT_STEP','EDIT_STEP>EDITED','EDIT_STEP>UNDO_STARTED',"
    "'EDITED>UNDO_STARTED','UNDO_STARTED>UNDO_STARTED','UNDO_STARTED>UNDO_STEP',"
    "'UNDO_STARTED>UNDONE','UNDO_STEP>UNDO_STARTED','UNDO_STEP>UNDO_STEP','UNDO_STEP>UNDONE'"
)


def upgrade() -> None:
    op.add_column(
        "inventory_records",
        sa.Column("playlist_audio_ready", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("inventory_records", sa.Column("playlist_bpm", sa.Float()))
    op.add_column("inventory_records", sa.Column("playlist_musical_key", sa.Text()))
    op.add_column("inventory_records", sa.Column("playlist_moods", sa.Text()))
    op.create_index(
        "ix_inventory_playlist_unread",
        "inventory_records",
        ["id"],
        sqlite_where=sa.text("playlist_audio_ready = 0"),
    )
    op.create_index(
        "ix_inventory_playlist_bpm",
        "inventory_records",
        ["playlist_bpm", "id"],
        sqlite_where=sa.text("playlist_audio_ready = 1"),
    )
    op.create_index(
        "ix_inventory_playlist_key",
        "inventory_records",
        ["playlist_musical_key", "id"],
        sqlite_where=sa.text("playlist_audio_ready = 1"),
    )
    op.create_index("ix_inventory_playlist_year", "inventory_records", ["year", "id"])
    op.create_table(
        "plex_playlist_recipes",
        sa.Column("recipe_id", sa.String(32), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_key", sa.Text(), nullable=False, unique=True),
        sa.Column("recipe_document", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(recipe_id) = 32 AND recipe_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(name) BETWEEN 1 AND 120 AND length(name_key) BETWEEN 1 AND 600 "
            "AND length(recipe_document) BETWEEN 2 AND 32768 "
            "AND json_valid(recipe_document) AND json_type(recipe_document) = 'object'",
            name="ck_plex_playlist_recipe_shape",
        ),
    )
    op.create_table(
        "plex_playlist_previews",
        sa.Column(
            "recipe_id",
            sa.String(32),
            sa.ForeignKey("plex_playlist_recipes.recipe_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("confirmation_id", sa.String(97), nullable=False, unique=True),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "length(confirmation_id) = 97 AND expires_at > 0",
            name="ck_plex_playlist_preview_shape",
        ),
    )
    op.create_table(
        _JOURNAL,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("edit_id", sa.String(32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("run_id", sa.String(32), nullable=False),
        sa.Column("server_scope", sa.String(64), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("edit_id", "event_index", name="uq_plex_playlist_recipe_edit_event"),
        sa.CheckConstraint(
            "length(edit_id) = 32 AND edit_id NOT GLOB '*[^0-9a-f]*' AND run_id = edit_id "
            "AND length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*' "
            f"AND event_index >= 1 AND event_type IN ({_EVENTS}) "
            "AND length(CAST(payload_document AS BLOB)) BETWEEN 2 AND 65536 "
            "AND json_valid(payload_document) AND json_type(payload_document) = 'object' "
            "AND COALESCE(json_type(payload_document, '$.message'), '') = 'text' "
            "AND length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096 "
            "AND COALESCE(json_type(payload_document, '$.details'), 'object') = 'object'",
            name="ck_plex_playlist_recipe_event_shape",
        ),
    )
    op.create_index("ix_plex_playlist_recipe_scope", _JOURNAL, ["server_scope", "sequence"])
    op.execute(
        f"""
        CREATE TRIGGER plex_playlist_recipe_events_insert_guard
        BEFORE INSERT ON plex_playlist_recipe_events
        FOR EACH ROW BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM plex_playlist_recipe_events
                 WHERE edit_id = NEW.edit_id), 1)
                THEN RAISE(ABORT, 'Plex playlist event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, 'Plex playlist edit must begin with STARTED') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
                SELECT 1 FROM plex_playlist_recipe_events previous
                WHERE previous.edit_id = NEW.edit_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.server_scope = NEW.server_scope
                  AND previous.event_type || '>' || NEW.event_type IN ({_TRANSITIONS})
            ) THEN RAISE(ABORT, 'Illegal Plex playlist transition') END;
            SELECT CASE WHEN NEW.event_type IN ('STARTED','UNDO_STARTED') AND EXISTS (
                SELECT 1 FROM plex_playlist_recipe_events current
                WHERE current.server_scope = NEW.server_scope
                  AND current.edit_id != NEW.edit_id
                  AND current.event_type IN ({_OPEN})
                  AND NOT EXISTS (
                      SELECT 1 FROM plex_playlist_recipe_events newer
                      WHERE newer.edit_id = current.edit_id
                        AND newer.event_index > current.event_index
                  )
            ) THEN RAISE(ABORT, 'Resolve another playlist change on this Plex server first') END;
        END
        """  # nosec B608 # only migration-owned state literals are interpolated
    )
    op.execute("""
        CREATE TRIGGER plex_playlist_recipe_events_update_guard
        BEFORE UPDATE ON plex_playlist_recipe_events
        BEGIN SELECT RAISE(ABORT, 'Plex playlist events are append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER plex_playlist_recipe_events_delete_guard
        BEFORE DELETE ON plex_playlist_recipe_events
        BEGIN SELECT RAISE(ABORT, 'Plex playlist events are append-only'); END
        """)


def downgrade() -> None:
    connection = op.get_bind()
    if (
        connection.execute(sa.text("SELECT 1 FROM plex_playlist_recipe_events LIMIT 1")).first()
        or connection.execute(sa.text("SELECT 1 FROM plex_playlist_recipes LIMIT 1")).first()
    ):
        raise RuntimeError(
            "Downgrading would discard Plex playlist recipes or restoration evidence."
        )
    op.drop_table(_JOURNAL)
    op.drop_table("plex_playlist_previews")
    op.drop_table("plex_playlist_recipes")
    for index in (
        "ix_inventory_playlist_unread",
        "ix_inventory_playlist_bpm",
        "ix_inventory_playlist_key",
        "ix_inventory_playlist_year",
    ):
        op.drop_index(index, table_name="inventory_records")
    for column in (
        "playlist_moods",
        "playlist_musical_key",
        "playlist_bpm",
        "playlist_audio_ready",
    ):
        op.drop_column("inventory_records", column)
