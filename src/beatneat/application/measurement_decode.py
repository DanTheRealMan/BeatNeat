"""Keep one verified source open while FFmpeg seeks between measurement windows."""

from __future__ import annotations

import math
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO

from beatneat.application.metadata_mutation import checked_source_status
from beatneat.application.source_revision import (
    Revision,
    SourceChangedError,
    opened_source_revision,
    source_revision,
)
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    CompletedRun,
    LosslessCodecError,
    StreamingRunner,
    run_streaming,
)
from beatneat.audio.measurement_windows import DecodeCancelled
from beatneat.audio.tempo_signal import SAMPLE_RATE, VOTE_WINDOW_SECONDS


def _stopped(check: Callable[[], bool] | None) -> bool:
    return check is not None and check()


@lru_cache(maxsize=16)
def _supports_seekable_fd(executable: str) -> bool:
    """Older FFmpeg builds keep using the guarded path for each bounded window."""

    report = bytearray()

    def capture(chunk: bytes) -> None:
        if len(report) + len(chunk) > 16_384:
            raise LosslessCodecError("The FFmpeg protocol list exceeded its expected size.")
        report.extend(chunk)

    try:
        result = run_streaming(
            [executable, "-nostdin", "-hide_banner", "-protocols"],
            timeout=3,
            on_stdout=capture,
            is_cancelled=None,
        )
    except (OSError, LosslessCodecError):
        return False
    if result.returncode or result.timed_out or result.cancelled:
        return False
    _, input_heading, rest = bytes(report).partition(b"Input:")
    inputs, output_heading, _ = rest.partition(b"Output:")
    return bool(input_heading and output_heading) and b"fd" in inputs.split()


