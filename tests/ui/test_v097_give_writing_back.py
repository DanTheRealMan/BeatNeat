"""0.9.7: Give writing back after Take over writing, and a close that says at once what it does.

After Take over writing, the background server (the automation API server) had stopped and
nothing gave writing back to it until the window closed. **Give writing back** (the writer chip's
menu and Settings' "Who writes" row) starts it again, the way the closing window does (same
command, folder, log and token; event ``server_restart``), waits until it answers read-only and
hands writing to it (the 0.8.59 hand-over: wait for this window's work, let go, the server takes
writing, check). A progress window shows each step and a banner the end.

Closing took 4-5 s with no sign of life, about 2 s of it the server's start on the GUI thread
(its check that it did not exit at once). The status line now says at once that writing goes
back to the background server, and the start runs on a background thread that the closed desktop
waits for after its window has gone.

Synthetic only: a temporary database, a real lease for the window and one for the "server" on a
second engine (its two requests answered in this process), and a recorded start in place of a
process.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0859_server_handover_window import URL, _Server

import beatneat.ui.writer_lease_controller as controller_module
from beatneat.automation.desktop_server import API_SERVER_KIND
from beatneat.automation.drain_client import DrainTarget
from beatneat.automation.server_restart import RestartCommand, RestartResult
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder, WriterLease
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.writer_handover import HANDED_OVER_TITLE
from beatneat.ui.writer_handover_dialog import WriterHandoverProgressDialog
from beatneat.ui.writer_handover_settings import WriterHandoverRow
from beatneat.ui.writer_lease_controller import (
    CLOSING_HANDBACK_TEXT,
    GIVE_BACK_DETAIL,
    WRITING_HERE_CHIP,
)
from beatneat.ui.writer_takeover import DrainedServer

_WAIT_MS = 15_000
TOKEN = "give-back-token-097"
DRAINED = LeaseHolder(API_SERVER_KIND, 4_000_001, f"{socket.gethostname()}:4000001:feed0097")
COMMAND = RestartCommand(
    ("C:/Synthetic/python.exe", "-m", "beatneat", "automation", "api"), ".", None
)


@dataclass
class _Dialogs:
    give_back_answer: bool = True
    wait_answer: bool = True
    asked: list[str] = field(default_factory=list)

    def confirm(self, _parent: object) -> bool:
        self.asked.append("confirm")
        return True

    def confirm_give_back(self, _parent: object) -> bool:
        self.asked.append("give back")
        return self.give_back_answer

    def ask_wait(self, _parent: object, work: list[str]) -> bool:
        self.asked.append("wait: " + "; ".join(work))
        return self.wait_answer


class _Starts:
    """The server's start, recorded; ``started`` lets the probe find it afterwards."""

    def __init__(self, result: RestartResult | None = None) -> None:
        self.result = result or RestartResult(True, process_id=4343)
        self.calls: list[tuple[RestartCommand, dict[str, Any]]] = []
        self.started = threading.Event()
        self.entered = threading.Event()
        self.gate: threading.Event | None = None

    def __call__(self, command: RestartCommand, **options: Any) -> RestartResult:
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(20)
        self.calls.append((command, options))
        if self.result.started:
            self.started.set()
        return self.result


@dataclass
class _Setup:
    window: MainWindow
    writer: DesktopWriter
    lease: WriterLease
    server: _Server
    dialogs: _Dialogs
    starts: _Starts
    answers: bool = True


