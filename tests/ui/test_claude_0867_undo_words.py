"""Claude's second file-safety review of the server-owned Review (0.8.67): what Activity says when
a stopped Bulk Apply's Undo is cancelled before the server started it."""

from __future__ import annotations

from typing import cast
from unittest.mock import Mock

from beatneat.ui.activity_wiring import ActivityController


def test_a_batch_undo_cancelled_before_it_started_never_says_the_files_came_back() -> None:
    """The run waited behind another job and was cancelled there: ``run_operation`` answers only
    that it was cancelled. No file was put back."""

    activity = Mock()
    activity._closed = False
    activity.batch_undo.job.cancel_requested = True
    ActivityController._batch_undo_done(
        cast(ActivityController, activity),
        {
            "cancelled": True,
            "desktop_cancelled": True,
            "desktop_paused_run_id": None,
            "desktop_paused_segment": None,
        },
    )
    (title, message), _view = activity._window.shell.announce.call_args
    assert "cancelled" in title
    assert "came back" not in message, f"{title} / {message}"
