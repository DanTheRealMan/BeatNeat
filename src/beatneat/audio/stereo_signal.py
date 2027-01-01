"""The stereo character of a recording (0.7.97, part A: P3-13).

A stereo copy of a hit first released before stereo records existed (examples: the Four Aces,
Ned Miller) is a re-recording; without this check such a copy could be written to the original
mono single. The side signal (L-R)/2 of a mono recording is silent
however it was transferred (side minus mid below about -40 dB); a real stereo mix carries it
(-25 to -6 dB).

:func:`side_to_mid_db` measures 60 s from 20 s in with ffmpeg's ``volumedetect`` on the mid
((L+R)/2) and side ((L-R)/2) channels. Read-only; no audio is kept.
"""

from __future__ import annotations

import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

from beatneat.filesystem.executables import find_executable
from beatneat.media_reads import read_slot

# Real side energy: a side signal no more than this far below the mid signal.
STEREO_SIDE_THRESHOLD_DB: Final = -30.0
_MEAN_VOLUME: Final = re.compile(r"mean_volume:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dB")
_TIMEOUT_SECONDS: Final = 120.0

type Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


@read_slot()
def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.run(  # nosec B603
        command,
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_TIMEOUT_SECONDS,
        check=False,
        creationflags=flags,
    )


def _mean_volume(
    path: Path, expression: str, *, ffmpeg: str, start: float, seconds: float, runner: Runner
) -> float | None:
    command = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-ss",
        f"{start:g}",
        "-t",
        f"{seconds:g}",
        "-i",
        str(path),
        "-af",
        f"pan=mono|c0={expression},volumedetect",
        "-f",
        "null",
        "-",
    ]
    try:
        completed = runner(command)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = _MEAN_VOLUME.search(completed.stderr or "")
    if found is None:
        return None
    value = found.group(1)
    return float("-inf") if value in {"-inf", "inf"} else float(value)


def side_to_mid_db(
    path: Path,
    *,
    ffmpeg_executable: str = "ffmpeg",
    start: float = 20.0,
    seconds: float = 60.0,
    which: Callable[[str], str | None] = find_executable,
    runner: Runner = _run,
) -> float | None:
    """The side signal's mean level minus the mid signal's (dB); None without ffmpeg or a
    measurement. A silent side gives ``-inf``."""

    ffmpeg = which(ffmpeg_executable.strip() or "ffmpeg")
    if ffmpeg is None:
        return None
    mid = _mean_volume(
        path, "0.5*c0+0.5*c1", ffmpeg=ffmpeg, start=start, seconds=seconds, runner=runner
    )
    side = _mean_volume(
        path, "0.5*c0-0.5*c1", ffmpeg=ffmpeg, start=start, seconds=seconds, runner=runner
    )
    if mid is None or side is None or mid == float("-inf"):
        return None
    return side - mid


def has_real_side_energy(difference_db: float | None) -> bool:
    """A real stereo mix: the side signal within :data:`STEREO_SIDE_THRESHOLD_DB` of the mid."""

    return difference_db is not None and difference_db > STEREO_SIDE_THRESHOLD_DB


__all__ = ["STEREO_SIDE_THRESHOLD_DB", "has_real_side_energy", "side_to_mid_db"]
