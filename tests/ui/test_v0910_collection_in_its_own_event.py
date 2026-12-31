"""0.9.10: the desktop's garbage collections run in the collector's own timer event, nowhere else.

Python starts an automatic collection wherever its code runs: in an event filter while Qt delivers
an event, or on a worker thread. A window or table that nobody held any more was then deleted in the
middle of its own event, and the program ended."""

from __future__ import annotations

import gc
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QTableWidget, QVBoxLayout

from beatneat.ui import gui_thread_priority as priority
from beatneat.ui import session_end

# Python's counter is filled up to ``moment`` objects before its ordinary limit, then Qt delivers
# the events of tables that nobody holds: ordinary Python collects them inside one of those events.
_PROGRAM = """
import gc, sys
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QDialog, QTableWidget, QVBoxLayout
from beatneat.ui import gui_thread_priority as priority


class Filter(QObject):
    def eventFilter(self, watched, event):
        return False


app = QApplication([])
everywhere, shared = Filter(), Filter()
app.installEventFilter(everywhere)
if sys.argv[1] == "collector":
    priority._TUNED[0] = True
    stop = priority.track_gui_activity(app)


def lose_windows():
    for _ in range(3):
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(("Title", "Artist", "Album"))
        table.horizontalHeader().viewport().installEventFilter(shared)
        table.itself = table  # only a collection finds that nobody holds it
        dialog = QDialog()
        QVBoxLayout(dialog).addWidget(QTableWidget(0, 3))
        dialog.itself = dialog


full = []
for moment in range(1, 300):
    full.clear()
    gc.collect()
    gc.disable()
    lose_windows()
    while gc.get_count()[0] < 700 - moment:
        full.append([])
    gc.enable()
    app.processEvents()
print("alive")
"""


def test_no_window_is_deleted_inside_an_event_at_any_moment() -> None:
    done = subprocess.run(
        [sys.executable, "-c", _PROGRAM, "collector"], capture_output=True, text=True, timeout=180
    )
    assert (done.returncode, done.stdout.strip()) == (0, "alive"), done.stderr[-2000:]


