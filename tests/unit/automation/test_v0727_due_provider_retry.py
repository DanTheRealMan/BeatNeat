"""v0.7.27: Full Auto runs a due provider retry before it decides, and never reports a past time.

Example: a Full Auto batch returned eight tracks ``provider_retry_queued``: two confident
catalog rows (The Manhattans "Kiss and Say Goodbye", Nelly "My Place": "retry remains eligible
after <time>") and six settle rows ("this track remains eligible for retry after <time>").
Re-run hours later, Full Auto returned the identical outcome with the same past times: no retry
ran. Full Auto's preparation and ``library.provider_retries.run_due`` now research a track whose
retry is due, and a time that has passed is reported as "due now". Everything runs on the
synthetic UAT seed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0725_decline_outcomes import _ANOTHER_SONG, _outcome, _seed

import beatneat.automation.service as automation
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _provider_retry_eligibility
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderLookupJobModel,
)

_MEMBERSHIP_SUMMARY = (
    "original-album verification v18; independent structured catalog evidence; "
    "original tracklist membership unverified. Human review remains required."
)


def _catalog_row_with_retry(tmp_path: Path, name: str, retry_in: timedelta) -> tuple[Any, Any, str]:
    """The Manhattans' shape: a confident catalog proposal whose membership lookup failed."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    now = datetime.now(UTC)
    service.update_settings({"full_auto_processing_enabled": True, "online_lookup_enabled": True})
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        assert inventory.current_fingerprint_id is not None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="26-hits-collection",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=inventory.current_fingerprint_id,
            identification_run_id=run.id,
            provider="musicbrainz",
            lookup_kind="recording_search",
            request_summary="synthetic release membership request",
            now=now,
        )
        work.finish_provider_lookup(
            job.id,
            attempt_id=job.attempt_id,
            status="failed_retryable",
            error="MusicBrainz recording search failed [network]",
            now=now,
        )
        stored = session.get(ProviderLookupJobModel, job.id)
        assert stored is not None
        stored.next_attempt_at = now + retry_in
        candidate.identification_run_id = run.id
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording"
        candidate.provider_release_id = None
        candidate.title, candidate.artist = inventory.title, inventory.artist
        candidate.album = "The Manhattans"
        candidate.edition = None
        candidate.release_group_id = None
        candidate.release_date = candidate.original_release_date = "1976"
        candidate.confidence_score = candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.48
        candidate.query_summary = _MEMBERSHIP_SUMMARY
        inventory.provider_lookup_state = "partial"
        inventory.identification_state = "ambiguous"
        inventory.review_state = "required"
        inventory.candidate_count = 1
    return seeded, service, job.id


def _full_auto(
    service: AutomationService,
    source: Path,
    monkeypatch: pytest.MonkeyPatch,
    process: Any,
) -> dict[str, Any]:
    monkeypatch.setattr(service, "process_library", process)
    monkeypatch.setattr(automation, "_full_auto_integrity_audit_is_current", lambda _: True)

    def forbidden(*_a: object, **_k: object) -> None:
        pytest.fail("A held proposal must not reach media, artwork or Plex writes")

    monkeypatch.setattr(service, "discover_artwork", forbidden)
    monkeypatch.setattr(service, "preview_review_apply", forbidden)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", forbidden)
    preview = service.preview_full_auto([source])
    result = service.execute_full_auto([source], confirmation_id=str(preview["confirmation_id"]))
    return result["items"][0]


def test_full_auto_runs_a_due_retry_before_it_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, job_id = _catalog_row_with_retry(tmp_path, "due", timedelta(hours=-5))
    calls: list[dict[str, object]] = []
    later = datetime.now(UTC) + timedelta(hours=1)

    def process(paths: list[Path], **kwargs: object) -> dict[str, int]:
        calls.append(kwargs)
        if kwargs.get("retry_due_provider_work"):
            # The retry ran and MusicBrainz failed again: the job backs off to a later time.
            with service.session_factory.begin() as session:
                stored = session.get(ProviderLookupJobModel, job_id)
                assert stored is not None
                stored.next_attempt_at = later
        return {"requested": len(paths)}

    try:
        item = _full_auto(service, seeded.source_path, monkeypatch, process)
    finally:
        service.close()

    assert calls and calls[0]["retry_due_provider_work"] is True
    assert calls[0]["wait_for_provider_recovery"] is True
    assert calls[0]["provider_recovery_budget"] is not None
    assert item["outcome"] == "provider_retry_queued"
    assert f"retry remains eligible after {later.isoformat()}" in item["reason"]
    classification = item["recovery_classification"]
    assert classification["next_provider_retry_at"] == later.isoformat()
    assert classification["provider_retry_due"] is False


