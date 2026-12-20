"""Measurements of decoded PCM for the audio-quality profile (0.7.88 part B).

``audio/quality_analysis`` decodes a file with ffmpeg into little-endian signed 16-bit PCM and
hands the samples here (16 bits measure everything below; a lossy decoder's samples beyond full
scale are clamped to it, as a player clips them). Everything below is plain arithmetic on those
samples, in pure Python with the C-speed built-ins (``array``, ``math.sumprod``, ``bytes``
searches), so tests can measure synthetic PCM without any decoder:

* **Spectrum**: up to :data:`FFT_FRAMES` frames of :data:`FFT_SIZE` samples (mono mix, Hann
  window, a radix-2 FFT packing two real frames into one complex transform), averaged into a
  power spectrum. The **cutoff** is the frequency of the sharpest drop of the smoothed spectrum
  when that drop is a brick wall (:data:`SHARP_DROP_DB` or more across 600-2,000 Hz: an MP3 or AAC
  encoder's lowpass, 16 kHz at 128 kbps, falls by 50 dB or more), else the highest frequency whose
  level stays within :data:`GRADUAL_RANGE_DB` of the 1-8 kHz level (a recording's own roll-off or
  a lossless file's full band). A spectrum summary (the level of each 1 kHz band from 10 kHz up)
  is kept for the explanation, and for a sample rate above 48 kHz the share of the energy above
  22.05 kHz (an upsampled CD has none).
* **Level**: the sample peak, the RMS, the DC offset, the **clipping** (runs of at least
  :data:`CLIP_RUN` identical samples at the channel's extreme when that extreme is within
  :data:`CLIP_PEAK_DBFS` of full scale: a flat-topped waveform, the foobar2000/astats "flat
  factor" idea; a lossy decode's overs, clamped, count too), and the **dynamic range** as the TT /
  foobar2000 DR meter measures it (3-second blocks, the RMS of the loudest 20 %, the
  second-highest block peak).
* **Completeness**: **dropouts** (10 ms frames of near digital silence, at most half a second,
  between loud passages: a skipping CD rip or a damaged frame), **silent gaps** (1.5 s or more of
  silence inside the track, not near its ends), an **abrupt start or end** (the first or last
  50 ms loud: cut-in or cut-off), and the decoded length.
* **Stereo**: how far the side signal (left minus right) lies below the channels (a mono
  recording in a stereo file has none).

The 10 ms frame energies use every fourth sample and the stereo comparison every eighth: the
statistics of a whole song do not change, and a 4-minute track measures in about a second.
Nothing here reads a file or runs a process.
"""

from __future__ import annotations

import array
import cmath
import math
import struct
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final

FFT_SIZE: Final = 2048
FFT_FRAMES: Final = 96
# Frames quieter than this (dBFS RMS) say nothing about the spectrum; they are skipped.
FFT_SILENT_DBFS: Final = -60.0
# The sharpest drop of the averaged spectrum is searched from this frequency up.
SEARCH_FROM_HZ: Final = 8_000.0
# A drop of this many dB across the cutoff is a brick-wall lowpass (an encoder's); a recording's
# own roll-off falls a few dB per kilohertz.
SHARP_DROP_DB: Final = 20.0
# Without a brick wall, content counts up to the highest frequency within this many dB of the
# 1-8 kHz level.
GRADUAL_RANGE_DB: Final = 60.0
# Smoothing of the averaged spectrum before the cutoff search (Hz either side).
SMOOTH_HZ: Final = 60.0
# The bands the sharpness compares, below and above the cutoff (Hz); near the top of the band
# at least SHARP_MIN_ABOVE_HZ above it.
SHARP_NEAR_HZ: Final = 300.0
SHARP_FAR_HZ: Final = 1_000.0
SHARP_MIN_ABOVE_HZ: Final = 200.0
# Clipping: at least this many identical samples in a row at the channel's extreme value ...
CLIP_RUN: Final = 3
# ... when that extreme is within this many dB of full scale.
CLIP_PEAK_DBFS: Final = -1.0
# The TT / foobar2000 DR meter: 3-second blocks, the loudest 20 % of them.
DR_BLOCK_SECONDS: Final = 3.0
DR_TOP_SHARE: Final = 0.2
# Dropouts and gaps are judged on 10 ms frames.
FRAME_SECONDS: Final = 0.010
DROPOUT_SILENT_DBFS: Final = -75.0
DROPOUT_CONTEXT_DBFS: Final = -40.0
DROPOUT_CONTEXT_FRAMES: Final = 10
DROPOUT_MAX_FRAMES: Final = 50
GAP_SILENT_DBFS: Final = -60.0
GAP_MIN_SECONDS: Final = 1.5
# Silence this close to either end of the track is its lead-in or fade, not a gap.
GAP_EDGE_SECONDS: Final = 5.0
EDGE_SECONDS: Final = 0.05
EDGE_LOUD_DBFS: Final = -35.0
# The side signal this far below the channels' sum: both channels carry one signal (mono).
MONO_SIDE_DB: Final = -50.0
_FRAME_STRIDE: Final = 4
_SIDE_STRIDE: Final = 8
_DC_STRIDE: Final = 8
_SILENCE_DB: Final = -150.0
FULL_SCALE: Final = 32768.0
_FULL_SCALE_SQUARE: Final = FULL_SCALE * FULL_SCALE


