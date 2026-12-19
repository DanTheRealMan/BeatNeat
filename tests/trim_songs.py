"""Invented songs for the tests of **Trim song starts and ends** (0.9.1).

:func:`song` makes music up from a seed: a key, a tempo, a chord progression, a bass, a beat and a
voice-like lead, with a colour of its own, so two seeds are two songs and one seed is always the
same one. The other helpers do to it what a recorder, a radio station or an encoder does. Nothing
here is a recording, and every helper needs NumPy (tests start with
``pytest.importorskip("numpy")``).
"""

from __future__ import annotations

import shutil
import subprocess
import wave
from functools import cache, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    type Audio = NDArray[np.float64]

RATE: Final = 44_100
# What people really have: constant, variable and average bit rates.
MP3_KINDS: Final[dict[str, tuple[str, ...]]] = {
    "cbr128": ("-b:a", "128k"),
    "cbr320": ("-b:a", "320k"),
    "vbr0": ("-q:a", "0"),
    "vbr2": ("-q:a", "2"),
    "abr160": ("-abr", "1", "-b:a", "160k"),
}


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        pytest.skip("ffmpeg is unavailable")
    return found


# Keep the recent comparison pair and its neighbour. One 150-second float64
# track takes about 50 MiB. A worker used to keep every seed until it exited.
@lru_cache(maxsize=3)
def song(seed: int, seconds: float, *, rate: int = RATE) -> Audio:
    """Music that starts and stops in the middle of sound, at about -16 dBFS (read-only)."""

    import numpy as np

    picks = np.random.default_rng(seed)
    count = round(seconds * rate)
    beat = round(rate * 60 / float(picks.uniform(80, 150)))
    root = 110 * 2 ** (int(picks.integers(0, 12)) / 12)
    scale = [0, 2, 4, 5, 7, 9, 11] if picks.random() < 0.5 else [0, 2, 3, 5, 7, 8, 10]
    chords = [int(value) for value in picks.integers(0, 7, 4)]
    colour = picks.uniform(0.15, 1.0, 8)
    bright = float(picks.uniform(0.02, 0.12))

    def tone(note: float, length: int) -> Audio:
        base, time = root * 2 ** (note / 12), np.arange(length) / rate
        sound: Audio = np.zeros(length)
        for partial, share in enumerate(colour, 1):
            if base * partial < rate / 2.2:
                wave = np.sin(2 * np.pi * base * partial * time + partial * note)
                sound += share / partial * wave
        return sound

    music: Audio = np.zeros(count + 5 * beat)
    bar = 4 * beat
    edges = np.minimum(1, np.minimum(np.arange(bar), np.arange(bar)[::-1]) / (0.02 * rate))

    # The four-bar progression repeats exactly. Reuse each chord only while
    # synthesising this song so regenerating an evicted song stays cheap.
    @cache
    def accompaniment(chord: int) -> Audio:
        notes = [scale[(chord + third) % 7] + 12 * ((chord + third) // 7) for third in (0, 2, 4)]
        sustained = sum((tone(note, bar) for note in notes), np.zeros(bar))
        return edges * (0.5 * sustained + 0.8 * tone(notes[0] - 12, bar))

    for number, start in enumerate(range(0, count, bar)):
        music[start : start + bar] += accompaniment(chords[number % len(chords)])
    # The lead: notes of their own length, off the beat as often as on it.
    place = 0
    while place < count:
        length = round(float(picks.uniform(0.15, 1.2)) * rate)
        note = scale[int(picks.integers(0, 7))] + 12
        shape = np.minimum(1, np.arange(length) / (0.01 * rate)) * np.linspace(1, 0.3, length)
        here = min(length, len(music) - place)
        music[place : place + here] += (
            float(picks.uniform(0.5, 1.1)) * (shape * tone(note, length))[:here]
        )
        place += length
    time = np.arange(beat) / rate
    knock = np.exp(-time * 40) * np.sin(2 * np.pi * 60 * time)
    snare = picks.standard_normal(beat) * np.exp(-time * float(picks.uniform(15, 60)))
    for number, start in enumerate(range(0, count, beat)):
        music[start : start + beat] += (
            1.6 * knock if number % 2 == 0 else 8 * bright * snare
        ) * float(picks.uniform(0.5, 1.0))
    music = music[:count] + bright * picks.standard_normal(count)
    music = music / float(np.sqrt(np.square(music).mean())) * 0.16
    music.flags.writeable = False
    return music


def crowd(seed: int, seconds: float, *, rate: int = RATE) -> Audio:
    """Applause: many small claps, no pitch, no beat."""

    import numpy as np

    picks = np.random.default_rng(seed)
    claps = picks.standard_normal(round(seconds * rate))
    beats = np.arange(0, len(claps) + rate // 8, rate // 8)
    swell = np.interp(np.arange(len(claps)), beats, picks.uniform(0.6, 1.0, len(beats)))
    noise: Audio = claps * swell * 0.08
    return noise


def silence(seconds: float, *, rate: int = RATE) -> Audio:
    import numpy as np

    return np.zeros(round(seconds * rate))


def hiss(seed: int, seconds: float, level_db: float, *, rate: int = RATE) -> Audio:
    """The noise floor of a recording."""

    import numpy as np

    noise: Audio = np.random.default_rng(seed).standard_normal(round(seconds * rate))
    return noise * 10 ** (level_db / 20)


def joined(*parts: Audio) -> Audio:
    import numpy as np

    whole: Audio = np.concatenate(parts)
    return whole


def faded(audio: Audio, *, start: float = 0.0, end: float = 0.0, rate: int = RATE) -> Audio:
    """The same with a fade in or out over so many seconds."""

    import numpy as np

    shape = np.ones(len(audio))
    if start:
        shape[: round(start * rate)] = np.linspace(0, 1, round(start * rate)) ** 2
    if end:
        shape[-round(end * rate) :] = np.linspace(1, 0, round(end * rate)) ** 2
    result: Audio = audio * shape
    return result


def crossfaded(first: Audio, second: Audio, seconds: float, *, rate: int = RATE) -> Audio:
    """``second`` begins ``seconds`` before ``first`` has gone, as a radio station plays them."""

    both = round(seconds * rate)
    result = joined(first, second[both:])
    result[len(first) - both : len(first)] = (
        faded(first, end=seconds, rate=rate)[-both:] + second[:both]
    )
    return result


def talk(seed: int, seconds: float, *, rate: int = RATE) -> Audio:
    """Syllables of one voice with short gaps between them, as a presenter speaks."""

    import numpy as np

    picks = np.random.default_rng(seed)
    result, place = np.zeros(round((seconds + 1) * rate)), 0
    while place < seconds * rate:
        time = np.arange(round(picks.uniform(0.08, 0.25) * rate)) / rate
        voice, formant = picks.uniform(100, 180), picks.uniform(400, 2_500)
        for part in range(1, 25):
            level = 0.4 / part * np.exp(-(((voice * part - formant) / 500) ** 2))
            wave_ = level * np.sin(2 * np.pi * voice * part * time) * np.hanning(len(time))
            result[place : place + len(time)] += wave_
        place += len(time) + round(picks.uniform(0.02, 0.15) * rate)
    return result[: round(seconds * rate)]


def broadcast(audio: Audio, *, rate: int = RATE) -> Audio:
    """What a station does to a record: other treble and bass, squeezed, louder."""

    import numpy as np

    spectrum = np.fft.rfft(audio)
    pitch = np.fft.rfftfreq(len(audio), 1 / rate)
    spectrum *= 0.6 + 1.2 * np.exp(-(((pitch - 120) / 150) ** 2)) + 0.9 * (pitch > 3_000)
    # An all-pass: the same sound with a waveform of its own.
    spectrum *= np.exp(1j * 8 * np.arctan(pitch / 700))
    shaped = np.fft.irfft(spectrum, len(audio))
    result: Audio = np.tanh(2.2 * shaped) * 0.35
    return result


def faster(audio: Audio, share: float) -> Audio:
    """The same a little faster, as an old transfer or a station plays it."""

    import numpy as np

    places = np.arange(0, len(audio) - 1, 1 + share)
    result: Audio = np.interp(places, np.arange(len(audio)), audio)
    return result


def pcm(audio: Audio, channels: int = 2) -> bytes:
    import numpy as np

    values = np.clip(np.round(audio * 32_767), -32_768, 32_767).astype("<i2")
    return bytes(np.repeat(values[:, None], channels, axis=1).tobytes())


def write_song(
    path: Path, audio: Audio, *options: str, rate: int = RATE, channels: int = 2
) -> Path:
    """The audio as a file; the name's ending and ``options`` (for ffmpeg) choose the format."""

    plain = path if path.suffix == ".wav" else path.with_suffix(".source.wav")
    with wave.open(str(plain), "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(pcm(audio, channels))
    if plain == path:
        return path
    # abr is an option of the LAME encoder.
    command: list[Any] = [ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(plain)]
    subprocess.run([*command, *options, str(path)], check=True, stdin=subprocess.DEVNULL)
    plain.unlink()
    return path


__all__ = [
    "MP3_KINDS",
    "RATE",
    "broadcast",
    "crossfaded",
    "crowd",
    "faded",
    "faster",
    "ffmpeg",
    "hiss",
    "joined",
    "pcm",
    "silence",
    "song",
    "talk",
    "write_song",
]
