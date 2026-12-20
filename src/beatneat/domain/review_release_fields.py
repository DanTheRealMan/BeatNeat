"""Immutable album-artist, track and disc choices on an approved proposal."""

from __future__ import annotations

from typing import TypedDict

from beatneat.domain.metadata import Positions

RELEASE_KEEP_FIELDS = frozenset({"album_artist", "track", "disc"})


class KeptReleaseValues(TypedDict, total=False):
    album_artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None


def release_fields_kept(values: KeptReleaseValues) -> frozenset[str]:
    return frozenset(
        field for field in RELEASE_KEEP_FIELDS if field in values or f"{field}_number" in values
    )


def keep_approved_positions(positions: Positions, values: KeptReleaseValues) -> Positions:
    return (
        values.get("track_number", positions[0]),
        values.get("track_total", positions[1]),
        values.get("disc_number", positions[2]),
        values.get("disc_total", positions[3]),
    )
