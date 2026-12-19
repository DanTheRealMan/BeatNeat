"""Decode the first and last part of a file, and the exact place of a sound in it (0.9.1).

Two reads, both at the file's own sample rate and channel count and both read-only:

* :func:`read_edges` decodes the first and the last :data:`EDGE_SECONDS`. It is cheap (a seek
  instead of a whole read) and says whether the edges hold silence, start in the middle of sound
  or have a pause. Its tail is found by a seek, which an MP3 without a seek table answers only
  roughly, so it never gives a sample position.
* :func:`read_whole` decodes the file once from start to end, keeps only the levels of its 10 ms
  frames and the PCM of its first and last part, and counts the samples. Its positions are the
  ones a gapless decoder plays (``audio/decoded_audio`` decodes the same stream), so a cut point
  comes from here.

The levels are those of the louder channel. Frame ``k`` is the ``k``-th hundredth of a second from
the file's first sample (``domain/edge_silence.frame_place``), also where that is no whole number
of samples: nothing drifts over a long file.

**Only the decoder's own finding makes a file ``unreadable``** (``quality_analysis.input_finding``).
A read that ran out of time, a file that is away, a share that dropped or a decoder that failed
says nothing about the file: it is ``failed``, and somebody may try again.

FFmpeg writes a WAV header to the pipe, which carries
the decoded sample rate and channel count: a tag or a container can name others. Every call is
an argument list without a shell, reads no stdin, writes only to the pipe and is bounded in time.
"""

from __future__ import annotations

import hashlib
import math
import struct
import sys
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from beatneat.audio.decoded_audio import decode_timeout
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    CompletedRun,
    LosslessCodecError,
    StreamingRunner,
    run_streaming,
)
from beatneat.audio.quality_analysis import input_finding, read_failure, seeks_past_end
from beatneat.domain.edge_silence import (
    DIGITAL_ZERO_DB,
    FRAMES_A_SECOND,
    frame_place,
    whole_frames,
)

EDGE_SECONDS: Final = 30
# What a whole read keeps of each end for the comparison with another copy.
KEPT_SECONDS: Final = 90
# A shorter file is read whole: two overlapping edges would cost more.
WHOLE_UNDER_SECONDS: Final = 75.0
_EDGE_TIMEOUT_SECONDS: Final = 60.0
# Every fourth sample of a frame measures its level as well as all of them.
_STRIDE: Final = 4
_FULL_SCALE_SQUARE: Final = 32768.0 * 32768.0
_HEADER_LIMIT: Final = 65_536
_WAVE_EXTENSIBLE: Final = 0xFFFE
# A decoder that complains more often than this read a damaged file: nothing is proposed for it.
MAXIMUM_DECODER_ERRORS: Final = 3

