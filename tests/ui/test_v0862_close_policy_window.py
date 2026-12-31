"""0.8.62: closing the window applies one policy to every job it started.

Until 0.8.62 a track menu's server job kept running when the window closed (it was outside the
close loop), an operation run on the server was left running on purpose, and only Check matched
tracks against MusicBrainz paused its own run. Now:

* a run of the window's own automation service always pauses on close (it can't go on without
  the window), whatever "When you close the window during a server job" says;
* a server run the window started or continued (a track menu's job, a tool's or page's run)
  follows that setting: "Pause it" sends exactly one Pause, "Keep it running on the server" (the
  default) sends none and the window still closes;
* nothing is sent while the close is refused (a hand-over still running), only once it is
  allowed.

A fake server answers in memory; no network, no worker writes a file.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.desktop_server import FOLLOWED_RUNS, DesktopServer, FollowedRuns
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.main_window import MainWindow
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.track_server_runs import TrackServerRuns


def test_a_slow_close_stays_responsive_and_explains_the_wait(window, monkeypatch):
    import time

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QLabel

    service = window._create_ui_automation_service()
    manager = service.operation_runs
    monkeypatch.setattr(manager, "pause_live_runs", lambda: ["one"])
    monkeypatch.setattr(manager, "wait_live", lambda *_: time.sleep(0.7) or True)
    seen = []
    timer = QTimer(window)

    def tick():
        label = window.findChild(QLabel, "closeWaitReason")
        if label and label.isVisible():
            seen.append(label.text())

    timer.timeout.connect(tick)
    timer.start(50)
    window.show()
    try:
        window.close()
    finally:
        timer.stop()
    assert len(seen) > 2 and "pause" in seen[-1] and "seconds" in seen[-1]
    assert window.apply_close_policy().local_paused == ["one"]


class _Server(DesktopServer):
    """A DesktopServer whose requests go to one in-memory run (no network)."""

    def __init__(self, followed: FollowedRuns) -> None:
        holder = LeaseHolder(kind="automation API server", process_id=1, holder="here:1:x")
        super().__init__(Path("inventory.sqlite3"), holder, ("127.0.0.1", 9), "x")
        self.followed = followed
        self.status = "running"
        self.requests: list[str] = []
        self._changed = threading.Event()
        self._lock = threading.Lock()

    def _document(self) -> dict[str, Any]:
        return {
            "run_id": "run-1",
            "operation": "library.identify",
            "status": self.status,
            "progress": {"done": 1, "total": 4},
            "controls": {"pause": self.status == "running", "resume": self.status == "paused"},
        }

    def finish(self) -> None:
        self.status = "completed"
        self._changed.set()

    def pauses(self) -> list[str]:
        with self._lock:
            return [request for request in self.requests if request.endswith("/pause")]

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.requests.append(f"{method} {path.split('?')[0]}")
        if path.endswith("/pause"):
            self.status = "paused"
            self._changed.set()
        elif method == "GET" and self.status == "running":
            # A long poll answers when the run changes (bounded, as the server's is).
            self._changed.wait(0.05)
        return self._document()


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    FOLLOWED_RUNS.clear()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    built = MainWindow(session_factory)
    qtbot.addWidget(built)
    try:
        yield built
    finally:
        FOLLOWED_RUNS.clear()


def _choose(window: MainWindow, choice: str | None) -> None:
    if choice is not None:
        window._user_settings = window._user_settings.model_copy(
            update={"server_job_on_window_close": choice}
        )


def _track_run(qtbot: Any, window: MainWindow, server: _Server) -> TrackServerRuns:
    runs = TrackServerRuns(window)
    # The track menu's own route: its controller holds the runs (and stops delivering on close).
    window.track_menu_controller._server_runs = runs
    window.writer_lease_controller.connect_tool_server = (  # type: ignore[method-assign]
        lambda **_kwargs: server
    )
    runs.start("library.identify", (Path("C:/Music/a.mp3"), Path("C:/Music/b.mp3")))
    qtbot.waitUntil(lambda: [run.run_id for run in FOLLOWED_RUNS.runs()] == ["run-1"])
    return runs


@pytest.mark.parametrize(("choice", "pauses"), [("pause", 1), (None, 0), ("keep_running", 0)])
def test_a_track_menu_server_run_follows_the_setting_when_the_window_closes(
    qtbot: Any, window: MainWindow, choice: str | None, pauses: int
) -> None:
    _choose(window, choice)
    server = _Server(FOLLOWED_RUNS)
    runs = _track_run(qtbot, window, server)

    window.close()

    assert window.__dict__.get("_components_shut_down") is True  # the window closed
    assert len(server.pauses()) == pauses
    if pauses:
        assert server.status == "paused"
        # The worker sees the pause and ends; nothing else is sent.
        qtbot.waitUntil(lambda: not runs._runner.busy)
        assert len(server.pauses()) == 1
    else:
        assert server.status == "running"
        server.finish()
        qtbot.waitUntil(lambda: not runs._runner.busy)
    assert not FOLLOWED_RUNS.runs()


def test_nothing_is_sent_while_the_close_waits_for_a_hand_over(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _choose(window, "pause")
    server = _Server(FOLLOWED_RUNS)
    runs = _track_run(qtbot, window, server)
    writing = [True]
    monkeypatch.setattr(window.writer_lease_controller, "handover_running", lambda: writing[0])

    window.close()
    assert not server.pauses() and window.__dict__.get("_components_shut_down") is not True

    writing[0] = False
    window.close()
    assert len(server.pauses()) == 1
    qtbot.waitUntil(lambda: not runs._runner.busy)


class _ReadOnlyLocal:
    """The window's own service while the automation server holds the writer."""

    def derived_writes_allowed(self) -> bool:
        return False


