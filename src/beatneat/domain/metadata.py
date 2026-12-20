"""Normalization rules for fallible metadata read from existing media."""

from __future__ import annotations

from typing import TypeGuard


def normalize_position(number: int | None, total: int | None) -> tuple[int | None, int | None]:
    """Return a safe ID3 track/disc position without inventing missing values.

    Existing libraries commonly use zero or other out-of-range values to mean
    "unknown".  Those legacy sentinels are input evidence, not valid values for
    a strict write manifest.  A valid number is retained when only its total is
    impossible.
    """

    if not _valid_position_component(number):
        return None, None
    if not _valid_position_component(total) or total < number:
        return number, None
    return number, total


type Positions = tuple[int | None, int | None, int | None, int | None]


def reviewer_positions(
    supplied: Positions, current: Positions, *, album_changed: bool, clear_unsupplied: bool
) -> Positions | None:
    """The track and disc numbers a reviewer's values write (0.7.90 part B), or ``None``.

    ``supplied`` are the numbers a reviewer gave with ``review.approve_values`` (track, track
    total, disc, disc total; ``None`` where none was given). Each pair the reviewer supplied
    (its number set) is written as given; a pair the reviewer left out keeps the file's own
    (``current``), unless the album changes and ``clear_unsupplied`` (the setting
    ``album_change_track_numbers`` ``release_or_clear``) clears it. ``None`` when the reviewer
    supplied no number. Before 0.7.90 numbers were refused unless the album changed too
    ("Track and disc numbers are written with an album change"), so a disc number on an
    unchanged album (MJ & BJ's two-disc set) could not be approved.
    """

    track, track_total = normalize_position(supplied[0], supplied[1])
    disc, disc_total = normalize_position(supplied[2], supplied[3])
    if track is None and disc is None:
        return None
    clear = album_changed and clear_unsupplied
    kept_track = (None, None) if clear else normalize_position(current[0], current[1])
    kept_disc = (None, None) if clear else normalize_position(current[2], current[3])
    track_pair = (track, track_total) if track is not None else kept_track
    disc_pair = (disc, disc_total) if disc is not None else kept_disc
    return (*track_pair, *disc_pair)


def _valid_position_component(value: int | None) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 9999
