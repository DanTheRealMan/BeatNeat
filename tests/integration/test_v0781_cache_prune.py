"""0.7.81: the prune's expired-cache phase probes an index per entry and reports its progress.

Example: 0.7.78's ``maintenance.database.prune`` removed about 10,000 expired
cache entries in 1.5 hours with the server CPU-bound. ``provider_lookup_jobs.cache_entry_id``
references the cache ``ON DELETE SET NULL`` and had no index, so each deleted entry made SQLite
scan all 483,665 lookup jobs. Migration 0070 indexes it. These tests count SQLite's virtual
machine instructions (``set_progress_handler``, which also counts the foreign-key action's
sub-program): deterministic, and with the index they do not grow with the number of jobs.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event, text

import beatneat.application.database_retention as retention_module
from beatneat.application.database_retention import (
    PHASE_CACHE,
    PHASE_RESEARCH,
    DatabaseRetentionService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.runs_client import progress_line
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory

CLOCK = datetime(2026, 10, 24, tzinfo=UTC)
EXPIRED = "2026-10-01 00:00:00.000000"
LIVE = "2026-12-01 00:00:00.000000"
INDEX = "ix_provider_lookup_jobs_cache_entry"
# Virtual machine instructions per removed entry: about 100 with the index (the batch select,
# the delete and the index probe), about 7 per lookup job without it.
STEPS_PER_ENTRY_BOUND = 1_000
STEP_UNIT = 100


def _seed(engine: Engine, *, jobs: int, expired: int, live_every: int = 0) -> int:
    """``jobs`` lookup jobs (no cache entry, as on production) and ``expired`` expired cache
    entries, a live one after every ``live_every``; returns the live entries."""

    live = 0
    with engine.begin() as connection:
        fingerprint = connection.execute(
            text(
                "INSERT INTO fingerprints (algorithm, algorithm_version, duration_ms, "
                "fingerprint_payload, fingerprint_digest, generated_at) VALUES "
                "('chromaprint', '1', 180000, 'AQAA', :digest, :at) RETURNING id"
            ),
            {"digest": "0" * 64, "at": EXPIRED},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
                "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
                "VALUES (:id, :fingerprint, 'musicbrainz', 'recording', :key, 'lookup', "
                "'succeeded', 1, :at, :at)"
            ),
            [
                {
                    "id": str(uuid.UUID(int=index + 1)),
                    "fingerprint": fingerprint,
                    "key": f"{index:064x}",
                    "at": EXPIRED,
                }
                for index in range(jobs)
            ],
        )
        rows = []
        for index in range(expired):
            rows.append({"key": f"recording:{index}", "expires": EXPIRED})
            if live_every and index % live_every == 0:
                rows.append({"key": f"recording:live:{index}", "expires": LIVE})
                live += 1
        connection.execute(
            text(
                "INSERT INTO provider_cache_entries (provider, cache_key, payload, "
                "retrieved_at, expires_at) VALUES ('musicbrainz', :key, '{}', :at, :expires)"
            ),
            [{**row, "at": EXPIRED} for row in rows],
        )
    return live


def _count_steps(engine: Engine) -> list[int]:
    """Every connection the engine checks out counts its instructions into the list."""

    counted = [0]

    def handler() -> int:
        counted[0] += STEP_UNIT
        return 0

    def on_checkout(dbapi_connection: Any, _record: object, _proxy: object) -> None:
        dbapi_connection.set_progress_handler(handler, STEP_UNIT)

    event.listen(engine, "checkout", on_checkout)
    return counted


def _cache_keys(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return {
            str(row[0])
            for row in connection.execute(text("SELECT cache_key FROM provider_cache_entries"))
        }


@pytest.mark.parametrize(("indexed", "jobs"), [(True, 1_000), (True, 10_000), (False, 5_000)])
def test_removing_expired_entries_probes_the_jobs_index_instead_of_scanning_them(
    tmp_path: Path, indexed: bool, jobs: int
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    if not indexed:
        # The 0.7.80 schema (revision 0069) had no such index.
        with engine.begin() as connection:
            connection.execute(text(f"DROP INDEX {INDEX}"))
    expired = 300
    _seed(engine, jobs=jobs, expired=expired)
    with engine.connect() as connection:
        plan = " ".join(
            str(row[3])
            for row in connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN SELECT 1 FROM provider_lookup_jobs WHERE cache_entry_id = ?",
                (1,),
            )
        )
    steps = _count_steps(engine)
    service = DatabaseRetentionService(create_session_factory(engine))

    result = service.execute(clock=CLOCK, older_than_days=30, run_ids=(), plan_id="a" * 64)

    assert result.cache_entries_removed == expired
    per_entry = steps[0] / expired
    if indexed:
        assert f"SEARCH provider_lookup_jobs USING COVERING INDEX {INDEX}" in plan
        assert per_entry < STEPS_PER_ENTRY_BOUND, per_entry
    else:
        # The check is sensitive: without the index each entry scans every job.
        assert "SCAN provider_lookup_jobs" in plan
        assert per_entry > jobs, per_entry
    engine.dispose()


def test_a_job_naming_a_removed_entry_still_loses_the_reference(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    _seed(engine, jobs=3, expired=2)
    with engine.begin() as connection:
        entry = connection.execute(
            text("SELECT id FROM provider_cache_entries WHERE cache_key = 'recording:1'")
        ).scalar_one()
        connection.execute(
            text("UPDATE provider_lookup_jobs SET cache_entry_id = :entry WHERE id = :job"),
            {"entry": entry, "job": str(uuid.UUID(int=2))},
        )
    service = DatabaseRetentionService(create_session_factory(engine))
    assert service.execute(clock=CLOCK, older_than_days=30, run_ids=(), plan_id="b" * 64)
    with engine.connect() as connection:
        references = connection.execute(
            text("SELECT count(*) FROM provider_lookup_jobs WHERE cache_entry_id IS NOT NULL")
        ).scalar_one()
        jobs = connection.execute(text("SELECT count(*) FROM provider_lookup_jobs")).scalar_one()
    assert references == 0
    assert jobs == 3
    engine.dispose()


def test_execute_reports_each_phase_and_each_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Batches continue after the last removed id; live entries between them stay."""

    monkeypatch.setattr(retention_module, "CACHE_DELETE_BATCH", 40)
    engine = create_database(tmp_path / "inventory.sqlite3")
    live = _seed(engine, jobs=5, expired=100, live_every=7)
    service = DatabaseRetentionService(create_session_factory(engine))
    progress: list[tuple[int, int, str]] = []

    result = service.execute(
        clock=CLOCK,
        older_than_days=30,
        run_ids=(),
        plan_id="c" * 64,
        progress=lambda done, total, phase: progress.append((done, total, phase)),
    )

    assert result.cache_entries_removed == 100
    assert progress == [
        (0, 0, PHASE_RESEARCH),
        (0, 100, PHASE_CACHE),
        (40, 100, PHASE_CACHE),
        (80, 100, PHASE_CACHE),
        (100, 100, PHASE_CACHE),
    ]
    keys = _cache_keys(engine)
    assert len(keys) == live == 15
    assert all(key.startswith("recording:live:") for key in keys)
    engine.dispose()


