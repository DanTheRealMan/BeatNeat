"""0.8.37 part RP: the decode verifications migration on the real chain, and the store's rules
(``db/decode_verify_repository``): a result is current only for the bytes it measured, the summary
counts files changed since they were verified and never verified, and a changed sensitivity
re-judges the stored measurements without a decode.

The revision is read from the migration file itself (found by its name), so renumbering it at the
merge changes nothing here.
"""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    VerificationEntry,
    verification_key,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.decode_verify import DecodeMeasurement, verdict


def _choose(factory: Any, sensitivity: str) -> None:
    """Choose ``sensitivity`` (0.8.64, review T1008h: a verdict is saved only under the
    sensitivity chosen when it is saved)."""

    with factory.begin() as session:
        repository = UserSettingsRepository(session)
        chosen = repository.load().model_copy(update={"decode_verify_sensitivity": sensitivity})
        repository.save(chosen)


def _migration() -> tuple[str, str]:
    folder = resources.files("beatneat.db.migrations.versions")
    names = [
        item.name for item in folder.iterdir() if item.name.endswith("_decode_verifications.py")
    ]
    assert len(names) == 1, names
    module = importlib.import_module(f"beatneat.db.migrations.versions.{names[0][:-3]}")
    return str(module.revision), str(module.down_revision)


REVISION, PREVIOUS = _migration()


def _tables(database: Path) -> set[str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_the_table_is_created_with_its_guards_and_round_trips(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert "decode_verifications" not in _tables(database)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        insert = (
            "INSERT INTO decode_verifications (normalized_path, path, size_bytes, "
            "modified_time_ns, verify_version, status, rules, header_wrong, measurement_document, "
            "findings_document, verified_at, verify_seconds) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?)"
        )
        good = ("k", "K", 1, 2, "decode-verify-v1", "verified", "standard", 0, "{}", "[]", "t", 0.5)
        connection.execute(insert, good)
        for bad in (
            ("k2", *good[1:5], "fine", *good[6:]),  # unknown verdict
            ("k3", *good[1:6], "loose", *good[7:]),  # unknown sensitivity
            ("k4", *good[1:8], "not json", *good[9:]),  # measurement not JSON
            ("k5", *good[1:9], "{}", *good[10:]),  # findings not an array
            ("k6", *good[1:2], -1, *good[3:]),  # negative size
        ):
            with pytest.raises(_errors()):
                connection.execute(insert, bad)
        connection.commit()
    finally:
        connection.close()
    command.downgrade(config, PREVIOUS)
    assert "decode_verifications" not in _tables(database)
    command.upgrade(config, REVISION)
    assert "decode_verifications" in _tables(database)


def _inventory(database: Path, path: str, size: int, mtime: int, status: str = "ok") -> None:
    connection = sqlite_library.connect(database)
    try:
        connection.execute(
            "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, artwork_count, audio_integrity_state, "
            "metadata_state, fingerprint_state, duration_seconds) VALUES "
            "(?, ?, ?, ?, ?, ?, ?, 0, 'not_checked', 'read', 'not_started', 25)",
            (
                path,
                normalize_path(Path(path)),
                Path(path).name,
                size,
                mtime,
                status,
                datetime.now(UTC).isoformat(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def test_the_store_keeps_current_results_and_summarises_the_library(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    root = tmp_path / "Music"
    paths = {name: str(root / f"{name}.mp3") for name in ("clean", "bad", "changed", "new")}
    _inventory(database, paths["clean"], 100, 1)
    _inventory(database, paths["bad"], 200, 2)
    _inventory(database, paths["changed"], 300, 3)  # written after it was verified (below)
    _inventory(database, paths["new"], 400, 5)
    _inventory(database, str(root / "gone.mp3"), 500, 6, status="unavailable")
    factory = create_session_factory(create_database(database))
    store = DecodeVerifyStore(factory)
    clean = DecodeMeasurement(status="decoded", header_seconds=200.0, decoded_seconds=200.0)
    damaged = DecodeMeasurement(
        status="decoded", header_seconds=240.0, decoded_seconds=240.0, decode_errors=3
    )
    entries = [
        VerificationEntry(paths["clean"], 100, 1, clean, verdict(clean, "standard"), "standard"),
        VerificationEntry(paths["bad"], 200, 2, damaged, verdict(damaged, "strict"), "strict"),
        VerificationEntry(paths["changed"], 300, 3, clean, verdict(clean, "standard"), "standard"),
    ]
    assert store.put_many([entries[0], entries[2]]) == 2
    # 0.8.64 (review T1008i): a result is saved only for the bytes the Library has; the file is
    # written (mtime 4) after it was verified.
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET modified_time_ns = 4 WHERE normalized_path = :k"),
            {"k": normalize_path(Path(paths["changed"]))},
        )
    assert store.put_many([entries[2]]) == 0
    _choose(factory, "strict")
    assert store.put_many([entries[1]]) == 1
    _choose(factory, "standard")
    stored = store.get_many(verification_key(path) for path in paths.values())
    assert stored[verification_key(paths["clean"])].current_for(100, 1)
    assert not stored[verification_key(paths["changed"])].current_for(300, 4)
    summary = store.summary()
    assert summary["in_scope"] == 4
    assert summary["duration_seconds"] == 100
    assert summary["verified_current"] == 2
    assert summary["by_status"] == {"damaged": 1, "verified": 1}
    assert summary["damaged"] == 1
    assert summary["changed_since_verified"] == 1
    assert summary["never_verified"] == 1
    assert store.damaged_keys() == frozenset({verification_key(paths["bad"])})
    rows, total = store.page(["damaged"], limit=10)
    assert total == 1 and rows[0].path == paths["bad"]
    assert rows[0].document()["findings"][0]["severity"] == "damage"
    # 3 errors in 4 minutes is damage when strict, worth a look under standard.
    assert store.rejudge("standard") == 1
    assert store.damaged_keys() == frozenset()
    assert store.summary()["by_status"] == {"attention": 1, "verified": 1}
    assert store.rejudge("standard") == 0
    document = json.loads(
        sqlite_library.connect(database)
        .execute(
            "SELECT findings_document FROM decode_verifications WHERE normalized_path = ?",
            (verification_key(paths["bad"]),),
        )
        .fetchone()[0]
    )
    assert document[0]["severity"] == "attention"
    factory.kw["bind"].dispose()
