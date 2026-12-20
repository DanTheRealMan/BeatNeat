"""Durable recognition attempt receipts on the real Alembic chain."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db.engine import register_sqlite_validation_functions

pytestmark = pytest.mark.migration_round_trip

_PREVIOUS = "0132_plex_playlist_repeats"
_REVISION = "0133_recognition_attempts"
_TABLE = "track_recognition_attempts"
_INSERT = """
    INSERT INTO track_recognition_attempts (
        track_id, track_discovered_at, source_path, source_size_bytes, source_modified_time_ns,
        source_sha256, clip_sha256, provider, cost_microunits, currency,
        cost_cap_microunits, terms_version, quote_source
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 20000, 'synthetic-terms', 'Synthetic invoice')
"""


class _Receipt(NamedTuple):
    track_id: int = 1
    track_discovered_at: str = "2026-11-26 12:00:00.000000"
    source_path: str = "C:/synthetic/receipt.mp3"
    source_size_bytes: int = 123
    source_modified_time_ns: int = 456
    source_sha256: str = "a" * 64
    clip_sha256: str = "b" * 64
    provider: str = "test"
    cost_microunits: int = 5000
    currency: str = "USD"


def _seed(connection: sqlite3.Connection, receipt: _Receipt) -> None:
    connection.execute(
        """
        INSERT INTO inventory_records (
            id, discovered_at, path, normalized_path, size_bytes, modified_time_ns, filename,
            artwork_count, status
        ) VALUES (?, ?, ?, ?, ?, ?, 'receipt.mp3', 0, 'ok')
        """,
        (
            receipt.track_id,
            receipt.track_discovered_at,
            receipt.source_path,
            receipt.source_path.lower(),
            receipt.source_size_bytes,
            receipt.source_modified_time_ns,
        ),
    )
    connection.commit()


def _table_exists(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (_TABLE,)
        ).fetchone()
        is not None
    )


def test_empty_receipt_migration_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        assert not _table_exists(connection)

    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        assert _table_exists(connection)

    command.downgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        assert not _table_exists(connection)

    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        assert _table_exists(connection)


def test_receipt_validation_and_durable_exclusivity(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _PREVIOUS)
    command.upgrade(config, _REVISION)
    receipt = _Receipt()

    with (
        closing(sqlite3.connect(path, timeout=0)) as first,
        closing(sqlite3.connect(path, timeout=0)) as competing,
    ):
        register_sqlite_validation_functions(first)
        first.execute("PRAGMA foreign_keys=ON")
        _seed(first, receipt)
        for invalid, reason in (
            (receipt._replace(source_size_bytes=-1), "source snapshot"),
            (receipt._replace(source_modified_time_ns=1.5), "source snapshot"),
            (receipt._replace(source_path="C:/synthetic/other.mp3"), "source snapshot"),
            (receipt._replace(source_sha256="g" * 64), "ck_recognition_attempt_source"),
            (receipt._replace(clip_sha256=("b" * 64) + "\0extra"), "ck_recognition_attempt_clip"),
            (receipt._replace(provider=" "), "ck_recognition_attempt_provider"),
            (receipt._replace(cost_microunits=-1), "ck_recognition_attempt_cost"),
            (receipt._replace(cost_microunits=2.5), "ck_recognition_attempt_cost"),
            (receipt._replace(currency="usd"), "ck_recognition_attempt_cost"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match=reason):
                first.execute(_INSERT, invalid)
        first.execute(_INSERT, receipt)
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            competing.execute(_INSERT, receipt)
        first.commit()
        competing.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="already reserved"):
            competing.execute(_INSERT, receipt)

    with closing(sqlite3.connect(path)) as reopened:
        register_sqlite_validation_functions(reopened)
        reopened.execute("PRAGMA foreign_keys=ON")
        reopened.execute("PRAGMA recursive_triggers=OFF")
        for insert in (
            _INSERT,
            _INSERT.replace("INSERT", "INSERT OR REPLACE", 1),
            _INSERT.replace("INSERT", "INSERT OR IGNORE", 1),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="already reserved"):
                reopened.execute(insert, receipt._replace(cost_microunits=0, provider="other"))
        for edit in (
            "UPDATE track_recognition_attempts SET cost_microunits = 0",
            "DELETE FROM track_recognition_attempts",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                reopened.execute(edit)

        reopened.execute("UPDATE inventory_records SET size_bytes = 200 WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError, match="already reserved"):
            reopened.execute(_INSERT, receipt._replace(source_size_bytes=200))

        reopened.execute("DELETE FROM inventory_records WHERE id = 1")
        reopened.commit()
        assert reopened.execute(
            "SELECT cost_microunits FROM track_recognition_attempts"
        ).fetchall() == [(receipt.cost_microunits,)]
        later = receipt._replace(
            track_discovered_at="2026-11-27 12:00:00.000000",
            source_sha256="c" * 64,
            cost_microunits=0,
        )
        _seed(reopened, later)
        reopened.execute(_INSERT, later)
        reopened.commit()

    with pytest.raises(RuntimeError, match="discard recognition attempt receipts"):
        command.downgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            _REVISION,
        )
        assert connection.execute("SELECT COUNT(*) FROM track_recognition_attempts").fetchone() == (
            2,
        )


def test_results_are_attributed_to_one_reservation_and_immutable(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(path), _REVISION)
    receipt = _Receipt()
    insert = """
        INSERT INTO track_recognition_results (
            track_id, track_discovered_at, state, charged, title, artist
        ) VALUES (?, ?, ?, ?, ?, ?)
    """
    with closing(sqlite3.connect(path)) as connection:
        register_sqlite_validation_functions(connection)
        _seed(connection, receipt)
        match = (receipt.track_id, receipt.track_discovered_at, "matched", 1, "Song", "Artist")
        with pytest.raises(sqlite3.IntegrityError, match="requires a reserved attempt"):
            connection.execute(insert, match)
        connection.execute(_INSERT, receipt)
        with pytest.raises(sqlite3.IntegrityError, match="ck_recognition_result_shape"):
            connection.execute(insert, (*match[:3], None, *match[4:]))
        connection.execute(insert, match)
        with pytest.raises(sqlite3.IntegrityError, match="already recorded"):
            connection.execute(insert.replace("INSERT", "INSERT OR REPLACE", 1), match)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM track_recognition_results")
        connection.execute("DELETE FROM inventory_records WHERE id = 1")
        assert connection.execute("SELECT title FROM track_recognition_results").fetchall() == [
            ("Song",)
        ]


def test_receipt_trigger_holds_uncertain_cost_but_releases_verified_uncharged_budget(
    tmp_path: Path,
) -> None:
    path = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(path), _REVISION)
    first = _Receipt(provider="audd_prepaid", cost_microunits=15_000)
    second = first._replace(
        track_id=2, source_path="C:/synthetic/second.mp3", source_sha256="c" * 64
    )
    with closing(sqlite3.connect(path)) as connection:
        register_sqlite_validation_functions(connection)
        _seed(connection, first)
        _seed(connection, second)
        connection.execute(_INSERT, first)
        with pytest.raises(sqlite3.IntegrityError, match="recognition spending limit"):
            connection.execute(_INSERT.replace("INSERT", "INSERT OR IGNORE", 1), second)

        connection.execute(
            "INSERT INTO track_recognition_results "
            "(track_id, track_discovered_at, state, charged) VALUES (?, ?, 'unavailable', 0)",
            (first.track_id, first.track_discovered_at),
        )
        connection.execute(_INSERT, second)
        assert connection.execute("SELECT COUNT(*) FROM track_recognition_attempts").fetchone() == (
            2,
        )


def test_receipt_trigger_refuses_the_same_source_bytes_on_a_different_inventory_row(
    tmp_path: Path,
) -> None:
    path = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(path), _REVISION)
    first = _Receipt()
    copied = first._replace(track_id=2, source_path="C:/synthetic/copied.mp3")
    with closing(sqlite3.connect(path)) as connection:
        register_sqlite_validation_functions(connection)
        _seed(connection, first)
        _seed(connection, copied)
        connection.execute(_INSERT, first)
        for sql in (_INSERT, _INSERT.replace("INSERT", "INSERT OR IGNORE", 1)):
            with pytest.raises(sqlite3.IntegrityError, match="already reserved"):
                connection.execute(sql, copied)
