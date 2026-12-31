"""The artist and the song are separate questions, even without a fingerprint."""

from dataclasses import replace

import pytest
from tests.unit.application.test_v0777_release_rules import (
    _inventory,
    _opened,
    _proposal,
    _recording,
)

from beatneat.application.deep_research_service import _with_other_act_recordings
from beatneat.application.release_policy import OTHER_ACT_RECORDING_MARKER, AlbumChoicePolicy
from beatneat.application.review_warnings import why_warnings
from beatneat.providers.musicbrainz import MusicBrainzArtistIdentity


@pytest.mark.parametrize(
    ("current", "artist", "title", "expected"),
    [
        ("Pine Harbour", "Pine Harbour", "Ripples", ""),
        ("Pine Harbour", "PINE HARBOUR", "Ripples", ""),
        ("Pine Harbour", "The Pine Harbour", "Ripples", ""),
        ("Pine Harbour", "Pine Hárbour", "Ripples", ""),
        ("Pine Harbour feat. Ash", "Pine Harbour", "Ripples", ""),
        ("Pine Harbour", "Pine Harbour ft. Ash", "Ripples", ""),
        ("Pine Harbour featuring Ash", "Pine Harbour feat. Elm", "Ripples", ""),
        ("Pine Harbour & Ash", "Pine Harbour", "Ripples", ""),
        ("Pine Harbour", "Pine Harbour", "Ripples (feat. Ash)", ""),
        ("Pine Harbour", "Pine Harbour", "Ripples feat. Ash", ""),
        ("Pine Harbour", "Pine Harbour", "Ripples!", ""),
        ("Pine Harbour", "Pine Harbour", "Ripples (Radio Edit)", ""),
        ("Pine Harbour", "Pine Harbour", "Moonlit Way", "song"),
        ("Pine Harbour", "Pine Harbour feat. Ash", "Silver Rain", "song"),
        ("Pine Harbour", "Moonlit Way", "Ripples", "act"),
        ("Pine Harbour", "Moonlit Way", "Silver Rain", "act"),
        ("Pine Harbour", "Moonlit Way feat. Pine Harbour", "Ripples", "act"),
        ("Pine Harbour feat. Ash", "Ash", "Ripples", "act"),
        ("Pine Harbour", "Pine Harbour Jr.", "Ripples", "act"),
        ("Pine Harbour", "Pine Harbour Tribute", "Ripples", "act"),
        ("Various Artists", "Moonlit Way", "Ripples", ""),
        ("Various Artists", "Moonlit Way", "Silver Rain", "song"),
        ("Pine Harbour", "Moonlit Way feat. Ash", "Ripples", "act"),
        ("Pine Harbour", "Pine Harbour", "Ripples of Time", "song"),
    ],
)
def test_artist_and_title_checks(current: str, artist: str, title: str, expected: str) -> None:
    record = _inventory(current, "Ripples", name="01.mp3")
    proposal = _proposal("Other Shores", "2012", title=title, artist=artist)
    [(_, _, result)] = _with_other_act_recordings(
        record, [(1.0, 0, proposal)], frozenset(), AlbumChoicePolicy()
    )
    warnings = why_warnings(
        result.provider, title, artist, result.album, result.query_summary, str(record.path)
    )
    assert (OTHER_ACT_RECORDING_MARKER in result.query_summary) == (expected == "act")
    assert bool(warnings) == bool(expected)
    assert (result.confidence_score < proposal.confidence_score) == bool(expected)
    if expected == "song":
        assert "title" in warnings[0].lower()


@pytest.mark.parametrize(
    ("tag", "known", "held"),
    [
        ("Лунный Мост", {}, False),
        ("Lunny Most", {}, False),
        ("Moon Bridge feat. Ash", {"Moon Bridge": "lead"}, False),
        ("Moon Bridge", {"Moon Bridge": "guest"}, True),
        ("Silver Arches", {"Silver Arches": "other"}, True),
        ("Silver Arch", {"Silver Arch": "other"}, True),
        ("Moon Bridge", {}, True),
        ("Ash", {"Ash": "guest"}, True),
        ("Ash", {}, True),
    ],
)
def test_only_the_recordings_lead_identity_connects_names(
    tag: str, known: dict[str, str], held: bool
) -> None:
    recording = replace(
        _recording(1, "Ripples", "Silver Arch feat. Ash"),
        artist_identities=(
            MusicBrainzArtistIdentity(
                "lead", "Silver Arch", "Лунный Мост", aliases=("Lunny Most",)
            ),
            MusicBrainzArtistIdentity("guest", "Ash"),
        ),
    )
    proposal = _proposal(
        "Other Shores",
        "2012",
        title="Ripples",
        artist=recording.artist_credit,
        recording=recording.recording_id,
    )
    [(_, _, result)] = _with_other_act_recordings(
        _inventory(tag, "Ripples", name="01.mp3"),
        [(1.0, 0, proposal)],
        frozenset(),
        AlbumChoicePolicy(),
        recordings=[_opened(recording)],
        artist_id=known.get,
    )
    assert (OTHER_ACT_RECORDING_MARKER in result.query_summary) == held
