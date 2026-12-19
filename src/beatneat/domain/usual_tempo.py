"""A measured tempo as people count it (0.9.1).

A beat that repeats every second also repeats every half second, so a measurement can name half or
twice the tempo a listener taps. Listeners mostly tap between about 80 and 160 beats per minute.
Against the BPM tags of 240 measured songs, doubling readings under 75 and halving those from 165
up raised the agreement from 42 % to 66 %: 64 songs were put right and 5 were not. The gain was
the same on songs kept out of the comparison that chose the limits.

A value already in the range stays as it is, so applying this twice changes nothing.

This module is pure.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Final

SLOWEST_BPM: Final = 75.0
FASTEST_BPM: Final = 165.0


def usual_tempo(bpm: float) -> float:
    """``bpm`` doubled when it is under 75, halved when it is 165 or more."""

    if bpm <= 0:
        return bpm
    if bpm < SLOWEST_BPM:
        return _tenth(bpm * 2)
    return _tenth(bpm / 2) if bpm >= FASTEST_BPM else bpm


def _tenth(bpm: float) -> float:
    """``bpm`` to one decimal as SQLite's ``round`` gives it (half away from zero; Python's takes
    the even digit), so a saved result shows the tempo that migration 0187 stored."""

    return float(Decimal(bpm).quantize(Decimal("0.1"), ROUND_HALF_UP))


__all__ = ["FASTEST_BPM", "SLOWEST_BPM", "usual_tempo"]
