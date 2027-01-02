"""One opening of a page in a window and a process of its own, as the program shows it.

``test_v0911_proof_large_library.py`` starts a process with this file for each opening. Pytest
doesn't collect it by itself: its name does not begin with ``test_``. The window has the style
sheet of the program, the program's own way to share Python's lock, and workers that read for
another page meanwhile. Without these three a first opening of Tools took 0.1 s here and up to
0.65 s on a person's screen."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QTimer
from tests.performance.test_v0911_proof_large_library import (
    Beats,
    _loaded_ahead,
    _reads_ended,
    _turns,
    in_use,
)
from tests.performance.test_v0911_proof_large_library import base as base
from tests.performance.test_v0911_proof_large_library import slow_reads as slow_reads
from tests.ui.conftest import qapp as qapp
from tests.ui.conftest import (
    restore_the_application_style_sheet as restore_the_application_style_sheet,
)

from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.activity_workspace import ActivityRow
from beatneat.ui.app import GUI_SWITCH_INTERVAL_SECONDS, build_main_window, request_fine_timer
from beatneat.ui.gui_thread_priority import (
    collections_in_the_event_loop,
    freeze_start_up_objects,
    track_gui_activity,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_directory import ToolDirectory

pytestmark = pytest.mark.performance
# Home, Review and Activity read with more workers than this while a page opens.
READERS = 2
# What ThreadClock reads. Windows has no such notes that are fine enough.
NOTES = Path("/proc/self/schedstat").exists()
# What each of them decodes before it waits for the disk again: about 3 ms of work, 6 ms of rest.
ENTRIES, REST = 550, 0.006
# One entry of a journal, as a worker decodes it: 200,000 of them on a large library.
ENTRY = json.dumps(
    {
        "source_path": "Music/An Artist/An Album/01 A Song.mp3",
        "changes": [{"field": field, "old": "", "new": "A Value"} for field in range(20)],
    }
)


class ThreadClock:
    """What Linux notes of one thread: how long it worked, how long it was ready and got no
    processor, and how often it began to run. ``os.pread`` would give Python's lock away at every
    look, so the system's own call is used, which keeps it."""

    def __init__(self, thread: int) -> None:
        self.file = os.open(f"/proc/self/task/{thread}/schedstat", os.O_RDONLY)
        self.text = ctypes.create_string_buffer(96)
        self.pread = ctypes.PyDLL(None).pread

    def now(self) -> tuple[float, float, int]:
        got = self.pread(self.file, self.text, ctypes.c_size_t(95), ctypes.c_long(0))
        worked, unserved, runs = self.text.raw[:got].split()
        return int(worked) / 1e9, int(unserved) / 1e9, int(runs)


def what_counts(
    stop: float,
    *,
    worked: float,
    unserved: float,
    runs: int,
    readers: float,
    process: float,
    processors: int,
) -> float:
    """The part of one stop that counts. All in seconds.

    Two parts don't, because they say how fast the computer is, and not how long the program
    keeps its window waiting:

    * The window waited for a reader of this test. On a slow computer the readers need longer for
      the same entries, so they have the lock for a larger part of the time. ``readers`` is how
      long they worked. The window waits for the lock in pieces of one switch interval, so it
      waited at most ``runs`` pieces. A read, a sleep or a wait without the lock is one long piece
      and counts, although the readers work meanwhile.
    * Other programs had the processor (``unserved``). Of that time the part counts which our own
      process used.

    Waiting for a thread of the program counts, whether it works or sleeps with the lock: no
    reader works then. The window's own work always counts."""

    for_readers = min(readers, runs * GUI_SWITCH_INTERVAL_SECONDS)
    ours = min(1.0, process / (stop * processors)) if stop else 1.0
    return max(worked, stop - for_readers - unserved * (1.0 - ours))


class BeatsBesideReaders(Beats):
    """``counted``: for each pause the part of it that counts. Without ``NOTES`` all of it does."""

    def __init__(self, readers: Sequence[int]) -> None:
        self.notes: list[tuple[tuple[float, float, int], float, float]] = []
        self.clocks: list[ThreadClock] = []
        if NOTES:
            self.clocks = [ThreadClock(thread) for thread in (threading.get_native_id(), *readers)]
        super().__init__()

    def beat(self) -> None:
        super().beat()
        if self.clocks:
            window, *readers = (clock.now() for clock in self.clocks)
            self.notes.append((window, sum(reader[0] for reader in readers), time.process_time()))

    def __exit__(self, *exc: object) -> None:
        super().__exit__(*exc)
        for clock in self.clocks:
            os.close(clock.file)

    @property
    def counted(self) -> list[float]:
        stops = [later - earlier for earlier, later in pairwise(self.times)]
        if not self.clocks:
            return stops
        processors = len(os.sched_getaffinity(0))
        return [
            what_counts(
                stop,
                worked=later[0][0] - earlier[0][0],
                unserved=later[0][1] - earlier[0][1],
                runs=later[0][2] - earlier[0][2],
                readers=later[1] - earlier[1],
                process=later[2] - earlier[2],
                processors=processors,
            )
            for stop, (earlier, later) in zip(stops, pairwise(self.notes), strict=True)
        ]


@pytest.fixture
def _as_the_program(qapp: Any) -> Iterator[None]:
    before = sys.getswitchinterval()
    coarse_again = request_fine_timer()
    sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)
    with collections_in_the_event_loop(qapp):
        stop_tracking = track_gui_activity(qapp)
        yield
        stop_tracking()
    sys.setswitchinterval(before)
    coarse_again()


