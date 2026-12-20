"""A listener's rating and plays on any media server, and what a carry gives (0.8.63).

Plex was the first server whose history BeatNeat carried (``domain/plex_user_data``). The
same choices now cover every server that keeps a listener's history beside the file:

* **rating**: ``prefer_kept`` keeps the kept (new) entry's rating when it has one, else takes the
  best carried rating; ``prefer_highest`` takes the higher of the two; ``prefer_removed`` the
  carried one. Ratings are compared on a 0 to 10 scale (Plex and Kodi use it directly).
* **plays**: ``add`` adds the carried plays to the kept entry's, ``highest`` raises the kept count
  to the largest carried count, ``off`` carries none.
* **last played**: the later of the two times.

On the rating scale, one JRiver star equals two points. A value with a half
star (an odd number of points) rounds to the nearest star, with a half rounding up, so 7 points
are 4 stars and 1 point is 1 star. No rating is ``None`` everywhere (JRiver's 0 and empty).

Pure values; no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final

RATING_POLICIES: Final[tuple[str, ...]] = ("prefer_kept", "prefer_highest", "prefer_removed")
PLAY_COUNT_POLICIES: Final[tuple[str, ...]] = ("add", "highest", "off")
MAX_PLAYS: Final = 100_000_000
MAX_STARS: Final = 5


def points_to_stars(points: float | None) -> int | None:
    """A 0-10 rating as whole stars (0-5); ``None`` for no rating (see the module)."""

    if points is None or points != points or points <= 0:
        return None
    stars = (Decimal(str(min(10.0, float(points)))) / 2).quantize(
        Decimal(1), rounding=ROUND_HALF_UP
    )
    return max(1, min(MAX_STARS, int(stars)))


def stars_to_points(stars: object) -> float | None:
    """A 0-5 star rating as points (one star is two points); ``None`` for none."""

    if stars is None or isinstance(stars, bool):
        return None
    try:
        value = float(str(stars).strip())
    except ValueError:
        return None
    if value != value or value <= 0:
        return None
    return float(min(MAX_STARS, round(value)) * 2)


def bounded_plays(value: object) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        number = int(float(str(value).strip()))
    except ValueError:
        return 0
    return max(0, min(number, MAX_PLAYS))


def choose_rating(kept: float | None, carried: float | None, policy: str) -> float | None:
    """The kept entry's rating after a carry under ``policy`` (see the module)."""

    if policy not in RATING_POLICIES:
        raise ValueError("The rating policy is prefer_kept, prefer_highest or prefer_removed.")
    if policy == "prefer_kept":
        return kept if kept is not None else carried
    if policy == "prefer_highest":
        best = max([value for value in (kept, carried) if value is not None] or [0])
        return best or None
    return carried if carried is not None else kept


def plays_to_add(kept: int, carried: Sequence[int], policy: str) -> int:
    """How many plays the kept entry gains from the carried counts under ``policy``."""

    if policy not in PLAY_COUNT_POLICIES:
        raise ValueError("The play count policy is add, highest or off.")
    counts = [count for count in carried if count > 0]
    if policy == "add":
        return sum(counts)
    if policy == "highest":
        return max(0, max(counts or [0]) - kept)
    return 0


@dataclass(frozen=True, slots=True)
class ListenerHistory:
    """One entry's history: rating (0-10), plays and last played (epoch seconds)."""

    rating: float | None = None
    plays: int = 0
    last_played: int | None = None

    @property
    def empty(self) -> bool:
        return self.rating is None and self.plays <= 0 and self.last_played is None

    def document(self) -> dict[str, Any]:
        return {"rating": self.rating, "plays": self.plays, "last_played": self.last_played}

    @classmethod
    def from_document(cls, value: object) -> ListenerHistory:
        if not isinstance(value, dict):
            raise ValueError("The history document is invalid.")
        rating = value.get("rating")
        last = value.get("last_played")
        return cls(
            rating=None if rating is None else min(10.0, max(0.0, float(rating))) or None,
            plays=bounded_plays(value.get("plays")),
            last_played=last if type(last) is int and last > 0 else None,
        )


@dataclass(frozen=True, slots=True)
class HistoryCarry:
    """What the kept entry holds before and after a carry."""

    before: ListenerHistory
    after: ListenerHistory

    @property
    def empty(self) -> bool:
        return self.before == self.after

    def document(self) -> dict[str, Any]:
        return {"before": self.before.document(), "after": self.after.document()}


def plan_history_carry(
    kept: ListenerHistory | None,
    carried: Sequence[ListenerHistory],
    *,
    rating_policy: str = "prefer_kept",
    play_count_policy: str = "add",
) -> HistoryCarry:
    """What ``kept`` holds after receiving ``carried`` (see the module)."""

    before = kept or ListenerHistory()
    ratings = [item.rating for item in carried if item.rating is not None]
    rating = choose_rating(before.rating, max(ratings) if ratings else None, rating_policy)
    plays = before.plays + plays_to_add(
        before.plays, [item.plays for item in carried], play_count_policy
    )
    times = [
        value
        for value in (before.last_played, *(item.last_played for item in carried))
        if value is not None
    ]
    if play_count_policy == "off":
        times = [before.last_played] if before.last_played is not None else []
    after = ListenerHistory(
        rating=rating,
        plays=min(plays, MAX_PLAYS),
        last_played=max(times) if times else None,
    )
    return HistoryCarry(before, after)


__all__ = [
    "MAX_STARS",
    "PLAY_COUNT_POLICIES",
    "RATING_POLICIES",
    "HistoryCarry",
    "ListenerHistory",
    "bounded_plays",
    "choose_rating",
    "plan_history_carry",
    "plays_to_add",
    "points_to_stars",
    "stars_to_points",
]
