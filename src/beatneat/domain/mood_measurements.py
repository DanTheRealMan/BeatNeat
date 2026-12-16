"""Measured mood and the independently reviewable axis values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from beatneat.domain.musical_tag_values import Mood

type EnergyBand = Literal["Low", "High"]
type ValenceBand = Literal["Negative", "Positive"]
type EnergyChoice = EnergyBand | Literal["Unknown"]
type ValenceChoice = ValenceBand | Literal["Unknown"]


@dataclass(frozen=True, slots=True)
class AxisReading[Band: (EnergyBand, ValenceBand)]:
    raw: float | None
    band: Band | None
    confidence: float | None


@dataclass(frozen=True, slots=True)
class MoodReading:
    energy: AxisReading[EnergyBand]
    valence: AxisReading[ValenceBand]
    mood: Mood | None
    mood_confidence: float | None
