"""Approvals that wrote other values than their candidate: the classification (0.8.x, part C).

Example: Herman's Hermits "There's a Kind of Hush" carried the Various Artists
compilation "Heartbreakers, Vol. 2" (1997) although its approval named the candidate of the
original album "There's a Kind of Hush All Over the World" (1967).
"""

from __future__ import annotations

import pytest

from beatneat.application.approval_divergence import (
    CLASSES,
    REASONS,
    Policy,
    Values,
    album_role,
    classify,
    compare,
    folded,
)
from beatneat.domain.identification import KEPT_RELEASE_PROVIDER, MANUAL_VALUES_PROVIDER
from beatneat.domain.why import forbidden_display_tokens

_RESEARCH = "musicbrainz-deep-research"
Q = chr(0x2019)  # the typographic apostrophe research spells names with


def _classify(written: Values, candidate: Values, **kwargs: object):
    return classify(
        origin=str(kwargs.pop("origin", "full_auto")),
        decision_provider=str(kwargs.pop("decision_provider", _RESEARCH)),
        candidate_provider=str(kwargs.pop("candidate_provider", _RESEARCH)),
        written=written,
        candidate=candidate,
        **kwargs,  # type: ignore[arg-type]
    )


def test_the_hermans_hermits_approval_is_genuine() -> None:
    written = Values(
        title=f"There{Q}s a Kind of Hush",
        artist=f"Herman{Q}s Hermits",
        album="Heartbreakers, Vol. 2",
        album_artist="Various Artists",
        date="1997",
    )
    candidate = Values(
        title=f"There{Q}s a Kind of Hush",
        artist=f"Herman{Q}s Hermits",
        album=f"There{Q}s a Kind of Hush All Over the World",
        album_artist=None,
        date="1967",
    )
    result = _classify(written, candidate)
    assert result is not None
    assert result.divergence_class == "genuine"
    assert result.reason == "written_compilation"
    assert result.written_role == "compilation"
    assert result.candidate_role == "artist_album"
    assert result.fields == {
        "album": "different",
        "album_artist": "different",
        "date": "different",
    }
    assert result.reason_text == (
        "An earlier automatic approval wrote the file's old compilation album instead of this "
        "proposal."
    )
    # A kept-release decision (0.8.x) is classified the same way.
    kept = _classify(written, candidate, decision_provider=KEPT_RELEASE_PROVIDER)
    assert kept is not None and kept.divergence_class == "genuine"


def test_look_alike_punctuation_capitals_and_quotes_are_punctuation_only() -> None:
    colon = chr(0x2236)
    slash = chr(0x2044)
    assert folded(f"Chicago{colon} Music From the Miramax Motion Picture") == folded(
        "Chicago: Music From The Miramax Motion Picture"
    )
    result = _classify(
        Values(album=f"Piano Concerto No. 2 {slash} Rhapsody", album_artist="X", date="1990"),
        Values(album="Piano Concerto No. 2 / Rhapsody", album_artist="X", date="1990-05-01"),
    )
    assert result is not None
    assert result.divergence_class == "punctuation_only"
    assert result.fields == {"album": "punctuation"}
    assert compare(Values(title="Simon & Garfunkel"), Values(title="Simon and Garfunkel")) == {
        "title": "punctuation"
    }


def test_identical_values_and_a_more_precise_date_are_no_divergence() -> None:
    same = Values(title="Song", artist="Act", album="Album", album_artist="Act", date="1980")
    assert _classify(same, same) is None
    assert _classify(same, Values(**{**same.document(), "date": "1980-04-02"})) is None


@pytest.mark.parametrize("provider", [_RESEARCH, MANUAL_VALUES_PROVIDER])
def test_manual_approvals_are_the_owner_values_class(provider: str) -> None:
    result = _classify(
        Values(album="Live! In The Air Age", album_artist="Be Bop Deluxe", date="1977"),
        Values(album="Sunburst Finish", album_artist="Be Bop Deluxe", date="1976"),
        origin="manual",
        decision_provider=provider,
        candidate_provider=provider,
    )
    assert result is not None and result.divergence_class == "owner_values"


