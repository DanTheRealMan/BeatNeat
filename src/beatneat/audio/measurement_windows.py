"""Check the audio delivered by one local, bounded FFmpeg measurement."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from beatneat.audio.lossless_codec import (
    MOST_SURPLUS_SAMPLES,
    CompletedRun,
    LosslessCodecError,
    StreamingRunner,
)
from beatneat.audio.quality_analysis import decoder_found_no_audio, read_failure

DECODER_RULE: Final = 1
DECODER_NOTE: Final = "The decoder skipped a faulty spot."


@dataclass(frozen=True, slots=True)
class DecoderWindow:
    """The requested samples and what arrived before trimming or padding."""

    start_seconds: float
    requested_samples: int
    received_samples: int
    sample_share: float
    error_lines: int
    accepted: bool
    key_accepted: bool | None
    forced_mp3: bool = False
    first_error_lines: int = 0
    timed_out: bool = False
    interrupted: bool = False
    no_audio: bool = False

    @property
    def skipped(self) -> bool:
        return self.forced_mp3 or bool(self.error_lines) or self.sample_share < 1.0


class DecodeCancelled(RuntimeError):
    """A cancelled attempt supplies no evidence."""


class _Oversize(RuntimeError):
    """Stop a decoder which exceeded its local output bound."""


@dataclass(slots=True)
class WindowSource:
    """The current track and the verified start of its MP3 retry, shared by its seeks."""

    path: Path
    mp3_offset: int | None = None


def _wrapped_start(path: Path) -> int | None:
    # The existing inspector verifies the leading ID3 tag, RIFF/WAVE and MPEG frame run.
    # Only enter it after an empty decode, so healthy tracks incur no extra file reads.
    from beatneat.audio.riff_mp3 import inspect_riff_mp3

    layout = inspect_riff_mp3(path)
    if (
        layout is None
        or layout.leading_id3v2 is None
        or layout.first_frame.layer != 3
        or layout.method != "data_chunk"
        or layout.data_chunk is None
        or layout.data_chunk_clamped
        or layout.frames.offset < layout.data_chunk.offset
        or layout.frames.end != layout.data_chunk.end
        or layout.frames.end > layout.riff_end
        or layout.gaps
    ):
        return None
    # A raw MP3 reader would also decode MPEG frames in a later chunk. Require
    # audio to run to the end, except for a RIFF pad byte and a recognized ID3v1.
    end = layout.id3v1.offset if layout.id3v1 is not None else layout.size_bytes
    if end - layout.frames.end not in (0, 1):
        return None
    return layout.frames.offset


def _errors(result: CompletedRun) -> int:
    return sum(bool(line.strip()) for line in result.stderr.splitlines())


def read_window(
    source: WindowSource,
    command: list[str],
    *,
    runner: StreamingRunner,
    timeout: float,
    is_cancelled: Callable[[], bool] | None,
    start: float,
    requested: int,
    width: int,
    max_samples: int,
    error_limit: int = 1,
    key_samples: int | None = None,
    unknown_end: bool = False,
) -> tuple[bytearray, DecoderWindow]:
    """Read once, except for one explicit MP3 retry on a proven ID3-before-RIFF file."""
    pcm = bytearray()
    path = source.path
    limit = (max_samples + MOST_SURPLUS_SAMPLES) * width

    def capture(chunk: bytes) -> None:
        if len(pcm) + len(chunk) > limit:
            raise _Oversize
        pcm.extend(chunk)

    first_errors = 0
    interrupted = False
    while True:
        if is_cancelled is not None and is_cancelled():
            raise DecodeCancelled
        args = command
        if source.mp3_offset is not None:
            index = command.index("-i")
            args = [
                *command[:index],
                "-skip_initial_bytes",
                str(source.mp3_offset),
                "-f",
                "mp3",
                *command[index:],
            ]
        try:
            result = runner(args, timeout=timeout, on_stdout=capture, is_cancelled=is_cancelled)
        except _Oversize:
            interrupted = True
            result = CompletedRun(1, "")
        except (OSError, LosslessCodecError):
            if source.mp3_offset is None:
                raise
            # An interrupted explicit retry must not trigger another whole-track attempt.
            interrupted = True
            result = CompletedRun(1, "")
        if result.cancelled or (is_cancelled is not None and is_cancelled()):
            raise DecodeCancelled
        # FFmpeg can exit successfully after a connection drops. Do not turn an input
        # outage into a claim about damaged frames or select a different audio reader.
        if result.returncode < 0 or any(
            read_failure(line, str(path.absolute())) or read_failure(line, "fd:")
            for line in result.stderr.splitlines()
        ):
            interrupted = True
        if pcm or interrupted or result.timed_out or source.mp3_offset is not None:
            break
        source.mp3_offset = _wrapped_start(path)
        if source.mp3_offset is None:
            break
        first_errors = _errors(result)

    errors = _errors(result)
    received, remainder = divmod(len(pcm), width)
    if received > max_samples:
        # The clock is wrong at the start, where earlier audio can come before a small jump.
        del pcm[: (received - max_samples) * width]
        received = max_samples
    usable = bool(received and not remainder and not result.timed_out and not interrupted)
    # Without a known length, a clean decoder EOF is the end of a short song.
    if unknown_end and usable and not result.returncode and not errors:
        requested = min(requested, received)
    accepted = usable and errors <= error_limit and received * 10 >= requested * 9
    key_accepted = None
    if key_samples is not None:
        # FFmpeg does not associate its error lines with sample positions.
        key_accepted = usable and errors <= 1 and received * 10 >= min(key_samples, requested) * 9
    return pcm, DecoderWindow(
        start_seconds=start,
        requested_samples=requested,
        received_samples=received,
        sample_share=min(received / requested, 1.0),
        error_lines=errors,
        accepted=accepted,
        key_accepted=key_accepted,
        forced_mp3=source.mp3_offset is not None,
        first_error_lines=first_errors,
        timed_out=result.timed_out,
        interrupted=interrupted,
        no_audio=bool(
            not pcm
            and result.returncode
            and not result.timed_out
            and decoder_found_no_audio(result.stderr)
        ),
    )
