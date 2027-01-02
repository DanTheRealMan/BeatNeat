"""ffmpeg-backed lossless decoding and FLAC encoding, without a shell (0.7.42).

ffmpeg is an external executable like Chromaprint's ``fpcalc``: it is found through the
``ffmpeg_executable`` setting (a name on ``PATH`` or an absolute path) and ``ffprobe`` beside it.
When either cannot be found, :meth:`FfmpegCodec.availability` says so and conversion is disabled;
nothing else in BeatNeat depends on ffmpeg.

Every invocation is an argument list (never a shell string), reads nothing from stdin, never
overwrites an existing output (``-n``), is bounded in time and in captured diagnostics, and is
killed when the caller cancels. Decoded PCM is streamed through a pipe and hashed in Python, so
the sample data never needs to fit in memory.

The module also reads the facts a verification needs straight from the bytes: a FLAC file's
STREAMINFO block (sample rate, channels, bits per sample, total samples and the MD5 of the
unencoded samples) and Vorbis comments, and a WAV file's ``LIST/INFO`` tags.
"""

from __future__ import annotations

import errno
import hashlib
import json
import struct
import subprocess  # nosec B404
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, BinaryIO, Protocol

from beatneat.filesystem.executables import find_executable
from beatneat.media_reads import read_slot

_PIPE_CHUNK_BYTES = 1024 * 1024
_MAX_STDERR_BYTES = 64_000
_MAX_PROBE_STDOUT_BYTES = 256_000
_MAX_WAV_CHUNKS = 4_096
_MAX_INFO_BYTES = 256 * 1024
_MAX_FLAC_METADATA_BLOCKS = 128
_MAX_VORBIS_BLOCK_BYTES = 1024 * 1024
# Only direct local audio containers. In particular, a source's suffix cannot authorize a
# playlist or concat input that redirects a decoder to some other file or a network resource.
LOCAL_AUDIO_INPUT_OPTIONS = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "aac,aiff,ape,asf,dsf,flac,mov,mp3,mpc,mpc8,ogg,shn,wav,wv",
)
# After a seek FFmpeg cannot know the Vorbis block before the first one it reads. Its clock is
# then wrong by up to a quarter of the difference between a long and a short block. "-t" stops
# by that clock, so a window of a healthy file can be this much too long. The format allows
# blocks of 64 to 8,192 samples; the usual encoder's 256 and 2,048 give 448 samples too many.
# WMA and WebM keep times in whole milliseconds, which gives a few samples at most.
MOST_SURPLUS_SAMPLES = (8_192 - 64) // 4
# A conversion of a long live set reads hundreds of megabytes over a network share.
_MINIMUM_TIMEOUT_SECONDS = 120.0
_SECONDS_PER_MEBIBYTE = 4.0


class LosslessCodecError(RuntimeError):
    """ffmpeg could not be run, or its result could not be validated."""


class LosslessDecodeError(LosslessCodecError):
    """ffmpeg ran and could not decode the input: a property of the file's bytes."""


class LosslessCodecCancelled(LosslessCodecError):
    """The person cancelled while ffmpeg ran; ffmpeg was stopped. Callers tell it from a failure
    by this kind, never by the wording."""


@dataclass(frozen=True, slots=True)
class FfmpegAvailability:
    """Whether ffmpeg and ffprobe can be resolved, without running them."""

    available: bool
    ffmpeg: str | None
    ffprobe: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class AudioStreamFacts:
    """The first audio stream of a file, as ffprobe reports it."""

    codec_name: str
    sample_format: str | None
    sample_rate: int
    channels: int
    bits_per_sample: int | None
    duration_seconds: float | None
    format_name: str | None
    channel_layout: str | None = None
    # How long the sound itself is. ``duration_seconds`` is the whole file, in which another track,
    # such as the names of chapters, can end later.
    stream_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class PcmDigest:
    """MD5 and length of decoded, interleaved little-endian PCM."""

    md5: str
    byte_count: int


@dataclass(frozen=True, slots=True)
class FlacStreamInfo:
    """The mandatory STREAMINFO block of a FLAC file."""

    sample_rate: int
    channels: int
    bits_per_sample: int
    total_samples: int
    md5: str


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """Outcome of one bounded external invocation."""

    returncode: int
    stderr: str
    timed_out: bool = False
    cancelled: bool = False


