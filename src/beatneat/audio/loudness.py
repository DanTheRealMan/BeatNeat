"""Full-input EBU R128 measurement for ReplayGain track and album tags."""

from __future__ import annotations

import math
import re
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Final

from beatneat.audio.quality_analysis import (
    AnalysisCancelled,
    _base_command,
    _Run,
    _run,
    _timeout,
)

# EBU R128 uses overlapping 400 ms windows advanced every 100 ms. FFmpeg emits one
# 400 ms momentary reading per interval with 0.001 LU precision. Count each distinct
# reading instead of retaining a list that grows with the length of the file.
_ABSOLUTE_GATE: Final = -70_000
_RELATIVE_GATE_RATIO: Final = 0.1
_FRAME = re.compile(rb"^frame:\s*([0-9]{1,10})\s+pts:")
_MOMENTARY: Final = b"lavfi.r128.M="
_NOT_NUMBERS = re.compile(r"Number of NaNs:\s+(\d+(?:\.\d+)?)")
_RMS: Final = b"lavfi.astats.Overall.RMS_level="
_SAMPLES = re.compile(rb"lavfi\.astats\.Overall\.Number_of_samples=([0-9]{1,8})(?:\.0+)?")
_SAMPLE_PEAK = re.compile(r"Peak level dB:\s+(-?\d+(?:\.\d+)?|-inf)")
# Change only the clock after measuring loudness. This forces the same four
# interpolation phases even at 96/192 kHz. Flush the sinc kernel with silence.
PEAK_CLOCK: Final = "asetrate=48000,apad=pad_len=9600"
INTERPOLATE: Final = "aresample=192000:filter_size=96:cutoff=1:osf=dblp"


@dataclass(frozen=True, slots=True)
class LoudnessMeasurement:
    """Momentary loudness histogram in thousandths of a LUFS and a linear peak amplitude."""

    blocks: tuple[tuple[int, int], ...]
    peak: float

    @property
    def integrated_lufs(self) -> float:
        return self.after_gain(0)

    def after_gain(self, gain_db: float) -> float:
        """Apply both gates to the blocks audible at this gain."""
        energies = [
            (10 ** (lufs / 10_000), count)
            for lufs, count in self.blocks
            if lufs + 1000 * gain_db >= _ABSOLUTE_GATE
        ]
        if not energies:
            raise ValueError("The audio has no measurable loudness above the EBU R128 gate.")
        mean = sum(energy * count for energy, count in energies) / sum(
            count for _, count in energies
        )
        threshold = mean * _RELATIVE_GATE_RATIO
        gated = [(energy, count) for energy, count in energies if energy > threshold]
        return gain_db + 10 * math.log10(
            sum(energy * count for energy, count in gated) / sum(count for _, count in gated)
        )


def combine_loudness(tracks: Iterable[LoudnessMeasurement]) -> LoudnessMeasurement:
    """Combine complete track block counts and apply one relative gate to the album."""
    blocks: Counter[int] = Counter()
    peak = 0.0
    for track in tracks:
        blocks.update(dict(track.blocks))
        peak = max(peak, track.peak)
    return LoudnessMeasurement(tuple(sorted(blocks.items())), peak)


