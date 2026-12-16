"""Second verification probe for the lists part (codex/v08x-0865-lists at 940b51035).
It states what the fix must guarantee and fails on that head. Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QWidget


def test_the_last_activity_page_says_where_older_activity_is(qtbot: Any, tmp_path: Path) -> None:
    """Activity lists a bounded recent feed (at most 1,000 workflow outcomes); anything older
    is only in All journal entries. The restored hint follows "more pages follow"
    (application/activity_feed.py:512, ui/activity_workspace.py:1481-1482): it shows on every
    page that has a Next, where the older rows are one click away, and it is missing on the
    last page, the one place where the older activity cannot be reached."""

    from tests.ui.test_v08x_activity_workspace import _many_outcomes

    from beatneat.application.activity_feed import read_activity
    from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace

    factory, _operations = _many_outcomes(tmp_path / "inventory.sqlite3", 1_100)

    def noop(*_args: object) -> None:
        pass

    workspace = ActivityWorkspace(
        QWidget(),
        ActivityCallbacks(
            refresh=noop,
            undo=noop,
            revoke=noop,
            resume_scan=noop,
            load_detail=noop,
            open_journal=noop,
            settle_interrupted=noop,
            open_interrupted_in_review=noop,
        ),
    )
    qtbot.addWidget(workspace)
    workspace.set_page_size(25)
    last = read_activity(factory, limit=25, offset=975)
    assert last.total == 1_000  # 100 older outcomes are in the journal only
    workspace.set_feed(
        last.entries,
        last.read_at,
        truncated=last.truncated,
        total_rows=last.total,
        offset=last.offset,
    )
    assert "Page 40 of 40" in workspace.pager.findChild(QWidget, "pageControlsStatus").text()  # type: ignore[union-attr]
    assert "All journal entries" in workspace.status_label.text()
