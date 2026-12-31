"""Bound local mood scope capture and paging at 300,000 synthetic records."""

from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.mood_batch import MOOD_BATCH_MEASURE, MoodBatchOperations
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_batch import TempoKeyScope
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.operation_run_repository import OperationRunRepository, utc_now
from beatneat.db.tempo_key_batch_repository import TrackCheckpoint

pytestmark = pytest.mark.performance


def test_freeze_and_continue_mood_scope_at_library_scale(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mood-scale")
    root = seeded.source_path.parent
    with closing(AutomationService.open(seeded.app_paths)) as service:
        with service.session_factory.begin() as session:
            session.execute(
                text("""
                    WITH RECURSIVE sequence(number) AS (
                        SELECT 1
                        UNION ALL
                        SELECT number + 1 FROM sequence WHERE number < 299999
                    )
                    INSERT INTO inventory_records (
                        path, normalized_path, filename, size_bytes, modified_time_ns,
                        status, discovered_at, artwork_count, metadata_state,
                        fingerprint_state, provider_lookup_state, identification_state,
                        recording_confidence_band, release_confidence_band,
                        review_state, candidate_count
                    )
                    SELECT
                        printf('%strack-%06d.mp3', :path_prefix, number),
                        printf('%strack-%06d.mp3', :normalized_prefix, number),
                        printf('track-%06d.mp3', number),
                        1000000 + number, number, 'ok', '2026-11-25 00:00:00.000000',
                        0, 'read', 'not_started', 'not_started', 'not_started',
                        'unmatched', 'unmatched', 'not_ready', 0
                    FROM sequence
                """),
                {
                    "path_prefix": str(root) + os.sep,
                    "normalized_prefix": normalize_path(root) + os.sep,
                },
            )
        batch = MoodBatchOperations(service)
        scope = TempoKeyScope(folder=root)
        assert batch.plan(scope) == {
            "total": 300_000,
            "potential_count": 300_000,
            "out_of_reach_count": 0,
            "gone_count": 0,
        }
        query = batch._query(scope, batch._roots(service._settings()))
        run_id, successor = "1" * 32, "2" * 32
        args = {"scope": scope.model_dump(mode="json")}
        with service.session_factory.begin() as session:
            runs = OperationRunRepository(session.connection())
            runs.insert(
                run_id=run_id,
                operation=MOOD_BATCH_MEASURE,
                status="running",
                lane="research",
                arguments=args,
                items=[],
                transport="test",
                owner=None,
                owner_process_id=None,
            )
        batch.store.prepare(run_id, None, query, query)
        assert batch.store.counts(run_id).potential_count == 300_000
        pending = batch.store.pending(run_id, after=0, limit=32)
        assert [item.ordinal for item in pending] == list(range(1, 33))
        batch.store.save(run_id, [TrackCheckpoint(1, "measured", '{"mood":"Calm"}', True)])

        with service.session_factory.begin() as session:
            runs = OperationRunRepository(session.connection())
            stamp = utc_now()
            runs.update(run_id, now=stamp, status="interrupted", finished_at=stamp)
            runs.insert(
                run_id=successor,
                operation=MOOD_BATCH_MEASURE,
                status="running",
                lane="research",
                arguments=args,
                items=[],
                transport="test",
                owner=None,
                owner_process_id=None,
                progress={"resumed_from": run_id},
            )
        batch.store.prepare(successor, run_id, query, query)
        counts = batch.store.counts(successor)
        assert (counts.total, counts.potential_count, counts.completed_count) == (
            300_000,
            300_000,
            1,
        )
        assert batch.results(successor, limit=1, suggestions_only=True)["items"] == [
            {"mood": "Calm"}
        ]
        assert batch.store.pending(successor, after=1, limit=1)[0].ordinal == 2
