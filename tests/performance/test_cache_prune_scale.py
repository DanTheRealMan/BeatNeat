"""0.7.81: the prune's expired-cache phase at scale (50,000 lookup jobs, 20,000 expired entries).

On the 0.7.80 schema each deleted cache entry scanned every lookup job (``provider_lookup_jobs.
cache_entry_id``, ``ON DELETE SET NULL``, had no index): production removed about 10,000 entries
in 1.5 hours beside 483,665 jobs. Here the 0.7.80 schema would scan 50,000 jobs for each of the
20,000 entries, about 7 billion virtual-machine instructions (minutes); with migration 0070's
index the phase takes about a second. The bound leaves room for a loaded machine.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.application.database_retention import PHASE_CACHE, DatabaseRetentionService
from beatneat.db.engine import create_database, create_session_factory

pytestmark = pytest.mark.performance

JOBS = 50_000
EXPIRED = 20_000
LIVE_EVERY = 10
PAYLOAD = '{"payload": "' + "x" * 2_000 + '"}'
BOUND_SECONDS = 60.0
CLOCK = datetime(2026, 10, 24, tzinfo=UTC)


def test_twenty_thousand_expired_entries_beside_fifty_thousand_jobs(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    at = "2026-10-01 00:00:00.000000"
    with engine.begin() as connection:
        fingerprint = connection.execute(
            text(
                "INSERT INTO fingerprints (algorithm, algorithm_version, duration_ms, "
                "fingerprint_payload, fingerprint_digest, generated_at) VALUES "
                "('chromaprint', '1', 180000, 'AQAA', :digest, :at) RETURNING id"
            ),
            {"digest": "0" * 64, "at": at},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
                "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
                "VALUES (:id, :fingerprint, 'musicbrainz', 'recording', :key, :summary, "
                "'succeeded', 1, :at, :at)"
            ),
            [
                {
                    "id": str(uuid.UUID(int=index + 1)),
                    "fingerprint": fingerprint,
                    "key": f"{index:064x}",
                    "summary": f"MusicBrainz recording lookup {index}",
                    "at": at,
                }
                for index in range(JOBS)
            ],
        )
        rows = []
        for index in range(EXPIRED):
            rows.append({"key": f"recording:{index}", "expires": at})
            if index % LIVE_EVERY == 0:
                rows.append({"key": f"recording:live:{index}", "expires": "2026-12-01 00:00:00"})
        connection.execute(
            text(
                "INSERT INTO provider_cache_entries (provider, cache_key, payload, "
                "retrieved_at, expires_at) VALUES ('musicbrainz', :key, :payload, :at, :expires)"
            ),
            [{**row, "payload": PAYLOAD, "at": at} for row in rows],
        )
    service = DatabaseRetentionService(create_session_factory(engine))
    progress: list[tuple[int, int, str]] = []

    started = time.perf_counter()
    result = service.execute(
        clock=CLOCK,
        older_than_days=30,
        run_ids=(),
        plan_id="d" * 64,
        progress=lambda done, total, phase: progress.append((done, total, phase)),
    )
    elapsed = time.perf_counter() - started

    assert result.cache_entries_removed == EXPIRED
    assert result.cache_bytes_removed > EXPIRED * 2_000
    assert elapsed < BOUND_SECONDS, f"{EXPIRED:,} entries took {elapsed:.1f} s"
    cache = [step for step in progress if step[2] == PHASE_CACHE]
    assert cache[0] == (0, EXPIRED, PHASE_CACHE)
    assert cache[-1] == (EXPIRED, EXPIRED, PHASE_CACHE)
    assert len(cache) == 1 + EXPIRED // 5_000
    with engine.connect() as connection:
        left = connection.execute(text("SELECT count(*) FROM provider_cache_entries")).scalar_one()
        jobs = connection.execute(text("SELECT count(*) FROM provider_lookup_jobs")).scalar_one()
    assert left == EXPIRED // LIVE_EVERY
    assert jobs == JOBS
    engine.dispose()
