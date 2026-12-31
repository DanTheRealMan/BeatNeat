from typing import Any

from beatneat.application.job_progress import ProgressSnapshot, ScopeProgress, job_line
from beatneat.ui import messages_tools_shared as words
from beatneat.ui.messages_pages import CLOSE_WAIT


def test_long_times_and_new_segment_clock() -> None:
    assert words.WORK_ELAPSED(n=3642) == "1 h 1 min elapsed"
    assert "11 min" in words.WORK_QUIET(n=667)
    assert "1 min" in words.WORK_WAIT(n=60, reason="Waiting")
    assert "1 h elapsed" in CLOSE_WAIT(n=3600)
    assert ProgressSnapshot(3642, 0, "", 0, "").detail() == "1 h 1 min elapsed"
    assert "11 min" in ProgressSnapshot(700, 667, "", 0, "").detail()
    assert "1 min" in ProgressSnapshot(90, 0, "Drive", 60, "").detail()
    clock = ScopeProgress(clock=lambda: 666.0)
    clock.start(20, done=10, carried_seconds=666)
    clock.clock = lambda: 667.0
    assert clock.snapshot().elapsed == 1
    assert clock.elapsed_seconds() == 667  # ETA still uses earlier work


def test_live_progress_cannot_signal_completion() -> None:
    clock = ScopeProgress()
    clock.start(10)
    clock.advance(10)
    assert "100%" not in job_line(clock, state="running")
    assert "100%" in job_line(clock, state="finished")


def test_automatic_checkup_has_its_own_clock(qtbot: Any) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.checkup_job import CheckupJob

    owner = QWidget()
    qtbot.addWidget(owner)
    check = CheckupJob(owner, lambda: None)
    now = 0.0
    check.job.progress.clock = lambda: now
    check._finish("checkup", (None, {"run_id": "first", "status": "completed"}))
    now = 666.0
    check._finish("checkup", (None, {"run_id": "next", "status": "running"}))
    now += 1
    assert check.job.progress.snapshot().elapsed == 1
    check._finish("checkup", (None, {"run_id": "next", "status": "completed"}))


def test_server_finishing_never_claims_100() -> None:
    from tests.unit.automation.test_live_run_progress import run_for

    state = run_for("library.checkup.run")
    state.position_progress(21, 21, "Saving")
    live = state.progress_document()
    assert live["percent"] < 100 and "100%" not in live["line"]
    state.status = "completed"
    assert state.progress_document()["percent"] == 100


def test_live_tool_bar_and_strip_wait_for_the_result(qtbot: Any) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLabel, QProgressBar, QPushButton

    from beatneat.ui.job_controls import OperationRunJob
    from beatneat.ui.tool_run import ToolRunPage

    job = OperationRunJob(
        "example",
        "Example",
        pause=QPushButton(),
        continue_=QPushButton(),
        cancel=QPushButton(),
        send_cancel=lambda: None,
    )
    now = 666.0
    job.progress.clock = lambda: now
    job.update({"status": "running", "progress": {"done": 1, "total": 1}})
    now += 1
    assert job.progress.snapshot().elapsed == 1
    page = SimpleNamespace(job=job, progress_bar=QProgressBar(), progress_label=QLabel())
    ToolRunPage._set_progress(page)
    assert "100%" not in job.line()
    assert page.progress_bar.text() == "99%"
    job.update({"status": "completed", "progress": {"done": 1, "total": 1}})
    ToolRunPage._set_progress(page)
    assert "100%" in job.line() and page.progress_bar.text() == "100%"


def test_checkup_uses_the_same_minutes_as_time_left() -> None:
    from beatneat.ui.tools_checkup import _took

    assert _took(3642) == "1 h 1 min"
    assert _took(3600) == "1 h"
    assert _took(119) == "2 min"
