"""Turn local model contrasts into independent mood and axis measurements."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from beatneat.domain.mood_measurements import AxisReading, EnergyBand, MoodReading, ValenceBand
from beatneat.domain.musical_tag_values import MOODS, Mood

type Contrasts = tuple[float, float]

MOOD_CONFIDENCE_BAR: Final = 0.8
_ENERGY_INDEX: Final = 0
_VALENCE_INDEX: Final = 1
_ENERGY_BANDS: Final[tuple[EnergyBand, EnergyBand]] = ("Low", "High")
_VALENCE_BANDS: Final[tuple[ValenceBand, ValenceBand]] = ("Negative", "Positive")


@dataclass(frozen=True, slots=True)
class RawMoodScores:
    clap: Contrasts | None
    emomusic: Contrasts | None
    jamendo: Contrasts | None
    binary: Contrasts | None


@dataclass(frozen=True, slots=True)
class Calibration:
    offsets: Contrasts
    centers: Contrasts
    scales: Contrasts
    weights: tuple[float, ...]

    def centered(self, raw: Contrasts) -> Contrasts:
        return raw[0] - self.offsets[0], raw[1] - self.offsets[1]

    def confidence(self, margins: Contrasts, group: int) -> float:
        first = (margins[0] - self.centers[0]) / self.scales[0]
        second = (margins[1] - self.centers[1]) / self.scales[1]
        logit = (
            self.weights[0]
            + self.weights[1] * max(-5.0, min(5.0, first))
            + self.weights[2] * max(-5.0, min(5.0, second))
            + self.weights[3 + group]
        )
        return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, logit))))


def _axis[Band: (EnergyBand, ValenceBand)](
    raw: Contrasts | None, calibration: Calibration, *, index: int, bands: tuple[Band, Band]
) -> AxisReading[Band]:
    if raw is None or not all(map(math.isfinite, raw)):
        return AxisReading(None, None, None)
    centered = calibration.centered(raw)
    value = centered[index]
    pole = int(value > 0)
    confidence = calibration.confidence((abs(value), abs(centered[1 - index])), pole)
    band = bands[pole] if value and confidence >= MOOD_CONFIDENCE_BAR else None
    return AxisReading(raw[index], band, confidence)


def _mood(raw: Contrasts | None, calibration: Calibration) -> tuple[Mood | None, float | None]:
    if raw is None or not all(map(math.isfinite, raw)):
        return None, None
    energy, valence = calibration.centered(raw)
    group = 2 * int(energy <= 0) + int(valence <= 0)
    confidence = calibration.confidence((abs(energy), abs(valence)), group)
    label = MOODS[group] if energy and valence and confidence >= MOOD_CONFIDENCE_BAR else None
    return label, confidence


@dataclass(frozen=True, slots=True)
class MoodCalibration:
    energy: Calibration
    valence: Calibration
    jamendo: Calibration
    binary: Calibration

    @property
    def energy_sign_split(self) -> float:
        return self.energy.offsets[_ENERGY_INDEX]

    @property
    def valence_sign_split(self) -> float:
        return self.valence.offsets[_VALENCE_INDEX]

    def estimate(self, scores: RawMoodScores) -> MoodReading:
        energy = _axis(scores.clap, self.energy, index=_ENERGY_INDEX, bands=_ENERGY_BANDS)
        valence = _axis(scores.emomusic, self.valence, index=_VALENCE_INDEX, bands=_VALENCE_BANDS)
        jamendo_mood, jamendo_confidence = _mood(scores.jamendo, self.jamendo)
        binary_mood, binary_confidence = _mood(scores.binary, self.binary)
        if jamendo_mood is not None and binary_mood is not None and jamendo_mood != binary_mood:
            mood, confidence = None, None
        elif jamendo_mood is not None:
            mood, confidence = jamendo_mood, jamendo_confidence
        elif binary_mood is not None:
            mood, confidence = binary_mood, binary_confidence
        else:
            mood = None
            available = [
                value for value in (jamendo_confidence, binary_confidence) if value is not None
            ]
            confidence = max(available, default=None)
        return MoodReading(energy, valence, mood, confidence)
