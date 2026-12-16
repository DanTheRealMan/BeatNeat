"""The exact measured audio range a Genre explorer mood selection stands for."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Final, Literal, cast

COLUMNS: Final = 42
ROWS: Final = 30

type MoodAxis = Literal["brightness", "intensity"]


@dataclass(frozen=True, slots=True)
class MoodBox:
    axis: MoodAxis
    bpm_min: float
    bpm_max: float
    mood_min: float
    mood_max: float

    def __post_init__(self) -> None:
        limits = (self.bpm_min, self.bpm_max, self.mood_min, self.mood_max)
        if (
            self.axis not in ("brightness", "intensity")
            or any(type(limit) not in (int, float) for limit in limits)
            or not 0 <= self.bpm_min <= self.bpm_max <= 999
            or not -1e100 <= self.mood_min <= self.mood_max <= 1e100
        ):
            raise ValueError("Choose an ordered tempo and mood range.")

    def divisions(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """Interior edges. The two outer fields collect values beyond each axis."""

        def edges(lo: float, hi: float, count: int) -> tuple[float, ...]:
            n = count - 2
            return (lo, *(lo + (hi - lo) * i / n for i in range(1, n)), hi)

        return edges(self.bpm_min, self.bpm_max, COLUMNS), edges(self.mood_min, self.mood_max, ROWS)

    def cells(self, first: tuple[int, int], last: tuple[int, int]) -> MoodBox:
        """A closed Library range for half-open cells, including overflow at either end."""
        x, y = self.divisions()
        left, right = sorted((first[0], last[0]))
        low, high = sorted((first[1], last[1]))
        return MoodBox(
            self.axis,
            x[left - 1] if left else 0,
            math.nextafter(x[right], -math.inf) if right < len(x) else 999,
            y[low - 1] if low else -1e100,
            math.nextafter(y[high], -math.inf) if high < len(y) else 1e100,
        )

    def tempo_words(self) -> str:
        if self.bpm_min == 0 and self.bpm_max == 999:
            return "All tempos"
        if self.bpm_max == 999:
            return f"{self.bpm_min:g} BPM and more"
        if self.bpm_min == 0:
            return f"Below {self.bpm_max:g} BPM"
        return f"{self.bpm_min:g} to {self.bpm_max:g} BPM"

    def mood_words(self) -> str:
        high, low = ("bright", "dark") if self.axis == "brightness" else ("intense", "calm")
        if self.mood_min >= 0:
            return high
        if self.mood_max <= 0:
            return low
        return f"{low} to {high}"

    def contains(self, bpm: float, mood: float) -> bool:
        return self.bpm_min <= bpm <= self.bpm_max and self.mood_min <= mood <= self.mood_max

    def encoded(self) -> str:
        return json.dumps(
            (
                self.axis,
                float(self.bpm_min),
                float(self.bpm_max),
                float(self.mood_min),
                float(self.mood_max),
            ),
            separators=(",", ":"),
        )

    @classmethod
    def decode(cls, value: str) -> MoodBox:
        try:
            parts = json.loads(value)
            if not isinstance(parts, list) or len(parts) != 5:
                raise ValueError
            axis, *limits = parts
            if not all(type(limit) in (int, float) for limit in limits):
                raise ValueError
            lo, hi, bottom, top = limits
            return cls(cast(MoodAxis, axis), lo, hi, bottom, top)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Choose an ordered tempo and mood range.") from error
