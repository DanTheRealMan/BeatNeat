"""Proposals dated after the file's own release rank below plausible originals (review evidence)."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    _POSTDATES_SOURCE_RANK_PENALTY,
    _postdates_source_rank_penalty,
    _ranked_proposal,
    _recording_edition_is_undated,
)
from beatneat.application.release_policy import POSTDATES_SOURCE_MARKER
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRecording

_NOW = datetime(2026, 9, 24, tzinfo=UTC)


def _inventory(date: str | None = None, year: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(date=date, year=year)


def _proposal(original: str | None, release: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(original_release_date=original, release_date=release)


@pytest.mark.parametrize(
    ("source", "proposal", "penalized"),
    [
        ("1995-12", "2026-09-10", True),  # Stabbing Westward on CMJ Dec 1995 -> Wither ReWired
        ("1995-12", "1996-01", False),  # the real album followed the promo compilation
        ("1999", "2011", True),  # Scorpions on a 1999 compilation -> Comeblack re-recording
        ("1999", "1998-10-22", False),  # Cher Believe on a 1999 compilation
        ("2006-10-10", "2007-10-23", False),  # within the one-year tolerance
        (None, "2020", False),  # no source date: nothing to compare
    ],
)
def test_postdating_proposals_are_ranked_down(source, proposal, penalized) -> None:
    penalty = _postdates_source_rank_penalty(_inventory(source), _proposal(proposal))
    assert penalty == (_POSTDATES_SOURCE_RANK_PENALTY if penalized else 0.0)


def test_source_year_falls_back_to_the_year_tag_and_release_date() -> None:
    assert _postdates_source_rank_penalty(_inventory(year=1997), _proposal(None, "2020")) > 0
    assert _postdates_source_rank_penalty(_inventory(year=0), _proposal("2020")) == 0.0


def _release(release_id: str, group: str, date: str | None) -> SimpleNamespace:
    return SimpleNamespace(release_id=release_id, release_group_id=group, date=date)


def test_undated_edition_requires_no_dated_edition_of_the_same_group() -> None:
    undated = _release("r1", "g1", None)
    lone = MusicBrainzRecording(
        "rec", "All Because of You", "Geordie", 165000, (undated,), _NOW, False
    )
    assert _recording_edition_is_undated(lone, undated)
    dated_sibling = _release("r2", "g1", "1976")
    both = MusicBrainzRecording(
        "rec", "All Because of You", "Geordie", 165000, (undated, dated_sibling), _NOW, False
    )
    assert not _recording_edition_is_undated(both, undated)
    assert not _recording_edition_is_undated(lone, dated_sibling)
    assert not _recording_edition_is_undated(lone, None)


def _candidate(recording_confidence: float | None) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="rec",
        provider_release_id="rel",
        title="What Do I Have to Do?",
        artist="Stabbing Westward",
        album="Wither ReWired",
        release_group_id="group",
        release_date="2026-09-10",
        original_release_date="2026-09-10",
        edition=None,
        source_url=None,
        confidence_score=0.802,
        rank=9,
        query_summary="Deep Research used current tags",
        retrieved_at=_NOW,
        recording_confidence_score=recording_confidence,
        release_confidence_score=0.49,
    )


@pytest.mark.parametrize("recording_confidence", [0.95, None])
def test_postdating_proposal_loses_overall_not_identity_confidence(recording_confidence) -> None:
    # The Review queue orders by overall confidence; the Full Auto identity gates read
    # recording confidence, which must not move.
    ranked = _ranked_proposal(_candidate(recording_confidence), 1, _POSTDATES_SOURCE_RANK_PENALTY)
    assert ranked.rank == 1
    assert ranked.confidence_score == pytest.approx(0.802 - _POSTDATES_SOURCE_RANK_PENALTY)
    assert ranked.recording_confidence_score == (recording_confidence or 0.802)
    assert POSTDATES_SOURCE_MARKER in ranked.query_summary


def test_unpenalized_proposal_keeps_its_scores() -> None:
    ranked = _ranked_proposal(_candidate(None), 2, 0.0)
    assert (ranked.rank, ranked.confidence_score, ranked.recording_confidence_score) == (
        2,
        0.802,
        None,
    )
    assert POSTDATES_SOURCE_MARKER not in ranked.query_summary


def test_deep_research_verifies_matching_tags_with_a_finer_file_date() -> None:
    from dataclasses import replace

    from beatneat.application.deep_research_service import _proposal_matches_current_metadata

    proposal = replace(
        _candidate(None),
        title="Wind on Glass",
        artist="The Asters",
        album="Small Hours",
        release_date="1987",
        original_release_date="1987",
    )
    inventory = SimpleNamespace(
        title=proposal.title,
        artist=proposal.artist,
        album=proposal.album,
        date="1987-11-01",
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
    )
    assert _proposal_matches_current_metadata(proposal, inventory)
