"""Migration ``<NUMBER>_plain_sql_checks`` (0.8.36, part LM), on the real chain.

The file journal's CHECK was the only schema definition that called an application function
(``mp3_cleaner_file_payload_valid``), so plain SQLite could not run ``PRAGMA quick_check`` or
``integrity_check`` read-write, or ``VACUUM INTO``, on the file. The revision moves that test,
unchanged, into an AFTER INSERT trigger: the CHECK is plain SQL, a payload the function refuses
is still refused, the edit round-trips character for character, an unknown text aborts before
anything is written, and the downgrade proves every row against the restored CHECK.

The revision is found by its name, so a renumber at a merge changes no line here.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from alembic import command
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from tests.integration.test_file_transaction_events import _seed_review_approval, _valid_payload
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, register_sqlite_validation_functions


def _revision_module() -> ModuleType:
    found = [
        script
        for script in migration_scripts().walk_revisions()
        if script.revision.endswith("_plain_sql_checks")
    ]
    assert len(found) == 1
    return found[0].module


MIGRATION = _revision_module()
REVISION: str = MIGRATION.revision
PREVIOUS: str = MIGRATION.down_revision
_AT = "2026-11-21 12:00:00.000000"
_APP_FUNCTION = re.compile(r"\bmp3_cleaner_[a-z_]+\(")


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite_library.connect(database)
    register_sqlite_validation_functions(connection)
    return connection


def _object(database: Path, kind: str, name: str) -> str | None:
    connection = _connect(database)
    try:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
        ).fetchone()
        return None if row is None else str(row[0])
    finally:
        connection.close()


def _schema(database: Path) -> dict[str, list[str]]:
    connection = _connect(database)
    try:
        return {
            f"{kind}:{name}": [str(table), str(sql)]
            for kind, name, table, sql in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL "
                "ORDER BY rowid"
            )
        }
    finally:
        connection.close()


def _rows(database: Path, table: str) -> tuple[int, str]:
    connection = _connect(database)
    try:
        rows = sorted(repr(row) for row in connection.execute(f'SELECT * FROM "{table}"'))  # nosec B608
    finally:
        connection.close()
    return len(rows), hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def _set_text(database: Path, kind: str, name: str, sql: str) -> None:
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


def _database_at(tmp_path: Path, revision: str, name: str = "inventory.sqlite3") -> Path:
    database = tmp_path / name
    database.parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(_config(database), revision)
    return database


def _with_one_intent(database: Path) -> None:
    engine = _engine(database)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    _insert_intent(engine, payload, "a" * 32)
    engine.dispose()


def test_a_new_database_calls_no_application_function_in_a_check_index_or_view(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()

    calling = {
        key: sql
        for key, (_table, sql) in _schema(database).items()
        if not key.startswith("trigger:") and _APP_FUNCTION.search(sql)
    }
    assert calling == {}
    assert _object(database, "trigger", MIGRATION.TRIGGER) == MIGRATION.TRIGGER_SQL
    table = _object(database, "table", MIGRATION.TABLE)
    assert table is not None and MIGRATION.FUNCTION_TEST not in table


@pytest.mark.migration_round_trip
def test_plain_sqlite_checks_and_copies_the_file_read_write(tmp_path: Path) -> None:
    before = _database_at(tmp_path / "before", PREVIOUS)
    after = _database_at(tmp_path / "after", REVISION)
    for database in (before, after):
        _with_one_intent(database)

    # Python's own sqlite3 with no application function (CI: the system SQLite), read-write.
    plain = sqlite3.connect(before)
    try:
        with pytest.raises(sqlite3.OperationalError, match="mp3_cleaner_file_payload_valid"):
            plain.execute("PRAGMA quick_check").fetchall()
    finally:
        plain.close()
    copy = tmp_path / "copy.sqlite3"
    plain = sqlite3.connect(after)
    try:
        assert plain.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert plain.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert plain.execute("SELECT count(*) FROM file_transaction_events").fetchone() == (1,)
        plain.execute("VACUUM INTO ?", (str(copy),))
    finally:
        plain.close()
    checked = sqlite3.connect(copy)
    try:
        assert checked.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        checked.close()


@pytest.mark.migration_round_trip
def test_the_trigger_refuses_every_payload_the_function_refuses(tmp_path: Path) -> None:
    # An unexpected field passes every plain-SQL condition; only the application test refuses it.
    unexpected = {**_valid_payload(), "unexpected_field": True}
    engines = {}
    for revision in (PREVIOUS, REVISION):
        database = _database_at(tmp_path / revision, revision)
        engine = _engine(database)
        _seed_review_approval(engine, _valid_payload())
        engines[revision] = engine

    with pytest.raises(IntegrityError, match="CHECK constraint failed"):
        _insert_intent(engines[PREVIOUS], unexpected, "b" * 32)
    with pytest.raises(IntegrityError, match="does not match its manifest"):
        _insert_intent(engines[REVISION], unexpected, "b" * 32)
    # The plain-SQL conditions still refuse as the CHECK, before the trigger runs.
    with pytest.raises(IntegrityError, match="CHECK constraint failed"):
        _insert_intent(engines[REVISION], {**_valid_payload(), "apply_authorized": False}, "c" * 32)
    _insert_intent(engines[REVISION], _valid_payload(), "d" * 32)
    with engines[REVISION].connect() as connection:
        assert connection.execute(
            text("SELECT operation_id FROM file_transaction_events")
        ).scalars().all() == ["d" * 32]
    for engine in engines.values():
        engine.dispose()


@pytest.mark.migration_round_trip
def test_the_edit_round_trips_character_for_character_and_keeps_every_row(
    tmp_path: Path,
) -> None:
    database = _database_at(tmp_path, PREVIOUS)
    _with_one_intent(database)
    before = _schema(database)
    rows = _rows(database, MIGRATION.TABLE)
    config = _config(database)

    command.upgrade(config, REVISION)

    upgraded = _schema(database)
    old_table = before[f"table:{MIGRATION.TABLE}"][1]
    assert upgraded[f"table:{MIGRATION.TABLE}"][1] == old_table.replace(MIGRATION.FUNCTION_TEST, "")
    assert upgraded[f"trigger:{MIGRATION.TRIGGER}"] == [MIGRATION.TABLE, MIGRATION.TRIGGER_SQL]
    changed = {key for key in upgraded if upgraded[key] != before.get(key)}
    assert changed == {f"table:{MIGRATION.TABLE}", f"trigger:{MIGRATION.TRIGGER}"}
    assert _rows(database, MIGRATION.TABLE) == rows
    new = _database_at(tmp_path, "head", "new.sqlite3")
    assert _object(new, "table", MIGRATION.TABLE) == upgraded[f"table:{MIGRATION.TABLE}"][1]

    command.downgrade(config, PREVIOUS)

    assert _schema(database) == before
    assert _rows(database, MIGRATION.TABLE) == rows
    command.upgrade(config, REVISION)
    assert _schema(database) == upgraded


@pytest.mark.migration_round_trip
def test_an_unknown_journal_text_aborts_before_anything_is_written(tmp_path: Path) -> None:
    database = _database_at(tmp_path, PREVIOUS)
    current = _object(database, "table", MIGRATION.TABLE)
    assert current is not None
    _set_text(
        database,
        "table",
        MIGRATION.TABLE,
        current.replace(MIGRATION.FUNCTION_TEST, MIGRATION.FUNCTION_TEST * 2),
    )
    before = _schema(database)

    with pytest.raises(Exception, match="does not know") as refused:
        command.upgrade(_config(database), REVISION)
    # Alembic loads the revision as its own module, so the error class is matched by name.
    assert type(refused.value).__name__ == "PlainSqlChecksError"
    assert _schema(database) == before


@pytest.mark.migration_round_trip
def test_the_downgrade_rolls_back_when_a_row_fails_the_restored_check(tmp_path: Path) -> None:
    database = _database_at(tmp_path, REVISION)
    engine = _engine(database)
    _seed_review_approval(engine, _valid_payload())
    # A row the trigger would refuse, written while it is briefly away (as a raw edit could).
    with engine.begin() as connection:
        connection.execute(text(f'DROP TRIGGER "{MIGRATION.TRIGGER}"'))
    _insert_intent(engine, {**_valid_payload(), "unexpected_field": True}, "e" * 32)
    with engine.begin() as connection:
        connection.execute(text(MIGRATION.TRIGGER_SQL))
    engine.dispose()
    before = _schema(database)

    with pytest.raises(Exception, match="did not say ok") as refused:
        command.downgrade(_config(database), PREVIOUS)
    assert type(refused.value).__name__ == "PlainSqlChecksError"
    assert _schema(database) == before


def test_the_text_edit_needs_the_function_test_exactly_once() -> None:
    table = (
        'CREATE TABLE "file_transaction_events" (\n\tpayload_document TEXT, \n\t'
        "CONSTRAINT ck_file_transaction_events_v2_identity_shape CHECK (json_valid("
        f"payload_document) AND {MIGRATION.FUNCTION_TEST}length(payload_document) > 1)\n)"
    )
    assert MIGRATION.FUNCTION_TEST not in MIGRATION.plain_sql_text(table)
    for unknown in (table.replace(MIGRATION.FUNCTION_TEST, ""), table + MIGRATION.FUNCTION_TEST):
        with pytest.raises(MIGRATION.PlainSqlChecksError, match="does not know"):
            MIGRATION.plain_sql_text(unknown)
    assert MIGRATION.revision == f"{MIGRATION.NUMBER}_{MIGRATION.NAME}"
