from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.automation import service as automation


def _candidate(provider, score):
    return SimpleNamespace(
        album="Artist Album",
        artist="Fixture Artist",
        edition="Official",
        provider=provider,
        provider_recording_id="itunes-track-7"
        if provider == "independent-original-album"
        else "rec",
        provider_release_id="itunes-collection-8"
        if provider == "independent-original-album"
        else "rel",
        release_group_id="group",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=score,
        release_date="1997",
        original_release_date="1997",
        query_summary=(
            "original-album verification v18; precision-guards policy v1"
            "; canonical primary Album release context; "
            "independent structured catalog evidence; independent studio album proof v1"
        ),
    )


@pytest.mark.parametrize(
    "provider,score",
    [
        ("musicbrainz-deep-research", 0.37),
        ("musicbrainz-deep-research", 0.45),
        ("musicbrainz-deep-research", 0.49),
        ("acoustid+musicbrainz", 0.49),
        ("independent-original-album", 0.50),
    ],
)
@pytest.mark.parametrize("current_album", ["Greatest Hits", "Artist Album"])
def test_high_confidence_does_not_bypass_original_album_chronology(provider, score, current_album):
    candidate = _candidate(provider, score)
    assert not automation._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album=current_album,
        current_album_artist="Fixture Artist"
        if current_album == "Artist Album"
        else "Various Artists",
        current_date="1994",
        allow_replacing_automatic_release=True,
    )


@pytest.mark.parametrize("current_date", ["1996", "1997", "2004", None, "unknown", "0000", "9999"])
@pytest.mark.parametrize("provider", ["musicbrainz-deep-research", "acoustid+musicbrainz"])
def test_chronology_guard_preserves_regional_tolerance_and_unknown_context(provider, current_date):
    assert automation._full_auto_candidate_has_canonical_original_release(
        _candidate(provider, 0.49),
        current_album="Greatest Hits",
        current_album_artist="Various Artists",
        current_date=current_date,
    )


@pytest.mark.parametrize(
    "provider", ["musicbrainz-deep-research", "acoustid+musicbrainz", "independent-original-album"]
)
def test_saved_automatic_album_approval_rechecks_chronology_before_apply(provider):
    candidate = _candidate(provider, 0.50)
    item = SimpleNamespace(
        current_album="Greatest Hits",
        proposed_album="Artist Album",
        current_date="1994",
    )
    with pytest.raises(automation._FullAutoExpectedOutcome) as held:
        automation.AutomationService._require_full_auto_release_authority(
            SimpleNamespace(), Path("fixture.mp3"), item, candidate=candidate
        )
    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == {"reason": "original_album_postdates_source_context"}
    assert "1997" in held.value.message and "1994" in held.value.message
    assert "Review" in held.value.message


@pytest.mark.parametrize("current_date", ["1996", "2004", None, "unknown"])
def test_saved_approval_chronology_hold_is_not_a_missing_local_date_requirement(current_date):
    automation.AutomationService._require_full_auto_release_authority(
        SimpleNamespace(),
        Path("fixture.mp3"),
        SimpleNamespace(
            current_album="Greatest Hits", proposed_album="Artist Album", current_date=current_date
        ),
        candidate=_candidate("musicbrainz-deep-research", 0.49),
    )
