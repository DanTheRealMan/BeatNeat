from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from tests.integration.test_review_repository import _inspected_file
from tests.migration_head import migration_scripts

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_spelling_index import (
    ARTIST_INDEX,
    rebuild_mismatched_spelling_indexes,
    register_spelling_index_functions,
)
from beatneat.domain.artist_names import artist_spelling_key

pytestmark = pytest.mark.migration_round_trip


def test_review_spelling_search_indexes_cover_the_inventory(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    engine.dispose()
    with closing(sqlite_library.connect(database)) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='index' "
                "AND name LIKE 'ix_review_spelling_%'"
            )
        }
    assert indexes == {
        "ix_review_spelling_artist",
        "ix_review_spelling_album_artist",
        "ix_review_spelling_artist_loose",
        "ix_review_spelling_album_artist_loose",
        "ix_review_spelling_album",
    }


def test_index_upgrade_and_downgrade_preserve_inventory(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(config, "0173_review_choice_snapshots")
    # Open with the current engine after the explicit upgrade. Exercise downgrade against
    # nonempty current inventory and ensure the exact evidence survives both transitions.
    command.upgrade(config, "0174_review_spelling_index")
    engine = create_database(database)
    try:
        _inspected_file(create_session_factory(engine), tmp_path / "Sample.mp3")
        key = artist_spelling_key("Current artist")
        indexed = text(ARTIST_INDEX.grouped_sql())
        with engine.connect() as connection:
            assert connection.execute(indexed, {"key": key}).all() == [("Current artist", 1)]
        engine.dispose()
        command.downgrade(config, "0173_review_choice_snapshots")
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT artist FROM inventory_records").scalar_one()
                == "Current artist"
            )
            assert (
                connection.exec_driver_sql(
                    "SELECT name FROM sqlite_schema WHERE name = 'ix_review_spelling_artist'"
                ).scalar()
                is None
            )
        engine.dispose()
        command.upgrade(config, "0174_review_spelling_index")
        with engine.begin() as connection:
            assert connection.execute(indexed, {"key": key}).all() == [("Current artist", 1)]
            connection.exec_driver_sql("UPDATE inventory_records SET artist='CURRENT ARTIST'")
            assert connection.execute(indexed, {"key": key}).all() == [("CURRENT ARTIST", 1)]
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET status='unavailable'")
            assert connection.execute(indexed, {"key": key}).all() == []
    finally:
        engine.dispose()


def test_a_mismatched_index_is_rebuilt_from_the_inventory(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        _inspected_file(factory, tmp_path / "Several artists.mp3")
        _inspected_file(factory, tmp_path / "Sample.mp3")
        with engine.begin() as connection:
            # The first row has no usable spelling key. A later group still needs a check.
            connection.exec_driver_sql(
                "UPDATE inventory_records SET artist='Act A; Act B' WHERE id=1"
            )
            connection.exec_driver_sql("DROP INDEX ix_review_spelling_artist")
            raw = connection.connection.driver_connection
            raw.create_function(ARTIST_INDEX.function, 1, lambda _value: "old", deterministic=True)
            connection.exec_driver_sql(ARTIST_INDEX.create_sql)
            register_spelling_index_functions(raw)
            assert rebuild_mismatched_spelling_indexes(connection) == (ARTIST_INDEX.name,)
            assert rebuild_mismatched_spelling_indexes(connection) == ()
    finally:
        engine.dispose()
