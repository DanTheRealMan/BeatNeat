"""Is the new sound as loud as planned, from moment to moment? The song beside what was made of it.

FFmpeg makes a new file and the samples it is compared with in one go. If one of its filters gave
silence, both would be silent. So BeatNeat reads the song once more without the steps, works out
how loud every half second may be after them, and looks at the samples itself. It needs no
fingerprint for that. A song that is silent, or nearly so, stays as it is.
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from beatneat.audio.sound_filters import (
    HIGHEST_BEND,
    KEPT_DB,
    LIMITER_MARGIN_DB,
    THRESHOLD_DB,
    effective_bands,
)
from beatneat.audio.sound_likeness import (
    NINE,
    WINDOW,
    SoundLevelError,
    SoundPicks,
    SoundUnlikeError,
    floats,
)
from beatneat.audio.speaker_layouts import shares
from beatneat.domain.sound_chain import (
    LimiterStep,
    RangeStep,
    StepKind,
    ToneBand,
    ToneStep,
)
from beatneat.domain.sound_plan import LOST_MIX, SongPlan, lost_in_mix

# In windows of 20 ms: a tenth and half a second, and as far as the limiter works ahead or behind.
_MOMENT: Final = 5
_BLOCK: Final = 25
_NEAR: Final = 10
# What a resampler and the rounding may do to half a second, and to a whole song.
_BLOCK_DB: Final = 1.5
_SONG_DB: Final = 0.7
# A tenth of a second that is so much quieter than the least it may be is a gap.
_GAP: Final = 0.01
# A filter rings on for a moment: so much of the half second before may still be heard.
_RINGS: Final = 0.1
# So many picks may hit a click by chance, or miss it.
_BY_CHANCE: Final = 2
# Initial estimate from sample peaks. Clipped noise can have still higher intersample
# peaks; check those independently before refusing a limited song for its level.
_LIMITER_DB: Final = 4.0
# The gain that brings quiet and loud closer together falls at once and comes back slowly. What is
# loud lifts it down this much later or less than its own level says.
_FORGOTTEN: Final = math.exp(-0.1 / 0.5)
_FOLLOWS_DB: Final = 4.0
# Rumble may go. What moves slower than about 40 Hz is taken out of the song before the look, and
# a filter that begins at 35 Hz still leaves so much of the rest.
_RUMBLE_DB: Final = 6.0
_FULL_SCALE: Final = 2.0**31
_LOWEST: Final = 1e-10
_ABOVE_NOISE: Final = 4


@dataclass(frozen=True, slots=True)
class _Course:
    """How loud a channel is from window to window: the sum of the squares of the picks of each,
    and the greatest square of them."""

    powers: list[float]
    tops: list[float]

    def reliable(self, windows: slice) -> float:
        """The power without the two loudest picks: a click that a pick of the song hits may lie
        between those of the new file."""

        return max(0.0, sum(self.powers[windows]) - _BY_CHANCE * max(self.tops[windows]))


def refuse_another_level(
    plan: SongPlan,
    song: SoundPicks,
    new: SoundPicks,
    *,
    quieter_db: float = 0,
    limiter_peaks: SoundPicks | None = None,
) -> None:
    """Refuse a new sound with a gap, or one that is louder or quieter than planned.

    ``song`` is the kept part without any step, at the new file's sample rate, and so much
    quieter (``quieter_db``) than it is."""

    windows = min(song.windows, new.windows)
    if abs(song.windows - new.windows) > 1:
        raise SoundUnlikeError("The new file has another length than the song.")
    rumble = plan.does(StepKind.RUMBLE)
    channels = [floats(kept, 0, windows * WINDOW) for kept in song.spread]
    sounds = _mixed(plan, channels)
    # Compare against the original channels too. An empty mix otherwise proves itself.
    if len(channels) != len(sounds) and lost_in_mix(_energy(channels), _energy(sounds)):
        raise SoundUnlikeError(LOST_MIX)
    own = least = [_course(sound) for sound in sounds]
    if rumble:
        close = _mixed(plan, [floats(kept, 0, len(kept) // 4) for kept in song.close])
        least = [_without_rumble(*channel) for channel in zip(sounds, own, close, strict=True)]
    lowest, highest = _planned(
        plan, song, least, quieter_db, beside=new.has_neighbours, limiter_peaks=limiter_peaks
    )
    floor = _floor(plan) * WINDOW
    lower = plan.audio.sample_rate_hz < plan.source.audio.sample_rate_hz
    if not rumble and not lower and len(song.spread) == len(new.spread):
        _refuse_silence(song, new, lowest)
    for channel, (one, low) in enumerate(zip(own, least, strict=True) if windows else ()):
        made = _course(floats(new.spread[channel], 0, windows * WINDOW))
        _refuse_gaps(new, low, made, lowest, floor)
        _refuse_levels(song, new, one, low, made, lowest, highest, floor)


def _refuse_silence(song: SoundPicks, new: SoundPicks, lowest: list[float]) -> None:
    """The picks miss the clicks of a song that has hardly anything else. The peaks don't.

    Only for a song that keeps all of its tones: one of high tones alone can go with a lower
    sample rate, and leaves a click where it began."""

    silent = 2 * new.peak(slice(None)) ** 2
    if any(
        song.reached(slice(number * _MOMENT, (number + 1) * _MOMENT)) ** 2 * share > silent
        for number, share in enumerate(lowest)
    ):
        raise SoundUnlikeError("The new file is almost silent, and the song isn't.")


def _refuse_gaps(
    new: SoundPicks, least: _Course, made: _Course, lowest: list[float], floor: float
) -> None:
    for number, share in enumerate(lowest):
        moment = slice(number * _MOMENT, (number + 1) * _MOMENT)
        expected = least.reliable(moment) * share
        if expected * _GAP > max(sum(made.powers[moment]), floor * _MOMENT):
            raise SoundUnlikeError(f"The new file has a gap at {new.at(moment.start)}.")


def _refuse_levels(
    song: SoundPicks,
    new: SoundPicks,
    own: _Course,
    least: _Course,
    made: _Course,
    lowest: list[float],
    highest: list[float],
    floor: float,
) -> None:
    lowest_of_song = highest_of_song = whole = missed = 0.0
    # Some of a loud sound before or after the song may be heard in its first and last half second.
    carried = max(highest[0], highest[-1]) * _BLOCK * WINDOW * _FULL_SCALE**2 * _RINGS
    carried = carried if new.has_neighbours else 0.0
    rings, hit = carried, 2 * carried**2
    for start in range(0, len(own.powers), _BLOCK):
        block = slice(start, start + _BLOCK)
        found = sum(made.powers[block])
        noise = floor * len(own.powers[block])
        low = stray = high = peak = 0.0
        for number in range(start // _MOMENT, min(len(lowest), (start + _BLOCK) // _MOMENT)):
            moment = slice(number * _MOMENT, (number + 1) * _MOMENT)
            low += sum(least.powers[moment]) * lowest[number]
            stray = max(stray, _BY_CHANCE * max(least.tops[moment]) * lowest[number])
            high += sum(own.powers[moment]) * highest[number]
            peak = max(peak, _BY_CHANCE * song.peak(moment) ** 2 * highest[number])
        if low > noise and found < low * _power(-_BLOCK_DB) - stray:
            raise SoundLevelError(f"The new file is too quiet at {new.at(start)}.")
        if start + _BLOCK + _MOMENT > len(own.powers):
            rings += carried
        if found > high * _power(_BLOCK_DB) + rings + noise + peak:
            raise SoundLevelError(f"The new file is too loud at {new.at(start)}.")
        rings = (high + peak) * _RINGS
        whole += found
        lowest_of_song += low
        highest_of_song += high
        missed += stray**2
        hit += peak**2
    noise = floor * len(own.powers)
    if lowest_of_song > noise and whole < lowest_of_song * _power(-_SONG_DB) - math.sqrt(missed):
        raise SoundLevelError("The new file is quieter than planned.")
    if whole > highest_of_song * _power(_SONG_DB) + noise + math.sqrt(hit):
        raise SoundLevelError("The new file is louder than planned.")


def _planned(
    plan: SongPlan,
    song: SoundPicks,
    channels: list[_Course],
    quieter_db: float,
    *,
    beside: bool,
    limiter_peaks: SoundPicks | None,
) -> tuple[list[float], list[float]]:
    """The least and the greatest share of its power that each tenth of a second may keep, as
    much as was read of it.

    ``beside``: other sounds play right before and after it. They may be as loud as can be."""

    windows = len(channels[0].powers)
    softer, stronger = _tone_db(plan)
    gain = plan.gain_db + plan.headroom_db
    nearer, limiter = plan.find(RangeStep), plan.find(LimiterStep)
    loudest = _FULL_SCALE**2 if beside else 0.0
    itself = _power(quieter_db)
    lowest, highest = [], []
    for start in range(0, windows, _MOMENT):
        moment = slice(start, start + _MOMENT)
        near = slice(max(0, start - _NEAR), start + _MOMENT + _NEAR)
        top = song.peak(near) * math.sqrt(itself)
        if beside and (start < _NEAR or near.stop > windows):
            top = max(top, _FULL_SCALE)
        low, high = gain + softer, gain + stronger
        if nearer is not None:
            loudest = max(loudest * _FORGOTTEN, top**2)
            power = max(sum(channel.powers[moment]) for channel in channels) * itself
            power /= _MOMENT * WINDOW
            low += _nearer_db(nearer.ratio, _decibels(loudest) + stronger)
            high += _nearer_db(nearer.ratio, _decibels(power) + softer - _FOLLOWS_DB)
        if plan.does(StepKind.RUMBLE):
            low -= _RUMBLE_DB
        if limiter is not None:
            # It turns a moment down by no more than its peak is above the ceiling.
            if limiter_peaks is None:
                peak = _decibels(top**2) + _LIMITER_DB
            else:
                peak = _decibels(limiter_peaks.peak(near) ** 2 * itself) + LIMITER_MARGIN_DB
            peak += high - plan.headroom_db
            low -= max(0.0, peak - limiter.ceiling_dbtp)
        lowest.append(_power(low + quieter_db))
        highest.append(_power(high + quieter_db))
    return lowest, highest


def _nearer_db(ratio: int, level_db: float) -> float:
    """What the Range step does to a sound of this level."""

    lift = (KEPT_DB - THRESHOLD_DB) * (1 - 1 / ratio)
    return lift - max(0.0, level_db - THRESHOLD_DB) * (1 - 1 / ratio)


def _tone_db(plan: SongPlan) -> tuple[float, float]:
    """The lowest and the highest place of the tone curve, in decibels."""

    tone = plan.find(ToneStep)
    if tone is None:
        return 0.0, 0.0
    rate = plan.source.audio.sample_rate_hz
    bands = effective_bands(tone.bands, rate)
    turns = [math.pi * 2 ** (-place / 12) for place in range(12 * 12)]
    turns += [min(math.pi, 2 * math.pi * band.hz / rate) for band in bands]
    curve = [sum(_bend_db(band, rate, turn) for band in bands) for turn in turns]
    return min(0.0, *curve), max(0.0, *curve)


def _bend_db(band: ToneBand, rate: int, turn: float) -> float:
    """What a bend does to the tone that turns so far from one sample to the next.

    The usual formulas for such filters (R. Bristow-Johnson)."""

    if band.hz > HIGHEST_BEND * rate and band.shape != "low_shelf":
        return 0.0
    bend = 2 * math.pi * min(band.hz, HIGHEST_BEND * rate) / rate
    size = 10 ** (band.gain_db / 40)
    wide = math.sin(bend) / (2 * band.width)
    if band.shape == "peak":
        above = (1 + wide * size, -2 * math.cos(bend), 1 - wide * size)
        below = (1 + wide / size, -2 * math.cos(bend), 1 - wide / size)
    else:
        side = 1 if band.shape == "low_shelf" else -1
        more, less, mild = size + 1, side * (size - 1), 2 * math.sqrt(size) * wide
        middle = math.cos(bend)
        above = (
            size * (more - less * middle + mild),
            2 * size * (less - more * middle),
            size * (more - less * middle - mild),
        )
        below = (
            more + less * middle + mild,
            -2 * (less + more * middle),
            more + less * middle - mild,
        )
    first, second = cmath.exp(-1j * turn), cmath.exp(-2j * turn)
    up = abs(above[0] + above[1] * first + above[2] * second)
    down = abs(below[0] + below[1] * first + below[2] * second)
    return 20 * math.log10(max(up, _LOWEST) / max(down, _LOWEST))


def _decibels(power: float) -> float:
    return 10 * math.log10(max(power / _FULL_SCALE**2, _LOWEST**2))


def _floor(plan: SongPlan) -> float:
    """The power of a sample below which the rounding of the new file may hide or make a sound."""

    bits = plan.audio.encoded_sample_bits or plan.audio.pcm_sample_bits
    step = 2.0 ** (1 - bits) if bits and plan.audio.target.lossless else 0.0
    return max(_ABOVE_NOISE * step * step / 4, _LOWEST) * _FULL_SCALE**2


def _energy(channels: list[list[float]]) -> float:
    count = sum(map(len, channels))
    return sum(math.sumprod(c, c) for c in channels) / _FULL_SCALE**2 / max(count, 1)


def _mixed(plan: SongPlan, own: list[list[float]]) -> list[list[float]]:
    """The song's channels, mixed to those of the new file."""

    if len(own) == plan.audio.channels:
        return own
    mixes = shares(plan.source.audio.speakers, len(own), plan.audio.channels)
    return [[math.sumprod(mix, picks) for picks in zip(*own, strict=True)] for mix in mixes]


