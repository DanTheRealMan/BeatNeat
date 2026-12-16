"""Migration 0087: the structured why of a research candidate (0.8.25, part W).

Upgrade, downgrade and upgrade again: the nullable ``why_json`` column comes and goes, the
candidates and their sentences stay, and a downgraded database maps every candidate from its
sentence again (nothing else depended on the column).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy import inspect as sql_inspect

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

DOWN = "0086_tool_run_workflow_history"
HEAD = "0087_candidate_why"


def _plain(database: Path) -> Engine:
    """An engine on the SQLite library the application uses (bundled where active).

    Two SQLite libraries on one database file in one process release each other's POSIX
    locks on Linux ("disk I/O error" on the CI runners, 0.8.25).
    """

    return create_engine(f"sqlite:///{database}", module=sqlite_library.dbapi())


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _columns(database: Path) -> set[str]:
    plain = _plain(database)
    try:
        return {
            column["name"] for column in sql_inspect(plain).get_columns("identification_candidates")
        }
    finally:
        plain.dispose()


def _seed(database: Path) -> str:
    engine = create_database(database)
    factory = create_session_factory(engine)
    path = database.parent / "song.mp3"
    with factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=1, status="ok"
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="acoustid+musicbrainz",
                    provider_recording_id="r1",
                    provider_release_id=None,
                    title="Afterglow",
                    artist="Neon Atlas",
                    album="Copper Sky",
                    release_group_id=None,
                    release_date="1979",
                    original_release_date="1979",
                    edition=None,
                    source_url=None,
                    confidence_score=0.9,
                    rank=1,
                    query_summary=(
                        "Chromaprint matched an AcoustID recording; MusicBrainz supplied "
                        "recording and release context. Human review remains required."
                    ),
                    retrieved_at=datetime(2026, 11, 2, tzinfo=UTC),
                ),
            ),
        )[0]
        session.commit()
    engine.dispose()
    return candidate.id


def test_migration_0087_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    candidate_id = _seed(database)
    assert "why_json" in _columns(database)
    plain = _plain(database)
    with plain.connect() as connection:
        recorded = connection.execute(
            text("select why_json from identification_candidates where id = :id"),
            {"id": candidate_id},
        ).scalar_one()
    plain.dispose()
    assert recorded is not None and recorded.startswith('{"v":2,')
    config = _config(database)
    started = time.perf_counter()
    command.downgrade(config, DOWN)
    assert "why_json" not in _columns(database)
    plain = _plain(database)
    with plain.connect() as connection:
        summary = connection.execute(
            text("select query_summary from identification_candidates where id = :id"),
            {"id": candidate_id},
        ).scalar_one()
        assert summary.startswith("Chromaprint matched")
    plain.dispose()
    # Up to the head: the ORM below reads every later column too (0.8.x: migration 0090).
    command.upgrade(config, "head")
    assert time.perf_counter() - started < 30
    assert "why_json" in _columns(database)
    # The re-added column is empty: the candidate reads as mapped from its sentence.
    factory = create_session_factory(_plain(database))
    with factory() as session:
        document = IdentificationReviewRepository(session).why_document(candidate_id)
    assert document is not None and document.origin == "mapped"
    assert document.kind == "fingerprint_match"
