"""Prove each cue boundary against a decoded, synthetic stereo album."""

from __future__ import annotations

import struct
import subprocess
import wave
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from tests.unit.audio import trim_fixtures as fx

from beatneat.application.cue_segments import plan_cue_segments

_FRAME = struct.Struct("<hh")


def _pulses(frames: int, marker: int) -> bytes:
    """Different left and right impulses on both sides of every cut, silence between."""
    first = _FRAME.pack(marker, -2 * marker)
    last = _FRAME.pack(-3 * marker, 4 * marker)
    return first + bytes((frames - 2) * _FRAME.size) + last


def _encode_flac(wav: Path, target: Path) -> None:
    if fx.FFMPEG is None:
        pytest.skip("ffmpeg is needed for the FLAC round trip")
    command = [fx.FFMPEG, "-nostdin", "-hide_banner", "-v", "error"]
    codecs = subprocess.run(
        [*command, "-codecs"], capture_output=True, check=True, timeout=10
    ).stdout
    available = {
        fields[1]
        for line in codecs.splitlines()
        if len(fields := line.split()) >= 2 and fields[0].startswith(b"DE")
    }
    if not {b"flac", b"pcm_s16le"} <= available:
        pytest.skip("ffmpeg needs FLAC and signed 16-bit PCM encoding and decoding")
    subprocess.run(
        [*command, "-n", "-i", str(wav), "-c:a", "flac", str(target)],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize("suffix", [".wav", ".flac"])
@pytest.mark.parametrize(
    ("rate", "first", "middle"), [(44_100, 43_512, 588), (48_000, 47_360, 640)]
)
def test_cue_slices_recover_every_stereo_frame(
    tmp_path: Path, suffix: str, rate: int, first: int, middle: int
) -> None:
    # Independent lengths: 74 sectors, one sector crossing the second, then a 17-frame tail.
    expected = (_pulses(first, 101), _pulses(middle, 202), _pulses(17, 303))
    original = b"".join(expected)
    wav = tmp_path / "Pulses.wav"
    with wave.open(str(wav), "wb") as stream:
        stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(original)

    source = wav.with_suffix(suffix)
    if suffix == ".flac":
        _encode_flac(wav, source)
        info = FLAC(source).info
        assert (info.channels, info.bits_per_sample, info.sample_rate) == (2, 16, rate)
        total = info.total_samples
        decoded = fx.pcm_exact(source, "s16le")
    else:
        with wave.open(str(source), "rb") as reader:
            assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (
                2,
                2,
                rate,
            )
            total = reader.getnframes()
            decoded = reader.readframes(total)
    assert total == rate + 17
    assert decoded == original

    sheet = f"""FILE "{source.name}" WAVE
  TRACK 01 AUDIO
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 01 00:00:74
  TRACK 03 AUDIO
    INDEX 01 00:01:00
"""
    plan = plan_cue_segments(
        sheet.encode(), source_name=source.name, sample_rate=rate, total_samples=total
    )
    pieces = []
    for track, wanted in zip(plan, expected, strict=True):
        part = fx.samples(decoded, 2, track.start_sample, track.end_sample, width=2)
        assert len(part) == (track.end_sample - track.start_sample) * _FRAME.size
        assert part == wanted
        pieces.append(part)
    assert b"".join(pieces) == original
