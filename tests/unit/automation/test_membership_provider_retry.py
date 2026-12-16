"""Unproven web albums remain non-writable but recoverable after provider outages."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderLookupJobModel,
)


@pytest.mark.parametrize("version_conflict", [False, True])
@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("http", "provider_retry_queued"),
        ("network", "provider_retry_queued"),
        ("circuit_breaker", "provider_retry_queued"),
        ("catalog", "provider_retry_queued"),
        ("completed", "manual_release_review"),
        ("acoustid", "manual_release_review"),
        ("stale_run", "manual_release_review"),
        ("no_attempt", "manual_release_review"),
        ("recovered", "manual_release_review"),
        ("terminal", "manual_release_review"),
        ("missing_retry_time", "manual_release_review"),
        ("barcode", "manual_release_review"),
        ("bootleg", "manual_release_review"),
        ("later_edition", "manual_release_review"),
        ("automatic", "provider_retry_queued"),
        ("automatic_completed", "manual_release_review"),
        ("manual", "approved"),
        ("manual_keep", "approved"),
    ],
)
def test_membership_hold_retries_only_current_failed_release_providers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected: str,
    version_conflict: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{scenario}")
    service = AutomationService.open(seeded.app_paths)
    before = seeded.source_path.read_bytes()
    queued_at = datetime.now(UTC) - timedelta(minutes=10)
    try:
        service.update_settings(
            {"full_auto_processing_enabled": True, "online_lookup_enabled": True}
        )
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            assert inventory.current_fingerprint_id is not None
            work = IdentificationWorkRepository(session)
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="test-membership",
                scoring_policy_version="test-membership",
                now=queued_at,
            )
            provider = (
                "original-album-catalog"
                if scenario == "catalog"
                else "acoustid"
                if scenario == "acoustid"
                else "musicbrainz"
            )
            job = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                identification_run_id=None if scenario == "no_attempt" else run.id,
                provider=provider,
                lookup_kind="recording",
                lookup_identity="membership-retry",
                request_summary="synthetic release membership request",
                now=queued_at,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status=(
                    "succeeded"
                    if scenario == "recovered"
                    else "failed_terminal"
                    if scenario == "terminal"
                    else "failed_retryable"
                ),
                error=None if scenario == "recovered" else f"Provider unavailable [{scenario}]",
                http_status=503 if scenario == "http" else None,
                now=queued_at,
            )
            if scenario == "missing_retry_time":
                stored_job = session.get(ProviderLookupJobModel, job.id)
                assert stored_job is not None
                stored_job.next_attempt_at = None
            if scenario == "stale_run":
                run = work.begin_identification_run(
                    inventory_record_id=inventory.id,
                    resolver_version="test-new-run",
                    scoring_policy_version="test-new-run",
                    now=queued_at,
                )
            candidate.identification_run_id = run.id
            candidate.provider = "musicbrainz-deep-research"
            candidate.provider_recording_id = "recording"
            candidate.provider_release_id = "reissue" if scenario == "later_edition" else None
            candidate.title, candidate.artist = inventory.title, inventory.artist
            candidate.album = "0123456789012" if scenario == "barcode" else "Original Album"
            candidate.edition = "US · Bootleg" if scenario == "bootleg" else None
            candidate.release_group_id = None
            candidate.release_date = "2009" if scenario == "later_edition" else "1979"
            candidate.original_release_date = "1979"
            candidate.confidence_score = candidate.recording_confidence_score = 0.99
            candidate.release_confidence_score = 0.48
            candidate.query_summary = (
                "original-album verification v18; independent structured catalog evidence; "
                "original tracklist membership unverified. Human review remains required."
            )
            if version_conflict:
                candidate.query_summary = (
                    "original-album verification v18; independent structured catalog "
                    "original-album proof: structured originating studio album relationship; "
                    "original-album reference duration differs: exact version unverified. "
                    "Human review remains required."
                )
            inventory.provider_lookup_state = (
                "completed" if scenario in {"completed", "automatic_completed"} else "partial"
            )
            inventory.identification_state = "ambiguous"
            inventory.review_state = "required"
            inventory.candidate_count = 1
        if scenario in {"automatic", "automatic_completed"}:
            service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
        if scenario in {"manual", "manual_keep"}:
            service.approve(
                seeded.source_path,
                seeded.candidate_id,
                decision_origin="manual",
                lock_album=scenario == "manual_keep",
            )
            item, _ = service._full_auto_review_selection(seeded.source_path)
            assert item is not None and item.review_state == "approved"
        else:
            monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
            monkeypatch.setattr(automation, "_full_auto_integrity_audit_is_current", lambda _: True)

            def forbidden(*_a, **_k):
                pytest.fail("Missing membership must not authorize media/artwork or release sync")

            monkeypatch.setattr(service, "discover_artwork", forbidden)
            monkeypatch.setattr(service, "preview_review_apply", forbidden)
            monkeypatch.setattr(service, "_automatic_plex_after_apply", forbidden)
            preview = service.preview_full_auto([seeded.source_path])
            events = []
            result = service.execute_full_auto(
                [seeded.source_path],
                confirmation_id=str(preview["confirmation_id"]),
                event_callback=events.append,
            )
            item = result["items"][0]
            assert item["outcome"] == expected
            if version_conflict and scenario not in {"barcode", "bootleg", "later_edition"}:
                assert "version" in item["reason"].casefold()
            assert not item["metadata_operation_id"] and not item["artwork_operation_ids"]
            assert not item.get("filename_operation_id")
            if expected == "provider_retry_queued":
                assert not item["requires_attention"]
                classification = item["recovery_classification"]
                assert classification["candidate_id"] == seeded.candidate_id
                assert classification["identification_run_id"] == run.id
                assert classification["next_provider_retry_at"]
                deferred_event = next(
                    event for event in events if event["event"] == "track_deferred"
                )
                assert deferred_event["recovery_classification"] == classification
                assert result["provider_retry_queued_count"] == 1
                # The existing exact-scope drain can now consume this outcome unchanged.
                plan = service._plan_due_provider_retries(paths=[seeded.source_path])
                assert plan["selected_paths"] == [str(seeded.source_path)]
        assert seeded.source_path.read_bytes() == before
    finally:
        service.close()


@pytest.mark.parametrize(
    "change", ["candidate_run", "current_run", "fingerprint", "missing_candidate"]
)
def test_candidate_retry_query_rejects_stale_identity(tmp_path: Path, change: str) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-retry")
    service = AutomationService.open(seeded.app_paths)
    now = datetime.now(UTC)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert inventory is not None and candidate is not None
            assert inventory.current_fingerprint_id is not None
            work = IdentificationWorkRepository(session)
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="test",
                scoring_policy_version="test",
                now=now,
            )
            candidate.identification_run_id = run.id
            job = work.enqueue_provider_lookup(
                fingerprint_id=inventory.current_fingerprint_id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="recording",
                request_summary="synthetic",
                now=now,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="failed_retryable",
                now=now,
            )
            assert work.next_current_candidate_release_retry(candidate.id) == (
                run.id,
                work.next_provider_retry_at(inventory.current_fingerprint_id),
            )
            if change == "candidate_run":
                candidate.identification_run_id = None
            elif change == "current_run":
                inventory.current_identification_run_id = None
            elif change == "fingerprint":
                inventory.current_fingerprint_id = None
            session.flush()
            assert (
                work.next_current_candidate_release_retry(
                    "missing" if change == "missing_candidate" else candidate.id
                )
                is None
            )
    finally:
        service.close()
