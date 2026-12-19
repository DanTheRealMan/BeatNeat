"""Where the sound of a song begins and ends, from the levels of its first and last part (0.9.1).

The input is the level of successive 10 ms frames in dBFS, **outermost first**: the first frame is
the file's first one for its start, and its last one for its end (the caller reverses those).
:func:`edge_silence` walks inward from the edge and answers how much of it is silence:

* **The level is the song's own.** The quiet stretch settles to a floor: digital silence, or the
  hiss, hum or surface noise of the recording. Only frames within :data:`FLOOR_MARGIN_DB` of that
  floor are silence, so a fade counts as music until it has reached the floor. The chosen level
  (``audio_trim_silence_level_db``) is how loud that floor may be.
* **Digital silence and near silence are told apart.** Near silence (a floor that is not digital)
  only counts while it is steady: a stretch that still falls or rises is a fade, and one whose
  level moves about is quiet music.
* **A click is not music.** Up to :data:`MAXIMUM_CLICKS` bursts of a few hundredths of a second,
  each on its own for a second, are passed over and reported, when they are broadband. A longer
  burst, one with a pitch, a third one or one shortly before the music (a count-in) is part of
  the song.
* **A tone is not noise.** Levels alone cannot tell a held quiet chord from hiss, so the caller
  gives the sound itself (:class:`QuietSound`): a stretch with a pitch is music, and one with a
  trace of it, with mains hum, or that cannot be heard is in ``doubt``.

Pure arithmetic: nothing here reads a file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from statistics import median
from typing import Final, Literal, Protocol

FRAME_SECONDS: Final = 0.010
FRAMES_A_SECOND: Final = 100
DIGITAL_ZERO_DB: Final = -150.0
# A floor at or under this is digital silence: the last bits of a 16-bit decode, or exact zeros.
DIGITAL_FLOOR_DB: Final = -84.0
# How far above the floor a frame may be and still be the floor.
FLOOR_MARGIN_DB: Final = 6.0
# Silence is at least this much quieter than the song: a very quiet recording keeps its music.
SONG_MARGIN_DB: Final = 30.0
# The loudest floor the setting can allow. A stretch is measured once against it, and a lower
# setting only leaves louder floors out, so changing the setting reads no file again.
LOUDEST_FLOOR_DB: Final = -40.0
# Digital silence lies this far under the song: less is the quiet passage of a quiet recording.
DIGITAL_MARGIN_DB: Final = 50.0
# A burst this short, alone for CLICK_ALONE_SECONDS on both sides, is a click.
CLICK_SECONDS: Final = 0.04
CLICK_ALONE_SECONDS: Final = 1.0
MAXIMUM_CLICKS: Final = 2
# Near silence is steady: its 100 ms levels stay within this, and its ends agree within this.
STEADY_SPREAD_DB: Final = 6.0
STEADY_TREND_DB: Final = 3.0
# Under this there is nothing to judge (the shortest setting is one second).
MINIMUM_SECONDS: Final = 0.5
_JUDGED_FRAMES: Final = round(MINIMUM_SECONDS / FRAME_SECONDS)

# The share of its power that a stretch holds in narrow peaks: a chord nearly all of it, noise
# none. Peaks under HUM_BELOW_HZ alone are hum or rumble.
TONE_SHARE: Final = 0.5
TRACE_OF_TONE_SHARE: Final = 0.1

type SilenceKind = Literal["digital", "near"]
# Why a quiet stretch may be more than silence: a trace of a tone, hum, or not heard at all.
type Doubt = Literal["tone", "hum", "unheard"]


def frame_place(frame: int, sample_rate: int) -> int:
    """The sample at which this 10 ms frame begins."""

    return frame * sample_rate // FRAMES_A_SECOND


def whole_frames(samples: int, sample_rate: int) -> int:
    """How many whole 10 ms frames so many samples hold."""

    return ((samples + 1) * FRAMES_A_SECOND - 1) // sample_rate


@dataclass(frozen=True, slots=True)
class Pitch:
    """The share of a stretch's power that lies in narrow peaks: above the range of hum, and
    within it."""

    tone: float
    hum: float = 0.0


class QuietSound(Protocol):
    """The sound itself of one edge, in the frames of its levels (outermost first)."""

    def pitch(self, first: int, last: int) -> Pitch | None:
        """What the frames ``first`` to ``last`` (past the end) hold; None: not heard."""


@dataclass(frozen=True, slots=True)
class EdgeSilence:
    """The silence at one edge. ``seconds`` runs from the edge to the first sound of the song."""

    seconds: float
    kind: SilenceKind
    floor_db: float
    clicks: int = 0
    doubt: Doubt | None = None

    @property
    def certain(self) -> bool:
        """Digital silence with nothing in it."""

        return self.kind == "digital" and not self.clicks and self.doubt is None


@dataclass(frozen=True, slots=True)
class _Sound:
    index: int
    clicks: int


def song_level(levels: Sequence[float]) -> float | None:
    """The level of the music: the upper quartile of the frames that are not digital silence;
    None when there are none."""

    heard = sorted(level for level in levels if level > DIGITAL_FLOOR_DB)
    if len(heard) < round(MINIMUM_SECONDS / FRAME_SECONDS):
        return None
    return heard[(3 * len(heard)) // 4]


@dataclass(frozen=True, slots=True)
class EdgeQuiet:
    """Both readings of one edge, whatever the chosen level: the digital silence, and the near
    silence that takes a noise floor up to :data:`LOUDEST_FLOOR_DB` for silence."""

    digital: EdgeSilence | None = None
    near: EdgeSilence | None = None

    def silence(self, level_db: float) -> EdgeSilence | None:
        """The silence under the chosen level: the longer reading it allows."""

        near = self.near
        if near is not None and near.floor_db > level_db:
            near = None
        if near is None or self.digital is None:
            return near or self.digital
        return near if near.seconds > self.digital.seconds else self.digital


def edge_quiet(
    levels: Sequence[float], *, song_db: float | None = None, sound: QuietSound | None = None
) -> EdgeQuiet:
    """Measure the quiet stretch from the edge inward. Nothing is found when the sound starts
    right away, when the stretch is a fade or quiet music, or when all of it is silent.

    Without ``sound`` only the levels speak: enough to tell whether a file calls for the exact
    measurement, and never enough to propose a cut."""

    song = song_level(levels) if song_db is None else song_db
    if song is None:
        return EdgeQuiet()
    digital = None
    skipped = 0
    first = _first_sound(levels, min(DIGITAL_FLOOR_DB, song - DIGITAL_MARGIN_DB), sound)
    if first is not None:
        # An encoder's delay or a file's own zeros can stand before the recording's noise floor.
        skipped = first.index
        if first.index * FRAME_SECONDS >= MINIMUM_SECONDS:
            digital = _silence(levels, first, "digital")
    ceiling = min(LOUDEST_FLOOR_DB, song - SONG_MARGIN_DB)
    first = _first_sound(levels, ceiling, sound)
    if ceiling <= DIGITAL_FLOOR_DB or first is None or first.index - skipped < _JUDGED_FRAMES:
        return EdgeQuiet(digital)
    floor = _floor(levels[skipped : first.index])
    first = _first_sound(levels, min(ceiling, floor + FLOOR_MARGIN_DB), sound)
    if first is None or first.index - skipped < _JUDGED_FRAMES:
        return EdgeQuiet(digital)
    if not _steady(levels[skipped : first.index]):
        return EdgeQuiet(digital)
    near = _silence(levels, first, "near", floor_db=floor)
    if sound is None:
        return EdgeQuiet(digital, near)
    pitch = sound.pitch(skipped, first.index)
    if pitch is None:
        return EdgeQuiet(digital, replace(near, doubt="unheard"))
    if pitch.tone >= TONE_SHARE:
        # A held quiet note or chord: music, however quiet.
        return EdgeQuiet(digital)
    if pitch.tone >= TRACE_OF_TONE_SHARE:
        near = replace(near, doubt="tone")
    elif pitch.hum >= TONE_SHARE:
        near = replace(near, doubt="hum")
    return EdgeQuiet(digital, near)


def edge_silence(
    levels: Sequence[float], *, level_db: float, song_db: float | None = None
) -> EdgeSilence | None:
    """The silence from the edge inward under the chosen level, or None."""

    return edge_quiet(levels, song_db=song_db).silence(level_db)


def _silence(
    levels: Sequence[float], sound: _Sound, kind: SilenceKind, floor_db: float | None = None
) -> EdgeSilence:
    floor = _floor(levels[: sound.index]) if floor_db is None else floor_db
    return EdgeSilence(
        round(sound.index * FRAME_SECONDS, 2),
        kind,
        round(max(DIGITAL_ZERO_DB, floor), 1),
        sound.clicks,
    )


def sound_at_edge(levels: Sequence[float], *, seconds: float = 0.1) -> float:
    """The loudest frame right at the edge: a file cut in the middle of music starts loud."""

    count = max(1, round(seconds / FRAME_SECONDS))
    return max(levels[:count], default=DIGITAL_ZERO_DB)


def quiet_pauses(
    levels: Sequence[float],
    *,
    level_db: float,
    minimum_seconds: float,
    after_seconds: float = 0.0,
) -> tuple[tuple[float, float], ...]:
    """The (start, end) seconds of every stretch under ``level_db`` with sound on both sides."""

    least = max(1, round(minimum_seconds / FRAME_SECONDS))
    first = round(after_seconds / FRAME_SECONDS)
    found: list[tuple[float, float]] = []
    run = 0
    heard = False
    for index, level in enumerate(levels):
        if level < level_db:
            run += 1
            continue
        if heard and run >= least and index - run >= first:
            found.append((round((index - run) * FRAME_SECONDS, 2), round(index * FRAME_SECONDS, 2)))
        heard = True
        run = 0
    return tuple(found)


def _first_sound(
    levels: Sequence[float], threshold: float, sound: QuietSound | None
) -> _Sound | None:
    """The first frame of the song: bursts closer together than a second are one sound, and a
    sound that is short, alone and without a pitch is a click."""

    apart = round(CLICK_ALONE_SECONDS / FRAME_SECONDS)
    short = round(CLICK_SECONDS / FRAME_SECONDS)
    clicks: list[int] = []
    start: int | None = None
    last = -1
    for index, level in enumerate(levels):
        if level <= threshold:
            if start is not None and index - last > apart:
                if not _broadband(sound, start, last + 1):
                    return _Sound(start, len(clicks))
                clicks.append(start)
                start = None
                if len(clicks) > MAXIMUM_CLICKS:
                    return _Sound(clicks[0], 0)
            continue
        if start is None:
            start = index
        last = index
        if last - start >= short:
            return _Sound(start, len(clicks))
    if start is not None:
        # The stretch ends while this sound may still go on: it is not known to be a click.
        return _Sound(start, len(clicks))
    return None


def _broadband(sound: QuietSound | None, first: int, last: int) -> bool:
    """Whether this short burst is a click: a note or a chord has a pitch. One that cannot be
    heard is none."""

    if sound is None:
        return True
    pitch = sound.pitch(first, last)
    return pitch is not None and pitch.tone + pitch.hum < TONE_SHARE


def _blocks(levels: Sequence[float], size: int = 10) -> list[float]:
    return [median(levels[index : index + size]) for index in range(0, len(levels), size)]


def _floor(quiet: Sequence[float]) -> float:
    """What the quiet stretch settles to: the lowest tenth of its 100 ms levels."""

    blocks = sorted(_blocks(quiet))
    return blocks[len(blocks) // 10]


def _steady(quiet: Sequence[float]) -> bool:
    """A noise floor keeps its level; a fade and quiet music do not."""

    blocks = _blocks(quiet)
    if len(blocks) < 5:
        return False
    ordered = sorted(blocks)
    if ordered[(9 * len(ordered)) // 10] - ordered[len(ordered) // 10] > STEADY_SPREAD_DB:
        return False
    third = max(1, len(blocks) // 3)
    return abs(median(blocks[:third]) - median(blocks[-third:])) <= STEADY_TREND_DB


__all__ = [
    "CLICK_ALONE_SECONDS",
    "CLICK_SECONDS",
    "DIGITAL_FLOOR_DB",
    "DIGITAL_ZERO_DB",
    "FLOOR_MARGIN_DB",
    "FRAMES_A_SECOND",
    "FRAME_SECONDS",
    "LOUDEST_FLOOR_DB",
    "Doubt",
    "EdgeQuiet",
    "EdgeSilence",
    "Pitch",
    "QuietSound",
    "SilenceKind",
    "edge_quiet",
    "edge_silence",
    "frame_place",
    "quiet_pauses",
    "song_level",
    "sound_at_edge",
    "whole_frames",
]
