"""Cancel on the server Apply progress line describes both safe stopping outcomes."""

from __future__ import annotations

from typing import cast
from unittest.mock import Mock

import pytest
from pytestqt.qtbot import QtBot

from beatneat.ui import job_choices
from beatneat.ui.job_choices import answer_with
from beatneat.ui.review_progress import ReviewProgressLine
from beatneat.ui.server_review_apply import ServerReviewApply


@pytest.mark.parametrize(
    "phase,value,message",
    [
        ("approve_all", {"cancelled": True}, "cancelled"),
        ("approve_all", {"status": "cancelled"}, "cancelled"),
        ("approve_all", None, "Check Activity"),
        ("approve_all", {}, "Check Activity"),
        ("approve_all", {"status": "completed", "approved": True, "changed": 0}, "Check Activity"),
        ("approve_all", {"status": "completed", "approved": 1, "changed": 1}, "Check Activity"),
        ("approve_all", {"status": "mystery", "approved": 1, "changed": 0}, "Check Activity"),
        ("approve_all_preview", (Mock(), {"proposal_count": 1}), "Check Activity"),
        ("approve_all_preview", (Mock(), None), "Check Activity"),
    ],
)
def test_approve_all_releases_review_on_cancel_or_unexpected_answer(
    phase: str, value: object, message: str
) -> None:
    server = Mock()
    server._shows_progress = True
    server._approval_recorded = False
    server._queue_preview = None
    server._settled.side_effect = lambda text: ServerReviewApply._settled(server, text)
    ServerReviewApply._finished(server, phase, value)
    server.job.release.assert_called_once()
    server._window.review_page.review_progress.finish.assert_called_once()
    server._window.tools_wiring.after_tool_write.assert_not_called()
    assert message in server._status.call_args.args[0]


def test_cancel_after_a_group_shows_the_count_and_refreshes_approvals() -> None:
    server = Mock()
    result = {
        "status": "stopped",
        "cancelled": True,
        "approved": 500,
        "changed": 0,
        "message": "Stopped after 500 approvals.",
    }
    ServerReviewApply._finished(server, "approve_all", result)
    server._window.tools_wiring.after_tool_write.assert_called_once_with("review_approval")
    assert "500" in server._settled.call_args.args[0]


def test_cancel_approve_all_explains_that_saved_groups_stay(qtbot: QtBot) -> None:
    line = ReviewProgressLine()
    qtbot.addWidget(line)
    line.start("Approve all", "Recording approvals.")
    server = Mock()
    server._window.review_page.review_progress = line
    server._closing.is_set.return_value = False
    server._task.phase = "approve_all"
    server._task.busy = True
    server._shows_progress = True
    ServerReviewApply._set_cancellable(server, True)
    assert "group" in line.cancel_button.toolTip()
    with answer_with(cancel=True) as questions:
        line.cancel()
    assert "500" in questions[0].detail and "stay" in questions[0].detail
    assert "playlist" not in questions[0].detail
    assert "Cancelling Approve all" in line.text()
    assert line.cancel_button.isHidden()


def test_cancel_explains_shared_playlist_and_stays_acknowledged(qtbot: QtBot) -> None:
    line = ReviewProgressLine()
    qtbot.addWidget(line)
    line.start("Applying Review changes", "Writing tags")
    line.set_progress(1, 3)
    server = Mock()
    server._window.review_page.review_progress = line
    server._closing.is_set.return_value = False
    server._task.phase = "apply"
    server._task.busy = True
    server._shows_progress = True
    ServerReviewApply._set_cancellable(cast(ServerReviewApply, server), True)
    stops: list[bool] = []
    line.stop_requested.connect(lambda: stops.append(True))
    with answer_with(cancel=False) as questions:
        line.cancel_button.click()
        assert len(questions) == 1
        question = questions[0]
        assert "playlist" in question.detail and "put back" in question.detail
        assert "Undo" in question.detail and "Activity" in question.detail
    assert not stops and not line.cancel_button.isHidden()
    assert "before anything is written" not in line.cancel_button.toolTip()
    with answer_with(cancel=True) as questions:
        line.cancel_button.click()
        assert stops == [True]
        assert "Cancelling" in line.text() and line.cancel_button.isHidden()
        # An in-flight server poll can still report that the run accepts a stop.
        line.set_step("Writing another file")
        line.set_progress(2, 3)
        ServerReviewApply._set_cancellable(cast(ServerReviewApply, server), True)
        line.cancel()
        assert len(questions) == 1 and stops == [True]
        assert "Cancelling" in line.text() and "2 of 3" in line.text()
        assert line.cancel_button.isHidden()
    line.finish()
    line.start("Checking an Apply", "Reading tags", cancellable=True)
    assert line.cancel_button.isEnabled() and not line.cancel_button.isHidden()
    assert "before anything is written" in line.cancel_button.toolTip()
    with answer_with(cancel=True) as questions:
        line.cancel_button.click()
        assert "playlist" not in questions[0].detail
        assert stops == [True, True]


def test_an_old_cancel_answer_cannot_stop_a_new_job(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    line = ReviewProgressLine()
    qtbot.addWidget(line)
    line.start("Applying Review changes", "Writing tags")
    line.set_cancellable(True, server_apply=True)
    stops: list[bool] = []
    line.stop_requested.connect(lambda: stops.append(True))

    def answer_late(*_args: object) -> bool:
        line.finish()
        line.start("Checking an Apply", "Reading tags", cancellable=True)
        return True

    monkeypatch.setattr(job_choices, "ask_cancel", answer_late)
    line.cancel_button.click()
    assert not stops
    assert not line.cancel_button.isHidden() and "Reading tags" in line.text()