@pytest.fixture
def setup(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Setup]:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    window = MainWindow(create_session_factory(engine), user_settings=UserSettings())
    qtbot.addWidget(window)
    lease = WriterLease(engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=lambda target: target())
    assert writer.start()
    server = _Server(path)
    assert not server.lease.start()
    dialogs = _Dialogs()
    starts = _Starts()
    monkeypatch.setattr(controller_module, "desktop_work_in_progress", lambda _window: [])
    controller = window.writer_lease_controller
    holder = _Setup(window, writer, lease, server, dialogs, starts)
    # The server answers only once it has been started (and while the test lets it).
    controller.find_waiting_server = lambda _settings: (
        server.found() if starts.started.is_set() and holder.answers else None
    )
    controller.handover_dialogs = dialogs  # type: ignore[assignment]
    controller.start_server = starts
    controller.process_exists = lambda _pid: False  # the drained server has exited
    window.attach_database_writer(writer)
    # This window took writing over from the server (Take over writing), which stopped.
    controller.drained_server = DrainedServer(
        DRAINED, DrainTarget(URL, TOKEN, "token_file"), {"pid": DRAINED.process_id}, COMMAND
    )
    controller.show_database_writer_state()
    try:
        yield holder
    finally:
        server.lease.stop()
        lease.stop()
        server.engine.dispose()


def _record_status(window: MainWindow) -> list[str]:
    shown: list[str] = []
    set_text = window.status_label.setText

    def record(text: str) -> None:
        shown.append(text)
        set_text(text)

    window.status_label.setText = record  # type: ignore[method-assign]
    return shown


def _chip(window: MainWindow) -> str:
    chip = window.top_bar.writer_chip
    return chip.text() if not chip.isHidden() else ""


def test_after_a_take_over_the_chip_and_settings_offer_give_writing_back(setup: _Setup) -> None:
    window = setup.window
    top_bar = window.top_bar
    assert _chip(window) == WRITING_HERE_CHIP
    assert top_bar.writer_chip.menu() is top_bar.writer_menu
    assert top_bar.give_back_action.isVisible()
    assert top_bar.give_back_action.text() == "Give writing back"
    assert not top_bar.hand_writing_action.isVisible()
    assert not top_bar.take_over_writing_action.isVisible()
    row = WriterHandoverRow(lambda: None, lambda: None, lambda: None)
    window.writer_lease_controller.refresh_handover_row(row)
    assert not row.give_back_button.isHidden() and row.hand_over_button.isHidden()
    assert row.status.text() == GIVE_BACK_DETAIL

    # Without a server this window took writing from, there is nothing to give back.
    window.writer_lease_controller.drained_server = None
    window.writer_lease_controller.show_database_writer_state()
    assert not top_bar.give_back_action.isVisible()
    window.writer_lease_controller.refresh_handover_row(row)
    assert row.give_back_button.isHidden()


def test_give_writing_back_starts_the_server_then_hands_writing_to_it(
    setup: _Setup, qtbot: Any
) -> None:
    window, writer, server = setup.window, setup.writer, setup.server
    controller = window.writer_lease_controller

    window.top_bar.give_back_action.trigger()

    assert setup.dialogs.asked == ["give back"]
    qtbot.waitUntil(
        lambda: window.status_label.text().startswith(HANDED_OVER_TITLE), timeout=_WAIT_MS
    )
    [(command, options)] = setup.starts.calls
    assert command == COMMAND and options["token"] == TOKEN
    assert server.requests == 1 and server.lease.held
    assert writer.state == "read_only"
    assert controller.drained_server is None, "nothing left to start when the window closes"
    assert not controller.giving_back and not controller.handover_active
    qtbot.waitUntil(
        lambda: window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress") is None,
        timeout=_WAIT_MS,
    )


def test_the_progress_window_shows_the_start_and_cancel_keeps_writing_here(
    setup: _Setup, qtbot: Any
) -> None:
    window, writer, server = setup.window, setup.writer, setup.server
    controller = window.writer_lease_controller
    setup.starts.gate = threading.Event()

    controller.give_writing_back()

    dialog = window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress")
    assert dialog is not None and dialog.windowTitle() == "Give writing back"
    assert dialog.stage_label.text() == "Starting the background server…"
    assert dialog.cancel_button.isEnabled()
    assert controller.giving_back and _chip(window) == "Giving back…"
    assert setup.starts.entered.wait(10)  # the start is under way
    dialog.cancel_button.click()
    setup.starts.gate.set()
    qtbot.waitUntil(lambda: not controller.giving_back, timeout=_WAIT_MS)
    # The start had begun: the server runs again, read-only, and this window keeps writing.
    assert len(setup.starts.calls) == 1
    assert writer.state == "ready" and not server.lease.held
    assert controller.drained_server is None, "it runs: the close starts nothing"
    assert window.status_label.text().startswith("Give writing back stopped")
    assert "this window keeps writing" in window.status_label.text()