def check_encoder_space(returncode: int, stderr: str) -> None:
    """Preserve FFmpeg's write error without forwarding its command, paths or diagnostics."""
    if returncode and any(
        line.casefold().endswith((": no space left on device", ": disk quota exceeded"))
        for line in stderr.splitlines()
    ):
        raise OSError(errno.ENOSPC, "No space left on device")


class StreamingRunner(Protocol):
    """Injectable process runner: streams stdout to ``on_stdout`` while bounding the rest."""

    def __call__(
        self,
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun: ...


class LosslessCodec(Protocol):
    """The decode/encode operations the conversion service needs (ffmpeg, or a test double)."""

    def availability(self) -> FfmpegAvailability: ...

    def probe(self, path: Path) -> AudioStreamFacts: ...

    def encode_flac(
        self,
        source: Path,
        destination: Path,
        *,
        sample_bits: int,
        compression_level: int,
        comments: Sequence[tuple[str, str]],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PcmDigest: ...

    def pcm_digest(
        self,
        path: Path,
        *,
        sample_bits: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PcmDigest: ...


@read_slot()
def run_streaming(
    command: Sequence[str],
    *,
    timeout: float,
    on_stdout: Callable[[bytes], None] | None,
    is_cancelled: Callable[[], bool] | None,
    stdin: BinaryIO | None = None,
) -> CompletedRun:
    """Run a console executable without a shell or window.

    An explicit binary input handle replaces the default null input.
    ``on_stdout`` receives output chunks. A thread drains and bounds stderr,
    and a watchdog kills the process at the deadline or on cancellation.
    """

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    process = subprocess.Popen(  # nosec B603
        list(command),
        shell=False,
        stdin=subprocess.DEVNULL if stdin is None else stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creation_flags,
    )
    if process.stdout is None or process.stderr is None:  # pragma: no cover - Popen contract
        process.kill()
        raise LosslessCodecError("ffmpeg output pipes could not be created.")
    return collect_streaming(
        stdout=process.stdout,
        stderr_pipe=process.stderr,
        kill=process.kill,
        wait=process.wait,
        timeout=timeout,
        on_stdout=on_stdout,
        is_cancelled=is_cancelled,
    )


def collect_streaming(
    *,
    stdout: IO[bytes],
    stderr_pipe: IO[bytes],
    kill: Callable[[], None],
    wait: Callable[[], int],
    timeout: float,
    on_stdout: Callable[[bytes], None] | None,
    is_cancelled: Callable[[], bool] | None,
) -> CompletedRun:
    """Use the same output bounds, deadline and cancellation for both Windows and Popen."""
    stderr = bytearray()
    finished = threading.Event()
    reason: list[str] = []

    def drain_stderr(stream: IO[bytes]) -> None:
        while chunk := stream.read(4096):
            remaining = _MAX_STDERR_BYTES - len(stderr)
            if remaining > 0:
                stderr.extend(chunk[:remaining])

    def watchdog() -> None:
        deadline = time.monotonic() + timeout
        while not finished.wait(0.2):
            if time.monotonic() >= deadline:
                reason.append("timeout")
            elif is_cancelled is not None and is_cancelled():
                reason.append("cancelled")
            else:
                continue
            with suppress(OSError):
                kill()
            return

    stderr_thread = threading.Thread(target=drain_stderr, args=(stderr_pipe,), daemon=True)
    watchdog_thread = threading.Thread(target=watchdog, daemon=True)
    stderr_thread.start()
    watchdog_thread.start()
    try:
        while chunk := stdout.read(_PIPE_CHUNK_BYTES):
            if on_stdout is not None:
                on_stdout(chunk)
        returncode = wait()
    except BaseException:
        with suppress(OSError):
            kill()
        wait()
        raise
    finally:
        finished.set()
        stderr_thread.join(timeout=5)
        watchdog_thread.join(timeout=5)
        with suppress(OSError):
            stdout.close()
    return CompletedRun(
        returncode=returncode,
        stderr=stderr.decode("utf-8", errors="replace").strip(),
        timed_out="timeout" in reason,
        cancelled="cancelled" in reason,
    )


class FfmpegCodec:
    """Lossless decode and FLAC encode through ffmpeg/ffprobe argument lists."""

    def __init__(
        self,
        *,
        executable: str = "ffmpeg",
        which: Callable[[str], str | None] = find_executable,
        runner: StreamingRunner = run_streaming,
    ) -> None:
        self._configured = executable.strip() or "ffmpeg"
        self._which = which
        self._runner = runner

    def availability(self) -> FfmpegAvailability:
        """Resolve ffmpeg, then ffprobe beside it (or on PATH), with a user-facing reason."""

        ffmpeg = self._which(self._configured)
        if ffmpeg is None:
            return FfmpegAvailability(
                available=False,
                ffmpeg=None,
                ffprobe=None,
                reason=(
                    f"ffmpeg executable '{self._configured}' was not found; WAV and SHN "
                    "conversion to FLAC is disabled."
                ),
            )
        resolved = Path(ffmpeg)
        sibling = resolved.with_name("ffprobe" + resolved.suffix)
        ffprobe = self._which(str(sibling)) or self._which("ffprobe")
        if ffprobe is None:
            return FfmpegAvailability(
                available=False,
                ffmpeg=ffmpeg,
                ffprobe=None,
                reason=(
                    f"ffprobe was not found next to {ffmpeg} or on PATH; WAV and SHN conversion "
                    "to FLAC is disabled."
                ),
            )
        return FfmpegAvailability(
            available=True,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
            reason="ffmpeg and ffprobe are available.",
        )

    def probe(self, path: Path, *, local_audio_only: bool = False) -> AudioStreamFacts:
        """Read the first audio stream's codec, sample format, rate, channels and depth."""

        availability = self._require()
        output = bytearray()

        def collect(chunk: bytes) -> None:
            if len(output) + len(chunk) > _MAX_PROBE_STDOUT_BYTES:
                raise LosslessCodecError("ffprobe returned an oversized response.")
            output.extend(chunk)

        command = [
            str(availability.ffprobe),
            "-v",
            "error",
            *(LOCAL_AUDIO_INPUT_OPTIONS if local_audio_only else ()),
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_fmt,sample_rate,channels,channel_layout,bits_per_sample,"
            "bits_per_raw_sample,duration:format=duration,format_name",
            "-of",
            "json",
            str(path),
        ]
        completed = self._run(command, timeout=60.0, on_stdout=collect, is_cancelled=None)
        if completed.returncode != 0:
            raise LosslessDecodeError(_detail(completed, "ffprobe could not read the file."))
        try:
            payload = json.loads(bytes(output).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LosslessCodecError("ffprobe returned invalid JSON.") from exc
        return _stream_facts(payload)

    def encode_flac(
        self,
        source: Path,
        destination: Path,
        *,
        sample_bits: int,
        compression_level: int,
        comments: Sequence[tuple[str, str]],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PcmDigest:
        """Encode ``source`` to a new FLAC file and hash the source's decoded PCM in one pass.

        One ffmpeg process decodes the source once and feeds both outputs: the FLAC encoder
        (``destination``, never overwritten) and interleaved little-endian PCM on stdout, whose
        MD5 is the source digest the FLAC must reproduce. Only the given Vorbis comments are
        written (``-map_metadata -1``; the conversion passes none and tags the staged copy with
        the FLAC tag writer afterwards), with bit-exact muxing (no encoder version tag).
        """

        if not 0 <= compression_level <= 8:
            raise LosslessCodecError("FLAC compression level must be between 0 and 8.")
        availability = self._require()
        codec, raw_format = _pcm_format(sample_bits)
        metadata: list[str] = []
        for key, value in comments:
            metadata.extend(["-metadata", f"{key}={value}"])
        command = [
            str(availability.ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-n",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            *metadata,
            "-fflags",
            "+bitexact",
            "-flags:a",
            "+bitexact",
            "-c:a",
            "flac",
            "-compression_level",
            str(compression_level),
            "-f",
            "flac",
            str(destination),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-c:a",
            codec,
            "-f",
            raw_format,
            "pipe:1",
        ]
        return self._digest(command, source, is_cancelled=is_cancelled)

    def pcm_digest(
        self,
        path: Path,
        *,
        sample_bits: int,
        is_cancelled: Callable[[], bool] | None = None,
        also: Callable[[bytes], None] | None = None,
    ) -> PcmDigest:
        """Decode a file's first audio stream to interleaved little-endian PCM and hash it.

        0.9.13: ``also`` gets each piece of the same samples, for a digest over several files."""

        availability = self._require()
        codec, raw_format = _pcm_format(sample_bits)
        command = [
            str(availability.ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-c:a",
            codec,
            "-f",
            raw_format,
            "pipe:1",
        ]
        return self._digest(command, path, is_cancelled=is_cancelled, also=also)

    def _digest(
        self,
        command: list[str],
        input_path: Path,
        *,
        is_cancelled: Callable[[], bool] | None,
        also: Callable[[bytes], None] | None = None,
    ) -> PcmDigest:
        digest = hashlib.md5(usedforsecurity=False)
        count = 0

        def consume(chunk: bytes) -> None:
            nonlocal count
            digest.update(chunk)
            count += len(chunk)
            if also is not None:
                also(chunk)

        completed = self._run(
            command,
            timeout=_timeout_for(input_path),
            on_stdout=consume,
            is_cancelled=is_cancelled,
        )
        if completed.cancelled:
            raise LosslessCodecCancelled("The conversion was cancelled.")
        if completed.timed_out:
            raise LosslessCodecError("ffmpeg did not finish within its time limit.")
        if completed.returncode != 0 or completed.stderr:
            raise LosslessDecodeError(_detail(completed, "ffmpeg could not decode the audio."))
        if count == 0:
            raise LosslessDecodeError("The file holds no decodable audio samples.")
        return PcmDigest(md5=digest.hexdigest(), byte_count=count)

    def _require(self) -> FfmpegAvailability:
        availability = self.availability()
        if not availability.available:
            raise LosslessCodecError(availability.reason)
        return availability

    def _run(
        self,
        command: list[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        try:
            return self._runner(
                command, timeout=timeout, on_stdout=on_stdout, is_cancelled=is_cancelled
            )
        except OSError as exc:
            raise LosslessCodecError(f"ffmpeg could not start: {exc}") from exc


def read_flac_streaminfo(path: Path) -> FlacStreamInfo:
    """Parse the STREAMINFO block that must open a FLAC file (no ID3 prefix accepted)."""

    with path.open("rb") as stream:
        header = stream.read(42)
    if len(header) < 42 or header[:4] != b"fLaC":
        raise LosslessCodecError("The file does not start with a FLAC stream marker.")
    block_type = header[4] & 0x7F
    block_length = int.from_bytes(header[5:8], "big")
    if block_type != 0 or block_length != 34:
        raise LosslessCodecError("The FLAC file does not start with a STREAMINFO block.")
    info = header[8:42]
    packed = int.from_bytes(info[10:18], "big")
    sample_rate = packed >> 44
    channels = ((packed >> 41) & 0x7) + 1
    bits_per_sample = ((packed >> 36) & 0x1F) + 1
    total_samples = packed & 0xFFFFFFFFF
    return FlacStreamInfo(
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=bits_per_sample,
        total_samples=total_samples,
        md5=info[18:34].hex(),
    )


def read_flac_vorbis_comments(path: Path) -> tuple[tuple[str, str], ...]:
    """The Vorbis comments of a FLAC file as (UPPER-CASE key, value) pairs, in file order."""

    with path.open("rb") as stream:
        if stream.read(4) != b"fLaC":
            raise LosslessCodecError("The file does not start with a FLAC stream marker.")
        for _ in range(_MAX_FLAC_METADATA_BLOCKS):
            header = stream.read(4)
            if len(header) < 4:
                break
            last = bool(header[0] & 0x80)
            block_type = header[0] & 0x7F
            length = int.from_bytes(header[1:4], "big")
            if block_type == 4:
                if length > _MAX_VORBIS_BLOCK_BYTES:
                    raise LosslessCodecError("The FLAC Vorbis comment block is too large.")
                return _vorbis_comments(stream.read(length))
            if last:
                break
            stream.seek(length, 1)
    return ()


def _vorbis_comments(block: bytes) -> tuple[tuple[str, str], ...]:
    try:
        vendor_length = struct.unpack_from("<I", block, 0)[0]
        offset = 4 + vendor_length
        (count,) = struct.unpack_from("<I", block, offset)
        offset += 4
        comments: list[tuple[str, str]] = []
        for _ in range(min(count, 4096)):
            (length,) = struct.unpack_from("<I", block, offset)
            offset += 4
            text = block[offset : offset + length].decode("utf-8", errors="replace")
            offset += length
            key, separator, value = text.partition("=")
            if separator:
                comments.append((key.upper(), value))
    except struct.error as exc:
        raise LosslessCodecError("The FLAC Vorbis comment block is malformed.") from exc
    return tuple(comments)


def read_wav_info_tags(path: Path) -> dict[str, str]:
    """The ``LIST/INFO`` text tags of a RIFF/WAVE file (empty when absent or unreadable).

    Chunks are walked by their headers with seeks, so the audio data is never read; the walk is
    bounded in chunk count and INFO size. Text is decoded as UTF-8, else Windows-1252/Latin-1.
    """

    tags: dict[str, str] = {}
    try:
        with path.open("rb") as stream:
            header = stream.read(12)
            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return tags
            for _ in range(_MAX_WAV_CHUNKS):
                chunk_header = stream.read(8)
                if len(chunk_header) < 8:
                    break
                chunk_id = chunk_header[:4]
                size = int.from_bytes(chunk_header[4:8], "little")
                if chunk_id == b"LIST":
                    if size < 4 or size > _MAX_INFO_BYTES:
                        stream.seek(size + (size & 1), 1)
                        continue
                    body = stream.read(size)
                    if size & 1:
                        stream.seek(1, 1)
                    if body[:4] == b"INFO":
                        tags.update(_info_entries(body[4:]))
                    continue
                stream.seek(size + (size & 1), 1)
    except OSError:
        return {}
    return tags


def _info_entries(body: bytes) -> dict[str, str]:
    entries: dict[str, str] = {}
    offset = 0
    while offset + 8 <= len(body):
        chunk_id = body[offset : offset + 4]
        size = int.from_bytes(body[offset + 4 : offset + 8], "little")
        raw = body[offset + 8 : offset + 8 + size]
        offset += 8 + size + (size & 1)
        try:
            key = chunk_id.decode("ascii")
        except UnicodeDecodeError:
            continue
        if not key.isalnum():
            continue
        entries.setdefault(key, _decode_text(raw.split(b"\x00", 1)[0]))
    return entries


def _decode_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("latin-1")


def _stream_facts(payload: object) -> AudioStreamFacts:
    if not isinstance(payload, Mapping):
        raise LosslessCodecError("ffprobe returned an unexpected document.")
    streams = payload.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], Mapping):
        raise LosslessDecodeError("The file has no audio stream.")
    stream = streams[0]
    format_section = payload.get("format")
    format_mapping = format_section if isinstance(format_section, Mapping) else {}
    codec_name = str(stream.get("codec_name") or "")
    raw_bits = _int(stream.get("bits_per_raw_sample")) or _int(stream.get("bits_per_sample"))
    sample_rate = _int(stream.get("sample_rate"))
    channels = _int(stream.get("channels"))
    if not codec_name or not sample_rate or not channels:
        raise LosslessDecodeError("ffprobe could not read the audio stream's format.")
    format_name = format_mapping.get("format_name")
    sample_format = stream.get("sample_fmt")
    return AudioStreamFacts(
        codec_name=codec_name,
        sample_format=str(sample_format) if sample_format else None,
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=raw_bits or None,
        duration_seconds=_seconds(format_mapping.get("duration")),
        format_name=str(format_name) if format_name else None,
        channel_layout=str(stream.get("channel_layout") or "") or None,
        stream_seconds=_seconds(stream.get("duration")),
    )


def _seconds(value: object) -> float | None:
    try:
        return None if value is None else float(str(value))
    except ValueError:
        return None


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _pcm_format(sample_bits: int) -> tuple[str, str]:
    if sample_bits == 8:
        return "pcm_u8", "u8"
    if sample_bits == 16:
        return "pcm_s16le", "s16le"
    if sample_bits == 24:
        return "pcm_s24le", "s24le"
    raise LosslessCodecError(f"{sample_bits}-bit audio is not converted.")


def _timeout_for(path: Path) -> float:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return max(_MINIMUM_TIMEOUT_SECONDS, size / (1024 * 1024) * _SECONDS_PER_MEBIBYTE)


def _detail(completed: CompletedRun, fallback: str) -> str:
    text = " ".join(completed.stderr.split())
    return (text[:500] if text else fallback) + (
        "" if completed.returncode == 0 else f" (exit code {completed.returncode})"
    )
