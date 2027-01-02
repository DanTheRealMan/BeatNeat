"""One opening of a page in a window and a process of its own, as the program shows it.

``test_v0911_proof_large_library.py`` starts a process with this file for each opening. Pytest
doesn't collect it by itself: its name does not begin with ``test_``. The window has the style
sheet of the program, the program's own way to share Python's lock, and workers that read for
another page meanwhile. Without these three a first opening of Tools took 0.1 s here and up to
0.65 s on a person's screen."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Iterator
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
from beatneat.ui.gui_thread_priority import collections_in_the_event_loop, track_gui_activity
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_directory import ToolDirectory

pytestmark = pytest.mark.performance
# Home, Review and Activity read with more workers than this while a page opens.
READERS = 2
# What each of them decodes before it waits for the disk again: about 3 ms of work, 6 ms of rest.
ENTRIES, REST = 550, 0.006
# One entry of a journal, as a worker decodes it: 200,000 of them on a large library.
ENTRY = json.dumps(
    {
        "source_path": "Music/An Artist/An Album/01 A Song.mp3",
        "changes": [{"field": field, "old": "", "new": "A Value"} for field in range(20)],
    }
)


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


@pytest.fixture
def readers(window: MainWindow) -> Iterator[None]:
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

    workers = [threading.Thread(target=read) for _ in range(READERS)]
    for worker in workers:
        worker.start()
    yield
    enough.set()
    while any(worker.is_alive() for worker in workers):
        _turns(20)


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


def _tools(window: MainWindow) -> tuple[Beats, float]:
    """Tools opened for the first time, after a short look at four other lists."""

    for row in (Workspace.LIBRARY, Workspace.REVIEW):
        window.navigation.setCurrentRow(row)
        _turns(700)
    window.review_page.show_review_list("inbox")
    _turns(700)
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    _turns(700)
    with Beats() as beats:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        beats.beat()
        page = window.tools_workspace.list_page
        assert isinstance(page, ToolDirectory)
        seen = RowsInView(page)
        _turns(4_000)
        seen.timer.stop()
    assert len(seen.rows) > 10 and not page.waiting_groups, seen.rows
    return beats, seen.stood


def _activity_again(window: MainWindow) -> tuple[Beats, float]:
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
    with Beats() as beats:
        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        beats.beat()
        _turns(4_000)
    assert rows() > before, "nothing was left to build"
    return beats, beats.times[-1]


@pytest.mark.no_cover
def test_one_opening(
    qapp: Any, window: MainWindow, readers: None, slow_reads: list[tuple[float, str]]
) -> None:
    opening = {"tools": _tools, "activity again": _activity_again}
    beats, stood = opening[os.environ["BEATNEAT_PROOF_OPENING"]](window)
    last = next(number for number, at in enumerate(beats.times) if at >= stood)
    figures = {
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
