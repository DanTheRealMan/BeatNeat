"""Migration 0083_cover_facts (0.8.14), on the real chain: the cover facts table, its shape
check (statuses, sources, fixed-width UTC times, hexadecimal hashes, the facts each status
carries), its key (one row per inventory record, deleted with the record), the trigger that
deletes a row when its record's size or modification time changes (and only then), no index on
the inventory, the repository's writes (stored only for the record's current identity) and reads
on the migrated table, an upgrade from 0082 with inventory rows in place, the downgrade (derived
facts: the trigger and the table are dropped) and the upgrade again."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from beatneat.db import sqlite_library
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.domain.cover_facts import FACTS_VERSION, CoverFacts

PREVIOUS = "0082_library_statistics_snapshots"
REVISION = "0083_cover_facts"
_AT = "2026-11-10T12:00:00.000000+00:00"
_SHA = "ab" * 32
_HASH = "0123456789abcdef"


def _errors() -> tuple[type[BaseException], ...]:
    return sqlite_library.error_types(sqlite3.DatabaseError)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _inventory(connection: Any, record_id: int) -> None:
    connection.execute(
        "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, discovered_at, artwork_count) VALUES (?, ?, ?, ?, 100, 5, "
        "'ok', '2026-11-10 12:00:00', 1)",
        (record_id, f"C:\\m\\{record_id}.mp3", f"c:\\m\\{record_id}.mp3", f"{record_id}.mp3"),
    )


def _insert(connection: Any, **overrides: Any) -> None:
    row = {
        "record": 1,
        "version": FACTS_VERSION,
        "status": "picture",
        "width": 600,
        "height": 600,
        "bytes": 1234,
        "mime": "image/jpeg",
        "sha": _SHA,
        "hash": _HASH,
        "source": "read",
        "at": _AT,
        **overrides,
    }
    connection.execute(
        "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
        "facts_version, status, width, height, byte_count, mime_type, sha256, fingerprint, "
        "source, read_at) VALUES (:record, 100, 5, :version, :status, :width, :height, :bytes, "
        ":mime, :sha, :hash, :source, :at)",
        row,
    )


def _objects(path: Path) -> set[str]:
    connection = sqlite_library.connect(path)
    try:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE (tbl_name = 'cover_facts' "
                "AND name NOT LIKE 'sqlite_autoindex%') "
                "OR name = 'trg_cover_facts_stale_identity'"
            )
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_0083_cover_facts_shape_key_and_round_trip(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert _objects(database) == set()
    connection = sqlite_library.connect(database)
    try:
        for record_id in (1, 2, 3):
            _inventory(connection, record_id)
        connection.commit()
    finally:
        connection.close()

    # An upgrade with inventory rows in place adds the empty table beside them.
    command.upgrade(config, REVISION)
    assert _objects(database) == {"cover_facts", "trg_cover_facts_stale_identity"}
    connection = sqlite_library.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("SELECT COUNT(*) FROM inventory_records").fetchone()[0] == 3
        _insert(connection)
        _insert(
            connection,
            record=2,
            status="no_picture",
            width=None,
            height=None,
            bytes=None,
            mime=None,
            sha=None,
            hash=None,
            source="scan",
        )
        _insert(
            connection, record=3, status="picture_unreadable", width=None, height=None, hash=None
        )
        for overrides in (
            {"record": 1},  # one row per record
            {"record": 99},  # no such inventory record
            {"status": "maybe"},
            {"source": "plex"},
            {"at": "2026-11-10T12:00:00+00:00"},  # not fixed-width
            {"at": "2026-11-10T06:00:00.000000-06:00"},  # not UTC
            {"version": 0},
            {"width": 0},
            {"width": None},  # a picture needs its size
            {"height": None},
            {"sha": None},
            {"sha": "AB" * 32},  # lowercase hexadecimal only
            {"sha": "ab" * 31},
            {"hash": "zz" * 8},
            {"hash": "0123"},
            {"mime": "x" * 65},
            {"bytes": -1},
            {"status": "no_picture"},  # no picture carries no size, bytes or hashes
            {"status": "tag_unreadable", "width": None, "height": None, "hash": None},
            {"status": "picture_unreadable"},  # no size or hash without a readable header
        ):
            with pytest.raises(_errors()):
                _insert(connection, **{"record": 4, **overrides})
        # No index is added to the inventory.
        assert not connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'inventory_records' AND sql LIKE '%size_bytes%'"
        ).fetchall()
        # A change of the record's size or modification time deletes its facts (a scan saw the
        # file change, a write's projection); any other update, or setting the same values,
        # keeps them.
        connection.execute("UPDATE inventory_records SET title = 'x', status = 'ok' WHERE id = 2")
        connection.execute("UPDATE inventory_records SET size_bytes = 100, modified_time_ns = 5")
        assert connection.execute("SELECT count(*) FROM cover_facts").fetchone()[0] == 3
        connection.execute("UPDATE inventory_records SET modified_time_ns = 6 WHERE id = 2")
        assert [
            row[0] for row in connection.execute("SELECT inventory_record_id FROM cover_facts")
        ] == [1, 3]
        connection.execute("UPDATE inventory_records SET modified_time_ns = 5 WHERE id = 2")
        _insert(
            connection,
            record=2,
            status="no_picture",
            width=None,
            height=None,
            bytes=None,
            mime=None,
            sha=None,
            hash=None,
            source="scan",
        )
        # The row goes with its inventory record.
        connection.execute("DELETE FROM inventory_records WHERE id = 3")
        connection.commit()
        assert [
            row[0] for row in connection.execute("SELECT inventory_record_id FROM cover_facts")
        ] == [1, 2]
    finally:
        connection.close()

    # The repository writes (replaces) and reads the migrated table (at the head: 0084 adds
    # the stale mark the repository clears and counts).
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database}", module=sqlite_library.dbapi())
    try:
        store = CoverFactsStore(sessionmaker(engine))
        stored = store.put_many(
            [
                FactEntry(
                    1, 100, 5, CoverFacts("picture", 300, 300, 99, "image/png", "cd" * 32, None)
                ),
                FactEntry(77, 1, 1, CoverFacts("no_picture")),  # retired record: skipped
                # Read from another identity than the inventory's (the file changed since its
                # scan): skipped, so every stored row is current.
                FactEntry(2, 100, 6, CoverFacts("no_picture")),
            ]
        )
        assert stored == 1
        rows = store.get_many([1, 2, 77])
        assert sorted(rows) == [1, 2]
        assert rows[1].facts.width == 300 and rows[1].facts.fingerprint is None
        assert rows[1].current_for(100, 5) and not rows[1].current_for(100, 6)
        assert rows[2].facts.status == "no_picture" and rows[2].source == "scan"
        assert store.counts() == {
            "rows": 2,
            "stale": 0,
            "status.picture": 1,
            "status.no_picture": 1,
            "source.read": 1,
            "source.scan": 1,
        }
    finally:
        engine.dispose()

    # Derived facts: the downgrade drops the trigger and the table (rows and all); the upgrade
    # adds them again.
    command.downgrade(config, PREVIOUS)
    assert _objects(database) == set()
    command.upgrade(config, REVISION)
    assert _objects(database) == {"cover_facts", "trg_cover_facts_stale_identity"}
