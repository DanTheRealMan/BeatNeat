"""Save exact Plex field edits before sending them, then append observations."""

from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0206_plex_field_locks"
down_revision = "0205_long_playlist_files"
branch_labels = None
depends_on = None
# Both tables start empty. The only new foreign key connects them.
FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("""
        CREATE TABLE plex_field_locks (
            id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(id>0),
            operation_id TEXT NOT NULL CHECK(length(operation_id) BETWEEN 1 AND 128),
            owner TEXT NOT NULL DEFAULT '',
            server TEXT NOT NULL CHECK(length(server)>0 AND server <> 'unknown'),
            library TEXT NOT NULL CHECK(length(library)>0),
            kind TEXT NOT NULL CHECK(kind IN ('track','artist','album')),
            item TEXT NOT NULL CHECK(length(item)>0),
            identity TEXT NOT NULL CHECK(length(identity)>0),
            field TEXT NOT NULL CHECK(
                (kind='track' AND field IN ('title','originalTitle','originallyAvailableAt',
                                  'album.title','artist.title','collection','label','genre','mood'))
                OR (kind='artist' AND field IN ('title','titleSort'))
                OR (kind='album' AND field IN ('title','originallyAvailableAt'))
            ),
            before_value TEXT NOT NULL,
            before_lock INTEGER NOT NULL CHECK(before_lock IN (0,1)),
            wanted_value TEXT NOT NULL,
            wanted_lock INTEGER NOT NULL CHECK(wanted_lock IN (0,1)),
            created INTEGER NOT NULL DEFAULT (CAST(strftime('%s','now') AS INTEGER))
        ) STRICT
    """)
    db.exec_driver_sql("CREATE INDEX plex_fields_operation ON plex_field_locks(operation_id)")
    db.exec_driver_sql("CREATE INDEX plex_fields_owner ON plex_field_locks(owner) WHERE owner<>''")
    db.exec_driver_sql(
        "CREATE INDEX plex_fields_latest ON plex_field_locks(server,library,kind,item,field,id)"
    )
    db.exec_driver_sql("""
        CREATE TABLE plex_field_lock_checks (
            id INTEGER NOT NULL REFERENCES plex_field_locks(id),
            phase TEXT NOT NULL CHECK(phase IN ('read','undo','restored')),
            value TEXT NOT NULL,
            locked INTEGER NOT NULL CHECK(locked IN (0,1)),
            observed INTEGER NOT NULL,
            PRIMARY KEY(id,phase)
        ) STRICT, WITHOUT ROWID
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER plex_field_locks_insert_guard BEFORE INSERT ON plex_field_locks
        WHEN NEW.id <> -1 AND NEW.id <= (SELECT max(id) FROM plex_field_locks)
        BEGIN SELECT RAISE(ABORT,'Plex field order'); END
    """)
    db.exec_driver_sql("""
        CREATE TRIGGER plex_field_lock_checks_insert_guard BEFORE INSERT ON plex_field_lock_checks
        WHEN EXISTS(SELECT 1 FROM plex_field_lock_checks WHERE id=NEW.id AND phase=NEW.phase)
          OR NOT EXISTS(SELECT 1 FROM plex_field_locks WHERE id=NEW.id)
          OR (NEW.phase='undo' AND NOT EXISTS(
              SELECT 1 FROM plex_field_locks f JOIN plex_field_lock_checks c ON f.id=c.id
              WHERE f.id=NEW.id AND c.phase='read'
                AND c.value=f.wanted_value AND c.locked=f.wanted_lock
                AND NEW.value=c.value AND NEW.locked=c.locked
                AND NOT EXISTS(SELECT 1 FROM plex_field_locks n WHERE n.server=f.server
                  AND n.library=f.library AND n.kind=f.kind AND n.item=f.item
                  AND n.field=f.field AND n.id>f.id)))
          OR (NEW.phase='restored' AND NOT EXISTS(
              SELECT 1 FROM plex_field_lock_checks WHERE id=NEW.id AND phase='undo'))
        BEGIN SELECT RAISE(ABORT,'Invalid Plex field check'); END
    """)
    for table in ("plex_field_locks", "plex_field_lock_checks"):
        for action in ("update", "delete"):
            db.exec_driver_sql(
                f"CREATE TRIGGER {table}_{action}_guard BEFORE {action} ON {table} "
                "BEGIN SELECT RAISE(ABORT,'Plex field history is permanent'); END"
            )


def refuse_downgrade(bind: Connection) -> None:
    if bind.exec_driver_sql("SELECT 1 FROM plex_field_locks LIMIT 1").first():
        raise RuntimeError("An older version would lose the Plex field history.")


@atomic_step
def downgrade() -> None:
    db = op.get_bind()
    refuse_downgrade(db)
    db.exec_driver_sql("DROP TABLE plex_field_lock_checks")
    db.exec_driver_sql("DROP TABLE plex_field_locks")
