"""What a file's audio says about its content class (0.7.96, part B; ruling cn).

Non-music files are often recognisable only by ear: untagged sound bites, test-tone chirps,
answering-machine messages. :func:`measure` reads decoded mono PCM and returns
:class:`~beatneat.domain.content_class.SignalFacts`:

* **speech share**: the share of active one-second windows that look like speech. Speech
  alternates syllables and pauses, so many 20 ms frames of a window are much quieter than the
  window's mean (the low short-time energy ratio, about 0.3-0.5 for speech and under 0.15 for
  most music), and its zero-crossing rate jumps between voiced and unvoiced sounds (the high
  zero-crossing rate ratio). A window counts as speech when its low-energy ratio is at least
  0.3, or 0.2 with a high zero-crossing ratio of at least 0.12;
* **test signal**: up to 48 frames spread over the decode, each a 2048-point power spectrum
  (``audio/quality_metrics``): one spectral peak holding most of the power at a steady
  frequency is a **tone** (``dominant_hz``); a peak whose frequency moves steadily one way is a
  **sweep**; a flat spectrum (spectral flatness of the power, or of the power times the
  frequency for pink noise, at least 0.5) is **noise**; nothing louder than -60 dBFS is
  **silence**.

:func:`analyse_file` decodes the first ``seconds`` (40 by default) with ffmpeg (the
``ffmpeg_executable`` setting) into 22,050 Hz mono 16-bit PCM, without a shell, bounded in time
and output (``audio/quality_analysis``), and measures it. Plain arithmetic on the samples, so
tests measure synthetic PCM without a decoder. Nothing is written.
"""

from __future__ import annotations

import array
import math
import sys
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Final

from beatneat.audio import quality_analysis
from beatneat.audio.quality_metrics import FFT_SIZE, power_spectrum
from beatneat.domain.content_class import SignalFacts

SAMPLE_RATE: Final = 22_050
DEFAULT_SECONDS: Final = 40
FRAME_SECONDS: Final = 0.020
WINDOW_FRAMES: Final = 50  # one second of 20 ms frames
SPECTRUM_FRAMES: Final = 48
SILENT_DBFS: Final = -60.0
LOW_ENERGY_SHARE: Final = 0.5
HIGH_ZCR_FACTOR: Final = 1.5
SPEECH_LSTER: Final = 0.3
SPEECH_LSTER_WITH_ZCR: Final = 0.2
SPEECH_HZCRR: Final = 0.12
TONE_PEAK_SHARE: Final = 0.6
TONE_FRAME_SHARE: Final = 0.8
FLATNESS: Final = 0.5
_FULL_SCALE_SQUARE: Final = 32768.0 * 32768.0
# The peak and its neighbours (a windowed tone spreads over a few bins).
_PEAK_BINS: Final = 3


def _db(power: float) -> float:
    return 10.0 * math.log10(power / _FULL_SCALE_SQUARE) if power > 0 else -150.0


def _frames(samples: Sequence[int], size: int) -> list[Sequence[int]]:
    return [samples[start : start + size] for start in range(0, len(samples) - size + 1, size)]


def _energy(frame: Sequence[int]) -> float:
    return math.sumprod(frame, frame) / max(1, len(frame))


def _zero_crossings(frame: Sequence[int]) -> float:
    crossings = 0
    previous = frame[0] >= 0 if frame else True
    for value in frame:
        current = value >= 0
        if current != previous:
            crossings += 1
        previous = current
    return crossings / max(1, len(frame))


def speech_share(samples: Sequence[int], sample_rate: int = SAMPLE_RATE) -> float | None:
    """The share of active one-second windows that look like speech (see the module), or None
    when nothing is louder than -60 dBFS."""

    size = max(1, int(sample_rate * FRAME_SECONDS))
    frames = _frames(samples, size)
    if len(frames) < WINDOW_FRAMES // 2:
        frames = frames or [samples]
    energies = [_energy(frame) for frame in frames]
    crossings = [_zero_crossings(frame) for frame in frames]
    active = 0
    speech = 0
    step = WINDOW_FRAMES if len(frames) >= WINDOW_FRAMES else len(frames)
    for start in range(0, len(frames) - step + 1, step):
        window = energies[start : start + step]
        mean = sum(window) / len(window)
        if _db(mean) < SILENT_DBFS:
            continue
        active += 1
        low = sum(1 for value in window if value < LOW_ENERGY_SHARE * mean) / len(window)
        zcr = crossings[start : start + step]
        mean_zcr = sum(zcr) / len(zcr)
        high = (
            sum(1 for value in zcr if value > HIGH_ZCR_FACTOR * mean_zcr) / len(zcr)
            if mean_zcr > 0
            else 0.0
        )
        if low >= SPEECH_LSTER or (low >= SPEECH_LSTER_WITH_ZCR and high >= SPEECH_HZCRR):
            speech += 1
    if active == 0:
        return None
    return speech / active


