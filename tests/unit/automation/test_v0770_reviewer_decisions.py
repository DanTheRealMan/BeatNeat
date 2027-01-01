"""0.7.70 (roadmap 10): durable reviewer decisions that survive new research and renames.

A workflow analysis (findings W1-W3, W18):

* W1: ``review.approve`` took only review state 'required'; rows whose research agreed with
  the tags ('not_ready') or held an older album-locked approval refused with "Identification
  proposal is no longer actionable", so they were re-approved as ``approve_values``.
* W2: candidate ids belong to one research run; re-research minted new ids and the reviewed
  candidate "disappeared" (#439, #575 Carol Douglas d506c92e -> c053c4ae, the same MusicBrainz
  release), so decisions were re-pointed by hand.
* W3: the inventory is keyed by path; after a Full Auto rename the old path was "Unknown
  inventory path" (#981), so 18 separate scripts kept old-to-new path maps.
* a re-review: 1,107 of 2,062 rows came back with a proposal the reviewer had held; 3,531 of
  5,820 "settle" rows bounced back to Review.

Every test uses the synthetic UAT sandbox (one owned MP3, offline synthetic research).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _Artwork, _use_artwork

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.review_warnings import TITLE_WARNING
from beatneat.application.uat_seed import (
    _FIXED_TIME,
    _SyntheticAcoustId,
    _SyntheticFingerprintAdapter,
    _SyntheticMusicBrainz,
    seed_synthetic_uat,
)
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService, _FullAutoExpectedOutcome
from beatneat.db.models import (
    AppSettingModel,
    FingerprintModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    REJECTED_RELEASE_MESSAGE,
    IdentificationReviewRepository,
    ReviewDecisionTarget,
)
from beatneat.db.reviewer_decision_repository import (
    KEPT_AS_REVIEWED_REASON,
    ReviewerDecisionRepository,
)
from beatneat.db.settings_repository import USER_SETTINGS_KEY

RELEASE = "87654321-4321-4321-8321-cba987654321"  # the synthetic research's release
OTHER_RELEASE = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0770")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _inventory(service: AutomationService) -> InventoryRecordModel:
    with service.session_factory() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        session.expunge(inventory)
        return inventory


def _candidates(service: AutomationService) -> list[IdentificationCandidateModel]:
    with service.session_factory() as session:
        models = list(
            session.scalars(
                select(IdentificationCandidateModel).order_by(
                    IdentificationCandidateModel.retrieved_at, IdentificationCandidateModel.id
                )
            )
        )
        for model in models:
            session.expunge(model)
        return models


def _research_again(service: AutomationService, seeded: Any) -> str:
    """Fingerprint (when reset) and identify the fixture again: a new run, new candidate ids."""

    path = Path(_inventory(service).path)
    FingerprintService(
        service.session_factory, _SyntheticFingerprintAdapter(path)
    ).fingerprint_file(path)
    outcome = IdentificationService(
        session_factory=service.session_factory,
        acoustid=_SyntheticAcoustId(),
        musicbrainz=_SyntheticMusicBrainz(),
        now=lambda: _FIXED_TIME,
    ).identify(path)
    return str(outcome.run_id)


def _add_candidate(
    service: AutomationService, *, release: str, title: str, rank: int, confidence: float
) -> str:
    """A second candidate of the current run (another release)."""

    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        model = session.scalar(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.identification_run_id
                == inventory.current_identification_run_id
            )
        )
        assert model is not None
        other = IdentificationCandidateModel(
            **{
                column.name: getattr(model, column.name)
                for column in IdentificationCandidateModel.__table__.columns
                if column.name != "id"
            }
        )
        other.id = str(uuid.uuid4())
        other.provider_release_id = release
        other.title = title
        other.album = f"{title} Album"
        other.rank = rank
        other.confidence_score = confidence
        other.recording_confidence_score = confidence
        session.add(other)
        inventory.candidate_count += 1
        return other.id


def _queue_top(service: AutomationService) -> str | None:
    items = service.list_review(limit=10)["items"]
    return None if not items else str(items[0]["top_candidate_id"])


# --- W2: a candidate by release id survives re-research ---------------------------------------


def test_a_candidate_decision_names_the_release_and_survives_new_candidate_ids(
    service: AutomationService, seeded: Any
) -> None:
    first = service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="The 2026 album is right.", release_id=RELEASE
    )
    assert first["materialized"]["action"] == "approved"
    approved_id = first["materialized"]["approval"]["candidate_id"]
    assert approved_id == seeded.candidate_id
    assert _inventory(service).review_state == "approved"
    with service.session_factory() as session:
        latest = IdentificationReviewRepository(session).get_latest_decision(seeded.source_path)
    assert latest is not None and latest.origin == "manual"

    # Research runs again (a due provider retry, a Full Auto refresh): new candidate ids.
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        # The approval was never written; research may still replace the run.
        inventory.review_state = "required"
    run = _research_again(service, seeded)
    current = [c for c in _candidates(service) if c.identification_run_id == run]
    assert len(current) == 1 and current[0].id != seeded.candidate_id
    # Before 0.7.70 the reviewed candidate id is gone: approving it is refused.
    with pytest.raises(ValueError, match="stale"):
        service.approve(seeded.source_path, seeded.candidate_id)

    reconciled = service.reconcile_reviewer_decisions(paths=[seeded.source_path])
    (item,) = reconciled["items"]
    assert item["action"] == "approved", item
    assert item["approval"]["candidate_id"] == current[0].id
    decision = service.list_reviewer_decisions(paths=[seeded.source_path])["items"][0]
    assert decision["status"] == "active" and decision["fit"] == "fits"
    assert decision["approved_now"] is True
    assert [event["event"] for event in decision["events"]] == ["approved", "approved"]


# --- W1: a decision governs whatever the Review state ------------------------------------------


@pytest.mark.parametrize("state", ["not_ready", "approved_other", "approved_automatic"])
def test_a_candidate_decision_is_approved_from_any_review_state(
    service: AutomationService, seeded: Any, state: str
) -> None:
    # Another release of this song, so the title check doesn't mask the approval state.
    other = _add_candidate(
        service, release=OTHER_RELEASE, title="Synthetic Source", rank=2, confidence=0.5
    )
    if state == "not_ready":
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            assert inventory is not None
            inventory.review_state = "not_ready"
    else:
        service.approve(
            seeded.source_path,
            other if state == "approved_other" else seeded.candidate_id,
            decision_origin="manual" if state == "approved_other" else "full_auto",
        )
    if state == "approved_other":
        # 0.7.69: review.approve of another candidate is refused ("no longer actionable").
        with pytest.raises(ValueError, match=r"stale|no longer actionable"):
            service.approve(seeded.source_path, seeded.candidate_id)

    result = service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
    )

    assert result["materialized"]["action"] == "approved"
    with service.session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            seeded.source_path, seeded.candidate_id
        )
    assert decision is not None and decision.origin == "manual"
    assert _inventory(service).review_state == "approved"


def test_a_candidate_decision_cannot_override_a_title_warning_on_the_approved_release(
    service: AutomationService, seeded: Any
) -> None:
    other = _add_candidate(service, release=OTHER_RELEASE, title="Other", rank=2, confidence=0.5)
    service.approve(seeded.source_path, other)
    result = service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
    )
    assert result["materialized"]["action"] == "not_approved"
    assert result["materialized"]["approval_warnings"] == [TITLE_WARNING]
    assert not result["media_changed"]


def test_a_release_research_does_not_offer_is_refused_or_becomes_stale(
    service: AutomationService, seeded: Any
) -> None:
    with pytest.raises(ValueError, match="not among this track's research candidates"):
        service.record_reviewer_decision(
            seeded.source_path, kind="candidate", note="x", release_id=OTHER_RELEASE
        )
    # Recorded while research had not run yet (pending), then research does not offer it.
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        run_id = inventory.current_identification_run_id
        inventory.current_identification_run_id = None
    recorded = service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="From my own lookup.", release_id=OTHER_RELEASE
    )
    assert recorded["materialized"]["action"] == "pending"
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.current_identification_run_id = run_id
    reconciled = service.reconcile_reviewer_decisions(paths=[seeded.source_path])
    assert reconciled["items"][0]["action"] == "recorded_stale"
    listed = service.list_reviewer_decisions(statuses=["stale"])["items"]
    assert [item["stale_reason"] for item in listed] == ["release_not_in_evidence"]


# --- keep: the API keep, closed for good -------------------------------------------------------


def test_keep_closes_the_review_row_and_new_research_does_not_reopen_it(
    service: AutomationService, seeded: Any
) -> None:
    assert _queue_top(service) == seeded.candidate_id
    kept = service.keep_reviewed(seeded.source_path, note="The tags are right.")

    assert kept["review_effect"] == "review_closed"
    assert kept["decision"]["kept"]["title"] == "Synthetic Source"
    assert _queue_top(service) is None
    inventory = _inventory(service)
    assert inventory.review_state == "rejected"
    assert (inventory.unresolved_reason or "").startswith(KEPT_AS_REVIEWED_REASON)

    # Research runs again: before 0.7.70 the same proposal came back (rereview-0714).
    with service.session_factory.begin() as session:
        inventory_model = session.scalar(select(InventoryRecordModel))
        assert inventory_model is not None
        inventory_model.review_state = "not_ready"
        inventory_model.unresolved_reason = None
    _research_again(service, seeded)
    assert _queue_top(service) is None
    assert _inventory(service).review_state == "rejected"
    events = service.list_reviewer_decisions()["items"][0]["events"]
    assert [event["event"] for event in events] == ["closed", "closed"]


def test_keep_goes_stale_when_the_kept_tags_change(service: AutomationService, seeded: Any) -> None:
    service.keep_reviewed(seeded.source_path, note="The tags are right.")
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.title = "Another Title"
    (item,) = service.reconcile_reviewer_decisions(paths=[seeded.source_path])["items"]
    assert item["action"] == "recorded_stale" and item["fit_reason"] == "tags_changed"
    # A stale decision is revoked (acknowledged) or superseded; nothing else.
    decision_id = item["decision_id"]
    revoked = service.revoke_reviewer_decision(decision_id, reason="Seen; the new title is fine.")
    assert revoked["decision"]["status"] == "revoked"
    with pytest.raises(ValueError, match="already revoked"):
        service.revoke_reviewer_decision(decision_id, reason="again")


def test_an_audio_change_makes_a_decision_stale(service: AutomationService, seeded: Any) -> None:
    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Waiting for a ruling.")
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        current = session.get(FingerprintModel, inventory.current_fingerprint_id)
        assert current is not None
        other = FingerprintModel(
            algorithm=current.algorithm,
            algorithm_version=current.algorithm_version,
            duration_ms=current.duration_ms,
            fingerprint_payload="another recording",
            fingerprint_digest="f" * 64,
            generated_at=current.generated_at,
        )
        session.add(other)
        session.flush()
        inventory.current_fingerprint_id = other.id
    (item,) = service.reconcile_reviewer_decisions(paths=[seeded.source_path])["items"]
    assert (item["action"], item["fit_reason"]) == ("recorded_stale", "audio_changed")


# --- reject: never re-proposed, never approved automatically ------------------------------------


def test_a_rejected_release_is_never_proposed_or_approved_automatically(
    service: AutomationService, seeded: Any
) -> None:
    other = _add_candidate(
        service, release=OTHER_RELEASE, title="Synthetic Source", rank=2, confidence=0.5
    )
    assert _queue_top(service) == seeded.candidate_id
    service.record_reviewer_decision(
        seeded.source_path, kind="reject", note="A reissue.", release_id=RELEASE
    )
    # Review shows the next candidate; the rejected one is marked.
    assert _queue_top(service) == other
    listed = {
        item["id"]: item["reviewer_rejected"]
        for item in service.list_candidates(seeded.source_path)["items"]
    }
    assert listed == {seeded.candidate_id: True, other: False}
    # An automatic approval of it is a hold (the repository refuses it too).
    with pytest.raises(_FullAutoExpectedOutcome) as held:
        service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
    assert held.value.classification == {
        "reason": "reviewer_rejected_release",
        "release_id": RELEASE,
    }
    with (
        service.session_factory.begin() as session,
        pytest.raises(ValueError, match=REJECTED_RELEASE_MESSAGE[:40]),
    ):
        IdentificationReviewRepository(session).approve_candidates(
            (ReviewDecisionTarget(path=seeded.source_path, candidate_id=seeded.candidate_id),),
            origin="full_auto",
        )
    # A reviewer's own approval of it in Review retires the rejection.
    service.approve(seeded.source_path, seeded.candidate_id)
    statuses = {item["kind"]: item["status"] for item in service.list_reviewer_decisions()["items"]}
    assert statuses == {"reject": "superseded"}


def test_full_auto_checks_the_remaining_proposals_title_before_a_rejected_release(
    service: AutomationService, seeded: Any
) -> None:
    other = _add_candidate(service, release=OTHER_RELEASE, title="Other", rank=2, confidence=0.5)
    service.record_reviewer_decision(
        seeded.source_path, kind="reject", note="A reissue.", release_id=RELEASE
    )
    assert _queue_top(service) == other
    with pytest.raises(_FullAutoExpectedOutcome) as held:
        service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
    assert held.value.classification == {"approval_warnings": [TITLE_WARNING]}


def test_rejecting_the_approved_release_withdraws_the_approval(
    service: AutomationService, seeded: Any
) -> None:
    service.approve(seeded.source_path, seeded.candidate_id, decision_origin="full_auto")
    assert _inventory(service).review_state == "approved"
    rejected = service.record_reviewer_decision(
        seeded.source_path, kind="reject", note="Wrong edition.", release_id=RELEASE
    )
    assert rejected["review_effect"] == "approval_withdrawn"
    assert _inventory(service).review_state == "required"
    with service.session_factory() as session:
        assert (
            IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, seeded.candidate_id
            )
            is None
        )


# --- a person's own Review decision retires a decision that says otherwise ----------------------


def test_a_manual_approval_of_another_release_supersedes_a_candidate_decision(
    service: AutomationService, seeded: Any
) -> None:
    other = _add_candidate(service, release=OTHER_RELEASE, title="Other", rank=2, confidence=0.5)
    service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
    )
    # The desktop renews the same approval at Apply time: the decision stands.
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates(
            (ReviewDecisionTarget(path=seeded.source_path, candidate_id=seeded.candidate_id),)
        )
    assert service.list_reviewer_decisions()["items"][0]["status"] == "active"
    # Another candidate approved in Review (after Review reopens the row): it is superseded.
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).reopen_for_reviewer_decision(seeded.source_path)
    service.approve(seeded.source_path, other)
    (decision,) = service.list_reviewer_decisions()["items"]
    assert decision["status"] == "superseded"
    assert decision["events"][-1]["reason"] == "review_decision"


def test_recording_a_new_intent_supersedes_the_previous_one(
    service: AutomationService, seeded: Any
) -> None:
    hold = service.record_reviewer_decision(seeded.source_path, kind="hold", note="Wait.")
    keep = service.keep_reviewed(seeded.source_path, note="Fine as is.")
    assert keep["decision"]["supersedes_id"] == hold["decision"]["id"]
    statuses = [
        (item["kind"], item["status"]) for item in service.list_reviewer_decisions()["items"]
    ]
    assert statuses == [("keep", "active"), ("hold", "superseded")]


# --- W3: a former path names the same track -----------------------------------------------------


def test_a_former_path_resolves_to_the_renamed_file(
    service: AutomationService, seeded: Any, tmp_path: Path
) -> None:
    old = seeded.source_path
    new = old.with_name("MP3 Cleaner UAT - Synthetic Verified Title.mp3")
    old.rename(new)
    stat = new.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).relocate_filename_only(
            source_path=old,
            target_path=new,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
        )
    # Before 0.7.70: "Unknown inventory path" (#981).
    with pytest.raises(ValueError, match="is not in the Library"):
        service.get_inventory(old)
    resolved = service.resolve_library_paths([old, new, tmp_path / "never.mp3"])
    assert [item.get("followed") for item in resolved["items"]] == [True, False, None]
    assert resolved["items"][0]["path"] == str(new)
    assert resolved["unknown_count"] == 1

    recorded = service.record_reviewer_decision(old, kind="hold", note="Decided on the old name.")
    assert recorded["path_followed"] is True and recorded["path"] == str(new)
    listed = service.list_reviewer_decisions(paths=[old])["items"]
    assert [item["path"] for item in listed] == [str(new)]
    assert listed[0]["former_paths"] == [str(old)]


# --- Full Auto ---------------------------------------------------------------------------------


def _run_full_auto(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch, **settings: Any
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            **settings,
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    _use_artwork(monkeypatch, _Artwork(()))
    path = Path(_inventory(service).path)
    preview = service.preview_full_auto([path])
    result = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    return {"preview": preview, "result": result, "item": result["items"][0]}


@pytest.mark.parametrize(
    ("kind", "outcome", "count"),
    [
        ("keep", "reviewer_kept", "reviewer_kept_count"),
        ("hold", "reviewer_hold", "reviewer_hold_count"),
    ],
)
def test_full_auto_writes_nothing_for_a_kept_or_held_track(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    outcome: str,
    count: str,
) -> None:
    before = seeded.source_path.read_bytes()
    service.record_reviewer_decision(seeded.source_path, kind=kind, note="Reviewed.")

    run = _run_full_auto(service, seeded, monkeypatch)

    item = run["item"]
    assert item["outcome"] == outcome, item
    assert item["requires_attention"] is False and item["applied"] is False
    assert item["reviewer_decision"]["kind"] == kind
    assert run["result"][count] == 1
    assert seeded.source_path.read_bytes() == before


@pytest.mark.parametrize(
    ("kind", "outcome"), [("keep", "reviewer_kept"), ("hold", "reviewer_hold")]
)
def test_full_auto_follows_a_decision_while_its_setting_cannot_be_read(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    outcome: str,
) -> None:
    """0.9.12: a damaged setting never costs a person's decision."""

    before = seeded.source_path.read_bytes()
    service.record_reviewer_decision(seeded.source_path, kind=kind, note="Reviewed.")
    service.update_settings({"theme": "light"})
    with service.session_factory.begin() as session:
        row = session.get_one(AppSettingModel, USER_SETTINGS_KEY)
        saved = json.loads(row.value)
        row.value = json.dumps({**saved, "reviewer_decisions_in_full_auto": "later"})

    item = _run_full_auto(service, seeded, monkeypatch)["item"]

    assert (item["outcome"], item["applied"]) == (outcome, False), item
    assert seeded.source_path.read_bytes() == before


