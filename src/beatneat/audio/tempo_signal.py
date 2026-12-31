"""Estimate tempo and key from bounded local audio decodes.

Tempo uses the recurring lag of spectral onsets (Ellis, 2007, doi:10.1080/09298210701653344).
Key compares an opening chroma histogram with the Krumhansl-Kessler tonal profiles
(1982, doi:10.1037/0033-295X.89.4.334). Both measurements can abstain independently.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import cache
from hashlib import sha256
from importlib import import_module
from itertools import combinations
from pathlib import Path
from statistics import median
from threading import Event
from typing import TYPE_CHECKING, Final, Literal

from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    LosslessCodecError,
    StreamingRunner,
    run_streaming,
)
from beatneat.audio.measurement_windows import (
    DECODER_NOTE,
    DecodeCancelled,
    DecoderWindow,
    WindowSource,
    read_window,
)
from beatneat.domain.usual_tempo import usual_tempo

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

SAMPLE_RATE: Final = 11_025
MAX_DECODE_SECONDS: Final = 45
VOTE_WINDOW_SECONDS: Final = 15
_DECODE_TIMEOUT_SECONDS: Final = 30.0
_MAX_WINDOWS: Final = 3
_BPM_TOLERANCE: Final = 0.03
_SINGLE_BPM_CORRELATION: Final = 0.50
_RELATIVE_KEY_MARGIN: Final = 0.10
_TEMPO_WINDOW: Final = 512
_TEMPO_HOP: Final = 110
_TEMPO_BPM_RANGE: Final = (55, 210)
_KEY_WINDOW: Final = 4_096
_KEY_HOP: Final = 2_048
_KEY_FFT_SIZE: Final = 8_192
_KEY_OPENING_SECONDS: Final = 12
_KEY_FREQ_RANGE: Final = (65, 2_000)
_PITCH_NAMES: Final = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_MAJOR_PROFILE: Final = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR_PROFILE: Final = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
_SILENCE_POWER: Final = 1e-6  # -60 dBFS

type MeasurementStatus = Literal[
    "measured", "insufficient_signal", "unavailable", "decode_failed", "cancelled"
]


@dataclass(frozen=True, slots=True)
class TempoKeyMeasurement:
    """Either value can be absent. The digests cover the successfully decoded windows."""

    status: MeasurementStatus
    bpm: float | None = None
    initial_key: str | None = None
    analysed_seconds: float = 0.0
    pcm_sha256: tuple[str, ...] = ()
    windows_read: int = 0
    bpm_agreements: int = 0
    key_agreements: int = 0
    bpm_confidence: Literal["lower", "supported"] | None = None
    windows_failed: int = 0
    failure_kind: Literal["no_audio"] | None = None
    decoder_windows: tuple[DecoderWindow, ...] = ()
    decoder_note: str | None = None


@dataclass(frozen=True, slots=True)
class TempoWindow:
    start_seconds: float
    seconds: int
    key_seconds: int


@dataclass(frozen=True, slots=True)
class _Pulse:
    bpm: float
    strength: float


@dataclass(frozen=True, slots=True)
class _Key:
    name: str
    clarity: float


@dataclass(frozen=True, slots=True)
class _WindowEvidence:
    status: MeasurementStatus
    pulse: _Pulse | None = None
    key: _Key | None = None
    seconds: float = 0.0
    pcm_sha256: str = ""
    window: DecoderWindow | None = None


def analysis_available() -> bool:
    """Check the optional numeric runtime before starting a counted measurement."""
    try:
        import_module("numpy")
    except (ImportError, OSError):
        return False
    return True


def tempo_windows(duration_seconds: float | None) -> tuple[TempoWindow, ...]:
    """Plan the opening and up to two more non-overlapping windows."""
    if duration_seconds is None or not math.isfinite(duration_seconds) or duration_seconds <= 0:
        return (TempoWindow(0.0, MAX_DECODE_SECONDS, _KEY_OPENING_SECONDS),)
    count = min(_MAX_WINDOWS, max(1, math.floor(duration_seconds / VOTE_WINDOW_SECONDS)))
    return tuple(
        TempoWindow(
            round(duration_seconds * (index / count), 3), VOTE_WINDOW_SECONDS, VOTE_WINDOW_SECONDS
        )
        for index in range(count)
    )


def analyse_file(
    path: Path,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
    duration_seconds: float | None = None,
) -> TempoKeyMeasurement:
    """Measure the planned audio windows and keep the estimates they support."""
    if is_cancelled is not None and is_cancelled():
        return TempoKeyMeasurement("cancelled")
    if not analysis_available():
        return TempoKeyMeasurement("unavailable")
    windows = tempo_windows(duration_seconds)
    together = getattr(runner, "read_three_windows", None)
    if len(windows) == 3 and callable(together):
        try:
            pcm_group = together(
                tuple(window.start_seconds for window in windows), is_cancelled=is_cancelled
            )
        except DecodeCancelled:
            return TempoKeyMeasurement("cancelled")
        if pcm_group is not None:
            return _clean_votes(pcm_group, windows, is_cancelled)
    evidence = []
    places: list[DecoderWindow] = []
    source = WindowSource(path)
    pending: Future[_WindowEvidence] | None = None
    stop = Event()
    # Keep all file access and the sole decoder on this thread. While it seeks,
    # one worker can analyse the previous PCM buffer. It never sees a path, a
    # stream or the caller's cancellation callback.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="tempo") as worker:
        try:
            for index, window in enumerate(windows):
                try:
                    pcm, place = _decode_window(
                        source,
                        ffmpeg=ffmpeg,
                        runner=runner,
                        is_cancelled=is_cancelled,
                        window=window,
                        duration=duration_seconds,
                    )
                except DecodeCancelled:
                    return TempoKeyMeasurement("cancelled")
                except (OSError, LosslessCodecError):
                    return TempoKeyMeasurement("unavailable")
                places.append(place)
                if place.no_audio and window.start_seconds == 0:
                    return TempoKeyMeasurement(
                        "decode_failed", failure_kind="no_audio", decoder_windows=tuple(places)
                    )
                if pending is not None:
                    evidence.append(pending.result())
                    pending = None
                if not place.accepted and not place.key_accepted:
                    continue
                if index + 1 < len(windows):
                    pending = worker.submit(_analyse_window, pcm, window, place, stop.is_set)
                else:
                    last = _analyse_window(pcm, window, place, is_cancelled)
                    if last.status == "cancelled":
                        return TempoKeyMeasurement("cancelled")
                    evidence.append(last)
        finally:
            # Also stop and join pending analysis if a seek fails or is cancelled.
            stop.set()
    if not evidence or sum(place.error_lines for place in places) > 3:
        return TempoKeyMeasurement("decode_failed", decoder_windows=tuple(places))
    result = _vote(evidence, planned=len(windows))
    return replace(
        result,
        decoder_windows=tuple(places),
        decoder_note=DECODER_NOTE
        if any(
            place.skipped
            and not (
                path.suffix.casefold() == ".mp3"
                and place.accepted
                and not place.forced_mp3
                and not place.error_lines
                and not place.interrupted
                and not place.timed_out
                and 0 < place.requested_samples - place.received_samples <= SAMPLE_RATE * 0.08
            )
            for place in places
        )
        else None,
    )


def _clean_votes(
    pcm: bytearray, windows: tuple[TempoWindow, ...], is_cancelled: Callable[[], bool] | None
) -> TempoKeyMeasurement:
    """A complete error-free read has one exact-length block per ordinary window."""
    count = SAMPLE_RATE * VOTE_WINDOW_SECONDS
    size = count * 2
    if len(pcm) != len(windows) * size:
        raise LosslessCodecError("The combined tempo windows were incomplete.")
    readings = []
    places = []
    for index, window in enumerate(windows):
        if is_cancelled is not None and is_cancelled():
            return TempoKeyMeasurement("cancelled")
        place = DecoderWindow(window.start_seconds, count, count, 1.0, 0, True, True)
        reading = _analyse_window(
            pcm[index * size : (index + 1) * size], window, place, is_cancelled
        )
        if reading.status == "cancelled":
            return TempoKeyMeasurement("cancelled")
        readings.append(reading)
        places.append(place)
    return replace(_vote(readings, planned=len(windows)), decoder_windows=tuple(places))


def _decode_window(
    source: WindowSource,
    *,
    ffmpeg: str,
    runner: StreamingRunner,
    is_cancelled: Callable[[], bool] | None,
    window: TempoWindow,
    duration: float | None,
) -> tuple[bytearray, DecoderWindow]:
    """Decode one bounded window from the first audio stream."""
    requested = SAMPLE_RATE * window.seconds
    unknown = duration is None or not math.isfinite(duration) or duration <= 0
    if duration is not None and not unknown:
        requested = max(
            1, round(SAMPLE_RATE * min(window.seconds, duration - window.start_seconds))
        )
    seek = ["-ss", f"{window.start_seconds:.3f}"] if window.start_seconds else []
    command = [
        ffmpeg.strip() or "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        *seek,
        "-i",
        str(source.path.absolute()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-t",
        str(window.seconds),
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
    return read_window(
        source,
        command,
        runner=runner,
        timeout=_DECODE_TIMEOUT_SECONDS,
        is_cancelled=is_cancelled,
        start=window.start_seconds,
        requested=requested,
        width=2,
        max_samples=SAMPLE_RATE * window.seconds,
        error_limit=3 if window.seconds == MAX_DECODE_SECONDS else 1,
        key_samples=window.key_seconds * SAMPLE_RATE,
        unknown_end=unknown,
    )


def _analyse_window(
    pcm: bytearray,
    window: TempoWindow,
    place: DecoderWindow,
    is_cancelled: Callable[[], bool] | None,
) -> _WindowEvidence:
    reading = _analyse_pcm(pcm, key_seconds=window.key_seconds, is_cancelled=is_cancelled)
    return replace(
        reading,
        pulse=reading.pulse if place.accepted else None,
        key=reading.key if place.key_accepted else None,
        window=place,
    )


def _analyse_pcm(
    pcm: bytes | bytearray, *, key_seconds: int, is_cancelled: Callable[[], bool] | None
) -> _WindowEvidence:
    import numpy as np

    digest = sha256(pcm).hexdigest()
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    samples *= np.float32(1 / 32_768)
    seconds = round(len(samples) / SAMPLE_RATE, 3)
    audible = float(np.mean(np.square(samples))) >= _SILENCE_POWER
    pulse = _estimate_bpm(samples) if audible else None
    if is_cancelled is not None and is_cancelled():
        return _WindowEvidence("cancelled")
    key = _estimate_initial_key(samples, seconds=key_seconds) if audible else None
    if is_cancelled is not None and is_cancelled():
        return _WindowEvidence("cancelled")
    return _WindowEvidence(
        "measured" if pulse is not None or key is not None else "insufficient_signal",
        pulse=pulse,
        key=key,
        seconds=seconds,
        pcm_sha256=digest,
    )


def _vote(evidence: list[_WindowEvidence], *, planned: int) -> TempoKeyMeasurement:
    bpm, bpm_agreements = _vote_bpm([item.pulse for item in evidence if item.pulse is not None])
    bpm = None if bpm is None else usual_tempo(bpm)
    key, key_agreements = _vote_key(
        [item.key for item in evidence if item.key is not None], planned
    )
    if len(evidence) == 1 and evidence[0].seconds < 10:
        key, key_agreements = None, 0
    confidence: Literal["lower", "supported"] | None = None
    if bpm_agreements:
        confidence = "lower" if bpm_agreements == 1 else "supported"
    return TempoKeyMeasurement(
        "measured" if bpm is not None or key is not None else "insufficient_signal",
        bpm=bpm,
        initial_key=key,
        analysed_seconds=round(sum(item.seconds for item in evidence), 3),
        pcm_sha256=tuple(item.pcm_sha256 for item in evidence),
        windows_read=len(evidence),
        bpm_agreements=bpm_agreements,
        key_agreements=key_agreements,
        bpm_confidence=confidence,
        windows_failed=planned - len(evidence),
    )


def _close_tempo(first: float, second: float) -> bool:
    return abs(first - second) <= _BPM_TOLERANCE * min(first, second)


def _same_beat(first: float, second: float) -> bool:
    low, high = sorted((first, second))
    return _close_tempo(low, high) or _close_tempo(2 * low, high)


def _in_octave(value: float, anchor: float) -> float:
    if _close_tempo(value, anchor):
        return value
    return value / 2 if value > anchor else value * 2


def _vote_bpm(votes: list[_Pulse]) -> tuple[float | None, int]:
    if len(votes) == 1 and votes[0].strength >= _SINGLE_BPM_CORRELATION:
        return votes[0].bpm, 1
    for count in range(len(votes), 1, -1):
        groups = [
            group
            for group in combinations(votes, count)
            if all(_same_beat(first.bpm, second.bpm) for first, second in combinations(group, 2))
        ]
        if len(groups) > 1:
            return None, 0
        if groups:
            (group,) = groups
            # Prefer the octave with most direct estimates. An equal count keeps the earliest.
            anchor = max(
                group,
                key=lambda item: sum(_close_tempo(item.bpm, other.bpm) for other in group),
            ).bpm
            return round(median(_in_octave(item.bpm, anchor) for item in group), 1), count
    return None, 0


def _relative_key(name: str) -> str:
    tonic, mode = name.split()
    pitch = _PITCH_NAMES.index(tonic)
    if mode == "major":
        return f"{_PITCH_NAMES[(pitch + 9) % 12]} minor"
    return f"{_PITCH_NAMES[(pitch + 3) % 12]} major"


def _vote_key(votes: list[_Key], planned: int) -> tuple[str | None, int]:
    if not votes:
        return None, 0
    by_name: dict[str, list[float]] = {}
    for vote in votes:
        by_name.setdefault(vote.name, []).append(vote.clarity)
    weights = {name: sum(clarities) for name, clarities in by_name.items()}
    winner = max(weights, key=weights.__getitem__)
    count = len(by_name[winner])
    weight = weights[winner]
    if count <= planned // 2 or 2 * weight <= sum(weights.values()):
        return None, 0
    relative = weights.get(_relative_key(winner), 0.0)
    # The relative key shares a pitch collection. A narrow win over it is inconclusive.
    if weight - relative <= _RELATIVE_KEY_MARGIN * (weight + relative):
        return None, 0
    return winner, count


@cache
def _hann(size: int) -> NDArray[np.float32]:
    import numpy as np

    return np.hanning(size).astype(np.float32)


def pulse_and_key(samples: NDArray[np.float32]) -> tuple[float | None, str | None]:
    """The tempo and the key of one stretch at :data:`SAMPLE_RATE`, each None when unclear."""
    if len(samples) < 2 * SAMPLE_RATE:
        return None, None
    pulse = _estimate_bpm(samples)
    key = _estimate_initial_key(samples, seconds=MAX_DECODE_SECONDS)
    return None if pulse is None else pulse.bpm, None if key is None else key.name


def _estimate_bpm(samples: NDArray[np.float32]) -> _Pulse | None:
    import numpy as np

    if len(samples) < 8 * SAMPLE_RATE:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(samples, _TEMPO_WINDOW)[::_TEMPO_HOP]
    spectrum = np.log1p(np.abs(np.fft.rfft(frames * _hann(_TEMPO_WINDOW), axis=1)))
    onsets = np.maximum(0, np.diff(spectrum, axis=0)).sum(axis=1)
    if float(onsets.max()) < 0.02 * float(spectrum.sum(axis=1).mean()):
        return None
    onsets = np.maximum(0, onsets - np.median(onsets))
    onsets -= onsets.mean()

    # Zero padding makes this a linear autocorrelation, with no wraparound at the track boundary.
    fft_size = 1 << (2 * len(onsets) - 1).bit_length()
    lags = np.fft.irfft(np.square(np.abs(np.fft.rfft(onsets, n=fft_size))))
    if lags[0] <= 0:
        return None
    correlation = np.convolve(lags / lags[0], (0.25, 0.5, 0.25), mode="same")
    steps_per_minute = 60 * SAMPLE_RATE / _TEMPO_HOP
    slow, fast = _TEMPO_BPM_RANGE
    peaks = [
        lag
        for lag in range(
            math.ceil(steps_per_minute / fast), math.floor(steps_per_minute / slow) + 1
        )
        if correlation[lag] > correlation[lag - 1] and correlation[lag] >= correlation[lag + 1]
    ]
    if not peaks:
        return None
    strongest = max(peaks, key=lambda lag: float(correlation[lag]))
    strength = float(correlation[strongest])
    if strength < 0.30:
        return None
    for lag in peaks:
        if correlation[lag] >= 0.86 * strength and not _same_pulse(lag, strongest):
            return None
    # Recurring equivalent peaks are expected. Prefer the first nearly equal recurrence.
    lag = next(lag for lag in peaks if correlation[lag] >= 0.93 * strength)
    if max(correlation[2 * lag - 2 : 2 * lag + 3]) < 0.20:
        return None
    left, middle, right = map(float, correlation[lag - 1 : lag + 2])
    refined = lag + 0.5 * (left - right) / (left - 2 * middle + right)
    return _Pulse(round(steps_per_minute / refined, 1), strength)


def _same_pulse(first: int, second: int) -> bool:
    shorter, longer = sorted((first, second))
    multiple = round(longer / shorter)
    return abs(longer - shorter * multiple) <= max(2, 0.025 * longer)


def _estimate_initial_key(samples: NDArray[np.float32], *, seconds: int) -> _Key | None:
    import numpy as np

    # Use the first tonal evidence inside this window, starting at its first audible block.
    block_size = SAMPLE_RATE // 4
    blocks = samples[: len(samples) // block_size * block_size].reshape(-1, block_size)
    active = np.flatnonzero(np.square(blocks).mean(axis=1) >= _SILENCE_POWER)
    if not len(active):
        return None
    start = int(active[0]) * block_size
    opening = samples[start : start + SAMPLE_RATE * seconds]
    if len(opening) < 2 * SAMPLE_RATE:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(opening, _KEY_WINDOW)[::_KEY_HOP]
    frames = frames[np.square(frames).mean(axis=1) >= _SILENCE_POWER]
    if len(frames) < 8:
        return None
    spectrum = np.abs(np.fft.rfft(frames * _hann(_KEY_WINDOW), n=_KEY_FFT_SIZE, axis=1))
    hz_per_bin = SAMPLE_RATE / _KEY_FFT_SIZE
    first = math.ceil(_KEY_FREQ_RANGE[0] / hz_per_bin)
    last = math.floor(_KEY_FREQ_RANGE[1] / hz_per_bin)
    chroma = np.zeros(12, dtype=np.float64)
    tonal_frames = 0
    for row in spectrum:
        band = row[first - 1 : last + 2]
        if np.square(band).sum() < 0.08 * np.square(row).sum():
            continue
        evidence = _frame_chroma(band, first - 1, hz_per_bin)
        if evidence is not None:
            chroma += evidence
            tonal_frames += 1
    if tonal_frames < 8 or np.count_nonzero(chroma >= 0.15 * chroma.max()) < 3:
        return None
    centered = chroma - chroma.mean()
    length = float(np.sqrt(np.square(centered).sum()))
    if length < 0.16 * float(chroma.sum()):
        return None
    scores = (_key_profiles() * (centered / length)).sum(axis=1)
    runner_up, best = np.argsort(scores)[-2:]
    score = float(scores[best])
    gap = score - float(scores[runner_up])
    if score < 0.65 or gap < 0.08:
        return None
    profile, pitch = divmod(int(best), 12)
    mode = "major" if profile == 0 else "minor"
    return _Key(f"{_PITCH_NAMES[pitch]} {mode}", score * gap)


def _frame_chroma(
    magnitudes: NDArray[np.float32], first: int, hz_per_bin: float
) -> NDArray[np.float64] | None:
    import numpy as np

    center = magnitudes[1:-1]
    peaks = (
        np.flatnonzero(
            (center > magnitudes[:-2])
            & (center >= magnitudes[2:])
            & (center >= 0.08 * center.max())
        )
        + 1
    )
    if not 1 <= len(peaks) <= 24:
        return None
    power = np.square(magnitudes)
    if power[peaks].sum() < 0.20 * power.sum():
        return None
    left = np.log(np.maximum(magnitudes[peaks - 1], 1e-12))
    middle = np.log(magnitudes[peaks])
    right = np.log(np.maximum(magnitudes[peaks + 1], 1e-12))
    curvature = 2 * middle - left - right
    offset = np.divide(
        0.5 * (right - left), curvature, out=np.zeros_like(middle), where=curvature > 0
    )
    frequency = (first + peaks + offset) * hz_per_bin
    midi = 69 + 12 * np.log2(frequency / 440)
    closest = np.rint(midi)
    tuned = np.abs(midi - closest) <= 0.40
    pitch_classes = closest[tuned].astype(np.intp) % 12
    weights = magnitudes[peaks[tuned]] / np.sqrt(frequency[tuned])
    if not len(weights):
        return None
    # Each frame votes equally, keeping loud transients from drowning out quiet harmony.
    return np.bincount(pitch_classes, weights=weights / weights.sum(), minlength=12)


@cache
def _key_profiles() -> NDArray[np.float64]:
    import numpy as np

    profiles = np.stack(
        [
            np.roll(np.asarray(profile, dtype=np.float64), pitch)
            for profile in (_MAJOR_PROFILE, _MINOR_PROFILE)
            for pitch in range(12)
        ]
    )
    profiles -= profiles.mean(axis=1, keepdims=True)
    return profiles / np.sqrt(np.square(profiles).sum(axis=1, keepdims=True))
