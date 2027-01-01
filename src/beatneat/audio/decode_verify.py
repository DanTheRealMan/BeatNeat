"""One file's full-decode verification (0.8.37 part RP; rules in ``domain/decode_verify``).

:func:`verify_file` decodes the whole file with ffmpeg, the decoder of the duplicate quality
analysis (``audio/quality_analysis``: the same command line, error counting and FLAC MD5 check),
into 16-bit PCM that is measured as it streams, so a file of any length needs a bounded amount of
memory:

* the decoder's error messages (``-err_detect crccheck``) and its warnings about non-conformant
  frames, counted by ``quality_analysis._run``;
* for a FLAC file whose STREAMINFO carries an MD5 signature, ffmpeg's ``md5`` muxer over the
  decoded samples at the file's own bit depth, compared with the signature;
* the 10 ms frame levels (the louder channel's, every fourth sample, as
  ``audio/quality_metrics.frame_energies``) for the dropouts (``quality_metrics.completeness``),
  and which frames are exact digital zeros, for the zero runs: at least one whole 10 ms frame of
  zeros, shorter than a silent gap (1.5 s), inside the track with loud audio on both sides;
* the decoded length (samples ÷ rate) against the header's length;
* 0.8.64: the decoder's warnings and errors by kind, and for an MPEG Layer III file whether its
  frames follow one another (``audio/mpeg_stream_continuity``: the breaks in its bit reservoir
  where frames are missing or damaged) and whether its frames' checksums are right, empty or
  wrong. The file is read once more for that, after the decode (from the system's file cache as a
  rule), a chunk at a time and within the walk's own limits of size and time; what it could not
  check is the measurement's ``stream_state``.

Every invocation is an argument list without a shell, reads nothing from stdin, is bounded in time
and killed when the caller cancels; the file is only read and nothing is written next to it (the
MD5 goes to a temporary file of its own). :func:`verify_detached` runs it in a worker process of
the shared pool (``application/parallel_work``) and says whether the file changed while it was
read, so such a result is never stored.
"""

from __future__ import annotations

import array
import hashlib
import math
import os
import stat
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from beatneat.audio import quality_metrics as metrics
from beatneat.audio.loudness import LoudnessMeasurement, R128Meter
from beatneat.audio.mpeg_stream_continuity import (
    StreamContinuity,
    WalkCancelled,
    walk_stream,
)
from beatneat.audio.quality_analysis import (
    AnalysisCancelled,
    _base_command,
    _Run,
    _run,
    _timeout,
    changed_while_read,
    decoded_pcm_rate,
    file_state,
    flac_md5,
    read_header,
)
from beatneat.domain.audio_quality import HeaderFacts
from beatneat.domain.decode_verify import DecodeMeasurement
from beatneat.media_reads import read_slot

