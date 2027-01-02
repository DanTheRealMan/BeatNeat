"""Remember a music folder that moved: what was compared, what was taken over, and its Undo."""

from __future__ import annotations

from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0209_moved_music_folders"
down_revision = "0206_plex_field_locks"
branch_labels = None
depends_on = None
# The new tables start empty and refer only to each other. The path history keeps every row and
# has no foreign keys in either direction.
FOREIGN_KEY_CHECK_AFTER = False

_HISTORY = "inventory_path_history"
_REASONS = "reason IN ('apply','filename_rename','artwork','superseded_row','backfill'"


def _history_reasons(old: str, new: str) -> None:
    """SQLite cannot alter a CHECK in place. Every row, index and guard stays as it is."""

    db = op.get_bind()
    sql = db.exec_driver_sql(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (_HISTORY,)
    ).scalar_one()
    extra = (
        db.exec_driver_sql(
            "SELECT sql FROM sqlite_schema WHERE tbl_name=? AND type IN ('index','trigger') "
            "AND sql IS NOT NULL",
            (_HISTORY,),
        )
        .scalars()
        .all()
    )
    if sql.count(old) != 1 or not all(
        any(f"{_HISTORY}_{action}_guard" in item for item in extra)
        for action in ("update", "delete")
    ):
        raise RuntimeError("Unexpected path history.")
    create = f"CREATE TABLE {_HISTORY}_next " + sql[sql.index("(") :]
    db.exec_driver_sql(create.replace(old, new))
    db.exec_driver_sql(f"INSERT INTO {_HISTORY}_next SELECT * FROM {_HISTORY}")  # nosec B608
    db.exec_driver_sql(f"DROP TABLE {_HISTORY}")
    db.exec_driver_sql(f"ALTER TABLE {_HISTORY}_next RENAME TO {_HISTORY}")
    for statement in extra:
        db.exec_driver_sql(statement)


