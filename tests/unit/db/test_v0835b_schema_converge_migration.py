"""Migration 0092_schema_converge (0.8.35, part QB), on the real chain.

A database created at 0.6.x and migrated to 0091 (production) differs from one the chain creates
from empty in four definitions (the file journal's CHECK, its insert guard, its Undo parent guard
and the compressed-payload trigger that repeats the CHECK), and ``review_decisions``' table
constraints come in a set's order in any database. 0092 gives every database the current texts,
character for character, and changes no row: the converged database equals a new one (objects,
columns, foreign keys, indexes and each table's trigger order), its rows are the same, an unknown
definition aborts before anything is written, and a row the current CHECK refuses rolls the whole
migration back. The downgrade keeps the converged definitions.
"""

from __future__ import annotations

import hashlib
import importlib
import itertools
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import create_engine, event, text
from tests.integration.test_file_transaction_events import _seed_review_approval, _valid_payload
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions

PREVIOUS = "0091_compressed_documents"
REVISION = "0092_schema_converge"
MIGRATION = importlib.import_module("beatneat.db.migrations.versions.0092_schema_converge")
_AT = "2026-11-21 12:00:00.000000"
# Production's order of review_decisions' constraints (a database created at 0.6.x).
_PRODUCTION_ORDER = (
    "uq_review_decisions_id",
    "ck_review_decisions_shape",
    "ck_review_decisions_valid_snapshot",
    "ck_review_decisions_identity_time",
)


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite_library.connect(database)
    register_sqlite_validation_functions(connection)
    return connection


def _definitions(database: Path) -> dict[tuple[str, str], str]:
    connection = _connect(database)
    try:
        return {
            (kind, name): connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
            ).fetchone()[0]
            for kind, name, _older, _current in MIGRATION.DEFINITIONS
        }
    finally:
        connection.close()


def _schema(database: Path) -> dict[str, Any]:
    """Every object's text, each table's columns, foreign keys and indexes, and the order each
    table's triggers fire in (the order SQLite lists one table's identical indexes in is not
    compared: two databases created from empty differ in it)."""

    connection = _connect(database)
    try:
        objects = {
            f"{kind}:{name}": [table, sql]
            for kind, name, table, sql in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE "
                "'sqlite_stat%'"
            )
        }
        tables = [key.split(":", 1)[1] for key in objects if key.startswith("table:")]
        detail = {
            table: [
                connection.execute(f'PRAGMA table_xinfo("{table}")').fetchall(),
                connection.execute(f'PRAGMA foreign_key_list("{table}")').fetchall(),
                sorted(row[1:] for row in connection.execute(f'PRAGMA index_list("{table}")')),
            ]
            for table in tables
        }
        triggers: dict[str, list[str]] = {}
        for name, table in connection.execute(
            "SELECT name, tbl_name FROM sqlite_master WHERE type = 'trigger' ORDER BY rowid"
        ):
            triggers.setdefault(table, []).append(name)
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        return {
            "objects": objects,
            "detail": json.loads(json.dumps(detail, default=str)),
            "triggers": triggers,
            "revision": revision,
        }
    finally:
        connection.close()


def _set_text(database: Path, kind: str, name: str, sql: str) -> None:
    """Give an object another stored text in place, as an older database has it."""

    connection = _connect(database)
    try:
        version = connection.execute("PRAGMA schema_version").fetchone()[0]
        connection.execute("PRAGMA writable_schema=ON")
        changed = connection.execute(
            "UPDATE sqlite_master SET sql = ? WHERE type = ? AND name = ?", (sql, kind, name)
        ).rowcount
        connection.execute(f"PRAGMA schema_version = {version + 1}")
        connection.execute("PRAGMA writable_schema=OFF")
        connection.commit()
        assert changed == 1
    finally:
        connection.close()


