"""Covering Review indexes preserve proposals and evidence through a schema round trip."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.orm import Session
from tests.integration.test_review_repository import _candidate, _inspected_file
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.application.worker_reads import read_engine
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import register_sql_function
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository, _queue_range_statement
from beatneat.domain.identification import ReviewDossier, ReviewQueueItem

_INDEXES = {"ix_review_candidate_scope", "ix_review_evidence_kind"}


def _indexes(path: Path) -> set[str]:
    with closing(sqlite_library.connect(path)) as connection:
        return {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'index' AND "
                "tbl_name IN ('identification_candidates', 'candidate_evidence')"
            )
        }


def _snapshot(path: Path, candidate_id: str) -> tuple[list[ReviewQueueItem], ReviewDossier | None]:
    with read_engine(str(path)) as engine, Session(engine) as session:
        repository = IdentificationReviewRepository(session)
        return repository.list_full_queue(processes=1), repository.get_dossier(candidate_id)


@pytest.mark.migration_round_trip
def test_review_indexes_round_trip_without_changing_the_queue_or_evidence(tmp_path: Path) -> None:
    revision = next(
        (
            found
            for found in migration_scripts().walk_revisions()
            if found.revision.endswith("_review_queue_indexes")
        ),
        None,
    )
    assert revision is not None, "The Review index migration must be packaged"
    assert isinstance(revision.down_revision, str)
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)
    track = tmp_path / "Track.mp3"
    try:
        _inspected_file(factory, track)
        with factory.begin() as session:
            repository = IdentificationReviewRepository(session)
            stored = repository.replace_candidates(
                track, (replace(_candidate(), release_confidence_score=0.55),)
            )
            candidate_id = stored[0].id
    finally:
        engine.dispose()

    config = _config(path)
    before = _snapshot(path, candidate_id)
    assert len(before[0]) == 1 and before[1] is not None
    assert _indexes(path) >= _INDEXES

    command.downgrade(config, revision.down_revision)
    assert _INDEXES.isdisjoint(_indexes(path))
    assert _snapshot(path, candidate_id) == before

    command.upgrade(config, revision.revision)
    assert _indexes(path) >= _INDEXES
    assert _snapshot(path, candidate_id) == before

    statement = _queue_range_statement(False, False).params(low_id=1, high_id=1024)
    compiled = statement.compile(dialect=dialect(), compile_kwargs={"literal_binds": True})
    parameters = tuple(compiled.params[name] for name in compiled.positiontup or ())
    with closing(sqlite_library.connect(path)) as connection:
        # A raw SQLite connection also needs the application's journal reader.
        register_sql_function(connection)
        plan = connection.execute("EXPLAIN QUERY PLAN " + str(compiled), parameters).fetchall()
        for index in _INDEXES:
            assert any(f"USING COVERING INDEX {index}" in row[-1] for row in plan)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
