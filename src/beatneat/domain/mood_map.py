"""The exact measured audio range a Genre explorer mood selection stands for."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Final, Literal, cast

COLUMNS: Final = 52
ROWS: Final = 30

type MoodAxis = Literal["brightness", "intensity"]
# What runs across the map: the tempo, or the energy, which is the calm to intense reading.
type MoodAcross = Literal["tempo", "energy"]

# The tempos across the map, two beats per minute a column: the usual tempos a measurement is
# counted at (``domain/usual_tempo``, 75 to 165) and five beats more at each end. The outer
# columns collect the tempos beyond, which only a BPM tag names.
TEMPO_FROM: Final = 70.0
TEMPO_TO: Final = 170.0

# The calibrated middle of each raw axis (``audio/mood_profile``): dark and calm lie below it,
# bright and intense above. The model's raw 0 is not the middle.
MIDPOINTS: Final[dict[MoodAxis, float]] = {
    "brightness": -0.19795393943786621,
    "intensity": 0.051439642906188965,
}
# How far the map runs below and above the middle. Nearly every measured song lies inside, so
# the rows spread over the readings songs have; the outer rows collect the rest. The span is the
# same for every filter, and the middle is an edge between two rows (8 and 6 of 28 rows below).
_REACH: Final[dict[MoodAxis, tuple[float, float]]] = {
    "brightness": (0.24, 0.88),
    "intensity": (0.10, 0.25),
}
# The same span of energy across the map, a little wider: its middle is an edge between two of
# the 50 columns (14 below it, 36 above).
_ENERGY_REACH: Final = (0.098, 0.252)
_EDGE_SLACK: Final = 1e-9
ENERGY_TWICE: Final = (
    "Energy is the calm to intense reading, so with energy across only brightness goes up."
)


def _side(low: float, high: float, axis: MoodAxis) -> str:
    """The plain words for the readings from ``low`` to ``high`` on ``axis``."""

    above, below = ("bright", "dark") if axis == "brightness" else ("intense", "calm")
    middle = MIDPOINTS[axis]
    if low >= middle - _EDGE_SLACK:
        return above
    if high <= middle + _EDGE_SLACK:
        return below
    return f"{below} to {above}"


@dataclass(frozen=True, slots=True)
class MoodBox:
    """A range of one mood axis (up the map) and of tempo or, with ``energy_min`` and
    ``energy_max``, of energy (across it). An energy range says nothing of tempo: its songs
    need none."""

    axis: MoodAxis
    bpm_min: float
    bpm_max: float
    mood_min: float
    mood_max: float
    energy_min: float | None = None
    energy_max: float | None = None

    def __post_init__(self) -> None:
        limits = (self.bpm_min, self.bpm_max, self.mood_min, self.mood_max)
        if (
            self.axis not in ("brightness", "intensity")
            or any(type(limit) not in (int, float) for limit in limits)
            or not 0 <= self.bpm_min <= self.bpm_max <= 999
            or not -1e100 <= self.mood_min <= self.mood_max <= 1e100
        ):
            raise ValueError("Choose an ordered tempo and mood range.")
        if self.energy_min is None and self.energy_max is None:
            return
        if self.axis != "brightness":
            raise ValueError(ENERGY_TWICE)
        if (
            type(self.energy_min) not in (int, float)
            or type(self.energy_max) not in (int, float)
            or not -1e100 <= cast(float, self.energy_min) <= cast(float, self.energy_max) <= 1e100
            or (self.bpm_min, self.bpm_max) != (0, 999)
        ):
            raise ValueError("Choose an ordered energy and brightness range without a tempo.")

    @classmethod
    def of(
        cls, axis: MoodAxis, across: MoodAcross, low: float, high: float, bottom: float, top: float
    ) -> MoodBox:
        """A box from its limits across the map, then up it."""

        if across == "tempo":
            return cls(axis, low, high, bottom, top)
        return cls(axis, 0, 999, bottom, top, low, high)

    @property
    def across(self) -> MoodAcross:
        return "tempo" if self.energy_min is None else "energy"

    @property
    def across_limits(self) -> tuple[float, float]:
        if self.energy_min is None or self.energy_max is None:
            return self.bpm_min, self.bpm_max
        return self.energy_min, self.energy_max

    def divisions(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """Interior edges. The two outer fields collect values beyond each axis."""

        def edges(lo: float, hi: float, count: int) -> tuple[float, ...]:
            n = count - 2
            return (lo, *(lo + (hi - lo) * i / n for i in range(1, n)), hi)

        return edges(*self.across_limits, COLUMNS), edges(self.mood_min, self.mood_max, ROWS)

    def cells(self, first: tuple[int, int], last: tuple[int, int]) -> MoodBox:
        """A closed Library range for half-open cells, including overflow at either end."""
        x, y = self.divisions()
        left, right = sorted((first[0], last[0]))
        low, high = sorted((first[1], last[1]))
        least, most = (0.0, 999.0) if self.across == "tempo" else (-1e100, 1e100)
        return MoodBox.of(
            self.axis,
            self.across,
            x[left - 1] if left else least,
            math.nextafter(x[right], -math.inf) if right < len(x) else most,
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

    def across_words(self) -> str:
        """The tempos in words, or whether the energy is calm or intense."""

        if self.energy_min is None or self.energy_max is None:
            return self.tempo_words()
        return _side(self.energy_min, self.energy_max, "intensity").capitalize()

    def mood_words(self) -> str:
        return _side(self.mood_min, self.mood_max, self.axis)

    def words(self) -> str:
        """The box's name ("122 to 132 BPM, bright")."""

        return f"{self.across_words()}, {self.mood_words()}"

    def contains(self, across: float, mood: float) -> bool:
        low, high = self.across_limits
        return low <= across <= high and self.mood_min <= mood <= self.mood_max

    def encoded(self) -> str:
        limits = [self.bpm_min, self.bpm_max, self.mood_min, self.mood_max]
        if self.energy_min is not None and self.energy_max is not None:
            limits += [self.energy_min, self.energy_max]
        return json.dumps((self.axis, *map(float, limits)), separators=(",", ":"))

    @classmethod
    def decode(cls, value: str) -> MoodBox:
        try:
            parts = json.loads(value)
            if not isinstance(parts, list) or len(parts) not in (5, 7):
                raise ValueError
            axis, *limits = parts
            if not all(type(limit) in (int, float) for limit in limits):
                raise ValueError
            return cls(cast(MoodAxis, axis), *limits)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("Choose an ordered tempo and mood range.") from error


def map_extent(axis: MoodAxis, across: MoodAcross = "tempo") -> MoodBox:
    """The steady span the Mood and tempo map draws for ``axis`` up and ``across``."""

    below, above = _REACH[axis]
    middle = MIDPOINTS[axis]
    if across == "tempo":
        return MoodBox(axis, TEMPO_FROM, TEMPO_TO, middle - below, middle + above)
    calm, intense = _ENERGY_REACH
    energy = MIDPOINTS["intensity"]
    return MoodBox.of(axis, across, energy - calm, energy + intense, middle - below, middle + above)
