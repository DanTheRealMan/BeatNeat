"""Downgrading 0091 on a converted database rebuilds each journal once (0.8.36, part LM).

The conversion run compresses every table (journals, provider results and cache, fingerprints
stored once, execution snapshots); the downgrade to 0090 gives every value back as the text it was
before the conversion, byte for byte, each journal's table text, indexes and triggers come back
as a database created at 0090 has them, and the file passes ``PRAGMA integrity_check``.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from tests.integration.test_v08xz_database_compression import _seed

from beatneat.application.database_compression import DatabaseCompressionService
from beatneat.db import compressed_text, sqlite_library
from beatneat.db.engine import (
    create_database,
    create_session_factory,
    register_sqlite_validation_functions,
)

_PREVIOUS = "0090_fingerprint_failures"
_VALUES = {
    "file_transaction_events": (
        "sequence, operation_id, event_index, parent_operation_id, transaction_kind, event_type, "
        "payload_document, occurred_at"
    ),
    "artwork_transaction_events": "sequence, payload_document",
    "provider_results": "id, payload",
    "provider_cache_entries": "id, payload",
    "fingerprints": "id, fingerprint_payload",
    "inventory_records": "id, fingerprint",
    "review_execution_snapshots": "manifest_id, manifest_document",
    "artwork_execution_snapshots": "decision_id, snapshot_document",
}
_JOURNALS = ("file_transaction_events", "artwork_transaction_events")


def _config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    return config


def _query(database: Path, sql: str, *parameters: Any) -> list[tuple[Any, ...]]:
    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        return [tuple(row) for row in connection.execute(sql, parameters)]
    finally:
        connection.close()


def _values(database: Path) -> dict[str, list[tuple[Any, ...]]]:
    return {
        table: _query(database, f"SELECT {columns} FROM {table} ORDER BY 1")  # nosec B608
        for table, columns in _VALUES.items()
    }


def _journal_schema(database: Path) -> dict[str, list[tuple[str, str]]]:
    """Each journal's table text, indexes and triggers (by name: the triggers' order already
    differed after 0.8.31's downgrade, which created the edited ones again; the rebuild keeps
    the order it finds and checks it)."""

    return {
        table: _query(
            database,
            "SELECT type || ':' || name, sql FROM sqlite_master WHERE tbl_name = ? "
            "AND sql IS NOT NULL ORDER BY type, name",
            table,
        )
        for table in _JOURNALS
    }


@pytest.mark.migration_round_trip
@pytest.mark.default_compression_threshold
def test_a_converted_database_downgrades_with_every_value_back_as_text(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    _seed(factory, engine)  # written with compression off: every value is text
    plain = _values(database)
    compressed_text.set_compression_enabled(True)
    result = DatabaseCompressionService(factory, database_path=None).execute(chunk_rows=50)
    engine.dispose()
    assert result.document()["status"] == "completed"
    stored = _query(
        database,
        "SELECT (SELECT count(*) FROM file_transaction_events WHERE payload_compressed IS NOT "
        "NULL), (SELECT count(*) FROM inventory_records WHERE fingerprint_shared = 1), "
        "(SELECT count(*) FROM provider_results WHERE typeof(payload) = 'blob')",
    )[0]
    assert stored[0] == len(plain["file_transaction_events"]) and stored[1] == 1 and stored[2] > 0

    command.downgrade(_config(database), _PREVIOUS)

    assert _query(database, "SELECT version_num FROM alembic_version") == [(_PREVIOUS,)]
    assert _values(database) == plain
    assert all(isinstance(row[-1], str) for rows in _values(database).values() for row in rows), (
        "every value is text again"
    )
    reference = tmp_path / "at-0090.sqlite3"
    command.upgrade(_config(reference), _PREVIOUS)
    assert _journal_schema(database) == _journal_schema(reference)
    assert _query(database, "PRAGMA integrity_check") == [("ok",)]
    leftovers = _query(
        database, "SELECT name FROM sqlite_master WHERE name LIKE '%0091_downgrade%'"
    )
    assert leftovers == []

    # And up again: the database converts as before.
    command.upgrade(_config(database), "head")
    assert _values(database) == plain


@pytest.mark.migration_round_trip
@pytest.mark.default_compression_threshold
def test_a_journal_row_the_original_check_refuses_rolls_the_downgrade_back(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    _seed(factory, engine)
    compressed_text.set_compression_enabled(True)
    DatabaseCompressionService(factory, database_path=None).execute(chunk_rows=50)
    engine.dispose()
    # A compressed payload the journal's original CHECK refuses, written while its update guard
    # is briefly away (as a raw edit could).
    connection = sqlite_library.connect(database)
    try:
        register_sqlite_validation_functions(connection)
        guard = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'file_transaction_events_update_guard'"
        ).fetchone()[0]
        connection.execute("DROP TRIGGER file_transaction_events_update_guard")
        connection.execute(
            "UPDATE file_transaction_events SET payload_compressed = ? WHERE sequence = "
            "(SELECT max(sequence) FROM file_transaction_events)",
            (compressed_text.encode('{"broken": "' + "x" * 600 + '"}', enabled=True),),
        )
        connection.execute(guard)
        connection.commit()
    finally:
        connection.close()
    blobs = (
        "SELECT (SELECT count(*) FROM file_transaction_events WHERE payload_compressed IS NOT "
        "NULL), (SELECT count(*) FROM provider_results WHERE typeof(payload) = 'blob')"
    )
    converted = _query(database, blobs)

    with pytest.raises(Exception, match="quick_check of file_transaction_events"):
        command.downgrade(_config(database), _PREVIOUS)

    # Alembic commits each revision on SQLite: the later revisions went down, and 0091's own
    # downgrade rolled back whole (every value still compressed, the journal as 0091 left it).
    assert _query(database, "SELECT version_num FROM alembic_version") == [
        ("0091_compressed_documents",)
    ]
    assert _query(database, blobs) == converted
    assert _query(
        database,
        "SELECT count(*) FROM pragma_table_info('file_transaction_events') "
        "WHERE name = 'payload_compressed'",
    ) == [(1,)]
    assert _query(database, "SELECT name FROM sqlite_master WHERE name LIKE '%0091_down%'") == []
