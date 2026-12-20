"""v0.7.27: a due provider retry of the current research makes research run again (on request).

Example: Full Auto reported eight tracks ``provider_retry_queued`` ("retry remains eligible
after 2026-09-30T15:36:09.508276+00:00", "... after 2026-09-30T15:51:33+00:00") and, re-run at about
21:00 UTC, the same outcome with the same past times: no retry ran. A due retry only permitted
research (``_provider_retry_is_due``); nothing asked for it on a settled, confident proposal, so
neither Full Auto nor ``library.provider_retries.run_due`` retried it. ``retry_due_provider_work``
now researches such a source again, unless a manual approval or "Verified correct as is" closes it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application.test_library_processing import AuditService, Cancellation

import beatneat.application.library_processing as processing_module
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ProviderLookupJobModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.pipeline import FingerprintState, IdentificationState, ReviewState


def _source_with_retry(
    tmp_path: Path, *, retry_in: timedelta | None, provider_state: str = "partial"
) -> tuple[SessionFactory, Any]:
    """A settled source whose current research left one MusicBrainz lookup failed-retryable."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime.now(UTC)
    with session_factory.begin() as session:
        path = tmp_path / "The Manhattans - Kiss and Say Goodbye.mp3"
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=10, modified_time_ns=20, status="ok"
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=210,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="26-hits-collection",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=now,
        )
        if retry_in is not None:
            fingerprint_id = session.get(InventoryRecordModel, inventory.id).current_fingerprint_id
            job = work.enqueue_provider_lookup(
                fingerprint_id=fingerprint_id,
                identification_run_id=run.id,
                provider="musicbrainz",
                lookup_kind="recording_search",
                request_summary="synthetic recording search",
                now=now,
            )
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="failed_retryable",
                error="MusicBrainz recording search failed [network]",
                now=now,
            )
            session.get(ProviderLookupJobModel, job.id).next_attempt_at = now + retry_in
        model = session.get(InventoryRecordModel, inventory.id)
        model.provider_lookup_state = provider_state
        model.identification_state = "identified"
        model.review_state = "required"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    return session_factory, record


def _service(session_factory: SessionFactory, **factories: Any) -> LibraryProcessingService:
    return LibraryProcessingService(
        session_factory=session_factory,
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=factories.get("identification", lambda: None),
        deep_research_factory=factories.get("deep", lambda: None),
    )


@pytest.mark.parametrize(
    ("retry_in", "provider_state", "expected"),
    [
        (timedelta(hours=-5), "partial", True),  # the production retries, hours overdue
        (timedelta(hours=-5), "failed_retryable", True),
        (timedelta(minutes=30), "partial", False),  # not yet due
        (None, "partial", False),  # no retry
        (timedelta(hours=-5), "completed", False),  # research completed after all
    ],
)
def test_only_a_due_retry_of_the_current_research_asks_for_research(
    tmp_path: Path, retry_in: timedelta | None, provider_state: str, expected: bool
) -> None:
    session_factory, record = _source_with_retry(
        tmp_path, retry_in=retry_in, provider_state=provider_state
    )
    service = _service(session_factory)

    assert service._current_provider_retry_is_due(record) is expected
    assert service._needs_due_retry_research(record) is expected


def test_a_manual_approval_still_closes_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, record = _source_with_retry(tmp_path, retry_in=timedelta(hours=-5))
    service = _service(session_factory)
    monkeypatch.setattr(service, "_decision_closes_research", lambda _record: True)

    assert service._current_provider_retry_is_due(record)
    assert not service._needs_due_retry_research(record)


class _Deep:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
        self.paths.append(path)
        return SimpleNamespace()


def _settled_record(path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        path=path,
        current_fingerprint_id=7,
        fingerprint_state=FingerprintState.READY,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.97,
        candidate_count=1,
        artwork_count=1,
        album="The Manhattans",
    )


@pytest.mark.parametrize(
    ("requested", "due", "researched"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_processing_researches_a_due_retry_only_when_asked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    requested: bool,
    due: bool,
    researched: bool,
) -> None:
    path = (tmp_path / "Nelly - My Place.mp3").absolute()
    records = {path: _settled_record(path)}
    deep = _Deep()
    service = _service(object(), deep=lambda: deep)  # type: ignore[arg-type]
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(service, "_record", lambda p: records[p])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[p] for p in paths))
    monkeypatch.setattr(service, "_needs_identification", lambda _record: False)
    # A settled, confident proposal: nothing else asks for research.
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: False)
    monkeypatch.setattr(service, "_needs_due_retry_research", lambda _record: due)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    monkeypatch.setattr(service, "_reconcile_stale_review_states", lambda _paths: 0)

    result = service.process((path,), Cancellation(), retry_due_provider_work=requested)

    assert deep.paths == ([path] if researched else [])
    assert result.deep_researched == int(researched)
