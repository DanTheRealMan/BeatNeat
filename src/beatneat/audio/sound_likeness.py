"""Does the new file play the song? What went into a lossy encoder beside what comes out of it.

A lossy file never holds the song's own samples, and a fingerprint only tells which recording it
is. So a small, even choice of the samples of both, about 700 a second in each channel, is laid
beside each other: the level, the likeness, the difference between two channels, the highest
tones, holes, clicks and an offset. :class:`SoundPicks` takes them while the sound streams by to be
hashed, so nothing is read twice for it.

The bounds are far outside of what the encoders did to some thousand made-up songs. At a low
bitrate an encoder keeps so little of the sound that only a coarse look is fair.
"""

from __future__ import annotations

import math
from copy import copy
from dataclasses import dataclass
from itertools import pairwise
from operator import sub
from typing import Final

from beatneat.audio.format_conversion_verification import ConversionVerificationError
from beatneat.audio.speaker_layouts import elsewhere
from beatneat.domain.format_conversion import ConversionAudioPlan, ConversionTarget

_PICKS_A_SECOND: Final = 700
# A recording of more than half an hour is picked more thinly, so that hours of it fit in memory.
_FULL_SECONDS: Final = 1_800
# Fourteen picks of each channel are a window of 20 ms. Every second window also gives a few
# samples side by side, for the highest tones: nine of a CD, 17 at twice its sample rate.
WINDOW: Final = 14
NINE: Final = 9
_CD_HZ: Final = 44_100
# In windows: 0.1, 0.5 and 4 seconds, and what lies around a hole or a click.
_MOMENT: Final = 5
_BLOCK: Final = 25
_SECTION: Final = 200
_AROUND: Final = 20
_BESIDE: Final = 2
# Below -90 dB there is nothing to compare, and a channel 30 dB below the loudest is hidden by it.
_FULL_SCALE: Final = 2.0**31
_SILENT: Final = 1e-9 * _FULL_SCALE**2
_HIDDEN: Final = 1e-3
# Fewer groups say nothing about the highest tones.
_ENOUGH_GROUPS: Final = 10
# One pick with more than this share of the power of a block or a section could be a crackle.
_EVEN_BLOCK: Final = 0.3
_EVEN_SECTION: Final = 0.12
# How loud a sample is, in steps of a decibel, from its highest byte. 0: below -42 dB.
_SIZES: Final = [value if value < 128 else 255 - value for value in range(256)]
_LEVELS: Final = bytes(1 + int(20 * math.log10(size)) if size else 0 for size in _SIZES)
_DOWNWARDS: Final = tuple(range(max(_LEVELS), 0, -1))
# Three samples at the limit of 8, 16, 24 or 32 bits, and at the lowest number of all of them.
_LIMITS: Final = (0x7F000000, 0x7FFF0000, 0x7FFFFF00, 0x7FFFFFFF, 0x80000000)
_ROWS: Final = tuple(limit.to_bytes(4, "little") * 3 for limit in _LIMITS)
# No sample of a level is louder.
_AT_MOST: Final = [(1 + int(10 ** (level / 20))) * 2.0**24 for level in range(max(_LEVELS) + 1)]
_AT_LEAST: Final = [0.0, *(10 ** (level / 20) * 2.0**24 for level in range(max(_LEVELS)))]
# A click is so many decibels above the sound around it, and above -18 dB. Where a song begins or
# ends suddenly, encoders make small ones of their own.
_CLICK_DB: Final = 9
_CLICK_DB_AT_AN_END: Final = 13
_CLICK: Final = _LEVELS[16]
# So alike two sounds have to be before that alone is a proof, below the bitrates that keep a song
# well. Otherwise only the fingerprint can tell whether it is the same recording.
_ALIKE: Final = 0.3


_ANOTHER: Final = "The new file doesn't play the song's own sound at {}."


