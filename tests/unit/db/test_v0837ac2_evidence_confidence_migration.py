"""0.8.37 part AC2: migration 0098 adds a candidate's evidence confidence (two columns with
plain-SQL CHECKs) and research stores it; the settings profile v82 carries part AC2's settings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from tests.migration_head import HEAD_REVISION, migration_scripts

from beatneat.application import settings_profile
from beatneat.application.evidence_confidence import EvidenceConfidence
from beatneat.application.settings_profile import PROFILE_SCHEMA
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem

MIGRATION = next(
    script.module
    for script in migration_scripts().walk_revisions()
    if script.revision.endswith("_candidate_evidence_confidence")
)
_NOW = datetime(2026, 11, 22, tzinfo=UTC)


def _columns(path: Path) -> set[str]:
    connection = sqlite_library.connect(str(path))
    try:
        return {
            str(row[1])
            for row in connection.execute("PRAGMA table_xinfo(identification_candidates)")
        }
    finally:
        connection.close()


def test_a_new_database_has_the_columns(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    assert {"evidence_confidence", "evidence_confidence_json"} <= _columns(path)
    connection = sqlite_library.connect(str(path))
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            HEAD_REVISION,
        )
        # No CHECK: SQLite would test it against every existing candidate row at the upgrade.
        sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'identification_candidates'"
        ).fetchone()[0]
        assert "evidence_confidence FLOAT" in sql
        assert "evidence_confidence_json TEXT" in sql
    finally:
        connection.close()


def test_the_migration_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.downgrade(config, MIGRATION.down_revision)
    assert "evidence_confidence" not in _columns(path)
    command.upgrade(config, "head")
    assert "evidence_confidence_json" in _columns(path)
    assert MIGRATION.revision == f"{MIGRATION.NUMBER}_{MIGRATION.NAME}"
    assert MIGRATION.FOREIGN_KEY_CHECK_AFTER is False


def _proposal(provider: str, rank: int, **changes: object) -> CandidateProposal:
    values: dict[str, object] = {
        "provider": provider,
        "provider_recording_id": "rec-1",
        "provider_release_id": "rel-1",
        "title": "Plush",
        "artist": "Stone Temple Pilots",
        "album": "Core",
        "release_group_id": "rg-1",
        "release_date": "1992-09-29",
        "original_release_date": None,
        "edition": None,
        "source_url": None,
        "confidence_score": 0.97,
        "rank": rank,
        "query_summary": "Chromaprint matched an AcoustID recording",
        "retrieved_at": _NOW,
        "evidence": (
            EvidenceItem(
                source="MusicBrainz",
                kind="duration_integrity",
                supports=True,
                weight=0.6,
                summary="The file's length matches.",
                source_url=None,
                retrieved_at=_NOW,
            ),
        ),
    }
    values.update(changes)
    return CandidateProposal(**values)  # type: ignore[arg-type]


def test_research_stores_the_evidence_confidence_beside_each_candidate(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "Stone Temple Pilots - Plush.mp3"
    with factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=1, status="ok"
        )
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                _proposal("acoustid+musicbrainz", 1),
                _proposal("manual-values", 2, query_summary="Reviewer-supplied values"),
            ),
        )
        session.commit()
    with factory() as session:
        rows = {
            row.provider: row
            for row in session.query(IdentificationCandidateModel).order_by("rank").all()
        }
    stored = rows["acoustid+musicbrainz"]
    assert stored.evidence_confidence is not None and 0 <= stored.evidence_confidence <= 1
    document = json.loads(stored.evidence_confidence_json or "{}")
    assert document["v"] == 1 and set(document["values"]) == {"song", "album", "date"}
    assert "fingerprint" in document["supports"]["song"]
    parsed = EvidenceConfidence.from_json(stored.evidence_confidence_json)
    assert parsed is not None and parsed.overall == pytest.approx(stored.evidence_confidence)
    # A reviewer's own values are no research proposal.
    assert rows["manual-values"].evidence_confidence is None


def test_v81_profiles_predate_part_ac2() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v112"
    assert {
        "research_fingerprint_leads",
        "research_tag_match_rerun",
        "research_repeat_failure_backoff",
    } == settings_profile.V0837AC2_PROFILE_FIELDS
    assert set(settings_profile._V81_PORTABLE_FIELDS) == (
        set(settings_profile._V82_PORTABLE_FIELDS) - settings_profile.V0837_PROFILE_FIELDS
    )
    assert settings_profile.V0837AC2_PROFILE_FIELDS <= settings_profile.V0837_PROFILE_FIELDS
