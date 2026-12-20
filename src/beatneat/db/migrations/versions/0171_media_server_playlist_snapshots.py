"""Keep each JRiver playlist's full order before MP3 Cleaner changes it.

Revision ID: 0171_media_server_playlist_snapshots
Revises: 0170_track_measurements

0.8.64 (JRiver phase 2; built as 0162 on 0.8.63's head and renumbered above 0.8.64's 0170 at
the integration):

* ``media_server_playlist_snapshots``: one row per static JRiver playlist a follow-up changes,
  holding the playlist's full ordered list of entry keys read just before the change (and read
  back from here before the change is sent), so Undo rebuilds the playlist exactly. A follow-up
  event names the snapshot by its id and digest; the list itself is too long for an event.
  Append-only: triggers refuse an update or a delete.
* ``media_server_history_copies.library_identity`` (T1018): the JRiver library a daily copy of
  ratings and plays was taken in (its name and path), so a removed copy's carry never takes
  history from a copy of another library with the same name. Empty for older copies.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0171_media_server_playlist_snapshots"
down_revision = "0170_track_measurements"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

# A playlist holds at most 200,000 entries; its key list stays under 4 MiB as JSON.
MAX_KEYS = 200_000
MAX_DOCUMENT_BYTES = 4_194_304


def upgrade() -> None:
    op.add_column("media_server_history_copies", sa.Column("library_identity", sa.Text()))
    op.create_table(
        "media_server_playlist_snapshots",
        sa.Column("snapshot_id", sa.String(32), primary_key=True),
        sa.Column("follow_up_id", sa.String(32), nullable=False),
        sa.Column("server_scope", sa.String(64), nullable=False),
        sa.Column("playlist_id", sa.Integer(), nullable=False),
        sa.Column("playlist_name", sa.Text(), nullable=False),
        sa.Column("key_count", sa.Integer(), nullable=False),
        sa.Column("keys_sha256", sa.String(64), nullable=False),
        sa.Column("keys_document", sa.Text(), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(snapshot_id) = 32 AND snapshot_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(follow_up_id) = 32 AND follow_up_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*' "
            "AND playlist_id >= 0 AND length(playlist_name) <= 1024 "
            f"AND key_count BETWEEN 0 AND {MAX_KEYS} "
            "AND length(keys_sha256) = 64 AND keys_sha256 NOT GLOB '*[^0-9a-f]*' "
            f"AND length(CAST(keys_document AS BLOB)) BETWEEN 2 AND {MAX_DOCUMENT_BYTES} "
            "AND json_valid(keys_document) AND json_type(keys_document) = 'array' "
            "AND json_array_length(keys_document) = key_count",
            name="ck_media_server_playlist_snapshot",
        ),
    )
    op.create_index(
        "ix_media_server_playlist_snapshots_follow_up",
        "media_server_playlist_snapshots",
        ["follow_up_id", "playlist_id"],
    )
    op.execute("""
        CREATE TRIGGER media_server_playlist_snapshots_update_guard
        BEFORE UPDATE ON media_server_playlist_snapshots
        BEGIN SELECT RAISE(ABORT, 'media server playlist snapshots are append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER media_server_playlist_snapshots_delete_guard
        BEFORE DELETE ON media_server_playlist_snapshots
        BEGIN SELECT RAISE(ABORT, 'media server playlist snapshots are append-only'); END
        """)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM media_server_playlist_snapshots LIMIT 1")).first():
        raise RuntimeError("Downgrading would discard the JRiver playlist orders that Undo needs.")
    op.execute("DROP TRIGGER IF EXISTS media_server_playlist_snapshots_update_guard")
    op.execute("DROP TRIGGER IF EXISTS media_server_playlist_snapshots_delete_guard")
    op.drop_index(
        "ix_media_server_playlist_snapshots_follow_up",
        table_name="media_server_playlist_snapshots",
    )
    op.drop_table("media_server_playlist_snapshots")
    op.drop_column("media_server_history_copies", "library_identity")
