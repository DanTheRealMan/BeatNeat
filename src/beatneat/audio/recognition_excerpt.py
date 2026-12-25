"""Build a bounded, metadata-free audition clip from known PCM WAV bytes."""

from __future__ import annotations

import io
import wave
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    MOST_SURPLUS_SAMPLES,
    StreamingRunner,
    run_streaming,
)

_MAX_EXCERPT_BYTES: Final = 4 * 1024 * 1024
AUDD_MAX_EXCERPT_MS: Final = 10_000
_MAX_START_MS: Final = 86_400_000
_PILOT_SAMPLE_RATE: Final = 16_000
_PILOT_FRAME_WIDTH: Final = 2
_DECODE_TIMEOUT_SECONDS: Final = 30
# The same wrong clock can end a healthy place early; reading this much further makes up for it.
_FURTHER_MS: Final = -(-MOST_SURPLUS_SAMPLES * 1000 // _PILOT_SAMPLE_RATE)
_NOTHING_FOLLOWS: Final = "Choose a complete excerpt that ends before the track ends."


@dataclass(frozen=True, slots=True)
class RecognitionExcerpt:
    wav_bytes: bytes
    start_frame: int
    frame_count: int
    sample_rate: int

    @property
    def sha256_hex(self) -> str:
        return sha256(self.wav_bytes).hexdigest()


def pcm_wav_excerpt(source: bytes, *, start_ms: int, length_ms: int) -> RecognitionExcerpt:
    """Read an exact, complete frame range strictly inside the source's PCM extent."""

    if type(start_ms) is not int or type(length_ms) is not int or start_ms < 0 or length_ms <= 0:
        raise ValueError("Choose a nonnegative start and a positive excerpt duration.")
    try:
        with wave.open(io.BytesIO(source), "rb") as stream:
            channels = stream.getnchannels()
            sample_width = stream.getsampwidth()
            sample_rate = stream.getframerate()
            frame_width = channels * sample_width
            if (
                not 1 <= sample_width <= 4
                or not 1 <= frame_width <= 0xFFFF
                or not 1 <= sample_rate * frame_width <= 0xFFFFFFFF
            ):
                raise ValueError("The source uses unsupported PCM WAV parameters.")
            total = stream.getnframes()
            first = start_ms * sample_rate // 1000
            count = length_ms * sample_rate // 1000
            if count == 0 or count >= total or first + count > total:
                raise ValueError("Choose a strict excerpt within the source audio.")
            if count * frame_width > _MAX_EXCERPT_BYTES:
                raise ValueError("The PCM excerpt exceeds the audition buffer limit.")

            # WAV header claims alone cannot prove that the source is longer than the excerpt.
            stream.setpos(total - 1)
            if len(stream.readframes(1)) != frame_width:
                raise ValueError("The source has truncated PCM audio.")
            stream.setpos(first)
            frames = stream.readframes(count)
            if len(frames) != count * frame_width:
                raise ValueError("The excerpt has truncated PCM audio.")
    except (wave.Error, EOFError, ZeroDivisionError) as exc:
        raise ValueError("A complete PCM WAV source is required for this preview.") from exc

    return _canonical_wav(
        frames, first=first, channels=channels, sample_width=sample_width, sample_rate=sample_rate
    )


def _canonical_wav(
    frames: bytes, *, first: int, channels: int, sample_width: int, sample_rate: int
) -> RecognitionExcerpt:
    target = io.BytesIO()
    with wave.open(target, "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(sample_width)
        stream.setframerate(sample_rate)
        stream.writeframes(frames)
    return RecognitionExcerpt(
        target.getvalue(), first, len(frames) // (channels * sample_width), sample_rate
    )


def decode_recognition_excerpt(
    ffmpeg: str,
    source: Path,
    *,
    start_ms: int,
    length_ms: int,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> RecognitionExcerpt:
    """Decode a bounded local window and require audio past its end before offering it."""

    if (
        type(start_ms) is not int
        or type(length_ms) is not int
        or not 0 <= start_ms <= _MAX_START_MS
        or not 0 < length_ms <= AUDD_MAX_EXCERPT_MS
    ):
        raise ValueError("Choose an excerpt up to 10 seconds within the track.")
    first = start_ms * _PILOT_SAMPLE_RATE // 1000
    wanted = length_ms * _PILOT_SAMPLE_RATE // 1000 * _PILOT_FRAME_WIDTH
    # Decode one extra millisecond to prove the submission cannot contain the entire track.
    # Drop that millisecond before building the one immutable audition/upload payload.
    samples = _decode_place(
        ffmpeg, source, start_ms, length_ms + 1, is_cancelled=is_cancelled, runner=runner
    )
    if 0 <= wanted - len(samples) <= MOST_SURPLUS_SAMPLES * _PILOT_FRAME_WIDTH:
        samples = _decode_place(
            ffmpeg,
            source,
            start_ms,
            length_ms + 1 + _FURTHER_MS,
            is_cancelled=is_cancelled,
            runner=runner,
        )
    if len(samples) <= wanted:
        raise ValueError(_NOTHING_FOLLOWS)
    return _canonical_wav(
        bytes(samples[:wanted]),
        first=first,
        channels=1,
        sample_width=_PILOT_FRAME_WIDTH,
        sample_rate=_PILOT_SAMPLE_RATE,
    )


def _decode_place(
    ffmpeg: str,
    source: Path,
    start_ms: int,
    length_ms: int,
    *,
    is_cancelled: Callable[[], bool] | None,
    runner: StreamingRunner,
) -> bytearray:
    """At most ``length_ms`` of audio, without the samples too many a healthy file can give."""

    asked = length_ms * (_PILOT_SAMPLE_RATE // 1000) * _PILOT_FRAME_WIDTH
    limit = asked + MOST_SURPLUS_SAMPLES * _PILOT_FRAME_WIDTH
    samples = bytearray()

    def collect(chunk: bytes) -> None:
        if len(samples) + len(chunk) > limit:
            raise ValueError("The decoder exceeded the excerpt size limit.")
        samples.extend(chunk)

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-ss",
        f"{start_ms / 1000:.3f}",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-threads",
        "1",
        "-i",
        str(source),
        "-t",
        f"{length_ms / 1000:.3f}",
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(_PILOT_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        decoded = runner(
            command, timeout=_DECODE_TIMEOUT_SECONDS, on_stdout=collect, is_cancelled=is_cancelled
        )
    except OSError:
        raise ValueError("The excerpt decoder is unavailable.") from None
    if decoded.cancelled or decoded.timed_out or decoded.returncode != 0:
        raise ValueError("The excerpt could not be decoded.")
    if len(samples) % _PILOT_FRAME_WIDTH:
        raise ValueError(_NOTHING_FOLLOWS)
    # The surplus sits at the start, where earlier audio can come before a small jump.
    del samples[: max(0, len(samples) - asked)]
    return samples


def decode_recognition_snapshot(
    ffmpeg: str, cache_dir: Path, data: bytes, suffix: str, start_ms: int, length_ms: int
) -> RecognitionExcerpt:
    """Decode an immutable private snapshot, never reopen the original pathname in ffmpeg."""

    # ffmpeg needs seekable input for some supported containers. This directory is local to the
    # application's cache and automatically removed, including on decoder or playback errors.
    if suffix not in SUPPORTED_MEDIA_SUFFIXES:
        raise ValueError("Choose a supported audio file for recognition.")
    cache_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="recognition-", dir=cache_dir) as temporary:
        snapshot = Path(temporary) / ("source" + suffix)
        with snapshot.open("xb") as stream:
            stream.write(data)
        return decode_recognition_excerpt(ffmpeg, snapshot, start_ms=start_ms, length_ms=length_ms)
