"""0.7.96 part B: what decoded audio says about its content class (ruling cn):
synthetic PCM only (audio/content_signal.py)."""

from __future__ import annotations

import array
import math
import random
import shutil
from pathlib import Path

import pytest

from beatneat.audio import content_signal
from beatneat.audio.content_signal import SAMPLE_RATE, detect_test_signal, measure

RATE = SAMPLE_RATE


def _pcm(values: list[float]) -> array.array[int]:
    return array.array("h", [max(-32767, min(32767, int(value))) for value in values])


def _tone(hz: float, seconds: float = 4.0) -> array.array[int]:
    return _pcm([12000 * math.sin(2 * math.pi * hz * i / RATE) for i in range(int(RATE * seconds))])


def _sweep(seconds: float = 6.0) -> array.array[int]:
    phase = 0.0
    values = []
    count = int(RATE * seconds)
    for i in range(count):
        frequency = 100 * (80 ** (i / count))
        phase += 2 * math.pi * frequency / RATE
        values.append(10000 * math.sin(phase))
    return _pcm(values)


def _speech(seconds: float = 8.0) -> array.array[int]:
    rng = random.Random(7)
    values: list[float] = []
    while len(values) < RATE * seconds:
        syllable = int(RATE * rng.uniform(0.12, 0.25))
        pitch = rng.uniform(100, 180)
        for i in range(syllable):
            envelope = math.sin(math.pi * i / syllable)
            voiced = sum(math.sin(2 * math.pi * pitch * k * i / RATE) / k for k in range(1, 10))
            values.append(
                rng.gauss(0, 3000) * envelope if rng.random() < 0.3 else voiced * 5000 * envelope
            )
        values.extend(rng.gauss(0, 30) for _ in range(int(RATE * rng.uniform(0.05, 0.35))))
    return _pcm(values[: int(RATE * seconds)])


def _music(seconds: float = 8.0) -> array.array[int]:
    rng = random.Random(3)
    values = []
    for i in range(int(RATE * seconds)):
        time = i / RATE
        value = sum(3000 * math.sin(2 * math.pi * f * time) for f in (220, 277, 330, 440, 554))
        value *= 0.8 + 0.2 * math.sin(2 * math.pi * 0.5 * time)
        if i % (RATE // 2) < 800:
            value += rng.gauss(0, 6000)
        values.append(value)
    return _pcm(values)


def test_a_pure_tone_is_a_tone_with_its_frequency() -> None:
    kind, hz = detect_test_signal(_tone(1000))
    assert kind == "tone" and hz is not None and abs(hz - 1000) < 15


def test_a_sweep_noise_and_silence() -> None:
    assert detect_test_signal(_sweep())[0] == "sweep"
    rng = random.Random(1)
    white = _pcm([rng.gauss(0, 6000) for _ in range(RATE * 4)])
    assert detect_test_signal(white)[0] == "noise"
    assert detect_test_signal(array.array("h", [0] * RATE))[0] == "silence"


def test_speech_and_music_shares() -> None:
    speech = measure(_speech())
    assert speech.test_signal is None
    assert speech.speech_share is not None and speech.speech_share >= 0.6
    music = measure(_music())
    assert music.speech_share is not None and music.speech_share < 0.25
    tone = measure(_tone(440))
    assert tone.test_signal == "tone" and tone.speech_share is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_analyse_file_decodes_with_ffmpeg(tmp_path: Path) -> None:
    import wave

    path = tmp_path / "tone.wav"
    samples = _tone(1000, seconds=3.0)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(samples.tobytes())
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    facts = content_signal.analyse_file(path, ffmpeg=ffmpeg, seconds=5)
    assert facts is not None and facts.test_signal == "tone"
    assert content_signal.analyse_file(tmp_path / "missing.wav", ffmpeg=ffmpeg) is None