type ReadState = Literal["read", "unreadable", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class Pcm:
    """Interleaved signed 16-bit samples with their layout."""

    data: bytes
    sample_rate: int
    channels: int

    @property
    def samples(self) -> int:
        return len(self.data) // (2 * self.channels)


@dataclass(frozen=True, slots=True)
class EdgeRead:
    """The levels of the first and last part, each from the file's edge inward."""

    state: ReadState
    start_levels: tuple[float, ...] = ()
    end_levels: tuple[float, ...] = ()
    sample_rate: int = 0
    channels: int = 0
    whole: bool = False


@dataclass(frozen=True, slots=True)
class WholeRead:
    """One complete decode: its length in samples, its levels and its two ends. ``identity``
    names the decoded audio itself: another name, other tags or another place keep it."""

    state: ReadState
    sample_rate: int = 0
    channels: int = 0
    total_samples: int = 0
    levels: array[float] = field(default_factory=lambda: array("f"))
    head: bytes = b""
    tail: bytes = b""
    errors: int = 0
    identity: str = ""

    @property
    def seconds(self) -> float:
        return self.total_samples / self.sample_rate if self.sample_rate else 0.0

    def start_levels(self, seconds: float | None = None) -> list[float]:
        count = len(self.levels) if seconds is None else round(seconds * FRAMES_A_SECOND)
        return list(self.levels[:count])

    def end_levels(self, seconds: float | None = None) -> list[float]:
        count = len(self.levels) if seconds is None else round(seconds * FRAMES_A_SECOND)
        return list(self.levels[::-1][:count])


class _Stop(RuntimeError):
    """More output than the read allows."""


class _WavStream:
    """Take the header off FFmpeg's WAV output and pass the samples on."""

    def __init__(self, on_samples: Callable[[bytes, int, int], None]) -> None:
        self._on_samples = on_samples
        self._pending = bytearray()
        self.sample_rate = 0
        self.channels = 0

    def feed(self, chunk: bytes) -> None:
        if self.sample_rate:
            self._on_samples(chunk, self.sample_rate, self.channels)
            return
        self._pending.extend(chunk)
        body = self._header()
        if body is not None:
            rest = bytes(self._pending[body:])
            self._pending.clear()
            if rest:
                self._on_samples(rest, self.sample_rate, self.channels)
        elif len(self._pending) > _HEADER_LIMIT:
            raise _Stop

    def _header(self) -> int | None:
        data = self._pending
        if len(data) < 12:
            return None
        if bytes(data[:4]) not in (b"RIFF", b"RF64") or data[8:12] != b"WAVE":
            raise _Stop
        position = 12
        layout: tuple[int, int, int, int] | None = None
        while position + 8 <= len(data):
            name = bytes(data[position : position + 4])
            size = struct.unpack_from("<I", data, position + 4)[0]
            if name == b"data":
                if layout is None:
                    raise _Stop
                form, channels, rate, width = layout
                if form not in (1, _WAVE_EXTENSIBLE) or width != 16 or not rate or not channels:
                    raise _Stop
                self.channels, self.sample_rate = channels, rate
                return position + 8
            if name == b"fmt ":
                if position + 24 > len(data):
                    return None
                form, channels, rate = struct.unpack_from("<HHI", data, position + 8)
                layout = form, channels, rate, struct.unpack_from("<H", data, position + 22)[0]
            position += 8 + size + (size & 1)
        return None


def _command(ffmpeg: str, path: Path, *, seek: Sequence[str] = (), limit: int = 0) -> list[str]:
    return [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-threads",
        "1",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        *seek,
        "-i",
        str(path.absolute()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        *(("-t", str(limit)) if limit else ()),
        "-c:a",
        "pcm_s16le",
        "-bitexact",
        "-f",
        "wav",
        "pipe:1",
    ]


def levels_of(data: bytes, sample_rate: int, channels: int) -> array[float]:
    """The level of each whole 10 ms frame in dBFS, the louder channel's. ``data`` begins at a
    whole second."""

    samples = array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if sys.byteorder != "little":  # pragma: no cover - FFmpeg writes little-endian samples
        samples.byteswap()
    step = channels * _STRIDE
    levels = array("f")
    empty = bytes(2 * channels * (sample_rate // FRAMES_A_SECOND + 1))
    end = 0
    for frame in range(1, whole_frames(len(samples) // channels, sample_rate) + 1):
        start, end = end, frame_place(frame, sample_rate) * channels
        if data[2 * start : 2 * end] == empty[: 2 * (end - start)]:
            levels.append(DIGITAL_ZERO_DB)
            continue
        loudest = 0.0
        for channel in range(channels):
            values = samples[start + channel : end : step]
            loudest = max(loudest, math.sumprod(values, values) / len(values))
        # A frame whose sampled values are all zero is not exact silence: one last bit.
        power = max(loudest, 0.01) / _FULL_SCALE_SQUARE
        levels.append(10.0 * math.log10(power))
    return levels


def _failed(result: CompletedRun, path: Path) -> ReadState | None:
    if result.cancelled:
        return "cancelled"
    lines, source = result.stderr.splitlines(), str(path.absolute())
    if result.timed_out or any(read_failure(line, source) for line in lines):
        # FFmpeg ends with code 0 when a read fails on the way: it goes on with what it has.
        return "failed"
    if not result.returncode:
        return None
    no_frame = any(seeks_past_end(line, source) for line in lines)
    found = any(input_finding(line, source, no_frame=no_frame) for line in lines)
    return "unreadable" if found else "failed"


def _errors(result: CompletedRun) -> int:
    return sum(bool(line.strip()) for line in result.stderr.splitlines())


def _read_part(
    path: Path,
    command: list[str],
    *,
    last_seconds: int | None,
    is_cancelled: Callable[[], bool] | None,
    runner: StreamingRunner,
) -> tuple[ReadState, Pcm | None]:
    """The PCM of one bounded read; ``last_seconds`` keeps only the end of a longer answer."""

    kept = bytearray()

    def take(chunk: bytes, rate: int, channels: int) -> None:
        kept.extend(chunk)
        if last_seconds is not None:
            # A rough seek can start well before the asked place.
            most = last_seconds * rate * channels * 2
            if len(kept) > 2 * most:
                del kept[: (len(kept) - most) // (2 * channels) * (2 * channels)]

    stream = _WavStream(take)
    try:
        result = runner(
            command,
            timeout=_EDGE_TIMEOUT_SECONDS,
            on_stdout=stream.feed,
            is_cancelled=is_cancelled,
        )
    except (_Stop, LosslessCodecError):
        return "failed", None
    if state := _failed(result, path):
        return state, None
    if not stream.channels:
        return "failed", None
    if not kept or _errors(result) > MAXIMUM_DECODER_ERRORS:
        return "unreadable", None
    width = 2 * stream.channels
    whole = len(kept) // width * width
    first = 0
    if last_seconds is not None:
        first = max(0, whole - last_seconds * stream.sample_rate * width)
    return "read", Pcm(bytes(kept[first:whole]), stream.sample_rate, stream.channels)


def read_edges(
    path: Path,
    *,
    ffmpeg: str,
    duration_seconds: float | None,
    seconds: int = EDGE_SECONDS,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> EdgeRead:
    """The levels at both ends of ``path``; a short file, or one of unknown length, is read
    whole. Raises OSError when FFmpeg cannot start."""

    if duration_seconds is None or duration_seconds < WHOLE_UNDER_SECONDS:
        whole = read_whole(
            path, ffmpeg=ffmpeg, keep_seconds=0, is_cancelled=is_cancelled, runner=runner
        )
        if whole.state != "read" or whole.errors > MAXIMUM_DECODER_ERRORS:
            return EdgeRead("unreadable" if whole.state == "read" else whole.state)
        return EdgeRead(
            "read",
            tuple(whole.start_levels()),
            tuple(whole.end_levels()),
            whole.sample_rate,
            whole.channels,
            whole=True,
        )
    state, head = _read_part(
        path,
        _command(ffmpeg, path, limit=seconds),
        last_seconds=None,
        is_cancelled=is_cancelled,
        runner=runner,
    )
    if head is None:
        return EdgeRead(state)
    state, tail = _read_part(
        path,
        _command(ffmpeg, path, seek=("-sseof", f"-{seconds}")),
        last_seconds=seconds,
        is_cancelled=is_cancelled,
        runner=runner,
    )
    if tail is None:
        return EdgeRead(state)
    start = levels_of(head.data, head.sample_rate, head.channels)
    end = levels_of(tail.data, tail.sample_rate, tail.channels)
    return EdgeRead("read", tuple(start), tuple(end[::-1]), head.sample_rate, head.channels)


def read_whole(
    path: Path,
    *,
    ffmpeg: str,
    keep_seconds: int = KEPT_SECONDS,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> WholeRead:
    """Decode ``path`` from start to end (see the module). Raises OSError when FFmpeg cannot
    start."""

    levels = array("f")
    head = bytearray()
    tail = bytearray()
    pending = bytearray()
    identity = hashlib.blake2b(digest_size=16)
    total = 0

    def take(chunk: bytes, rate: int, channels: int) -> None:
        nonlocal total
        total += len(chunk)
        identity.update(chunk)
        most = keep_seconds * rate * channels * 2
        if len(head) < most:
            head.extend(chunk[: most - len(head)])
        if most:
            tail.extend(chunk)
            if len(tail) > 2 * most:
                del tail[: (len(tail) - most) // (2 * channels) * (2 * channels)]
        pending.extend(chunk)
        block = rate * channels * 2
        ready = len(pending) // block * block
        if ready:
            levels.extend(levels_of(bytes(pending[:ready]), rate, channels))
            del pending[:ready]

    stream = _WavStream(take)
    try:
        result = runner(
            _command(ffmpeg, path),
            timeout=decode_timeout(path),
            on_stdout=stream.feed,
            is_cancelled=is_cancelled,
        )
    except (_Stop, LosslessCodecError):
        return WholeRead("failed")
    if state := _failed(result, path):
        return WholeRead(state, errors=_errors(result))
    if not stream.channels:
        return WholeRead("failed", errors=_errors(result))
    if not total:
        return WholeRead("unreadable", errors=_errors(result))
    if pending:
        levels.extend(levels_of(bytes(pending), stream.sample_rate, stream.channels))
    width = 2 * stream.channels
    samples = total // width
    if keep_seconds:
        most = keep_seconds * stream.sample_rate * width
        end = len(tail) - total % width
        tail = tail[max(0, end - most) : end]
    return WholeRead(
        "read",
        stream.sample_rate,
        stream.channels,
        samples,
        levels,
        bytes(head[: len(head) // width * width]),
        bytes(tail),
        _errors(result),
        f"{stream.sample_rate}:{stream.channels}:{samples}:{identity.hexdigest()}",
    )


__all__ = [
    "EDGE_SECONDS",
    "KEPT_SECONDS",
    "MAXIMUM_DECODER_ERRORS",
    "EdgeRead",
    "Pcm",
    "ReadState",
    "WholeRead",
    "levels_of",
    "read_edges",
    "read_whole",
]
