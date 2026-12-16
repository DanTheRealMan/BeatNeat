"""Historical fingerprint jobs cannot schedule current exact-source recovery."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ProviderLookupJobModel
from beatneat.db.repositories import InventoryRepository, normalize_path


@pytest.mark.parametrize(
    "scenario",
    [
        "future",
        "due",
        "acoustid",
        "recovered",
        "terminal",
        "no_attempt",
        "stale_run",
        "missing_time",
        "missing_run",
        "changed_fingerprint",
        "cross_source",
        "duplicate_attempt",
    ],
)
def test_exact_retry_time_and_selection_ignore_historical_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-current-retry")
    service = AutomationService.open(seeded.app_paths)
    before = seeded.source_path.read_bytes()
    now = datetime.now(UTC).replace(microsecond=0)
    old_at = now - timedelta(days=5)
    due = scenario in {"due", "acoustid", "duplicate_attempt"}
    valid = scenario in {"future", "due", "acoustid", "duplicate_attempt"}
    expected = now + timedelta(minutes=-1 if due else 30) if valid else None
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            work = IdentificationWorkRepository(session)
            old_run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="old",
                scoring_policy_version="test",
                now=old_at,
            )
            old_job = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                identification_run_id=old_run.id,
                provider="musicbrainz",
                lookup_kind="recording",
                lookup_identity="historical-query",
                request_summary="synthetic old query",
                now=old_at,
            )
            work.finish_provider_lookup(
                old_job.id,
                attempt_id=old_job.attempt_id,
                status="failed_retryable",
                error="old failure [network]",
                now=old_at,
            )
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="current",
                scoring_policy_version="test",
                now=now,
            )
            job = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                identification_run_id=None if scenario == "no_attempt" else run.id,
                provider="acoustid" if scenario == "acoustid" else "musicbrainz",
                lookup_kind="recording",
                lookup_identity="current-query",
                request_summary="synthetic current query",
                now=now,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="succeeded"
                if scenario == "recovered"
                else "failed_terminal"
                if scenario == "terminal"
                else "failed_retryable",
                error=None if scenario == "recovered" else "current failure [http]",
                http_status=None if scenario == "recovered" else 503,
                now=now,
            )
            stored = session.get(ProviderLookupJobModel, job.id)
            if scenario == "duplicate_attempt":
                again = work.enqueue_provider_lookup(
                    fingerprint_id=inventory.current_fingerprint_id,
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    lookup_kind="recording",
                    lookup_identity="current-query",
                    request_summary="same synthetic query",
                    now=now,
                )
                assert again.id == job.id and again.attempt_id != job.attempt_id
                work.finish_provider_lookup(
                    again.id,
                    attempt_id=again.attempt_id,
                    status="failed_retryable",
                    error="current failure [network]",
                    now=now,
                )
            if scenario not in {"recovered", "terminal"}:
                stored.next_attempt_at = (
                    None if scenario == "missing_time" else expected or now + timedelta(minutes=30)
                )
            if scenario == "stale_run":
                work.begin_identification_run(
                    inventory_record_id=inventory.id,
                    resolver_version="newer",
                    scoring_policy_version="test",
                    now=now,
                )
            elif scenario == "missing_run":
                inventory.current_identification_run_id = None
            elif scenario == "changed_fingerprint":
                work.attach_fingerprint(
                    inventory_record_id=inventory.id,
                    fingerprint_payload="different-current-audio",
                    duration_seconds=100,
                    generated_at=now,
                )
            elif scenario == "cross_source":
                other = InventoryRepository(session).upsert_discovered_file(
                    path=tmp_path / "other.mp3", size_bytes=10, modified_time_ns=20, status="ok"
                )
                other_model = session.get(InventoryRecordModel, other.id)
                other_model.current_fingerprint_id = inventory.current_fingerprint_id
                other_run = work.begin_identification_run(
                    inventory_record_id=other.id,
                    resolver_version="other",
                    scoring_policy_version="test",
                    now=now,
                )
                inventory.current_identification_run_id = other_run.id
            inventory.provider_lookup_state = "partial"
            inventory_id = inventory.id
        monkeypatch.setattr(automation, "shared_provider_circuit_status", lambda: [])
        monkeypatch.setattr(service, "_full_auto_source_health_outcome", lambda *_a, **_k: None)
        outcome = service._full_auto_expected_outcome(seeded.source_path)
        if expected is not None and due:
            # 0.7.27: a retry time that has passed is reported as due now, not as "after".
            assert f"due now (eligible since {expected.isoformat()})" in outcome["message"]
            assert " after " not in outcome["message"]
        elif expected is not None:
            assert f"after {expected.isoformat()}." in outcome["message"]
        else:
            assert " after " not in outcome["message"]
        with service.session_factory() as session:
            work = IdentificationWorkRepository(session)
            record = InventoryRepository(session).get_by_path(seeded.source_path)
            assert work.next_current_inventory_retry_at(inventory_id) == expected
            current = work.list_provider_retries(
                now=now,
                current_attempts_only=True,
                normalized_paths=(normalize_path(seeded.source_path),),
            )
            assert len(current) == int(valid)
            if current:
                assert current[0].next_attempt_at == expected and current[0].due is due
            if scenario != "changed_fingerprint":
                assert work.list_provider_retries(now=now, due_only=True), (
                    "Explicit historical queue remains available"
                )
        # 0.8.37 (part AC2, FA-9): no research failure memory here (the back-off is its own test).
        processing = SimpleNamespace(
            _session_factory=service.session_factory, _repeat_failure_waits=lambda _record: False
        )
        assert LibraryProcessingService._provider_retry_is_due(processing, record) is (
            expected is None or due
        )
        plan = service._plan_due_provider_retries(paths=[seeded.source_path])
        assert plan["selected_paths"] == ([str(seeded.source_path)] if due else [])
        assert service._plan_due_provider_retries(paths=[])["selected_paths"] == []
        assert seeded.source_path.read_bytes() == before
    finally:
        service.close()
