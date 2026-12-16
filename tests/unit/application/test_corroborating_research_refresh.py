"""Revisit stale automatic holds once without weakening release or manual authority."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.domain.pipeline import IdentificationState, ReviewState


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, True),
        ({"confidence": 0.80}, True),
        ({"confidence": 0.84}, False),
        ({"confidence": 0.98}, False),
        ({"marker": True}, False),
        ({"manual": True}, False),
        ({"decision_origin": "full_auto"}, True),
        ({"status": "selected"}, False),
        ({"status": "applied"}, False),
        ({"review": ReviewState.APPROVED}, False),
        ({"review": ReviewState.NOT_READY, "status": "applied"}, False),
        ({"album": "Known Original", "album_artist": "Example Artist"}, False),
        ({"album": "Known Original", "album_artist": "Various Artists"}, True),
        ({"provider": "acoustid+musicbrainz"}, False),
        ({"due": False}, False),
    ],
)
def test_current_authority_marker_does_not_strand_old_weak_catalog_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, object], expected: bool
) -> None:
    path = tmp_path / "Example Artist - Example Song.mp3"
    confidence = change.get("confidence", 0.8393074324)
    candidate = SimpleNamespace(
        status=change.get("status", "proposed"),
        provider=change.get("provider", "musicbrainz-deep-research"),
        title="Example Song",
        artist="Example Artist",
        album="Known Original",
        confidence_score=confidence,
        recording_confidence_score=confidence,
        release_confidence_score=0.49,
        query_summary="original-album verification v18; canonical primary Album release context"
        "; precision-guards policy v1"
        + ("; corroborating-catalog policy v1" if change.get("marker") else ""),
    )
    record = SimpleNamespace(
        path=path,
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=change.get("review", ReviewState.REQUIRED),
        confidence_score=confidence,
        album=change.get("album", "The Example Collection"),
        album_artist=change.get("album_artist", "Example Artist"),
    )

    class Repository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            assert limit == 1
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object:
            if change.get("manual"):
                return SimpleNamespace(origin="manual", decision="approved")
            origin = change.get("decision_origin")
            return SimpleNamespace(origin=origin) if origin else None

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Repository)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: change.get("due", True))
    assert service._needs_deep_research(record) is expected  # type: ignore[arg-type]