def _course(sound: list[float]) -> _Course:
    powers, tops = [], []
    for start in range(0, len(sound), WINDOW):
        picks = sound[start : start + WINDOW]
        powers.append(math.sumprod(picks, picks))
        tops.append(max(max(picks), -min(picks)) ** 2)
    return _Course(powers, tops)


def _without_rumble(sound: list[float], own: _Course, close: list[float]) -> _Course:
    """What is left for certain when the deepest sounds go.

    Between the picks a high tone can pass for a deep one. In samples that follow each other it
    can't: they differ too much."""

    powers = []
    for window, power in enumerate(own.powers):
        picks = sound[window * WINDOW : (window + 1) * WINDOW]
        quick = close[window // 2 * NINE : (window // 2 + 1) * NINE]
        steps = [(two - one) ** 2 for one, two in pairwise(quick)]
        high = max((quick[-1] - quick[0]) ** 2, sum(steps) / len(steps)) / 8 * WINDOW
        slow = sum(math.sumprod(picks, curve) ** 2 for curve in _SLOW)
        powers.append(min(power, max(power - slow, high)))
    return _Course(powers, [min(pair) for pair in zip(own.tops, powers, strict=True)])


def _slow() -> tuple[list[float], ...]:
    """What a window holds of a sound that hardly moves in it: a constant, a slope and a bend."""

    found: list[list[float]] = []
    for power in range(3):
        curve = [((2 * place + 1) / WINDOW - 1) ** power for place in range(WINDOW)]
        for other in found:
            share = math.sumprod(curve, other)
            curve = [one - share * two for one, two in zip(curve, other, strict=True)]
        size = math.sqrt(math.sumprod(curve, curve))
        found.append([value / size for value in curve])
    return tuple(found)


def _power(decibels: float) -> float:
    return 10 ** (decibels / 10)


_SLOW: Final = _slow()
