"""One reviewed playlist addition or Undo, its entries and its read-back."""

from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0212_playlist_additions"
down_revision = "0210_inbox"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLES = (
    "playlist_additions",
    "playlist_addition_targets",
    "playlist_addition_songs",
    "playlist_addition_results",
)


@atomic_step
def upgrade() -> None:
    db = op.get_bind()
    # Not WITHOUT ROWID: there each look for an ID reads the whole plan, which has megabytes for
    # a long playlist, and every added song looks for one. What Activity says of a change stands
    # before the plan, so its rows are read without it.
    db.exec_driver_sql("""
        CREATE TABLE playlist_additions (
            operation_id TEXT NOT NULL PRIMARY KEY CHECK(length(operation_id)=32 AND
                operation_id NOT GLOB '*[^a-f0-9]*'),
            undo_of TEXT REFERENCES playlist_additions(operation_id),
            program TEXT NOT NULL CHECK(program IN
                ('file','kodi','navidrome','plex','jellyfin','emby','jriver')),
            digest TEXT NOT NULL CHECK(length(digest)=64 AND digest NOT GLOB '*[^a-f0-9]*'),
            started INTEGER NOT NULL CHECK(started>0),
            run_id TEXT CHECK(length(run_id)=32 AND run_id NOT GLOB '*[^a-f0-9]*'),
            playlist TEXT NOT NULL CHECK(length(playlist)>0),
            songs INTEGER NOT NULL CHECK(songs>=0),
            already INTEGER NOT NULL CHECK(already>=0),
            unknown INTEGER NOT NULL CHECK(unknown>=0),
            plan BLOB NOT NULL CHECK(length(plan)>0)
        ) STRICT
    """)
    db.exec_driver_sql("""
        CREATE TABLE playlist_addition_targets (
            operation_id TEXT PRIMARY KEY REFERENCES playlist_additions(operation_id),
            playlist_id TEXT NOT NULL CHECK(length(playlist_id)>0),
            identity TEXT NOT NULL
        ) STRICT, WITHOUT ROWID
    """)
    db.exec_driver_sql("""
        CREATE TABLE playlist_addition_songs (
            operation_id TEXT NOT NULL REFERENCES playlist_additions(operation_id),
            position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 9999),
            item_id TEXT NOT NULL CHECK(length(item_id)>0),
            entry_id TEXT NOT NULL CHECK(length(entry_id)>0),
            PRIMARY KEY(operation_id,position),
            UNIQUE(operation_id,entry_id),
            UNIQUE(operation_id,item_id)
        ) STRICT, WITHOUT ROWID
    """)
    db.exec_driver_sql("""
        CREATE TABLE playlist_addition_results (
            operation_id TEXT PRIMARY KEY REFERENCES playlist_additions(operation_id),
            playlist_id TEXT NOT NULL,
            outcome TEXT NOT NULL
                CHECK(outcome IN ('added','undone','unchanged','changed','short')),
            finished INTEGER NOT NULL CHECK(finished>0),
            short_count INTEGER CHECK(short_count>=0),
            CHECK ((outcome='short')=(short_count IS NOT NULL))
        ) STRICT, WITHOUT ROWID
    """)
    db.exec_driver_sql("CREATE INDEX playlist_addition_undo ON playlist_additions(undo_of)")
    db.exec_driver_sql(
        "CREATE INDEX playlist_addition_run ON playlist_additions(run_id) WHERE run_id IS NOT NULL"
    )
    db.exec_driver_sql("""
        CREATE TRIGGER playlist_additions_insert_guard BEFORE INSERT ON playlist_additions
        WHEN EXISTS(SELECT 1 FROM playlist_additions WHERE operation_id=NEW.operation_id)
          OR EXISTS(SELECT 1 FROM playlist_additions WHERE rowid=NEW.rowid)
          OR (NEW.undo_of IS NOT NULL AND (
            NOT EXISTS(SELECT 1 FROM playlist_addition_results r JOIN playlist_additions a
              USING(operation_id) WHERE r.operation_id=NEW.undo_of AND a.program=NEW.program
              AND r.outcome='added')
            OR EXISTS(SELECT 1 FROM playlist_additions a LEFT JOIN playlist_addition_results r
              USING(operation_id) WHERE a.undo_of=NEW.undo_of
              AND (r.outcome IS NULL OR r.outcome='undone'))))
        BEGIN SELECT RAISE(ABORT,'Invalid playlist change'); END
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER playlist_addition_targets_insert_guard
        BEFORE INSERT ON playlist_addition_targets
        WHEN EXISTS(SELECT 1 FROM playlist_addition_targets WHERE operation_id=NEW.operation_id)
          OR NOT EXISTS(SELECT 1 FROM playlist_additions WHERE operation_id=NEW.operation_id
              AND program IN ('plex','emby','jellyfin','jriver'))
          OR EXISTS(SELECT 1 FROM playlist_addition_results WHERE operation_id=NEW.operation_id)
        BEGIN SELECT RAISE(ABORT,'Invalid playlist target'); END
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER playlist_addition_songs_insert_guard BEFORE INSERT ON playlist_addition_songs
        WHEN NOT EXISTS(SELECT 1 FROM playlist_additions WHERE operation_id=NEW.operation_id
              AND undo_of IS NULL)
          OR EXISTS(SELECT 1 FROM playlist_addition_results WHERE operation_id=NEW.operation_id)
          OR NEW.position <> COALESCE((SELECT max(position)+1 FROM playlist_addition_songs
              WHERE operation_id=NEW.operation_id),0)
          OR EXISTS(SELECT 1 FROM playlist_addition_songs WHERE operation_id=NEW.operation_id
              AND entry_id=NEW.entry_id)
          OR EXISTS(SELECT 1 FROM playlist_addition_songs WHERE operation_id=NEW.operation_id
              AND item_id=NEW.item_id)
        BEGIN SELECT RAISE(ABORT,'Invalid playlist entry'); END
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER playlist_addition_results_insert_guard
        BEFORE INSERT ON playlist_addition_results
        WHEN EXISTS(SELECT 1 FROM playlist_addition_results WHERE operation_id=NEW.operation_id)
          OR NOT EXISTS(SELECT 1 FROM playlist_additions WHERE operation_id=NEW.operation_id
              AND (NEW.outcome NOT IN ('undone','short') OR undo_of IS NOT NULL)
              AND (NEW.outcome!='short' OR program='jriver'))
          OR (NEW.outcome='added') <> EXISTS(SELECT 1 FROM playlist_addition_songs
              WHERE operation_id=NEW.operation_id)
          OR (NEW.outcome IN ('added','undone') AND (length(NEW.playlist_id)=0
              OR EXISTS(SELECT 1 FROM playlist_additions a WHERE a.operation_id=NEW.operation_id
                  AND a.program IN ('plex','emby','jellyfin','jriver')
                  AND NOT EXISTS(SELECT 1 FROM playlist_addition_targets t
                      WHERE t.operation_id=NEW.operation_id AND t.playlist_id=NEW.playlist_id))))
        BEGIN SELECT RAISE(ABORT,'Invalid playlist result'); END
    """)
    for table in _TABLES:
        for action in ("update", "delete"):
            db.exec_driver_sql(
                f"CREATE TRIGGER {table}_{action}_guard BEFORE {action} ON {table} "
                "BEGIN SELECT RAISE(ABORT,'Playlist history is permanent'); END"
            )


def refuse_downgrade(bind: Connection) -> None:
    if bind.exec_driver_sql("SELECT 1 FROM playlist_additions LIMIT 1").first():
        raise RuntimeError("An older version would lose the playlist history.")


@atomic_step
def downgrade() -> None:
    db = op.get_bind()
    refuse_downgrade(db)
    for table in reversed(_TABLES):
        db.exec_driver_sql(f"DROP TABLE {table}")