@dataclass(frozen=True, slots=True)
class PcmFormat:
    """How the decoded signed 16-bit samples are laid out."""

    sample_rate: int
    channels: int

    @property
    def frame_bytes(self) -> int:
        return 2 * self.channels


@dataclass(slots=True)
class PcmMetrics:
    """What one stretch of decoded audio measured (``None``: not measurable)."""

    seconds: float = 0.0
    peak_dbfs: float | None = None
    rms_dbfs: float | None = None
    dc_offset: float | None = None
    clipped_runs: int = 0
    clipped_samples: int = 0
    dynamic_range_db: float | None = None
    dropouts: int = 0
    silent_gaps: int = 0
    longest_gap_seconds: float = 0.0
    abrupt_start: bool = False
    abrupt_end: bool = False
    stereo_side_db: float | None = None
    cutoff_hz: float | None = None
    cutoff_sharpness_db: float | None = None
    # The level (dB, relative to the spectrum's 1-8 kHz mean) of each 1 kHz band from 10 kHz up.
    spectrum_db: list[float] = field(default_factory=list)
    # The share of the energy above 22.05 kHz (dB relative to the whole), for a sample rate above
    # 48 kHz: a hi-res file upsampled from a CD has none.
    above_22k_db: float | None = None
    spectrum_frames: int = 0
    # The averaged power spectrum and its transform size, kept so several windows of one file
    # combine their spectra (never stored).
    power: list[float] = field(default_factory=list)
    spectrum_size: int = FFT_SIZE
    sample_rate: int = 0
    # The DR meter's blocks, kept so several windows combine: (mean square, peak) per channel.
    dr_blocks: list[list[tuple[float, float]]] = field(default_factory=list)

    @property
    def effectively_mono(self) -> bool:
        return self.stereo_side_db is not None and self.stereo_side_db <= MONO_SIDE_DB


def pcm16(values: Sequence[float]) -> bytes:
    """Little-endian signed 16-bit bytes of interleaved samples given as -1..1 (clamped, as a
    decoder clamps overs; tests and synthetic signals)."""

    data = array.array(
        "h", (max(-32768, min(32767, round(value * FULL_SCALE))) for value in values)
    )
    if sys.byteorder != "little":  # pragma: no cover - CI and the desktop are little-endian
        data.byteswap()
    return data.tobytes()


def samples_of(data: bytes, pcm: PcmFormat) -> array.array[int]:
    """The interleaved samples of little-endian 16-bit bytes (a partial last frame dropped)."""

    usable = len(data) - len(data) % pcm.frame_bytes
    values = array.array("h")
    values.frombytes(data[:usable])
    if sys.byteorder != "little":  # pragma: no cover - CI and the desktop are little-endian
        values.byteswap()
    return values


def channels_of(samples: array.array[int], channels: int) -> list[array.array[int]]:
    """One array per channel."""

    if channels <= 1:
        return [samples]
    return [samples[index::channels] for index in range(channels)]


def _db(ratio: float) -> float:
    return _SILENCE_DB if ratio <= 0 else max(_SILENCE_DB, 20.0 * math.log10(ratio))


def _power_db(ratio: float) -> float:
    return _SILENCE_DB if ratio <= 0 else max(_SILENCE_DB, 10.0 * math.log10(ratio))


# -- level ----------------------------------------------------------------------------------------


