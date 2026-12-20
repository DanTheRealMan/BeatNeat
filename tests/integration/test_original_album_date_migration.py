"""Adversarial migration coverage for original-album date authority."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from beatneat.db import sqlite_library


def _migration_config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _columns(database_path: Path) -> set[str]:
    with sqlite_library.connect(database_path) as connection:
        return {row[1] for row in connection.execute("PRAGMA table_info(review_decisions)")}


def _candidate_columns(database_path: Path) -> set[str]:
    with sqlite_library.connect(database_path) as connection:
        return {
            row[1] for row in connection.execute("PRAGMA table_info(identification_candidates)")
        }


def _insert_decision(
    database_path: Path, *, proposed_date: str | None, proposed_composer: str | None = None
) -> None:
    with sqlite_library.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO review_decisions (
                id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
                provider, provider_recording_id, provider_release_id, proposed_title,
                proposed_artist, proposed_album, proposed_date, proposed_composer,
                confidence_score, decided_at
            ) VALUES (?, ?, 1, ?, ?, 'approved', NULL, 'test', NULL, NULL,
                      'Title', 'Artist', 'Album', ?, ?, 0.9, '2026-08-09 12:00:00')
            """,
            (
                "11111111-1111-4111-8111-111111111111",
                "22222222-2222-4222-8222-222222222222",
                "candidate-1",
                "C:/Music/song.mp3",
                proposed_date,
                proposed_composer,
            ),
        )


@pytest.mark.migration_round_trip
def test_original_album_date_migration_upgrades_downgrades_and_reupgrades(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0031_artwork_event_schema_compatibility")
    assert "proposed_date" not in _columns(database_path)

    command.upgrade(config, "head")
    assert "proposed_date" in _columns(database_path)

    command.downgrade(config, "0031_artwork_event_schema_compatibility")
    assert "proposed_date" not in _columns(database_path)

    command.upgrade(config, "head")
    assert "proposed_date" in _columns(database_path)


@pytest.mark.migration_round_trip
def test_researched_credit_migration_adds_and_removes_candidate_and_decision_fields(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0032_original_album_date_authority")
    assert "composer" not in _candidate_columns(database_path)

    command.upgrade(config, "head")
    assert {"genre", "composer", "producer", "publisher"} <= _candidate_columns(database_path)
    assert {
        "proposed_genre",
        "proposed_composer",
        "proposed_producer",
        "proposed_publisher",
    } <= _columns(database_path)

    command.downgrade(config, "0032_original_album_date_authority")
    assert "composer" not in _candidate_columns(database_path)


@pytest.mark.parametrize("invalid", ["", "0000", "1974-00", "1974-02-30", "1974/09/13"])
def test_original_album_date_migration_rejects_invalid_partial_dates(
    tmp_path: Path, invalid: str
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    command.upgrade(_migration_config(database_path), "head")

    with pytest.raises(sqlite_library.integrity_error_types(), match="proposed date is invalid"):
        _insert_decision(database_path, proposed_date=invalid)


@pytest.mark.parametrize("valid", [None, "1974", "1974-09", "1974-09-13", "2000-02-29"])
def test_original_album_date_migration_accepts_valid_partial_dates(
    tmp_path: Path, valid: str | None
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    command.upgrade(_migration_config(database_path), "head")

    _insert_decision(database_path, proposed_date=valid)


def test_researched_credit_migration_rejects_blank_supplemental_metadata(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    command.upgrade(_migration_config(database_path), "head")

    with pytest.raises(
        sqlite_library.integrity_error_types(), match="supplemental metadata is invalid"
    ):
        _insert_decision(database_path, proposed_date="1974", proposed_composer="   ")
