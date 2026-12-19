"""Whether a quiet stretch or a short burst at a song's edge has a pitch (0.9.1).

Levels cannot tell a held quiet chord from hiss, or a dry note from a click. :class:`EdgeSound` is
the sound of one edge as ``domain/edge_silence`` asks for it: how much of a stretch's power lies in
narrow peaks of its spectrum. Noise and clicks have none; a note is hardly anything else. Peaks
under :data:`HUM_BELOW_HZ` alone are hum or rumble.

Pure Python, so silence is judged the same way without the audio-analysis add-on.
"""

from __future__ import annotations

import sys
from array import array
from dataclasses import dataclass
from typing import Final

from beatneat.audio.quality_metrics import FFT_SIZE, power_spectrum
from beatneat.domain.edge_silence import Pitch, frame_place, whole_frames

HUM_BELOW_HZ: Final = 125.0
_LOWEST_HZ: Final = 30.0
# So many spectra, spread over the stretch, are averaged.
_SPECTRA: Final = 16
# A peak stands this far above the quiet quarter of the spectrum around it, so many bins to each
# side. One spectrum alone is rougher than the mean of several.
_PEAK: Final = 8.0
_PEAK_OF_ONE: Final = 16.0
_SMOOTH_FROM: Final = 4
_AROUND: Final = 24


@dataclass(frozen=True, slots=True)
class EdgeSound:
    """The kept samples of one edge (``data``, interleaved 16-bit) of a file of ``total`` samples.
    The frames count from the edge inward: for the end, frame 0 is the file's last whole one."""

    data: bytes
    sample_rate: int
    channels: int
    total: int
    at_end: bool = False

    def pitch(self, first: int, last: int) -> Pitch | None:
        stretch = self._stretch(first, last)
        if stretch is None:
            return None
        size = min(len(stretch), _SPECTRA * FFT_SIZE)
        count = max(1, size // FFT_SIZE)
        step = (len(stretch) - FFT_SIZE) / max(1, count - 1)
        starts = [round(index * step) for index in range(count)]
        power = power_spectrum(
            [[float(value) for value in stretch[start : start + FFT_SIZE]] for start in starts]
        )
        width = self.sample_rate / FFT_SIZE
        lowest = max(2, round(_LOWEST_HZ / width))
        heard = power[lowest:]
        whole = sum(heard)
        if whole <= 0:
            return Pitch(0.0)
        tone = hum = 0.0
        peak = _PEAK if count >= _SMOOTH_FROM else _PEAK_OF_ONE
        for place, value in enumerate(heard):
            around = sorted(heard[max(0, place - _AROUND) : place + _AROUND + 1])
            if value > peak * around[len(around) // 4]:
                if (place + lowest) * width < HUM_BELOW_HZ:
                    hum += value
                else:
                    tone += value
        return Pitch(round(tone / whole, 3), round(hum / whole, 3))

    def _stretch(self, first: int, last: int) -> array[int] | None:
        """The louder channel of these frames, at least one spectrum long; None when they were
        not all kept."""

        kept = len(self.data) // (2 * self.channels)
        frames = whole_frames(self.total, self.sample_rate)
        if self.at_end:
            first, last = frames - last, frames - first
        begin, end = frame_place(first, self.sample_rate), frame_place(last, self.sample_rate)
        if end - begin < FFT_SIZE:
            begin = max(0, (begin + end - FFT_SIZE) // 2)
            end = begin + FFT_SIZE
        offset = self.total - kept if self.at_end else 0
        begin, end = begin - offset, min(end, self.total) - offset
        if begin < 0 or end > kept or end <= begin:
            return None
        width = 2 * self.channels
        samples = array("h")
        samples.frombytes(self.data[begin * width : end * width])
        if sys.byteorder != "little":  # pragma: no cover - the samples are little-endian
            samples.byteswap()
        found = max(
            (samples[channel :: self.channels] for channel in range(self.channels)),
            key=lambda values: sum(value * value for value in values[::4]),
        )
        found.extend([0] * (FFT_SIZE - len(found)))
        return found


__all__ = ["HUM_BELOW_HZ", "EdgeSound"]
