"""Is the new file as loud as the song, from moment to moment? A small proof for one constant gain.

``FormatConversionCodec`` and the MP2 conversion use it. The Sound workshop has a check of its own,
``audio/planned_level.py``, which knows every step. That one can't stand in for this: it reads the
song at the new file's sample rate, so through a filter, and it sees no quiet noise over a song.

FFmpeg used to make the new file and what it was compared with by the same filter: a broken one
made both of them silent. So the song is read once more without any filter. Of both sounds, 200
samples a second in each channel are noted at the same moments, with the few samples around each.
Their middle is the deep part of the sound, up to about 4 kHz: no encoder leaves it out, and no
lower sample rate cuts it off. What is above it may get quieter, but not louder.

A few clicks can lie between those moments. So it is noted as well whether any sample of a second is
loud (over -42 dB) or heard at all (over -72 dB): the first byte or two of a sample say so.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from operator import itemgetter, sub
from typing import Final, NamedTuple

_MOMENTS: Final = 10
_PICKS: Final = 20
_FULL_SCALE: Final = 2.0**31
# So many seconds of the sound around a pick make its deep part.
_AROUND: Final = 0.0003
_GOLDEN: Final = 0.618034
_HALF_SECOND: Final = 5
# The bass channel of 5.1 and 7.1, which a lossy encoder may leave nearly empty.
_LFE: Final = 3


class LevelRoom(NamedTuple):
    """By how many dB good files differ from their song: measured on made-up songs of every kind,
    and rounded up. The new file may be off by this much."""

    half_second: float
    song: float
    gap: float
    # What is above the deep part may be louder by this much.
    high: float
    # A part that is loud in the song (over -10 dB) may be quieter by this much more.
    loud: float = 0


LOSSLESS_ROOM: Final = LevelRoom(1.5, 1.5, 8, 1.5)
LOSSY_ROOM: Final = LevelRoom(3, 2, 8, 3)
# FFmpeg's AAC encoder makes each part quieter that would go over full scale.
AAC_ROOM: Final = LevelRoom(3, 2, 8, 3, loud=3)
# So few bits that an encoder mixes the channels, leaves out parts of the sound or adds noise.
POOR_ROOM: Final = LevelRoom(10, 7, 13, 20)
# A lossy encoder may leave out what is quieter than -70 dB: nobody hears it.
_INAUDIBLE: Final = 1e-7
_LOUD: Final = 0.1
# With less gain than this, a click over -42 dB can end up near -72 dB.
_LEAST_GAIN_DB: Final = -20.0
_NO_BYTES: Final = b"\x00\xff"
_QUIET_BYTES: Final = bytes((*range(8), *range(0xF8, 0x100)))
_QUIET_FLOAT_BYTES: Final = bytes(value for value in range(256) if value & 0x7F < 0x3C)


class _Moment(NamedTuple):
    """The mean power of the picks of a tenth of a second: of the whole sound, its deep part and
    what is above that. ``peak`` is the share of the loudest pick in it."""

    all: float
    all_peak: float
    deep: float
    deep_peak: float
    high: float
    high_peak: float


class SongLevel:
    """How loud a sound is in every tenth of a second. ``feed`` takes interleaved samples of 32
    bits as they come; ``lowest_rate_hz`` is the lower sample rate of the two sounds.

    A lossy song can go over full scale (1.0). Then its samples come as ``f32le``, with the
    ``ceiling`` where the new file cuts them off."""

    def __init__(
        self,
        channels: int,
        rate_hz: int,
        lowest_rate_hz: int,
        *,
        ceiling: float | None = None,
    ) -> None:
        self._ceiling = ceiling
        around = max(_AROUND, 4.5 / lowest_rate_hz)
        half = max(1, math.ceil(rate_hz * around / 2) - 1)
        curve = [math.cos(math.pi * n / (rate_hz * around)) ** 2 for n in range(-half, half + 1)]
        self._weights = [weight / sum(curve) for weight in curve]
        self._half = half
        self._second = 4 * rate_hz * channels
        self.rate_hz = rate_hz
        places = []
        count = _MOMENTS * _PICKS
        for number in range(count):
            # Never in step with a tone, whatever its pitch.
            at = (number + number * number * _GOLDEN % 1) / count
            place = round(min(max(at, around), 1 - around) * rate_hz)
            places.append(min(max(place, half), rate_hz - half - 1))
        self._take = [
            itemgetter(
                *(
                    (place + near) * channels + channel
                    for place in places
                    for near in range(-half, half + 1)
                )
            )
            for channel in range(channels)
        ]
        self._parts: list[bytes] = []
        self._waiting = 0
        self.moments: list[list[_Moment]] = [[] for _channel in range(channels)]
        # For each second: one of its samples is over -42 dB, and over -72 dB.
        self.loud: list[bool] = []
        self.heard: list[bool] = []

    def feed(self, chunk: bytes) -> None:
        self._parts.append(chunk)
        self._waiting += len(chunk)
        if self._waiting < self._second:
            return
        data = b"".join(self._parts)
        whole = len(data) - len(data) % self._second
        for start in range(0, whole, self._second):
            self._note(data[start : start + self._second], _MOMENTS)
            self._listen(data[start : start + self._second])
        self._parts, self._waiting = [data[whole:]], len(data) - whole

    def finish(self) -> SongLevel:
        """Note the moments of the last, unfinished second that are whole."""

        whole = self._waiting * _MOMENTS // self._second
        rest = b"".join(self._parts)
        if whole:
            self._note(rest.ljust(self._second, b"\0"), whole)
        if rest:
            self._listen(rest)
        self._parts, self._waiting = [], 0
        return self

    def _listen(self, second: bytes) -> None:
        first = second[3::4]
        if self._ceiling is not None:
            self.loud.append(bool(first.translate(None, _QUIET_FLOAT_BYTES)))
            return
        self.loud.append(bool(first.translate(None, _NO_BYTES)))
        self.heard.append(self.loud[-1] or bool(second[2::4].translate(None, _QUIET_BYTES)))

    def _note(self, second: bytes, moments: int) -> None:
        ceiling = self._ceiling
        samples = memoryview(second).cast("i" if ceiling is None else "f")
        full_scale = _FULL_SCALE if ceiling is None else 1.0
        size, half, weights = 2 * self._half + 1, self._half, self._weights
        for take, noted in zip(self._take, self.moments, strict=True):
            near = take(samples)
            if ceiling is not None and (max(near) > ceiling or min(near) < -ceiling):
                near = [min(max(sample, -ceiling), ceiling) for sample in near]
            own = list(map(float, near[half::size]))
            starts = range(0, len(near), size)
            deep = [math.sumprod(weights, near[start : start + size]) for start in starts]
            high = list(map(sub, own, deep))
            for first in range(0, moments * _PICKS, _PICKS):
                part = slice(first, first + _PICKS)
                noted.append(
                    _Moment(
                        *_power(own[part], full_scale),
                        *_power(deep[part], full_scale),
                        *_power(high[part], full_scale),
                    )
                )


def _power(picks: list[float], full_scale: float) -> tuple[float, float]:
    """Without the moment's own mean: encoders leave out what is too deep to be heard."""

    middle = math.fsum(picks) / len(picks)
    scale = len(picks) * full_scale**2
    power = math.sumprod(picks, picks) - len(picks) * middle**2
    return max(0.0, power) / scale, max(max(picks) - middle, middle - min(picks)) ** 2 / scale


