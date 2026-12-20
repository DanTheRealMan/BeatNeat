"""0.7.81: every foreign key's child columns lead an index (migration 0070).

SQLite finds the child rows of a deleted parent row (an ``ON DELETE`` action, or the check that
none is left) with an ordinary ``... WHERE child_column = ?`` query on the child table. On a
large library 0.7.78's prune removed about 10,000 expired cache entries in 1.5 hours:
``provider_lookup_jobs.cache_entry_id`` (``ON DELETE SET NULL``) had no index, so each deleted
entry scanned all 483,665 lookup jobs. These tests hold the whole schema to the rule (on the
0.7.80 schema, revision 0069, they find the two foreign keys 0070 indexes), check that the models
declare the same indexes, and round-trip the migration.
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Index, UniqueConstraint

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.db.models import Base

PREVIOUS = "0069_research_retention_log"
REVISION = "0070_foreign_key_child_indexes"
# The foreign keys 0070 indexes: (child table, child columns, parent table) -> index.
ADDED = {
    ("provider_lookup_jobs", ("cache_entry_id",), "provider_cache_entries"): (
        "ix_provider_lookup_jobs_cache_entry"
    ),
    ("provider_results", ("provider_lookup_job_id",), "provider_lookup_jobs"): (
        "ix_provider_results_lookup_job"
    ),
}

type ForeignKey = tuple[str, tuple[str, ...], str]


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _foreign_keys(connection: sqlite3.Connection) -> list[ForeignKey]:
    """Every foreign key of the database, from ``PRAGMA foreign_key_list``."""

    keys: list[ForeignKey] = []
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
    ]
    for table in tables:
        columns: dict[int, list[tuple[int, str]]] = {}
        parents: dict[int, str] = {}
        for key_id, sequence, parent, child_column, *_rest in connection.execute(
            f"PRAGMA foreign_key_list({_quoted(table)})"
        ):
            columns.setdefault(int(key_id), []).append((int(sequence), str(child_column)))
            parents[int(key_id)] = str(parent)
        for key_id, parts in sorted(columns.items()):
            keys.append((table, tuple(column for _seq, column in sorted(parts)), parents[key_id]))
    return keys


def _rowid_alias(connection: sqlite3.Connection, table: str) -> str | None:
    """The table's ``INTEGER PRIMARY KEY`` column (an alias of its rowid), or ``None``."""

    keys = [
        (str(name), str(kind))
        for _cid, name, kind, _notnull, _default, pk in connection.execute(
            f"PRAGMA table_info({_quoted(table)})"
        )
        if pk
    ]
    if len(keys) == 1 and keys[0][1].upper() == "INTEGER":
        return keys[0][0]
    return None


def _leading_index(connection: sqlite3.Connection, key: ForeignKey) -> str | None:
    """A full (not partial) index whose leading columns are exactly the key's child columns,
    in any order, or ``None``. A child column that is its table's ``INTEGER PRIMARY KEY`` (0.8.14
    part AF: ``cover_facts.inventory_record_id``) is the table's own rowid key: SQLite finds the
    child row by a rowid search, no index needed."""

    table, columns, _parent = key
    if len(columns) == 1 and _rowid_alias(connection, table) == columns[0]:
        return "INTEGER PRIMARY KEY"
    for _seq, name, _unique, _origin, partial in connection.execute(
        f"PRAGMA index_list({_quoted(table)})"
    ):
        if partial:
            continue
        indexed = [row[2] for row in connection.execute(f"PRAGMA index_info({_quoted(str(name))})")]
        if set(indexed[: len(columns)]) == set(columns):
            return str(name)
    return None


def _child_lookup_plan(connection: sqlite3.Connection, key: ForeignKey) -> str:
    """The plan of the query SQLite runs on the child table for a deleted parent row."""

    table, columns, _parent = key
    condition = " AND ".join(f"{_quoted(column)} = ?" for column in columns)
    return " ".join(
        str(row[3])
        for row in connection.execute(
            f"EXPLAIN QUERY PLAN SELECT 1 FROM {_quoted(table)} WHERE {condition}",  # nosec B608
            tuple(range(len(columns))),
        )
    )


def _uncovered(database_path: Path) -> dict[ForeignKey, str]:
    """Each foreign key without a leading index, with its child lookup's plan."""

    connection = sqlite_library.connect(database_path)
    try:
        return {
            key: _child_lookup_plan(connection, key)
            for key in _foreign_keys(connection)
            if _leading_index(connection, key) is None
        }
    finally:
        connection.close()


def test_every_foreign_key_of_the_schema_leads_an_index(tmp_path: Path) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    create_database(database_path).dispose()
    connection = sqlite_library.connect(database_path)
    try:
        keys = _foreign_keys(connection)
        assert len(keys) >= 17  # the schema's foreign keys (0.7.81: 17)
        uncovered = [key for key in keys if _leading_index(connection, key) is None]
        assert uncovered == [], (
            "Foreign keys without an index on their child columns (each deleted parent row "
            f"scans the child table): {uncovered}"
        )
        for key in keys:
            plan = _child_lookup_plan(connection, key)
            assert plan.startswith("SEARCH"), (key, plan)
        for key, index in ADDED.items():
            assert _leading_index(connection, key) == index
            assert f"INDEX {index} " in _child_lookup_plan(connection, key)
    finally:
        connection.close()


def test_the_models_declare_an_index_for_every_foreign_key() -> None:
    """The SQLAlchemy models mirror the schema: each foreign key's columns lead an index, a
    unique constraint or the primary key declared on its table."""

    uncovered: list[tuple[str, tuple[str, ...]]] = []
    for table in Base.metadata.tables.values():
        leading: list[list[str]] = [[column.name for column in table.primary_key.columns]]
        leading.extend([column.name for column in index.columns] for index in table.indexes)
        leading.extend(
            [column.name for column in constraint.columns]
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        )
        for constraint in table.foreign_key_constraints:
            columns = tuple(column.name for column in constraint.columns)
            if not any(set(names[: len(columns)]) == set(columns) for names in leading):
                uncovered.append((table.name, columns))
    assert uncovered == []
    for (table, columns, _parent), name in ADDED.items():
        declared = {
            index.name: tuple(column.name for column in index.columns)
            for index in Base.metadata.tables[table].indexes
            if isinstance(index, Index)
        }
        assert declared[name] == columns


@pytest.mark.migration_round_trip
def test_the_migration_indexes_what_0_7_80_left_unindexed_and_round_trips(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "foreign-key-indexes.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    # The guard fails on the 0.7.80 schema: exactly these two keys scan their child table.
    before = _uncovered(database_path)
    assert set(before) == set(ADDED)
    for key, plan in before.items():
        assert f"SCAN {key[0]}" in plan

    command.upgrade(config, REVISION)
    assert _uncovered(database_path) == {}
    connection = sqlite_library.connect(database_path)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            REVISION,
        )
        created = {
            name: sql
            for name, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index'"
            )
            if name in ADDED.values()
        }
        assert set(created) == set(ADDED.values())
    finally:
        connection.close()

    command.downgrade(config, PREVIOUS)
    assert set(_uncovered(database_path)) == set(ADDED)
    command.upgrade(config, REVISION)
    assert _uncovered(database_path) == {}
    connection = sqlite_library.connect(database_path)
    try:
        again = {
            name: sql
            for name, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index'"
            )
            if name in ADDED.values()
        }
        assert again == created
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
