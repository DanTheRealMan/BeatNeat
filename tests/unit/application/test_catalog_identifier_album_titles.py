"""Barcode-like titles are ambiguous evidence, not automatic album authority."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import release_policy
from beatneat.application.album_artwork_cohort import AlbumArtworkCohortService
from beatneat.automation import service as automation


@pytest.mark.parametrize(
    "title,expected",
    [
        ("012345678905", True),
        ("0012345678905", True),
        ("00012345678905", True),
        (" \uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff10\uff15 ", True),
        (None, False),
        ("", False),
        ("1989", False),
        ("2112", False),
        ("90125", False),
        ("20200918", False),
        ("012345678906", False),
        ("012345678905 Songs", False),
        ("01234567890X", False),
        ("000012345678905", False),
    ],
)
def test_catalog_identifier_title_requires_long_gtin_shape_and_check_digit(title, expected):
    assert release_policy.title_is_catalog_identifier(title) is expected


@pytest.mark.parametrize(
    "provider", ["musicbrainz-deep-research", "acoustid+musicbrainz", "independent-original-album"]
)
@pytest.mark.parametrize("same_album", [False, True])
def test_barcode_candidate_cannot_authorize_automatic_album_or_sibling_artwork(
    provider, same_album
):
    candidate = SimpleNamespace(
        id="candidate",
        album="012345678905",
        artist="Fixture Artist",
        edition="Official",
        provider=provider,
        provider_recording_id="itunes-track-1",
        provider_release_id="itunes-collection-2",
        release_group_id="group",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.50,
        release_date="2001",
        original_release_date="2001",
        query_summary=(
            "original-album verification v18; canonical primary Album release context; "
            "independent studio album proof v1; independent structured catalog evidence"
        ),
    )
    current = candidate.album if same_album else "Known Named Album"
    assert not automation._full_auto_candidate_has_canonical_original_release(
        candidate, current_album=current, current_album_artist=candidate.artist, current_date="2001"
    )
    assert release_policy.proposal_requires_original_album_recheck(
        candidate.album, candidate.query_summary, provider=provider
    )
    with pytest.raises(automation._FullAutoExpectedOutcome) as held:
        automation.AutomationService._require_full_auto_release_authority(
            SimpleNamespace(),
            Path("fixture.mp3"),
            SimpleNamespace(current_album=current, proposed_album=candidate.album),
            candidate=candidate,
        )
    assert held.value.classification == {"reason": "catalog_identifier_album_title"}
    assert "barcode" in held.value.message

    def no_database_scan():
        pytest.fail("An ambiguous identifier must not authorize sibling discovery")

    cohort = AlbumArtworkCohortService(no_database_scan).resolve_candidate(
        Path("fixture.mp3"), candidate
    )
    assert not cohort.shareable
    assert cohort.paths == (Path("fixture.mp3").resolve(),)


def test_old_automatic_barcode_projection_is_held_even_when_candidate_title_changed():
    candidate = SimpleNamespace(album="New Named Album", edition="Official")
    with pytest.raises(automation._FullAutoExpectedOutcome) as held:
        automation.AutomationService._require_full_auto_release_authority(
            SimpleNamespace(),
            Path("fixture.mp3"),
            SimpleNamespace(current_album="012345678905", proposed_album="012345678905"),
            candidate=candidate,
        )
    assert held.value.classification == {"reason": "catalog_identifier_album_title"}
