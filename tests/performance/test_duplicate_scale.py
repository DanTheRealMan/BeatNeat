"""Scale diagnostics for read-only duplicate evidence."""

from __future__ import annotations

import hashlib
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import insert

from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import FingerprintModel, InventoryRecordModel

# Scale proofs are slow and time-bound; select them with -m performance and skip them in
# fast local runs with -m "not performance" (docs/development.md).
pytestmark = pytest.mark.performance


def test_high_duplication_group_remains_sql_counted_and_member_bounded(tmp_path: Path) -> None:
    total_members = 10_000
    member_limit = 256
    session_factory = create_session_factory(create_database(tmp_path / "duplicates.sqlite3"))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    payload = "shared-algorithm-2-fingerprint"
    synthetic_root = (tmp_path / "synthetic").resolve()
    with session_factory() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=180_000,
            fingerprint_payload=payload,
            fingerprint_digest=hashlib.sha256(payload.encode()).hexdigest(),
            generated_at=now,
        )
        session.add(fingerprint)
        session.flush()
        session.execute(
            insert(InventoryRecordModel),
            [
                {
                    "path": str(synthetic_root / f"track-{index:05}.mp3"),
                    "normalized_path": normalize_path(synthetic_root / f"track-{index:05}.mp3"),
                    "filename": f"track-{index:05}.mp3",
                    "size_bytes": 1_000_000 + index,
                    "modified_time_ns": index + 1,
                    "status": "ok",
                    "discovered_at": now,
                    "artwork_count": 0,
                    "metadata_state": "read",
                    "fingerprint_state": "ready",
                    "provider_lookup_state": "not_started",
                    "current_fingerprint_id": fingerprint.id,
                    "identification_state": "not_started",
                    "recording_confidence_band": "unmatched",
                    "release_confidence_band": "unmatched",
                    "review_state": "not_ready",
                    "candidate_count": 0,
                }
                for index in range(total_members)
            ],
        )
        session.commit()

    service = DuplicateAnalysisService(session_factory)
    tracemalloc.start()
    try:
        assert service.count_groups() == 1
        groups = service.list_groups(limit=1, member_limit=member_limit)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert len(groups) == 1
    assert groups[0].total_members == total_members
    assert len(groups[0].members) == member_limit
    assert groups[0].members_truncated
    assert not groups[0].source_removal_authorized
    assert peak_bytes < 12 * 1024 * 1024