@pytest.fixture
def collector(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[priority._IdleCollection]:
    before = gc.get_threshold()
    monkeypatch.setattr(priority, "_TUNED", [True])
    stop = priority.track_gui_activity(qapp)
    try:
        yield priority._COLLECTOR[-1]
    finally:
        stop()
    assert priority._COLLECTOR == []
    assert gc.get_threshold() == before


def _lost_table() -> weakref.ref[QTableWidget]:
    table = QTableWidget(0, 3)
    table.itself = table  # type: ignore[attr-defined]
    return weakref.ref(table)


def _run_events(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def test_the_timer_frees_what_nobody_holds_without_waiting_for_quiet(
    collector: priority._IdleCollection, qapp: QApplication
) -> None:
    gc.collect()
    lost = _lost_table()
    kept = [[] for _ in range(priority._YOUNG_OBJECTS + 1)]  # type: ignore[var-annotated]
    assert lost() is not None
    collector.eventFilter(qapp, QEvent(QEvent.Type.Wheel))  # the desktop is in use
    collector.look()
    assert lost() is None
    assert len(kept) > priority._YOUNG_OBJECTS


def test_a_loop_inside_an_event_deletes_no_window(
    collector: priority._IdleCollection, qapp: QApplication
) -> None:
    """The filter runs a loop of its own inside the event of a table in a dialog nobody holds."""

    alive: list[bool] = []

    class Waiting(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.User:
                outer = QEventLoop()
                inner = QEventLoop()
                QTimer.singleShot(0, inner.exec)
                QTimer.singleShot(3 * priority._LOOK_EVERY, inner.quit)
                QTimer.singleShot(4 * priority._LOOK_EVERY, outer.quit)
                collector.collect_young_soon()
                outer.exec()
                alive.append(lost() is not None)
            return False

    waiting = Waiting()
    dialog = QDialog()
    table = QTableWidget(0, 3)
    QVBoxLayout(dialog).addWidget(table)
    dialog.itself = dialog  # type: ignore[attr-defined]
    lost = weakref.ref(dialog)
    table.installEventFilter(waiting)
    QApplication.postEvent(table, QEvent(QEvent.Type.User))
    del dialog, table
    QApplication.sendPostedEvents()
    assert alive == [True]


def test_waiting_for_the_sign_out_of_windows_deletes_no_window(
    collector: priority._IdleCollection, qapp: QApplication
) -> None:
    """That wait lets events run without a loop of its own, so Qt counts no inner loop."""

    alive: list[bool] = []

    class Ending(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.User:
                collector.collect_young_soon()
                until = time.monotonic() + 5
                while collector._young_wanted and time.monotonic() < until:
                    session_end._tick(0.01)
                alive.append(lost() is not None and not collector._young_wanted)
            return False

    ending = Ending()
    dialog = QDialog()
    table = QTableWidget(0, 3)
    QVBoxLayout(dialog).addWidget(table)
    dialog.itself = dialog  # type: ignore[attr-defined]
    lost = weakref.ref(dialog)
    table.installEventFilter(ending)
    QApplication.postEvent(table, QEvent(QEvent.Type.User))
    del dialog, table
    QApplication.sendPostedEvents()
    assert alive == [True]


def test_a_workers_large_build_is_collected_on_the_gui_thread(
    collector: priority._IdleCollection,
) -> None:
    threads: list[int] = []

    def note(phase: str, _info: dict[str, int]) -> None:
        if phase == "start":
            threads.append(threading.get_ident())

    def build() -> None:
        with priority.long_lived_build():
            rows = [[number] for number in range(50_000)]
        assert len(rows) == 50_000

    gc.callbacks.append(note)
    try:
        worker = threading.Thread(target=build)
        worker.start()
        worker.join()
        assert threads == []
        _run_events(3 * priority._LOOK_EVERY)
    finally:
        gc.callbacks.remove(note)
    assert threads
    assert set(threads) == {threading.get_ident()}


def test_everything_is_collected_after_a_while_without_a_quiet_moment(
    collector: priority._IdleCollection, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [time.monotonic() + 100.0]
    monkeypatch.setattr(priority, "monotonic", lambda: clock[0])
    collector._last_collection = clock[0]
    monkeypatch.setattr(gc, "get_count", lambda: (0, 0, priority._OVERDUE_COLLECTIONS + 1))
    calls: list[int] = []
    monkeypatch.setattr(gc, "collect", lambda generation=2: calls.append(generation))
    for _ in range(int(priority._OVERDUE_SECONDS) - 1):
        clock[0] += 1.0
        collector.eventFilter(qapp, QEvent(QEvent.Type.Wheel))
        collector.look()
    assert calls == []
    clock[0] += 1.0
    collector.eventFilter(qapp, QEvent(QEvent.Type.Wheel))
    collector.look()
    assert calls == [2]


def test_the_whole_run_of_the_desktop_has_one_collector(qapp: QApplication) -> None:
    before, tuned = gc.get_threshold(), priority._TUNED[0]
    with priority.collections_in_the_event_loop(qapp):
        assert gc.get_threshold()[0] == priority._WITHOUT_A_TURN
        assert len(priority._COLLECTOR) == 1
        stop = priority.track_gui_activity(qapp)  # the event loop's part of it
        assert len(priority._COLLECTOR) == 1
        stop()
        assert gc.get_threshold()[0] == priority._WITHOUT_A_TURN  # the closing waits for workers
    assert priority._COLLECTOR == []
    assert (gc.get_threshold(), priority._TUNED[0]) == (before, tuned)


def test_the_server_and_the_command_line_keep_pythons_own_collection() -> None:
    program = (
        "import gc, sys; before = gc.get_threshold(); import beatneat.cli as cli;"
        "cli.freeze_start_up_objects();"
        "print(gc.get_threshold() == before, gc.isenabled(),"
        " 'beatneat.ui.gui_thread_priority' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, timeout=120
    )
    assert done.stdout.split() == ["True", "True", "False"], done.stderr[-2000:]