def test_full_auto_ignores_decisions_with_the_setting_off(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Reviewed.")

    run = _run_full_auto(service, seeded, monkeypatch, reviewer_decisions_in_full_auto=False)

    assert run["item"]["outcome"] != "reviewer_hold"
    assert "reviewer_decision" not in run["item"]


def test_full_auto_writes_a_candidate_decision_and_does_not_cycle_it_back(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
    )

    first = _run_full_auto(service, seeded, monkeypatch)

    assert first["item"]["outcome"] == "applied", first["item"]
    assert inspect_media(Path(_inventory(service).path)).metadata.title == (
        "Synthetic Verified Title"
    )
    (decision,) = service.list_reviewer_decisions()["items"]
    assert decision["fit"] == "written"

    # Research runs again after the write: the new proposal is closed, not re-reviewed.
    _research_again(service, seeded)
    assert _queue_top(service) is None or _inventory(service).review_state != "required"
    assert _inventory(service).review_state == "not_ready"
    second = _run_full_auto(service, seeded, monkeypatch)
    assert second["item"]["outcome"] == "reviewer_decision_written", second["item"]
    assert second["result"]["reviewer_decision_written_count"] == 1


def test_full_auto_holds_a_stale_decision(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    service.keep_reviewed(seeded.source_path, note="The tags are right.")
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.album = "Changed Elsewhere"

    # 0.7.71: holding is no longer the default (reviewer_decision_stale_route).
    run = _run_full_auto(service, seeded, monkeypatch, reviewer_decision_stale_route="hold")

    item = run["item"]
    assert item["outcome"] == "reviewer_decision_stale", item
    assert item["requires_attention"] is True
    assert item["recovery_classification"]["stale_reason"] == "tags_changed"
    assert run["result"]["reviewer_decision_stale_count"] == 1
    assert seeded.source_path.read_bytes() == before


# --- the decision tables are append-only --------------------------------------------------------


def test_decisions_and_events_cannot_be_rewritten(service: AutomationService, seeded: Any) -> None:
    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Wait.")
    for statement in (
        "UPDATE reviewer_decisions SET note = 'x'",
        "DELETE FROM reviewer_decisions",
        "UPDATE reviewer_decision_events SET reason = 'x'",
        "DELETE FROM inventory_path_history",
    ):
        with pytest.raises(Exception, match="append-only"), service.session_factory.begin() as s:
            if "events" in statement:
                s.execute(
                    text(
                        "INSERT INTO reviewer_decision_events (decision_id, event, reason, "
                        "message, details, occurred_at) SELECT id, 'revoked', 'revoked', 'm', "
                        "'{}', '2026-10-15 00:00:00' FROM reviewer_decisions"
                    )
                )
            if "inventory_path_history" in statement:
                s.execute(
                    text(
                        "INSERT INTO inventory_path_history (inventory_record_id, "
                        "normalized_path, path, reason, recorded_at) VALUES (1, 'a', 'a', "
                        "'apply', '2026-10-15 00:00:00')"
                    )
                )
            s.execute(text(statement))
    with service.session_factory() as session:
        decisions = ReviewerDecisionRepository(session).page()[0]
    assert [item.status for item in decisions] == ["active"]


def test_an_undone_decision_is_stale_and_never_written_again(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Undo stands: a decision whose write was undone is not re-applied by the next pass."""

    service.record_reviewer_decision(
        seeded.source_path, kind="candidate", note="Reviewed.", release_id=RELEASE
    )
    written = _run_full_auto(service, seeded, monkeypatch)
    assert written["item"]["outcome"] == "applied"
    path = Path(_inventory(service).path)
    service.undo_review_apply(str(written["item"]["metadata_operation_id"]))
    undone = path.read_bytes()
    assert inspect_media(path).metadata.title == "Synthetic Source"

    # The default protection of an undone Apply takes priority over a stale decision.
    protected = _run_full_auto(service, seeded, monkeypatch, reviewer_decision_stale_route="hold")
    assert protected["item"]["outcome"] == "manual_release_review"
    assert protected["item"]["recovery_classification"]["reason"] == "review_apply_undone"
    assert path.read_bytes() == undone

    # Even when fresh proposals are allowed, the stale decision must not write again.
    again = _run_full_auto(
        service,
        seeded,
        monkeypatch,
        full_auto_reviewed_metadata="automatic",
        reviewer_decision_stale_route="hold",
    )

    item = again["item"]
    assert item["outcome"] == "reviewer_decision_stale", item
    assert item["recovery_classification"]["stale_reason"] == "written_values_changed"
    assert path.read_bytes() == undone
    (decision,) = service.list_reviewer_decisions()["items"]
    assert decision["status"] == "stale"
    # Research of the undone file does not close it either: it waits for the reviewer.
    _research_again(service, seeded)
    assert _inventory(service).review_state == "required"


def _png_file(path: Path, color: str) -> tuple[Path, str]:
    import hashlib
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (600, 600), color).save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path, hashlib.sha256(buffer.getvalue()).hexdigest()


def test_a_cover_decision_is_the_full_auto_choice_and_the_confirmation_binds_it(
    service: AutomationService, seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image, sha = _png_file(tmp_path / "reviewed.png", "navy")
    other, other_sha = _png_file(tmp_path / "other.png", "maroon")
    recorded = service.record_reviewer_decision(
        seeded.source_path,
        kind="cover",
        note="The original sleeve.",
        cover={"image_path": str(image)},
    )
    assert recorded["decision"]["cover"] == {"image_path": str(image), "sha256": sha}
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    path = seeded.source_path
    preview = service.preview_full_auto([path])
    (choice,) = preview["preview"]["artwork_choices"]
    assert (choice["image_path"], choice["image_sha256"]) == (str(image), sha)
    assert preview["artwork_choices_from_decisions"] == [
        {"path": str(path), "decision_id": recorded["decision"]["id"]}
    ]
    # The request's own choice wins.
    named = service.preview_full_auto([path], artwork_choices={str(path): {"keep_current": True}})
    assert named["preview"]["artwork_choices"] == [{"path": str(path), "keep_current": True}]
    assert "artwork_choices_from_decisions" not in named
    # Another cover decision after the preview changes what execute would embed: refused.
    service.record_reviewer_decision(
        seeded.source_path, kind="cover", note="Changed.", cover={"image_path": str(other)}
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    assert service.preview_full_auto([path])["preview"]["artwork_choices"][0]["image_sha256"] == (
        other_sha
    )
    # Off: only the batch's own choices count.
    service.update_settings({"reviewer_decision_covers_in_full_auto": False})
    assert "artwork_choices" not in service.preview_full_auto([path])["preview"]
    # A changed or missing image file is reported, never fatal.
    service.update_settings({"reviewer_decision_covers_in_full_auto": True})
    other.write_bytes(b"not the reviewed image")
    reported = service.preview_full_auto([path])
    assert "artwork_choices" not in reported["preview"]
    assert reported["artwork_choice_decision_errors"][0]["path"] == str(path)


def test_approve_all_leaves_a_decided_track_alone(service: AutomationService, seeded: Any) -> None:
    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Ruling pending.")
    assert service.approve_all()["approved"] == 0
    assert _inventory(service).review_state == "required"
    revoked = service.list_reviewer_decisions()["items"][0]["id"]
    service.revoke_reviewer_decision(revoked, reason="Ruled.")
    assert service.approve_all()["approved"] == 1


def test_with_the_setting_off_new_research_reopens_a_kept_track(
    service: AutomationService, seeded: Any
) -> None:
    service.keep_reviewed(seeded.source_path, note="The tags are right.")
    service.update_settings({"reviewer_decisions_close_research": False})
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.review_state = "not_ready"
        inventory.unresolved_reason = None
    _research_again(service, seeded)
    assert _inventory(service).review_state == "required"
    assert _queue_top(service) is not None


def test_decisions_follow_a_committed_target_that_replaced_its_source_row(
    service: AutomationService, seeded: Any
) -> None:
    """``project_committed_file`` may promote a rescan's row of the target; the decisions and the
    former path go with the file, not with the retired source row."""

    service.record_reviewer_decision(seeded.source_path, kind="hold", note="Wait.")
    source = seeded.source_path
    target = source.with_name("Renamed by a write.mp3")
    source.rename(target)
    stat = target.stat()
    with service.session_factory.begin() as session:
        observed = InventoryRepository(session).upsert_discovered_file(
            path=target, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
        )
    with service.session_factory.begin() as session:
        InventoryRepository(session).project_committed_file(
            source_path=source,
            target_path=target,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="ok",
        )
    (decision,) = service.list_reviewer_decisions(paths=[target], statuses=["active"])["items"]
    assert decision["inventory_record_id"] == observed.id
    assert decision["kind"] == "hold" and decision["former_paths"] == [str(source)]
    old = service.list_reviewer_decisions(statuses=["superseded"])["items"]
    assert [item["events"][-1]["reason"] for item in old] == ["moved"]
    resolved = service.resolve_library_paths([source])["items"][0]
    assert resolved["followed"] is True and resolved["path"] == str(target)
