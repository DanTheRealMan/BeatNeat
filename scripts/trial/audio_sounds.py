"""Made-up music for the audio tools: a tempo, a key and a loudness of its own, with NumPy.

:func:`play` makes a small band up: chords and a bass in one key, a drum on the beat and a lead
line. The rest does to it what a careless copy does: silence, hiss and clicks before or after it.
Nothing here is a recording.
"""

from __future__ import annotations

import random
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    type Audio = NDArray[np.float64]

RATE: Final = 44_100
LONG: Final = 40.0
_PITCHES: Final = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@dataclass(frozen=True, slots=True)
class Music:
    """One invented song. The same values are always the same sound."""

    name: str
    seconds: float = 14.0
    bpm: float = 100.0  # 0: no beat at all
    key: str = "C major"
    level: float = -18.0  # how loud, in decibels below full scale
    before: tuple[tuple[str, float], ...] = ()  # what comes first: ("silence", seconds), ...
    after: tuple[tuple[str, float], ...] = ()
    air: float = 0.0  # below 0: a faint high noise, as recordings have, this loud, in decibels


def play(music: Music) -> Audio:
    """The whole file, from -1 to 1, one channel."""

    import numpy as np

    parts = [_part(kind, seconds, music, "before") for kind, seconds in music.before]
    parts.append(_song(music))
    parts += [_part(kind, seconds, music, "after") for kind, seconds in music.after]
    whole: Audio = np.concatenate(parts)
    return whole


def write_wave(path: Path, music: Music) -> None:
    """The song as a stereo wave file of CD quality."""

    import numpy as np

    sound = np.repeat(play(music)[:, None], 2, axis=1)
    if music.air:
        # Without it a FLAC of such clean tones is smaller than a good MP3, and looks poorer. It is
        # too high for a fingerprint to hear.
        noise = np.fft.rfft(_chance(music, "air").standard_normal(sound.shape), axis=0)
        noise[np.fft.rfftfreq(len(sound), 1 / RATE) < 9_000] = 0
        sound += np.fft.irfft(noise, len(sound), axis=0) * 10 ** (music.air / 20)
    samples = np.round(np.clip(sound, -1.0, 1.0) * 32_767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(samples.tobytes())


def _chance(music: Music, what: str) -> Any:
    import numpy as np

    return np.random.default_rng(
        random.Random(f"beatneat-trial:{music.name}:{what}").getrandbits(32)
    )


def _song(music: Music) -> Audio:
    import numpy as np

    chance = _chance(music, "song")
    count = round(music.seconds * RATE)
    time = np.arange(count) / RATE
    pitch, _space, mode = music.key.partition(" ")
    root = 110.0 * 2 ** (((_PITCHES.index(pitch) + 3) % 12) / 12)
    minor = mode == "minor"
    third = 3 if minor else 4
    # Mostly the key's own chord, so that nobody can take it for another key.
    chords = ((0, third, 7), (0, third, 7), (5, 5 + third, 12), (0, third, 7))
    beat = 60.0 / (music.bpm or 90.0)
    bar = np.floor(time / (4 * beat)).astype(int)
    if music.seconds >= LONG:
        # A long song goes its own way, so that two copies can be laid side by side.
        chords = (*chords[:3], (7, 7 + third, 14))
        bar = chance.integers(0, len(chords), int(bar[-1]) + 1)[bar]
    bar %= len(chords)
    sound: Audio = np.zeros(count)
    for number, chord in enumerate(chords):
        mask = bar == number
        for note in chord:
            tone = 2 * np.pi * root * 2 ** (note / 12) * time[mask]
            sound[mask] += 0.30 * np.sin(tone) + 0.10 * np.sin(2 * tone)
        sound[mask] += 0.5 * np.sin(np.pi * root * 2 ** (chord[0] / 12) * time[mask])
    if music.bpm:
        since = np.mod(time, beat)
        drum = np.exp(-since * 45) * np.sin(2 * np.pi * 70 * since)
        noise = chance.standard_normal(count) * np.exp(-since * 90)
        loud = np.where(np.floor(time / beat) % 2 == 0, 1.0, 0.8)
        sound += loud * (1.6 * drum + 0.7 * noise)
        # The lead: a note of the chord on every second beat.
        step = np.floor(time / (2 * beat)).astype(int)
        notes = chance.choice((0, third, 7, 12), int(step[-1]) + 1)
        lead = 2 * np.pi * 2 * root * np.exp2(notes[step] / 12) * time
        sound += 0.25 * np.exp(-np.mod(time, 2 * beat) * 2.5) * np.sin(lead)
    else:
        sound *= 0.8 + 0.2 * np.sin(2 * np.pi * time / 7.3)
    loudness = float(np.sqrt(np.square(sound).mean()))
    result: Audio = sound / loudness * 10 ** (music.level / 20)
    return result


def _part(kind: str, seconds: float, music: Music, where: str) -> Audio:
    """What a careless copy leaves around the song."""

    import numpy as np

    count = round(seconds * RATE)
    if kind == "silence":
        return np.zeros(count)
    chance = _chance(music, f"{where} {kind}")
    if kind == "hiss":  # the noise of an old tape, below -60 decibels
        hiss: Audio = chance.standard_normal(count) * 10 ** (-72 / 20)
        return hiss
    if kind == "clicks":  # silence with two clicks of a record in it
        clicks: Audio = np.zeros(count)
        for place in (count // 3, count * 2 // 3):
            clicks[place : place + 40] = 0.12 * np.exp(-np.arange(40) / 9.0)
        return clicks
    if kind == "hum":  # a cable's low hum
        hum: Audio = 10 ** (-66 / 20) * np.sin(2 * np.pi * 50 * np.arange(count) / RATE)
        return hum
    if kind == "song":  # the end of whatever was on the air before
        other = Music(f"{music.name} {where}", seconds, 132.0, "F# minor", music.level)
        return _song(other)
    raise ValueError(f"There is no {kind!r}.")