def test_a_retry_still_due_after_preparation_is_reported_as_due_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retry could not run (the stub stands for a pass that did not reach it)."""

    seeded, service, _job_id = _catalog_row_with_retry(tmp_path, "stale", timedelta(hours=-5))
    try:
        item = _full_auto(
            service, seeded.source_path, monkeypatch, lambda paths, **_k: {"requested": 1}
        )
    finally:
        service.close()

    assert item["outcome"] == "provider_retry_queued"
    assert "remains eligible after" not in item["reason"]
    assert "is due now (eligible since " in item["reason"]
    assert "Run due provider retries" in item["reason"]
    assert item["recovery_classification"]["provider_retry_due"] is True
    assert item["requires_attention"] is False


def test_a_retry_not_yet_due_keeps_its_future_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, job_id = _catalog_row_with_retry(tmp_path, "pending", timedelta(hours=2))
    try:
        with service.session_factory() as session:
            stored = session.get(ProviderLookupJobModel, job_id)
            assert stored is not None
            retry_at = stored.next_attempt_at.replace(tzinfo=UTC)
        item = _full_auto(
            service, seeded.source_path, monkeypatch, lambda paths, **_k: {"requested": 1}
        )
    finally:
        service.close()

    assert item["outcome"] == "provider_retry_queued"
    assert f"retry remains eligible after {retry_at.isoformat()}" in item["reason"]
    assert item["recovery_classification"]["provider_retry_due"] is False


@pytest.mark.parametrize(
    ("offset", "due"), [(timedelta(hours=-5), True), (timedelta(hours=3), False)]
)
def test_a_settle_row_reports_the_true_retry_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offset: timedelta, due: bool
) -> None:
    retry_at = datetime.now(UTC) + offset
    monkeypatch.setattr(
        automation.IdentificationWorkRepository,
        "next_current_inventory_retry_at",
        lambda _self, _inventory_id: retry_at,
    )
    seeded, service = _seed(tmp_path, f"settle-{due}", tags=_ANOTHER_SONG)

    outcome = _outcome(seeded, service)

    assert outcome["outcome"] == "provider_retry_queued"
    assert retry_at.isoformat() in outcome["message"]
    assert ("is due now" in outcome["message"]) is due
    assert ("remains eligible for retry after" in outcome["message"]) is not due
    assert outcome["classification"] == {
        "reason": "provider_retry_due" if due else "provider_retry_pending",
        "next_provider_retry_at": retry_at.isoformat(),
        "provider_retry_due": due,
    }


def test_the_eligibility_wording_never_states_a_past_time_as_future() -> None:
    now = datetime(2026, 9, 30, 21, 0, tzinfo=UTC)
    past = datetime(2026, 9, 30, 15, 36, 9, 508276, tzinfo=UTC)

    wording, due = _provider_retry_eligibility(past, now=now)
    assert due is True
    assert wording.startswith("the provider retry is due now (eligible since 2026-09-30T15:36:09")
    assert _provider_retry_eligibility(now + timedelta(seconds=1), now=now) == (
        "retry remains eligible after 2026-09-30T21:00:01+00:00",
        False,
    )
    assert _provider_retry_eligibility(now, now=now)[1] is True


def test_run_due_researches_the_selected_paths_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, _job_id = _catalog_row_with_retry(tmp_path, "run-due", timedelta(hours=-5))
    calls: list[tuple[list[Path], dict[str, object]]] = []
    monkeypatch.setattr(automation, "shared_provider_circuit_status", lambda: [])
    monkeypatch.setattr(
        service,
        "process_library",
        lambda paths, **kwargs: calls.append((list(paths), kwargs)) or {"requested": len(paths)},
    )
    try:
        result = service.invoke("library.provider_retries.run_due", {"limit": 5})
    finally:
        service.close()

    assert calls == [([seeded.source_path], {"retry_due_provider_work": True})]
    assert result["processed_paths"] == [str(seeded.source_path)]


def test_run_due_with_paths_drains_only_the_selected_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.7.27: ``paths`` scopes the drain, so a batch's due retries can run before its write."""

    seeded, service, _job_id = _catalog_row_with_retry(
        tmp_path, "run-due-scoped", timedelta(hours=-5)
    )
    calls: list[tuple[list[Path], dict[str, object]]] = []
    monkeypatch.setattr(automation, "shared_provider_circuit_status", lambda: [])
    monkeypatch.setattr(
        service,
        "process_library",
        lambda paths, **kwargs: calls.append((list(paths), kwargs)) or {"requested": len(paths)},
    )
    try:
        outside = service.invoke(
            "library.provider_retries.run_due",
            {"limit": 5, "paths": [str(tmp_path / "elsewhere.mp3")]},
        )
        inside = service.invoke(
            "library.provider_retries.run_due",
            {"limit": 5, "paths": [str(seeded.source_path)]},
        )
    finally:
        service.close()

    assert outside["processed_paths"] == []
    assert calls == [([seeded.source_path], {"retry_due_provider_work": True})]
    assert inside["processed_paths"] == [str(seeded.source_path)]
