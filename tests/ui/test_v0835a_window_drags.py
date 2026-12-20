"""Window border and splitter drags (0.8.35, part QA).

On a copy of the production database, each 8 px step of a drag of the window's right border
with Activity shown took 68-100 ms at the median and up to 147 ms: each of its 200 rows measured
its wrapped height at every width. The rows now follow the first change of a drag at once, keep
that width while the width keeps changing faster than ``REFLOW_PAUSE_MS`` apart, and are wrapped
again at the final width once the drag pauses.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication


def test_activity_wraps_its_rows_again_once_a_drag_of_its_width_pauses(qtbot: Any) -> None:
    """Each Activity row measured its wrapped height at every width of a drag: 100-150 ms a step
    with 200 rows on the production copy. The rows keep their width while it changes faster
    than ``REFLOW_PAUSE_MS`` apart and are wrapped again once it pauses."""

    from datetime import UTC, datetime, timedelta

    from PySide6.QtWidgets import QLabel

    from beatneat.application.activity_feed import ActivityEntry
    from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace, UndoState

    callbacks = ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    workspace = ActivityWorkspace(QLabel("journal"), callbacks)
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    qtbot.waitExposed(workspace)
    now = datetime.now(UTC)
    entries = [
        ActivityEntry(
            key=f"write:{index}",
            kind="write",
            filters=("file_changes",),
            title=f"Wrote 3 tracks to Album {index}",
            detail="From Review · tags written, files moved to album folders · backups verified",
            at=now - timedelta(minutes=7 * index),
            first_at=now - timedelta(minutes=7 * index),
            count=3,
            writes_files=True,
            journal="file",
            operation_ids=(f"{index:032x}",),
        )
        for index in range(20)
    ]
    workspace.set_feed(entries, now, undo=UndoState(lambda _entry: True))
    qtbot.waitUntil(lambda: len(workspace.rows()) == 20, timeout=30_000)
    qtbot.waitUntil(lambda: not workspace._reflow_timer.isActive(), timeout=5_000)
    workspace._reflow_timer.setInterval(60_000)  # a drag however slow the machine (set back below)
    panel = workspace.list_panel
    row = workspace.rows()[0]
    # The first change is followed at once.
    workspace.resize(1180, 800)
    QApplication.processEvents()
    first = panel.width()
    assert first == workspace.scroll_area.viewport().width() and row.width() == first
    # Later ones keep the rows' width.
    for step in range(2, 10):
        workspace.resize(1200 - 20 * step, 800)
        QApplication.processEvents()
        assert panel.width() == first and row.width() == first
    assert workspace.scroll_area.viewport().width() < first
    # Once the drag pauses, the rows take the view's width.
    workspace._reflow_timer.setInterval(workspace.REFLOW_PAUSE_MS)
    workspace._reflow_timer.start()
    view = workspace.scroll_area.viewport()
    qtbot.waitUntil(lambda: panel.width() == view.width(), timeout=5_000)
    QApplication.processEvents()
    assert row.width() == panel.width()
    assert panel.minimumWidth() == 0
