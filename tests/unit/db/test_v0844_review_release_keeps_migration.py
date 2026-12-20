"""The release Keep migration round-trips without changing preceding approvals."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database
from beatneat.db.sqlite_library import connect


def _columns(path: Path) -> set[str]:
    connection = connect(str(path))
    try:
        return {str(row[1]) for row in connection.execute("PRAGMA table_xinfo(review_decisions)")}
    finally:
        connection.close()


def test_kept_release_values_migration_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    revision = "0109_review_release_keeps"
    prev = "0108_full_auto_album_undo"
    assert "kept_release_values_json" in _columns(path)
    command.downgrade(config, prev)
    assert "kept_release_values_json" not in _columns(path)
    command.upgrade(config, revision)
    assert "kept_release_values_json" in _columns(path)
