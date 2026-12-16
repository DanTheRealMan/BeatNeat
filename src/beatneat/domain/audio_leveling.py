"""Level targets, gain quantization, and a shared true-peak ceiling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

type LevelingTarget = Literal[-18, -14, -16, -23]

TARGETS_LUFS: Final = (-18, -14, -16, -23)
MAX_TRUE_PEAK_DBTP: Final = -1.0
_PHYSICAL_PEAK_MARGIN_DB: Final = 0.02
# FFmpeg's R128 meter reports a linear true peak to three decimals.
_METER_PEAK_ROUNDING: Final = 0.0005
# The decode-compare's 2e-6 per sample, through an interpolation filter whose taps sum to less
# than 5 in absolute value.
_FRAME_GAIN_PEAK_ERROR: Final = 1e-5


class LevelingMethod(StrEnum):
    TAGS = "tags"
    MP3 = "mp3"
    REENCODE = "reencode"


class LevelingMode(StrEnum):
    TRACK = "track"
    ALBUM = "album"
    BOTH = "both"


class PhysicalBothMode(StrEnum):
    ALBUM_AND_TAGS = "album_and_tags"
    TAGS_ONLY = "tags_only"


class AacGainChoice(StrEnum):
    """What the lossless gain method does to AAC files (``audio_leveling_aac_gain``)."""

    LOSSLESS_GAIN = "lossless_gain"
    TAGS_ONLY = "tags_only"


class GainMethod(StrEnum):
    """How one file's leveling is applied: named per file in previews and results."""

    TAGS = "tags"
    MP3_FRAME_GAIN = "mp3_frame_gain"
    AAC_FRAME_GAIN = "aac_frame_gain"
    REENCODE = "reencode"


@dataclass(frozen=True, slots=True)
class LevelingOptions:
    method: LevelingMethod = LevelingMethod.TAGS
    mode: LevelingMode = LevelingMode.TRACK
    target_lufs: LevelingTarget = -18
    missing_only: bool = True
    allow_lossy_reencode: bool = False
    physical_both: PhysicalBothMode = PhysicalBothMode.ALBUM_AND_TAGS
    aac_gain: AacGainChoice = AacGainChoice.LOSSLESS_GAIN

    @property
    def uses_album_gain(self) -> bool:
        return self.mode in {LevelingMode.ALBUM, LevelingMode.BOTH}

    @property
    def writes_result_tags(self) -> bool:
        return self.method is not LevelingMethod.TAGS and self.mode is LevelingMode.BOTH

    def __post_init__(self) -> None:
        if self.target_lufs not in TARGETS_LUFS:
            raise ValueError("Choose -18, -14, -16 or -23 LUFS.")
        if self.writes_result_tags and self.physical_both is PhysicalBothMode.TAGS_ONLY:
            raise ValueError("Choose Track or Album when applying gain to the audio.")


@dataclass(frozen=True, slots=True)
class LevelingGain:
    gain_db: float
    predicted_peak_dbtp: float
    peak_limited: bool


def plan_leveling_gain(
    options: LevelingOptions,
    integrated_lufs: float,
    true_peak: float,
    *,
    step_db: float | None = None,
    tag_units_per_db: int = 100,
) -> LevelingGain:
    """Compute a single gain that keeps the measured signal at or below the peak limit.

    With ``step_db`` (MP3 and AAC frame gain) the gain is the whole step at or below the
    target's gain, and its frame gain peak bound fits the ceiling too."""

    if not math.isfinite(integrated_lufs) or not math.isfinite(true_peak) or true_peak <= 0:
        raise ValueError("The file has no usable loudness and true-peak measurement.")
    peak_dbtp = 20 * math.log10(true_peak)
    requested = options.target_lufs - integrated_lufs
    ceiling = MAX_TRUE_PEAK_DBTP - peak_dbtp
    if options.method is not LevelingMethod.TAGS:
        ceiling -= _PHYSICAL_PEAK_MARGIN_DB
    bounded = min(requested, ceiling)
    if step_db is not None:
        gain = math.floor(bounded / step_db) * step_db
    else:
        gain = math.floor(bounded * tag_units_per_db) / tag_units_per_db
    # Guard against floating-point rounding at the exact threshold.
    if gain > bounded:
        gain -= step_db if step_db is not None else 1 / tag_units_per_db
    if step_db is not None:
        # A frame gain's stage is not metered again (frame_gain_peak_dbtp), so its bound decides.
        while frame_gain_peak_dbtp(true_peak, gain) > MAX_TRUE_PEAK_DBTP:
            gain -= step_db
    return LevelingGain(gain, peak_dbtp + gain, requested > ceiling)


def frame_gain_peak_dbtp(measured_peak: float, gain_db: float) -> float:
    """An upper bound of a stage's true peak after a proven, uniform frame gain of ``gain_db``.

    MP3 and AAC frame gain prove by decoding that every staged sample is the source's times
    the gain within 2e-6, and the source's true peak was measured on the same bytes (bound by
    SHA-256). So the stage's true peak is at most the measured peak, rounded up by the meter's
    three decimals, times the gain, plus that tolerance through the meter's 4x interpolation
    (``_FRAME_GAIN_PEAK_ERROR``). A second true-peak decode of the stage would add nothing."""

    if not math.isfinite(measured_peak) or measured_peak <= 0:
        raise ValueError("The measured true peak is unusable.")
    amplitude = (measured_peak + _METER_PEAK_ROUNDING) * 10 ** (gain_db / 20)
    return 20 * math.log10(amplitude + _FRAME_GAIN_PEAK_ERROR)
