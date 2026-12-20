"""The custom tag projection adds an identity-bound read model."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database


def test_custom_tag_projection_migration_preserves_parent_tables(tmp_path: Path) -> None:
    path = tmp_path / "custom-tag-values.sqlite3"
    engine = create_database(path)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    try:
        revision = scripts.get_revision("0127_custom_tag_values")
        assert revision is not None and isinstance(revision.down_revision, str)
        parent = revision.down_revision
        assert "inventory_custom_tag_values" in inspect(engine).get_table_names()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO app_settings (key, value, updated_at) "
                    "VALUES ('preserve-projection-test', '{}', '2026-01-01')"
                )
            )
        engine.dispose()
        command.downgrade(config, parent)
        tables = set(inspect(engine).get_table_names())
        assert "inventory_custom_tag_values" not in tables
        assert {"accuracy_reports", "evidence_confidence_models", "inventory_records"} <= tables
        engine.dispose()
        command.upgrade(config, "0127_custom_tag_values")
        assert "inventory_custom_tag_values" in inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT value FROM app_settings WHERE key = 'preserve-projection-test'")
                )
                == "{}"
            )
    finally:
        engine.dispose()
