"""An interrupted schema step can be retried from its actual predecessor."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Engine
from tests.migration_head import HEAD_REVISION, migration_scripts

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.db.required_triggers import required_trigger_names

_STEPS = [
    (step.down_revision, step.revision)
    for step in migration_scripts().iterate_revisions(
        "0186_album_cover_groups", "0176_review_release_projection"
    )
]


class _Interrupted(RuntimeError):
    pass


@pytest.mark.real_migrations
@pytest.mark.parametrize(("previous", "revision"), _STEPS, ids=[step[1] for step in _STEPS])
@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_each_schema_step_restarts_after_its_first_write(
    current_schema_template: Path, tmp_path: Path, previous: str, revision: str, direction: str
) -> None:
    path = tmp_path / "interrupted.sqlite3"
    source = sqlite_library.connect(current_schema_template)
    target = sqlite_library.connect(path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    upgrading = direction == "upgrade"
    command.downgrade(config, previous if upgrading else revision)
    run = command.upgrade if upgrading else command.downgrade
    destination = revision if upgrading else previous

    def interrupt(_connection, _cursor, statement, *_rest):
        sql = statement.lstrip().upper()
        if sql.startswith(("CREATE ", "ALTER ", "DROP ", "INSERT ", "UPDATE ", "DELETE ")):
            raise _Interrupted

    event.listen(Engine, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(_Interrupted):
            run(config, destination)
    finally:
        event.remove(Engine, "after_cursor_execute", interrupt)
    run(config, destination)
    engine = create_database(path)
    try:
        with engine.connect() as db:
            assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == (
                HEAD_REVISION
            )
            assert db.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            names = db.exec_driver_sql("SELECT name FROM sqlite_schema WHERE type='trigger'")
            assert set(names.scalars()) == required_trigger_names()
    finally:
        engine.dispose()
