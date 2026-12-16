"""Claude review of T1059 (0.8.67): the 0181 upgrade is stopped, then the program starts again."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Engine
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database


@pytest.mark.real_migrations
@pytest.mark.parametrize(
    "stop_after",
    [
        "CREATE TABLE pending_file_recovery",
        "CREATE TRIGGER pending_artwork_insert",
        "RELEASE SAVEPOINT",  # every step is done, the new revision is not written yet
    ],
)
def test_an_upgrade_that_was_stopped_can_start_again(tmp_path, stop_after):
    """Interrupt 0181 itself, then restart the upgrade through the current head."""
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.downgrade(config, "0180_album_cover_file_events")

    def stop(_connection, _cursor, statement, *_rest):
        if statement.strip().startswith(stop_after):
            raise KeyboardInterrupt("the PC lost power")

    event.listen(Engine, "after_cursor_execute", stop)
    try:
        with pytest.raises((KeyboardInterrupt, Exception)):  # the clean-up fails as well
            create_database(database)
    finally:
        event.remove(Engine, "after_cursor_execute", stop)

    engine = create_database(database)
    try:
        with engine.connect() as connection:
            version = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
        assert version == migration_scripts().get_current_head()
    finally:
        engine.dispose()
