"""Supported synthetic writable-UAT sandbox seeding."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from beatneat.application.uat_seed import load_synthetic_uat, seed_synthetic_uat
from beatneat.config import AppPaths
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import (
    ArtworkExecutionSnapshotModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository


@pytest.mark.parametrize("name", ["beatneat-uat-supported-seed", "mp3-cleaner-uat-earlier-name"])
def test_seed_builds_review_proposal_through_supported_services_without_authority(
    tmp_path: Path, name: str
) -> None:
    root = tmp_path / name

    result = seed_synthetic_uat(root)

    assert result.root == root.resolve()
    assert result.app_paths == AppPaths.from_base(root.resolve())
    assert result.source_path.is_relative_to(root)
    assert result.backup_directory.is_relative_to(root)
    assert result.evidence_path.is_relative_to(root)
    assert result.source_path.exists()
    source_bytes = result.source_path.read_bytes()
    source_stat = result.source_path.stat()
    assert result.source_sha256 == hashlib.sha256(source_bytes).hexdigest()
    assert result.source_size_bytes == source_stat.st_size
    assert result.source_modified_time_ns == source_stat.st_mtime_ns

    evidence = json.loads(result.evidence_path.read_text(encoding="utf-8"))
    assert evidence == result.as_evidence()
    assert evidence["schema_version"] == 1
    assert evidence["identification"]["run_id"] == result.identification_run_id
    assert evidence["identification"]["candidate_id"] == result.candidate_id

    engine = create_database(result.app_paths.database_path)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
        settings = UserSettingsRepository(session).load()
        roots = RootRepository(session).list_roots()
        decision_count = session.scalar(select(func.count()).select_from(ReviewDecisionModel))
        file_snapshot_count = session.scalar(
            select(func.count()).select_from(ReviewExecutionSnapshotModel)
        )
        artwork_snapshot_count = session.scalar(
            select(func.count()).select_from(ArtworkExecutionSnapshotModel)
        )
    assert len(queue) == 1
    assert queue[0].top_candidate_id == result.candidate_id
    assert queue[0].current_title == "Synthetic Source"
    assert queue[0].proposed_title == "Synthetic Verified Title"
    assert settings.backup_directory == str(result.backup_directory)
    assert settings.path_update_mode == "keep_current"
    assert settings.online_lookup_enabled is False
    assert [record.path for record in roots] == [result.media_directory]
    assert decision_count == 0
    assert file_snapshot_count == 0
    assert artwork_snapshot_count == 0
    assert FileTransactionEventStore(session_factory).list_recent(limit=10) == ()
    assert ArtworkTransactionEventStore(session_factory).list_recent(limit=10) == ()
    engine.dispose()

    assert load_synthetic_uat(root) == result.app_paths


@pytest.mark.parametrize(
    ("root_factory", "message"),
    [
        (lambda tmp_path: Path("beatneat-uat-relative"), "absolute"),
        (lambda tmp_path: tmp_path / "music-library", "beatneat-uat-"),
    ],
)
def test_seed_rejects_unsafe_roots_before_creating_state(
    tmp_path: Path,
    root_factory: object,
    message: str,
) -> None:
    root = root_factory(tmp_path)  # type: ignore[operator]

    with pytest.raises(ValueError, match=message):
        seed_synthetic_uat(root)

    assert not root.exists()


def test_seed_refuses_existing_root_and_launch_rejects_incomplete_or_tampered_state(
    tmp_path: Path,
) -> None:
    existing = tmp_path / "mp3-cleaner-uat-existing"
    existing.mkdir()
    sentinel = existing / "owned.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    with pytest.raises(ValueError, match="must not already exist"):
        seed_synthetic_uat(existing)

    assert sentinel.read_text(encoding="utf-8") == "preserve"
    with pytest.raises(ValueError, match="completed marker"):
        load_synthetic_uat(existing)

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tampered")
    seeded.evidence_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid shape"):
        load_synthetic_uat(seeded.root)

    nested = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nested-tamper")
    document = nested.as_evidence()
    media = document["media"]
    assert isinstance(media, dict)
    media["unexpected"] = "not canonical"
    nested.evidence_path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid fixture paths"):
        load_synthetic_uat(nested.root)


def test_launch_rejects_completed_evidence_while_incomplete_marker_remains(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-incomplete-marker")
    (seeded.root / ".uat-seed-incomplete").write_text(
        "simulated crash before finalization\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="still marked incomplete"):
        load_synthetic_uat(seeded.root)
