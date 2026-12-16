"""Round-trip the leveling authority schema and exercise durable one-use plans."""

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database, create_session_factory


def test_audio_leveling_authority_round_trips_on_the_real_chain(tmp_path: Path) -> None:
    database = tmp_path / "leveling.sqlite"
    engine = create_database(database)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    with engine.connect() as connection:
        connection.execute(text("SELECT * FROM audio_leveling_plans")).all()
        connection.execute(text("SELECT * FROM audio_leveling_measurements")).all()
        assert connection.execute(text("SELECT * FROM audio_leveling_album_batches")).all() == []
    engine.dispose()
    command.downgrade(config, "0110_format_conversion")
    with engine.connect() as connection, pytest.raises(DBAPIError, match="no such table"):
        connection.execute(text("SELECT * FROM audio_leveling_plans")).all()
    with engine.connect() as connection, pytest.raises(DBAPIError, match="no such table"):
        connection.execute(text("SELECT * FROM audio_leveling_album_batches")).all()
    engine.dispose()
    command.upgrade(config, "0111_audio_leveling")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT * FROM audio_leveling_plans")).all() == []
        assert connection.execute(text("SELECT * FROM audio_leveling_album_batches")).all() == []
    engine.dispose()


def test_a_leveling_plan_can_only_be_claimed_by_one_run(tmp_path: Path) -> None:
    from beatneat.db.audio_leveling_repository import AudioLevelingStore

    engine = create_database(tmp_path / "leveling.sqlite")
    sessions = create_session_factory(engine)
    store = AudioLevelingStore(sessions)
    document = json.dumps({"count": 1})
    confirmation = store.retain_plan(document)
    assert store.load_plan(confirmation) == document
    assert store.load_plan(confirmation, run_id="a" * 32) == document
    with pytest.raises(ValueError, match="already used"):
        AudioLevelingStore(sessions).load_plan(confirmation, run_id="b" * 32)
    assert AudioLevelingStore(sessions).load_plan(confirmation, run_id="a" * 32) == document
    with engine.begin() as connection, pytest.raises(DBAPIError, match="cannot be rebound"):
        connection.execute(
            text("UPDATE audio_leveling_plans SET claimed_run = :run WHERE confirmation_id = :id"),
            {"run": "b" * 32, "id": confirmation},
        )
    engine.dispose()
