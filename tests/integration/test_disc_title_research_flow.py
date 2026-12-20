"""Both research entry points offer the leading edition to the optional page reader."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from tests.integration.test_deep_research_service import (
    _GROUP_ID,
    _RECORDING_ID,
    _RELEASE_ID,
    FakeDeepResearchProvider,
    _seed_fingerprinted_track,
)
from tests.integration.test_identification_service import _ACOUSTID_ID, FakeAcoustId

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.identification_service import IdentificationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch


@pytest.mark.parametrize("deep", [True, False])
@pytest.mark.parametrize("origin", ["selection", "automatic", "full_auto"])
def test_only_selected_research_refreshes_one_exact_edition(tmp_path, monkeypatch, deep, origin):
    from tests.unit.application.test_library_processing import AuditService, Cancellation, _record

    import beatneat.application.library_processing as processing
    from beatneat.automation.service import _identify_isolated

    now = datetime(2026, 8, 7, tzinfo=UTC)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "2 Live Crew - Me So horny.mp3"
    _seed_fingerprinted_track(factory, path, now=now, duration=240 if deep else 181)
    pages = []

    class Local(FakeDeepResearchProvider):
        def recording(self, recording_id, **options):
            recording = super().recording(recording_id, **options)
            return recording if deep else replace(recording, duration_ms=181000)

        def refresh_disc_title_page(self, group, edition, *, is_cancelled):
            assert not is_cancelled()
            pages.append((group, edition))

    options = dict(session_factory=factory, now=lambda: now, musicbrainz=Local(now))
    if deep:
        service = DeepResearchService(**options)
    else:
        match = AcoustIdMatch(acoustid_id=_ACOUSTID_ID, score=0.96, recording_ids=(_RECORDING_ID,))
        answer = AcoustIdLookup(matches=(match,), retrieved_at=now, from_cache=True)
        service = IdentificationService(acoustid=FakeAcoustId(answer), **options)
    if origin == "selection":
        outcome = _identify_isolated(service, path, stage="Deep Research" if deep else "Identify")
        assert outcome.candidate_count >= 1
        assert pages == [(_GROUP_ID, _RELEASE_ID)]
        return

    # Library processing and Full Auto both run the real identification services.
    # Skip the media audit and choose exactly one stage for this synthetic record.
    batch = processing.LibraryProcessingService(
        session_factory=object(),
        fingerprint=object(),
        identification_factory=lambda: service,
        deep_research_factory=lambda: service,
    )
    record = _record(path, ready=True, identified=deep)
    monkeypatch.setattr(processing, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(batch, "_record", lambda _: record)
    monkeypatch.setattr(batch, "_artwork_context", lambda _: (None, ()))
    monkeypatch.setattr(batch, "_needs_identification", lambda _: not deep)
    monkeypatch.setattr(batch, "_needs_deep_research", lambda _: deep)
    monkeypatch.setattr(batch, "_needs_due_retry_research", lambda _: False)
    result = batch.process(
        [path],
        Cancellation(),
        research_artwork=False,
        retry_due_provider_work=origin == "full_auto",
        wait_for_provider_recovery=origin == "full_auto",
    )
    assert result.failed_tracks == 0
    assert (result.identified, result.deep_researched) == (int(not deep), int(deep))
    assert pages == []