def _reordered(sql: str, order: tuple[str, ...]) -> str:
    opening = sql.find("(\n\t")
    closing = sql.rfind("\n)")
    items = sql[opening + 3 : closing].split(MIGRATION._ITEM_SEPARATOR)
    plain = [item for item in items if not item.startswith("CONSTRAINT ")]
    named = {item.split(" ", 2)[1]: item for item in items if item.startswith("CONSTRAINT ")}
    assert sorted(named) == sorted(order)
    ordered = [named[name] for name in order]
    return sql[: opening + 3] + MIGRATION._ITEM_SEPARATOR.join(plain + ordered) + sql[closing:]


def _make_production_shaped(database: Path) -> None:
    for kind, name, older, current in MIGRATION.DEFINITIONS:
        _set_text(database, kind, name, older or _reordered(current, _PRODUCTION_ORDER))


def _engine(database: Path) -> Any:
    engine = create_engine(f"sqlite:///{database}", module=sqlite_library.dbapi())
    event.listen(
        engine, "connect", lambda dbapi, _record: register_sqlite_validation_functions(dbapi)
    )
    return engine


def _insert_intent(engine: Any, payload: dict[str, object], operation_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO file_transaction_events (operation_id, event_index, "
                "parent_operation_id, transaction_kind, event_type, payload_document, "
                "occurred_at) VALUES (:operation_id, 1, NULL, 'file_apply', 'INTENT_RECORDED', "
                ":document, :at)"
            ),
            {
                "operation_id": operation_id,
                "document": json.dumps(payload, sort_keys=True),
                "at": _AT,
            },
        )


def _rows(database: Path) -> dict[str, tuple[int, str]]:
    """Each table's row count and a SHA-256 over every column of every row (sorted)."""

    connection = _connect(database)
    try:
        found: dict[str, tuple[int, str]] = {}
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'alembic_version' "
                "AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            digest = hashlib.sha256()
            rows = sorted(
                repr(row)
                for row in connection.execute(f'SELECT * FROM "{table}"')  # nosec B608
            )
            for row in rows:
                digest.update(row.encode("utf-8", "surrogatepass"))
            found[table] = (len(rows), digest.hexdigest())
        return found
    finally:
        connection.close()


def _integrity(database: Path) -> list[str]:
    connection = _connect(database)
    try:
        return [str(row[0]) for row in connection.execute("PRAGMA integrity_check")]
    finally:
        connection.close()


def _new_at_revision(database: Path) -> Path:
    """A database the chain creates from empty up to this revision (0.8.36: later revisions,
    such as the plain-SQL CHECK of part LM, change some of these definitions again)."""

    command.upgrade(_config(database), REVISION)
    return database


def test_a_new_database_has_every_current_definition(tmp_path: Path) -> None:
    database = _new_at_revision(tmp_path / "inventory.sqlite3")

    assert _definitions(database) == {
        (kind, name): current for kind, name, _older, current in MIGRATION.DEFINITIONS
    }
    # Two new databases have the same text for every object (review_decisions' constraints
    # came in a set's order before 0092).
    other = _new_at_revision(tmp_path / "other.sqlite3")
    assert _schema(other)["objects"] == _schema(database)["objects"]