def test_the_prune_runs_as_an_operation_run_and_reports_its_position(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-prune-run")
    service = AutomationService.open(seeded.app_paths)
    try:
        _seed(service.engine, jobs=10, expired=25)
        preview = service.invoke("maintenance.database.preview_prune", {"older_than_days": 30})
        assert preview["preview"]["cache"]["expired_entries"] >= 25
        expired = int(preview["preview"]["cache"]["expired_entries"])

        run = service.invoke(
            "operations.runs.submit",
            {
                "operation": "maintenance.database.prune",
                "arguments": {"confirmation_id": preview["confirmation_id"]},
            },
        )

        assert run["status"] == "completed", run.get("error")
        assert run["result"]["cache"]["entries_removed"] == expired
        assert run["progress"]["position"] == {"done": expired, "total": expired}
        assert run["progress"]["message"] == PHASE_CACHE
        stored = service.invoke("operations.runs.get", {"run_id": run["run_id"]})
        assert stored["status"] == "completed"
        assert stored["progress"]["position"] == {"done": expired, "total": expired}
        # ``automation runs wait`` prints this line while the run goes on; 0.8.61: the shared
        # progress line, "X of Y <items> done · N%", over the whole scope.
        assert progress_line(stored) == (
            f"maintenance.database.prune {run['run_id']}: completed, Pruning the database · "
            f"{expired} of {expired} rows done · 100% · Completed"
        )
    finally:
        service.close()
