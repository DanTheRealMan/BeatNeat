"""0.8.33 part RB: the window keeps answering while a production-size Activity fills in.

Production's Activity blocked the GUI thread 49 s: every row of the page built its widgets (50
track lines each) at once, and again on each visit. The desktop application now builds a row's
tracks when it is first expanded and the rows a few at a time. A heartbeat timer on the GUI thread
measures the longest gap between its ticks while a page of rows (production's 200, 50 tracks
each) is rendered and its Undo state changes; it must stay under the CI budget.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel
from tests.ui.progress_wait import wait_for_progress

from beatneat.application.activity_feed import (
    DEFAULT_ACTIVITY_LIMIT,
    ActivityEntry,
    ActivityTrack,
)
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace, UndoState

# The longest the GUI thread may go without running its event loop (CI machines are slower and
# shared; the desktop target is about 100 ms).
_BUDGET_MS = 150


def _callbacks() -> ActivityCallbacks:
    return ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )


def _entries(count: int, tracks: int) -> list[ActivityEntry]:
    now = datetime.now(UTC)
    return [
        ActivityEntry(
            key=f"write:{index}",
            kind="write",
            filters=("file_changes",),
            title=f"Wrote {tracks} tracks to Album {index}",
            detail="From Review · tags written, files moved to album folders · backups verified",
            at=now - timedelta(minutes=7 * index),
            first_at=now - timedelta(minutes=7 * index),
            count=tracks,
            writes_files=True,
            journal="file",
            operation_ids=(f"{index:032x}",),
            tracks=tuple(
                ActivityTrack(
                    title=f"Track {number}",
                    detail="tags written",
                    path=f"M:/Library/Artist {index}/Album {index}/{number:02d} Track.mp3",
                )
                for number in range(tracks)
            ),
        )
        for index in range(count)
    ]


def test_a_page_of_rows_of_fifty_tracks_renders_without_blocking_the_window(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    workspace.incremental = True
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    entries = _entries(DEFAULT_ACTIVITY_LIMIT, 50)
    gaps: list[float] = []
    last = [time.perf_counter()]

    def beat() -> None:
        now = time.perf_counter()
        gaps.append(now - last[0])
        last[0] = now

    heartbeat = QTimer()
    heartbeat.setInterval(5)
    heartbeat.timeout.connect(beat)
    heartbeat.start()
    qtbot.wait(50)
    gaps.clear()
    started = time.perf_counter()
    last[0] = started
    workspace.set_feed(entries, datetime.now(UTC), undo=UndoState(lambda _entry: True))
    beat()  # set_feed's own turn counts as a gap
    wait_for_progress(qtbot, lambda: not workspace.rendering(), lambda: workspace._plan_index)
    # A change of what Undo may do updates the rows in place: one more turn, no rebuild.
    workspace.set_undo_state(UndoState(lambda _entry: True, enabled=False, blocked_reason="Busy"))
    beat()
    qtbot.wait(50)
    heartbeat.stop()

    assert len(workspace.rows()) == DEFAULT_ACTIVITY_LIMIT
    worst = max(gaps) * 1000
    assert worst < _BUDGET_MS, f"the GUI thread went {worst:.0f} ms without its event loop"
    # Folded rows built no track lines.
    assert not any(row.findChildren(QLabel, "activityTrack") for row in workspace.rows())


def test_the_desktop_hands_the_interpreter_lock_over_within_a_millisecond() -> None:
    """On Windows a thread waiting for the interpreter lock waits a whole timer tick (about
    15.6 ms) before it asks for it: the desktop sets a 1 ms switch interval and asks for a 1 ms
    timer resolution for its process, and gives the resolution back when it closes."""

    from beatneat.ui.app import (
        FINE_TIMER_MS,
        GUI_SWITCH_INTERVAL_SECONDS,
        request_fine_timer,
    )

    calls: list[tuple[str, int]] = []

    class Winmm:
        def timeBeginPeriod(self, period: int) -> int:
            calls.append(("begin", period))
            return 0

        def timeEndPeriod(self, period: int) -> int:
            calls.append(("end", period))
            return 0

    assert GUI_SWITCH_INTERVAL_SECONDS == 0.001 and FINE_TIMER_MS == 1
    restore = request_fine_timer(platform="win32", winmm=Winmm())
    assert calls == [("begin", 1)]
    restore()
    assert calls == [("begin", 1), ("end", 1)]
    calls.clear()
    request_fine_timer(platform="linux", winmm=Winmm())()
    assert calls == []
