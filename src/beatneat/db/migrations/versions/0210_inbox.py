"""Inbox folders: what each one does differently, its permission, and the songs that arrive.

A folder that exists already becomes "prepare only" and keeps its check time as its own choice, so
nothing changes by itself. A standing permission is only ever added to: given, withdrawn, ended.
"""

from __future__ import annotations

import json
import os
from typing import Any

from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0210_inbox"
down_revision = "0209_moved_music_folders"
branch_labels = None
depends_on = None
# The tables are new. Their foreign key joins two of them, and the upgrade fills only the first.
FOREIGN_KEY_CHECK_AFTER = False

_SCHEDULES = ("daily", "hourly", "at_start", "off")


@atomic_step
def upgrade() -> None:
    db = op.get_bind()
    # own: the choices this folder has for itself; a name that is missing means "as for all
    # folders". asked: choices from the window that wait for the person's answer.
    db.exec_driver_sql("""
        CREATE TABLE inbox_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(id>0),
            path_key TEXT NOT NULL UNIQUE CHECK(length(path_key) BETWEEN 1 AND 32767),
            path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 32767),
            own TEXT NOT NULL DEFAULT '{}' CHECK(length(own) BETWEEN 2 AND 65536),
            asked TEXT NOT NULL DEFAULT '{}' CHECK(length(asked) BETWEEN 2 AND 65536)
        ) STRICT
    """)
    db.exec_driver_sql("""
        CREATE TABLE standing_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(id>0),
            owner_kind TEXT NOT NULL CHECK(owner_kind IN ('inbox folder')),
            owner_key TEXT NOT NULL CHECK(length(owner_key) BETWEEN 1 AND 128),
            action TEXT NOT NULL CHECK(action IN ('given','withdrawn','ended')),
            confirmation_id TEXT NOT NULL DEFAULT '',
            choices TEXT NOT NULL DEFAULT '' CHECK(length(choices) <= 262144),
            reason TEXT NOT NULL DEFAULT '' CHECK(length(reason) <= 64),
            created INTEGER NOT NULL DEFAULT (CAST(strftime('%s','now') AS INTEGER)),
            CHECK(
                (action='given' AND length(confirmation_id)=64 AND length(choices)>=2)
                OR (action<>'given' AND confirmation_id='' AND choices='')
            )
        ) STRICT
    """)
    db.exec_driver_sql(
        "CREATE UNIQUE INDEX standing_permissions_once "
        "ON standing_permissions(confirmation_id) WHERE confirmation_id<>''"
    )
    db.exec_driver_sql(
        "CREATE INDEX standing_permissions_owner ON standing_permissions(owner_kind,owner_key,id)"
    )
    db.exec_driver_sql("""
        CREATE TRIGGER standing_permissions_insert_guard BEFORE INSERT ON standing_permissions
        WHEN (NEW.id <> -1 AND NEW.id <= (SELECT max(id) FROM standing_permissions))
          OR (NEW.owner_kind='inbox folder' AND NOT EXISTS(
              SELECT 1 FROM inbox_folders WHERE CAST(id AS TEXT)=NEW.owner_key))
          OR (NEW.action<>'given' AND coalesce((
              SELECT action FROM standing_permissions
              WHERE owner_kind=NEW.owner_kind AND owner_key=NEW.owner_key
              ORDER BY id DESC LIMIT 1),'')<>'given')
        BEGIN SELECT RAISE(ABORT,'Invalid standing permission'); END
    """)
    for action in ("update", "delete"):
        db.exec_driver_sql(
            f"CREATE TRIGGER standing_permissions_{action}_guard "
            f"BEFORE {action} ON standing_permissions "
            "BEGIN SELECT RAISE(ABORT,'Permission history is permanent'); END"
        )
    db.exec_driver_sql("""
        CREATE TABLE inbox_arrivals (
            id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(id>0),
            folder INTEGER NOT NULL REFERENCES inbox_folders(id),
            path_key TEXT NOT NULL CHECK(length(path_key) BETWEEN 1 AND 32767),
            path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 32767),
            size_bytes INTEGER NOT NULL CHECK(size_bytes>=0),
            modified_time_ns INTEGER NOT NULL,
            step TEXT NOT NULL
                CHECK(length(step) BETWEEN 1 AND 64 AND step NOT GLOB '*[^a-z0-9_]*'),
            state TEXT NOT NULL CHECK(state IN ('arriving','working','waits','filed',
                                                'removed_as_copy','undone','left')),
            reason TEXT NOT NULL DEFAULT ''
                CHECK(length(reason)<=64 AND reason NOT GLOB '*[^a-z0-9_]*'),
            run_id TEXT NOT NULL DEFAULT '' CHECK(length(run_id)<=128),
            library_path TEXT NOT NULL DEFAULT '' CHECK(length(library_path)<=32767),
            landed INTEGER NOT NULL,
            changed INTEGER NOT NULL
        ) STRICT
    """)
    # One place in the folder holds one song on its way. Those that left it stay as history.
    db.exec_driver_sql(
        "CREATE UNIQUE INDEX inbox_arrivals_here ON inbox_arrivals(path_key) "
        "WHERE state NOT IN ('filed','removed_as_copy')"
    )
    db.exec_driver_sql("CREATE INDEX inbox_arrivals_path ON inbox_arrivals(path_key,id)")
    db.exec_driver_sql("CREATE INDEX inbox_arrivals_state ON inbox_arrivals(state,id)")
    db.exec_driver_sql(
        "CREATE INDEX inbox_arrivals_folder_state ON inbox_arrivals(folder,state,id)"
    )
    # How many songs are at each step is read from this index alone.
    db.exec_driver_sql(
        "CREATE INDEX inbox_arrivals_folder_step ON inbox_arrivals(folder,state,step)"
    )
    db.exec_driver_sql("CREATE INDEX inbox_arrivals_folder_day ON inbox_arrivals(folder,landed)")
    _keep_existing_folders(db)


