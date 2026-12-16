"""0.7.97 part A, P3-11's small correctness items.

* follow-up f finding 6 (file 1682): two approvals 0.14 s apart, the write applied the earlier:
  the later approval reports ``approval_conflict`` and the contradictions audit lists
  ``superseded_approvals``;
* follow-up f finding 8 ("Hey Kids"): one recording under two MusicBrainz recording ids is
  reported (``linked_recording_ids``).

Synthetic seed and database rows only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from tests.unit.automation.test_v0796a_approved_contradictions import (
    _audit,
    _copy,
    _flipped,
    _items,
    factory,
)

from beatneat.application.approval_conflicts import superseded_approvals
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, ReviewDecisionModel

__all__ = ["factory"]


def test_a_second_approval_seconds_later_reports_the_conflict(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approval-conflict")
    service = AutomationService.open(seeded.app_paths)
    try:
        first = service.approve_values(
            seeded.source_path, evidence_note="first answer", album="The Masters"
        )
        second = service.approve_values(
            seeded.source_path, evidence_note="second answer", album="Nilsson Schmilsson"
        )
        same = service.approve_values(
            seeded.source_path, evidence_note="same values again", album="Nilsson Schmilsson"
        )
        service.update_settings({"approval_conflict_seconds": 1})
    finally:
        service.close()

    assert "approval_conflict" not in first
    conflict = second["approval_conflict"]
    assert conflict["previous_decision_id"] == first["decision_id"]
    assert conflict["previous"]["album"] == "The Masters"
    assert conflict["current"]["album"] == "Nilsson Schmilsson"
    assert conflict["seconds_apart"] < 5
    assert "approval_conflict" not in same


def test_a_written_approval_superseded_within_the_window_is_listed(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-superseded")
    service = AutomationService.open(seeded.app_paths)
    try:
        written = service.approve_values(
            seeded.source_path, evidence_note="written", album="The Masters"
        )
        later = service.approve_values(
            seeded.source_path, evidence_note="later", album="Nilsson Schmilsson"
        )
        with service.session_factory.begin() as session:
            # The earlier approval is the one the write applied (as on file 1682).
            candidate = session.get(IdentificationCandidateModel, written["candidate_id"])
            assert candidate is not None
            candidate.status = "applied"
        listed = superseded_approvals(service.session_factory, seconds=5)
        narrow = superseded_approvals(service.session_factory, seconds=1)
        with service.session_factory() as session:
            decided = [
                row.decided_at
                for row in session.scalars(
                    select(ReviewDecisionModel).order_by(ReviewDecisionModel.sequence)
                )
            ]
    finally:
        service.close()

    (entry,) = listed
    assert entry["written_decision_id"] == written["decision_id"]
    assert entry["later_decision_id"] == later["decision_id"]
    assert entry["written"]["album"] == "The Masters"
    assert entry["later"]["album"] == "Nilsson Schmilsson"
    apart = (decided[-1] - decided[-2]).total_seconds()
    assert (narrow == []) is (apart > 1)


def test_one_recording_under_two_musicbrainz_ids_is_reported(factory: Any, tmp_path: Path) -> None:
    take = _items("hey-kids")
    early = datetime(2026, 9, 1, tzinfo=UTC)
    first = _copy(
        factory,
        tmp_path / "Get Born",
        "hey kids uk",
        title="Hey Kids",
        artist="Jet",
        album="Get Born",
        album_artist="Jet",
        date="2003",
        decided_at=early,
        items=take,
        recording="bcaa2e57-0000-4000-8000-000000000001",
    )
    second = _copy(
        factory,
        tmp_path / "Shine On",
        "hey kids eu",
        title="Hey Kids",
        artist="Jet",
        album="Are You Gonna Be My Girl",
        album_artist="Jet",
        date="2003",
        decided_at=early + timedelta(days=3),
        items=_flipped(take, 1, "hey-kids-eu"),
        recording="b1a65b7a-0000-4000-8000-000000000002",
    )
    result = _audit(factory)

    (linked,) = result["linked_recording_ids"]
    assert linked["recording_ids"] == [
        "b1a65b7a-0000-4000-8000-000000000002",
        "bcaa2e57-0000-4000-8000-000000000001",
    ]
    assert set(linked["paths"]) == {first, second}
