"""Combine the pinned local CLAP and Essentia model families."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Final

from beatneat.audio.essentia_signal import EssentiaDetector, load_essentia_detector
from beatneat.audio.mood_calibration import RawMoodScores
from beatneat.audio.mood_profile import CALIBRATION
from beatneat.audio.mood_signal import MoodDetector, load_mood_detector
from beatneat.domain.mood_measurements import MoodReading

MODELS_DIRECTORY: Final = "mp3-cleaner-mood-models"
_MEASUREMENT_LOCK = Lock()


def installed_mood_model_root() -> Path:
    return Path(sys.prefix) / MODELS_DIRECTORY


@dataclass(frozen=True, slots=True)
class CalibratedMoodDetector:
    clap: MoodDetector
    essentia: EssentiaDetector

    def estimate(self, pcm: bytes) -> MoodReading:
        with _MEASUREMENT_LOCK:
            clap = self.clap.scores(pcm, expanded=True)
            essentia = self.essentia.scores(pcm)
        return CALIBRATION.estimate(
            RawMoodScores(
                clap,
                essentia.emomusic if essentia else None,
                essentia.jamendo if essentia else None,
                essentia.binary if essentia else None,
            )
        )


def load_calibrated_mood_detector(clap: Path, essentia: Path) -> CalibratedMoodDetector:
    return CalibratedMoodDetector(load_mood_detector(clap), load_essentia_detector(essentia))
