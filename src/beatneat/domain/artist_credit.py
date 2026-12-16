"""Closed policy for proposed recording artist credits."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

FeaturedArtistPolicy = Literal["primary_only", "include_featured"]
FeaturedArtistJoinStyle = Literal["feat.", "featuring", "ft."]

# U+2024 ONE DOT LEADER is a look-alike "." some taggers write ("Feat<U+2024> Saul Williams").
_FEATURE_SEPARATOR = re.compile(
    r"\s+(?:feat(?:uring)?[.\u2024]?|ft[.\u2024]?)\s+",
    flags=re.IGNORECASE,
)
# "Toby Keith with Willie Nelson": a guest joined without a featured-artist phrase.
_GUEST_SEPARATOR = re.compile(r"\s+with\s+", flags=re.IGNORECASE)


# 0.8.65: remembered by value (the Review queue asks for the same credits on every row).
@lru_cache(maxsize=32_768)
def primary_artist_credit(artist_credit: str) -> str:
    """The primary act of a credit without its featured or "with" guest (0.7.20).

    "Sean Paul Feat<U+2024> Sasha", "Shaggy Feat Rikrok" and "Toby Keith with Willie Nelson"
    give "Sean Paul", "Shaggy" and "Toby Keith". A joint credit ("Dr. Hook & The Medicine
    Show", "Hall & Oates") names one act and is returned unchanged.
    """

    clean = " ".join(artist_credit.split())
    primary = _FEATURE_SEPARATOR.split(clean, maxsplit=1)[0]
    primary = _GUEST_SEPARATOR.split(primary, maxsplit=1)[0].strip()
    return primary or clean


@lru_cache(maxsize=8192)
def artist_credit_for_policy(
    artist_credit: str,
    policy: FeaturedArtistPolicy,
    join_style: FeaturedArtistJoinStyle = "feat.",
) -> str:
    """Return one bounded artist credit while retaining the provider value as evidence."""

    clean = " ".join(artist_credit.split())
    if policy not in {"primary_only", "include_featured"}:
        raise ValueError("Unknown featured-artist policy.")
    if join_style not in {"feat.", "featuring", "ft."}:
        raise ValueError("Unknown featured-artist join style.")
    parts = _FEATURE_SEPARATOR.split(clean, maxsplit=1)
    primary = parts[0].strip()
    if len(parts) == 1 or not parts[1].strip():
        return primary
    if policy == "primary_only":
        return primary
    return f"{primary} {join_style} {parts[1].strip()}"