class R128Meter:
    """A second FFmpeg output that can share the decoder with verification."""

    def __init__(self, true_peak: bool) -> None:
        self._true_peak = true_peak
        self._remainder = b""
        self._frame = -1
        self._frames = 0
        self._silent_intervals = 0
        self._rms_frame = -1
        self._interval_samples = 0
        self._samples: int | None = None
        self._needs_silence = False
        self._invalid = False
        self.blocks: Counter[int] = Counter()

    def output(self, fd: int) -> list[str]:
        stats = "astats=measure_perchannel=none:measure_overall=Peak_level+Number_of_NaNs"
        loudness = "ebur128=metadata=1:framelog=verbose"
        metadata = rf"ametadata=mode=print:file='pipe\:{fd}':direct=1"
        # FFmpeg 8.1 can report NaN after subtracting the last sound from its
        # rolling sum. Independently check each 100 ms interval for digital silence.
        silence = (
            "astats=metadata=1:reset=1:measure_perchannel=none:"
            "measure_overall=RMS_level+Number_of_samples"
        )
        filters = f"{stats},{loudness},{silence},{metadata}"
        if self._true_peak:
            filters += f",{PEAK_CLOCK},{INTERPOLATE},{stats}"
        return ["-map", "0:a:0", "-af", filters, "-f", "null", "-"]

    def feed(self, chunk: bytes) -> None:
        *lines, self._remainder = (self._remainder + chunk).split(b"\n")
        for line in lines:
            line = line.rstrip(b"\r")
            frame = _FRAME.match(line)
            if frame is not None:
                self._finish_interval()
                self._samples = None
                number = int(frame[1])
                self._invalid |= number != self._frame + 1
                self._frame = number
            elif line.startswith(_MOMENTARY):
                self._read_window(line[len(_MOMENTARY) :])
            elif line.startswith(_RMS):
                self._invalid |= self._rms_frame == self._frame
                self._rms_frame = self._frame
                self._silent_intervals = self._silent_intervals + 1 if line == _RMS + b"-inf" else 0
            elif match := _SAMPLES.fullmatch(line):
                self._invalid |= self._samples is not None
                self._samples = int(match[1])
                if self._frame == 0:
                    self._interval_samples = self._samples

    def _finish_interval(self) -> None:
        if self._rms_frame != self._frame:
            self._silent_intervals = 0
        if self._needs_silence:
            self._invalid |= self._silent_intervals < 4
            self._needs_silence = False

    def _read_window(self, value: bytes) -> None:
        try:
            self._needs_silence = value in {b"nan", b"-nan", b"-inf"}
            reading = -120_000 if self._needs_silence else round(float(value) * 1000)
            if self._frame != self._frames or not -1_000_000 <= reading <= 100_000:
                raise ValueError
        except (ValueError, OverflowError):
            self._invalid = True
            return
        self._frames += 1
        # Finite quiet blocks can become audible after gain. Digital silence never can.
        if self._frames >= 4 and reading > -120_000:
            self.blocks[reading] += 1

    def result(self, run: _Run) -> LoudnessMeasurement:
        if run.cancelled:
            raise AnalysisCancelled("Cancelled while measuring loudness.")
        if run.timed_out:
            raise ValueError("FFmpeg did not finish measuring loudness in time.")
        self._finish_interval()
        # astats also labels a final fraction of an interval. EBU emits no
        # reading for it. It still contributes to the full-stream peak.
        partial = (
            self._frames == self._frame
            and self._samples is not None
            and 0 < self._samples < self._interval_samples
        )
        # Invalid samples can spoil the interval readings as well. Report the cause first.
        if any(float(count) for count in _NOT_NUMBERS.findall("\n".join(run.tail))):
            raise ValueError("Some samples of this song are not numbers.")
        if self._invalid or (self._frames != self._frame + 1 and not partial):
            raise ValueError("FFmpeg returned an invalid loudness measurement stream.")
        if run.returncode != 0 or run.errors:
            raise ValueError("FFmpeg could not decode the full audio stream without errors.")
        readings = _SAMPLE_PEAK.findall("\n".join(run.tail))
        if len(readings) < (2 if self._true_peak else 1):
            raise ValueError("FFmpeg did not return a usable peak measurement.")
        peak = 10 ** (max(map(float, readings)) / 20)
        if not any(level >= _ABSOLUTE_GATE for level in self.blocks):
            self.blocks.clear()
        if self.blocks and (not math.isfinite(peak) or peak <= 0):
            raise ValueError("FFmpeg did not return a usable peak measurement.")
        return LoudnessMeasurement(tuple(sorted(self.blocks.items())), peak)


# Raw block histograms are transient. The bound covers long tracks without letting one
# library-wide decode accumulate a histogram for every track. Exact file hashes key reuse.
type _MeterKey = tuple[str, str, bool, int | None, int | None]
_CACHE_LOCK = Lock()
_CACHE: OrderedDict[_MeterKey, LoudnessMeasurement] = OrderedDict()
_CACHE_TRACKS: Final = 256
_CACHE_BLOCKS: Final = 256_000


def _memo_key(sha256: str, ffmpeg: str, true_peak: bool) -> _MeterKey:
    try:
        executable = Path(ffmpeg).stat()
    except OSError:
        return sha256, ffmpeg, true_peak, None, None
    return sha256, ffmpeg, true_peak, executable.st_size, executable.st_mtime_ns


def reused_loudness(sha256: str, ffmpeg: str, true_peak: bool) -> LoudnessMeasurement | None:
    key = _memo_key(sha256, ffmpeg, true_peak)
    with _CACHE_LOCK:
        measured = _CACHE.get(key)
        if measured is not None:
            _CACHE.move_to_end(key)
        return measured


def remember_loudness(
    sha256: str, ffmpeg: str, true_peak: bool, measured: LoudnessMeasurement
) -> None:
    if len(measured.blocks) > _CACHE_BLOCKS:
        return
    key = _memo_key(sha256, ffmpeg, true_peak)
    with _CACHE_LOCK:
        _CACHE[key] = measured
        _CACHE.move_to_end(key)
        blocks = sum(len(value.blocks) for value in _CACHE.values())
        while len(_CACHE) > _CACHE_TRACKS or blocks > _CACHE_BLOCKS:
            _, expired = _CACHE.popitem(last=False)
            blocks -= len(expired.blocks)


def measure_loudness(
    path: Path,
    *,
    ffmpeg: str,
    true_peak: bool,
    is_cancelled: Callable[[], bool] | None = None,
) -> LoudnessMeasurement:
    """Decode one local audio stream through the existing bounded FFmpeg runner."""
    command = [*_base_command(ffmpeg), "-filter_threads", "1", "-xerror"]
    scanner = R128Meter(true_peak)
    command += ["-protocol_whitelist", "file,pipe", "-threads", "1", "-i", str(path)]
    command += scanner.output(1)
    run = _run(
        command,
        timeout=_timeout(path, None),
        max_stdout=0,
        is_cancelled=is_cancelled,
        on_stdout=scanner.feed,
    )
    return scanner.result(run)
