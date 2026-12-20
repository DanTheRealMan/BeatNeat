"""Position decisions shared by Review preview, desktop Apply and automation."""

from __future__ import annotations

from beatneat.domain.identification import MANUAL_VALUES_PROVIDER
from beatneat.domain.metadata import Positions, normalize_position, reviewer_positions


def with_cleared_positions(positions: Positions, cleared_fields: tuple[str, ...]) -> Positions:
    """Apply the approval's explicit removals after resolving any omitted release positions."""
    if not cleared_fields:
        return positions
    track, track_total, disc, disc_total = positions
    if "track" in cleared_fields:
        track = track_total = None
    if "disc" in cleared_fields:
        disc = disc_total = None
    return track, track_total, disc, disc_total


def written_positions(
    policy: str,
    *,
    album_changed: bool,
    researched: object,
    current: Positions,
    keep_unverified: bool = False,
) -> tuple[Positions, bool]:
    """Track/disc numbers to write, and whether they are the release's own (0.7.8).

    Without an album change the file keeps its numbers. With one, the proposed release's
    positions are used when research found them; otherwise they are cleared
    ("release_or_clear", the default) or kept ("release_or_keep"). "keep" never changes them.

    0.7.90 (part B): numbers a reviewer supplied with ``review.approve_values`` (a
    ``manual-values`` candidate's positions) are written with or without an album change
    (``domain.metadata.reviewer_positions``).

    Desktop Review retains unsupplied positions; its explicit clear choices are handled
    separately from this release calculation.
    """

    track, track_total = normalize_position(current[0], current[1])
    disc, disc_total = normalize_position(current[2], current[3])
    kept: Positions = (track, track_total, disc, disc_total)
    if policy == "keep":
        return kept, False
    if getattr(researched, "provider", None) == MANUAL_VALUES_PROVIDER:
        # 0.7.90 (part B): numbers a reviewer supplied (review.approve_values) are written also
        # when the album stays (a disc number on an unchanged album); a pair the reviewer left
        # out keeps the file's, or is cleared with an album change under release_or_clear.
        supplied = reviewer_positions(
            (
                getattr(researched, "track_number", None),
                getattr(researched, "track_total", None),
                getattr(researched, "disc_number", None),
                getattr(researched, "disc_total", None),
            ),
            current,
            album_changed=album_changed and not keep_unverified,
            clear_unsupplied=policy == "release_or_clear",
        )
        if supplied is not None:
            return supplied, True
    if not album_changed:
        return kept, False
    number = getattr(researched, "track_number", None)
    if isinstance(number, int) and number > 0:
        track, track_total = normalize_position(number, getattr(researched, "track_total", None))
        disc, disc_total = normalize_position(
            getattr(researched, "disc_number", None), getattr(researched, "disc_total", None)
        )
        return (track, track_total, disc, disc_total), True
    if policy == "release_or_keep" or keep_unverified:
        return kept, False
    return (None, None, None, None), True
