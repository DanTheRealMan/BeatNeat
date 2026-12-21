from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import beatneat.automation.service as module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository


@pytest.mark.parametrize("state", [None, "unknown", "approved", "kept_unresolved"])
def test_ineligible_clearance_never_opens_a_session(state):
    record = SimpleNamespace() if state is None else SimpleNamespace(review_state=state)
    service = SimpleNamespace(session_factory=lambda: pytest.fail("Unexpected database query"))
    assert not AutomationService._full_auto_artist_review_clearance(service, [record])


@pytest.mark.parametrize("title", ["Song", "Song (live)", "Song (radio edit)"])
def test_automatic_album_review_does_not_block_confirmed_local_artist(tmp_path, title):
    source = tmp_path / "Band - Song.mp3"
    source.write_bytes(b"synthetic exact source")
    stat = source.stat()
    record = SimpleNamespace(
        path=source,
        status="ok",
        metadata_state="read",
        audio_integrity_state="pass",
        audio_integrity_version=module.AUDIT_VERSION,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        review_state="required",
        artist="Band",
        title=title,
    )
    assert not module._full_auto_local_artist_identity_is_safe(record)
    assert module._full_auto_local_artist_identity_is_safe(
        record, automatic_review_artist_confirmed=True
    )
    assert module._full_auto_repair_first_lanes(
        [source],
        source_recovery_preflight={},
        trusted_local_metadata={},
        inventory_by_path={source: record},
        artist_review_clearance={source},
    ) == {"artist_identity": ([source], {"artist"})}


@pytest.mark.parametrize("state", ["approved", "kept_unresolved", "unknown"])
def test_clearance_never_authorizes_another_review_state(tmp_path, state):
    source = tmp_path / "Band - Song.mp3"
    source.write_bytes(b"synthetic source")
    stat = source.stat()
    record = SimpleNamespace(
        path=source,
        status="ok",
        metadata_state="read",
        audio_integrity_state="pass",
        audio_integrity_version=module.AUDIT_VERSION,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        review_state=state,
        artist="Band",
    )
    assert not module._full_auto_local_artist_identity_is_safe(
        record, automatic_review_artist_confirmed=True
    )


@pytest.mark.parametrize("decision", ["none", "manual", "manual_then_auto", "auto"])
def test_review_clearance_preserves_any_historical_human_decision(tmp_path, decision):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review-clearance")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            repo = IdentificationReviewRepository(session)
            candidate = repo.list_current_candidates(seeded.source_path, limit=1)[0]
        if decision in {"manual", "manual_then_auto"}:
            service.approve(seeded.source_path, candidate.id, decision_origin="manual")
        if decision in {"auto", "manual_then_auto"}:
            service.approve(seeded.source_path, candidate.id, decision_origin="full_auto")
        with service.session_factory() as session:
            model = session.scalar(select(InventoryRecordModel))
            model.review_state = "required"
            # Synthetic seed deliberately starts with imperfect source tags.
            model.artist = candidate.artist
            session.commit()
            record = InventoryRepository(session).get_by_path(seeded.source_path)
        assert record is not None
        cleared = service._full_auto_artist_review_clearance([record])
        assert (seeded.source_path.absolute() in cleared) is (decision in {"none", "auto"})
    finally:
        service.close()


@pytest.mark.parametrize(
    "conflict", ["candidate_artist", "missing_candidates", "stale_run", "filename_artist"]
)
def test_automatic_review_clearance_requires_current_agreeing_artist_evidence(tmp_path, conflict):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review-conflict")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory() as session:
            candidate = session.scalar(select(IdentificationCandidateModel))
            model = session.scalar(select(InventoryRecordModel))
            model.artist = candidate.artist
            if conflict == "candidate_artist":
                candidate.artist = "Different Performer"
            elif conflict in {"missing_candidates", "stale_run"}:
                model.current_identification_run_id = None
            session.commit()
            record = InventoryRepository(session).get_by_path(seeded.source_path)
        assert record is not None
        if conflict == "filename_artist":
            record = replace(record, path=tmp_path / "Different Performer - Song.mp3")
        assert not service._full_auto_artist_review_clearance([record])
    finally:
        service.close()


def test_artist_repair_rechecks_clearance_before_building_plex_transaction(tmp_path, monkeypatch):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-late-manual-decision")
    service = AutomationService.open(seeded.app_paths)
    try:
        monkeypatch.setattr(service, "_full_auto_artist_review_clearance", lambda _records: set())
        monkeypatch.setattr(
            service, "_automatic_plex_after_apply", lambda *_a, **_k: pytest.fail("Plex write")
        )
        assert (
            service._automatic_plex_repair_first(
                {"artist_identity": ([seeded.source_path], {"artist"})},
                progress=None,
                is_cancelled=None,
            )
            is None
        )
    finally:
        service.close()


@pytest.mark.parametrize("fields", [None, {"artist", "album", "artwork"}])
def test_artist_clearance_cannot_broaden_the_plex_write_scope(tmp_path, fields):
    source = tmp_path / "Band - Song.mp3"
    source.write_bytes(b"synthetic exact source")
    stat = source.stat()
    record = SimpleNamespace(
        path=source,
        status="ok",
        metadata_state="read",
        audio_integrity_state="pass",
        audio_integrity_version=module.AUDIT_VERSION,
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        review_state="required",
        artist="Band",
    )
    captured = {}

    def after_apply(paths, **kwargs):
        captured.update(kwargs)
        assert paths == [source]
        return {"status": "synchronized"}

    service = SimpleNamespace(
        _inventory_records=lambda *_a, **_k: [record],
        _full_auto_artist_review_clearance=lambda _records: {source},
        _automatic_plex_after_apply=after_apply,
    )
    AutomationService._automatic_plex_repair_first(
        service, {"artist_identity": ([source], fields)}, progress=None, is_cancelled=None
    )
    assert captured["allowed_fields_by_path"] == {normalize_path(source): {"artist"}}
    assert captured["scan_required"] is False
