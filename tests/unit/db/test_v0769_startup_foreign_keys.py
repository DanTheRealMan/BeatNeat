"""v0.7.69: opening the database runs no foreign-key check unless a migration was applied.

Example (0.7.68): 190 s of a 251 s start opened a 12 GB database, including
two whole-database ``PRAGMA foreign_key_check`` passes (the Alembic environment and
``upgrade_database_to_head``, 29 s each warm) with no migration pending.
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import HEAD_REVISION

import beatneat.db.engine as engine_module
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database


def _trace(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every SQL statement of the application's and the migration's SQLite connections."""

    statements: list[str] = []
    register = engine_module.register_sqlite_validation_functions

    def traced(dbapi_connection: sqlite3.Connection) -> None:
        register(dbapi_connection)
        dbapi_connection.set_trace_callback(statements.append)

    monkeypatch.setattr(engine_module, "register_sqlite_validation_functions", traced)
    return statements


def _checks(statements: list[str]) -> int:
    return sum(statement.casefold() == "pragma foreign_key_check" for statement in statements)


def _downgrade(path: Path, steps: int = 1, *, to: str | None = None) -> None:
    engine = create_database(path)
    try:
        config = Config()
        config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, to or f"-{steps}")
            connection.commit()
    finally:
        engine.dispose()


def _revision(path: Path) -> str:
    with sqlite_library.connect(path) as connection:
        return str(connection.execute("SELECT version_num FROM alembic_version").fetchone()[0])


def test_an_up_to_date_database_opens_without_a_foreign_key_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    statements = _trace(monkeypatch)

    engine = create_database(path)
    engine.dispose()

    assert _checks(statements) == 0
    assert not any("pragma foreign_keys=off" in item.casefold() for item in statements)


def test_the_integrity_flag_checks_an_up_to_date_database_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    statements = _trace(monkeypatch)

    create_database(path, foreign_key_check=True).dispose()

    assert _checks(statements) == 1


@pytest.mark.migration_round_trip
def test_an_applied_migration_is_checked_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    head = _revision(path)
    # 0.8.35: back to 0090, so the start applies 0091 (which changes rows) and the revisions after
    # it (0.8.36: named, not counted, so a later revision that changes no row keeps this true).
    _downgrade(path, to="0090_fingerprint_failures")
    assert _revision(path) == "0090_fingerprint_failures"
    statements = _trace(monkeypatch)

    create_database(path).dispose()

    assert _revision(path) == head
    assert _checks(statements) == 1  # the Alembic environment left it to the application


@pytest.mark.migration_round_trip
def test_upgrading_through_the_ai_table_rebuild_checks_only_that_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recreating the AI reports table checks its inventory FK in place."""

    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    head = _revision(path)
    _downgrade(path, to="0101_decode_verifications")
    assert _revision(path) == "0101_decode_verifications"
    statements = _trace(monkeypatch)

    create_database(path).dispose()

    assert _revision(path) == head == HEAD_REVISION
    checks = [item for item in statements if "foreign_key_check" in item.casefold()]
    assert checks == [
        "PRAGMA foreign_key_check('ai_research_reports')",
        "PRAGMA foreign_key_check('audio_leveling_measurements')",
    ]
    # The explicit integrity flag still checks.
    _downgrade(path, to="0101_decode_verifications")
    statements.clear()
    create_database(path, foreign_key_check=True).dispose()
    assert _checks(statements) == 1
    assert statements.count("PRAGMA foreign_key_check('ai_research_reports')") == 1


@pytest.mark.migration_round_trip
def test_upgrading_companion_creation_skips_global_foreign_key_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    _downgrade(path, to="0106_acoustid_contribution")
    statements = _trace(monkeypatch)

    create_database(path).dispose()

    assert _revision(path) == HEAD_REVISION
    assert _checks(statements) == 0


@pytest.mark.migration_round_trip
def test_upgrading_audio_leveling_checks_only_its_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    _downgrade(path, to="0110_format_conversion")
    statements = _trace(monkeypatch)

    create_database(path).dispose()

    assert _revision(path) == HEAD_REVISION
    assert [
        statement for statement in statements if "foreign_key_check" in statement.casefold()
    ] == ["PRAGMA foreign_key_check('audio_leveling_measurements')"]


@pytest.mark.migration_round_trip
def test_upgrading_cover_companion_copies_skips_foreign_key_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    _downgrade(path, to="0111_audio_leveling")
    statements = _trace(monkeypatch)

    create_database(path).dispose()

    assert _revision(path) == HEAD_REVISION
    assert not any("foreign_key_check" in statement.casefold() for statement in statements)


@pytest.mark.migration_round_trip
def test_playlist_migration_leaves_enforcement_on_after_adding_empty_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    _downgrade(path, to="0117_duplicate_exclusions")
    statements = _trace(monkeypatch)

    engine = create_database(path)
    try:
        assert _revision(path) == HEAD_REVISION
        assert _checks(statements) == 0
        with engine.begin() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            with pytest.raises(IntegrityError, match="FOREIGN KEY"):
                connection.exec_driver_sql(
                    "INSERT INTO plex_playlist_previews VALUES (?, ?, ?)",
                    ("a" * 32, "b" * 97, 1),
                )
    finally:
        engine.dispose()


@pytest.mark.migration_round_trip
def test_adding_empty_plex_lock_history_needs_no_library_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    _downgrade(path, to="0205_long_playlist_files")
    statements = _trace(monkeypatch)

    engine = create_database(path)
    try:
        assert _revision(path) == HEAD_REVISION
        assert not any("foreign_key_check" in sql.casefold() for sql in statements)
        with engine.begin() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            with pytest.raises(IntegrityError, match="Invalid Plex field check"):
                connection.exec_driver_sql(
                    "INSERT INTO plex_field_lock_checks VALUES (1, 'read', 'title', 1, 1)"
                )
    finally:
        engine.dispose()


def test_a_violation_still_refuses_the_database(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    with sqlite_library.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("CREATE TABLE scratch_parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE scratch_child (parent_id INTEGER REFERENCES scratch_parent (id))"
        )
        connection.execute("INSERT INTO scratch_child (parent_id) VALUES (5)")
        connection.commit()

    create_database(path).dispose()  # not checked without a migration or the flag
    with pytest.raises(RuntimeError, match="foreign-key validation failed"):
        create_database(path, foreign_key_check=True)


def test_the_servers_take_an_explicit_integrity_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.cli import build_parser
    from beatneat.config import AppPaths

    parser = build_parser()
    assert parser.parse_args(["automation", "api", "--foreign-key-check"]).foreign_key_check
    assert parser.parse_args(["automation", "mcp", "--foreign-key-check"]).foreign_key_check
    assert not parser.parse_args(["automation", "api"]).foreign_key_check
    paths = AppPaths.from_base(tmp_path / "app")
    AutomationService.open(paths).close()
    statements = _trace(monkeypatch)
    AutomationService.open(paths).close()
    assert _checks(statements) == 0
    AutomationService.open(paths, foreign_key_check=True).close()
    assert _checks(statements) == 1
