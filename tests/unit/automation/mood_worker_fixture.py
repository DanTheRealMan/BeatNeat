"""A stand-in for the mood worker (0.8.64): importable by spawned worker processes, which do not
see a test's monkeypatches. It loads nothing and measures nothing."""

from __future__ import annotations

import os
import sys
import time
from functools import partial
from pathlib import Path

from beatneat.audio.lossless_codec import run_streaming
from beatneat.automation.mood_operations import MeasuredMood
from beatneat.automation.tempo_key_batch import stop_asked
from beatneat.db.tempo_key_batch_repository import BatchTrack


def fixture_worker(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    models: tuple[Path, Path],
    executable: str,
    stop_file: str | None = None,
) -> MeasuredMood:
    # The earlier tracks take longer, so they finish out of order.
    time.sleep(0.05 * (4 - track.ordinal % 4))
    return MeasuredMood(
        {
            "path": str(track.path),
            "status": "abstained",
            "pid": os.getpid(),
            "models": [str(model) for model in models],
            "executable": executable,
            "roots": [str(root) for root in roots],
        }
    )


def stopping_worker(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    models: tuple[Path, Path],
    executable: str,
    stop_file: str | None = None,
) -> MeasuredMood:
    """Measures until the run's stop file appears (as FFmpeg's watchdog would end it), and
    leaves a mark beside the tracks that it started and that it stopped."""

    folder = roots[0]
    (folder / f"started-{track.ordinal}").touch()
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if stop_file is not None and os.path.exists(stop_file):
            (folder / f"stopped-{track.ordinal}").touch()
            return MeasuredMood({"path": str(track.path), "status": "cancelled"})
        time.sleep(0.05)
    return MeasuredMood({"path": str(track.path), "status": "abstained"})


# A child that writes a heartbeat (the time) every 50 ms for up to a minute.
_HEARTBEAT = (
    "import pathlib, sys, time\n"
    "beat = pathlib.Path(sys.argv[1])\n"
    "for _ in range(1200):\n"
    "    beat.write_text(repr(time.time()))\n"
    "    time.sleep(0.05)\n"
)


def child_worker(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    models: tuple[Path, Path],
    executable: str,
    stop_file: str | None = None,
) -> MeasuredMood:
    """Runs a child process the way the mood decoder runs FFmpeg (``run_streaming`` with the
    run's stop request), and marks when it ended."""

    folder = roots[0]
    beat = folder / f"heartbeat-{track.ordinal}"
    run_streaming(
        [sys.executable, "-I", "-c", _HEARTBEAT, str(beat)],
        timeout=60.0,
        on_stdout=None,
        is_cancelled=partial(stop_asked, stop_file),
    )
    (folder / f"ended-{track.ordinal}").touch()
    return MeasuredMood({"path": str(track.path), "status": "cancelled"})


def stopping_read(item: int, *, folder: str, stop_file: str) -> int:
    """A read worked in a worker: the first returns at once, the others wait for the stop."""

    base = Path(folder)
    (base / f"started-{item}").touch()
    if item == 1:
        return item
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if os.path.exists(stop_file):
            (base / f"stopped-{item}").touch()
            return item
        time.sleep(0.05)
    return item


def held_read(item: int, *, folder: str) -> int:
    """A read worked in a worker that never looks at its stop file (T1013f): the first returns
    at once, the others once the folder's ``release`` file appears (at most a minute)."""

    base = Path(folder)
    (base / f"started-{item}").touch()
    if item == 1:
        return item
    deadline = time.monotonic() + 60.0
    while not (base / "release").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    return item
