"""A synthetic song whose clicks make an Ogg Vorbis encoder keep changing its block size."""

from __future__ import annotations

import functools
import math
import random
import subprocess
from array import array
from pathlib import Path

import pytest
from tests.unit.audio.riff_fixtures import FFMPEG

SOURCE_RATE = 48_000
FILE_SECONDS = 20
FORMATS = {
    ".ogg": ("libvorbis", "-q:a", "4"),
    ".opus": ("libopus", "-b:a", "64k"),
    ".m4a": ("aac", "-b:a", "128k"),
}


@functools.cache
def _encoders() -> str:
    assert FFMPEG is not None
    return subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"],
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    ).stdout


@functools.cache
def _clicks() -> bytes:
    """A tone with short noise bursts, so an encoder keeps changing its block size."""
    noise = random.Random(7)
    every = SOURCE_RATE * 11 // 100
    samples = array("h")
    for index in range(SOURCE_RATE * FILE_SECONDS):
        burst = noise.randint(-20_000, 20_000) if index % every < 400 else 0
        samples.append(int(6_000 * math.sin(index * 0.0431)) + burst)
    return samples.tobytes()


def clicking_song(folder: Path, suffix: str) -> Path:
    """Write ``song<suffix>``, or skip the test without FFmpeg and its encoder."""
    if FFMPEG is None:
        pytest.skip("These synthetic files need FFmpeg.")
    codec, *options = FORMATS[suffix]
    if f" {codec} " not in _encoders():
        pytest.skip(f"This synthetic file needs FFmpeg with {codec}.")
    path = folder / f"song{suffix}"
    subprocess.run(
        [
            *(FFMPEG, "-nostdin", "-v", "error", "-f", "s16le", "-ac", "1"),
            *("-ar", str(SOURCE_RATE), "-i", "pipe:0", "-c:a", codec, *options, str(path)),
        ],
        input=_clicks(),
        check=True,
        timeout=60,
    )
    return path
