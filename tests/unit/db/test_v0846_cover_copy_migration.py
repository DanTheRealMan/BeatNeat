"""Round-trip sibling copy authority without changing the existing companion journal."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

_REVISION = "0112_cover_companion_copies"
_PREVIOUS = "0111_audio_leveling"


def test_cover_copy_schema_round_trip_restores_the_previous_journal_guard(tmp_path: Path) -> None:
    database = tmp_path / "cover-copy.sqlite"
    engine = create_database(database)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    guard_sql = text(
        "SELECT sql FROM sqlite_master WHERE name = 'companion_creation_events_insert_guard'"
    )
    with engine.connect() as connection:
        assert "cover_companion_copy_authorizations" in connection.execute(guard_sql).scalar_one()
        assert (
            connection.execute(text("SELECT * FROM cover_companion_copy_authorizations")).all()
            == []
        )
    engine.dispose()
    command.downgrade(config, _PREVIOUS)
    with engine.connect() as connection:
        assert (
            "cover_companion_copy_authorizations" not in connection.execute(guard_sql).scalar_one()
        )
        with pytest.raises(DBAPIError, match="no such table"):
            connection.execute(text("SELECT * FROM cover_companion_copy_authorizations"))
        assert connection.execute(text("SELECT * FROM companion_creation_events")).all() == []
    engine.dispose()
    command.upgrade(config, _REVISION)
    with engine.connect() as connection:
        assert "cover_companion_copy_authorizations" in connection.execute(guard_sql).scalar_one()
        assert (
            connection.execute(text("SELECT * FROM cover_companion_copy_authorizations")).all()
            == []
        )
    engine.dispose()
