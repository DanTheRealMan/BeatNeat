"""0.9.9: one Library check-up at a time. A start, and Tools when it opens, follow the check-up
that runs or is paused already, whoever started it."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QPushButton

import beatneat.automation.checkup_operations as operations
from beatneat.application.deep_check_facts import (
    DeepCheckFacts,
    UnfinishedCheckup,
    read_deep_check_facts,
)
from beatneat.automation.desktop_server import DesktopServer
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace

WEEKLY = {"deep": True, "scheduled_for": "2026-12-20T03:00:00"}


class _World:
    """A service whose deep check reads nothing and goes on until it is stopped."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        path = tmp_path / "checkup.sqlite3"
        self.engine = create_database(path)
        self.factory = create_session_factory(self.engine)
        self.service = AutomationService(
            paths=AppPaths(
                data_dir=tmp_path,
                cache_dir=tmp_path / "cache",
                log_dir=tmp_path / "logs",
                database_path=path,
            ),
            engine=self.engine,
            session_factory=self.factory,
        )
        self.service.operation_runs.background = True
        self.owner = QObject()
        self.jobs: list[CheckupJob] = []
        self.reads: list[object] = []
        self.go = threading.Event()

        def deep(
            _service: object, _settings: object, *, is_cancelled: Callable[[], bool], **_more: Any
        ) -> dict[str, Any]:
            self.reads.append(object())
            until = time.monotonic() + 45
            while not self.go.wait(0.02) and time.monotonic() < until and not is_cancelled():
                pass
            return {"items": [], "cancelled": is_cancelled()}

        monkeypatch.setattr(operations, "run_deep_checkup", deep)

    def job(self, **options: Any) -> CheckupJob:
        made = CheckupJob(self.owner, lambda: self.service, **options)
        self.jobs.append(made)
        return made

    def submit(self, arguments: dict[str, Any]) -> str:
        run = self.service.operation_runs.submit(
            operations.OPERATION, arguments, transport="desktop"
        )
        return str(run["run_id"])

    def runs(self) -> int:
        return int(self.service.list_operation_runs(operation=operations.OPERATION)["total"])

    def facts(self) -> DeepCheckFacts:
        return read_deep_check_facts(self.factory)


