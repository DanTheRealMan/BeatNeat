"""The two loudness gates for a song, album or listening passage at a given gain."""

from beatneat.audio.loudness import LoudnessMeasurement
from beatneat.domain.sound_plan import SoundMeasure


def lufs_of(measure: SoundMeasure | None, gain_db: float = 0) -> float | None:
    if measure is None:
        return None
    blocks = measure.blocks
    if gain_db:
        shift = round(gain_db * 1000)
        blocks = tuple(
            (level + shift, count)
            for level, count in (*blocks, *measure.quiet)
            if level + shift >= -70000
        )
    if not blocks:
        return None
    return LoudnessMeasurement(blocks, measure.true_peak).integrated_lufs


def gain_for(measure: SoundMeasure, target: float, wanted: float) -> float | None:
    """A gate can move after a gain. Recalculate until it settles, with a bounded stop for
    a discontinuity or a passage that falls below the absolute gate."""
    gain = wanted
    for _ in range(8):
        result = lufs_of(measure, gain)
        if result is None:
            break
        if abs(target - result) < 0.01:
            return gain
        gain += target - result
    return None