def test_a_compilation_proposal_leaves_the_written_album_legitimate() -> None:
    result = _classify(
        Values(album="Rumours", album_artist="Fleetwood Mac", date="1977"),
        Values(album="Greatest Hits", album_artist="Fleetwood Mac", date="1988"),
    )
    assert result is not None
    assert (result.divergence_class, result.reason) == ("legitimate", "candidate_compilation")


def test_an_earlier_artist_album_is_genuine_and_a_later_one_legitimate() -> None:
    later = _classify(
        Values(album="Changesbowie", album_artist="David Bowie", date="1990"),
        Values(album="Hunky Dory", album_artist="David Bowie", date="1971"),
    )
    assert later is not None and (later.divergence_class, later.reason) == (
        "genuine",
        "later_artist_album",
    )
    earlier = _classify(
        Values(album="Hunky Dory", album_artist="David Bowie", date="1971"),
        Values(album="Changesbowie", album_artist="David Bowie", date="1990"),
    )
    assert earlier is not None and earlier.divergence_class == "legitimate"


def test_a_soundtrack_original_follows_the_settings() -> None:
    written = Values(
        album="Footloose: Original Soundtrack", album_artist="Various Artists", date="1984"
    )
    later_album = Values(album="Some Artist Album", album_artist="Kenny Loggins", date="1988")
    unclear = _classify(written, later_album)
    assert unclear is not None and unclear.divergence_class == "unclear"
    kept = _classify(
        written, later_album, policy=Policy(va_original_later_album="keep_va_original")
    )
    assert kept is not None and (kept.divergence_class, kept.reason) == (
        "legitimate",
        "va_original_kept",
    )
    same_year = _classify(written, Values(**{**later_album.document(), "date": "1984"}))
    assert same_year is not None and same_year.divergence_class == "legitimate"
    earlier = _classify(written, Values(**{**later_album.document(), "date": "1982"}))
    assert earlier is not None and (earlier.divergence_class, earlier.reason) == (
        "genuine",
        "soundtrack_after_album",
    )


def test_a_single_and_its_album_follow_the_single_rules() -> None:
    single = Values(album="No Roots", album_artist="Alice Merton", title="No Roots", date="2017")
    album = Values(album="Mint", album_artist="Alice Merton", date="2019")
    assert album_role(single.album, single.album_artist, title=single.title) == "single"
    default = _classify(single, album)
    assert default is not None and default.divergence_class == "genuine"
    kept = _classify(single, album, policy=Policy(single_later_album="original_single"))
    assert kept is not None and kept.divergence_class == "legitimate"
    much_later = _classify(single, Values(**{**album.document(), "date": "2030"}))
    assert much_later is not None and much_later.reason == "single_much_earlier"


def test_a_reissue_date_on_the_candidates_own_album_is_genuine() -> None:
    result = _classify(
        Values(album="Captain Fantastic", album_artist="Elton John", date="1996-05-14"),
        Values(album="Captain Fantastic", album_artist="Elton John", date="1975"),
    )
    assert result is not None
    assert (result.divergence_class, result.reason) == ("genuine", "reissue_date_kept")


def test_only_a_doubtful_title_kept_is_legitimate() -> None:
    result = _classify(
        Values(title="Electric Ladyland (Live)", album="Electric Ladyland", date="1968"),
        Values(title="Electric Ladyland", album="Electric Ladyland", date="1968"),
    )
    assert result is not None
    assert (result.divergence_class, result.reason) == ("legitimate", "identity_in_doubt")


def test_two_compilations_and_unknown_dates_are_unclear() -> None:
    both = _classify(
        Values(album="Pure Funk", album_artist="Various Artists", date="1998"),
        Values(album="Greatest Hits", album_artist="Various Artists", date="1990"),
    )
    assert both is not None and both.divergence_class == "unclear"
    undated = _classify(
        Values(album="Album One", album_artist="Act"),
        Values(album="Album Two", album_artist="Act", date="1980"),
    )
    assert undated is not None and undated.divergence_class == "unclear"


def test_every_class_and_reason_reads_as_plain_language() -> None:
    assert CLASSES == ("genuine", "legitimate", "punctuation_only", "unclear", "owner_values")
    for text in REASONS.values():
        assert text.endswith(".")
        assert forbidden_display_tokens(text) == [], text