def flat_runs(
    channel: array.array[int], extremes: tuple[int, int] | None = None
) -> tuple[int, int]:
    """Runs of at least :data:`CLIP_RUN` identical samples at the channel's extreme value (when
    within :data:`CLIP_PEAK_DBFS` of full scale), and the samples in them. ``extremes``: the
    channel's (maximum, minimum) when already known. Each run is found with ``bytes.find`` (C
    speed; a clipped master has hundreds, an unclipped one none)."""

    if not channel:
        return 0, 0
    data = channel.tobytes()
    if sys.byteorder != "little":  # pragma: no cover - CI and the desktop are little-endian
        swapped = array.array("h", channel)
        swapped.byteswap()
        data = swapped.tobytes()
    limit = FULL_SCALE * 10 ** (CLIP_PEAK_DBFS / 20)
    runs = 0
    samples = 0
    found = (max(channel), min(channel)) if extremes is None else extremes
    for extreme in set(found):
        if abs(extreme) < limit:
            continue
        unit = struct.pack("<h", int(extreme))
        needle = unit * CLIP_RUN
        position = data.find(needle)
        while position >= 0:
            if position % 2:
                position = data.find(needle, position + 1)
                continue
            end = position + len(needle)
            while data[end : end + 2] == unit:
                end += 2
            runs += 1
            samples += (end - position) // 2
            position = data.find(needle, end)
    return runs, samples


def frame_energies(channel: array.array[int], sample_rate: int) -> list[float]:
    """The mean square (relative to full scale) of each 10 ms frame (every fourth sample)."""

    size = max(_FRAME_STRIDE, int(FRAME_SECONDS * sample_rate))
    count = len(channel) // size
    used = len(range(0, size, _FRAME_STRIDE)) * _FULL_SCALE_SQUARE
    energies: list[float] = []
    for index in range(count):
        start = index * size
        part = channel[start : start + size : _FRAME_STRIDE]
        energies.append(math.sumprod(part, part) / used)
    return energies


def dr_blocks(
    channel: array.array[int], energies: Sequence[float], sample_rate: int
) -> tuple[list[tuple[float, float]], tuple[int, int]]:
    """(mean square, peak) of each 3-second block of one channel, from its 10 ms frame energies
    and its samples (a last partial block counts when it is the only one), and the channel's
    (maximum, minimum) sample, read in the same pass."""

    frames_per_block = max(1, round(DR_BLOCK_SECONDS / FRAME_SECONDS))
    block_samples = max(1, int(DR_BLOCK_SECONDS * sample_rate))
    blocks: list[tuple[float, float]] = []
    if not channel:
        return blocks, (0, 0)
    count = len(energies) // frames_per_block
    highest = -32768
    lowest = 32767
    for start in range(0, len(channel), block_samples):
        samples = channel[start : start + block_samples]
        top = max(samples)
        bottom = min(samples)
        highest = max(highest, top)
        lowest = min(lowest, bottom)
        index = start // block_samples
        if index < count or (count == 0 and index == 0):
            part = energies[index * frames_per_block : (index + 1) * frames_per_block]
            if part:
                blocks.append((sum(part) / len(part), max(top, -bottom) / FULL_SCALE))
    return blocks, (highest, lowest)


def dynamic_range(blocks_per_channel: Sequence[Sequence[tuple[float, float]]]) -> float | None:
    """The DR meter's value: per channel 20*log10(second-highest block peak / RMS of the loudest
    20 % of blocks, the RMS taken with the meter's sqrt(2) factor), averaged over the channels."""

    values: list[float] = []
    for blocks in blocks_per_channel:
        if not blocks:
            continue
        loudest = sorted((2.0 * mean_square for mean_square, _peak in blocks), reverse=True)
        count = max(1, int(len(loudest) * DR_TOP_SHARE + 0.5))
        rms_top = math.sqrt(sum(loudest[:count]) / count)
        peaks = sorted((peak for _mean, peak in blocks), reverse=True)
        peak = peaks[1] if len(peaks) > 1 else peaks[0]
        if rms_top <= 0 or peak <= 0:
            continue
        values.append(20.0 * math.log10(peak / rms_top))
    if not values:
        return None
    return round(sum(values) / len(values), 2)


# -- completeness ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Completeness:
    dropouts: int
    silent_gaps: int
    longest_gap_seconds: float
    abrupt_start: bool
    abrupt_end: bool