@pytest.mark.parametrize(("choice", "pauses"), [("pause", 1), ("keep_running", 0)])
def test_an_operation_run_on_the_server_is_paused_on_close_only_with_pause_it(
    qtbot: Any, window: MainWindow, choice: str, pauses: int
) -> None:
    _choose(window, choice)
    server = _Server(FOLLOWED_RUNS)
    job = OperationRunJob(
        window,
        lambda: _ReadOnlyLocal(),  # type: ignore[arg-type, return-value]
        "library.accuracy_report.run",
        key="accuracy_report",
        label="Accuracy report",
        server_factory=lambda: server,
    )
    assert job.start({})
    qtbot.waitUntil(lambda: job.run.get("run_id") == "run-1" and job.on_server)
    assert [run.run_id for run in FOLLOWED_RUNS.runs()] == ["run-1"]

    window.close()

    assert len(server.pauses()) == pauses
    job.shutdown()
    server.finish()
    qtbot.waitUntil(lambda: not job._runner.busy)


@pytest.mark.parametrize("choice", ["pause", "keep_running"])
def test_the_windows_own_runs_pause_on_close_whatever_the_setting(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """Every service the window makes (an accuracy report's, a page's, a check-up's ...) has
    its runs paused at their safe point when the window closes, and waited for briefly."""

    _choose(window, choice)
    service = window._create_ui_automation_service()
    other = window._automation_service_for_window()
    asked: list[str] = []
    for name, made in (("page", service), ("dialog", other)):
        runs = made.operation_runs

        def pause_live_runs(name: str = name) -> list[str]:
            asked.append(f"pause {name}")
            return [f"{name}-run"]

        def wait_live(run_id: str, seconds: float) -> bool:
            asked.append(f"wait {run_id}")
            return seconds >= 0

        monkeypatch.setattr(runs, "pause_live_runs", pause_live_runs)
        monkeypatch.setattr(runs, "wait_live", wait_live)

    window.close()

    assert sorted(asked) == [
        "pause dialog",
        "pause page",
        "wait dialog-run",
        "wait page-run",
    ]
    report = window.apply_close_policy()  # applied once; the report is kept
    assert sorted(report.local_paused) == ["dialog-run", "page-run"]
    assert len(asked) == 4
