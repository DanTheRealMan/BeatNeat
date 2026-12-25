"""0.9.9: a click takes the writing role once nobody holds it any more.

A window that opened read-only stayed so after the other window had closed: every tool said that
another program writes, until BeatNeat was started again. Now the click takes the free role in a
worker, startup recovery runs first, and the action goes on. A living writer keeps the role, and a
notice that is only drawn never asks for it. The leases here are real ones in a temporary
database; the other program is a Python process that ends."""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.ui.test_v0775_writer_takeover_window import _settings, _Threads

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.process_alive import process_started_at
from beatneat.ui.action_availability import ReadOnlyReason, ask_at_click
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_access_question import SameClick, WriteAccessAsk

_WAIT_MS = 10_000


class _Questions:
    def __init__(self) -> None:
        self.asked: list[WriteAccessAsk] = []

    def ask(self, _parent: object, ask: WriteAccessAsk, answered: Callable[[None], None]) -> None:
        self.asked.append(ask)
        answered(None)


class _Pair:
    """A window that opened read-only, and the program that writes."""

    def __init__(self, qtbot: Any, folder: Path) -> None:
        self.engine = create_database(folder / "inventory.sqlite3")
        self.program = subprocess.Popen(
            [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
        )
        started = process_started_at(self.program.pid)
        other = WriterLease(self.engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
        other.holder = f"{socket.gethostname()}:{self.program.pid}:feed.p{started}"
        assert other.acquire()
        with self.engine.begin() as connection, other._lease_operation():
            connection.execute(
                text("UPDATE writer_leases SET process_id = :pid"), {"pid": self.program.pid}
            )
        self.window = MainWindow(
            create_session_factory(self.engine), user_settings=_settings(folder)
        )
        qtbot.addWidget(self.window)
        self.lease = WriterLease(self.engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
        self.recovery = _Threads()
        self.recovered = 0
        self.writer = DesktopWriter(self.lease, recover=self._recover, start_thread=self.recovery)
        assert self.writer.start() is False
        self.window.attach_database_writer(self.writer)
        self.questions = _Questions()
        self.controller = self.window.writer_lease_controller
        self.controller.write_access_dialogs = self.questions  # type: ignore[assignment]
        self.tries: list[threading.Thread] = []
        acquire = self.lease.acquire

        def counted() -> bool:
            self.tries.append(threading.current_thread())
            return acquire()

        self.lease.acquire = counted  # type: ignore[method-assign]

    def _recover(self) -> int:
        self.recovered += 1
        return 0

    def end_the_other(self) -> None:
        assert self.program.stdin is not None
        self.program.stdin.close()
        self.program.wait(timeout=20)

    def click(self, run: Callable[[], None], clicked: Callable[[], object] = str) -> str:
        """As a tool page's Apply: the reason it shows, and what the click starts again."""

        blocker = self.window.tools_wiring._tool_page_write_blocker
        return str(ask_at_click(blocker("write these tags", SameClick(run, clicked, "Apply"))))


@pytest.fixture
def pair(qtbot: Any, tmp_path: Path) -> Iterator[_Pair]:
    pair = _Pair(qtbot, tmp_path)
    try:
        yield pair
    finally:
        if pair.program.poll() is None:
            pair.end_the_other()
        pair.writer.stop()


def _settled(qtbot: Any, pair: _Pair) -> None:
    qtbot.waitUntil(lambda: not pair.controller._writer_takeover_runner.busy, timeout=_WAIT_MS)
    qtbot.wait(20)


def test_a_click_takes_the_free_role_recovers_first_and_goes_on(qtbot: Any, pair: _Pair) -> None:
    assert pair.window.database_writer_state == "read_only"
    pair.end_the_other()  # at once: the window has not read the lease again yet
    ran: list[str] = []
    started = time.perf_counter()
    said = pair.click(lambda: ran.append(pair.window.database_writer_state))
    assert time.perf_counter() - started < 0.25
    assert said == "This window only reads."  # nobody is named: nobody writes
    qtbot.waitUntil(lambda: bool(pair.recovery.targets), timeout=_WAIT_MS)
    _settled(qtbot, pair)
    # The role is taken, and nothing runs before recovery has finished.
    assert (pair.window.database_writer_state, ran) == ("recovering", [])
    pair.recovery.targets[0]()
    qtbot.waitUntil(lambda: bool(ran), timeout=_WAIT_MS)
    assert (ran, pair.recovered, pair.questions.asked) == (["ready"], 1, [])
    (tried,) = pair.tries
    assert tried is not threading.main_thread()


def test_a_living_writer_keeps_the_role_and_is_named(qtbot: Any, pair: _Pair) -> None:
    ran: list[str] = []
    said = pair.click(lambda: ran.append("ran"))
    assert (
        said == "Another BeatNeat window is making changes. Close the other window or work there."
    )
    _settled(qtbot, pair)
    assert (pair.window.database_writer_state, ran, pair.tries) == ("read_only", [], [])
    (ask,) = pair.questions.asked
    assert f"Another BeatNeat window (process {pair.program.pid}) writes it now" in ask.text


def test_a_program_that_took_the_role_meanwhile_keeps_it(
    qtbot: Any, pair: _Pair, tmp_path: Path
) -> None:
    pair.end_the_other()
    engine = create_database(tmp_path / "inventory.sqlite3")
    faster = WriterLease(engine, kind="automation call", acquire_in_background=False)
    assert faster.acquire()
    ran: list[str] = []
    pair.click(lambda: ran.append("ran"))
    qtbot.waitUntil(lambda: bool(pair.questions.asked), timeout=_WAIT_MS)
    _settled(qtbot, pair)
    assert (pair.window.database_writer_state, ran, len(pair.tries)) == ("read_only", [], 1)
    (ask,) = pair.questions.asked
    assert "Another BeatNeat program (automation call" in ask.text
    assert faster.observe().holder == faster.holder  # type: ignore[union-attr]


def test_a_notice_that_is_only_drawn_never_takes_the_role(qtbot: Any, pair: _Pair) -> None:
    pair.end_the_other()
    for _ in range(3):
        reason = pair.controller.unrouted_tool_reason("write these tags")
        assert isinstance(reason, ReadOnlyReason)
    pair.window.shell.open_workspace(Workspace.TOOLS)
    qtbot.wait(20)
    pair.controller.show_database_writer_state()
    _settled(qtbot, pair)
    assert (pair.window.database_writer_state, pair.tries) == ("read_only", [])


def test_two_clicks_try_once_and_the_last_one_goes_on(qtbot: Any, pair: _Pair) -> None:
    pair.end_the_other()
    ran: list[str] = []
    pair.click(lambda: ran.append("first"))
    qtbot.waitUntil(lambda: bool(pair.recovery.targets), timeout=_WAIT_MS)
    _settled(qtbot, pair)
    # While recovery runs, a click is told to wait; it does not try again.
    assert "startup recovery is running" in pair.click(lambda: ran.append("second"))
    pair.recovery.targets[0]()
    qtbot.waitUntil(lambda: bool(ran), timeout=_WAIT_MS)
    qtbot.wait(20)
    assert (ran, len(pair.tries)) == (["first"], 1)


def test_what_was_clicked_changed_meanwhile_runs_nothing(qtbot: Any, pair: _Pair) -> None:
    pair.end_the_other()
    ran: list[str] = []
    selected = ["one"]
    pair.click(lambda: ran.append("ran"), lambda: tuple(selected))
    qtbot.waitUntil(lambda: bool(pair.recovery.targets), timeout=_WAIT_MS)
    selected.append("two")
    pair.recovery.targets[0]()
    qtbot.waitUntil(lambda: pair.window.database_writer_state == "ready", timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: "click Apply again" in pair.window.status_label.text(), timeout=_WAIT_MS
    )
    assert ran == []


def test_a_locked_database_never_holds_the_click(qtbot: Any, pair: _Pair) -> None:
    pair.end_the_other()
    busy = pair.engine.raw_connection()
    try:
        busy.execute("BEGIN IMMEDIATE")
        started = time.perf_counter()
        pair.click(lambda: None)
        assert time.perf_counter() - started < 0.25
    finally:
        busy.rollback()
        busy.close()
    qtbot.waitUntil(lambda: bool(pair.recovery.targets), timeout=_WAIT_MS)
