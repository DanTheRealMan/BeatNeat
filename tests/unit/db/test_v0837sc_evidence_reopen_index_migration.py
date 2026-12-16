"""The index of the evidence that reopens an approved copy (0.8.37, part SC), on the real chain.

``library.approved_contradictions.audit`` reads the approved copies research flagged for reopening
(ruling bi): the ``va_library_copy_reopen`` evidence of proposed and approved candidates. Without
an index on the evidence kind the read walked every proposed candidate's evidence (about a minute
on production's copy). The revision (``*_evidence_reopen_index``) adds a partial index of that one
kind; the read names it, so its plan is one walk of the index whatever the statistics say. These
tests prove the round trip, the plan and that the read finds exactly the flags it found before.

The revision is found by its name, so its number lives in the migration alone.
"""

from __future__ import annotations

import importlib
import uuid
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from tests.unit.automation.test_v0796a_approved_contradictions import _EARLY, _copy
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.automation import approved_contradiction_operations as operations_module
from beatneat.automation.approved_contradiction_operations import (
    REOPEN_EVIDENCE_INDEX,
    REOPEN_FLAGS_SQL,
    ApprovedContradictionOperations,
)
from beatneat.config import UserSettings
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)


def _migration() -> ModuleType:
    versions = resources.files("beatneat.db.migrations.versions")
    (name,) = [
        entry.name.removesuffix(".py")
        for entry in versions.iterdir()
        if entry.name.endswith("_evidence_reopen_index.py")
    ]
    return importlib.import_module(f"beatneat.db.migrations.versions.{name}")


MIGRATION = _migration()
REVISION: str = MIGRATION.revision
PREVIOUS: str = MIGRATION.down_revision
_NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def _indexes(database: Path) -> dict[str, str]:
    connection = sqlite_library.connect(database)
    try:
        return {
            str(name): str(sql)
            for name, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'candidate_evidence' AND sql IS NOT NULL"
            )
        }
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_the_revision_adds_the_partial_index_and_round_trips(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    assert REOPEN_EVIDENCE_INDEX not in _indexes(database)
    command.upgrade(config, REVISION)
    indexes = _indexes(database)
    assert indexes[REOPEN_EVIDENCE_INDEX] == MIGRATION.INDEX_SQL
    assert "WHERE kind = 'va_library_copy_reopen'" in indexes[REOPEN_EVIDENCE_INDEX]
    assert MIGRATION.FOREIGN_KEY_CHECK_AFTER is False
    command.downgrade(config, PREVIOUS)
    assert REOPEN_EVIDENCE_INDEX not in _indexes(database)
    command.upgrade(config, REVISION)
    assert REOPEN_EVIDENCE_INDEX in _indexes(database)


def _flag(
    factory: Any,
    flagging: str,
    reopened: str,
    *,
    status: str,
    kind: str = "va_library_copy_reopen",
) -> None:
    """Research's evidence on ``flagging``'s candidate (``status``) naming ``reopened``."""

    with factory() as session:
        record = session.query(InventoryRecordModel).filter_by(path=flagging).one()
        candidate_id = str(uuid.uuid4())
        session.add(
            IdentificationCandidateModel(
                id=candidate_id,
                inventory_record_id=record.id,
                identification_run_id=None,
                provider="musicbrainz-deep-research",
                title="Song",
                artist="Act",
                album="Album",
                confidence_score=0.5,
                rank=2,
                status=status,
                query_summary="Deep Research.",
                retrieved_at=_NOW,
            )
        )
        session.flush()
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate_id,
                source="research",
                kind=kind,
                supports=False,
                weight=0.0,
                summary=f"Reopen: {reopened}",
                retrieved_at=_NOW,
            )
        )
        session.commit()


class _Service:
    def __init__(self, factory: Any) -> None:
        self.session_factory = factory
        self._user_settings = UserSettings()

    def _settings(self) -> UserSettings:
        return self._user_settings


def test_the_reopen_flags_read_walks_the_index_and_finds_every_flag(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    factory = create_session_factory(create_database(database))
    root = tmp_path / "Music"
    paths = [
        _copy(
            factory,
            root / f"f{index}",
            f"copy-{index}",
            title=f"Song {index}",
            artist="Act",
            album="Album",
            album_artist="Act",
            date="1990",
            decided_at=_EARLY,
        )
        for index in range(6)
    ]
    _flag(factory, paths[0], paths[3], status="proposed")
    _flag(factory, paths[1], paths[4], status="approved")
    _flag(factory, paths[2], paths[5], status="rejected")  # a rejected candidate flags nothing
    _flag(factory, paths[2], paths[5], status="proposed", kind="va_library_copy")  # another kind
    flags = ApprovedContradictionOperations(_Service(factory))._reopen_flags()  # type: ignore[arg-type]
    assert flags == {paths[3]: paths[0], paths[4]: paths[1]}

    # The plan walks the partial index first (named: never a walk of every candidate's
    # evidence), then finds each candidate and file by key, whatever the statistics say.
    with factory() as session:
        for analyzed in (False, True):
            if analyzed:
                session.execute(text("ANALYZE"))
                session.commit()
            plan = [
                str(row[-1])
                for row in session.execute(text("EXPLAIN QUERY PLAN " + REOPEN_FLAGS_SQL))
            ]
            assert plan[0].startswith("SCAN e USING INDEX " + REOPEN_EVIDENCE_INDEX), plan
            assert plan[1].startswith("SEARCH c USING INDEX"), plan
            assert plan[2].startswith("SEARCH i USING INTEGER PRIMARY KEY"), plan
            assert len(plan) == 3, plan

    # Without the index the read refuses instead of walking the evidence.
    with factory() as session:
        session.execute(text(f"DROP INDEX {REOPEN_EVIDENCE_INDEX}"))
        session.commit()
    with pytest.raises(Exception, match="no such index"):
        ApprovedContradictionOperations(_Service(factory))._reopen_flags()  # type: ignore[arg-type]
    assert operations_module.REOPEN_EVIDENCE_INDEX == MIGRATION.INDEX
