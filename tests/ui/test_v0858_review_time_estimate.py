"""0.8.58: Review's time estimate uses both of Home's approval paces.

"About 20 min" was the one-at-a-time pace only. Where a bulk action applies (two or more
proposals left), the line also gives the time at your bulk pace: whole bulk actions of your usual
size, each taking your usual time.
"""

from __future__ import annotations

from typing import Any

from beatneat.application.review_pace import BulkReviewPace
from beatneat.ui.review_rail import ReviewDecidedProgress, bulk_seconds

BULK = BulkReviewPace(seconds_per_batch=40.0, decisions_per_batch=25, qualifying_batches=12)


def test_bulk_time_counts_whole_bulk_actions() -> None:
    assert bulk_seconds(100, BULK) == 160.0  # 4 actions of 25
    assert bulk_seconds(101, BULK) == 200.0  # a fifth, smaller action
    assert bulk_seconds(2, BULK) == 40.0


def test_the_line_shows_both_paces_where_a_bulk_action_applies(qtbot: Any) -> None:
    progress = ReviewDecidedProgress()
    qtbot.addWidget(progress)

    # 200 left: 20 min one at a time (6 s each), 8 bulk actions of 40 s: about 5 min.
    progress.set_progress(14, 214, 6.0, BULK)
    assert progress.time_label.text() == "about 20 min · 5 min in bulk"
    assert "about 6 s a decision one at a time" in progress.toolTip()
    assert "about 40 s per bulk action of 25" in progress.toolTip()

    # One left: no bulk action applies.
    progress.set_progress(213, 214, 6.0, BULK)
    assert progress.time_label.text() == "about 1 min"

    # Only the bulk pace is known.
    progress.set_progress(14, 214, None, BULK)
    assert progress.time_label.text() == "about 5 min in bulk"

    # Neither (or Home's approval pace is turned off): no time.
    progress.set_progress(14, 214, None, None)
    assert progress.time_label.text() == ""
    assert "once Home knows your approval pace" in progress.toolTip()