@pytest.mark.migration_round_trip
def test_an_older_database_gets_the_current_schema_and_keeps_every_row(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _make_production_shaped(database)
    older = _definitions(database)
    assert all(
        older[(kind, name)] != current for kind, name, _older, current in MIGRATION.DEFINITIONS
    )
    engine = _engine(database)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    _insert_intent(engine, payload, "a" * 32)
    engine.dispose()
    rows_before = _rows(database)
    assert rows_before["file_transaction_events"][0] == 1
    assert rows_before["review_decisions"][0] == 1

    command.upgrade(config, REVISION)

    new = _new_at_revision(tmp_path / "new.sqlite3")
    converged = _schema(database)
    assert converged == _schema(new)
    assert _rows(database) == rows_before
    assert _integrity(database) == ["ok"]

    # The downgrade keeps the converged definitions (a valid 0091 database), and upgrading
    # again changes nothing.
    command.downgrade(config, PREVIOUS)
    assert _definitions(database) == {
        (kind, name): current for kind, name, _older, current in MIGRATION.DEFINITIONS
    }
    command.upgrade(config, REVISION)
    assert _schema(database) == converged
    assert _rows(database) == rows_before


@pytest.mark.migration_round_trip
def test_the_converged_check_refuses_what_the_older_one_accepted(tmp_path: Path) -> None:
    unauthorized = {**_valid_payload(), "apply_authorized": False}
    databases = {}
    for name, converge in (("older", False), ("converged", True)):
        database = tmp_path / name / "inventory.sqlite3"
        config = _config(database)
        command.upgrade(config, PREVIOUS)
        _make_production_shaped(database)
        if converge:
            command.upgrade(config, REVISION)
        engine = _engine(database)
        _seed_review_approval(engine, _valid_payload())
        databases[name] = engine

    _insert_intent(databases["older"], unauthorized, "b" * 32)
    with pytest.raises(Exception, match="CHECK constraint failed"):
        _insert_intent(databases["converged"], unauthorized, "b" * 32)
    for engine in databases.values():
        engine.dispose()


@pytest.mark.migration_round_trip
def test_an_unknown_definition_aborts_before_anything_is_written(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _make_production_shaped(database)
    guard = MIGRATION._UNDO_PARENT_GUARD_OLDER.replace(
        "'file Undo payload does not match committed Apply parent'",
        "'file Undo payload does not match its Apply'",
    )
    _set_text(database, "trigger", "file_undo_parent_payload_guard", guard)
    before = _schema(database)

    # Alembic loads the revision as its own module, so the error class is matched by name.
    with pytest.raises(Exception, match="does not know") as refused:
        command.upgrade(config, REVISION)
    assert type(refused.value).__name__ == "SchemaConvergeError"
    assert _schema(database) == before


@pytest.mark.migration_round_trip
def test_a_scan_roots_table_of_its_own_is_left_as_it_is(tmp_path: Path) -> None:
    """0001 keeps a scan_roots table a development database made before it (its own columns and
    defaults): 0092 converges only production's known text and leaves any other alone."""

    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _make_production_shaped(database)
    own = MIGRATION._SCAN_ROOTS_OLDER.replace(
        "recursive BOOLEAN NOT NULL", "recursive BOOLEAN NOT NULL DEFAULT 1"
    )
    _set_text(database, "table", "scan_roots", own)

    command.upgrade(config, REVISION)

    definitions = _definitions(database)
    assert definitions[("table", "scan_roots")] == own
    assert all(
        definitions[(kind, name)] == current
        for kind, name, _older, current in MIGRATION.DEFINITIONS
        if name != "scan_roots"
    )


@pytest.mark.migration_round_trip
def test_a_row_the_current_check_refuses_rolls_the_whole_migration_back(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _make_production_shaped(database)
    engine = _engine(database)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    # The older CHECK accepts an Apply that is not authorized; the current one does not.
    _insert_intent(engine, {**payload, "apply_authorized": False}, "c" * 32)
    engine.dispose()
    before = _schema(database)
    rows_before = _rows(database)

    with pytest.raises(Exception, match="quick_check of file_transaction_events") as refused:
        command.upgrade(config, REVISION)
    assert type(refused.value).__name__ == "SchemaConvergeError"
    assert _schema(database) == before
    assert _rows(database) == rows_before


def test_only_the_order_of_review_decisions_constraints_is_converged() -> None:
    current = MIGRATION._REVIEW_DECISIONS_CURRENT
    names = (
        "ck_review_decisions_identity_time",
        "ck_review_decisions_shape",
        "ck_review_decisions_valid_snapshot",
        "uq_review_decisions_id",
    )
    for order in itertools.permutations(names):
        assert MIGRATION._constraints_in_name_order(_reordered(current, order)) == current
    changed = current.replace("BETWEEN 1 AND 500", "BETWEEN 1 AND 501")
    assert MIGRATION._constraints_in_name_order(changed) != current
    assert MIGRATION._constraints_in_name_order("CREATE TABLE t (a)") is None
