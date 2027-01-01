"""Decode a file's audio once, error-tolerant, and hash the PCM (0.8.x, part D).

The lossless repairs (the MP3 duration header, the FLAC rebuild and the audio taken from a backup
copy) prove what they changed by decoding: the same PCM before and after, or a copy that decodes
with fewer errors. ``lossless_codec.FfmpegCodec.pcm_digest`` stops at the first decode error
(``-xerror``), which is right for a conversion but not for a file that is known to have a few; this
decode keeps going past them, counts ffmpeg's error lines and hashes the PCM it produced. Every
invocation is an argument list (no shell), reads no stdin, writes only to the pipe and is bounded in
time; nothing is written to disk.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    CompletedRun,
    StreamingRunner,
    run_streaming,
)

SampleFormat = Literal["f32le", "s16le", "s24le", "s32le"]
_CODECS: Final[dict[str, tuple[str, int]]] = {
    "f32le": ("pcm_f32le", 4),
    "s16le": ("pcm_s16le", 2),
    "s24le": ("pcm_s24le", 3),
    "s32le": ("pcm_s32le", 4),
}
_MINIMUM_TIMEOUT_SECONDS: Final = 120.0
_SECONDS_PER_MEBIBYTE: Final = 4.0
_SAMPLE_LINES: Final = 3
# ffmpeg opens the cover too, and names the reader that complains: "[png @ 0000013a] Invalid ...".
_PICTURE_LINE: Final = re.compile(
    r"\[(?:png|apng|mjpegb?|ljpeg|jpeg2000|jpegls|gif|bmp|webp|tiff)(?:_pipe)? @"
    r"|\[[^]]*\].*\bpicture\b",  # "[in#0 @ 0000013a] Invalid picture type: 99."
    re.IGNORECASE,
)
_REPEATED: Final = re.compile(r"Last message repeated \d+ times")
# 0.9.10: FFmpeg 4.4 miscounts the time stamps of some good Ogg Vorbis files. Raw PCM has none, and
# every sample arrives: the same bytes come with corrected time stamps, without a word.
_TIME_OF_RAW_PCM: Final = re.compile(
    r"\[[fs]\d\dle @ [^]]*\] Application provided invalid, non monotonically increasing dts "
)


class DecodeUnavailableError(RuntimeError):
    """ffmpeg could not be run (missing, timed out, cancelled)."""


@dataclass(frozen=True, slots=True)
class DecodedAudio:
    """The decoded PCM's SHA-256 (and MD5, which a FLAC STREAMINFO block carries) and length,
    and the decoder's complaints."""

    sha256: str
    md5: str
    byte_count: int
    channels: int
    sample_bytes: int
    sample_rate: int
    error_lines: int
    error_sample: tuple[str, ...]
    returncode: int

    @property
    def sample_frames(self) -> int:
        width = self.channels * self.sample_bytes
        return self.byte_count // width if width else 0

    @property
    def seconds(self) -> float:
        return self.sample_frames / self.sample_rate if self.sample_rate else 0.0

    @property
    def clean(self) -> bool:
        return self.error_lines == 0 and self.returncode == 0 and self.byte_count > 0

    def document(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "samples": self.sample_frames,
            "seconds": round(self.seconds, 3),
            "error_lines": self.error_lines,
            "errors": list(self.error_sample),
            "clean": self.clean,
        }


def decode_audio(
    path: Path,
    *,
    ffmpeg: str,
    sample_format: SampleFormat,
    channels: int,
    sample_rate: int,
    require_valid_frame_checksums: bool = False,
    local_audio_only: bool = False,
    skip_initial_bytes: int = 0,
    checks_frames: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
    listener: Callable[[bytes], None] | None = None,
    needs_md5: bool = True,
) -> DecodedAudio:
    """Decode the first audio stream to interleaved little-endian PCM and hash it.

    The channels and sample rate are the stream's own (no remix, no resampling: ffmpeg is not
    asked to convert either); they only turn the byte count into samples and seconds.
    ``require_valid_frame_checksums`` enables decoder checksum errors for staged MPEG repairs.
    ``checks_frames`` only reports such errors: of a FLAC's frames and a WavPack's blocks.
    ``listener`` gets the same bytes as the hash. Without ``needs_md5`` the MD5 stays empty.
    """

    codec, _ = _CODECS[sample_format]
    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error"]
    if require_valid_frame_checksums:
        command.extend(("-err_detect", "crccheck+explode"))
    elif checks_frames:
        command.extend(("-err_detect", "crccheck"))
    if local_audio_only:
        command.extend(LOCAL_AUDIO_INPUT_OPTIONS)
    if skip_initial_bytes:
        # Read the same local source from the retained stream's first frame for a
        # read-only comparison. Do not force an input codec, channel count or rate.
        if skip_initial_bytes < 0 or not local_audio_only:
            raise ValueError("A frame offset requires a local audio file.")
        command.extend(("-skip_initial_bytes", str(skip_initial_bytes)))
    command.extend(("-i", str(path), "-map", "0:a:0", "-c:a", codec, "-f", sample_format, "pipe:1"))
    return decode_pcm_command(
        command,
        timeout=decode_timeout(path),
        sample_format=sample_format,
        channels=channels,
        sample_rate=sample_rate,
        is_cancelled=is_cancelled,
        runner=runner,
        listener=listener,
        needs_md5=needs_md5,
    )


