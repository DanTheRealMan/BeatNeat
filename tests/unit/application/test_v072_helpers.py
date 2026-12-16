"""v0.7.2 comparison helpers: song titles, credits, single titles, dated mixes, reissue series."""

from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    _artist_similarity,
    _is_reissue_series_edition,
    _primary_artist,
    _recording_postdates_release,
    _single_names_song,
    _titles_name_same_song,
)
from beatneat.application.proposal_quality import (
    artist_identity_similarity,
    lenient_title_similarity,
)


def _release(title: str, group_title: str | None = None, first: str | None = "1973"):
    return SimpleNamespace(
        title=title,
        release_group_title=group_title or title,
        release_group_first_release_date=first,
        date=first,
    )


def test_reused_proposal_inherits_fresh_release_markers() -> None:
    from datetime import UTC, datetime

    from beatneat.application.deep_research_service import _with_fresh_release_markers
    from beatneat.application.release_policy import REISSUE_SERIES_EDITION_MARKER
    from beatneat.domain.identification import CandidateProposal

    def proposal(summary: str, group: str | None = "g1") -> CandidateProposal:
        return CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id="r",
            provider_release_id="x",
            title="Keep Your Hands Out of My Pocket",
            artist="Otis Spann",
            album="Portraits in Blues",
            release_group_id=group,
            release_date="1990",
            original_release_date="1990",
            edition=None,
            source_url=None,
            confidence_score=0.9,
            rank=1,
            query_summary=summary,
            retrieved_at=datetime(2026, 9, 26, tzinfo=UTC),
        )

    retained = [(1.0, 0, proposal("Deep Research used cues. Human review remains required."))]
    fresh = [(0.9, 0, proposal(f"Deep Research; {REISSUE_SERIES_EDITION_MARKER}. Human review."))]
    [(_, _, carried)] = _with_fresh_release_markers(retained, fresh)
    assert REISSUE_SERIES_EDITION_MARKER in carried.query_summary
    assert carried.query_summary.endswith("Human review remains required.")

    other_group = [(0.9, 0, proposal(f"; {REISSUE_SERIES_EDITION_MARKER}", group="g2"))]
    [(_, _, untouched)] = _with_fresh_release_markers(retained, other_group)
    assert REISSUE_SERIES_EDITION_MARKER not in untouched.query_summary


def test_word_spacing_does_not_split_a_song() -> None:
    assert _titles_name_same_song("Head Sprung", "Headsprung")
    assert not _titles_name_same_song("Head Sprung", "Heads Up")


@pytest.mark.parametrize(
    ("single", "song", "named"),
    [
        (
            "Caribbean Queen (No More Love on the Run)",
            "Caribbean Queen (No More Love on the Run)",
            True,
        ),
        ("When the Going Gets Tough, the Tough Get Going", "Caribbean Queen", False),
        ("The Christmas Blues / If I Should Love Again", "The Christmas Blues", True),
        ("The Christmas Blues / If I Should Love Again", "If I Should Love Again", True),
        ("In Search of Manny", "Queen of Bliss", False),
        ("Stranger in Paradise", "Stranger in Paradise (single version)", True),
    ],
)
def test_single_titled_for_the_song(single: str, song: str, named: bool) -> None:
    assert _single_names_song(_release(single), song) is named


@pytest.mark.parametrize(
    ("title", "first", "postdates"),
    [
        ("Life on Mars? (2003 Ken Scott mix)", "1973", True),
        ("Space Oddity (Remastered 2015)", "1969", True),
        ("Space Oddity (1969 mono version)", "1969", False),
        ("Life on Mars?", "1973", False),
        ("Life on Mars? (2003 Ken Scott mix)", None, False),
    ],
)
def test_dated_mix_cannot_sit_on_an_older_release(title: str, first, postdates: bool) -> None:
    assert _recording_postdates_release(title, _release("Life on Mars", first=first)) is postdates


def test_reissue_series_volume_inside_a_differently_titled_group() -> None:
    assert _is_reissue_series_edition(_release("Blues Masters, Volume 10", "Portraits in Blues"))
    assert not _is_reissue_series_edition(_release("Portraits in Blues"))
    assert not _is_reissue_series_edition(_release("Greatest Hits", "Greatest Hits"))
    assert not _is_reissue_series_edition(_release("Machine Head (UK)", "Machine Head"))


def test_leading_article_does_not_disown_a_featured_credit_single() -> None:
    from beatneat.application.release_policy import release_belongs_to_recording_artist

    def single(credit: str):
        return SimpleNamespace(artist_credit=credit)

    assert release_belongs_to_recording_artist(
        single("Four Aces feat. Al Alberts"), "The Four Aces"
    )
    assert release_belongs_to_recording_artist(
        single("The Four Aces con Al Alberts e coro"), "The Four Aces"
    )
    assert not release_belongs_to_recording_artist(single("Four Aces Tribute"), "The Four Aces")
    assert not release_belongs_to_recording_artist(single("Various Artists"), "The Four Aces")


def test_introducing_is_a_credit_connector() -> None:
    assert _primary_artist("Quincy Jones introducing Tamia") == "Quincy Jones"
    assert _primary_artist("Santana feat. Chad Kroeger") == "Santana"
    assert _artist_similarity("Quincy Jones introducing Tamia", "Quincy Jones") >= 0.90
    assert artist_identity_similarity("Quincy Jones introducing Tamia", "Quincy Jones") >= 0.90


@pytest.mark.parametrize(
    ("tag", "proposal", "agrees"),
    [
        ("Girls Just Wanna Have Fun", "Girls Just Want to Have Fun", True),
        ("Boys Of Summer", "The Boys of Summer", True),
        ("Orinoco Flow (Sail Away)", "Orinoco Flow", True),
        ("Rock 'n' Roll High School", "Rock and Roll High School", True),
        ("Pearly Queen (Live)", "Pearly Queen", False),
        ("Ready to Go (Remix)", "Ready to Go", False),
        ("Hard to Handle", "Handle With Care", False),
    ],
)
def test_full_auto_identity_gate_tolerates_spellings_not_versions(
    tag: str, proposal: str, agrees: bool
) -> None:
    assert (lenient_title_similarity(tag, proposal) >= 0.90) is agrees