@dataclass(frozen=True, slots=True)
class _MeasurementRunner:
    path: Path
    executable: str
    stopped: Callable[[], bool] | None
    stream: BinaryIO | None = None
    expected: Revision | None = None

    def read_three_windows(
        self, starts: tuple[float, ...], *, is_cancelled: Callable[[], bool] | None = None
    ) -> bytearray | None:
        """Try a single clean bounded decode. Ambiguous output needs per-window checks."""
        if (
            sys.platform != "win32"
            or self.stream is None
            or self.expected is None
            or not Path(self.executable).is_absolute()
            or self.path.suffix.casefold() not in {".mp3", ".flac"}
        ):
            return None
        if (
            len(starts) != 3
            or starts[0] != 0
            or not all(math.isfinite(t) for t in starts)
            or not (
                starts[1] >= VOTE_WINDOW_SECONDS and starts[2] - starts[1] >= VOTE_WINDOW_SECONDS
            )
        ):
            raise LosslessCodecError("Expected three non-overlapping tempo windows.")

        def stopping() -> bool:
            return _stopped(self.stopped) or _stopped(is_cancelled)

        if stopping():
            raise DecodeCancelled
        from beatneat.application.windows_measurement import reopened, run_three_inputs

        limit = 3 * VOTE_WINDOW_SECONDS * SAMPLE_RATE * 2
        pcm = bytearray()

        def capture(chunk: bytes) -> None:
            if len(pcm) + len(chunk) > limit:
                raise LosslessCodecError("Excess output from the three-window decoder.")
            pcm.extend(chunk)

        with ExitStack() as files:
            try:
                inputs = tuple(files.enter_context(reopened(self.stream.fileno())) for _ in starts)
            except OSError:
                return None  # The filesystem may not support independent handles.
            # Never turn a failed identity check into permission to try another reader.
            for fd in inputs:
                _accept_revision(opened_source_revision(self.path, fd), self.expected)
            try:
                result = run_three_inputs(
                    _three_inputs(self.executable, starts),
                    (inputs[0], inputs[1], inputs[2]),
                    timeout=30.0,
                    on_stdout=capture,
                    is_cancelled=stopping,
                )
            except (OSError, LosslessCodecError):
                return None
            finally:
                for fd in inputs:
                    _accept_revision(opened_source_revision(self.path, fd), self.expected)
        if result.cancelled or stopping():
            raise DecodeCancelled
        if result.returncode or result.stderr or result.timed_out or len(pcm) != limit:
            return None
        return pcm

    def __call__(
        self,
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        def stopping() -> bool:
            return _stopped(self.stopped) or _stopped(is_cancelled)

        if stopping():
            return CompletedRun(1, "", cancelled=True)

        protocol, allowed_protocol, format_flag, allowed_formats = LOCAL_AUDIO_INPUT_OPTIONS
        if (
            not command
            or command[0] != self.executable
            or command[-1] != "pipe:1"
            or command.count("-i") != 1
            or command.count(protocol) != 1
            or command.count(format_flag) != 1
            or "-fd" in command
        ):
            raise LosslessCodecError("The decoder arguments did not match the measurement input.")
        input_index = command.index("-i")
        protocol_index = command.index(protocol)
        format_index = command.index(format_flag)
        if (
            command[input_index + 1] != str(self.path)
            or protocol_index + 1 >= input_index
            or format_index + 1 >= input_index
            or command[protocol_index + 1] != allowed_protocol
            or command[format_index + 1] != allowed_formats
        ):
            raise LosslessCodecError("The decoder arguments did not match the measurement input.")

        if self.stream is None:
            return run_streaming(
                command, timeout=timeout, on_stdout=on_stdout, is_cancelled=stopping
            )
        args = list(command)
        args[protocol_index + 1] = "fd"
        args[input_index : input_index + 2] = ["-fd", "0", "-i", "fd:"]
        # Popen redirects only stdin to this file. Its child handle refers to the same
        # seekable file object, so the next invocation starts with another rewind.
        self.stream.seek(0)
        return run_streaming(
            args,
            timeout=timeout,
            on_stdout=on_stdout,
            is_cancelled=stopping,
            stdin=self.stream,
        )


def _three_inputs(executable: str, starts: tuple[float, ...]) -> list[str]:
    """Resample each place before concatenation, using the single-window seek and trim."""
    options = [
        executable,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-filter_threads",
        "1",
        "-filter_complex_threads",
        "1",
    ]
    protocol, _, format_flag, allowed_formats = LOCAL_AUDIO_INPUT_OPTIONS
    filters = []
    for index, (start, fd) in enumerate(zip(starts, ("0", "3", "4"), strict=True)):
        options += ["-threads", "1", protocol, "fd", format_flag, allowed_formats]
        if start:
            options += ["-ss", f"{start:.3f}"]
        # A small tail lets the resampler deliver the same last samples as a timed
        # output. Each trim caps its own contribution, so a short place cannot hide.
        options += ["-t", str(VOTE_WINDOW_SECONDS + 0.1), "-fd", fd, "-i", "fd:"]
        filters.append(
            f"[{index}:a:0]aresample={SAMPLE_RATE}:osf=s16:ochl=mono,"
            f"atrim=end_sample={SAMPLE_RATE * VOTE_WINDOW_SECONDS},asetpts=PTS-STARTPTS[p{index}]"
        )
    filters.append("[p0][p1][p2]concat=n=3:v=0:a=1[out]")
    return [
        *options,
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[out]",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "-c:a",
        "pcm_s16le",
        "pipe:1",
    ]


def _accept_revision(actual: Revision, expected: Revision) -> None:
    if actual != expected:
        raise SourceChangedError("The file changed while it was read.")


@contextmanager
def measurement_runner(
    path: Path,
    *,
    ffmpeg: str,
    expected: Revision,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[StreamingRunner]:
    """Bind one track's window decoder to its prior guarded revision.

    Close the audio handle before returning. Refuse results when the opened file or
    its path changed. Leave path-based decoding available when FD input is absent.
    """

    path = path.absolute()
    executable = ffmpeg.strip() or "ffmpeg"
    path_runner = _MeasurementRunner(path, executable, is_cancelled)
    if _stopped(is_cancelled):
        yield path_runner
        return
    supports_fd = _supports_seekable_fd(executable)
    if _stopped(is_cancelled):
        yield path_runner
        return

    if not supports_fd:
        _accept_revision(source_revision(path), expected)
        yield path_runner
        if not _stopped(is_cancelled):
            _accept_revision(source_revision(path), expected)
        return

    checked_source_status(path)
    with path.open("rb", buffering=0) as stream:
        _accept_revision(opened_source_revision(path, stream.fileno()), expected)
        yield _MeasurementRunner(path, executable, is_cancelled, stream, expected)
        if not _stopped(is_cancelled):
            _accept_revision(opened_source_revision(path, stream.fileno()), expected)
