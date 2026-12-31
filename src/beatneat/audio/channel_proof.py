"""Continuous, per-speaker evidence from the unfiltered song and the finished stage.

Keep 2 ms power and peak windows, plus signed averages at 4 kHz for phase, timing
and gain. Every sample contributes. Memory depends on duration, not sample rate.
An average of 0.25 ms is 0 for a tone of 4, 8, 12 or 16 kHz. So 1,000 points a second,
at uneven times, keep the phase of such a song.
NumPy accelerates the reductions when installed. The basic install uses the same
windows, comparisons and units. There is no intermediate PCM file.
"""

from __future__ import annotations

import math
from array import array
from importlib import import_module
from typing import Any

from beatneat.audio.song_level import AAC_ROOM, POOR_ROOM, LevelRoom, _fault_at

try:
    _np: Any = import_module("numpy")
except ImportError:
    _np = None

_WINDOWS = 500
_PARTS = 8
_RATE = _WINDOWS * _PARTS
# FFmpeg 9.1 names 529 samples too few as the run-in of an MP3 below 32 kHz (4.4 does not).
# Every player then starts with that much silence. The song behind it is whole.
MP3_LEAD_SAMPLES = 529
MP3_LEAD_BELOW_HZ = 32_000
# FFmpeg 9.1 leaves the last short block of some Ogg Vorbis files out: 128 samples, or 256 below
# 32 kHz.
_VORBIS_TAIL_SAMPLES = 256
# Its own way with 5.1: the bass speaker gets up to twice the power (measured from 20 to 200 Hz at
# every quality), with the same wave. The other speakers, and 6.1 and 7.1, keep their level.
_VORBIS_BASS = 2.1
_POINTS = 1000
# No tone returns to the same phase at each of these times. They are the same for every rate.
_TIMES = [(k + 0.9 * (k * 0.6180339887498949 % 1)) / _POINTS for k in range(_POINTS)]
_POINT_SECONDS = 1 / 24_000
# A song with less of its power than this in the averages is judged by its points too, and with
# hardly any only by them.
_WAVE_SHARE = 0.1
_HARDLY_ANY = 0.01
_NONE = 0.001
# Quieter than this is silence for a lossy encoder. In a good copy it never gets louder than that.
_SILENCE = 1e-7
_SOUND = 1e-5
# A good copy reaches 0.95 and more, with few kilobits a little less. Another sound stays near 0.
_SAME_WAVE = 0.8
_SAME_POOR_WAVE = 0.65


def extremes(floats: bytes) -> tuple[float, float]:
    """The lowest and the highest of some 32-bit floats."""

    if _np is not None:
        samples = _np.frombuffer(floats, "<f4")
        return float(samples.min()), float(samples.max())
    values = memoryview(floats).cast("f")
    return min(values), max(values)


class _Speaker:
    def __init__(self) -> None:
        self.wave = array("f")
        self.points = array("f")
        self.power = array("f")
        self.peaks = array("f")
        self.jumps = array("f")
        self.last = 0.0


