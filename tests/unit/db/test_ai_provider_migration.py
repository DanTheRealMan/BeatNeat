"""Provider selection is durable and older evidence survives the schema change."""

from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database

PREVIOUS = "0101_decode_verifications"
INSERT = (
    "INSERT INTO ai_research_reports (track_key, provider, model, prompt_version, "
    "status, dossier, document, created_at) VALUES ('tags:example', ?, 'model', 'v1', "
    "'answered', 'example', '{}', '2026-11-22')"
)


@pytest.mark.migration_round_trip
def test_provider_migration_keeps_legacy_evidence_and_checks_new_rows(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, PREVIOUS)
    connection = sqlite_library.connect(path)
    try:
        connection.execute(INSERT, ("claude",))
        connection.commit()
    finally:
        connection.close()

    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS)
    command.upgrade(config, "head")
    connection = sqlite_library.connect(path)
    try:
        assert list(connection.execute("SELECT provider, dossier FROM ai_research_reports")) == [
            ("claude", "example")
        ]
        connection.execute(INSERT, ("openai",))
        connection.execute(INSERT, ("lm_studio",))
        connection.execute(INSERT, ("xai",))
        connection.execute(INSERT, ("openai_compatible",))
        for provider in ("unrecognized", "gemini"):
            with pytest.raises(_errors()):
                connection.execute(INSERT, (provider,))
        with pytest.raises(_errors()):
            connection.execute(INSERT, ("openai",))
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="newer providers"):
        command.downgrade(config, PREVIOUS)
    connection = sqlite_library.connect(path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM ai_research_reports").fetchone() == (5,)
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_provider_migration_rolls_back_when_a_report_has_an_orphan(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(path), PREVIOUS)
    with sqlite_library.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(INSERT, ("claude",))
        connection.execute("UPDATE ai_research_reports SET inventory_record_id = 999")

    with pytest.raises(RuntimeError, match="foreign-key validation failed for ai_research_reports"):
        create_database(path).dispose()

    with sqlite_library.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            PREVIOUS,
        )
        assert connection.execute(
            "SELECT provider, inventory_record_id FROM ai_research_reports"
        ).fetchall() == [("claude", 999)]
        # The original provider constraint is still in force after the failed rebuild.
        with pytest.raises(_errors()):
            connection.execute(INSERT, ("openai",))
