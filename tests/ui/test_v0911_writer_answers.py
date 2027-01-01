from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject

from beatneat.automation import desktop_server
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.writer_takeover import confirmation_text


@pytest.mark.parametrize("checkup", [True, False])
def test_a_writer_switch_is_identified_before_the_worker_turns_it_into_text(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, checkup: bool
) -> None:
    owner = QObject()
    job = (
        CheckupJob(owner, Mock())
        if checkup
        else OperationRunJob(owner, Mock(), "test", key="test", label="Test")
    )
    monkeypatch.setattr(desktop_server, "live_holder_record", lambda _: None)
    server = Mock()

    def switched(_progress: Any) -> None:
        desktop_server.DesktopServer._request(server, "GET", "/")

    job._runner.start("test", switched)
    qtbot.waitUntil(lambda: not job._runner.busy)
    assert job.error == "Another window or the background server took over writing. Check again."
    job.shutdown()


def test_the_question_explains_who_can_save_changes() -> None:
    holder = Mock()
    holder.describe.return_value = "Background server"
    answer = confirmation_text(holder)
    assert "lease" not in answer
    assert "Background server" in answer and "read-only" in answer