def level_fault(
    song: SongLevel, new: SongLevel, room: LevelRoom, *, gain_db: float = 0.0, bits: int | None
) -> str | None:
    """Where the new file is not the song at the wanted gain, in one sentence; None when it is.

    ``bits`` is the depth of a lossless file: each channel counts then, and the rounding of its
    samples. A lossy encoder moves sound from one channel to another, so their sum counts."""

    gain = 10 ** (gain_db / 10)
    channels = [
        ([_Moment(*(value * gain for value in moment)) for moment in wanted], found)
        for wanted, found in zip(_channels(song, bits), _channels(new, bits), strict=True)
    ]
    # A file of 8 bits rounds a sound of -42 dB off.
    if gain_db > _LEAST_GAIN_DB and bits != 8:
        for second, is_loud in enumerate(song.loud):
            if is_loud and not any(new.heard[max(0, second - 1) : second + 2]):
                return _fault_at(second)
    # The picks of both are the same samples then.
    exact = bits is not None and song.rate_hz == new.rate_hz
    quiet = _INAUDIBLE if bits is None else 4.0 ** (1 - bits)
    high, loud = 10 ** (room.high / 10), 10 ** (room.loud / 10)
    for wanted, found in channels:
        count = min(len(wanted), len(found))
        if not count:
            continue
        whole = _Piece(wanted[:count])
        # A few clicks can lie between the picks. Then nothing can be too loud.
        dense = (
            sum(max(0.0, m.all - 2 * m.all_peak) for m in wanted[:count]) > whole.all * count / 2
        )
        for length, decibels in (
            (1, room.gap),
            (min(_HALF_SECOND, count), room.half_second),
            (count, room.song),
        ):
            starts = [*range(0, count - length, length), count - length]
            pieces = [_Piece(wanted[start : start + length]) for start in starts]
            factor = 10 ** (decibels / 10)
            for place, (start, own) in enumerate(zip(starts, pieces, strict=True)):
                made = _Piece(found[start : start + length])
                # What an encoder smears over the borders of a moment.
                near = max(piece.all for piece in pieces[max(0, place - 1) : place + 2])
                spare = quiet + 0.02 * near
                # A moment where the sound begins or ends may begin or end a little later.
                steady = length > 1 or own.sure_deep > 0.4 * own.deep
                quieter = factor * loud if own.all > _LOUD else factor
                wrong = steady and (made.deep + spare) * quieter < own.sure_deep
                if length > 1 and dense:
                    spare += 0.01 * whole.all + (0 if exact or length == count else 0.1 * near)
                    wrong |= made.sure_deep > own.deep * factor + spare
                    wrong |= made.sure_high > own.high * high + spare
                if exact:
                    wrong |= (made.all + quiet) * factor < own.all
                    wrong |= made.all > own.all * factor + quiet
                if wrong:
                    return _fault_at(start // _MOMENTS)
    return None


def _fault_at(second: int) -> str:
    return f"The new file has a gap, noise or a wrong level at {second // 60}:{second % 60:02d}."


class _Piece:
    """The mean power of some moments, and what is ``sure`` of it: without the loudest pick and
    another as loud. A click that a pick of one sound hits may lie beside that of the other."""

    def __init__(self, moments: Sequence[_Moment]) -> None:
        count = len(moments)
        everything, _, deep, deep_peak, high, high_peak = zip(*moments, strict=True)
        self.all = sum(everything) / count
        self.deep = sum(deep) / count
        self.high = sum(high) / count
        self.sure_deep = max(0.0, self.deep - 2 * max(deep_peak) / count)
        self.sure_high = max(0.0, self.high - 2 * max(high_peak) / count)


def _channels(level: SongLevel, bits: int | None) -> list[list[_Moment]]:
    channels = level.finish().moments
    if bits is not None:
        return channels
    kept = [one for place, one in enumerate(channels) if place != _LFE or len(channels) < 6]
    return [[_Moment(*map(sum, zip(*same, strict=True))) for same in zip(*kept, strict=True)]]
