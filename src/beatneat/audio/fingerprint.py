"""Safe local Chromaprint fingerprint generation through ``fpcalc``."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final, Literal, Protocol, TypedDict

from beatneat.filesystem.executables import find_executable
from beatneat.media_reads import read_slot

MAX_FINGERPRINT_PAYLOAD_CHARS = 1_000_000
FPCALC_PREFIX_SECONDS: Final = 120
# fpcalc -algorithm 2 emits 948 items for 120 s, also possible just below 120 s.
FPCALC_PREFIX_ITEMS: Final = 948
_MAX_FPCALC_STDOUT_BYTES = 2_000_000
_MAX_FPCALC_STDERR_BYTES = 64_000
_PIPE_CHUNK_BYTES = 64 * 1024
_RECOMMENDED_FPCALC = (1, 6, 2)
_FPCALC_VERSION_PATTERN = re.compile(r"^fpcalc version ([0-9]{1,4}(?:\.[0-9]{1,4}){2})(?:\s|$)")
_FPCALC_UPGRADE_COMMANDS: Final = {
    "win32": ("winget upgrade AcoustID.Chromaprint",),
    "darwin": ("brew upgrade chromaprint",),
    "linux": (
        "sudo apt install --only-upgrade libchromaprint-tools",
        "sudo dnf upgrade chromaprint-tools",
        "sudo pacman -Syu chromaprint",
    ),
}


class FingerprintGenerationError(RuntimeError):
    """A local fingerprint could not be generated or validated."""


class FingerprintToolMissing(FingerprintGenerationError):
    """The configured fpcalc program could not be found or started."""


class FingerprintDecodeError(FingerprintGenerationError):
    """fpcalc ran but reported an error reading or decoding this input (non-zero exit).

    Unlike a timeout or a missing executable this is a property of the file's bytes: the
    same input fails the same way again (0.7.18).
    """


@dataclass(frozen=True, slots=True)
class FingerprintAvailability:
    """Whether the configured executable can be resolved without running it."""

    available: bool
    executable: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class FingerprintResult:
    """Validated output from one local Chromaprint invocation.

    ``decoded`` (0.7.97, part A, P3-4): the fingerprint was computed from ffmpeg's
    error-tolerant decode of the file, not from fpcalc reading the file itself."""

    fingerprint: str
    duration_seconds: float
    decoded: bool = False


# 0.7.97 part A (P3-4): the decode Chromaprint resamples to anyway (mono, 11025 Hz),
# so the temporary PCM copy stays small (about 1.3 MB per minute).
_DECODE_SAMPLE_RATE = "11025"
_DECODE_TIMEOUT_SECONDS = 300.0


class CommandRunner(Protocol):
    """Injectable ``subprocess.run`` subset used by deterministic tests."""

    def __call__(
        self,
        command: list[str],
        *,
        capture_output: Literal[True],
        check: Literal[False],
        text: Literal[True],
        timeout: float,
    ) -> subprocess.CompletedProcess[str]: ...


def _run_command(
    command: list[str],
    *,
    capture_output: Literal[True],
    check: Literal[False],
    text: Literal[True],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """Run fpcalc while bounding both captured streams before decoding."""

    del capture_output, check, text
    # fpcalc is a console executable.  Without this flag Windows creates a
    # short-lived console window for every selected track.
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    process = subprocess.Popen(  # nosec B603
        command,
        shell=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creation_flags,
    )
    if process.stdout is None or process.stderr is None:
        process.kill()
        raise OSError("Chromaprint output pipes could not be created.")
    stdout = bytearray()
    stderr = bytearray()
    overflow = threading.Event()

    def drain(stream: BinaryIO, destination: bytearray, limit: int) -> None:
        while chunk := stream.read(_PIPE_CHUNK_BYTES):
            remaining = limit - len(destination)
            if remaining > 0:
                destination.extend(chunk[:remaining])
            if len(chunk) > remaining:
                overflow.set()
                with suppress(OSError):
                    process.kill()
                return

    stdout_thread = threading.Thread(
        target=drain,
        args=(process.stdout, stdout, _MAX_FPCALC_STDOUT_BYTES),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=drain,
        args=(process.stderr, stderr, _MAX_FPCALC_STDERR_BYTES),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        stdout_thread.join()
        stderr_thread.join()
        raise
    stdout_thread.join()
    stderr_thread.join()
    if overflow.is_set():
        return subprocess.CompletedProcess(
            command,
            -1,
            stdout="",
            stderr="Chromaprint output exceeded the safe size limit.",
        )
    return subprocess.CompletedProcess(
        command,
        return_code,
        stdout=stdout.decode("utf-8", errors="replace"),
        stderr=stderr.decode("utf-8", errors="replace"),
    )


class ChromaprintVersionStatus(TypedDict):
    available: bool
    version: str | None
    recommended_version: str
    warning: str | None
    upgrade_commands: list[str]
    download_url: str


class ChromaprintVersionProbe:
    """Read a bounded version once per process for each resolved fpcalc executable."""

    def __init__(
        self,
        *,
        which: Callable[[str], str | None] = find_executable,
        runner: CommandRunner = _run_command,
    ) -> None:
        self._which = which
        self._runner = runner
        self._versions: dict[str, str | None] = {}
        self._lock = threading.Lock()

    def status(self, executable: str, *, platform: str = sys.platform) -> ChromaprintVersionStatus:
        try:
            resolved = self._which(executable)
        except (OSError, ValueError):
            resolved = None
        version = None
        if resolved is not None:
            with self._lock:
                if resolved not in self._versions:
                    self._versions[resolved] = self._read_version(resolved)
                version = self._versions[resolved]
        recommended = ".".join(map(str, _RECOMMENDED_FPCALC))
        old = version is not None and tuple(map(int, version.split("."))) < _RECOMMENDED_FPCALC
        return {
            "available": resolved is not None,
            "version": version,
            "recommended_version": recommended,
            "warning": (
                f"Update Chromaprint from {version} to {recommended} or later. "
                "Fingerprinting still works with this version."
                if old
                else None
            ),
            "upgrade_commands": list(_FPCALC_UPGRADE_COMMANDS.get(platform, ())) if old else [],
            "download_url": "https://acoustid.org/chromaprint",
        }

    def _read_version(self, executable: str) -> str | None:
        try:
            completed = self._runner(
                [executable, "-version"],
                capture_output=True,
                check=False,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        if completed.returncode != 0:
            return None
        match = _FPCALC_VERSION_PATTERN.match(completed.stdout.strip())
        return None if match is None else match[1]


FPCALC_VERSION: Final = ChromaprintVersionProbe()


class ChromaprintAdapter:
    """Execute fpcalc without a shell and validate its JSON response."""

    def __init__(
        self,
        *,
        executable: str = "fpcalc",
        timeout_seconds: float = 120.0,
        which: Callable[[str], str | None] = find_executable,
        runner: CommandRunner = _run_command,
        decode_fallback: bool = False,
        ffmpeg_executable: str = "ffmpeg",
    ) -> None:
        self._configured_executable = executable
        self._timeout_seconds = timeout_seconds
        self._which = which
        self._runner = runner
        # 0.7.97 part A (P3-4, fingerprint_decode_fallback = decode_on_failure).
        self.decode_fallback = decode_fallback
        self.ffmpeg_executable = ffmpeg_executable
        # Review compares the usual prefix, with the duration of the decoded audio.
        self.measure_duration = False
        # The sources whose fingerprint this adapter computed from a decode (for reports).
        self.decoded_paths: set[str] = set()

    @read_slot()
    def fingerprint_decoded(self, path: Path) -> FingerprintResult:
        """0.7.97 part A (P3-4): the fingerprint of ffmpeg's error-tolerant decode
        of ``path`` (``-err_detect ignore_err``: a corrupt frame is skipped, not the end), for a
        file fpcalc cannot read to its end. The source is only read; the temporary PCM copy is
        always deleted. Raises ``FingerprintGenerationError`` without the fallback, without
        ffmpeg, or when the decode fails."""

        if not self.decode_fallback:
            raise FingerprintGenerationError("The fingerprint decode fallback is off.")
        configured = self.ffmpeg_executable.strip() or "ffmpeg"
        ffmpeg = self._which(configured)
        if ffmpeg is None:
            raise FingerprintGenerationError(f"ffmpeg ('{configured}') is not available.")
        handle, name = tempfile.mkstemp(prefix="beatneat-decoded-", suffix=".wav")
        os.close(handle)
        decoded = Path(name)
        try:
            command = [
                ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-err_detect",
                "ignore_err",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                _DECODE_SAMPLE_RATE,
                "-f",
                "wav",
                "-y",
                str(decoded),
            ]
            try:
                completed = self._runner(
                    command,
                    capture_output=True,
                    check=False,
                    text=True,
                    timeout=_DECODE_TIMEOUT_SECONDS,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                message = f"ffmpeg could not decode the file: {exc}"
                raise FingerprintGenerationError(message) from exc
            if completed.returncode != 0 or not decoded.exists() or decoded.stat().st_size <= 44:
                detail = (completed.stderr or "ffmpeg returned a non-zero exit code").strip()
                message = f"ffmpeg could not decode the file: {detail}"
                raise FingerprintGenerationError(message[:500])
            result = self.fingerprint(decoded)
            self.decoded_paths.add(str(path))
            return FingerprintResult(result.fingerprint, result.duration_seconds, decoded=True)
        finally:
            with suppress(OSError):
                decoded.unlink()

    def availability(self) -> FingerprintAvailability:
        """Resolve the executable and provide a user-facing blocked reason."""
        resolved = self._which(self._configured_executable)
        if resolved is None:
            return FingerprintAvailability(
                available=False,
                executable=None,
                reason=f"Chromaprint executable '{self._configured_executable}' is not available.",
            )
        return FingerprintAvailability(
            available=True,
            executable=resolved,
            reason="Chromaprint executable is available.",
        )

    def require_program(self) -> None:
        """Raise :class:`FingerprintToolMissing` when fpcalc is missing or can't start."""

        availability = self.availability()
        if not availability.available or availability.executable is None:
            raise FingerprintToolMissing(availability.reason)
        with suppress(FingerprintDecodeError):  # it ran: whatever it says, it can start
            self._output([availability.executable, "-version"])

    @read_slot()
    def fingerprint(self, path: Path, *, full_track: bool = False) -> FingerprintResult:
        """Generate a bounded fingerprint, optionally covering the entire track."""
        availability = self.availability()
        if not availability.available or availability.executable is None:
            raise FingerprintToolMissing(availability.reason)
        command = [availability.executable, "-json", "-algorithm", "2"]
        if self.measure_duration and not full_track:
            return self._measured(command, path)
        if full_track:
            # fpcalc defaults to a 120-second prefix, even when it reports the full duration.
            command.extend(("-length", "0"))
        command.append(str(path))
        return _parse_result(self._output(command))

    def _measured(self, command: list[str], path: Path) -> FingerprintResult:
        """Read the normal fingerprint and count the entire recording in the same decode.

        fpcalc's plain duration can include trailing tags. In chunk mode it reports the
        time actually decoded. Only the first print is comparable with the Library's.
        """

        deadline = time.monotonic() + self._timeout_seconds

        def chunks(seconds: int) -> FingerprintResult:
            args = [*command, "-length", "0", "-chunk", str(seconds), str(path)]
            start = 0.0
            first = None
            for line in self._output(args, deadline=deadline).splitlines():
                if start % seconds:
                    raise FingerprintGenerationError("Unexpected audio after the last chunk.")
                part = _parse_result(line, start=start)
                if part.duration_seconds > seconds:
                    raise FingerprintGenerationError("Chromaprint returned an invalid chunk.")
                first = first or part
                start += part.duration_seconds
            if first is None:
                raise FingerprintGenerationError("Chromaprint returned no audio.")
            return FingerprintResult(first.fingerprint, start)

        measured = chunks(FPCALC_PREFIX_SECONDS)
        if measured.duration_seconds % FPCALC_PREFIX_SECONDS:
            return measured
        # fpcalc can omit a last chunk too short to print. At an exact boundary,
        # move the boundary at least five seconds clear of the expected end. Keep
        # individual chunks bounded even for long concerts and share the timeout.
        for limit in range(FPCALC_PREFIX_SECONDS + 5, 2 * FPCALC_PREFIX_SECONDS):
            if 5 <= measured.duration_seconds % limit <= limit - 5:
                whole = chunks(limit)
                if 0 <= whole.duration_seconds - measured.duration_seconds < 5:
                    return FingerprintResult(measured.fingerprint, whole.duration_seconds)
                break
        raise FingerprintGenerationError("Chromaprint returned inconsistent lengths.")

    def _output(self, command: list[str], *, deadline: float | None = None) -> str:
        timeout = self._timeout_seconds if deadline is None else deadline - time.monotonic()
        if timeout <= 0:
            raise FingerprintGenerationError("Chromaprint timed out.")
        try:
            completed = self._runner(
                command,
                capture_output=True,
                check=False,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise FingerprintGenerationError(
                f"Chromaprint timed out after {self._timeout_seconds:g} seconds."
            ) from exc
        except OSError as exc:
            raise FingerprintToolMissing(f"Chromaprint could not start: {exc}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or "fpcalc returned a non-zero exit code").strip()[:500]
            raise FingerprintDecodeError(detail)
        if len(completed.stdout) > _MAX_FPCALC_STDOUT_BYTES:
            raise FingerprintGenerationError("Chromaprint response is too large.")
        return completed.stdout


def _parse_result(output: str, *, start: float | None = None) -> FingerprintResult:
    try:
        payload = json.loads(output)
    except (json.JSONDecodeError, TypeError) as exc:
        raise FingerprintGenerationError("Chromaprint returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise FingerprintGenerationError("Chromaprint returned invalid JSON content.")
    timestamp = payload.get("timestamp")
    if start is not None and (isinstance(timestamp, bool) or timestamp != start):
        raise FingerprintGenerationError("Chromaprint returned an invalid chunk time.")
    fingerprint = payload.get("fingerprint")
    duration = payload.get("duration")
    if not isinstance(fingerprint, str) or not fingerprint.strip():
        raise FingerprintGenerationError("Chromaprint response has no fingerprint.")
    if len(fingerprint) > MAX_FINGERPRINT_PAYLOAD_CHARS:
        raise FingerprintGenerationError("Chromaprint fingerprint is too large.")
    if (
        not isinstance(duration, (int, float))
        or isinstance(duration, bool)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise FingerprintGenerationError("Chromaprint response has an invalid duration.")
    return FingerprintResult(fingerprint=fingerprint, duration_seconds=float(duration))
