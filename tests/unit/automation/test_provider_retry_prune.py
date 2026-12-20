"""Superseded provider retries are retired only by an exact, confirmed prune (0.7.17)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import (
    PROVIDER_RETRY_SUPERSEDED_STATUS,
    IdentificationWorkRepository,
)
from beatneat.db.models import (
    InventoryRecordModel,
    ProviderLookupAttemptModel,
    ProviderLookupJobModel,
)
from beatneat.db.repositories import InventoryRepository

SCENARIOS = {
    # scenario: (superseded?, reason)
    "newer_completed_research": (True, "superseded_by_completed_research"),
    "fingerprint_replaced": (True, "fingerprint_not_current"),
    "failed_in_current_run": (False, None),
    "current_run_running": (False, None),
    "current_run_retryable": (False, None),
    "failed_after_current_run": (False, None),
    "source_changed": (False, None),
    "duplicate_still_researching": (False, None),
    "no_current_run": (False, None),
}


def _fail(
    work: IdentificationWorkRepository,
    inventory: InventoryRecordModel,
    *,
    identity: str,
    now: datetime,
    run_id: str | None,
) -> str:
    job = work.enqueue_provider_lookup(
        fingerprint_id=inventory.current_fingerprint_id,
        identification_run_id=run_id,
        provider="musicbrainz",
        lookup_kind="recording",
        lookup_identity=identity,
        request_summary=f"synthetic {identity}",
        now=now,
    )
    work.finish_provider_lookup(
        job.id,
        attempt_id=job.attempt_id,
        status="failed_retryable",
        error="synthetic outage [network]",
        now=now,
    )
    return job.id


def _seed_scenario(service: AutomationService, tmp_path: Path, scenario: str) -> str:
    now = datetime.now(UTC).replace(microsecond=0)
    old_at = now - timedelta(days=3)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        old_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="old",
            scoring_policy_version="test",
            now=old_at,
        )
        job_id = _fail(work, inventory, identity="old-query", now=old_at, run_id=old_run.id)
        work.finish_identification_run(
            old_run.id,
            status="completed",
            final_disposition="partial",
            summary="Old research left a provider retry.",
            now=old_at,
        )
        late_failure = scenario == "failed_after_current_run"
        current_at = now - timedelta(days=1) if late_failure else now
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="current",
            scoring_policy_version="test",
            now=current_at,
        )
        if scenario == "failed_in_current_run":
            again = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="recording",
                lookup_identity="old-query",
                request_summary="same synthetic query",
                now=now,
            )
            assert again.id == job_id
            work.finish_provider_lookup(
                again.id,
                attempt_id=again.attempt_id,
                status="failed_retryable",
                error="synthetic outage [network]",
                now=now,
            )
        if scenario != "current_run_running":
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition=(
                    "failed_retryable" if scenario == "current_run_retryable" else "resolved"
                ),
                summary="Current research finished.",
                now=current_at,
            )
        if scenario == "failed_after_current_run":
            # The same lookup failed again later, outside this source's current run.
            later = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                provider="musicbrainz",
                lookup_kind="recording",
                lookup_identity="old-query",
                request_summary="later synthetic query",
                now=now,
            )
            work.finish_provider_lookup(
                later.id, status="failed_retryable", error="later outage [network]", now=now
            )
        elif scenario == "fingerprint_replaced":
            work.attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload="different-current-audio",
                duration_seconds=100,
                generated_at=now,
            )
        elif scenario == "source_changed":
            inventory.size_bytes += 1
        elif scenario == "no_current_run":
            inventory.current_identification_run_id = None
        elif scenario == "duplicate_still_researching":
            other = InventoryRepository(session).upsert_discovered_file(
                path=tmp_path / "duplicate.mp3", size_bytes=10, modified_time_ns=20, status="ok"
            )
            other_model = session.get(InventoryRecordModel, other.id)
            assert other_model is not None
            other_model.current_fingerprint_id = inventory.current_fingerprint_id
            work.begin_identification_run(
                inventory_record_id=other.id,
                resolver_version="other",
                scoring_policy_version="test",
                now=now,
            )
    return job_id


def _job(service: AutomationService, job_id: str) -> ProviderLookupJobModel:
    with service.session_factory() as session:
        job = session.get(ProviderLookupJobModel, job_id)
        assert job is not None
        session.expunge(job)
        return job


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_only_retries_no_current_source_needs_are_superseded(tmp_path: Path, scenario: str) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retry-prune")
    service = AutomationService.open(seeded.app_paths)
    before = seeded.source_path.read_bytes()
    superseded, reason = SCENARIOS[scenario]
    try:
        job_id = _seed_scenario(service, tmp_path, scenario)

        with service.session_factory() as session:
            records = IdentificationWorkRepository(session).superseded_provider_retries()
        assert [record.job_id for record in records] == ([job_id] if superseded else [])
        if superseded:
            assert records[0].reason == reason
            assert records[0].failure_kind == "network"
        assert service.provider_retry_status()["superseded_job_count"] == int(superseded)

        preview = service.invoke("library.provider_retries.preview_prune", {})
        assert preview["superseded_job_count"] == int(superseded)
        result = service.invoke(
            "library.provider_retries.prune",
            {"confirmation_id": str(preview["confirmation_id"])},
        )

        assert result["retired_job_count"] == int(superseded)
        job = _job(service, job_id)
        if superseded:
            assert job.status == PROVIDER_RETRY_SUPERSEDED_STATUS
            assert job.next_attempt_at is None
            assert job.last_error == "synthetic outage [network]"
        else:
            assert job.status == "failed_retryable"
            assert job.next_attempt_at is not None
        assert seeded.source_path.read_bytes() == before
    finally:
        service.close()


def test_prune_is_bound_to_its_preview_and_keeps_history(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retry-prune-binding")
    service = AutomationService.open(seeded.app_paths)
    try:
        job_id = _seed_scenario(service, tmp_path, "newer_completed_research")
        preview: dict[str, Any] = service.preview_provider_retry_prune()
        assert preview["superseded_job_count"] == 1
        assert preview["reason_job_counts"] == {"superseded_by_completed_research": 1}
        assert preview["failure_kind_job_counts"] == {"network": 1}
        assert preview["provider_job_counts"] == {"musicbrainz": 1}
        assert preview["queued_job_count"] >= 1
        assert preview["remaining_job_count"] == preview["queued_job_count"] - 1
        assert preview["queued_path_count"] == 1
        assert preview["remaining_path_count"] == 0
        assert preview["examples"][0]["job_id"] == job_id
        assert service.preview_provider_retry_prune()["preview_id"] == preview["preview_id"]
        assert service._provider_retry_followup_summary()["superseded_job_count"] == 1

        with pytest.raises(ValueError, match="does not match"):
            service.prune_provider_retries(confirmation_id="0" * 64)
        assert _job(service, job_id).status == "failed_retryable"

        result = service.prune_provider_retries(confirmation_id=str(preview["preview_id"]))

        assert result["retired_job_count"] == 1
        assert result["skipped_job_count"] == 0
        assert result["queued_path_count"] == 0
        assert service.provider_retry_status()["job_count"] == 0
        assert service.preview_provider_retry_prune()["superseded_job_count"] == 0
        with service.session_factory() as session:
            attempts = session.scalars(
                select(ProviderLookupAttemptModel).where(
                    ProviderLookupAttemptModel.provider_lookup_job_id == job_id
                )
            ).all()
            assert [attempt.status for attempt in attempts] == ["failed_retryable"]
        # A stale confirmation cannot be replayed once the plan has changed.
        with pytest.raises(ValueError, match="does not match"):
            service.prune_provider_retries(confirmation_id=str(preview["preview_id"]))

        # Research that needs the same lookup again re-queues the retired job as usual.
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            requeued = IdentificationWorkRepository(session).enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                provider="musicbrainz",
                lookup_kind="recording",
                lookup_identity="old-query",
                request_summary="needed again",
                now=datetime.now(UTC),
            )
        assert requeued.id == job_id
        assert _job(service, job_id).status == "queued"
    finally:
        service.close()


def test_a_job_that_changes_after_the_preview_is_left_queued(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retry-prune-race")
    service = AutomationService.open(seeded.app_paths)
    try:
        job_id = _seed_scenario(service, tmp_path, "newer_completed_research")
        with service.session_factory() as session:
            planned = IdentificationWorkRepository(session).superseded_provider_retries()
        assert [record.job_id for record in planned] == [job_id]
        # A new research run starts for the source before the retirement executes.
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            IdentificationWorkRepository(session).begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="newest",
                scoring_policy_version="test",
                now=datetime.now(UTC),
            )
        with service.session_factory.begin() as session:
            retired = IdentificationWorkRepository(session).retire_superseded_provider_retries(
                [job_id], now=datetime.now(UTC)
            )
        assert retired == 0
        assert _job(service, job_id).status == "failed_retryable"
    finally:
        service.close()


@pytest.mark.parametrize(
    ("scenario", "selected"),
    [("newer_completed_research", False), ("current_run_running", True)],
)
def test_global_drain_skips_retries_whose_research_already_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str, selected: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-retry-drain")
    service = AutomationService.open(seeded.app_paths)
    try:
        job_id = _seed_scenario(service, tmp_path, scenario)
        with service.session_factory.begin() as session:
            job = session.get(ProviderLookupJobModel, job_id)
            assert job is not None
            job.next_attempt_at = datetime.now(UTC) - timedelta(minutes=1)
        monkeypatch.setattr(automation_module, "shared_provider_circuit_status", lambda: [])

        plan = service._plan_due_provider_retries()

        assert plan["selected_paths"] == ([str(seeded.source_path)] if selected else [])
        assert plan["remaining_due_path_count"] == int(selected)
        # The explicit historical listing is unchanged.
        with service.session_factory() as session:
            listed = IdentificationWorkRepository(session).list_provider_retries(
                now=datetime.now(UTC), due_only=True
            )
        assert [item.path for item in listed] == [str(seeded.source_path)]
    finally:
        service.close()
