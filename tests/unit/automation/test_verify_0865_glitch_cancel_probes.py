"""Last-check probes (0.8.65): Pause and Cancel of the glitch check on real, large MP3 files.

Real walks (no fake), in this process and in worker processes; the slow share is a read that
sleeps. The files are synthetic frames without sound.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from beatneat.audio import decode_verify
from beatneat.automation import decode_verify_runs

_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _large(path: Path, megabytes: int) -> tuple[str, int, int]:
    block = _FRAME * 2_400
    with path.open("wb") as file:
        for _ in range(megabytes):
            file.write(block)
    facts = os.stat(path)
    return str(path), facts.st_size, facts.st_mtime_ns


def _seconds_to_stop(
    items: list[tuple[str, int, int]],
    processes: int,
    after: float = 0,
    *,
    reading: threading.Event | None = None,
) -> float:
    cancel = threading.Event()
    asked: list[float] = []

    def press() -> None:
        if reading is None or reading.wait(timeout=10):
            asked.append(time.monotonic())
        cancel.set()

    timer = threading.Timer(after, press)
    timer.start()
    outcomes = list(
        decode_verify_runs.DecodeVerifyRuns._stream_outcomes(items, processes, cancel.is_set)
    )
    ended = time.monotonic()
    timer.cancel()
    assert asked, (
        "the first read did not start within ten seconds"
        if reading is not None
        else f"the walk ended before Cancel was pressed: {len(outcomes)} files"
    )
    assert len(outcomes) < len(items)
    return ended - asked[0]


@pytest.mark.parametrize("processes", [1, 2])
def test_cancel_acts_at_once_in_the_middle_of_large_files(tmp_path: Path, processes: int) -> None:
    # Two workers read two files at once: enough files that Cancel comes in the middle.
    items = [_large(tmp_path / f"{number}.mp3", 120) for number in range(4 * processes)]
    started = time.monotonic()
    outcome = decode_verify.check_stream_detached(*items[0])
    whole = time.monotonic() - started
    assert outcome[3] is None, outcome
    waited = _seconds_to_stop(items, processes, after=whole * 0.5 if processes == 1 else 4.0)
    print(f"one file takes {whole:.2f} s; stopped after {waited:.2f} s ({processes})")
    assert waited < 1.5


def test_a_slow_share_is_seen_at_once_and_continue_waits_responsively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_large(tmp_path / f"{number}.mp3", 2) for number in range(2)]
    real = decode_verify_runs.check_stream_detached
    running: list[str] = []
    reading = threading.Event()

    def slow(path: str, size: int, mtime: int) -> object:
        running.append(path)
        reading.set()
        time.sleep(4)  # one read of a share that answers after four seconds
        return real(path, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", slow)
    first = _seconds_to_stop(items, 1, reading=reading)
    # Continue must wait for the first read, so there is no second read to signal.
    again = _seconds_to_stop(items, 1, after=0.3)
    print(f"stopped after {first:.2f} s, and after {again:.2f} s beside the held walk")
    assert first < 1 and again < 1
    assert len(running) == 1
    outcomes = list(decode_verify_runs.DecodeVerifyRuns._stream_outcomes(items, 1, lambda: False))
    assert [outcome[3] for outcome in outcomes] == [None, None]
