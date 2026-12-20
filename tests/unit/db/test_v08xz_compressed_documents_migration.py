"""Migration 0091_compressed_documents (0.8.x, unreleased; part Z), on the real chain.

The journals' payload column becomes nullable and its CHECK accepts NULL (SQLite's documented
writable_schema procedure, each known table text matched whole), the compressed payload goes into
``payload_compressed`` with its lookup columns, the triggers read either form, and the downgrade
gives back every original text byte for byte. A third table text aborts unchanged; the triggers
refuse a payload stored twice or not at all, a compressed payload of the wrong shape and a move
that changes anything else; plain SQLite (no application function) still checks and copies the
file.
"""

from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.integration.test_file_transaction_events import _seed_review_approval, _valid_payload
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import compressed_text, sqlite_library
from beatneat.db.engine import create_database, register_sqlite_validation_functions

PREVIOUS = "0090_fingerprint_failures"
REVISION = "0091_compressed_documents"
MIGRATION = importlib.import_module("beatneat.db.migrations.versions.0091_compressed_documents")
_AT = "2026-11-19 12:00:00.000000"
_LOOKUP_COLUMNS = {
    "file_transaction_events": (
        "manifest_decision_id TEXT",
        "before_size_bytes INTEGER",
        "before_sha256 TEXT",
    ),
    "artwork_transaction_events": (
        "review_decision_id TEXT",
        "before_size_bytes INTEGER",
        "before_sha256 TEXT",
    ),
}


def _schema(database: Path) -> dict[str, str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(name): str(sql)
            for name, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL"
            )
        }
    finally:
        connection.close()


def _set_table_text(database: Path, table: str, sql: str) -> None:
    """Give an (empty) table another CREATE text, as an older database would have it."""

    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        version = connection.execute("PRAGMA schema_version").fetchone()[0]
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql = ? WHERE type = 'table' AND name = ?", (sql, table)
        )
        connection.execute(f"PRAGMA schema_version = {version + 1}")
        connection.execute("PRAGMA writable_schema=OFF")
        connection.commit()
    finally:
        connection.close()


def _integrity(database: Path) -> list[str]:
    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        return [str(row[0]) for row in connection.execute("PRAGMA integrity_check")]
    finally:
        connection.close()


@pytest.mark.migration_round_trip
@pytest.mark.parametrize("variant", ["current", "older"])
def test_0091_round_trips_each_known_table_text_byte_for_byte(tmp_path: Path, variant: str) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    if variant == "older":
        _set_table_text(database, "file_transaction_events", MIGRATION._FILE_EVENTS_OLDER_TEXT)
    before = _schema(database)
    assert before["file_transaction_events"] in MIGRATION._ORIGINAL_TEXTS["file_transaction_events"]

    command.upgrade(config, REVISION)

    upgraded = _schema(database)
    assert _integrity(database) == ["ok"]
    for table in ("file_transaction_events", "artwork_transaction_events"):
        assert "payload_document TEXT NOT NULL" not in upgraded[table]
        assert (
            "(payload_document IS NULL OR (length(payload_document) BETWEEN 2" in (upgraded[table])
        )
        # Every character of today's text is kept: the edit only drops " NOT NULL" and wraps
        # the payload test; the added columns are SQLite's own ADD COLUMN text.
        added = upgraded[table]
        for column in ("payload_compressed BLOB", *_LOOKUP_COLUMNS[table]):
            assert added.count(", " + column) == 1
            added = added.replace(", " + column, "")
        assert added == MIGRATION._relax(table, before[table])
    assert "trg_file_event_stored_payload" in upgraded
    assert "ix_file_event_apply_decision_id" in upgraded

    command.downgrade(config, PREVIOUS)

    assert _schema(database) == before
    assert _integrity(database) == ["ok"]
    command.upgrade(config, REVISION)
    assert _schema(database) == upgraded