def completeness(
    levels: Sequence[float], *, at_start: bool = True, at_end: bool = True
) -> Completeness:
    """Dropouts, silent gaps and abrupt ends of one stretch of 10 ms frame levels (dBFS).

    ``at_start`` / ``at_end``: the stretch begins at the track's start / reaches its end (a
    window in the middle judges neither its edges nor gaps near them).
    """

    count = len(levels)
    dropouts = 0
    gaps = 0
    longest = 0.0
    index = 0
    edge = int(GAP_EDGE_SECONDS / FRAME_SECONDS)
    while index < count:
        if levels[index] > GAP_SILENT_DBFS:
            index += 1
            continue
        start = index
        while index < count and levels[index] <= GAP_SILENT_DBFS:
            index += 1
        end = index  # exclusive
        length = end - start
        seconds = length * FRAME_SECONDS
        inside = (start >= edge or not at_start) and (count - end >= edge or not at_end)
        if seconds >= GAP_MIN_SECONDS:
            if inside and start > 0 and end < count:
                gaps += 1
                longest = max(longest, seconds)
            continue
        if length > DROPOUT_MAX_FRAMES or start == 0 or end >= count:
            continue
        if max(levels[start:end]) > DROPOUT_SILENT_DBFS:
            continue
        before = levels[max(0, start - DROPOUT_CONTEXT_FRAMES) : start]
        after = levels[end : end + DROPOUT_CONTEXT_FRAMES]
        if (
            len(before) == DROPOUT_CONTEXT_FRAMES
            and len(after) == DROPOUT_CONTEXT_FRAMES
            and sum(before) / len(before) > DROPOUT_CONTEXT_DBFS
            and sum(after) / len(after) > DROPOUT_CONTEXT_DBFS
        ):
            dropouts += 1
    edge_frames = max(1, int(EDGE_SECONDS / FRAME_SECONDS))
    head = levels[:edge_frames]
    tail = levels[-edge_frames:] if levels else []
    return Completeness(
        dropouts=dropouts,
        silent_gaps=gaps,
        longest_gap_seconds=round(longest, 2),
        abrupt_start=bool(at_start and head and sum(head) / len(head) > EDGE_LOUD_DBFS),
        abrupt_end=bool(at_end and tail and sum(tail) / len(tail) > EDGE_LOUD_DBFS),
    )


# -- stereo ---------------------------------------------------------------------------------------


def stereo_side_db(channels: Sequence[array.array[int]]) -> float | None:
    """The side signal (L - R) relative to the channels' energy, in dB (every eighth sample;
    ``None``: not stereo, or silent). A mono recording in a stereo file measures -150."""

    if len(channels) != 2:
        return None
    left = channels[0][::_SIDE_STRIDE]
    right = channels[1][::_SIDE_STRIDE]
    count = min(len(left), len(right))
    if count == 0:
        return None
    if len(left) != len(right):
        left, right = left[:count], right[:count]
    ll = math.sumprod(left, left)
    rr = math.sumprod(right, right)
    lr = math.sumprod(left, right)
    total = ll + rr
    if total <= 0:
        return None
    side = max(0, ll + rr - 2 * lr)
    return round(_power_db(side / total), 1)


