"""0.8.61: the Library check-up has Pause, Continue and Cancel (no Stop), and Check again on a
paused check-up asks Continue or Start over."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject

from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.job_choices import answer_with

RUN_ID = "c" * 32


class _Service:
    def __init__(self) -> None:
        self.operation_runs = SimpleNamespace(background=False, stop=lambda: None)
        self.calls: list[str] = []
        self.status = "running"

    def derived_writes_allowed(self) -> bool:
        return True

    def _run(self) -> dict[str, Any]:
        return {
            "run_id": RUN_ID,
            "status": self.status,
            "arguments": {},
            "progress": {"done": 3, "total": 9},
            "controls": {
                "pause": self.status == "running",
                "cancel": self.status in {"running", "paused"},
                "resume": self.status == "paused",
            },
        }

    def submit_operation_run(self, operation: str, arguments: Any, *, transport: str) -> Any:
        self.calls.append("submit")
        self.status = "running"
        return self._run()

    def get_operation_run(self, run_id: str, *, items_limit: int) -> Any:
        return self._run()

    def pause_operation_run(self, run_id: str) -> Any:
        self.calls.append("pause")
        self.status = "paused"
        return self._run()

    def cancel_operation_run(self, run_id: str) -> Any:
        self.calls.append("cancel")
        self.status = "cancelled"
        return self._run()

    def resume_operation_run(self, run_id: str) -> Any:
        self.calls.append("resume")
        self.status = "running"
        return self._run()


@pytest.mark.parametrize("choice", ["continue", "start_over"])
def test_check_again_on_a_paused_checkup_asks_continue_or_start_over(
    qtbot: Any, choice: str
) -> None:
    service = _Service()
    owner = QObject()
    job = CheckupJob(owner, lambda: service)  # type: ignore[arg-type, return-value]
    job.start()
    qtbot.waitUntil(lambda: job.run.get("status") == "running")
    # The old Stop is Pause: the check-up keeps its checkpoint for Continue.
    job.stop()
    qtbot.waitUntil(lambda: job.can_continue and not job.command_pending)
    assert service.calls == ["submit", "pause"]
    assert job.job.state == "paused" and job.job.can_cancel()
    with answer_with(start=choice) as asked:  # type: ignore[arg-type]
        job.start_or_continue(None)
    assert asked[0].continue_label == "Continue from 3 of 9 checks"
    if choice == "continue":
        qtbot.waitUntil(lambda: service.calls[-1] == "resume")
    else:
        qtbot.waitUntil(lambda: service.calls[-2:] == ["cancel", "submit"])
        qtbot.waitUntil(lambda: job.run.get("status") == "running")
    job.shutdown()
    # 0.8.65: the runner's thread is a child of ``owner``, which goes when this test returns,
    # and Qt ends the process when a running thread is destroyed ("Fatal Python error:
    # Aborted" in Linux CI's qt-1 lane). Wait for the thread to end first.
    qtbot.waitUntil(lambda: not job._runner.busy)


def test_check_again_explains_a_running_checkup(qtbot: Any) -> None:
    service = _Service()
    owner = QObject()
    job = CheckupJob(owner, lambda: service)  # type: ignore[arg-type, return-value]
    job.run = service._run()
    with qtbot.waitSignal(job.start_refused) as blocked:
        job.start_or_continue(None)
    assert blocked.args == ["Available when the Library check-up finishes."]
    assert service.calls == []
