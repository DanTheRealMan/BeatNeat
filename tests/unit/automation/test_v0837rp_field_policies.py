"""0.8.37 part RP: the field write policies on every route.

A temporary library of synthetic MP3s and research candidates stored through the repository:
Review's projection shows a kept field at the file's value ("kept by your field policy"), every
approval keeps it, an album change whose date the policy keeps is held (Approve All leaves it, a
manual approval is refused, Full Auto holds the track), the Apply preview refuses an approval made
before the policy changed, and the automatic rewrites leave out a file whose planned values break
a policy. Defaults keep today's behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.automation import service as automation_module
from beatneat.automation.isolated_writes import IsolatedMetadataWriter
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.review_repository import FieldPolicyHold, IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


def _proposal(**values: Any) -> CandidateProposal:
    base: dict[str, Any] = {
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "rec-1",
        "provider_release_id": "rel-1",
        "title": "Xanadu",
        "artist": "Rush",
        "album": "A Farewell to Kings",
        "release_group_id": None,
        "release_date": "1977-09-01",
        "original_release_date": "1977-09-01",
        "edition": "Official",
        "source_url": None,
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "rank": 1,
        "query_summary": "original-album verification v18. Human review remains required.",
        "retrieved_at": datetime.now(UTC),
        "genre": "Progressive Rock",
        "composer": "Neil Peart",
    }
    base.update(values)
    return CandidateProposal(**base)


@pytest.fixture
def library(tmp_path: Path) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    track = _track(
        music / "Rush" / "01 Xanadu.mp3",
        title="Xanadu",
        number=1,
        album="Exit Stage Left",
    )
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    try:
        yield service, track
    finally:
        service.close()


def _propose(service: AutomationService, track: Path, **values: Any) -> str:
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).replace_candidates(track, (_proposal(**values),))
    with service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(track)
    assert item is not None
    return item.top_candidate_id


def _item(service: AutomationService, track: Path) -> Any:
    with service.session_factory() as session:
        return IdentificationReviewRepository(session).get_queue_item(track)


def _approved(service: AutomationService) -> ReviewDecisionModel:
    with service.session_factory() as session:
        decision = session.scalars(
            select(ReviewDecisionModel)
            .where(ReviewDecisionModel.decision == "approved")
            .order_by(ReviewDecisionModel.sequence.desc())
        ).first()
        assert decision is not None
        session.expunge(decision)
        return decision


def test_by_default_every_proposed_value_is_kept_as_today(library: Any) -> None:
    service, track = library
    candidate = _propose(service, track)
    item = _item(service, track)
    assert item.field_policy_kept == () and item.field_policy_hold is None
    assert item.proposed_album == "A Farewell to Kings"
    service.approve(track, candidate)
    assert _approved(service).proposed_album == "A Farewell to Kings"


def test_review_shows_a_kept_field_and_every_approval_keeps_it(library: Any) -> None:
    service, track = library
    service.update_settings({"field_policy_genre": "never_change"})
    candidate = _propose(service, track)
    item = _item(service, track)
    assert item.field_policy_kept == ("genre",)
    assert item.proposed_genre is None and item.current_genre is None
    assert item.proposed_album == "A Farewell to Kings"
    service.approve(track, candidate)
    decision = _approved(service)
    assert decision.proposed_genre is None and decision.proposed_album == "A Farewell to Kings"
    assert decision.proposed_composer == "Neil Peart"


def test_fill_only_if_empty_fills_the_missing_composer_and_keeps_the_album(library: Any) -> None:
    service, track = library
    service.update_settings(
        {"field_policy_album": "fill_if_empty", "field_policy_composer": "fill_if_empty"}
    )
    candidate = _propose(service, track)
    item = _item(service, track)
    # The album is kept (the file has one) and, with it, the album's date.
    assert set(item.field_policy_kept) == {"album", "date"}
    assert item.proposed_album == "Exit Stage Left"
    assert item.proposed_composer == "Neil Peart"
    service.approve(track, candidate)
    decision = _approved(service)
    assert (
        decision.proposed_album == "Exit Stage Left" and decision.proposed_composer == "Neil Peart"
    )


def test_strong_evidence_only_keeps_a_release_field_of_a_weak_release_match(library: Any) -> None:
    service, track = library
    service.update_settings({"field_policy_genre": "strong_evidence_only"})
    _propose(service, track, release_confidence_score=0.40)
    assert _item(service, track).field_policy_kept == ("genre",)
    _propose(service, track, release_confidence_score=0.49)
    assert _item(service, track).field_policy_kept == ()


def test_an_album_change_whose_date_is_kept_is_held_on_every_route(library: Any) -> None:
    service, track = library
    service.update_settings({"field_policy_date": "never_change"})
    candidate = _propose(service, track)
    item = _item(service, track)
    assert item.field_policy_hold is not None and "half-written album" in item.field_policy_hold
    # Approve All leaves it in Review.
    everything = service.invoke("review.approve_all", {})
    assert everything["approved"] == 0 and everything["skipped_field_policy_holds"] == 1
    # A manual approval is refused, with the way out.
    with pytest.raises(ValueError, match="Keep current"):
        service.approve(track, candidate)
    # Keeping the album by hand writes the other fields.
    service.approve(track, candidate, lock_album=True)
    assert _approved(service).proposed_album == "Exit Stage Left"
    # The repository refuses a batch approval of a held proposal on its own too.
    _propose(service, track)
    with service.session_factory.begin() as session, pytest.raises(FieldPolicyHold):
        from beatneat.db.review_repository import ReviewDecisionTarget

        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=track, candidate_id=_item(service, track).top_candidate_id),)
        )


def test_full_auto_holds_the_track(library: Any) -> None:
    service, track = library
    service.update_settings({"field_policy_date": "never_change"})
    candidate = _propose(service, track)
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        service.approve(track, candidate, decision_origin="full_auto")
    assert held.value.classification is not None
    assert held.value.classification["reason"] == "field_policy_hold"


def test_the_apply_preview_refuses_an_approval_made_before_the_policy(library: Any) -> None:
    service, track = library
    candidate = _propose(service, track)
    service.approve(track, candidate)
    assert service.preview_review_apply(track, candidate)["writable"] is True
    service.update_settings({"field_policy_album": "never_change"})
    preview = service.preview_review_apply(track, candidate)
    assert preview["writable"] is False
    refusal = preview["write_refusal"]
    assert refusal["reason"] == "field_policy"
    assert "Album (Never change)" in refusal["message"]
    assert refusal["field_policy"][0]["field"] == "album"
    with pytest.raises(Exception, match="kept by your field policy"):
        service.execute_review_apply(
            track,
            candidate,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    # Approving again keeps the album; the write is allowed again.
    service.approve(track, candidate)
    assert service.preview_review_apply(track, candidate)["writable"] is True


@dataclass(frozen=True)
class _Plan:
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath

    def document(self) -> dict[str, Any]:
        return {"path": str(self.path)}


def test_the_automatic_rewrites_leave_out_a_file_whose_plan_breaks_a_policy(
    library: Any,
) -> None:
    service, track = library
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        values = ManagedID3Values(
            title=record.title,
            artist=record.artist,
            album_artist=record.album_artist,
            album=record.album,
            track_number=record.track_number,
            track_total=record.track_total,
            disc_number=record.disc_number,
            disc_total=record.disc_total,
            date=record.date,
            genre="Rock",
        )
    plan = _Plan(track, 1, 1, track.parent, values, PureWindowsPath(track.name))
    writer = IsolatedMetadataWriter(
        service, candidate_prefix="test-", record_decision=lambda *_args: None
    )
    # No genre on the file: Fill only if empty lets the write through, Never change does not.
    service.update_settings({"field_policy_genre": "fill_if_empty"})
    assert writer._field_policy_refusals([plan], service._settings()) == []
    service.update_settings({"field_policy_genre": "never_change"})
    refused = writer._field_policy_refusals([plan], service._settings())
    assert len(refused) == 1 and refused[0][1]["reason"] == "field_policy"
    # Strong evidence only does not hold back a rewrite (the rules are the user's own).
    service.update_settings({"field_policy_genre": "strong_evidence_only"})
    assert writer._field_policy_refusals([plan], service._settings()) == []
    # A plan that changes nothing passes whatever the policy.
    service.update_settings(
        {"field_policy_genre": "never_change", "field_policy_album": "never_change"}
    )
    unchanged = replace(plan, values=replace(values, genre=None))
    assert writer._field_policy_refusals([unchanged], service._settings()) == []


def test_values_you_type_are_exempt_unless_the_policies_cover_them(library: Any) -> None:
    service, track = library
    _propose(service, track)
    service.update_settings({"field_policy_genre": "never_change"})
    service.approve_values(track, evidence_note="Liner notes of the original LP.", genre="Comedy")
    assert _approved(service).proposed_genre == "Comedy"
    service.update_settings({"field_policy_reviewer_values": "apply"})
    service.approve_values(track, evidence_note="Liner notes of the original LP.", genre="Comedy")
    assert _approved(service).proposed_genre is None  # the file has none and keeps none