# -- spectrum -------------------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _fft_tables(size: int) -> tuple[tuple[int, ...], tuple[complex, ...], tuple[float, ...]]:
    levels = size.bit_length() - 1
    if 1 << levels != size:
        raise ValueError("The FFT size is a power of two.")
    reverse = tuple(int(format(index, f"0{levels}b")[::-1], 2) for index in range(size))
    twiddles = tuple(cmath.exp(-2j * math.pi * k / size) for k in range(size // 2))
    window = tuple(0.5 - 0.5 * math.cos(2 * math.pi * index / (size - 1)) for index in range(size))
    return reverse, twiddles, window


def _fft(values: list[complex], size: int) -> list[complex]:
    reverse, twiddles, _window = _fft_tables(size)
    data = [values[index] for index in reverse]
    span = 2
    while span <= size:
        half = span // 2
        step = size // span
        for start in range(0, size, span):
            k = 0
            for low in range(start, start + half):
                high = low + half
                product = twiddles[k] * data[high]
                value = data[low]
                data[low] = value + product
                data[high] = value - product
                k += step
        span *= 2
    return data


def power_spectrum(frames: Sequence[Sequence[float]], size: int = FFT_SIZE) -> list[float]:
    """The mean power of each bin 0..size/2 over windowed real frames (two per transform)."""

    _reverse, _twiddles, window = _fft_tables(size)
    half = size // 2
    totals = [0.0] * (half + 1)
    if not frames:
        return totals
    for index in range(0, len(frames), 2):
        first = frames[index]
        second = frames[index + 1] if index + 1 < len(frames) else None
        if second is None:
            packed = [complex(first[i] * window[i], 0.0) for i in range(size)]
        else:
            packed = [complex(first[i] * window[i], second[i] * window[i]) for i in range(size)]
        spectrum = _fft(packed, size)
        if second is None:
            for k in range(half + 1):
                value = spectrum[k]
                totals[k] += value.real * value.real + value.imag * value.imag
            continue
        for k in range(half + 1):
            own = spectrum[k]
            mirror = spectrum[-k % size].conjugate()
            a = (own + mirror) * 0.5
            b = (own - mirror) * -0.5j
            totals[k] += (a.real * a.real + a.imag * a.imag) + (b.real * b.real + b.imag * b.imag)
    count = float(len(frames))
    return [value / count for value in totals]


def spectrum_frames(
    channels: Sequence[array.array[int]],
    *,
    size: int = FFT_SIZE,
    limit: int = FFT_FRAMES,
) -> list[list[float]]:
    """Up to ``limit`` mono frames of ``size`` samples (-1..1) spread over the audio, skipping
    silent ones."""

    total = min((len(channel) for channel in channels), default=0)
    if total < size:
        return []
    candidates = max(limit * 2, 1)
    step = max(size, (total - size) // candidates)
    silent = (10 ** (FFT_SILENT_DBFS / 20)) ** 2
    divisor = float(max(1, len(channels))) * FULL_SCALE
    frames: list[list[float]] = []
    for start in range(0, total - size + 1, step):
        if len(channels) == 1:
            mono = [value / FULL_SCALE for value in channels[0][start : start + size]]
        else:
            parts = [channel[start : start + size] for channel in channels]
            mono = [sum(values) / divisor for values in zip(*parts, strict=True)]
        if math.sumprod(mono, mono) / size < silent:
            continue
        frames.append(mono)
        if len(frames) >= limit:
            break
    return frames


@dataclass(frozen=True, slots=True)
class Spectrum:
    cutoff_hz: float | None
    sharpness_db: float | None
    bands_db: list[float]
    above_22k_db: float | None


def spectrum_shape(power: Sequence[float], sample_rate: int, size: int = FFT_SIZE) -> Spectrum:
    """The cutoff, its sharpness, the 1 kHz bands from 10 kHz and the energy above 22.05 kHz of
    an averaged power spectrum.

    The **sharpest drop** is searched from :data:`SEARCH_FROM_HZ` up: at each frequency the mean
    smoothed level 300-1,000 Hz below it minus the mean 300-1,000 Hz above it (fewer hertz above
    near the top of the band). A drop of :data:`SHARP_DROP_DB` or more is a brick-wall lowpass;
    the cutoff is then the highest frequency near it whose level is still above the middle of
    the two sides. Without such a drop the cutoff is the highest frequency whose level stays
    within :data:`GRADUAL_RANGE_DB` of the 1-8 kHz level (content that fades out by itself).
    """

    half = size // 2
    if len(power) < half + 1 or sum(power) <= 0:
        return Spectrum(None, None, [], None)
    bin_hz = sample_rate / size
    radius = max(1, int(SMOOTH_HZ / bin_hz))
    prefix_power = [0.0]
    for value in power[: half + 1]:
        prefix_power.append(prefix_power[-1] + value)

    def mean_power(low: int, high: int) -> float:
        low = max(0, low)
        high = min(half, high)
        if high < low:
            return 0.0
        return (prefix_power[high + 1] - prefix_power[low]) / (high - low + 1)

    smooth = [_power_db(mean_power(index - radius, index + radius)) for index in range(half + 1)]
    prefix_db = [0.0]
    for value in smooth:
        prefix_db.append(prefix_db[-1] + value)

    def mean_db(low: int, high: int) -> float:
        low = max(0, low)
        high = min(half, high)
        if high < low:
            return _SILENCE_DB
        return (prefix_db[high + 1] - prefix_db[low]) / (high - low + 1)

    nyquist = sample_rate / 2.0
    reference = _power_db(mean_power(int(1_000 / bin_hz), int(8_000 / bin_hz)))
    near = max(1, int(SHARP_NEAR_HZ / bin_hz))
    far = max(near + 1, int(SHARP_FAR_HZ / bin_hz))
    minimum_above = max(2, int(SHARP_MIN_ABOVE_HZ / bin_hz))
    best_drop = -math.inf
    best_bin: int | None = None
    for index in range(int(SEARCH_FROM_HZ / bin_hz), half - near - minimum_above + 1):
        drop = mean_db(index - far, index - near) - mean_db(index + near, index + far)
        if drop > best_drop:
            best_drop = drop
            best_bin = index
    bands: list[float] = []
    for low_hz in range(10_000, int(nyquist), 1_000):
        low_bin = math.ceil(low_hz / bin_hz)
        high_bin = min(half, math.ceil((low_hz + 1_000) / bin_hz) - 1)
        if high_bin >= low_bin:
            bands.append(round(_power_db(mean_power(low_bin, high_bin)) - reference, 1))
    above_22k: float | None = None
    if sample_rate > 48_000:
        total = prefix_power[half + 1]
        start = min(half + 1, math.ceil(22_050 / bin_hz))
        high_energy = prefix_power[half + 1] - prefix_power[start]
        above_22k = round(_power_db(high_energy / total), 1) if total > 0 else None
    if best_bin is not None and best_drop >= SHARP_DROP_DB:
        middle = (
            mean_db(best_bin - far, best_bin - near) + mean_db(best_bin + near, best_bin + far)
        ) / 2.0
        cutoff_bin = best_bin
        for index in range(min(half, best_bin + near), max(0, best_bin - far) - 1, -1):
            if smooth[index] >= middle:
                cutoff_bin = index
                break
        return Spectrum(round(cutoff_bin * bin_hz, 0), round(best_drop, 1), bands, above_22k)
    floor = reference - GRADUAL_RANGE_DB
    gradual = next((index for index in range(half, 0, -1) if smooth[index] >= floor), None)
    sharpness = None if best_bin is None else round(max(0.0, best_drop), 1)
    return Spectrum(
        None if gradual is None else round(gradual * bin_hz, 0), sharpness, bands, above_22k
    )


# -- one stretch ----------------------------------------------------------------------------------


def measure(
    data: bytes,
    pcm: PcmFormat,
    *,
    at_start: bool = True,
    at_end: bool = True,
    spectrum_limit: int = FFT_FRAMES,
) -> PcmMetrics:
    """Every measurement of one stretch of decoded 16-bit PCM (see the module)."""

    samples = samples_of(data, pcm)
    channels = channels_of(samples, pcm.channels)
    total = min((len(channel) for channel in channels), default=0)
    metrics = PcmMetrics(seconds=round(total / pcm.sample_rate, 3) if pcm.sample_rate else 0.0)
    if total == 0 or pcm.sample_rate <= 0:
        return metrics
    energies = [frame_energies(channel, pcm.sample_rate) for channel in channels]
    measured = [
        dr_blocks(channel, channel_energies, pcm.sample_rate)
        for channel, channel_energies in zip(channels, energies, strict=True)
    ]
    blocks = [item[0] for item in measured]
    extremes = [item[1] for item in measured]
    metrics.dr_blocks = blocks
    metrics.dynamic_range_db = dynamic_range(blocks)
    peak = max(max(high, -low) for high, low in extremes)
    metrics.peak_dbfs = round(_db(peak / FULL_SCALE), 2)
    frame_count = min(len(item) for item in energies)
    if frame_count:
        mean_square = sum(sum(item[:frame_count]) for item in energies) / (
            frame_count * len(energies)
        )
        metrics.rms_dbfs = round(_power_db(mean_square), 2)
    offsets = [channel[::_DC_STRIDE] for channel in channels]
    metrics.dc_offset = round(
        max(abs(sum(part) / len(part)) for part in offsets if part) / FULL_SCALE, 6
    )
    for channel, (high, low) in zip(channels, extremes, strict=True):
        runs, clipped = flat_runs(channel, (high, low))
        metrics.clipped_runs += runs
        metrics.clipped_samples += clipped
    loudest = list(map(max, *energies)) if len(energies) > 1 else list(energies[0])
    levels = [_power_db(value) for value in loudest[:frame_count]]
    shape = completeness(levels, at_start=at_start, at_end=at_end)
    metrics.dropouts = shape.dropouts
    metrics.silent_gaps = shape.silent_gaps
    metrics.longest_gap_seconds = shape.longest_gap_seconds
    metrics.abrupt_start = shape.abrupt_start
    metrics.abrupt_end = shape.abrupt_end
    metrics.stereo_side_db = stereo_side_db(channels)
    size = FFT_SIZE if pcm.sample_rate <= 48_000 else FFT_SIZE * 2
    frames = spectrum_frames(channels, size=size, limit=spectrum_limit)
    metrics.spectrum_frames = len(frames)
    metrics.spectrum_size = size
    metrics.sample_rate = pcm.sample_rate
    if frames:
        metrics.power = power_spectrum(frames, size)
        spectrum = spectrum_shape(metrics.power, pcm.sample_rate, size)
        metrics.cutoff_hz = spectrum.cutoff_hz
        metrics.cutoff_sharpness_db = spectrum.sharpness_db
        metrics.spectrum_db = spectrum.bands_db
        metrics.above_22k_db = spectrum.above_22k_db
    return metrics


def combine(parts: Sequence[PcmMetrics]) -> PcmMetrics:
    """One profile of several windows of one file (the head, the middle and the tail)."""

    if not parts:
        return PcmMetrics()
    if len(parts) == 1:
        return parts[0]
    combined = PcmMetrics(seconds=round(sum(part.seconds for part in parts), 3))
    peaks = [part.peak_dbfs for part in parts if part.peak_dbfs is not None]
    combined.peak_dbfs = max(peaks) if peaks else None
    weighted = [
        (10 ** (part.rms_dbfs / 10), part.seconds) for part in parts if part.rms_dbfs is not None
    ]
    seconds = sum(weight for _value, weight in weighted)
    if seconds > 0:
        combined.rms_dbfs = round(
            _power_db(sum(value * weight for value, weight in weighted) / seconds), 2
        )
    offsets = [part.dc_offset for part in parts if part.dc_offset is not None]
    combined.dc_offset = max(offsets) if offsets else None
    combined.clipped_runs = sum(part.clipped_runs for part in parts)
    combined.clipped_samples = sum(part.clipped_samples for part in parts)
    blocks: list[list[tuple[float, float]]] = []
    for part in parts:
        for index, channel in enumerate(part.dr_blocks):
            while len(blocks) <= index:
                blocks.append([])
            blocks[index].extend(channel)
    combined.dr_blocks = blocks
    combined.dynamic_range_db = dynamic_range(blocks)
    combined.dropouts = sum(part.dropouts for part in parts)
    combined.silent_gaps = sum(part.silent_gaps for part in parts)
    combined.longest_gap_seconds = max(part.longest_gap_seconds for part in parts)
    combined.abrupt_start = parts[0].abrupt_start
    combined.abrupt_end = parts[-1].abrupt_end
    sides = [part.stereo_side_db for part in parts if part.stereo_side_db is not None]
    combined.stereo_side_db = max(sides) if sides else None
    # One spectrum of every window's frames (a window of a quiet passage alone can mislead).
    spectral = [part for part in parts if part.power and part.spectrum_frames]
    combined.spectrum_frames = sum(part.spectrum_frames for part in spectral)
    if spectral:
        size = spectral[0].spectrum_size
        rate = spectral[0].sample_rate
        same = [part for part in spectral if part.spectrum_size == size and len(part.power)]
        frames = sum(part.spectrum_frames for part in same)
        power = [
            sum(part.power[index] * part.spectrum_frames for part in same) / frames
            for index in range(len(same[0].power))
        ]
        spectrum = spectrum_shape(power, rate, size)
        combined.power = power
        combined.spectrum_size = size
        combined.sample_rate = rate
        combined.cutoff_hz = spectrum.cutoff_hz
        combined.cutoff_sharpness_db = spectrum.sharpness_db
        combined.spectrum_db = spectrum.bands_db
        combined.above_22k_db = spectrum.above_22k_db
    return combined


__all__ = [
    "CLIP_RUN",
    "FFT_FRAMES",
    "FFT_SIZE",
    "MONO_SIDE_DB",
    "Completeness",
    "PcmFormat",
    "PcmMetrics",
    "Spectrum",
    "channels_of",
    "combine",
    "completeness",
    "dr_blocks",
    "dynamic_range",
    "flat_runs",
    "frame_energies",
    "measure",
    "pcm16",
    "power_spectrum",
    "samples_of",
    "spectrum_frames",
    "spectrum_shape",
    "stereo_side_db",
]