class ChannelProof:
    def __init__(
        self,
        channels: int,
        rate: int,
        lowest: int,
        *,
        ceiling: float | None = None,
        run_in: int = 0,
    ) -> None:
        """``run_in``: so many samples of each speaker at the start are not the song's."""

        self._skip = run_in * channels * 4
        self.speakers = [_Speaker() for _ in range(channels)]
        self.rate = rate
        self.lowest = lowest
        self._ceiling = ceiling
        # At least one sample of the lower rate, so both files show the same.
        self._point = max(_POINT_SECONDS, 1 / lowest)
        self._second = rate * channels * 4
        self._rest = bytearray()
        self.frames = 0
        self._overflow = False

    def feed(self, chunk: bytes) -> None:
        if self._skip:
            skipped = min(self._skip, len(chunk))
            self._skip -= skipped
            chunk = chunk[skipped:]
        self._rest.extend(chunk)
        while len(self._rest) >= self._second:
            self._read(self._rest[: self._second])
            del self._rest[: self._second]

    def finish(self) -> ChannelProof:
        if self._rest:
            self._read(self._rest)
            self._rest = bytearray()
        return self

    def overflows(self) -> bool:
        return self.finish()._overflow

    def _read(self, data: bytearray) -> None:
        channels = len(self.speakers)
        frames = len(data) // (channels * 4)
        self.frames += frames
        if not frames:
            return
        floating = self._ceiling is not None
        if _np is None:
            self._basic(data, frames)
            return
        np = _np
        samples = np.frombuffer(data, "<f4" if floating else "<i4").reshape(-1, channels)
        if self._ceiling is not None:
            if not (-self._ceiling <= samples.min() and samples.max() < self._ceiling):
                self._overflow = True
        else:
            samples = samples.astype("f") * (1.0 / 2**31)
        count = math.ceil(frames * _RATE / self.rate)
        starts = np.arange(count) * self.rate // _RATE
        edges = starts[::_PARTS]
        widths = np.diff(np.append(starts, frames))
        spans = np.diff(np.append(edges, frames))
        first, last = self._points(frames)
        places = np.arange(frames + 1)
        for index, speaker in enumerate(self.speakers):
            x = np.ascontiguousarray(samples[:, index])
            means = np.add.reduceat(x, starts) / widths
            peaks = np.maximum.reduceat(np.abs(x), edges)
            delta = np.empty_like(x)
            delta[0] = x[0] - speaker.last
            np.subtract(x[1:], x[:-1], out=delta[1:])
            speaker.last = float(x[-1])
            speaker.jumps.frombytes(np.maximum.reduceat(np.abs(delta), edges).tobytes())
            power = np.add.reduceat(x * x, edges) / spans
            speaker.wave.frombytes(means.astype("f").tobytes())
            if first:
                total = np.zeros(frames + 1)
                np.cumsum(x, dtype="f8", out=total[1:])
                points = np.interp(last, places, total) - np.interp(first, places, total)
                points /= np.subtract(last, first)
                speaker.points.frombytes(points.astype("f").tobytes())
            speaker.peaks.frombytes(peaks.tobytes())
            speaker.power.frombytes(power.astype("f").tobytes())

    def _points(self, frames: int) -> tuple[list[float], list[float]]:
        """Where each point of this second starts and ends. A sample lasts from half a sample
        before its time to half a sample after."""

        length = self._point * self.rate
        first = [time * self.rate + 0.5 for time in _TIMES]
        first = [place for place in first if place + length <= frames]
        return first, [place + length for place in first]

    def _basic(self, data: bytearray, frames: int) -> None:
        samples = memoryview(data).cast("f" if self._ceiling is not None else "i")
        scale = 1.0 if self._ceiling is not None else 1.0 / 2**31
        points = list(zip(*self._points(frames), strict=True))
        for index, speaker in enumerate(self.speakers):
            x = samples[index :: len(self.speakers)]
            if self._ceiling is not None and not (
                -self._ceiling <= min(x) and max(x) < self._ceiling
            ):
                self._overflow = True
            for first, end in points:
                a, b = int(first), min(int(end), frames - 1)
                total = sum(x[a : b + 1]) - (first - a) * x[a] - (b + 1 - end) * x[b]
                speaker.points.append(total * scale / (end - first))
            for i in range(math.ceil(frames * _RATE / self.rate)):
                start = i * self.rate // _RATE
                part = x[start : (i + 1) * self.rate // _RATE]
                speaker.wave.append(sum(part) * scale / max(1, len(part)))
                if i % _PARTS == 0:
                    window = x[start : (i + _PARTS) * self.rate // _RATE]
                    speaker.power.append(math.sumprod(window, window) * scale**2 / len(window))
                    speaker.peaks.append(max(abs(min(window)), abs(max(window))) * scale)
                    last = speaker.last
                    largest = 0.0
                    for sample in window:
                        value = sample * scale
                        largest = max(largest, abs(value - last))
                        last = value
                    speaker.last = last
                    speaker.jumps.append(largest)


def _power(x: array[float]) -> float:
    if _np is not None:
        data = _np.frombuffer(x, "f")
        return float(_np.sum(data * data))
    return float(math.sumprod(x, x))


def _correlation(a: array[float], b: array[float]) -> float:
    if _np is not None:
        x, y = _np.frombuffer(a, "f"), _np.frombuffer(b, "f")
        return float(_np.sum(x * y)) / math.sqrt(
            max(float(_np.sum(x * x)) * float(_np.sum(y * y)), 1e-30)
        )
    return math.sumprod(a, b) / math.sqrt(max(math.sumprod(a, a) * math.sumprod(b, b), 1e-30))


def _delay(song: ChannelProof, new: ChannelProof, lead: int) -> int:
    # Container timestamps normally remove encoder delay. Use one offset for
    # all speakers. Never stretch the comparison or realign after a dropout.
    i = max(range(len(song.speakers)), key=lambda i: sum(song.speakers[i].power[:1000]))
    x, y = song.speakers[i].wave, new.speakers[i].wave

    def score(offset: int) -> float:
        a, b = max(-offset, 0), max(offset, 0)
        n = min(len(x) - a, len(y) - b, 2 * _RATE)
        if n < 32:
            return -1.0
        return _correlation(x[a : a + n], y[b : b + n])

    if lead and new.frames - song.frames * new.rate / song.rate >= lead - 1:
        priming = round(_RATE * lead / new.rate)
        # Some files expose the encoder's run-in. Require evidence in
        # both the duration and waveform before discarding that delay.
        if score(priming) > 0.6 and score(priming) > score(0):
            return priming
    if score(0) > 0.90 or score(0) < -0.60:
        return 0  # upside down is another sound, though a low tone fits again half a wave later
    choices = list(range(-8, 9))
    best = max(choices, key=score)
    return best if score(best) > 0.65 and score(best) > score(0) + 0.07 else 0


def _likeness(a: _Speaker, b: _Speaker, offset: int) -> tuple[float, float]:
    """How far two waves run together (1: the same, 0: not at all), and how much of the song's
    power its averages hold."""

    i, j = max(-offset, 0), max(offset, 0)
    n = min(len(a.wave) - i, len(b.wave) - j)
    if n <= 0:
        return 0.0, 0.0
    count = min(len(a.points), len(b.points))
    share = _power(a.wave) / len(a.wave) / max(sum(a.power) / max(len(a.power), 1), 1e-30)
    if share < _WAVE_SHARE and offset == 0 and count >= 32:
        points = _correlation(a.points[:count], b.points[:count])
        if share < _HARDLY_ANY:
            return points, share
        return max(points, _correlation(a.wave[i : i + n], b.wave[j : j + n])), share
    return _correlation(a.wave[i : i + n], b.wave[j : j + n]), share


def same_wave(song: ChannelProof, new: ChannelProof, room: LevelRoom, *, codec: str = "") -> bool:
    """Whether every speaker of a song without a usable fingerprint has the song's wave.

    A silent speaker has it when it stays silent."""

    offset = _delay(song.finish(), new.finish(), 1024 if codec == "aac" else 0)
    least = _SAME_POOR_WAVE if room == POOR_ROOM else _SAME_WAVE
    for a, b in zip(song.speakers, new.speakers, strict=True):
        if sum(a.power) > _SILENCE * len(a.power):
            if _likeness(a, b, offset)[0] < least:
                return False
        elif sum(b.power) > _SOUND * len(b.power):
            return False
    return True


def level_fault(
    song: ChannelProof,
    new: ChannelProof,
    room: LevelRoom,
    *,
    gain_db: float = 0.0,
    bits: int | None,
    codec: str = "",
) -> str | None:
    song.finish()
    new.finish()
    aac = room == AAC_ROOM or codec == "aac"
    offset = 0 if bits else _delay(song, new, 1024 if aac else 0)
    extra = new.frames / new.rate - song.frames / song.rate - offset / _RATE
    allowance = 2 / min(song.lowest, new.rate) if bits else 0.009
    if aac or codec == "ogg_vorbis":
        allowance = 1024 / new.rate + 0.001
    missing = allowance if bits else 0.009
    if codec == "ogg_vorbis":
        missing = max(missing, _VORBIS_TAIL_SAMPLES / new.rate)
    if extra < -missing - 1e-9 or extra > allowance:
        return _fault_at(int(min(new.frames / new.rate, song.frames / song.rate)))
    for index, (a, b) in enumerate(zip(song.speakers, new.speakers, strict=True)):
        lfe = index == 3 and len(song.speakers) >= 6 and not bits
        fault = _speaker_fault(
            a,
            b,
            offset,
            10 ** (gain_db / 20),
            bits,
            room,
            lfe,
            song.lowest < song.rate,
            codec,
            min(1.0, new.rate / song.rate),
            new.rate != song.rate,
            _VORBIS_BASS if lfe and codec == "ogg_vorbis" and len(song.speakers) == 6 else 1.20,
        )
        if fault is not None:
            return _fault_at(fault // _WINDOWS)
    return None


def _speaker_fault(
    a: _Speaker,
    b: _Speaker,
    offset: int,
    gain: float,
    bits: int | None,
    room: LevelRoom,
    lfe: bool,
    reduced: bool,
    codec: str,
    rate_ratio: float,
    other_rate: bool,
    louder: float,
) -> int | None:
    i, j = max(-offset, 0), max(offset, 0)
    n = min(len(a.wave) - i, len(b.wave) - j)
    if n <= 0:
        return None
    rho, share = _likeness(a, b, offset)
    lo, hi = round(i / _PARTS), round(j / _PARTS)
    count = min(len(a.power) - lo, len(b.power) - hi)
    if count <= 0:
        return None
    power, output = a.power[lo : lo + count], b.power[hi : hi + count]
    peaks, found = a.peaks[lo : lo + count], b.peaks[hi : hi + count]
    factor = gain**2
    floor = 4.0 ** (1 - bits) if bits else _SILENCE
    poor = room == POOR_ROOM
    before = sum(power) * factor / count
    after = sum(output) / count
    if before > floor and after < floor / 16 and not reduced:
        return 0
    if before <= floor and after > _SOUND and not bits and not poor:
        return 0  # sound in a silent speaker
    if count > 100 and before > floor * 16:
        # The phase test is independent of gain. Low-rate encoders can
        # discard a great deal of uncorrelated high frequency energy.
        if rho < (-0.2 if poor else 0.30) and (not reduced or rho < -0.2) and not lfe:
            return 0
        if rho > 0.95 and not poor and before > 100 * floor:
            ratio = after / before
            ratios = [ratio]
            if not bits or reduced:
                x, y = a.wave[i : i + n], b.wave[j : j + n]
                held = _power(y) / max(_power(x) * factor, 1e-30)
                if share >= _WAVE_SHARE and not other_rate:
                    ratios = [held]
                elif share > _NONE:
                    ratios = [ratio, held]  # at another rate, an average weighs high notes anew
            lower, upper = 0.70 if reduced else 0.83, 1.11 if codec == "mp3" else louder
            if not any(lower <= ratio <= upper for ratio in ratios) and (
                room != AAC_ROOM or before < 0.1
            ):
                return 0
    gap = noisy = 0
    for k in range(count):
        wanted = power[k] * factor
        actual = output[k]
        if wanted > floor * 8 and actual < wanted * (0.003 if poor or reduced else 0.10):
            gap += 1
            if gap >= 3 and (actual < wanted * 0.002 or bits):
                return k - gap + 1
            if gap >= 4 and rho > 0.55:
                # A codec can fade smoothly to a dip and back. A short
                # dropout has abrupt edges on both sides of the quiet run.
                start = k - gap + 1
                if (start == 0 or output[start - 1] > 0.25 * factor * power[start - 1]) and (
                    k + 1 == count or output[k + 1] > 0.25 * factor * power[k + 1]
                ):
                    return start
        else:
            gap = 0
        if not poor and rho > 0.9 and 6 <= k < count - 3:
            jump = b.jumps[hi + k] * rate_ratio
            if jump > 0.025 and jump > gain * a.jumps[lo + k] * 1.7 + 0.025:
                typical = gain * max(a.jumps[lo + k - 2 : lo + k + 3])
                if jump > 0.16 and jump > 4 * typical + 0.07:
                    return k
                if jump > 1.7 * typical + 0.025:
                    noisy += 1
                    if noisy >= 12:
                        return k - 11
                else:
                    noisy = 0
            else:
                noisy = 0
        if found[k] > 0.35 and found[k] > 1.90 * peaks[k] * gain and rho > 0.90 and not poor:
            nearby = max(peaks[max(k - 2, 0) : k + 3]) * gain
            if found[k] > nearby * 1.90 + 0.12:
                return k
    return None
