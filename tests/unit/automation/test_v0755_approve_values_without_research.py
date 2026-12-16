"""v0.7.55: review.approve_values on a track that was never identified.

Until 0.7.55 ``review.approve_values`` refused such a track ("Identify or research this track
first; approved values are bound to its current identification run."). For a reviewer who supplies
every value (live bootlegs, Test Tones, Comedy) a research pass first is wasted work. With the
setting ``approve_values_without_research`` (default on) a minimal manual identification run is
recorded first: no research, no provider request, the exact source snapshot, and a source-bound
"manual" fingerprint anchor when the track was never fingerprinted. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.db.identification_repository import (
    MANUAL_FINGERPRINT_ALGORITHM,
    MANUAL_VALUES_RUN_VERSION,
    UNAVAILABLE_FINGERPRINT_ALGORITHM,
)
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderLookupAttemptModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER
from beatneat.domain.pipeline import FingerprintState, ReviewState

NOTE = "Live bootleg, 2004-08-15 Coventry, VT; values from the taper's notes."


class _Cancellation:
    @staticmethod
    def is_cancelled() -> bool:
        return False

    @staticmethod
    def wait_for_permission() -> bool:
        return True


def _never_identified(service: AutomationService, *, keep_fingerprint: bool = False) -> int:
    """The state of most of a large library: never fingerprinted or identified."""

    with service.session_factory.begin() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        model.current_identification_run_id = None
        if not keep_fingerprint:
            model.current_fingerprint_id = None
            model.fingerprint = None
            model.fingerprint_state = "not_started"
        model.identification_state = "not_started"
        model.provider_lookup_state = "not_started"
        model.review_state = "not_ready"
        model.candidate_count = 0
        model.duration_seconds = 2.5
        return int(model.id)


def _approve(service: AutomationService, seeded: UatSeedResult, **extra: object) -> dict:  # type: ignore[type-arg]
    return service.approve_values(
        seeded.source_path,
        title="Run Like Hell",
        artist="Phish",
        album="2004-08-15 Coventry, VT",
        album_artist="Phish",
        date="2004-08-15",
        genre="Rock",
        evidence_note=NOTE,
        **extra,  # type: ignore[arg-type]
    )


@pytest.fixture
def seeded_service(tmp_path: Path):  # type: ignore[no-untyped-def]
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approve-values-no-run")
    service = AutomationService.open(seeded.app_paths)
    try:
        yield seeded, service
    finally:
        service.close()


def test_a_never_identified_track_gets_a_minimal_manual_run(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    record_id = _never_identified(service)
    original = seeded.source_path.read_bytes()

    result = _approve(service, seeded)

    assert result["approved"] is True
    assert result["identification_run_created"] is True
    run_id = result["identification_run_id"]
    assert isinstance(run_id, str) and run_id
    assert seeded.source_path.read_bytes() == original
    with service.session_factory() as session:
        run = session.get(IdentificationRunModel, run_id)
        inventory = session.get(InventoryRecordModel, record_id)
        assert run is not None and inventory is not None
        assert run.status == "completed"
        assert run.final_disposition == "manual_values"
        assert run.resolver_version == MANUAL_VALUES_RUN_VERSION
        assert run.scoring_policy_version == MANUAL_VALUES_RUN_VERSION
        assert NOTE in str(run.summary)
        assert (run.source_size_bytes, run.source_modified_time_ns) == (
            inventory.size_bytes,
            inventory.modified_time_ns,
        )
        anchor = session.get(FingerprintModel, run.fingerprint_id)
        assert anchor is not None
        assert anchor.algorithm == MANUAL_FINGERPRINT_ALGORITHM
        assert anchor.fingerprint_payload.startswith(
            f"manual:v1:{record_id}:{inventory.size_bytes}:{inventory.modified_time_ns}\n"
        )
        assert anchor.duration_ms == 2500
        # The anchor is the current fingerprint row; the fingerprint state is left as it was.
        assert inventory.current_fingerprint_id == run.fingerprint_id
        assert inventory.fingerprint_state == "not_started"
        assert inventory.current_identification_run_id == run_id
        assert inventory.review_state == ReviewState.APPROVED.value
        # No research ran: no provider attempt belongs to the run.
        assert (
            session.scalar(
                select(ProviderLookupAttemptModel.id).where(
                    ProviderLookupAttemptModel.identification_run_id == run_id
                )
            )
            is None
        )
        manual = session.get(IdentificationCandidateModel, result["candidate_id"])
        assert manual is not None
        assert manual.identification_run_id == run_id
        assert manual.provider == MANUAL_VALUES_PROVIDER
        assert manual.status == "selected"

    queue = service.list_review()["items"]
    assert [item["top_candidate_id"] for item in queue] == [result["candidate_id"]]
    assert queue[0]["review_state"] == "approved"
    decision = service.history(limit=5)["decisions"][0]
    assert decision["origin"] == "manual" and decision["reason"] == NOTE


def test_the_approved_values_are_written_by_apply(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _never_identified(service)
    service.update_settings({"backup_directory": str(seeded.backup_directory)})
    approved = _approve(service, seeded)

    preview = service.preview_review_apply(seeded.source_path, approved["candidate_id"])
    receipt = service.execute_review_apply(
        seeded.source_path,
        approved["candidate_id"],
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    target = Path(str(receipt.get("target_path") or seeded.source_path))
    written = inspect_mp3(target).metadata
    assert written.title == "Run Like Hell"
    assert written.artists == ("Phish",)
    assert written.album == "2004-08-15 Coventry, VT"
    assert written.date == "2004-08-15"


def test_library_processing_neither_fingerprints_nor_researches_the_approved_track(
    seeded_service,  # type: ignore[no-untyped-def]
) -> None:
    """Fingerprinting would reset the current run and drop the reviewer's approval."""

    seeded, service = seeded_service
    _never_identified(service)
    approved = _approve(service, seeded)
    fingerprinted: list[Path] = []

    class Fingerprint:
        @staticmethod
        def fingerprint_file(path: Path) -> SimpleNamespace:
            fingerprinted.append(path)
            return SimpleNamespace(fingerprint_state=FingerprintState.FAILED)

    processing = LibraryProcessingService(
        session_factory=service.session_factory,
        fingerprint=Fingerprint(),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("no identification expected"),
        deep_research_factory=lambda: pytest.fail("no Deep Research expected"),
    )
    processing.process([seeded.source_path], _Cancellation(), research_artwork=False)

    assert fingerprinted == []
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(seeded.source_path)
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        run_id = model.current_identification_run_id
    assert record is not None
    assert record.review_state is ReviewState.APPROVED
    assert run_id == approved["identification_run_id"]


