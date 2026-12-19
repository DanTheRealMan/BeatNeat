"""Line a file up with another copy of its song, and hear another song at its edge (0.9.1).

A radio recording can start with the end of the song before it and stop in the middle of its own.
:func:`compare_edges` takes the whole reads (``audio/edge_audio``) of the file and of another copy
of the same recording and answers, for the start and for the end, how much the file has that the
copy has not, where its own song begins and whether the rest is another song.

* **Lined up by what changes, not by the waveform.** A broadcast is equalised, compressed and
  phase-rotated, and an old transfer runs a little fast, so two copies of one recording can share
  no waveform at all. Their spectra still change at the same moments: the two are compared by the
  10 ms steps of twenty log bands (:func:`_changes`). Where the waveforms do agree, the result is
  refined to the sample.
* **The end is the start played backwards.** The same code measures both.
* **Every channel is heard.** The levels are the louder channel's and the spectra the sum of both,
  so an intro in opposite phase, which a mix to mono would cancel, is music like any other.
* **Where the songs overlap** the bands of the file are not what the copy explains until the
  other song has gone (:func:`_other_gone`). At a hard switch that is the switch itself: nothing
  is said to overlap. In doubt the cut lies on the other song's side.
* **A break** is a stretch far quieter than both songs, so the hiss or hum of a broadcast hides
  none.
* **Another song or the same one.** The part the copy has not is compared with the song itself by
  its mean spectrum, its pitch classes, its tempo and its key.

NumPy is the optional audio-analysis add-on: :func:`comparison_available` says whether it is there.
Nothing here reads a file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import cache
from typing import TYPE_CHECKING, Any, Final

from beatneat.audio.content_signal import speech_share
from beatneat.audio.edge_audio import WholeRead
from beatneat.audio.tempo_signal import SAMPLE_RATE as RATE
from beatneat.audio.tempo_signal import analysis_available, pulse_and_key
from beatneat.domain.edge_silence import DIGITAL_ZERO_DB
from beatneat.domain.trim_evidence import EdgeEvidence, SoundChange

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    # The heard channels side by side, one row for each moment.
    type Samples = NDArray[np.float32]
    type Grid = NDArray[np.float32]

_HOP: Final = 110  # 10 ms at 11,025 Hz
_STEP_SECONDS: Final = _HOP / RATE
_WINDOW: Final = 512
_BANDS: Final = 20
_BAND_RANGE: Final = (120.0, 5_000.0)
_QUIETEST_BAND_DB: Final = -75.0
_MEAN_FRAMES: Final = 60
# The stretch of the copy that is looked for: past any overlap at its edge.
_ANCHOR_FROM: Final = 8.0
_ANCHOR_SECONDS: Final = 15.0
_SEARCH_SECONDS: Final = 4.0
# Two copies of one recording reach 0.85 and more, however they were processed; other audio
# stays under 0.4.
MATCH: Final = 0.70
# Less is enough to look closer for a difference in speed, which blurs a long comparison.
_SOME_MATCH: Final = 0.45
_SPEED_PARTS: Final = 5
_SPEED_REACH: Final = 12
# A half second of the file belongs to the song when its steps agree this much with the copy's.
_AGREE: Final = 0.55
_AGREE_WINDOW: Final = 50
_AGREE_STEP: Final = 10
_AGREE_RUN: Final = 8
# How far each band of the file lies above the copy's. Its own offset (equalisation) and how much
# the two usually differ there come from these seconds of the song after the first agreement.
_MOST_APART_DB: Final = 20.0
_LEAST_USUAL_DB: Final = 0.3
_MOST_TIMES: Final = 12.0
_SETTLED_FROM: Final = 5.0
_SETTLED_SECONDS: Final = 10.0
# Another song is there while the bands hold so many times more than usual.
_MORE_THAN_USUAL: Final = 1.4
_AT_LEAST_TIMES: Final = 0.07
_SMOOTH: Final = 41
_MEAN: Final = [1 / _SMOOTH] * _SMOOTH
# It may fall silent for so long and go on; a shorter overlap than this is the blur of a switch.
_STILL_THERE_SECONDS: Final = 1.5
_SWITCH_SECONDS: Final = 0.25
# How far into the song another one may still be heard.
_OVERLAP_SECONDS: Final = 20.0
_HEARD_DB: Final = -50.0
_SILENT_DB: Final = -60.0
# The copy's song begins where it rises above its silence, however quiet its intro is.
_QUIETEST_SOUND_DB: Final = -75.0
# A break lies this far under both songs, between these levels.
_BREAK_MARGIN_DB: Final = 30.0
_LOUDEST_BREAK_DB: Final = -42.0
_PAUSE_SECONDS: Final = 0.1
# The song's first note can reach this many steps back from where it is first heard.
_ONSET_STEPS: Final = 2
_WAVEFORM_AGREES: Final = 0.5
_WAVEFORM_REACH: Final = 0.02
# Two channels whose difference holds less than this share of their power are one.
_SAME_CHANNEL: Final = 1e-4
_TIMBRE_SECONDS: Final = 10.0
_EDGE_SECONDS: Final = 4


def comparison_available() -> bool:
    """Whether the audio-analysis add-on is installed."""

    return analysis_available()


@dataclass(frozen=True, slots=True)
class EdgeComparison:
    """Both edges of one file against one other copy."""

    start: EdgeEvidence
    end: EdgeEvidence
    match: float


def heard(data: bytes, sample_rate: int, channels: int) -> Samples:
    """The channels at 11,025 Hz, side by side: one when they all say the same, else the left
    and the right half. Row ``k`` is the moment ``k / 11025``."""

    import numpy as np

    pcm = np.frombuffer(data, dtype="<i2").reshape(-1, channels).astype(np.float32)
    pcm /= np.float32(32_768)
    if not len(pcm):
        return pcm[:, :1]
    if channels > 2:
        pcm = np.stack((pcm[:, ::2].mean(axis=1), pcm[:, 1::2].mean(axis=1)), axis=1)
    if channels > 1:
        apart = float(np.square(pcm[:, 0] - pcm[:, 1]).sum(dtype=np.float64))
        if apart <= _SAME_CHANNEL * float(np.square(pcm).sum(dtype=np.float64)):
            pcm = pcm[:, :1]
    return np.stack([_at_rate(pcm[:, channel], sample_rate) for channel in range(pcm.shape[1])], 1)


def _one(samples: Samples) -> Samples:
    """One channel for what hears only one: the mix, or the louder channel where the mix would
    cancel it."""

    import numpy as np

    if samples.shape[1] == 1:
        return samples[:, 0]
    mixed: Samples = samples.mean(axis=1)
    power = np.square(samples, dtype=np.float64).sum(axis=0)
    if float(np.square(mixed, dtype=np.float64).sum()) >= 0.1 * float(power.max()):
        return mixed
    loudest: Samples = samples[:, int(np.argmax(power))]
    return loudest


def _at_rate(mixed: Samples, sample_rate: int) -> Samples:
    import numpy as np

    if sample_rate == RATE or not len(mixed):
        return mixed
    places = np.arange(int(len(mixed) * RATE / sample_rate)) * (sample_rate / RATE)
    values: Samples
    if sample_rate < RATE:
        values = np.interp(places, np.arange(len(mixed)), mixed).astype(np.float32)
        return values
    # A low-pass filter worked out only at the samples that are kept.
    ratio = sample_rate / RATE
    reach = math.ceil(8 * ratio)
    points = np.arange(-reach, reach + 1)
    curve = np.sinc(points / ratio * 0.95) * np.hamming(len(points))
    taps = (curve / curve.sum()).astype(np.float32)
    padded = np.pad(mixed, (reach, reach + 1))
    windows = np.lib.stride_tricks.sliding_window_view(padded, len(taps))
    nearest = np.floor(places).astype(np.intp)
    share = (places - nearest).astype(np.float32)
    values = windows[nearest] @ taps
    if share.any():
        values = values * (1 - share) + (windows[nearest + 1] @ taps) * share
    return values


def compare_edges(
    file: WholeRead, copy: WholeRead, *, extra_start: float, extra_end: float
) -> EdgeComparison | None:
    """What ``file`` has at its edges that ``copy`` has not; None when the two do not line up.

    ``extra_start`` and ``extra_end`` are the seconds the stored fingerprints and lengths
    expect (negative: the file begins later or stops earlier than the copy)."""

    if file.state != "read" or copy.state != "read":
        return None
    start = _compare(
        heard(file.head, file.sample_rate, file.channels),
        heard(copy.head, copy.sample_rate, copy.channels),
        extra_start,
    )
    end = _compare(
        heard(file.tail, file.sample_rate, file.channels)[::-1],
        heard(copy.tail, copy.sample_rate, copy.channels)[::-1],
        extra_end,
    )
    if start is None or end is None:
        return None
    return EdgeComparison(start[0], end[0], round(min(start[1], end[1]), 2))


def pause_change(samples: Samples, pause: tuple[float, float]) -> EdgeEvidence:
    """The edge of a file without another copy, split at a pause: ``samples`` run from the edge
    inward, the part before the pause may be another song."""

    level = _levels(samples)
    last = round(pause[1] / _STEP_SECONDS)
    evidence, _ = _evidence(
        samples, level, first_sound=last, agreed=last, own_start=0, copy_level=None
    )
    return replace(
        evidence,
        other_ends_seconds=round(pause[0], 3),
        pause_seconds=round(pause[1] - pause[0], 2),
    )


def _compare(file: Samples, copy: Samples, near: float) -> tuple[EdgeEvidence, float] | None:
    file_bands, copy_bands = _band_levels(file), _band_levels(copy)
    file_steps, copy_steps = _changes(file_bands), _changes(copy_bands)
    found = _line_up(file_steps, copy_steps, near)
    if found is None:
        return None
    line, match = found
    copy_level = _levels(copy)
    file_level = _levels(file)
    sound = _first(copy_level, _QUIETEST_SOUND_DB)
    if sound is None:
        return None
    first_sound = sound + line.at(sound)
    if first_sound <= 0:
        # The file begins inside the song: nothing of another song can be at this edge.
        return (
            EdgeEvidence(
                extra_seconds=round(first_sound * _STEP_SECONDS, 2),
                abrupt=_abrupt(file_level),
                copy_natural=_natural(copy_level),
            ),
            match,
        )
    agreed = _agreed(file_steps, copy_steps, copy_level, line, sound)
    if agreed is None:
        return None
    fine = _refined(_one(file), _one(copy), line.at(agreed), agreed)
    agreed = _other_gone(file_bands, copy_bands, line, sound, agreed)
    evidence, _ = _evidence(
        file,
        file_level,
        first_sound=first_sound,
        agreed=agreed + line.at(agreed),
        own_start=fine,
        copy_level=copy_level,
    )
    own_edge = _noisy(copy[sound * _HOP : sound * _HOP + _EDGE_SECONDS * RATE])
    if own_edge is not None and own_edge > (evidence.noise or 0.0):
        # The song itself begins or ends in applause: what comes before it is the same crowd.
        evidence = replace(evidence, noise=own_edge)
    return evidence, match


def _evidence(
    file: Samples,
    level: Grid,
    *,
    first_sound: int,
    agreed: int,
    own_start: int,
    copy_level: Grid | None,
) -> tuple[EdgeEvidence, int]:
    """Describe what lies before the song. ``own_start`` corrects the 10 ms steps to samples."""

    import numpy as np

    before = level[: max(1, first_sound)]
    loud = before > _break_db(before, level[agreed : agreed + round(_EDGE_SECONDS / _STEP_SECONDS)])
    onset = max(0, first_sound - _ONSET_STEPS)
    if onset and not loud[onset - 1]:
        loud[onset:] = False
    heard = np.flatnonzero(loud)
    last_heard = int(heard[-1]) + 1 if len(heard) else 0
    pause = max(0, first_sound - last_heard)
    extra = file[: first_sound * _HOP]
    from_seconds = max(0.0, first_sound * _STEP_SECONDS - _TIMBRE_SECONDS)
    foreign = file[int(from_seconds * RATE) : last_heard * _HOP]
    song = file[agreed * _HOP : agreed * _HOP + round((_TIMBRE_SECONDS + 2) * RATE)]
    # Two songs with silence between them do not overlap.
    overlap = max(0, agreed - first_sound) if pause * _STEP_SECONDS < _PAUSE_SECONDS else 0
    evidence = EdgeEvidence(
        extra_seconds=round((first_sound * _HOP + own_start) / RATE, 3),
        heard_seconds=round(float(np.count_nonzero(before > _HEARD_DB)) * _STEP_SECONDS, 2),
        other_ends_seconds=round(last_heard * _STEP_SECONDS, 3),
        overlap_seconds=round(overlap * _STEP_SECONDS, 2) if overlap > 1 else 0.0,
        pause_seconds=round(pause * _STEP_SECONDS, 2),
        abrupt=_abrupt(level),
        copy_natural=None if copy_level is None else _natural(copy_level),
        speech=_speech(extra),
        noise=_noisy(foreign),
        change=sound_change(foreign, song),
    )
    return evidence, overlap


def _break_db(before: Grid, after: Grid) -> float:
    """Under this level nothing of either song is heard."""

    import numpy as np

    sounds = [part[part > _SILENT_DB] for part in (before, after)]
    loud = [float(np.percentile(part, 75)) for part in sounds if len(part)]
    if not loud:
        return _SILENT_DB
    return min(_LOUDEST_BREAK_DB, max(_SILENT_DB, min(loud) - _BREAK_MARGIN_DB))


def sound_change(first: Samples, second: Samples) -> SoundChange | None:
    """How differently two stretches sound, or None when one is too short or too quiet."""

    import numpy as np

    one, two = _timbre(first), _timbre(second)
    if one is None or two is None:
        return None
    distance = float(np.sqrt(np.square(one - two).mean()))
    here, there = _pitch_classes(first), _pitch_classes(second)
    harmony = None
    if here is not None and there is not None:
        a, b = here - here.mean(), there - there.mean()
        size = float(np.sqrt(np.square(a).sum() * np.square(b).sum()))
        harmony = round(float((a * b).sum()) / size, 2) if size > 0 else None
    tempo = [pulse_and_key(_one(part)) for part in (first, second)]
    return SoundChange(
        timbre_db=round(distance, 1),
        harmony=harmony,
        tempos=(tempo[0][0], tempo[1][0]),
        keys=(tempo[0][1], tempo[1][1]),
    )


# -- the steps of the spectrum ---------------------------------------------------------------------


@cache
def _band_weights() -> Grid:
    import numpy as np

    bins = np.fft.rfftfreq(_WINDOW, 1 / RATE)
    edges = np.geomspace(*_BAND_RANGE, _BANDS + 2)
    weights = np.zeros((_BANDS, len(bins)), np.float32)
    for band in range(_BANDS):
        low, middle, high = edges[band : band + 3]
        weights[band] = np.clip(
            np.minimum((bins - low) / (middle - low), (high - bins) / (high - middle)), 0, None
        )
        if not weights[band].any():
            weights[band][int(np.argmin(np.abs(bins - middle)))] = 1
    shares: Grid = weights / weights.sum(axis=1, keepdims=True)
    return shares


def _spectrum(samples: Samples) -> Grid:
    """The power of each FFT bin per 10 ms, the mean of the channels, the frame centred on its
    moment."""

    import numpy as np

    window = np.hanning(_WINDOW).astype(np.float32)
    whole: NDArray[np.floating[Any]] | float = 0.0
    for channel in samples.T:
        padded = np.pad(channel, (_WINDOW // 2, _WINDOW // 2))
        frames = np.lib.stride_tricks.sliding_window_view(padded, _WINDOW)[::_HOP]
        power = np.square(np.abs(np.fft.rfft(frames * window, axis=1)))
        whole = whole + power
    scaled: Grid = (whole / (samples.shape[1] * window.sum() ** 2 / 4)).astype(np.float32)
    return scaled


def _band_levels(samples: Samples) -> Grid:
    import numpy as np

    levels: Grid = 10 * np.log10(_spectrum(samples) @ _band_weights().T + 1e-9)
    return levels


def _changes(bands: Grid) -> Grid:
    """Each band's level against its own mean over about half a second: equalisation,
    loudness and compression fall away, what begins and stops stays."""

    import numpy as np

    levels = np.maximum(bands, _QUIETEST_BAND_DB)
    half = _MEAN_FRAMES // 2
    padded = np.pad(levels, ((half + 1, half), (0, 0)), mode="edge").astype(np.float64)
    sums = np.cumsum(padded, axis=0)
    means = (sums[_MEAN_FRAMES:] - sums[:-_MEAN_FRAMES]) / _MEAN_FRAMES
    steps: Grid = (levels - means[: len(levels)]).astype(np.float32)
    return steps


@dataclass(frozen=True, slots=True)
class _Line:
    """Where the copy's steps lie in the file. One of the two can run a little faster, so the
    distance changes by ``slope`` a step; ``offset`` holds at the step ``middle``."""

    offset: int
    slope: float = 0.0
    middle: int = 0

    def at(self, place: int) -> int:
        return self.offset + round(self.slope * (place - self.middle))


def _line_up(file: Grid, copy: Grid, near: float) -> tuple[_Line, float] | None:
    """Where the copy's song lies in the file, and how well the two agree there."""

    import numpy as np

    first = max(_ANCHOR_FROM, _ANCHOR_FROM - near)
    start = round(first / _STEP_SECONDS)
    anchor = copy[start : start + round(_ANCHOR_SECONDS / _STEP_SECONDS)]
    if len(anchor) < round(_ANCHOR_SECONDS / _STEP_SECONDS / 2):
        return None
    size = float(np.sqrt(np.square(anchor).sum()))
    if size <= 0:
        return None
    low = max(0, start + round((near - _SEARCH_SECONDS) / _STEP_SECONDS))
    high = min(len(file) - len(anchor), start + round((near + _SEARCH_SECONDS) / _STEP_SECONDS))
    best: tuple[int, float] | None = None
    energy = np.concatenate(([0.0], np.cumsum(np.square(file).sum(axis=1, dtype=np.float64))))
    for place in range(low, high + 1):
        there = math.sqrt(max(1e-9, energy[place + len(anchor)] - energy[place]))
        value = float(np.vdot(file[place : place + len(anchor)], anchor)) / (size * there)
        if best is None or value > best[1]:
            best = place - start, value
    if best is None or best[1] < _SOME_MATCH:
        return None
    line, match = _speed(file, anchor, start, best[0], best[1])
    return (line, round(match, 2)) if match >= MATCH else None


