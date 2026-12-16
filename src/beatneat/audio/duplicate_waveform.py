"""Read a bounded sequence of peak levels for side-by-side audio comparison."""

from __future__ import annotations

import sys
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    LosslessCodecError,
    StreamingRunner,
    run_streaming,
)

PREVIEW_SECONDS: Final = 30
_RATE: Final = 8_000
_BIN_SAMPLES: Final = _RATE // 2
_BYTE_LIMIT: Final = PREVIEW_SECONDS * _RATE * 2


@dataclass(frozen=True, slots=True)
class Waveform:
    """Peak amplitude of successive half seconds, on the same axis for each copy."""

    peaks: tuple[float, ...]
    seconds: float


class _OversizeWaveform(ValueError):
    pass


def read_waveform(
    path: Path,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> Waveform | None:
    pcm = bytearray()

    def capture(chunk: bytes) -> None:
        if len(pcm) + len(chunk) > _BYTE_LIMIT:
            raise _OversizeWaveform
        pcm.extend(chunk)

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-threads",
        "1",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-i",
        str(path.absolute()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-t",
        str(PREVIEW_SECONDS),
        "-ac",
        "1",
        "-ar",
        str(_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        result = runner(command, timeout=15, on_stdout=capture, is_cancelled=is_cancelled)
    except (OSError, LosslessCodecError, _OversizeWaveform):
        return None
    if result.returncode or result.timed_out or result.cancelled or not pcm or len(pcm) % 2:
        return None
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peaks = tuple(
        max(map(abs, samples[begin : begin + _BIN_SAMPLES])) / 32_768
        for begin in range(0, len(samples), _BIN_SAMPLES)
    )
    return Waveform(peaks, seconds=len(samples) / _RATE)
