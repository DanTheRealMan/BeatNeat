"""Recheck a live approval with a deterministic, in-process catalogue."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.integration.test_deep_research_service import (
    FakeDeepResearchProvider,
    _seed_fingerprinted_track,
)

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.proposal_continuity import RESEARCH_CHANGED
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget


@pytest.mark.parametrize("change", ["same", "album", "withdrawn", "release", "source", "pending"])
def test_research_rechecks_only_the_live_approval(
    tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Catalog(FakeDeepResearchProvider):
        album = "Sunlight"
        alternate = False

        def search_recordings(self, **kwargs):
            return tuple(
                replace(hit, title="Morning", artist_credit="The Players")
                for hit in super().search_recordings(**kwargs)
            )

        def recording(self, *args, **kwargs):
            song = super().recording(*args, **kwargs)
            release = song.releases[0]
            return replace(
                song,
                title="Morning",
                artist_credit="The Players",
                releases=(
                    replace(
                        release,
                        title=self.album,
                        release_group_title=self.album,
                        release_id="e392ab35-af4d-4bab-a25a-d0a9f0d62cf7"
                        if self.alternate
                        else release.release_id,
                    ),
                ),
            )

    now = datetime(2026, 4, 1, tzinfo=UTC)
    path = tmp_path / "The Players - Morning.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_fingerprinted_track(factory, path, now=now, duration=240)
    catalog = Catalog(now)
    research = DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: now)
    assert research.identify(path).disposition == "review_required"
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        lead = review.list_current_candidates(path, limit=1)[0]
        review.approve_candidates((ReviewDecisionTarget(path, lead.id),))
        approved = review.get_approved_decision(path, lead.id)
        assert approved is not None
        if change == "withdrawn":
            assert review.withdraw_approval(path)
        if change in {"source", "pending"}:
            from beatneat.db.models import InventoryRecordModel

            song = session.get(InventoryRecordModel, approved.inventory_record_id)
            assert song is not None
            if change == "source":
                song.modified_time_ns += 1
            else:
                from beatneat.domain.pipeline import RECORDING_CHECK_PENDING

                song.unresolved_reason = RECORDING_CHECK_PENDING
    if change == "album":
        catalog.album = "Evening"
    if change == "release":
        catalog.alternate = True
    # A canonical result can be reused from the first lookup. Exercise the actual
    # change at the boundary where the resolver hands over its ranked answer.
    store = IdentificationReviewRepository.replace_candidates

    def deliver(self, path, proposals, **kwargs):
        if change in {"album", "release"}:
            changes = (
                {"album": "Evening"} if change == "album" else {"provider_release_id": "other"}
            )
            proposals = (replace(proposals[0], **changes), *proposals[1:])
        return store(self, path, proposals, **kwargs)

    monkeypatch.setattr(IdentificationReviewRepository, "replace_candidates", deliver)
    research.identify(path)
    with factory() as session:
        review = IdentificationReviewRepository(session)
        row = review.get_queue_item(path)
        assert row is not None
        if change == "same":
            assert row.top_candidate_id == lead.id
            assert review.get_approved_decision(path, lead.id) == approved
        else:
            assert review.get_approved_decision(path, lead.id) is None
            if change == "pending":
                assert row.recording_check_pending
            elif change != "withdrawn":
                from beatneat.application.review_warnings import approval_warnings

                assert "approve it again" in row.reason.lower()
                assert RESEARCH_CHANGED in approval_warnings(row)
                with pytest.raises(ValueError, match="approve it again"):
                    review.approve_candidates(
                        (ReviewDecisionTarget(path, row.top_candidate_id),), origin="full_auto"
                    )
