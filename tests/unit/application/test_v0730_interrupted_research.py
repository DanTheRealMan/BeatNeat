"""v0.7.30: research that application shutdown interrupted is researched again at once.

v0.7.29's startup recovery released 1,473 abandoned research runs. Each such track got
identification ``failed`` and provider state ``failed_retryable`` with "Identification was
interrupted by application shutdown and can be retried.", and each open job the exponential
provider back-off (up to six hours). A plain ``library.process`` of
``M:\\Music\\Main Library\\Soundtracks\\Prince of Egypt\\04 Humanity.mp3`` then reported
``blocked_or_failed: 1`` in 0.3 s without researching; only ``library.deep_research`` forced it.
An interruption is not a provider failure: no back-off is scheduled for it, and the rows
v0.7.29 already released are researched by the next ``library.process``, the way v0.7.29 treats
a track whose research failed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update
from tests.unit.application.test_library_processing import AuditService, Cancellation
from tests.unit.application.test_v0729_terminal_provider_job import _stuck_like_54984

import beatneat.application.library_processing as processing_module
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.transaction_recovery import recover_interrupted_jobs
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import (
    INTERRUPTED_RESEARCH_SUMMARY,
    IdentificationWorkRepository,
)
from beatneat.db.models import (
    InventoryRecordModel,
    ProviderLookupAttemptModel,
    ProviderLookupJobModel,
)
from beatneat.db.repositories import InventoryRepository


def _interrupted_track(tmp_path: Path) -> tuple[SessionFactory, Path, SimpleNamespace]:
    """A synthetic track whose research was running when the application stopped."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0730-interrupted")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    stuck = _stuck_like_54984(session_factory, seeded.source_path)
    return session_factory, seeded.source_path, stuck


def _job(session_factory: SessionFactory, job_id: str) -> ProviderLookupJobModel:
    with session_factory() as session:
        job = session.get(ProviderLookupJobModel, job_id)
        assert job is not None
        return job


def _record(session_factory: SessionFactory, path: Path) -> Any:
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        assert record is not None
        return record


def _processing(
    session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> tuple[LibraryProcessingService, list[Path]]:
    identified: list[Path] = []

    class Identify:
        def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
            identified.append(path)
            return SimpleNamespace()

    service = LibraryProcessingService(
        session_factory=session_factory,
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=Identify,
        deep_research_factory=lambda: pytest.fail("Deep Research is not part of this check"),
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    return service, identified


def test_startup_recovery_schedules_no_back_off_for_an_interruption(tmp_path: Path) -> None:
    session_factory, path, stuck = _interrupted_track(tmp_path)
    before = _job(session_factory, stuck.alias.id).attempt_count

    started = datetime.now(UTC)
    assert recover_interrupted_jobs(session_factory) == 1

    job = _job(session_factory, stuck.alias.id)
    assert (job.status, job.last_error) == ("failed_retryable", INTERRUPTED_RESEARCH_SUMMARY)
    # Due at once, and the interruption is not counted as a provider attempt.
    assert job.next_attempt_at is not None
    next_attempt = job.next_attempt_at.replace(tzinfo=UTC)
    assert started - timedelta(seconds=1) <= next_attempt <= datetime.now(UTC)
    assert job.attempt_count == before
    record = _record(session_factory, path)
    assert (record.identification_state.value, record.provider_lookup_state.value) == (
        "failed",
        "failed_retryable",
    )
    with session_factory() as session:
        assert (
            IdentificationWorkRepository(session).next_current_inventory_retry_at(record.id) is None
        )


def test_library_process_researches_an_interrupted_track_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, path, _stuck = _interrupted_track(tmp_path)
    recover_interrupted_jobs(session_factory)
    service, identified = _processing(session_factory, monkeypatch)

    result = service.process((path,), Cancellation())

    assert identified == [path.absolute()]
    assert result.identified == 1


def test_a_track_v0729_released_with_a_back_off_is_researched_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Example: v0.7.29 recovery gave each interrupted job its back-off (Humanity: hours)."""

    session_factory, path, stuck = _interrupted_track(tmp_path)
    recover_interrupted_jobs(session_factory)
    with session_factory.begin() as session:
        session.execute(
            update(ProviderLookupJobModel)
            .where(ProviderLookupJobModel.id == stuck.alias.id)
            .values(next_attempt_at=datetime.now(UTC) + timedelta(hours=6), attempt_count=9)
        )
    service, identified = _processing(session_factory, monkeypatch)

    assert service._provider_retry_is_due(_record(session_factory, path))
    service.process((path,), Cancellation())

    assert identified == [path.absolute()]


def test_a_provider_failure_keeps_its_back_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, path, stuck = _interrupted_track(tmp_path)
    recover_interrupted_jobs(session_factory)
    with session_factory.begin() as session:
        session.execute(
            update(ProviderLookupJobModel)
            .where(ProviderLookupJobModel.id == stuck.alias.id)
            .values(next_attempt_at=datetime.now(UTC) + timedelta(hours=6))
        )
        attempt = session.scalars(
            select(ProviderLookupAttemptModel).where(
                ProviderLookupAttemptModel.provider_lookup_job_id == stuck.alias.id,
                ProviderLookupAttemptModel.identification_run_id == stuck.run.id,
            )
        ).one()
        attempt.error = "HTTP 503 from the provider. [http]"
    service, identified = _processing(session_factory, monkeypatch)
    record = _record(session_factory, path)

    assert not service._provider_retry_is_due(record)
    result = service.process((path,), Cancellation())

    assert identified == []
    assert result.blocked_or_failed == 1


def test_an_interrupted_attempt_never_schedules_a_back_off(tmp_path: Path) -> None:
    """The guard reads the attempt's own reason, so a later genuine failure still counts."""

    session_factory, path, stuck = _interrupted_track(tmp_path)
    recover_interrupted_jobs(session_factory)
    with session_factory.begin() as session:
        session.execute(
            update(ProviderLookupJobModel)
            .where(ProviderLookupJobModel.id == stuck.alias.id)
            .values(next_attempt_at=datetime.now(UTC) + timedelta(hours=1))
        )
        record = session.scalars(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        ).one()
        assert (
            IdentificationWorkRepository(session).next_current_inventory_retry_at(record.id) is None
        )
        retries = IdentificationWorkRepository(session).list_provider_retries(
            now=datetime.now(UTC) + timedelta(hours=2),
            limit=10,
            due_only=True,
            normalized_paths=(record.normalized_path,),
            current_attempts_only=True,
        )
    assert retries == ()
