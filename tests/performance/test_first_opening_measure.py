"""What ``first_opening.py`` counts when a window stands still: every stop that the program
makes, and not how fast the computer is."""

from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable
from itertools import pairwise
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from tests.performance.first_opening import (
    NOTES,
    READERS,
    BeatsBesideReaders,
    _as_the_program,  # noqa: F401
    at_work,
    what_counts,
)
from tests.performance.test_v0911_proof_large_library import LONGEST, _turns
from tests.ui.conftest import qapp as qapp

pytestmark = pytest.mark.performance
STOP = 0.3


def _another_thread_sleeps_with_the_lock() -> None:
    def sleep() -> None:
        if sys.platform == "win32":
            ctypes.PyDLL("kernel32").Sleep(int(STOP * 1_000))
        else:
            ctypes.PyDLL(None).usleep(int(STOP * 1_000_000))

    worker = threading.Thread(target=sleep)
    worker.start()
    worker.join()


def _another_thread_works() -> None:
    def work() -> None:
        until = time.thread_time() + STOP
        while time.thread_time() < until:
            sum(range(2_000))

    worker = threading.Thread(target=work)
    worker.start()
    worker.join()


def _the_window_works(seconds: float = STOP) -> None:
    until = time.thread_time() + seconds
    while time.thread_time() < until:
        sum(range(2_000))


def _the_window_works_without_the_lock() -> None:
    block = bytes(2_000_000)
    until = time.thread_time() + STOP
    while time.thread_time() < until:
        hashlib.sha256(block)


def _a_slow_read() -> None:
    slow, answer = os.pipe()
    threading.Timer(STOP, os.write, (answer, b"late")).start()
    assert os.read(slow, 4) == b"late"
    os.close(slow)
    os.close(answer)


@pytest.fixture(autouse=True)
def _shared_lock(_as_the_program: None) -> None:  # noqa: F811
    """The program's own switch interval and its clock."""


def _stop(what: Callable[[], None], *, readers: int = READERS) -> tuple[float, float]:
    """The longest stop of a window that does ``what`` once, and the part of it that counts."""

    with at_work(readers) as threads, BeatsBesideReaders(threads) as beats:
        QTimer.singleShot(50, what)
        _turns(200)
    stops = [later - earlier for earlier, later in pairwise(beats.times)]
    print(what.__name__, max(stops), max(beats.counted), flush=True)
    return max(stops), max(beats.counted)


@pytest.mark.no_cover
@pytest.mark.parametrize(
    "what",
    [
        _another_thread_sleeps_with_the_lock,
        _another_thread_works,
        _the_window_works,
        _the_window_works_without_the_lock,
        _a_slow_read,
    ],
)
def test_a_stop_of_the_program_counts(qapp: Any, what: Callable[[], None]) -> None:
    assert _stop(what)[1] > LONGEST


@pytest.mark.no_cover
def test_waiting_for_the_readers_of_the_test_does_not_count(qapp: Any) -> None:
    """Twelve readers are what two are on a slow computer: one of them always wants the lock."""

    stop, counted = _stop(lambda: _the_window_works(0.1), readers=12)
    if NOTES:
        assert counted < LONGEST < stop
    else:
        assert counted == stop


ALONE = {"worked": 0.05, "unserved": 0.0, "runs": 400, "readers": 0.0}


@pytest.mark.parametrize(
    ("stop", "notes", "counts"),
    [
        pytest.param(0.3, ALONE | {"process": 0.3}, 0.3, id="the program's own thread"),
        pytest.param(0.3, ALONE | {"process": 0.3, "readers": 0.2}, 0.1, id="the readers"),
        pytest.param(
            0.3,
            ALONE | {"process": 0.3, "readers": 0.2, "runs": 2},
            0.298,
            id="a wait in one piece",
        ),
        pytest.param(
            0.3,
            ALONE | {"process": 0.3, "readers": 0.29},
            0.05,
            id="at least the window's own work",
        ),
        pytest.param(
            0.3, ALONE | {"process": 0.6, "unserved": 0.1}, 0.3, id="our own process had both"
        ),
        pytest.param(
            0.3, ALONE | {"process": 0.3, "unserved": 0.1}, 0.25, id="other programs had one of two"
        ),
    ],
)
def test_the_parts_of_a_stop(stop: float, notes: dict[str, Any], counts: float) -> None:
    assert what_counts(stop, processors=2, **notes) == pytest.approx(counts)
