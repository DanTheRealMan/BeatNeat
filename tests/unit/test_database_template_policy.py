from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect, text
from tests.conftest import _REAL_MIGRATION_MODULES

from beatneat.db.engine import create_database


def test_current_schema_template_clones_are_current_and_isolated(tmp_path: Path) -> None:
    first = create_database(tmp_path / "first.sqlite3")
    second = create_database(tmp_path / "second.sqlite3")
    try:
        assert "inventory_records" in inspect(first).get_table_names()
        with first.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                    "VALUES ('synthetic-root', 'synthetic-root', 1, 1)"
                )
            )
        with second.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM scan_roots")).scalar_one() == 0
            assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    finally:
        first.dispose()
        second.dispose()


def test_every_alembic_contract_module_is_excluded_from_schema_cloning() -> None:
    tests_root = Path(__file__).resolve().parents[1]
    alembic_modules = {
        path.name
        for path in tests_root.rglob("test_*.py")
        if any(
            line.startswith("from alembic")
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    }

    assert alembic_modules <= _REAL_MIGRATION_MODULES