@pytest.mark.migration_round_trip
def test_an_unknown_table_text_aborts_before_anything_is_written(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    changed = MIGRATION._FILE_EVENTS_CURRENT_TEXT.replace("event_index >= 1", "event_index >= 1 ")
    _set_table_text(database, "file_transaction_events", changed)
    before = _schema(database)

    # Alembic loads the revision as its own module, so the error class is matched by name.
    with pytest.raises(Exception, match="does not know") as refused:
        command.upgrade(config, REVISION)
    assert type(refused.value).__name__ == "CompressedDocumentsMigrationError"

    assert _schema(database) == before


def _insert_event(connection: Any, values: dict[str, object]) -> None:
    connection.execute(
        text(
            "INSERT INTO file_transaction_events (operation_id, event_index, "
            "parent_operation_id, transaction_kind, event_type, payload_document, "
            "payload_compressed, manifest_decision_id, before_size_bytes, before_sha256, "
            "occurred_at) VALUES (:operation_id, 1, NULL, 'file_apply', 'INTENT_RECORDED', "
            ":text, :packed, :decision, :size, :sha, :at)"
        ),
        {"at": _AT, **values},
    )


def test_the_journal_triggers_refuse_every_malformed_stored_payload(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    document = json.dumps(payload, sort_keys=True)
    manifest = json.loads(str(payload["manifest_document"]))
    packed = compressed_text.encode(document, enabled=True)
    assert isinstance(packed, bytes)
    lookups = {"decision": manifest["decision_id"], "size": 1, "sha": "a" * 64}
    cases = {
        "neither": ({"text": None, "packed": None, **lookups}, "stored exactly once"),
        "both": ({"text": document, "packed": packed, **lookups}, "stored exactly once"),
        "shape": (
            {
                "text": None,
                "packed": compressed_text.encode('{"pad": "' + "p" * 900 + '"}', enabled=True),
                "decision": None,
                "size": None,
                "sha": None,
            },
            "invalid shape",
        ),
        "lookups": ({"text": None, "packed": packed, **lookups, "size": 2}, "lookup columns"),
    }
    for name, (values, message) in cases.items():
        with engine.begin() as connection, pytest.raises(DBAPIError, match=message):
            _insert_event(connection, {"operation_id": "1" * 32, **values})
        assert name

    # 0.8.36 (part JX, migration 0096): a text payload carries its lookup columns too.
    with engine.begin() as connection, pytest.raises(DBAPIError, match="lookup columns"):
        _insert_event(
            connection,
            {
                "operation_id": "2" * 32,
                "text": document,
                "packed": None,
                "decision": None,
                "size": None,
                "sha": None,
            },
        )
    with engine.begin() as connection:
        _insert_event(
            connection, {"operation_id": "2" * 32, "text": document, "packed": None, **lookups}
        )
    # The one change the guard allows: the text moved into payload_compressed, unchanged.
    move = (
        "UPDATE file_transaction_events SET payload_compressed = :packed, "
        "manifest_decision_id = :decision, before_size_bytes = 1, before_sha256 = :sha, "
        "payload_document = NULL{extra} WHERE operation_id = :operation"
    )
    parameters = {
        "packed": packed,
        "decision": manifest["decision_id"],
        "sha": "a" * 64,
        "operation": "2" * 32,
    }
    with engine.begin() as connection, pytest.raises(DBAPIError, match="append-only"):
        connection.execute(text(move.format(extra=", event_type = 'PREPARED'")), parameters)
    with engine.begin() as connection, pytest.raises(DBAPIError, match="append-only"):
        connection.execute(text(move.format(extra=", occurred_at = '2026-11-20'")), parameters)
    other = compressed_text.encode(document.replace('"candidate-1"', '"candidate-2"'), enabled=True)
    with engine.begin() as connection, pytest.raises(DBAPIError, match="append-only"):
        connection.execute(text(move.format(extra="")), {**parameters, "packed": other})
    with engine.begin() as connection:
        connection.execute(text(move.format(extra="")), parameters)
    with engine.begin() as connection:
        stored = connection.execute(
            text(
                "SELECT payload_document, mp3_cleaner_document(payload_compressed) "
                "FROM file_transaction_events WHERE operation_id = :operation"
            ),
            {"operation": "2" * 32},
        ).one()
    assert stored == (None, document)
    with engine.begin() as connection, pytest.raises(DBAPIError, match="immutable"):
        connection.execute(text("UPDATE review_execution_snapshots SET candidate_id = 'x'"))
    engine.dispose()


@pytest.mark.migration_round_trip
def test_plain_sqlite_checks_and_copies_a_compressed_older_database(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _set_table_text(database, "file_transaction_events", MIGRATION._FILE_EVENTS_OLDER_TEXT)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        connection.execute(
            "INSERT INTO provider_cache_entries (provider, cache_key, payload, retrieved_at) "
            "VALUES ('musicbrainz', 'k', ?, ?)",
            (compressed_text.encode("{" + '"a":"' + "b" * 2000 + '"}', enabled=True), _AT),
        )
        connection.commit()
    finally:
        connection.close()
    copy = tmp_path / "copy.sqlite3"
    # Python's own sqlite3 with no application function registered (CI: the system SQLite).
    plain = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        assert plain.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert plain.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert plain.execute("SELECT count(*) FROM provider_cache_entries").fetchone() == (1,)
        plain.execute("VACUUM INTO ?", (str(copy),))
    finally:
        plain.close()
    checked = sqlite3.connect(copy)
    try:
        assert checked.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        checked.close()


@pytest.mark.migration_round_trip
def test_the_downgrade_gives_every_compressed_value_back_as_text(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, REVISION)
    # More rows than one batch of the downgrade (500), compressed and plain ones mixed.
    values = ['{"x": "' + "y" * (3000 + index) + '"}' for index in range(1203)]
    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        connection.executemany(
            "INSERT INTO provider_cache_entries (provider, cache_key, payload, retrieved_at) "
            "VALUES ('musicbrainz', ?, ?, ?)",
            [
                (
                    f"k{index}",
                    value if index % 3 == 0 else compressed_text.encode(value, enabled=True),
                    _AT,
                )
                for index, value in enumerate(values)
            ],
        )
        connection.commit()
    finally:
        connection.close()

    command.downgrade(config, PREVIOUS)

    connection = sqlite_library.connect(database)
    try:
        stored = connection.execute(
            "SELECT typeof(payload), payload FROM provider_cache_entries ORDER BY rowid"
        ).fetchall()
    finally:
        connection.close()
    assert [tuple(row) for row in stored] == [("text", value) for value in values]
