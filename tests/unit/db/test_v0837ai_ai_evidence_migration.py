"""Migration 0099_ai_evidence (0.8.37 part AI) on the real chain, and its store's rules: one
answer per question (replaced only by a new answer to it), spend rows only ever added, and the
month's and the run's spend."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.ai_evidence_repository import AiEvidenceStore, month_of
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.ai_evidence import AiUsage

PREVIOUS = "0098_candidate_evidence_confidence"
REVISION = "0099_ai_evidence"
TABLES = {"ai_research_reports", "ai_cover_readings", "ai_evidence_spend"}
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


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
def test_0099_creates_the_tables_with_their_checks_and_round_trips(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert not TABLES & _tables(database)
    command.upgrade(config, REVISION)
    assert _tables(database) >= TABLES
    connection = sqlite_library.connect(database)
    try:
        insert = (
            "INSERT INTO ai_research_reports (track_key, provider, model, prompt_version, "
            "status, dossier, document, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        )
        good = ("tags:" + "a" * 64, "claude", "claude-opus-5-5", "v1", "answered", "x", "{}", "t")
        connection.execute(insert, good)
        for bad in (
            ("tags:" + "b" * 64, "openai", "m", "v1", "answered", "x", "{}", "t"),
            ("tags:" + "c" * 64, "claude", "m", "v1", "maybe", "x", "{}", "t"),
            ("tags:" + "d" * 64, "claude", "m", "v1", "answered", "x", "not json", "t"),
            ("short", "claude", "m", "v1", "answered", "x", "{}", "t"),
        ):
            with pytest.raises(_errors()):
                connection.execute(insert, bad)
        with pytest.raises(_errors()):
            connection.execute(insert, good)  # one answer per question
        with pytest.raises(_errors()):
            connection.execute(
                "INSERT INTO ai_cover_readings (image_sha256, provider, model, prompt_version, "
                "status, document, created_at) VALUES ('abc', 'ollama', 'm', 'v1', 'answered', "
                "'{}', 't')"
            )
        with pytest.raises(_errors()):
            connection.execute(
                "INSERT INTO ai_evidence_spend (feature, provider, model, cost_microusd, month, "
                "recorded_at) VALUES ('research_report', 'claude', 'm', -1, '2026-11', 't')"
            )
        connection.commit()
    finally:
        connection.close()
    command.downgrade(config, PREVIOUS)
    assert not TABLES & _tables(database)
    command.upgrade(config, REVISION)
    assert _tables(database) >= TABLES


def _store(tmp_path: Path) -> AiEvidenceStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return AiEvidenceStore(create_session_factory(engine))


def test_the_store_keeps_one_answer_per_question_and_adds_every_spend(tmp_path: Path) -> None:
    store = _store(tmp_path)
    key = "tags:" + "e" * 64
    usage = AiUsage(input_tokens=1_000, output_tokens=200, web_searches=2)
    common = {
        "track_key": key,
        "provider": "claude",
        "model": "claude-opus-5-5",
        "prompt_version": "ai-research-report-v1",
        "inventory_record_id": None,
        "dossier": "Track to identify: ...",
        "run_id": "r" * 32,
    }
    store.save_report(
        **common,
        status="failed",
        document={},
        error="Claude is busy",
        usage=AiUsage(),
        cost_microusd=0,
        feature_spend=False,
        now=NOW,
    )
    assert store.report(key, "claude", "claude-opus-5-5", "ai-research-report-v1").status == (
        "failed"
    )
    store.save_report(
        **common,
        status="answered",
        document={"summary": "found"},
        error=None,
        usage=usage,
        cost_microusd=26_000,
        now=NOW,
    )
    stored = store.report(key, "claude", "claude-opus-5-5", "ai-research-report-v1")
    assert stored is not None and stored.status == "answered" and stored.error is None
    assert stored.document == {"summary": "found"} and stored.web_searches == 2
    assert store.report(key, "claude", "claude-sonnet-5-5", "ai-research-report-v1") is None
    assert [report.status for report in store.reports_for(track_keys=[key])] == ["answered"]
    sha = "f" * 64
    store.save_reading(
        image_sha256=sha,
        provider="ollama",
        model="gemma4:26b",
        prompt_version="ai-cover-reading-v1",
        width=600,
        height=600,
        status="answered",
        document={"album_title": "X"},
        error=None,
        usage=AiUsage(input_tokens=700, output_tokens=60),
        cost_microusd=0,
        run_id=None,
        now=NOW,
    )
    assert store.readings_for([sha])[0].document == {"album_title": "X"}
    month = month_of(NOW)
    assert store.spent("research_report", month=month, run_id="r" * 32) == (26_000, 26_000)
    assert store.spent("research_report", month="2026-10") == (0, 0)
    summary = store.month_summary(month)
    assert summary["research_report"]["requests"] == 1
    assert summary["research_report"]["web_searches"] == 2
    assert summary["cover_reading"] == {
        "requests": 1,
        "input_tokens": 700,
        "output_tokens": 60,
        "web_searches": 0,
        "cost_microusd": 0,
    }