@atomic_step
def upgrade() -> None:
    db = op.get_bind()
    _history_reasons(_REASONS + ")", _REASONS + ",'folder_moved')")
    db.exec_driver_sql("""
        CREATE TABLE music_folder_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(id>0),
            move_id TEXT NOT NULL UNIQUE CHECK(
                length(move_id)=32 AND move_id NOT GLOB '*[^0-9a-f]*'),
            old_root TEXT NOT NULL CHECK(length(old_root) BETWEEN 1 AND 32767),
            new_root TEXT NOT NULL CHECK(length(new_root) BETWEEN 1 AND 32767),
            old_key TEXT NOT NULL CHECK(length(old_key) BETWEEN 1 AND 32767),
            new_key TEXT NOT NULL CHECK(length(new_key) BETWEEN 1 AND 32767),
            state TEXT NOT NULL CHECK(state IN ('comparing','compared','taken','undone')),
            created_at TEXT NOT NULL CHECK(length(created_at) BETWEEN 10 AND 40),
            compared_at TEXT CHECK(length(compared_at) BETWEEN 10 AND 40),
            taken_at TEXT CHECK(length(taken_at) BETWEEN 10 AND 40),
            undone_at TEXT CHECK(length(undone_at) BETWEEN 10 AND 40),
            document TEXT NOT NULL CHECK(json_valid(document) AND json_type(document)='object'),
            CHECK(old_key<>new_key),
            CHECK((state IN ('taken','undone'))=(taken_at IS NOT NULL)),
            CHECK((state='undone')=(undone_at IS NOT NULL))
        ) STRICT
    """)
    db.exec_driver_sql("CREATE INDEX ix_music_folder_moves_state ON music_folder_moves(state,id)")
    db.exec_driver_sql("""
        CREATE TABLE music_folder_move_songs (
            move INTEGER NOT NULL REFERENCES music_folder_moves(id) ON DELETE CASCADE,
            inventory_record_id INTEGER NOT NULL CHECK(inventory_record_id>0),
            old_path TEXT NOT NULL CHECK(length(old_path) BETWEEN 1 AND 32767),
            old_key TEXT NOT NULL CHECK(length(old_key) BETWEEN 1 AND 32767),
            old_size INTEGER NOT NULL CHECK(old_size>=0),
            old_time INTEGER NOT NULL,
            new_path TEXT CHECK(length(new_path) BETWEEN 1 AND 32767),
            new_key TEXT CHECK(length(new_key) BETWEEN 1 AND 32767),
            new_size INTEGER CHECK(new_size>=0),
            new_time INTEGER,
            sha256 TEXT CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
            outcome TEXT NOT NULL CHECK(outcome IN
                ('waiting','same','unproven','changed','missing','claimed','record')),
            proof TEXT CHECK(proof IN ('bytes','sound')),
            reason TEXT CHECK(length(reason) BETWEEN 1 AND 500),
            taken INTEGER NOT NULL DEFAULT 0 CHECK(taken IN (0,1)),
            occupant INTEGER CHECK(occupant>0),
            before_document TEXT CHECK(
                before_document IS NULL OR json_type(before_document)='object'),
            PRIMARY KEY(move,inventory_record_id),
            CHECK((outcome='same')=(proof IS NOT NULL)),
            CHECK((new_path IS NULL)=(new_key IS NULL)),
            CHECK((new_size IS NULL)=(new_time IS NULL)),
            CHECK(taken=0 OR (new_key IS NOT NULL AND outcome IN ('same','record')))
        ) STRICT, WITHOUT ROWID
    """)
    db.exec_driver_sql(
        "CREATE INDEX ix_music_folder_move_songs_outcome "
        "ON music_folder_move_songs(move,outcome,inventory_record_id)"
    )
    db.exec_driver_sql(
        "CREATE INDEX ix_music_folder_move_songs_old ON music_folder_move_songs(old_key) "
        "WHERE taken=1"
    )
    db.exec_driver_sql(
        "CREATE INDEX ix_music_folder_move_songs_new ON music_folder_move_songs(new_key) "
        "WHERE taken=1"
    )
    # A comparison may be made again or dropped. What was taken over is history: it only ever
    # becomes undone, once.
    db.exec_driver_sql("""
        CREATE TRIGGER music_folder_moves_update_guard BEFORE UPDATE ON music_folder_moves
        WHEN OLD.state='undone' OR (OLD.state='taken' AND NOT (
            NEW.state='undone' AND NEW.id=OLD.id AND NEW.move_id=OLD.move_id
            AND NEW.old_root=OLD.old_root AND NEW.new_root=OLD.new_root
            AND NEW.old_key=OLD.old_key AND NEW.new_key=OLD.new_key
            AND NEW.created_at=OLD.created_at AND NEW.taken_at=OLD.taken_at
            AND NEW.document=OLD.document))
        BEGIN SELECT RAISE(ABORT,'A folder that was taken over is history'); END
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER music_folder_moves_delete_guard BEFORE DELETE ON music_folder_moves
        WHEN OLD.state IN ('taken','undone')
        BEGIN SELECT RAISE(ABORT,'A folder that was taken over is history'); END
    """)
    for action, row in (("insert", "NEW"), ("update", "OLD"), ("delete", "OLD")):
        db.exec_driver_sql(
            f"CREATE TRIGGER music_folder_move_songs_{action}_guard "  # nosec B608 - fixed names
            f"BEFORE {action} ON music_folder_move_songs "
            f"WHEN EXISTS(SELECT 1 FROM music_folder_moves WHERE id={row}.move "
            "AND state IN ('taken','undone')) "
            "BEGIN SELECT RAISE(ABORT,'A folder that was taken over is history'); END"
        )


def refuse_downgrade(bind: Connection) -> None:
    if bind.exec_driver_sql(
        "SELECT 1 FROM music_folder_moves WHERE state IN ('taken','undone') "
        "UNION ALL SELECT 1 FROM inventory_path_history WHERE reason='folder_moved' LIMIT 1"
    ).first():
        raise RuntimeError("An older version would lose where a music folder moved to.")


@atomic_step
def downgrade() -> None:
    db = op.get_bind()
    refuse_downgrade(db)
    db.exec_driver_sql("DROP TABLE music_folder_move_songs")
    db.exec_driver_sql("DROP TABLE music_folder_moves")
    _history_reasons(_REASONS + ",'folder_moved')", _REASONS + ")")
