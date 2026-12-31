"""Bounded on-demand exact-byte duplicate classification."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysisService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository


def _same_fingerprint_inventory(tmp_path: Path, payloads: tuple[bytes, ...]):
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = tuple(tmp_path / f"track-{index}.mp3" for index in range(len(payloads)))
    fingerprint_payload = "shared-algorithm-2-fingerprint"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path, payload in zip(paths, payloads, strict=True):
            path.write_bytes(payload)
            source = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=source.st_size,
                modified_time_ns=source.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=fingerprint_payload,
                duration_seconds=180.0,
                generated_at=datetime(2026, 7, 26, tzinfo=UTC),
                algorithm_version="2",
            )
        session.commit()
    digest = hashlib.sha256(fingerprint_payload.encode()).hexdigest()
    return session_factory, paths, digest


def test_exact_duplicate_analysis_classifies_only_matching_full_file_bytes(tmp_path: Path) -> None:
    session_factory, paths, digest = _same_fingerprint_inventory(
        tmp_path,
        (b"identical audio bytes", b"identical audio bytes", b"different audio bytes"),
    )

    outcome = ExactDuplicateAnalysisService(session_factory).classify(digest)

    assert outcome.total_candidates == 3
    assert outcome.hashed_members == 3
    assert not outcome.cancelled
    assert outcome.stale_paths == ()
    assert outcome.unavailable_paths == ()
    assert len(outcome.exact_groups) == 1
    group = outcome.exact_groups[0]
    assert group.evidence_kind == "exact_bytes_sha256"
    assert group.members == paths[:2]
    assert group.size_bytes == len(b"identical audio bytes")
    assert not group.source_removal_authorized
    assert not outcome.source_removal_authorized


def test_exact_duplicate_analysis_rejects_changed_live_source(tmp_path: Path) -> None:
    session_factory, paths, digest = _same_fingerprint_inventory(tmp_path, (b"same", b"same"))
    paths[1].write_bytes(b"changed after inventory")

    outcome = ExactDuplicateAnalysisService(session_factory).classify(digest)

    assert outcome.hashed_members == 1
    assert outcome.stale_paths == (paths[1],)
    assert outcome.exact_groups == ()


def test_exact_duplicate_analysis_is_cancellable(tmp_path: Path) -> None:
    session_factory, _paths, digest = _same_fingerprint_inventory(tmp_path, (b"same", b"same"))

    outcome = ExactDuplicateAnalysisService(session_factory).classify(
        digest, is_cancelled=lambda: True
    )

    assert outcome.cancelled
    assert outcome.hashed_members == 0
    assert outcome.exact_groups == ()


def test_exact_duplicate_analysis_includes_every_candidate_and_named_file(tmp_path: Path) -> None:
    session_factory, paths, digest = _same_fingerprint_inventory(tmp_path, (b"same",) * 257)
    service = ExactDuplicateAnalysisService(session_factory)
    for result in (service.classify(digest), service.classify_paths(paths)):
        assert result.hashed_members == result.total_candidates == 257
        (group,) = result.exact_groups
        assert set(group.members) == set(paths)
        assert not group.source_removal_authorized


def test_exact_duplicate_analysis_rejects_symbolic_link_members(tmp_path: Path) -> None:
    session_factory, paths, digest = _same_fingerprint_inventory(tmp_path, (b"same", b"same"))
    target = tmp_path / "linked-target.mp3"
    target.write_bytes(b"same")
    paths[1].unlink()
    try:
        paths[1].symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symbolic links unavailable: {exc}")
    source = target.stat()
    with session_factory() as session:
        model = InventoryRepository(session)._require_inventory_model(paths[1])
        model.size_bytes = source.st_size
        model.modified_time_ns = source.st_mtime_ns
        session.commit()

    outcome = ExactDuplicateAnalysisService(session_factory).classify(digest)

    assert outcome.hashed_members == 1
    assert outcome.unavailable_paths == (paths[1],)
    assert outcome.exact_groups == ()


def test_exact_duplicate_analysis_rejects_open_handle_identity_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, paths, digest = _same_fingerprint_inventory(tmp_path, (b"same", b"same"))
    real_samestat = os.path.samestat

    def mismatched_selected_path(left: os.stat_result, right: os.stat_result) -> bool:
        if left.st_ino == paths[1].stat().st_ino:
            return False
        return real_samestat(left, right)

    monkeypatch.setattr(os.path, "samestat", mismatched_selected_path)

    outcome = ExactDuplicateAnalysisService(session_factory).classify(digest)

    assert outcome.hashed_members == 1
    assert outcome.stale_paths == (paths[1],)
    assert outcome.exact_groups == ()
