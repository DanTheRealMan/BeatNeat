"""Old wrong-performer holds get one bounded research chance, never approval."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import library_processing as processing
from beatneat.domain.pipeline import IdentificationState, ReviewState


@pytest.mark.parametrize(
    "change,expected",
    [
        ({}, True),
        ({"stamped": True}, False),
        ({"origin": "manual"}, False),
        ({"origin": "full_auto"}, False),
        ({"due": False}, False),
        ({"review": ReviewState.APPROVED}, False),
        ({"status": "applied"}, False),
        ({"provider": "acoustid+musicbrainz"}, False),
        ({"artist": None}, False),
        ({"artist": "[Unknown Artist]"}, False),
        ({"artist": "Various Artists"}, False),
        ({"artist": "The Cover Artist"}, False),
        ({"title": "Different Song"}, False),
    ],
)
def test_named_artist_conflict_refresh_is_once_due_and_without_any_prior_decision(
    monkeypatch, change, expected
):
    candidate = SimpleNamespace(
        provider=change.get("provider", "musicbrainz-deep-research"),
        status=change.get("status", "proposed"),
        artist="Cover Artist",
        title="Fixture Song",
        album="Artist Album",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        query_summary=(
            "original-album verification v18; precision-guards policy v1"
            "; canonical primary Album release context; "
            "corroborating-catalog policy v1"
            + ("; performer-priority policy v1" if change.get("stamped") else "")
        ),
    )
    record = SimpleNamespace(
        path=Path("01 Fixture Song.mp3"),
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=change.get("review", ReviewState.REQUIRED),
        confidence_score=0.99,
        artist=change.get("artist", "Local Artist"),
        title=change.get("title", "Fixture Song"),
        album="Greatest Hits",
        album_artist="Various Artists",
    )

    class Repository:
        def __init__(self, session):
            pass

        def list_current_candidates(self, path, *, limit):
            return (candidate,)

        def get_latest_decision(self, path):
            return SimpleNamespace(origin=change["origin"]) if change.get("origin") else None

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Repository)
    service = processing.LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),
        fingerprint=object(),
        identification_factory=lambda: None,
        deep_research_factory=lambda: None,
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda record: change.get("due", True))
    assert service._needs_deep_research(record) is expected
