"""0.8.14: how an album's pictures are compared (``domain/cover_facts.summarize_pictures``).

Mixed covers groups the album's covered tracks by picture identity: the same SHA-256, or
difference hashes within 8 bits (re-encodes and resized copies of one picture are one picture).
The short side is the majority picture's: the group most tracks carry (ties: the larger picture),
and within it the rendition most of its tracks carry (ties: the larger rendition)."""

from __future__ import annotations

from beatneat.application import plex_poster_state
from beatneat.domain.cover_facts import (
    MATCH_DISTANCE,
    CoverFacts,
    PictureFact,
    hash_distance,
    picture_fact,
    summarize_pictures,
)

A = "0f0f0f0f0f0f0f0f"
A_NEAR = "0f0f0f0f0f0f0f00"  # 4 bits from A: a re-encode
B = "f0f0f0f0f0f0f0f0"  # 64 bits from A: another picture


def _picture(
    sha: str, fingerprint: str | None, side: int, *, height: int | None = None
) -> PictureFact:
    return (sha * 64)[:64], fingerprint, side, height or side, side * 100


def test_the_match_distance_is_the_plex_posters_one() -> None:
    assert MATCH_DISTANCE == plex_poster_state.MATCH_DISTANCE
    assert hash_distance(A, A_NEAR) == 4 <= MATCH_DISTANCE < hash_distance(A, B)


def test_no_covered_track_has_no_short_side_and_is_not_mixed() -> None:
    summary = summarize_pictures([])
    assert summary.covered == 0 and summary.short_side is None and not summary.mixed


def test_one_picture_on_every_track() -> None:
    summary = summarize_pictures([_picture("a", A, 600)] * 5)
    assert summary.groups == (5,) and summary.short_side == 600 and not summary.mixed


def test_re_encodes_of_one_picture_count_as_one() -> None:
    summary = summarize_pictures(
        [_picture("a", A, 600), _picture("a", A, 600), _picture("b", A_NEAR, 600)]
    )
    assert summary.groups == (3,) and not summary.mixed


def test_two_pictures_are_mixed_and_the_majority_sets_the_short_side() -> None:
    summary = summarize_pictures(
        [_picture("a", A, 1200), _picture("a", A, 1200), _picture("c", B, 250)]
    )
    assert summary.mixed and summary.groups == (2, 1) and summary.short_side == 1200
    summary = summarize_pictures(
        [_picture("a", A, 1200), _picture("c", B, 250), _picture("c", B, 250)]
    )
    assert summary.mixed and summary.short_side == 250


def test_a_tie_between_pictures_goes_to_the_larger() -> None:
    summary = summarize_pictures([_picture("c", B, 250), _picture("a", A, 1000)])
    assert summary.mixed and summary.groups == (1, 1) and summary.short_side == 1000


def test_within_a_picture_the_rendition_most_tracks_carry_counts() -> None:
    # Ten tracks carry the 300 px copy, one a 1200 px copy of the same picture: the files hold
    # the small copy.
    pictures = [_picture("s", A, 300)] * 10 + [_picture("l", A_NEAR, 1200)]
    summary = summarize_pictures(pictures)
    assert not summary.mixed and summary.short_side == 300
    # A tie between two renditions goes to the larger one.
    summary = summarize_pictures([_picture("s", A, 300), _picture("l", A_NEAR, 1200)])
    assert summary.short_side == 1200


def test_the_short_side_of_a_portrait_poster_is_its_width() -> None:
    summary = summarize_pictures([_picture("p", A, 280, height=420)])
    assert summary.short_side == 280 and summary.width == 280 and summary.height == 420


def test_a_picture_without_a_hash_matches_only_its_own_bytes() -> None:
    assert not summarize_pictures([_picture("a", None, 500), _picture("a", None, 500)]).mixed
    assert summarize_pictures([_picture("a", None, 500), _picture("b", A, 500)]).mixed


def test_only_covered_tracks_take_part() -> None:
    assert picture_fact(CoverFacts("no_picture")) is None
    assert picture_fact(CoverFacts("picture_unreadable", byte_count=5, sha256="a" * 64)) is None
    facts = CoverFacts("picture", 10, 20, 30, "image/png", "b" * 64, A)
    assert picture_fact(facts) == ("b" * 64, A, 10, 20, 30)
    assert facts.short_side == 10 and facts.document()["bytes"] == 30