def test_cancelling_the_question_changes_nothing(setup: _Setup) -> None:
    setup.dialogs.give_back_answer = False
    controller = setup.window.writer_lease_controller

    controller.give_writing_back()

    assert setup.starts.calls == [] and not controller.giving_back
    assert controller.drained_server is not None
    assert "cancelled" in setup.window.status_label.text()


def test_a_server_that_does_not_start_is_said_and_kept_for_the_close(
    setup: _Setup, qtbot: Any
) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    setup.starts.result = RestartResult(False, reason="its folder C:/Gone no longer exists.")

    controller.give_writing_back()
    qtbot.waitUntil(lambda: not controller.giving_back, timeout=_WAIT_MS)

    assert "C:/Gone no longer exists" in window.status_label.text()
    assert controller.drained_server is not None
    assert setup.writer.state == "ready" and not setup.server.lease.held


def test_a_server_that_does_not_answer_in_time_is_said(setup: _Setup, qtbot: Any) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    controller.give_back_answer_seconds = 0.3
    setup.answers = False

    controller.give_writing_back()
    qtbot.waitUntil(lambda: not controller.giving_back, timeout=_WAIT_MS)

    assert "has not answered yet" in window.status_label.text()
    assert controller.drained_server is None, "it was started: the close starts nothing"
    assert setup.writer.state == "ready" and not setup.server.lease.held


# -- closing ---------------------------------------------------------------------------------


def test_closing_says_at_once_and_does_not_wait_for_the_server_s_start(
    setup: _Setup, qtbot: Any
) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    setup.starts.gate = threading.Event()  # the start (and its early-exit check) takes long
    shown = _record_status(window)

    started = time.monotonic()
    window.close()
    closed_in = time.monotonic() - started

    assert CLOSING_HANDBACK_TEXT in shown
    assert closed_in < 1.5, f"the close waited {closed_in:.2f} s for the server's start"
    assert not controller.wait_for_server_restart(0.05)
    setup.starts.gate.set()
    assert controller.wait_for_server_restart(10)
    [(command, _options)] = setup.starts.calls
    assert command == COMMAND


def test_closing_while_giving_back_waits_still_starts_the_server_once(
    setup: _Setup, qtbot: Any
) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    gate = threading.Event()
    setup.starts.gate = gate

    controller.give_writing_back()
    assert controller.giving_back
    window.close()
    gate.set()
    assert controller.wait_for_server_restart(10)
    qtbot.wait(100)
    # One start: the give-back's worker or the close, never both.
    assert len(setup.starts.calls) <= 1
    assert setup.starts.calls, "the server the window took writing from is started"


def test_a_window_that_drained_nothing_closes_without_the_notice(
    qtbot: Any, tmp_path: Path
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "plain.sqlite3")))
    qtbot.addWidget(window)
    shown = _record_status(window)
    window.close()
    assert CLOSING_HANDBACK_TEXT not in shown
    assert window.writer_lease_controller.wait_for_server_restart(0)


def test_the_closed_desktop_waits_for_the_start_after_the_lease() -> None:
    import beatneat.ui.app as app_module

    assert app_module.SERVER_RESTART_WAIT_SECONDS >= 2.0
    source = Path(app_module.__file__).read_text(encoding="utf-8")
    stop = source.index("end_window_writing(window, writer, after_release=dispose)")
    wait = source.index('getattr(window, "wait_for_server_restart", None)')
    assert stop < wait, "the lease goes first, so the started server can take it sooner"
