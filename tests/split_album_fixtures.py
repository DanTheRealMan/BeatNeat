"""Made-up albums in one file, for the tests of 0.9.13."""

from __future__ import annotations

import random
import shutil
import subprocess
import wave
from collections.abc import Sequence
from pathlib import Path

import pytest

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is needed to write FLAC")
RATE = 44_100
# One CD frame, the smallest step of a cue sheet.
STEP = RATE // 75


def write_wav(path: Path, frames: int, *, channels: int = 1, bits: int = 16) -> bytes:
    """Noise: every sample says where it belongs. The samples come back."""

    data = random.Random(frames).randbytes(frames * channels * bits // 8)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((channels, bits // 8, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(data)
    return data


def write_flac(path: Path, frames: int, *, channels: int = 1) -> bytes:
    """The same noise as a FLAC."""

    assert FFMPEG is not None
    wav = path.with_suffix(".making.wav")
    data = write_wav(wav, frames, channels=channels)
    subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-i", str(wav), "-c:a", "flac", str(path)],
        check=True,
        timeout=60,
    )
    wav.unlink()
    return data


def times(step: int) -> str:
    """A number of CD frames as a cue sheet writes it."""

    return f"{step // 4500:02}:{step // 75 % 60:02}:{step % 75:02}"


def sheet(
    name: str,
    starts: Sequence[int],
    *,
    titles: Sequence[str | None] | None = None,
    artists: Sequence[str | None] | None = None,
    head: str = 'PERFORMER "The Makers"\nTITLE "Made Up"\n',
) -> str:
    """A cue sheet whose songs begin at these CD frames."""

    lines = [f'{head}FILE "{name}" WAVE']
    for number, start in enumerate(starts, 1):
        title = f"Song {number}" if titles is None else titles[number - 1]
        artist = None if artists is None else artists[number - 1]
        lines.append(f"  TRACK {number:02} AUDIO")
        lines.extend([f'    TITLE "{title}"'] if title else [])
        lines.extend([f'    PERFORMER "{artist}"'] if artist else [])
        lines.append(f"    INDEX 01 {times(start)}")
    return "\r\n".join(lines) + "\r\n"
