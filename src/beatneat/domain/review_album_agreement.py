"""Exact thresholds for agreeing on an album within a Review selection."""

from typing import Literal, assert_never

type AlbumAgreement = Literal["more_than_half", "two_thirds", "three_quarters", "all_tracks"]

ALBUM_AGREEMENT_CHOICES: tuple[tuple[str, AlbumAgreement], ...] = (
    ("More than half", "more_than_half"),
    ("Two thirds", "two_thirds"),
    ("Three quarters", "three_quarters"),
    ("All tracks", "all_tracks"),
)

ALBUM_AGREEMENT_MINIMUM_WORDS: dict[AlbumAgreement, str] = {
    "more_than_half": "more than half of these tracks",
    "two_thirds": "two thirds of these tracks",
    "three_quarters": "three quarters of these tracks",
    "all_tracks": "all of these tracks",
}


def required_album_matches(rule: AlbumAgreement, tracks: int) -> int:
    """The smallest whole count that meets the selected agreement rule."""
    match rule:
        case "more_than_half":
            return tracks // 2 + 1
        case "two_thirds":
            return (2 * tracks + 2) // 3
        case "three_quarters":
            return (3 * tracks + 3) // 4
        case "all_tracks":
            return tracks
        case _:
            assert_never(rule)