@pytest.fixture
def world(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    made = _World(tmp_path, monkeypatch)
    yield made
    made.go.set()
    for job in made.jobs:
        job.shutdown()
        qtbot.waitUntil(lambda job=job: not (job._runner.busy or job._follower.busy))
    made.service.close()


def test_a_deep_check_never_starts_beside_a_running_one(qtbot: Any, world: _World) -> None:
    weekly = world.submit(WEEKLY)
    qtbot.waitUntil(lambda: len(world.reads) == 1, timeout=10_000)
    job = world.job()
    job.start(deep=True)
    qtbot.waitUntil(lambda: bool(job.run) and not job.command_pending, timeout=10_000)
    assert job.run["run_id"] == weekly and job.active and job.deep
    # The quick check-up shows the running one too: the page has room for one.
    other = world.job()
    other.start()
    qtbot.waitUntil(lambda: bool(other.run) and not other.command_pending, timeout=10_000)
    assert other.run["run_id"] == weekly
    assert world.runs() == 1 and len(world.reads) == 1


def test_a_deep_check_paused_before_a_restart_can_be_continued(qtbot: Any, world: _World) -> None:
    first = world.job()
    first.start(deep=True)
    qtbot.waitUntil(lambda: len(world.reads) == 1, timeout=10_000)
    qtbot.waitUntil(lambda: not first.command_pending, timeout=10_000)
    first.pause()
    qtbot.waitUntil(lambda: first.can_continue, timeout=10_000)
    paused = first.run["run_id"]
    first.shutdown()

    # The window opens again: Tools reads the facts, and the page has Continue.
    later = world.job()
    unfinished = world.facts().unfinished
    assert unfinished == UnfinishedCheckup(paused, "paused", True)
    results: list[bool] = []
    later.results_changed.connect(lambda: results.append(True))
    later.follow(unfinished)
    assert not later.active  # looking holds no button back
    qtbot.waitUntil(lambda: later.can_continue, timeout=10_000)
    assert later.deep and later.job.state == "paused" and not results
    # Deep check goes to the paused one as well, and never from zero.
    another = world.job()
    another.start(deep=True)
    qtbot.waitUntil(lambda: another.can_continue and not another.command_pending, timeout=10_000)
    assert another.run["run_id"] == paused and world.runs() == 1
    later.resume()
    qtbot.waitUntil(lambda: len(world.reads) == 2, timeout=10_000)
    assert later.run["run_id"] == paused


def test_the_quick_check_up_runs_beside_a_paused_deep_one(qtbot: Any, world: _World) -> None:
    job = world.job()
    job.start(deep=True)
    qtbot.waitUntil(lambda: len(world.reads) == 1 and not job.command_pending, timeout=10_000)
    job.pause()
    qtbot.waitUntil(lambda: job.can_continue, timeout=10_000)
    paused = job.run["run_id"]
    # Check again asks nothing: it takes nothing away from the paused one.
    job.start_or_continue(None)
    qtbot.waitUntil(lambda: job.run.get("status") == "completed", timeout=20_000)
    assert job.run["run_id"] != paused
    job.follow(world.facts().unfinished)
    qtbot.waitUntil(lambda: job.can_continue, timeout=10_000)
    assert job.run["run_id"] == paused


def test_a_paused_check_up_that_ended_elsewhere_leaves_the_page(qtbot: Any, world: _World) -> None:
    job = world.job()
    job.start(deep=True)
    qtbot.waitUntil(lambda: len(world.reads) == 1 and not job.command_pending, timeout=10_000)
    job.pause()
    qtbot.waitUntil(lambda: job.can_continue, timeout=10_000)
    world.service.cancel_operation_run(job.run["run_id"])
    assert world.facts().unfinished is None
    with qtbot.waitSignal(job.results_changed, timeout=10_000):
        job.follow(None)
    assert job.run["status"] == "cancelled" and not job.can_continue
    job.follow(None)  # it ended: there is nothing more to read
    assert not job._follower.busy


def test_the_servers_deep_check_is_followed_through_the_server(qtbot: Any, world: _World) -> None:
    run_id = world.submit(WEEKLY)
    asked: list[str] = []

    class Server(DesktopServer):
        def __init__(self) -> None:
            pass

        def get(self, run_id: str, **_options: Any) -> dict[str, Any]:
            asked.append(run_id)
            return world.service.get_operation_run(run_id, items_limit=1)

        def submit(self, *_what: Any) -> dict[str, Any]:
            raise AssertionError("A second deep check started.")

    world.service.derived_writes_allowed = lambda: False  # type: ignore[method-assign]
    job = world.job(server_factory=Server)
    job.start(deep=True)
    qtbot.waitUntil(lambda: bool(job.run) and not job.command_pending, timeout=10_000)
    assert job.run["run_id"] == run_id and asked and "background server" in job.job.label
    # A server that does not answer is no trouble of the page's.
    silent = world.job()
    silent.follow(world.facts().unfinished)
    qtbot.waitUntil(lambda: not silent._follower.busy, timeout=10_000)
    assert not silent.run and not silent.error


def test_tools_shows_the_paused_deep_check_when_it_opens(qtbot: Any, world: _World) -> None:
    before = world.job()
    before.start(deep=True)
    qtbot.waitUntil(lambda: len(world.reads) == 1 and not before.command_pending, timeout=10_000)
    before.pause()
    qtbot.waitUntil(lambda: before.can_continue, timeout=10_000)
    job = world.job()
    nothing: Callable[..., None] = lambda *_what: None  # noqa: E731
    tools = ToolsWorkspace(
        world.factory,
        lambda: world.service,
        ToolsCallbacks(nothing, nothing, nothing, nothing),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
        checkup_job=job,
    )
    qtbot.addWidget(tools)
    try:
        tools.refresh_states()
        qtbot.waitUntil(lambda: job.can_continue, timeout=10_000)
        # Home and Activity find the page that has the job's controls.
        assert tools.show_job(job.job)
        assert tools.pages.currentWidget() is tools._checkup
        button = tools.findChild(QPushButton, "toolsCheckupContinue")
        assert button is not None and button.isVisibleTo(tools._checkup)
        assert tools._checkup.progress_words() == "Deep check paused"
    finally:
        tools.shutdown()
