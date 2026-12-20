"""Migration 0160: the covering index of the Genres over time read (round trip, and SQLite
answers the read from the index alone)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session
from tests.migration_head import migration_scripts

from beatneat.application.genre_history.cube import original_statement, read_statement
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES, AnalyticsFilters

pytestmark = pytest.mark.migration_round_trip
_TARGET = "0160_genre_history_index"
_INDEX = "ix_inventory_genre_history"
_ORIGINAL = "ix_candidates_applied_original"


def _index_sql(connection: Connection, name: str = _INDEX) -> str | None:
    found = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
    ).scalar()
    return None if found is None else str(found)


def _plan(session: Session, statement: Any) -> str:
    compiled = statement.compile(
        dialect=session.get_bind().dialect,
        compile_kwargs={"literal_binds": True, "render_postcompile": True},
    )
    return " ".join(
        str(row[-1])
        for row in session.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {compiled}")
    )


def test_the_index_round_trips_and_covers_the_read(tmp_path: Path) -> None:
    path = tmp_path / "genre-history-index.sqlite3"
    engine = create_database(path)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    revision = scripts.get_revision(_TARGET)
    assert revision is not None and isinstance(revision.down_revision, str)
    base = revision.down_revision
    try:
        with engine.begin() as connection:
            created = _index_sql(connection)
            assert created is not None and "genres" in created and "normalized_path" in created
        # The read is answered from the index alone (a covering index scan, no table rows).
        factory = create_session_factory(engine)
        with factory() as session:
            statement = read_statement(
                session, AnalyticsFilters(year_from=1970), DEFAULT_JUNK_GENRES
            )
            tracks = _plan(session, statement)
            original = _plan(session, original_statement())
        assert f"COVERING INDEX {_INDEX}" in tracks, tracks
        assert f"COVERING INDEX {_ORIGINAL}" in original, original
        assert "TEMP B-TREE" not in original, original
        with engine.begin() as connection:
            original_sql = _index_sql(connection, _ORIGINAL)
            assert original_sql is not None and "original_release_date" in original_sql
        engine.dispose()
        command.downgrade(config, base)
        with _plain(path) as connection:
            assert _index_sql(connection) is None
            assert _index_sql(connection, _ORIGINAL) is None
        command.upgrade(config, _TARGET)
        with _plain(path) as connection:
            assert _index_sql(connection) == created
            assert _index_sql(connection, _ORIGINAL) == original_sql
    finally:
        engine.dispose()


def _alembic(path: Path) -> tuple[Config, str]:
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    revision = scripts.get_revision(_TARGET)
    assert revision is not None and isinstance(revision.down_revision, str)
    return config, revision.down_revision


def _execute(path: Path, statement: str) -> None:
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(statement)
    finally:
        engine.dispose()


def _columns(connection: Connection, name: str) -> tuple[str, ...]:
    return tuple(str(row[2]) for row in connection.exec_driver_sql(f'PRAGMA index_info("{name}")'))


def _version(connection: Connection) -> str:
    return str(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar())


_TRACK_COLUMNS = (
    "status",
    "normalized_path",
    "filename",
    "year",
    "date",
    "discovered_at",
    "artist",
    "album_artist",
    "album",
    "genre",
    "genres",
)
_ORIGINAL_COLUMNS = ("status", "inventory_record_id", "original_release_date")


def test_a_retry_completes_after_the_second_index_failed(tmp_path: Path) -> None:
    """SQLite runs each CREATE INDEX on its own (the migration's DDL is not one transaction): when
    the second fails (here its name is taken; in life the sorter can run out of disk), the first
    stays while the database is still at the revision before. The next start must complete."""

    path = tmp_path / "retry.sqlite3"
    create_database(path).dispose()
    config, base = _alembic(path)
    command.downgrade(config, base)
    _execute(path, f"CREATE TABLE {_ORIGINAL} (id INTEGER)")
    with pytest.raises(Exception, match=_ORIGINAL):
        command.upgrade(config, _TARGET)
    with _plain(path) as connection:
        assert _version(connection) == base
    _execute(path, f"DROP TABLE {_ORIGINAL}")
    command.upgrade(config, _TARGET)
    with _plain(path) as connection:
        assert _version(connection) == _TARGET
        assert _columns(connection, _INDEX) == _TRACK_COLUMNS
        assert _columns(connection, _ORIGINAL) == _ORIGINAL_COLUMNS


def test_an_index_of_the_same_name_but_other_columns_is_made_again(tmp_path: Path) -> None:
    path = tmp_path / "other.sqlite3"
    create_database(path).dispose()
    config, base = _alembic(path)
    command.downgrade(config, base)
    _execute(path, f"CREATE INDEX {_INDEX} ON inventory_records (status)")
    _execute(
        path,
        f"CREATE INDEX {_ORIGINAL} ON identification_candidates "
        "(status, inventory_record_id, original_release_date)",
    )
    command.upgrade(config, _TARGET)
    with _plain(path) as connection:
        assert _version(connection) == _TARGET
        assert _columns(connection, _INDEX) == _TRACK_COLUMNS
        # An index that already matches is kept as it is.
        assert _columns(connection, _ORIGINAL) == _ORIGINAL_COLUMNS


def test_the_upgrade_gives_the_database_an_identity_of_its_own(tmp_path: Path) -> None:
    path = tmp_path / "identity.sqlite3"
    create_database(path).dispose()
    config, base = _alembic(path)
    command.downgrade(config, base)
    command.upgrade(config, _TARGET)
    with _plain(path) as connection:
        first = _identity(connection)
    command.downgrade(config, base)
    with _plain(path) as connection:
        assert _identity(connection) is None
    command.upgrade(config, _TARGET)
    with _plain(path) as connection:
        second = _identity(connection)
    assert first is not None and second is not None and first != second


def _identity(connection: Connection) -> str | None:
    found = connection.exec_driver_sql(
        "SELECT value FROM app_settings WHERE key = 'database-identity-v1'"
    ).scalar()
    return None if found is None else str(found)


@contextmanager
def _plain(path: Path) -> Iterator[Connection]:
    """A plain connection to the file (no migration on open)."""

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()
