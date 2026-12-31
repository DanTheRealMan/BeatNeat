"""0.8.13 part X: Review Apply, Bulk Apply and Full Auto leave their tracks identified.

Before part X every write reset ``identification_state`` to ``not_started``, so on a copy of a real
library database only 4,273 of 147,907 tracks read identified after months of Full Auto and
Review applies. Synthetic UAT sandbox with the real transaction services and the seed's offline
provider doubles; no network.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0717_single_rewrite import _run_full_auto
from tests.unit.automation.test_v0717_single_rewrite import _service as _single_rewrite_service
from tests.unit.automation.test_v0736_written_twin_full_auto import (
    _apply,
    _copy,
    _enable_full_auto,
    _Fingerprints,
    _full_auto,
    _identification,
    _processing,
    _record,
    _seed,
    _write_twin,
)

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import IdentificationState, ReviewState


def test_review_apply_leaves_the_written_track_identified(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "identified-review-apply")
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        _apply(service, seeded.source_path, seeded.candidate_id)
        record = _record(service, seeded.source_path)
    finally:
        service.close()

    assert record.identification_state is IdentificationState.IDENTIFIED
    assert record.review_state is ReviewState.NOT_READY


@pytest.mark.parametrize("with_companion", [False, True])
def test_bulk_apply_leaves_every_written_track_identified(
    tmp_path: Path, with_companion: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-identified-bulk")
    second = seeded.source_path.with_name("Synthetic Bulk Second.mp3")
    shutil.copyfile(seeded.source_path, second)
    from beatneat.automation.service import AutomationService

    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        companion = seeded.source_path.with_suffix(".lrc")
        if with_companion:
            companion.write_bytes(b"[00:00.00]Synthetic lyrics")
            service.update_settings({"path_update_mode": "standardized"})
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            second_candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="bulk-recording-two",
                        provider_release_id="bulk-release-two",
                        title="Synthetic Bulk Two",
                        artist="MP3 Cleaner UAT",
                        album="Synthetic Verified Album",
                        release_group_id="bulk-group-two",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic test edition",
                        source_url=None,
                        confidence_score=0.93,
                        rank=1,
                        query_summary="Offline bulk automation test proposal.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(second, second_candidate.id)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": second_candidate.id},
        ]
        preview = service.preview_bulk_review_apply(selections)
        receipt = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
        assert preview.get("path_change_holds", []) == []
        assert receipt.get("path_change_holds", []) == []
        assert receipt["companions"] == preview["companions"]
        if with_companion:
            (planned,) = preview["companions"]
            assert planned["source"]["path"] == str(companion)
            assert not seeded.source_path.exists() and not companion.exists()
            assert Path(planned["target_path"]).read_bytes() == b"[00:00.00]Synthetic lyrics"
        states = [
            _record(service, Path(item["manifest"]["target_path"])).identification_state
            for item in preview["plan"]["members"]
        ]
    finally:
        service.close()

    assert states == [IdentificationState.IDENTIFIED, IdentificationState.IDENTIFIED]


def test_a_full_auto_run_on_a_seeded_library_leaves_its_tracks_identified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Full Auto approves (origin full_auto) and writes; the written track stays identified,
    and a fingerprint of its unchanged audio keeps it so."""

    seeded, service = _seed(tmp_path, "identified-full-auto")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)
        _identification(service).identify(copy)
        _enable_full_auto(service, seeded, monkeypatch)

        run = _full_auto(service, copy)
        item = run["item"]
        target = Path(item.get("target_path") or copy)
        written = _record(service, target)
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(target)
        fingerprinted = _record(service, target)
        twin = _record(service, seeded.source_path)
        decision = service.history(limit=10)["decisions"][0]
    finally:
        service.close()

    assert item["outcome"] == "applied" and decision["origin"] == "full_auto"
    assert written.identification_state is IdentificationState.IDENTIFIED
    assert written.identified_at is not None
    assert fingerprinted.fingerprint_state.value == "ready"
    assert fingerprinted.identification_state is IdentificationState.IDENTIFIED
    assert twin.identification_state is IdentificationState.IDENTIFIED


def test_full_auto_single_rewrite_leaves_the_track_identified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-identified-single-rewrite")
    service = _single_rewrite_service(seeded, monkeypatch)
    events: list[dict[str, Any]] = []
    try:
        result = _run_full_auto(service, seeded, events, monkeypatch)
        item = result["items"][0]
        record = _record(service, Path(item["target_path"]))
    finally:
        service.close()

    assert item["outcome"] == "applied"
    assert record.identification_state is IdentificationState.IDENTIFIED


def test_processing_does_not_identify_a_written_track_again(tmp_path: Path) -> None:
    """0.9.10: a verified tag write keeps the song's fingerprint and research, and the same audio
    fingerprinted again changes neither. Only the deeper look that it never had is due."""

    seeded, service = _seed(tmp_path, "identified-research-due")
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        _apply(service, seeded.source_path, seeded.candidate_id)
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(
            seeded.source_path
        )
        due = _processing(service).research_due((seeded.source_path,))
        record = _record(service, seeded.source_path)
    finally:
        service.close()

    assert record.identification_state is IdentificationState.IDENTIFIED
    assert due[seeded.source_path] == "deep_research"


def test_accepted_reviewer_decisions_set_the_state_and_survive_new_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reviewer's candidate decision written by Full Auto stays identified, and research after
    the write closes as written (identified); a reviewer's keep is unresolved and stays so."""

    from tests.unit.automation.test_v0770_reviewer_decisions import (
        RELEASE,
        _inventory,
        _research_again,
    )
    from tests.unit.automation.test_v0770_reviewer_decisions import (
        _run_full_auto as _decision_full_auto,
    )

    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-identified-decisions")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.record_reviewer_decision(
            seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
        )
        written = _decision_full_auto(service, seeded, monkeypatch)
        after_write = _inventory(service).identification_state
        _research_again(service, seeded)
        after_research = _inventory(service)
    finally:
        service.close()
    kept_seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-identified-kept")
    service = AutomationService.open(kept_seed.app_paths)
    try:
        service.keep_reviewed(kept_seed.source_path, note="The tags are right.")
        kept = _inventory(service).identification_state
    finally:
        service.close()

    assert written["item"]["outcome"] == "applied", written["item"]
    assert after_write == "identified"
    assert after_research.identification_state == "identified"
    assert after_research.review_state == "not_ready"
    assert kept == "unresolved"