def _speed(file: Grid, anchor: Grid, start: int, offset: int, match: float) -> tuple[_Line, float]:
    """The line through the parts of the anchor, each of which is looked for on its own: a
    transfer that runs a little fast moves the last one further than the first."""

    import numpy as np

    length = len(anchor) // _SPEED_PARTS
    places: list[int] = []
    moved: list[int] = []
    shares: list[float] = []
    for part in range(_SPEED_PARTS):
        steps = anchor[part * length : (part + 1) * length]
        size = float(np.sqrt(np.square(steps).sum()))
        best: tuple[float, int] | None = None
        for lag in range(-_SPEED_REACH, _SPEED_REACH + 1):
            there = start + offset + part * length + lag
            if there < 0 or there + length > len(file) or size <= 0:
                continue
            ours = file[there : there + length]
            value = float(np.vdot(ours, steps)) / (
                size * math.sqrt(float(np.square(ours).sum()) + 1e-9)
            )
            if best is None or value > best[0]:
                best = value, lag
        if best is None or best[0] < MATCH:
            return _Line(offset), match
        places.append(start + part * length + length // 2)
        moved.append(best[1])
        shares.append(best[0])
    slope, _ = np.polyfit(places, moved, 1)
    middle = places[len(places) // 2]
    line = _Line(offset + moved[len(places) // 2], float(slope), middle)
    straight = all(
        abs(line.at(place) - offset - lag) <= 1 for place, lag in zip(places, moved, strict=True)
    )
    if not straight or max(moved) - min(moved) <= 1:
        return _Line(offset), max(match, 0.0)
    return line, float(np.mean(shares))


def _agreed(file: Grid, copy: Grid, copy_level: Grid, line: _Line, sound: int) -> int | None:
    """The first step of the copy from which its song is recognised in the file: the first
    :data:`_AGREE_RUN` windows that agree."""

    import numpy as np

    found: list[tuple[int, float | None]] = []
    limit = sound + round((_OVERLAP_SECONDS + _SETTLED_SECONDS) / _STEP_SECONDS)
    first = max(sound, -line.at(sound))
    for place in range(first, min(limit, len(copy) - _AGREE_WINDOW), _AGREE_STEP):
        there = place + line.at(place)
        if there < 0:
            continue
        if there + _AGREE_WINDOW > len(file):
            break
        theirs = copy[place : place + _AGREE_WINDOW]
        if float(np.median(copy_level[place : place + _AGREE_WINDOW])) < _HEARD_DB:
            # Too quiet to tell: it neither proves nor refutes the song.
            found.append((place, None))
            continue
        ours = file[there : there + _AGREE_WINDOW]
        size = math.sqrt(float(np.square(ours).sum()) * float(np.square(theirs).sum()))
        found.append((place, float(np.vdot(ours, theirs)) / size if size > 0 else 0.0))
    run = 0
    for index, (_place, share) in enumerate(found):
        run = run + 1 if share is None or share >= _AGREE else 0
        if run >= _AGREE_RUN:
            begun = found[index - run + 1][0]
            return begun if begun - sound <= _OVERLAP_SECONDS / _STEP_SECONDS else None
    return None


def _other_gone(file: Grid, copy: Grid, line: _Line, sound: int, agreed: int) -> int:
    """The step of the copy from which its song is alone in the file: ``sound`` itself at a hard
    switch. Both are the plain levels of the bands."""

    import numpy as np

    def of(first: int, last: int) -> tuple[Grid, Grid]:
        places = np.arange(max(first, 0), min(last, len(copy)))
        there = places + np.array([line.at(int(place)) for place in places], dtype=np.intp)
        inside = (there >= 0) & (there < len(file))
        return file[there[inside]], copy[places[inside]]

    settled = agreed + round(_SETTLED_FROM / _STEP_SECONDS)
    ours, theirs = of(settled, settled + round(_SETTLED_SECONDS / _STEP_SECONDS))
    if len(ours) < round(1 / _STEP_SECONDS):
        return agreed
    clear = np.where(theirs > _QUIETEST_BAND_DB + 10, ours - theirs, np.nan)
    known = np.isfinite(clear).sum(axis=0) >= max(1, len(clear) // 10)
    if not known.any():
        return agreed
    offsets = np.zeros(copy.shape[1], np.float32)
    offsets[known] = np.nanmedian(clear[:, known], axis=0)

    def above(mine: Grid, explained: Grid) -> Grid:
        told = np.maximum(explained + offsets, _QUIETEST_BAND_DB)
        more: Grid = np.clip(mine - told, -_MOST_APART_DB, _MOST_APART_DB)[:, known]
        return more

    usually = np.abs(above(ours, theirs)).mean(axis=0) + _LEAST_USUAL_DB

    def unexplained(mine: Grid, explained: Grid) -> Grid:
        times = np.clip(above(mine, explained) / usually, 0, _MOST_TIMES).mean(axis=1)
        padded = np.pad(times, _SMOOTH // 2, mode="edge")
        smooth: Grid = np.convolve(padded, _MEAN, "valid").astype(np.float32)
        return smooth

    usual = float(np.quantile(unexplained(ours, theirs), 0.99))
    mine, explained = of(sound, agreed + round(_SETTLED_FROM / _STEP_SECONDS))
    if not len(mine):
        return agreed
    present = np.flatnonzero(
        unexplained(mine, explained) > _MORE_THAN_USUAL * usual + _AT_LEAST_TIMES
    )
    gone = 0
    for place in present:
        if place - gone > _STILL_THERE_SECONDS / _STEP_SECONDS:
            break
        gone = int(place) + 1
    return sound if gone * _STEP_SECONDS < _SWITCH_SECONDS else sound + gone


def _refined(file: Samples, copy: Samples, offset: int, agreed: int) -> int:
    """The samples (at 11,025 Hz) to add to ``offset`` steps when the waveforms agree; 0 when
    they do not (the 10 ms steps stand)."""

    import numpy as np

    start = (agreed + round(1 / _STEP_SECONDS)) * _HOP
    part = copy[start : start + 2 * RATE]
    reach = round(_WAVEFORM_REACH * RATE)
    place = start + offset * _HOP - reach
    there = file[max(0, place) : max(0, place) + len(part) + 2 * reach]
    if place < 0 or len(part) < RATE or len(there) < len(part) + 2 * reach:
        return 0
    size = 1 << (len(there) + len(part)).bit_length()
    product = np.fft.irfft(np.fft.rfft(there, size) * np.conj(np.fft.rfft(part, size)), size)
    values = product[: 2 * reach + 1]
    energy = np.concatenate(([0.0], np.cumsum(np.square(there, dtype=np.float64))))
    norms = np.sqrt((energy[len(part) :] - energy[: -len(part)])[: 2 * reach + 1])
    scale = norms * math.sqrt(float(np.square(part, dtype=np.float64).sum())) + 1e-9
    shares = np.abs(values / scale)
    best = int(np.argmax(shares))
    return best - reach if float(shares[best]) >= _WAVEFORM_AGREES else 0


# -- what a stretch sounds like --------------------------------------------------------------------


def _levels(samples: Samples) -> Grid:
    """The level of each 10 ms in dBFS, the louder channel's. A constant offset is no sound."""

    import numpy as np

    count = len(samples) // _HOP
    shaped = samples[: count * _HOP].reshape(count, _HOP, samples.shape[1])
    power = np.var(shaped, axis=1, dtype=np.float64).max(axis=1)
    levels: Grid = np.maximum(10 * np.log10(power + 1e-15), DIGITAL_ZERO_DB).astype(np.float32)
    return levels


def _first(level: Grid, threshold: float) -> int | None:
    import numpy as np

    places = np.flatnonzero(level > threshold)
    return int(places[0]) if len(places) else None


def _abrupt(level: Grid) -> bool:
    """The file begins in the middle of sound."""

    import numpy as np

    if not len(level):
        return False
    song = float(np.percentile(level, 75))
    return float(level[:10].max()) > max(-45.0, song - 30.0)


def _natural(level: Grid) -> bool:
    """The copy begins out of silence: it was not cut into itself."""

    return bool(len(level)) and float(level[:2].max()) < _HEARD_DB


def _timbre(samples: Samples) -> Grid | None:
    """The mean shape of the spectrum, without its level."""

    import numpy as np

    if len(samples) < RATE // 2:
        return None
    levels = _band_levels(samples)
    loud = levels[levels.max(axis=1) > _SILENT_DB]
    if len(loud) < 50:
        return None
    mean = loud.mean(axis=0)
    shape: Grid = (mean - mean.mean()).astype(np.float32)
    return shape


def _pitch_classes(samples: Samples) -> Grid | None:
    import numpy as np

    size = 4_096
    if len(samples) < 2 * size:
        return None
    window = np.hanning(size).astype(np.float32)
    spectrum = np.zeros(())
    for channel in samples.T:
        frames = np.lib.stride_tricks.sliding_window_view(channel, size)[:: size // 2]
        spectrum = spectrum + np.abs(np.fft.rfft(frames * window, axis=1))
    hertz = np.fft.rfftfreq(size, 1 / RATE)
    tonal = (hertz > 80) & (hertz < 2_000)
    classes = np.rint(69 + 12 * np.log2(hertz[tonal] / 440)).astype(np.intp) % 12
    total = np.zeros(12)
    for row in spectrum[:, tonal]:
        weight = float(row.sum())
        if weight > 1e-3:
            total += np.bincount(classes, weights=row / weight, minlength=12)
    size_of_all = float(total.sum())
    if size_of_all <= 0:
        return None
    shares: Grid = (total / size_of_all).astype(np.float32)
    return shares


def _noisy(samples: Samples) -> float | None:
    """How noise-like the stretch is (its spectral flatness): applause and crowd noise are flat,
    music and speech have peaks."""

    import numpy as np

    if len(samples) < RATE:
        return None
    power = _spectrum(samples)[:, 14:233]  # 300 Hz to 5 kHz
    loud = power[power.mean(axis=1) > 1e-9] + 1e-12
    if len(loud) < 50:
        return None
    flatness = np.exp(np.log(loud).mean(axis=1)) / loud.mean(axis=1)
    return round(float(np.median(flatness)), 2)


def _speech(samples: Samples) -> float | None:
    import numpy as np

    if len(samples) < RATE:
        return None
    values = np.clip(_one(samples) * 32_767, -32_768, 32_767).astype(int).tolist()
    share = speech_share(values, RATE)
    return None if share is None else round(share, 2)


__all__ = [
    "MATCH",
    "EdgeComparison",
    "compare_edges",
    "comparison_available",
    "heard",
    "pause_change",
    "sound_change",
]