def _flatness(values: Sequence[float]) -> float:
    positive = [value for value in values if value > 0]
    if len(positive) < len(values) // 2 or not positive:
        return 0.0
    mean = sum(positive) / len(positive)
    if mean <= 0:
        return 0.0
    log_mean = sum(math.log(value) for value in positive) / len(positive)
    return math.exp(log_mean) / mean


def _spectrum_frames(samples: Sequence[int], size: int = FFT_SIZE) -> list[list[float]]:
    count = len(samples) // size
    if count <= 0:
        return []
    picks = (
        range(count)
        if count <= SPECTRUM_FRAMES
        else (
            round(index * (count - 1) / (SPECTRUM_FRAMES - 1)) for index in range(SPECTRUM_FRAMES)
        )
    )
    frames: list[list[float]] = []
    for index in picks:
        frame = samples[index * size : (index + 1) * size]
        if _db(_energy(frame)) >= SILENT_DBFS:
            frames.append([float(value) for value in frame])
    return frames


def detect_test_signal(
    samples: Sequence[int], sample_rate: int = SAMPLE_RATE
) -> tuple[str | None, float | None]:
    """("tone" | "sweep" | "noise" | "silence" | None, the dominant frequency of a tone)."""

    if not samples or _db(_energy(samples)) < SILENT_DBFS:
        return "silence", None
    frames = _spectrum_frames(samples)
    if not frames:
        return None, None
    bin_hz = sample_rate / FFT_SIZE
    peaks: list[float] = []
    peak_shares: list[float] = []
    flat: list[float] = []
    for frame in frames:
        power = power_spectrum([frame], FFT_SIZE)[1:]
        total = sum(power)
        if total <= 0:
            continue
        index = max(range(len(power)), key=power.__getitem__)
        low = max(0, index - _PEAK_BINS)
        peak_power = sum(power[low : index + _PEAK_BINS + 1])
        peaks.append((index + 1) * bin_hz)
        peak_shares.append(peak_power / total)
        weighted = [value * (position + 1) for position, value in enumerate(power)]
        flat.append(max(_flatness(power), _flatness(weighted)))
    if not peaks:
        return None, None
    tonal = [share >= TONE_PEAK_SHARE for share in peak_shares]
    if sum(tonal) >= TONE_FRAME_SHARE * len(tonal):
        tonal_peaks = [peak for peak, is_tone in zip(peaks, tonal, strict=True) if is_tone]
        lowest, highest = min(tonal_peaks), max(tonal_peaks)
        if highest <= lowest * 1.06 + bin_hz:
            return "tone", sorted(tonal_peaks)[len(tonal_peaks) // 2]
        steps = [later - earlier for earlier, later in pairwise(tonal_peaks)]
        rising = sum(1 for step in steps if step >= 0)
        falling = sum(1 for step in steps if step <= 0)
        if steps and max(rising, falling) >= 0.85 * len(steps) and highest >= 1.5 * lowest:
            return "sweep", None
    if sum(1 for value in flat if value >= FLATNESS) >= TONE_FRAME_SHARE * len(flat):
        return "noise", None
    return None, None


def measure(samples: Sequence[int], sample_rate: int = SAMPLE_RATE) -> SignalFacts:
    """The speech share and the test-signal shape of mono PCM samples."""

    kind, dominant = detect_test_signal(samples, sample_rate)
    share = None if kind in {"tone", "sweep", "noise", "silence"} else speech_share(samples)
    return SignalFacts(
        speech_share=share,
        test_signal=kind,  # type: ignore[arg-type]
        dominant_hz=dominant,
    )


def analyse_file(
    path: Path,
    *,
    ffmpeg: str,
    seconds: int = DEFAULT_SECONDS,
    timeout_seconds: float = 60.0,
    is_cancelled: Callable[[], bool] | None = None,
) -> SignalFacts | None:
    """Decode the first ``seconds`` of ``path`` and measure it; None when it cannot be
    decoded."""

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        "error",
        "-t",
        str(max(1, seconds)),
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-c:a",
        "pcm_s16le",
        "pipe:1",
    ]
    run = quality_analysis._run(
        command,
        timeout=timeout_seconds,
        max_stdout=SAMPLE_RATE * 2 * (max(1, seconds) + 2),
        is_cancelled=is_cancelled,
    )
    if run.cancelled or run.timed_out or run.returncode not in (0, None) or not run.stdout:
        return None
    data = bytes(run.stdout[: len(run.stdout) - len(run.stdout) % 2])
    samples = array.array("h")
    samples.frombytes(data)
    if sys.byteorder == "big":  # pragma: no cover - little-endian PCM on big-endian hosts
        samples.byteswap()
    return measure(samples, SAMPLE_RATE)


__all__ = [
    "DEFAULT_SECONDS",
    "SAMPLE_RATE",
    "analyse_file",
    "detect_test_signal",
    "measure",
    "speech_share",
]
