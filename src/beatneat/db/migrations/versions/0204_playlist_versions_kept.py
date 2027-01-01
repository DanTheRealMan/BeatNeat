"""Let a change end when another program saved its playlist: that version stays.

A program that saves a playlist while BeatNeat changes it leaves a file that is neither the old one
nor BeatNeat's. Before, such a change stayed open for good. Now ``playlist_file_events`` can close
one that stopped for exactly this reason (its closing event says so), and
``playlist_versions_kept`` names the playlist and BeatNeat's copy of its old version for a Rename,
a tag change or a conversion. No playlist is written or removed for it.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0204_playlist_versions_kept"
down_revision = "0203_proven_flac_decodes"
branch_labels = None
depends_on = None
# An empty table and a trigger only. No existing row or reference changes.
FOREIGN_KEY_CHECK_AFTER = False

_GUARD = "playlist_file_events_insert_guard"
_ANCHOR = """            OR (previous.phase = 'UNDO_PREPARED'
"""
# An Undo that ends so leaves the change written; any other change was not made.
_CLOSED = """            OR (previous.phase = 'RECOVERY_REQUIRED'
                AND json_type(NEW.details_document, '$.other_version') = 'true'
                AND NEW.phase = CASE WHEN EXISTS (
                    SELECT 1 FROM playlist_file_events AS written
                    WHERE written.operation_id = NEW.operation_id AND written.phase = 'COMMITTED'
                ) THEN 'UNDO_ABORTED' ELSE 'ABORTED' END)
"""


@atomic_step
def upgrade() -> None:
    _guard(closed=True)
    op.execute("""
CREATE TABLE playlist_versions_kept (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT CHECK(sequence>0),
    operation_id TEXT NOT NULL CHECK(
        length(operation_id)=32 AND operation_id NOT GLOB '*[^0-9a-f]*'),
    path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 32767),
    backup_path TEXT CHECK(length(backup_path) BETWEEN 1 AND 32767),
    kept_at_ns INTEGER NOT NULL CHECK(kept_at_ns>0)
) STRICT
    """)
    op.execute("CREATE INDEX ix_playlist_versions_kept ON playlist_versions_kept(operation_id)")
    # Once for each playlist of a change. An id given by the caller is refused, so REPLACE cannot
    # take a row away either.
    op.execute("""
CREATE TRIGGER playlist_versions_kept_insert_guard BEFORE INSERT ON playlist_versions_kept
WHEN NEW.sequence!=-1 OR EXISTS (
    SELECT 1 FROM playlist_versions_kept k
    WHERE k.operation_id=NEW.operation_id AND k.path=NEW.path
)
BEGIN SELECT RAISE(ABORT,'This playlist is already recorded for the change'); END
    """)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER playlist_versions_kept_{action.lower()}_guard "
            f"BEFORE {action} ON playlist_versions_kept "
            "BEGIN SELECT RAISE(ABORT,'These records are append-only'); END"
        )


def _guard(*, closed: bool) -> None:
    """Create the trigger again, with or without the one more step."""

    connection = op.get_bind()
    sql = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?", (_GUARD,)
    ).scalar_one()
    if sql.count(_ANCHOR) != 1 or sql.count(_CLOSED) != (0 if closed else 1):
        raise RuntimeError(f"Unexpected transaction guard {_GUARD}.")
    connection.exec_driver_sql(f"DROP TRIGGER {_GUARD}")
    connection.exec_driver_sql(
        sql.replace(_ANCHOR, _CLOSED + _ANCHOR) if closed else sql.replace(_CLOSED, "")
    )


def refuse_downgrade(bind: Connection) -> None:
    if (
        inspect(bind).has_table("playlist_versions_kept")
        and bind.exec_driver_sql("SELECT 1 FROM playlist_versions_kept LIMIT 1").first() is not None
    ):
        raise RuntimeError(
            "Downgrade would lose which playlists were left as another program saved them."
        )


@atomic_step
def downgrade() -> None:
    # An entry of the playlist files that ended this way stays: the earlier guard only looks at
    # new events, and both phases are known to it.
    refuse_downgrade(op.get_bind())
    op.execute("DROP TABLE playlist_versions_kept")
    _guard(closed=False)