def test_an_existing_fingerprint_row_is_reused(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    with service.session_factory() as session:
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None
        fingerprint_id = model.current_fingerprint_id
    assert fingerprint_id is not None
    _never_identified(service, keep_fingerprint=True)

    result = _approve(service, seeded)

    with service.session_factory() as session:
        run = session.get(IdentificationRunModel, result["identification_run_id"])
        assert run is not None and run.fingerprint_id == fingerprint_id
        algorithms = set(session.scalars(select(FingerprintModel.algorithm)))
    assert MANUAL_FINGERPRINT_ALGORITHM not in algorithms
    assert UNAVAILABLE_FINGERPRINT_ALGORITHM not in algorithms


def test_a_track_with_a_run_keeps_using_it(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    result = _approve(service, seeded)

    assert result["identification_run_created"] is False
    assert result["identification_run_id"] is None
    with service.session_factory() as session:
        manual = session.get(IdentificationCandidateModel, result["candidate_id"])
        assert manual is not None
        assert manual.identification_run_id == seeded.identification_run_id


def test_the_setting_off_keeps_the_old_refusal(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _never_identified(service)
    service.update_settings({"approve_values_without_research": False})

    with pytest.raises(ValueError, match="Identify or research this track first"):
        _approve(service, seeded)
    with service.session_factory() as session:
        assert (
            session.scalar(
                select(IdentificationRunModel.id).where(
                    IdentificationRunModel.resolver_version == MANUAL_VALUES_RUN_VERSION
                )
            )
            is None
        )
    assert service.history(limit=5)["decisions"] == []


def test_the_same_safety_checks_still_refuse_and_record_nothing(seeded_service) -> None:  # type: ignore[no-untyped-def]
    seeded, service = seeded_service
    _never_identified(service)
    # A release context needs a researched candidate of the current run: a new manual run has
    # none, and the whole approval (run included) is rolled back.
    with pytest.raises(ValueError, match="release candidate"):
        _approve(service, seeded, release_candidate_id=seeded.candidate_id)
    with service.session_factory() as session:
        assert (
            session.scalar(
                select(IdentificationRunModel.id).where(
                    IdentificationRunModel.resolver_version == MANUAL_VALUES_RUN_VERSION
                )
            )
            is None
        )
        model = session.scalar(select(InventoryRecordModel))
        assert model is not None and model.current_identification_run_id is None
        assert model.current_fingerprint_id is None

    # A file changed since its scan is refused before any run is recorded.
    import os

    stat = seeded.source_path.stat()
    os.utime(seeded.source_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    with pytest.raises(ValueError, match="changed since it was last scanned"):
        _approve(service, seeded)
    assert service.history(limit=5)["decisions"] == []