class SoundPicks:
    """The picks of one sound. :meth:`feed` takes interleaved samples of 32 bits as they come.

    The peak of every window is noted as well, from all samples: a crackle as short as a single
    one lies between the picks, but what the encoder makes of it doesn't. ``close``: also a few
    samples that follow each other, for the high tones."""

    def __init__(
        self, channels: int, sample_rate_hz: int, seconds: float, *, close: bool = True
    ) -> None:
        thinner = 1 + int(seconds / _FULL_SECONDS)
        self.step = max(1, sample_rate_hz // _PICKS_A_SECOND) * thinner
        self.window_seconds = WINDOW * self.step / sample_rate_hz
        self.windows = 0
        self.spread = [bytearray() for _channel in range(channels)]
        self.close = [bytearray() for _channel in range(channels if close else 0)]
        self.peaks = bytearray()
        # Samples in a row at the very limit: the tops of the waves were cut off.
        self.cut_off = False
        # Another sound plays right before or after it, and the filters carry some of it over.
        self.has_neighbours = False
        self.rate_hz = sample_rate_hz
        self.apart = max(1, round(sample_rate_hz / _CD_HZ))
        self.group = (NINE - 1) * self.apart + 1
        self._times = 1
        self._skip = 0
        self._rest = b""

    def of_the_new_file(self, times: int, *, run_in: int = 0) -> SoundPicks:
        """For what the new file plays: the same moments, though it has ``times`` as many
        samples a second. ``run_in``: so many of them at the start are not the song's."""

        other = copy(self)
        other.windows, other._times, other._rest = 0, times, b""
        other._skip = 4 * run_in * len(self.spread)
        other.spread = [bytearray() for _channel in self.spread]
        other.close = [bytearray() for _channel in self.close]
        other.peaks, other.cut_off = bytearray(), False
        return other

    def at(self, window: int) -> str:
        """The place of a window in the song, as a person reads it."""

        seconds = int(window * self.window_seconds)
        return f"{seconds // 60}:{seconds % 60:02d}"

    def peak(self, windows: slice) -> float:
        """No sample of these windows is louder."""

        return _AT_MOST[max(self.peaks[windows], default=0)]

    @property
    def at_the_limit(self) -> bool:
        """The tops of its waves may have been higher than a sample can say."""

        return _DOWNWARDS[0] in self.peaks

    def reached(self, windows: slice) -> float:
        """So loud is at least one sample of these windows. 0: they are quieter than -36 dB."""

        return _AT_LEAST[max(self.peaks[windows], default=0)]

    def feed(self, chunk: bytes) -> None:
        if self._skip:
            skipped = min(self._skip, len(chunk))
            self._skip -= skipped
            chunk = chunk[skipped:]
        data = self._rest + chunk if self._rest else chunk
        stride = self._times * len(self.spread)
        every = self.step * stride
        width = WINDOW * every
        whole = len(data) // (4 * width)
        self._rest = data[4 * width * whole :]
        view = memoryview(data)[: 4 * width * whole].cast("i")
        for start in range(0, whole * width, width):
            # Another place in every window: a tone could keep in step with a fixed one.
            first = start + self.windows * 13 % self.step * stride
            for channel, kept in enumerate(self.spread):
                kept += view[first + channel : start + width : every].tobytes()
            if self.close and not self.windows % 2:
                for channel, kept in enumerate(self.close):
                    kept += view[first + channel : first + self.group * stride : stride].tobytes()
            levels = data[4 * start + 3 : 4 * (start + width) : 4].translate(_LEVELS)
            self.peaks.append(next((level for level in _DOWNWARDS if level in levels), 0))
            if self.peaks[-1] == _DOWNWARDS[0] and not self.cut_off:
                self.cut_off = any(
                    _in_a_row(view[place : start + width : stride].tobytes())
                    for place in range(start, start + len(self.spread))
                )
            self.windows += 1


@dataclass(frozen=True, slots=True)
class _Bounds:
    """What an encoder may do to a song. All but ``offset`` compare sums of squares."""

    match: float
    sides: float
    louder: float
    quieter: float
    hole: float
    # So much of a sound must be deep before it may not be missing: an encoder saves on the
    # highest tones first.
    deep: float
    # Only for an encoder that keeps the song well.
    well: bool = False
    stray: float = math.inf
    treble: float = 0
    offset: float = math.inf


_WELL: Final = _Bounds(
    match=0.2,
    sides=0.1,
    louder=1.7,
    quieter=0.5,
    hole=0.004,
    deep=0.2,
    well=True,
    stray=4,
    treble=0.04,
    offset=0.05 * _FULL_SCALE,
)
_LITTLE: Final = _Bounds(match=0, sides=-0.7, louder=3.5, quieter=0.2, hole=0.002, deep=0.6)
# With less room some encoders give both channels the same sound, or turn a tone upside down.
_HARDLY: Final = _Bounds(-math.inf, -math.inf, louder=12, quieter=0, hole=0, deep=1)


def _bounds(plan: ConversionAudioPlan, channels: int) -> _Bounds:
    if plan.target is ConversionTarget.MP3:
        return _WELL
    if plan.bitrate_kbps is None:
        room, little, well = float(plan.quality or 0), 0.5, 1.0
        if plan.target is ConversionTarget.OGG_VORBIS:
            little = -1
    else:
        room, little, well = plan.bitrate_kbps / channels, 20, 45
    return _WELL if room >= well else _LITTLE if room >= little else _HARDLY


def refuse_another_sound(
    plan: ConversionAudioPlan,
    sent: SoundPicks,
    found: SoundPicks,
    speakers: tuple[str, ...] = (),
    song_speakers: tuple[str, ...] = (),
) -> bool:
    """Refuse a lossy file that doesn't play what was sent to its encoder.

    False: nothing speaks against it, but it is too short, or its bitrate too low, for a proof
    without a fingerprint.
    ``speakers`` and ``song_speakers``: those of the channels, where the files name them."""

    if elsewhere(song_speakers, speakers):
        raise SoundUnlikeError("The new file gives the channels to other loudspeakers.")
    # An encoder keeps only the lowest tones of the channel for low effects.
    low = {place for named in (speakers, song_speakers) for place in _low_effects(named)}
    channels = [place for place in range(plan.channels) if place not in low]
    bounds = _bounds(plan, max(1, len(channels)))
    comparison = _Comparison(sent, found, channels, bounds)
    wrong = comparison.wrong()
    if wrong is not None:
        reason, window = wrong
        raise SoundUnlikeError(reason.format(sent.at(window)))
    return bounds is not _HARDLY and comparison.windows >= 2 and comparison.alike


class SoundUnlikeError(ConversionVerificationError):
    """The new file doesn't play the song."""


class SoundLevelError(SoundUnlikeError):
    """The new file is louder or quieter than planned."""


class _Sums:
    """The sums over the picks of one channel, for each window."""

    def __init__(self) -> None:
        self.own: list[float] = []
        self.new: list[float] = []
        self.both: list[float] = []


class _Comparison:
    def __init__(
        self, sent: SoundPicks, found: SoundPicks, channels: list[int], bounds: _Bounds
    ) -> None:
        self._sent = sent
        self._found = found
        self._channels = channels
        self._bounds = bounds
        self._sums = {channel: _Sums() for channel in channels}
        self.windows = min(sent.windows, found.windows)
        self.alike = True

    def wrong(self) -> tuple[str, int] | None:
        """What is wrong with the new file, and in which window. None: nothing."""

        if not self.windows or not self._channels:
            return None
        sections = max(1, round(self.windows / _SECTION))
        found = []
        for number in range(sections):
            start, end = (self.windows * place // sections for place in (number, number + 1))
            reason = self._section(start, end)
            if reason is not None:
                found.append((reason, start))
        # Another sound than the song's is said last: a gap or a jump of the level says more.
        found.sort(key=lambda wrong: wrong[0] == _ANOTHER)
        if found and found[0][0] != _ANOTHER:
            return found[0]
        return (
            self._holes()
            or self._levels(_SECTION)
            or self._levels(_BLOCK)
            or self._clicks()
            or (found[0] if found else None)
        )

    # -- four seconds --------------------------------------------------------------------------

    def _section(self, start: int, end: int) -> str | None:
        bounds, count = self._bounds, (end - start) * WINDOW
        owns, news, alike = [], [], []
        for channel in self._channels:
            own = floats(self._sent.spread[channel], start * WINDOW, end * WINDOW)
            new = floats(self._found.spread[channel], start * WINDOW, end * WINDOW)
            sums = self._sums[channel]
            for place in range(0, count, WINDOW):
                song, file = own[place : place + WINDOW], new[place : place + WINDOW]
                sums.own.append(math.sumprod(song, song))
                sums.new.append(math.sumprod(file, file))
                sums.both.append(math.sumprod(song, file))
            if self._offset(own, new):
                return "The new file has a constant offset at {} that the song doesn't have."
            owns.append(own)
            news.append(new)
            # A constant offset is no part of the sound, and some encoders take it away.
            middle, other = sum(own) / count, sum(new) / count
            alike.append(
                (
                    sum(sums.own[start:end]) - middle * middle * count,
                    sum(sums.new[start:end]) - other * other * count,
                    sum(sums.both[start:end]) - middle * other * count,
                )
            )
        loudest = max(own for own, _new, _both in alike)
        heard = max(loudest * _HIDDEN, _SILENT * count)
        doubt = _by_chance(count)
        for channel, (one, two, both) in zip(self._channels, alike, strict=True):
            if one <= heard:
                continue
            self.alike &= both >= _ALIKE * math.sqrt(one * max(two, 0)) or bounds.well
            rough, treble = self._highest(channel, start, end)
            like = both < (bounds.match - doubt) * math.sqrt(one * max(two, 0))
            stray = one + two - 2 * both > bounds.stray * (0.03 + rough) * one
            if ((like and (bounds.well or self._is_deep(channel, start, end))) or stray) and (
                self._is_even(channel, start, end, one, _EVEN_SECTION)
            ):
                return _ANOTHER
            if treble < bounds.treble:
                return "The new file has lost the song's highest tones at {}."
        for place in range(len(owns) - 1):
            left, right = owns[place : place + 2]
            new_left, new_right = news[place : place + 2]
            (one, two, both), (one2, two2, both2) = alike[place : place + 2]
            apart = one + one2 - 2 * math.sumprod(left, right)
            if apart <= max(loudest * 10 * _HIDDEN, heard):
                continue
            new_apart = two + two2 - 2 * math.sumprod(new_left, new_right)
            alone = both + both2 - math.sumprod(left, new_right) - math.sumprod(right, new_left)
            if (
                alone < (bounds.sides - doubt) * math.sqrt(apart * max(new_apart, 0))
                and max(map(abs, map(sub, left, right))) ** 2 < apart * _EVEN_SECTION
                and max(map(abs, map(sub, new_left, new_right))) ** 2 < apart * _EVEN_SECTION
                and self._is_deep(self._channels[place], start, end)
                and self._is_deep(self._channels[place + 1], start, end)
            ):
                return "The channels of the new file aren't those of the song at {}."
        return None

    def _offset(self, own: list[float], new: list[float]) -> bool:
        count = _MOMENT * WINDOW
        for place in range(0, len(own) - count + 1, count):
            one = sum(own[place : place + count]) / count
            two = sum(new[place : place + count]) / count
            offset = min(abs(two - one), abs(two) - abs(one))
            if offset > self._bounds.offset:
                power = math.sumprod(*[new[place : place + count]] * 2) / count
                if offset > self._bounds.offset + _by_chance(count) * math.sqrt(power):
                    return True
        return False

    def _highest(self, channel: int, start: int, end: int) -> tuple[float, float]:
        """How rough the song is, from 0 for a deep tone over 1 for white noise to 2, and how
        much of its highest tones the new file has."""

        group = self._sent.group
        first, last = (-(-place // 2) * group for place in (start, end))
        own, new = (
            floats(sound.close[channel], first, last) for sound in (self._sent, self._found)
        )
        if min(len(own), len(new)) < _ENOUGH_GROUPS * group:
            return 1, 1
        middle = sum(own) / len(own)
        own = [value - middle for value in own]
        tones, new_tones = self._tones(own), self._tones(new)
        treble = math.sumprod(tones, tones)
        rough = min(_roughness(own, group) * max(1, self._sent.rate_hz / _CD_HZ) ** 2, 1.5)
        if (
            treble <= _HIDDEN * math.sumprod(own, own) / group
            or max(map(abs, tones)) ** 2 > 0.3 * treble
        ):
            return rough, 1
        return rough, math.sumprod(new_tones, new_tones) / treble

    def _tones(self, close: list[float]) -> list[float]:
        """The tones around 11 kHz."""

        group = self._sent.group
        parts = (close[place::group] for place in range(0, group, 2 * self._sent.apart))
        return [(a - 4 * b + 6 * c - 4 * d + e) / 16 for a, b, c, d, e in zip(*parts, strict=True)]

    # -- four seconds and half a second --------------------------------------------------------

    def _levels(self, length: int) -> tuple[str, int] | None:
        bounds = self._bounds
        blocks = max(1, self.windows // length)
        edges = [self.windows * place // blocks for place in range(blocks + 1)]
        levels = {
            channel: [
                [sum(sums[start:end]) for start, end in pairwise(edges)]
                for sums in (of.own, of.new, of.both)
            ]
            for channel, of in self._sums.items()
        }
        if bounds is _HARDLY:
            both_channels = [
                [sum(values) for values in zip(*kind, strict=True)]
                for kind in zip(*levels.values(), strict=True)
            ]
            levels = {self._channels[0]: both_channels}
        loudest = [max(level[0][place] for level in levels.values()) for place in range(blocks)]
        for place, (start, end) in enumerate(pairwise(edges)):
            count = (end - start) * WINDOW
            floor = _SILENT * count
            louder = bounds.louder * (1 + 2 * _by_chance(count))
            near = max(loudest[max(0, place - 1) : place + 2])
            for channel, (own, new, both) in levels.items():
                one, two = own[place], new[place]
                if two > louder * one + 0.03 * near + 100 * floor:
                    # Each window may hold a crackle of a sample or two between the picks.
                    peaks = [_AT_MOST[level] for level in self._sent.peaks[start:end]]
                    unseen = math.sumprod(peaks, peaks) / self._sent.step
                    if two > louder * (one + 2 * unseen) and self._is_even(
                        channel, start, end, two
                    ):
                        return "The new file is too loud at {}.", start
                elif (
                    one > max(near / 100, 10 * floor)
                    and two < bounds.quieter * both[place]
                    and self._is_even(channel, start, end, one)
                    and self._is_deep(channel, start, end)
                ):
                    return "The new file is too quiet at {}.", start
        return None

    def _is_even(
        self, channel: int, start: int, end: int, power: float, share: float = _EVEN_BLOCK
    ) -> bool:
        """Whether many picks have this power together. A single crackle could lie between two."""

        return all(
            max(map(abs, floats(sound.spread[channel], start * WINDOW, end * WINDOW))) ** 2
            < power * max(share, 4 / ((end - start) * WINDOW))
            for sound in (self._sent, self._found)
        )

    def _is_deep(self, channel: int, start: int, end: int) -> bool:
        """Whether enough of the song lies below the tones that an encoder may leave out.

        A tone of 9 kHz keeps a fifth of its power behind this filter, white noise a quarter."""

        apart, group = self._sent.apart, self._sent.group
        first, last = max(0, start // 2 - 1), (end + 1) // 2 + 1
        close = floats(self._sent.close[channel], first * group, last * group)
        weights = [math.exp(-((place / apart) ** 2) / 2) for place in range(-2 * apart, group)]
        weights = weights[: 4 * apart + 1]
        whole = sum(weights)
        power = deep = 0.0
        for begin in range(0, len(close), group):
            for place in range(begin, begin + 4 * apart + 1):
                smooth = math.sumprod(weights, close[place : place + 4 * apart + 1]) / whole
                deep += smooth * smooth
                power += close[place + 2 * apart] ** 2
        return deep > self._bounds.deep * power

    # -- 20 ms ---------------------------------------------------------------------------------

    def _holes(self) -> tuple[str, int] | None:
        loudest = [
            max(level) for level in zip(*(of.own for of in self._sums.values()), strict=True)
        ]
        for channel, sums in self._sums.items():
            for window, (own, new) in enumerate(zip(sums.own, sums.new, strict=True)):
                if new >= self._bounds.hole * own or own < 100 * _SILENT * WINDOW:
                    continue
                around = loudest[max(0, window - _AROUND) : window + _AROUND + 1]
                if (
                    own > sum(around) / len(around) / 100
                    and self._is_even(channel, window, window + 1, 2 * own)
                    and self._is_deep(channel, window, window + 1)
                ):
                    return "The new file has a gap at {}.", window
        return None

    def _clicks(self) -> tuple[str, int] | None:
        peaks = self._sent.peaks
        for window, peak in enumerate(self._found.peaks[: self.windows]):
            if self._bounds.well and peak >= _CLICK + _CLICK_DB:
                inside = _MOMENT <= window < self.windows - _MOMENT
                beside = peaks[max(0, window - _BESIDE) : window + _BESIDE + 1]
                if peak >= max(_CLICK, *beside) + (_CLICK_DB if inside else _CLICK_DB_AT_AN_END):
                    return "The new file has a click at {} that isn't in the song.", window
        return None


def _low_effects(speakers: tuple[str, ...]) -> list[int]:
    return [place for place, name in enumerate(speakers) if name.startswith("LFE")]


def _in_a_row(samples: bytes) -> bool:
    """Whether some samples of a channel lie at the highest or lowest number there is."""

    for row in _ROWS:
        place = samples.find(row)
        while place >= 0:
            if place % 4 == 0:
                return True
            place = samples.find(row, place + 1)
    return False


def _by_chance(picks: int) -> float:
    """So much two sounds of so few picks can be alike or not by chance."""

    return 2 / math.sqrt(picks)


def floats(kept: bytearray, start: int, end: int) -> list[float]:
    return list(map(float, memoryview(kept)[4 * start : 4 * end].cast("i")))


def _roughness(close: list[float], group: int) -> float:
    """How much a sample differs from the one beside it: 0 for a very deep tone, 1 for white
    noise, 2 for the highest tone."""

    turned = power = 0.0
    for place in range(0, group - 1, 2):
        one, two = close[place::group], close[place + 1 :: group]
        turned += math.sumprod(one, two)
        power += math.sumprod(one, one) + math.sumprod(two, two)
    return 1 - 2 * turned / power if power else 1