@pytest.fixture
def window(base: Path, qapp: Any, qtbot: Any, _as_the_program: None) -> Iterator[MainWindow]:
    engine = create_database(AppPaths.from_base(base).database_path)
    settings = UserSettings()
    made = build_main_window(
        qapp,
        settings,
        lambda: MainWindow(
            create_session_factory(engine), user_settings=settings, defer_startup_work=True
        ),
    )
    made.resize(1280, 860)
    made.show()
    qtbot.waitExposed(made)
    # As the program does when its window stands: no later clean-up walks what the start made.
    freeze_start_up_objects()
    _turns(1_000)
    _loaded_ahead(made)
    try:
        yield made
    finally:
        made.close()
        # A page can still read on a thread of its own. Python's end with such a thread is a crash.
        qtbot.waitUntil(lambda: _reads_ended(made), timeout=60_000)
        made.deleteLater()
        _turns(200)
        engine.dispose()


@contextmanager
def at_work(number: int = READERS) -> Iterator[list[int]]:
    """Workers that decode one entry after another, as the reads of the Review list and of
    Activity did in 0.9.13. They don't wait for the window: whenever it calls Python from Qt, or
    Qt from Python, it waits for its turn. So the number of such calls in an opening counts here,
    as it does on a person's computer."""

    enough = threading.Event()

    def read() -> None:
        while not enough.is_set():
            for _entry in range(ENTRIES):
                json.loads(ENTRY)
            time.sleep(REST)

    workers = [threading.Thread(target=read) for _ in range(number)]
    for worker in workers:
        worker.start()
    try:
        yield [worker.native_id or 0 for worker in workers]
    finally:
        enough.set()
        while any(worker.is_alive() for worker in workers):
            _turns(20)


@pytest.fixture
def readers(window: MainWindow) -> Iterator[list[int]]:
    with at_work() as threads:
        yield threads


class RowsInView:
    """When the last of the rows that a person sees in Tools came."""

    def __init__(self, page: ToolDirectory) -> None:
        self.page = page
        self.rows: set[str] = set()
        self.stood = 0.0
        self.timer = QTimer(page, interval=15)
        self.timer.timeout.connect(self.look)
        self.look()
        self.timer.start()

    def look(self) -> None:
        view = self.page.scroll_area.viewport()
        rows = {
            key
            for key, row in self.page._rows.items()
            if row.isVisible() and -row.height() < row.mapTo(view, QPoint()).y() < view.height()
        }
        if rows != self.rows:
            self.rows, self.stood = rows, time.perf_counter()


def _tools(window: MainWindow, readers: Sequence[int]) -> tuple[BeatsBesideReaders, float]:
    """Tools opened for the first time, after a short look at four other lists."""

    for row in (Workspace.LIBRARY, Workspace.REVIEW):
        window.navigation.setCurrentRow(row)
        _turns(700)
    window.review_page.show_review_list("inbox")
    _turns(700)
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    _turns(700)
    with in_use(window), BeatsBesideReaders(readers) as beats:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        beats.beat()
        page = window.tools_workspace.list_page
        assert isinstance(page, ToolDirectory)
        seen = RowsInView(page)
        _turns(4_000)
        # A busy computer needs longer for the last rows. Its stops count until then.
        until = time.monotonic() + 12
        while page.waiting_groups and time.monotonic() < until:
            _turns(50)
        seen.timer.stop()
    assert len(seen.rows) > 10 and not page.waiting_groups, seen.rows
    return beats, seen.stood


def _activity_again(window: MainWindow, readers: Sequence[int]) -> tuple[BeatsBesideReaders, float]:
    """Activity opened again, after a look that ended while its rows were still coming."""

    def rows() -> int:
        return len(window.activity_workspace.findChildren(ActivityRow))

    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    until = time.monotonic() + 120
    while rows() < 3:
        assert time.monotonic() < until, rows()
        _turns(20)
    _turns(200)
    for row in (Workspace.LIBRARY, Workspace.REVIEW):
        window.navigation.setCurrentRow(row)
        _turns(700)
    before = rows()
    with in_use(window), BeatsBesideReaders(readers) as beats:
        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        beats.beat()
        _turns(4_000)
    assert rows() > before, "nothing was left to build"
    return beats, beats.times[-1]


@pytest.mark.no_cover
def test_one_opening(
    qapp: Any, window: MainWindow, readers: list[int], slow_reads: list[tuple[float, str]]
) -> None:
    opening = {"tools": _tools, "activity again": _activity_again}
    beats, stood = opening[os.environ["BEATNEAT_PROOF_OPENING"]](window, readers)
    last = next(number for number, at in enumerate(beats.times) if at >= stood)
    figures = {
        "counted": max(beats.counted[:last]),
        "longest": max(later - earlier for earlier, later in pairwise(beats.times[: last + 1])),
        "hardest": max(later - earlier for earlier, later in pairwise(beats.worked[: last + 1])),
        "stood": stood - beats.times[0],
        # Then Tools builds parts of other pages ahead. These stops are only shown.
        "longest_afterwards": max(
            (later - earlier for earlier, later in pairwise(beats.times[last:])), default=0.0
        ),
        "slow": sorted(slow_reads, reverse=True)[:3],
        "rules": qapp.styleSheet().count("{"),
    }
    Path(os.environ["BEATNEAT_PROOF_FIGURES"]).write_text(json.dumps(figures), encoding="utf-8")
