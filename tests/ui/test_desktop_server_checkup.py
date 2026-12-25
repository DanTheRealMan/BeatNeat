"""Desktop job routing keeps the local service read-only."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject

from beatneat.automation.desktop_server import DesktopServer
from beatneat.ui.checkup_job import CheckupJob


def test_check_again_uses_the_server_run_on_a_read_only_desktop(qtbot: Any, tmp_path: Path) -> None:
    calls: list[tuple[str, Any]] = []

    class Local:
        def derived_writes_allowed(self) -> bool:
            return False

        def submit_operation_run(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("A read-only desktop must never submit locally.")

    class Remote(DesktopServer):
        def __init__(self) -> None:
            pass

        def submit(self, operation, arguments):
            calls.append((operation, arguments))
            return {"run_id": "test-run", "status": "running", "progress": {"done": 1, "total": 4}}

        def get(self, run_id, **_kwargs):
            calls.append(("get", run_id))
            return {
                "run_id": run_id,
                "status": "completed",
                "progress": {"done": 4, "total": 4},
            }

    owner = QObject()
    server = Remote()
    job = CheckupJob(owner, Local, server_factory=lambda: server)  # type: ignore[arg-type]
    with qtbot.waitSignal(job.results_changed, timeout=8000):
        job.start(["genres"])
    assert job.run["status"] == "completed"
    assert calls == [("library.checkup.run", {"checks": ["genres"]}), ("get", "test-run")]
    assert job.job.progress.done == 4
    assert "background server" in job.job.label
    job.shutdown()


def test_desktop_deep_due_stops_if_the_writer_flips(qtbot: Any) -> None:
    connections: list[bool] = []

    class Local:
        def derived_writes_allowed(self) -> bool:
            return False

    def connect() -> None:
        connections.append(True)

    owner = QObject()
    job = CheckupJob(owner, Local, server_factory=connect)  # type: ignore[arg-type]
    job.start(deep_due=datetime(2026, 11, 22, 3, tzinfo=UTC))
    qtbot.waitUntil(lambda: not job.command_pending and bool(job.error), timeout=8000)
    assert not connections
    assert "window can write to the database" in job.error
    job.shutdown()
