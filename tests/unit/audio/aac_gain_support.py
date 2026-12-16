"""Generated AAC-LC M4A fixtures for the lossless AAC gain tests (synthetic audio only)."""

from __future__ import annotations

import array
import math
import struct
import sys
import wave
from pathlib import Path

import pytest

from beatneat.audio.lossless_codec import FfmpegCodec, run_streaming
from beatneat.audio.mp4_samples import read_mp4_audio_layout

# The AudioSpecificConfig of HE-AAC with explicit backward-compatible signalling: AAC-LC at
# 44.1 kHz in stereo, the 0x2B7 sync extension, SBR (object type 5) present at 88.2 kHz.
HE_AAC_CONFIG = bytes((0x12, 0x10, 0x56, 0xE5, 0x88))
_CONTAINERS = {b"moov": 0, b"trak": 0, b"mdia": 0, b"minf": 0, b"stbl": 0, b"stsd": 8}


def require_ffmpeg() -> str:
    found = FfmpegCodec().availability()
    if not found.available or not found.ffmpeg:
        pytest.skip("FFmpeg is required for the generated AAC fixtures")
    return found.ffmpeg


def write_wav(
    path: Path, *, rate: int, channels: int, seconds: float, clicks: bool, amplitude: float = 1.0
) -> Path:
    """A quiet two-tone signal; with ``clicks``, loud 1 ms bursts every 0.2 s (short windows)."""

    frames = round(rate * seconds)
    samples = array.array("h")
    for index in range(frames):
        time = index / rate
        value = amplitude * (
            0.2 * math.sin(2 * math.pi * 440 * time) + 0.1 * math.sin(2 * math.pi * 1250 * time)
        )
        if clicks and (index % round(rate * 0.2)) < rate // 1000:
            value = 0.9 if index % 2 else -0.9
        for channel in range(channels):
            samples.append(round(32767 * value * (1.0 if channel == 0 else 0.7)))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(path), "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(samples.tobytes())
    return path


def encode_m4a(
    ffmpeg: str,
    path: Path,
    *,
    rate: int = 44_100,
    channels: int = 2,
    seconds: float = 1.2,
    clicks: bool = True,
    amplitude: float = 1.0,
    bitrate: str = "128k",
    tags: dict[str, str] | None = None,
    audio_tracks: int = 1,
    faststart: bool = False,
) -> Path:
    """An AAC-LC M4A from FFmpeg's native encoder: ``moov`` after ``mdat`` unless ``faststart``."""

    source = write_wav(
        path.with_name(f"{path.stem}.source.wav"),
        rate=rate,
        channels=channels,
        seconds=seconds,
        clicks=clicks,
        amplitude=amplitude,
    )
    metadata = [
        item for key, value in (tags or {}).items() for item in ("-metadata", f"{key}={value}")
    ]
    result = run_streaming(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-i",
            str(source),
            *(item for _ in range(audio_tracks) for item in ("-map", "0:a")),
            *(("-movflags", "+faststart") if faststart else ()),
            "-c:a",
            "aac",
            "-b:a",
            bitrate,
            *metadata,
            str(path),
        ],
        timeout=30,
        on_stdout=None,
        is_cancelled=None,
    )
    source.unlink()
    assert result.returncode == 0 and not result.stderr, result.stderr
    return path


def decode_floats(ffmpeg: str, path: Path) -> array.array[float]:
    """Every decoded sample, independently of the module under test."""

    chunks: list[bytes] = []
    result = run_streaming(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-c:a",
            "pcm_f32le",
            "-",
        ],
        timeout=30,
        on_stdout=chunks.append,
        is_cancelled=None,
    )
    assert result.returncode == 0 and not result.stderr, result.stderr
    samples = array.array("f", b"".join(chunks))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def first_window_sequences(data: bytes) -> list[int]:
    """The window sequence of each frame's first channel (2: eight short windows)."""

    sequences = []
    for offset, _size in read_mp4_audio_layout(data).samples:
        bits = int.from_bytes(data[offset : offset + 4], "big")
        element = bits >> 29
        if element == 0:  # single channel: id, tag, global gain, reserved bit
            sequences.append(bits >> 14 & 3)
        elif bits >> 24 & 1:  # channel pair with a common window: id, tag, common, reserved
            sequences.append(bits >> 21 & 3)
        else:  # channel pair, separate windows: id, tag, common, global gain, reserved
            sequences.append(bits >> 13 & 3)
    return sequences


def with_decoder_config(data: bytes, config: bytes) -> bytes:
    """``data`` with its AudioSpecificConfig replaced and every enclosing size adjusted.

    FFmpeg writes ``moov`` after ``mdat``, so the sample offsets stay as they are."""

    position = 0
    boxes: dict[bytes, int] = {}
    while position + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[position : position + 8])
        boxes.setdefault(kind, position)
        position += size
    if not boxes[b"mdat"] < boxes[b"moov"]:
        raise AssertionError("The fixture's movie box must follow its media data.")
    esds = data.index(b"esds", boxes[b"moov"]) - 4
    specific = data.index(b"\x05\x80\x80\x80", esds)
    old = data[specific + 4]
    delta = len(config) - old
    changed = bytearray(data[: specific + 4] + bytes((len(config),)) + config)
    changed += data[specific + 5 + old :]
    for tag in (0x03, 0x04):
        at = changed.index(bytes((tag, 0x80, 0x80, 0x80)), esds)
        changed[at + 4] += delta
    for start in [*_ancestors(bytes(changed), esds), esds]:
        size = struct.unpack(">I", changed[start : start + 4])[0]
        changed[start : start + 4] = struct.pack(">I", size + delta)
    return bytes(changed)


def _ancestors(data: bytes, target: int) -> list[int]:
    found: list[int] = []

    def walk(start: int, end: int) -> None:
        position = start
        while position + 8 <= end:
            size, kind = struct.unpack(">I4s", data[position : position + 8])
            if position < target < position + size:
                found.append(position)
                if kind in _CONTAINERS:
                    walk(position + 8 + _CONTAINERS[kind], position + size)
                elif kind == b"mp4a":
                    walk(position + 8 + 28, position + size)
                return
            position += size

    walk(0, len(data))
    return found