class WideSamples:
    """Hashes samples of 24 bits as a decoder gives them in 32 bits: with an empty lowest byte.

    ffmpeg works on 24 bits inside of 32 and leaves the lowest byte filled. Only what it writes
    in 24 bits is what an encoder of 24 bits gets."""

    def __init__(self, take: Callable[[bytes], None]) -> None:
        self._take = take
        self.rest = b""

    def feed(self, chunk: bytes) -> None:
        chunk = self.rest + chunk
        whole = len(chunk) - len(chunk) % 3
        self.rest = chunk[whole:]
        wide = bytearray(whole // 3 * 4)
        for byte in range(3):
            wide[byte + 1 :: 4] = chunk[byte:whole:3]
        self._take(bytes(wide))


def decode_pcm_command(
    command: Sequence[str],
    *,
    timeout: float,
    sample_format: SampleFormat,
    channels: int,
    sample_rate: int,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
    widened: bool = False,
    listener: Callable[[bytes], None] | None = None,
    needs_md5: bool = True,
    dropped_bytes: int = 0,
) -> DecodedAudio:
    """Hash PCM from an internally constructed FFmpeg command that writes only to stdout.

    ``listener`` gets the same bytes as the hash. Without ``needs_md5`` the MD5 stays empty, which
    saves a third of the time. The lowest ``dropped_bytes`` of each sample count as 0: a file of
    fewer bits cuts them off."""

    if widened and sample_format != "s24le":
        raise ValueError("Only samples of 24 bits are widened.")
    width = 4 if widened else _CODECS[sample_format][1]
    digest = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    count = 0

    def consume(chunk: bytes) -> None:
        nonlocal count
        if dropped_bytes:
            cut = bytearray(chunk)
            for byte in range(dropped_bytes):
                start = (byte - count) % width
                cut[start::width] = bytes(len(range(start, len(cut), width)))
            chunk = bytes(cut)
        digest.update(chunk)
        if needs_md5:
            md5.update(chunk)
        count += len(chunk)
        if listener is not None:
            listener(chunk)

    wide = WideSamples(consume) if widened else None
    try:
        completed: CompletedRun = runner(
            command,
            timeout=timeout,
            on_stdout=consume if wide is None else wide.feed,
            is_cancelled=is_cancelled,
        )
    except OSError as exc:
        raise DecodeUnavailableError(f"ffmpeg could not start: {exc}") from exc
    if completed.cancelled:
        raise DecodeUnavailableError("The decode was cancelled.")
    if completed.timed_out:
        raise DecodeUnavailableError("ffmpeg did not finish within its time limit.")
    if wide is not None:
        # A piece of a sample at the end makes the length wrong, which every reader refuses.
        consume(wide.rest)
    lines = _decoder_lines(completed.stderr)
    return DecodedAudio(
        sha256=digest.hexdigest(),
        md5=md5.hexdigest() if needs_md5 else "",
        byte_count=count,
        channels=max(1, channels),
        sample_bytes=width,
        sample_rate=sample_rate,
        error_lines=len(lines),
        error_sample=tuple(line[:200] for line in lines[:_SAMPLE_LINES]),
        returncode=completed.returncode,
    )


def _decoder_lines(stderr: str) -> list[str]:
    """FFmpeg's error lines without those about the time stamps of the raw PCM it writes."""

    kept: list[str] = []
    about_time = False
    for line in filter(None, map(str.strip, stderr.splitlines())):
        if _REPEATED.search(line) is None:
            about_time = _TIME_OF_RAW_PCM.match(line) is not None
        if not about_time:
            kept.append(line)
    return kept


def audio_complaints(stderr: str) -> str:
    """0.9.1: ffmpeg's error lines without those about a cover or another picture in the file: a
    picture with a wrong type is no damage to the audio."""

    kept: list[str] = []
    about_picture = False
    for line in stderr.splitlines():
        if _REPEATED.search(line) is None:
            about_picture = _PICTURE_LINE.match(line.strip()) is not None
        if not about_picture:
            kept.append(line)
    return "\n".join(kept)


def decode_timeout(path: Path) -> float:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return max(_MINIMUM_TIMEOUT_SECONDS, size / (1024 * 1024) * _SECONDS_PER_MEBIBYTE)


__all__ = [
    "DecodeUnavailableError",
    "DecodedAudio",
    "SampleFormat",
    "audio_complaints",
    "decode_audio",
]