def _keep_existing_folders(db: Connection) -> None:
    row = db.exec_driver_sql("SELECT value FROM app_settings WHERE key='user-settings-v1'").first()
    try:
        saved: Any = json.loads(row[0]) if row is not None else {}
    except (TypeError, ValueError, RecursionError):
        saved = {}
    folders = saved.get("intake_folders") if isinstance(saved, dict) else None
    if not isinstance(folders, list):
        return
    schedule, clock = saved.get("intake_check_schedule"), saved.get("intake_check_time")
    own = json.dumps(
        {
            "check_schedule": schedule if schedule in _SCHEDULES else "daily",
            "check_time": clock if isinstance(clock, str) and len(clock) == 5 else "03:00",
            "mode": "prepare_only",
        },
        separators=(",", ":"),
    )
    for folder in folders:
        if isinstance(folder, str) and folder.strip():
            path = os.path.expanduser(folder.strip())
            db.exec_driver_sql(
                "INSERT OR IGNORE INTO inbox_folders (path_key,path,own) VALUES (?,?,?)",
                (os.path.normcase(os.path.abspath(path)), path, own),
            )


def refuse_downgrade(bind: Connection) -> None:
    if bind.exec_driver_sql("SELECT 1 FROM standing_permissions LIMIT 1").first():
        raise RuntimeError("An older version would lose the history of the Inbox permissions.")
    # Above all "undone": without that mark the next check would take the song again.
    if bind.exec_driver_sql(
        "SELECT 1 FROM inbox_arrivals WHERE state IN ('filed','removed_as_copy','undone') LIMIT 1"
    ).first():
        raise RuntimeError("An older version would lose what became of the songs of an Inbox.")


@atomic_step
def downgrade() -> None:
    db = op.get_bind()
    refuse_downgrade(db)
    db.exec_driver_sql("DROP TABLE inbox_arrivals")
    db.exec_driver_sql("DROP TABLE standing_permissions")
    db.exec_driver_sql("DROP TABLE inbox_folders")
