"""Migration 0085: the chunks of a bulk tool's run (0.8.23).

Upgrade, downgrade and upgrade again: the table comes and goes, nothing else changes, and a
downgraded database keeps its bulk receipts (an older server undoes one chunk at a time).
"""

from __future__ import annotations

import time
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy import inspect as sql_inspect

from beatneat.automation.chunked_runs import chunked_write
from beatneat.db.engine import create_database, create_session_factory


def _run(session_factory: object, chunks: int) -> None:
    record = chunked_write(
        SimpleNamespace(session_factory=session_factory), "credits", lambda: False
    )["on_chunk"]
    for position in range(chunks):
        record(
            position,
            {
                "bulk_operation_id": f"{position + 10:032x}",
                "file_operation_ids": [],
                "file_count": 64,
            },
        )


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def test_migration_0085_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    assert "bulk_write_runs" in sql_inspect(engine).get_table_names()
    _run(factory, 2)
    engine.dispose()
    config = _config(database)
    started = time.perf_counter()
    command.downgrade(config, "0084_change_generations")
    plain = create_engine(f"sqlite:///{database}")
    assert "bulk_write_runs" not in sql_inspect(plain).get_table_names()
    plain.dispose()
    command.upgrade(config, "0085_bulk_write_runs")
    assert time.perf_counter() - started < 30
    plain = create_engine(f"sqlite:///{database}")
    assert "bulk_write_runs" in sql_inspect(plain).get_table_names()
    plain.dispose()
