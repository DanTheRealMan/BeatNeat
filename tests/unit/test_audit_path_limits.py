"""v0.7.60: the read-only path-limit audit of an inventory database (synthetic database)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from scripts.audit_path_limits import (
    audit_inventory,
    audit_journal,
    connect_read_only,
    legacy_names,
    main,
    saved_settings,
)
from sqlalchemy import update

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import ScanRoot

MEDLEY = (
    "Brother\u2019s Gonna Work It Out \u2044 Not Another Drugstore (Planet Nine Mix) \u2044 "
    "Block Rockin\u2019 Beats (The Micronauts Mix) \u2044 Ride The Rhythm \u2044 It\u2019s"
)


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "inventory.sqlite3"
    session_factory = create_session_factory(create_database(database))
    library = tmp_path / "Music"
    rows = {
        library / "Club Style" / "Chemical Brothers - Brothers Gonna Work It Out (Part 1).mp3": (
            MEDLEY,
            "Willie Hutch _ Chemical Brothers",
        ),
        library / "Rock" / "Artist - Song.mp3": ("Song", "Artist"),
    }
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(library), available=True)
        repository = InventoryRepository(session)
        for path, (title, artist) in rows.items():
            record = repository.upsert_discovered_file(
                path=path, size_bytes=10, modified_time_ns=1, status="inspected"
            )
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == record.id)
                .values(title=title, artist=artist)
            )
        UserSettingsRepository(session).save(
            UserSettings(
                naming_template="{artist} - {title}.mp3",
                path_update_mode="standardized",
                backup_directory=str(tmp_path / "Recovery"),
            )
        )
    return database


def test_the_audit_counts_the_production_shape_before_and_after(tmp_path: Path) -> None:
    connection = connect_read_only(_database(tmp_path))
    try:
        settings = saved_settings(connection)
        report = audit_inventory(connection, settings, roots=[tmp_path / "Music"])
        journal = audit_journal(connection)
    finally:
        connection.close()

    counts = report["counts"]
    assert counts["files"] == 2 and counts["rendered"] == 2
    assert counts["rendered_target_legacy_staged_over_255_bytes"] == 1
    assert counts.get("in_place_bounded_over_255_bytes", 0) == 0
    assert report["write_readiness_refusals"] == {}
    assert report["settings"]["naming_template"] == "{artist} - {title}.mp3"
    assert journal["file_applies"] == 0 and journal["bulk_os_error_compensations"] == []


def test_the_database_is_opened_read_only(tmp_path: Path) -> None:
    connection = connect_read_only(_database(tmp_path))
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM inventory_records")
    finally:
        connection.close()


def test_the_legacy_names_of_a_long_name(tmp_path: Path) -> None:
    names = legacy_names("\u00e9" * 120 + ".mp3")
    assert set(names) == {
        "staged_copy",
        "undo_staged_copy",
        "rollback_copy",
        "cover_staged_copy",
        "cover_undo_staged_copy",
    }
    assert names["rollback_copy"].endswith(".mp3.rollback")


def test_main_writes_the_report(tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    assert main(["--database", str(_database(tmp_path)), "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert set(report) == {"inventory", "journal"}