# A header that cannot be read still decodes: the PCM is then asked for at this rate.
FALLBACK_SAMPLE_RATE: Final = 44_100
# Zero runs and dropouts are judged on these frames (``quality_metrics.FRAME_SECONDS``).
FRAME_SECONDS: Final = metrics.FRAME_SECONDS
# A zero run needs this much loud audio (frames) on each side, louder than this on average.
CONTEXT_FRAMES: Final = metrics.DROPOUT_CONTEXT_FRAMES
CONTEXT_DBFS: Final = metrics.DROPOUT_CONTEXT_DBFS
# Runs of zeros this long or longer are silent gaps (a pause, a hidden track), never zero runs.
GAP_SECONDS: Final = metrics.GAP_MIN_SECONDS
# Frames measured per block of streamed PCM (one second at 10 ms frames).
_BLOCK_FRAMES: Final = 100
_SILENCE_DB: Final = -150.0
_MD5_CODECS: Final = {8: "pcm_s8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}


def _power_db(value: float) -> float:
    return _SILENCE_DB if value <= 0 else max(_SILENCE_DB, 10.0 * math.log10(value))


class PcmScanner:
    """Measures streamed little-endian 16-bit PCM 10 ms frame by frame (see the module)."""

    def __init__(self, sample_rate: int, channels: int) -> None:
        self.sample_rate = max(1, int(sample_rate))
        self.channels = max(1, int(channels))
        self.frame_samples = max(1, int(FRAME_SECONDS * self.sample_rate))
        self.frame_bytes = self.frame_samples * self.channels * 2
        self._zero_frame = bytes(self.frame_bytes)
        self._buffer = bytearray()
        self.samples = 0
        self.levels: list[float] = []
        self.zero_frames = bytearray()

    def feed(self, chunk: bytes) -> None:
        self._buffer.extend(chunk)
        block = self.frame_bytes * _BLOCK_FRAMES
        while len(self._buffer) >= block:
            self._measure(bytes(self._buffer[:block]))
            del self._buffer[:block]

    def finish(self) -> None:
        """Measure what is left: whole frames as frames, a last partial frame as samples."""

        usable = len(self._buffer) - len(self._buffer) % self.frame_bytes
        if usable:
            self._measure(bytes(self._buffer[:usable]))
        rest = len(self._buffer) - usable
        self.samples += rest // (2 * self.channels)
        self._buffer.clear()

    def _measure(self, data: bytes) -> None:
        frames = len(data) // self.frame_bytes
        self.samples += frames * self.frame_samples
        values = array.array("h")
        values.frombytes(data)
        if sys.byteorder != "little":  # pragma: no cover - CI and the desktop are little-endian
            values.byteswap()
        per_channel = [
            metrics.frame_energies(values[index :: self.channels], self.sample_rate)
            for index in range(self.channels)
        ]
        loudest = list(map(max, *per_channel)) if len(per_channel) > 1 else per_channel[0]
        self.levels.extend(_power_db(value) for value in loudest[:frames])
        zero = self._zero_frame
        size = self.frame_bytes
        self.zero_frames.extend(
            1 if data[start : start + size] == zero else 0
            for start in range(0, frames * size, size)
        )

    @property
    def seconds(self) -> float:
        return round(self.samples / self.sample_rate, 3)

    def dropouts(self) -> int:
        return metrics.completeness(self.levels).dropouts

    def zero_runs(self) -> tuple[int, int]:
        """(zero runs, the longest in milliseconds): runs of whole zero frames shorter than a
        silent gap, inside the track, with loud audio on both sides."""

        flags = self.zero_frames
        levels = self.levels
        count = len(flags)
        gap_frames = int(GAP_SECONDS / FRAME_SECONDS)
        runs = 0
        longest = 0
        index = 0
        while index < count:
            if not flags[index]:
                index += 1
                continue
            start = index
            while index < count and flags[index]:
                index += 1
            end = index
            length = end - start
            if start == 0 or end >= count or length >= gap_frames:
                continue
            before = levels[max(0, start - CONTEXT_FRAMES) : start]
            after = levels[end : end + CONTEXT_FRAMES]
            if (
                len(before) == CONTEXT_FRAMES
                and len(after) == CONTEXT_FRAMES
                and sum(before) / len(before) > CONTEXT_DBFS
                and sum(after) / len(after) > CONTEXT_DBFS
            ):
                runs += 1
                longest = max(longest, round(length * FRAME_SECONDS * 1000))
        return runs, longest


@read_slot()
def _continuity(
    path: Path, codec: str | None, is_cancelled: Callable[[], bool] | None
) -> StreamContinuity | None:
    """0.8.64: the MPEG Layer III stream check of ``path`` (None for another format). The size is
    the opened file's own, so what is read is bounded by it whatever happens to the file."""

    if codec != "mp3":
        return None
    try:
        with path.open("rb", buffering=0) as stream:
            return walk_stream(stream, os.fstat(stream.fileno()).st_size, is_cancelled=is_cancelled)
    except WalkCancelled as error:
        raise AnalysisCancelled("Cancelled while the stream was checked.") from error
    except OSError:
        return StreamContinuity(state="unread")


# ffmpeg's exit codes for a decode it finished: 0, and 69 (it decoded everything, more than two
# thirds of it with errors). Measured on damaged MP3, FLAC, M4A, Ogg, WMA and WAV files: whenever
# any audio came out, the code was 0.
_COMPLETE_EXITS: Final = frozenset({0, 69})


def _failed_run(run: _Run, samples: int, timeout: float) -> str | None:
    """0.8.64: why the run says nothing about the audio (it was not completed), or None. Without
    any audio it needs ffmpeg's own words about the input: that it holds none (``no_audio``), or
    that it was opened and then decoded to its end; whatever else failed is no finding."""

    if run.timed_out:
        return f"ffmpeg did not finish within {timeout:,.0f} seconds"
    if run.read_error is not None:
        return f"the file could not be read to its end ({run.read_error})"
    # A signal or a Windows exception can come after an input message. FFmpeg also
    # returns its own (unsigned on Windows) errors, e.g. 0xBEBBB1B7 for invalid data.
    code = run.returncode
    if (
        code is None
        or code < 0
        or 0x80000000 <= code < 0x90000000
        or 0xC0000000 <= code < 0xD0000000
    ):
        return "ffmpeg did not exit normally"
    completed = code in _COMPLETE_EXITS
    if samples and not completed:
        return f"ffmpeg ended with exit code {run.returncode} before the decode was complete"
    if samples or run.no_audio or (completed and run.opened):
        return None
    detail = next((line for line in reversed(run.tail) if line.strip()), "")
    return f"ffmpeg ended with exit code {run.returncode} without decoding" + (
        f": {detail}"[:200] if detail else ""
    )


def _md5_codec(header: HeaderFacts | None) -> str | None:
    if header is None or header.codec != "flac" or not header.md5_present:
        return None
    return _MD5_CODECS.get(header.bits_per_sample or 16)


def _decode_header(path: Path) -> HeaderFacts:
    if path.suffix.casefold() == ".wv":
        from beatneat.audio.wavpack_media import wavpack_decode_header

        return wavpack_decode_header(path)
    if path.suffix.casefold() in {".mka", ".mkv", ".webm"}:
        from beatneat.audio.matroska_layout import MatroskaStructureError
        from beatneat.audio.matroska_media import truncated_duration

        try:
            return read_header(path)
        except MatroskaStructureError as error:
            if not error.truncated:
                raise
            return HeaderFacts(duration_seconds=truncated_duration(path))
    return read_header(path)


def verify_file(
    path: Path,
    *,
    ffmpeg: str | None,
    timeout_seconds: float | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    loudness: tuple[R128Meter, Callable[[LoudnessMeasurement], None]] | None = None,
) -> DecodeMeasurement:
    """Decode the whole of one file and measure it (see the module). A failure is the
    measurement's status, never an exception (except a cancel: ``AnalysisCancelled``).
    An optional loudness meter reports a second measurement from the same FFmpeg decode.
    """

    started = time.monotonic()

    def took() -> float:
        return round(time.monotonic() - started, 3)

    header: HeaderFacts | None
    try:
        header = _decode_header(path)
    except Exception:
        header = None
    codec = None if header is None else header.codec
    header_seconds = None if header is None else header.duration_seconds
    if ffmpeg is None:
        return DecodeMeasurement(
            status="decoder_missing",
            codec=codec,
            header_seconds=header_seconds,
            error="ffmpeg was not found. Set the FFmpeg executable in Settings.",
            seconds=took(),
        )
    rate = decoded_pcm_rate(header) if header is not None else FALLBACK_SAMPLE_RATE
    channels = min(2, (header.channels if header is not None else None) or 2)
    command = _base_command(ffmpeg)
    if loudness is not None:
        command += ["-protocol_whitelist", "file,pipe"]
    command += ["-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn"]
    command += ["-ac", str(channels), "-ar", str(rate)]
    command += ["-f", "s16le", "-c:a", "pcm_s16le", "pipe:1"]
    md5_codec = _md5_codec(header)
    expected_md5 = flac_md5(path) if md5_codec is not None else None
    md5_target: Path | None = None
    if expected_md5 is not None and md5_codec is not None:
        handle, name = tempfile.mkstemp(prefix="beatneat-verify-", suffix=".txt")
        os.close(handle)
        md5_target = Path(name)
        md5_target.unlink(missing_ok=True)
        command += ["-map", "0:a:0", "-c:a", md5_codec, "-f", "md5", f"file:{md5_target}"]
    scanner = PcmScanner(rate, channels)
    if loudness is not None:
        command += loudness[0].output(2)
    try:
        try:
            run = _run(
                command,
                timeout=_timeout(path, timeout_seconds),
                max_stdout=0,
                is_cancelled=is_cancelled,
                on_stdout=scanner.feed,
                on_stderr=None if loudness is None else loudness[0].feed,
            )
        except OSError as error:
            return DecodeMeasurement(
                status="incomplete",
                codec=codec,
                header_seconds=header_seconds,
                error=f"ffmpeg could not be started: {error}"[:300],
                seconds=took(),
            )
        if run.cancelled:
            raise AnalysisCancelled("Cancelled while decoding.")
        md5 = "not_flac" if codec != "flac" else "absent"
        if md5_target is not None and run.returncode == 0 and not run.timed_out:
            with suppress(OSError):
                text = md5_target.read_text(encoding="ascii", errors="replace").strip()
                if text.startswith("MD5="):
                    md5 = "match" if text[4:].strip().casefold() == expected_md5 else "mismatch"
    finally:
        if md5_target is not None:
            md5_target.unlink(missing_ok=True)
    if loudness is not None and (run.returncode != 0 or run.timed_out or run.read_error):
        # A missing or incompatible optional filter must leave the ordinary verification
        # available. The second invocation has the original decoder and outputs only.
        return verify_file(
            path, ffmpeg=ffmpeg, timeout_seconds=timeout_seconds, is_cancelled=is_cancelled
        )
    scanner.finish()
    failed = _failed_run(run, scanner.samples, _timeout(path, timeout_seconds))
    if failed is not None:
        return DecodeMeasurement(
            status="incomplete",
            codec=codec,
            header_seconds=header_seconds,
            decoded_seconds=scanner.seconds or None,
            decode_errors=run.errors,
            decode_warnings=run.warnings,
            error_messages=tuple(run.messages),
            error=failed[:300],
            seconds=took(),
            warning_kinds=dict(run.warning_kinds),
            error_kinds=dict(run.error_kinds),
        )
    if scanner.samples == 0:
        detail = next((line for line in reversed(run.tail) if line.strip()), "")
        return DecodeMeasurement(
            status="undecodable",
            codec=codec,
            header_seconds=header_seconds,
            decoded_seconds=0.0,
            decode_errors=run.errors,
            decode_warnings=run.warnings,
            error_messages=tuple(run.messages),
            error=f"no audio decoded (exit {run.returncode}): {detail}"[:300],
            sample_rate=rate,
            channels=channels,
            seconds=took(),
            warning_kinds=dict(run.warning_kinds),
            error_kinds=dict(run.error_kinds),
        )
    if loudness is not None and md5 != "mismatch":
        with suppress(ValueError):
            loudness[1](loudness[0].result(run))
    zero_runs, longest = scanner.zero_runs()
    continuity = _continuity(path, codec, is_cancelled)
    walked = continuity if continuity is not None and continuity.frames else None
    return DecodeMeasurement(
        status="decoded",
        codec=codec,
        header_seconds=header_seconds,
        decoded_seconds=scanner.seconds,
        decode_errors=run.errors,
        decode_warnings=run.warnings,
        error_messages=tuple(run.messages),
        md5=md5,  # type: ignore[arg-type]
        dropouts=scanner.dropouts(),
        zero_runs=zero_runs,
        longest_zero_run_ms=longest,
        sample_rate=rate,
        channels=channels,
        seconds=took(),
        warning_kinds=dict(run.warning_kinds),
        error_kinds=dict(run.error_kinds),
        stream_state=None if continuity is None else continuity.state,
        stream_frames=None if walked is None else walked.frames,
        stream_breaks=None if walked is None else walked.breaks,
        stream_break_seconds=() if walked is None else walked.break_seconds,
        stream_segments=0 if walked is None else walked.segments,
        stream_invalid_frames=0 if walked is None else walked.invalid_frames,
        stream_skipped_bytes=0 if continuity is None else continuity.skipped_bytes,
        stream_unwalked_headers=None if walked is None else walked.unwalked_headers,
        crc_frames=None if walked is None else walked.crc_frames,
        crc_placeholders=0 if walked is None else walked.crc_placeholders,
        crc_wrong=0 if walked is None else walked.crc_wrong,
    )


class _Counted:
    """A file read through the walk, counting the bytes it read."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self.bytes_read = 0

    def read(self, size: int = -1, /) -> bytes:
        data = bytes(self._stream.read(size) or b"")
        self.bytes_read += len(data)
        return data

    def seek(self, offset: int, whence: int = 0, /) -> int:
        return int(self._stream.seek(offset, whence))


_REPARSE_POINT: Final = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _name_state(path: str) -> os.stat_result | None:
    """What the name holds now, without following a link (None: nothing that answers)."""

    try:
        return os.lstat(path)
    except OSError:
        return None


def _plain_file(found: os.stat_result) -> bool:
    """A regular file that is no link and no other reparse point."""

    return stat.S_ISREG(found.st_mode) and not (
        getattr(found, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _same_file(first: os.stat_result, second: os.stat_result) -> bool:
    """One plain file, unchanged: the same device and file id (where the system gives them),
    size and modification time. The rule of the repair receipts' proven identity (0.8.64)."""

    return _plain_file(second) and (
        first.st_dev,
        first.st_ino,
        first.st_size,
        first.st_mtime_ns,
    ) == (second.st_dev, second.st_ino, second.st_size, second.st_mtime_ns)


@read_slot()
def check_stream_detached(
    path: str, size_bytes: int, modified_time_ns: int
) -> tuple[str, StreamContinuity | None, int, str | None]:
    """0.8.64: the stream check of one MP3 without a decode, in a worker process: (path, what the
    walk found, the bytes it read, why there is nothing to record). Nothing is recorded for a file
    that is not there, before the open or after the read (``unavailable``), is no plain file
    (``not_a_plain_file``), is no longer the scanned one (``changed_since_scan``), could not be
    read to its end (``unreadable``) or changed while it was read (``changed_during_check``).

    The name before the open, the open file and the name after the read must be one file (device,
    file id, size, time, a plain file), so a file put at the name for a moment, even one of the
    same size and time, never lends its stream to the scanned one."""

    before = _name_state(path)
    if before is None:
        return path, None, 0, "unavailable"
    if not _plain_file(before):
        return path, None, 0, "not_a_plain_file"
    if (before.st_size, before.st_mtime_ns) != (int(size_bytes), int(modified_time_ns)):
        return path, None, 0, "changed_since_scan"
    counted: _Counted | None = None
    try:
        with open(path, "rb", buffering=0) as raw:
            opened = os.fstat(raw.fileno())
            if not _same_file(before, opened):
                return path, None, 0, "changed_since_scan"
            counted = _Counted(raw)
            found = walk_stream(counted, opened.st_size)
    except OSError:
        return path, None, 0 if counted is None else counted.bytes_read, "unreadable"
    if found.state == "unread":
        return path, None, counted.bytes_read, "unreadable"
    after = _name_state(path)
    if after is None:
        # Nothing answers at the name now: the share may have gone (the run looks), or the file.
        return path, None, counted.bytes_read, "unavailable"
    if not _same_file(opened, after):
        return path, None, counted.bytes_read, "changed_during_check"
    return path, found, counted.bytes_read, None


def with_stream_check(measurement: DecodeMeasurement, found: StreamContinuity) -> DecodeMeasurement:
    """0.8.64: ``measurement`` (a whole decode) with what the stream check alone found beside it,
    as a full check records it after its decode. The checksums are not studied: their finding
    changes how the decode's errors count, which only a whole decode may decide."""

    walked = found if found.frames else None
    return replace(
        measurement,
        stream_state=found.state,
        stream_frames=None if walked is None else walked.frames,
        stream_breaks=None if walked is None else walked.breaks,
        stream_break_seconds=() if walked is None else walked.break_seconds,
        stream_segments=0 if walked is None else walked.segments,
        stream_invalid_frames=0 if walked is None else walked.invalid_frames,
        stream_skipped_bytes=found.skipped_bytes,
        stream_unwalked_headers=None if walked is None else walked.unwalked_headers,
        crc_frames=None,
        crc_placeholders=0,
        crc_wrong=0,
        crc_studied=True,
    )


@read_slot()
def _digest(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None


def verify_detached(
    path: str,
    ffmpeg: str | None,
    timeout_seconds: float | None = None,
    *,
    loudness_true_peak: bool | None = None,
) -> tuple[str, dict[str, Any] | None, tuple[int, int] | None, str | None]:
    """:func:`verify_file` in a worker process: (path, the measurement's document, the size and
    modification time it was measured on, why it is not to be stored): plain values that cross
    the process boundary. A file that changed while it was read (its size, modification time or
    file id) is reported ``changed_during_verification`` and never stored."""

    before = file_state(path)
    if before is None:
        return path, None, None, "unavailable"
    source = Path(path)
    shared: list[LoudnessMeasurement] = []
    collector = (
        (R128Meter(loudness_true_peak), shared.append)
        if ffmpeg is not None and loudness_true_peak is not None
        else None
    )
    sha256 = _digest(source) if collector is not None else None
    try:
        if collector is None:
            measurement = verify_file(source, ffmpeg=ffmpeg, timeout_seconds=timeout_seconds)
        else:
            measurement = verify_file(
                source, ffmpeg=ffmpeg, timeout_seconds=timeout_seconds, loudness=collector
            )
    except AnalysisCancelled:
        return path, None, None, "not_processed"
    except Exception as error:  # one file's surprise is its outcome, never the run's end
        return path, None, None, f"{type(error).__name__}: {error}"[:300]
    if changed_while_read(before, file_state(path)):
        return path, measurement.document(), None, "changed_during_verification"
    document = measurement.document()
    if (
        shared
        and sha256 is not None
        and _digest(source) == sha256
        and not changed_while_read(before, file_state(path))
    ):
        # Workers return this only to the calling process. It is excluded from the
        # public decode result and from its persisted verification document.
        document["_reusable_loudness"] = (sha256, shared[0].blocks, shared[0].peak)
    return path, document, (before[0], before[1]), None


__all__ = [
    "FALLBACK_SAMPLE_RATE",
    "PcmScanner",
    "check_stream_detached",
    "verify_detached",
    "verify_file",
    "with_stream_check",
]
