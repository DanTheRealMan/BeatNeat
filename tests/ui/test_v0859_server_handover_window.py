"""0.8.59: "Hand writing to the server…" in the window (top-bar chip and Settings).

While this window writes, a background probe looks for a read-only automation API server beside
it; the writer chip then shows "Writing here" with the action. The action confirms, waits for the
window's own work (with Cancel), hands writing over off the GUI thread and reports how it ended:
the server writes and the window is read-only, or (the server did not take writing in time) the
window takes writing back and says so. Everything here is synthetic: a temporary database, a real
lease for the window and one for the server on a second engine, and the server's two requests
answered in this process.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

import beatneat.ui.writer_lease_controller as controller_module
from beatneat import __version__
from beatneat.automation.desktop_server import API_SERVER_KIND
from beatneat.automation.desktop_versions import version_refusal
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.window_banners import TAKEOVER_KEY
from beatneat.ui.writer_handover import HANDED_OVER_TITLE, WaitingServerFound
from beatneat.ui.writer_handover_dialog import (
    CONFIRM_TEXT,
    WAIT_TEXT,
    WriterHandoverDialogs,
    WriterHandoverProgressDialog,
)
from beatneat.ui.writer_handover_settings import WriterHandoverRow
from beatneat.ui.writer_lease_controller import (
    HANDING_OVER_CHIP,
    WRITING_HERE_CHIP,
    desktop_work_in_progress,
)

_WAIT_MS = 15_000
URL = "http://127.0.0.1:59997"


class _Server:
    """The read-only server's lease and readiness, and its two requests answered in process."""

    def __init__(self, path: Path) -> None:
        self.engine = create_database(path)
        self.lease = WriterLease(self.engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
        self.readiness = WriterReadiness(recover=lambda: {}, writes_in_flight=lambda: 0)
        self.readiness.attach(self.lease)
        self.take = True
        self.gate: threading.Event | None = None
        self.requests = 0

    def status(self) -> dict[str, Any]:
        return {
            "application_version": __version__,
            "process": {"pid": os.getpid()},
            "writer": self.readiness.document(),
            "ready": {"writes": self.readiness.writes_accepted},
        }

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        self.requests += 1
        if self.gate is not None:
            assert self.gate.wait(20)
        if not self.take:
            return {"taken": False}
        return self.readiness.take_lease(wait_seconds=wait_seconds)

    def found(self) -> WaitingServerFound:
        return WaitingServerFound(os.getpid(), URL, self)


@dataclass
class _Dialogs:
    """The two questions, answered by the test."""

    confirm_answer: bool = True
    wait_answer: bool = True
    asked: list[str] = field(default_factory=list)

    def confirm(self, _parent: object) -> bool:
        self.asked.append("confirm")
        return self.confirm_answer

    def ask_wait(self, _parent: object, work: list[str]) -> bool:
        self.asked.append("wait: " + "; ".join(work))
        return self.wait_answer


@dataclass
class _Setup:
    window: MainWindow
    writer: DesktopWriter
    lease: WriterLease
    server: _Server
    dialogs: _Dialogs
    work: list[str]


@pytest.fixture
def setup(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Setup]:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    lease = WriterLease(engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=lambda target: target())
    assert writer.start()
    server = _Server(path)
    assert not server.lease.start()
    dialogs = _Dialogs()
    work: list[str] = []
    monkeypatch.setattr(controller_module, "desktop_work_in_progress", lambda _window: list(work))
    controller = window.writer_lease_controller
    controller.find_waiting_server = lambda _settings: server.found()
    controller.handover_dialogs = dialogs  # type: ignore[assignment]
    window.attach_database_writer(writer)
    qtbot.waitUntil(lambda: controller.handover_server is not None, timeout=_WAIT_MS)
    try:
        yield _Setup(window, writer, lease, server, dialogs, work)
    finally:
        server.lease.stop()
        lease.stop()
        server.engine.dispose()


def _chip(window: MainWindow) -> str:
    chip = window.top_bar.writer_chip
    return chip.text() if not chip.isHidden() else ""


def test_an_old_waiting_server_cannot_be_offered_writing(setup: _Setup) -> None:
    window = setup.window
    controller = window.writer_lease_controller
    reason = version_refusal(None)
    waiting = WaitingServerFound(os.getpid(), URL, setup.server, reason)
    controller.find_waiting_server = lambda _settings: waiting
    controller._on_handover_probe_finished("", waiting)
    assert controller.handover_server is None
    assert not window.top_bar.hand_writing_action.isVisible()
    row = WriterHandoverRow(lambda: None, lambda: None, lambda: None)
    controller.refresh_handover_row(row)
    assert row.hand_over_button.isHidden() and reason in row.status.text()
    assert any(reason in b.spec.text for b in window.banners.area.shown_banners())
    controller.hand_writing_to_server()
    assert setup.dialogs.asked == [] and setup.server.requests == 0
    assert setup.lease.held and reason in window.status_label.text()
    controller._on_handover_probe_finished("", setup.server.found())
    assert controller.handover_server is not None
    assert not any(reason in b.spec.text for b in window.banners.area.shown_banners())


def test_the_chip_offers_hand_writing_only_beside_a_waiting_server(
    setup: _Setup, qtbot: Any
) -> None:
    window = setup.window
    top_bar = window.top_bar
    assert _chip(window) == WRITING_HERE_CHIP
    assert top_bar.writer_chip.menu() is top_bar.writer_menu
    assert top_bar.hand_writing_action.text() == "Hand writing to the server…"
    assert not top_bar.take_over_writing_action.isVisible()
    assert top_bar.hand_writing_action.isVisible()
    assert "lease" not in top_bar.writer_chip.toolTip().casefold()

    # Settings' "Who writes" row offers it too.
    row = WriterHandoverRow(lambda: None, lambda: None, lambda: None)
    window.writer_lease_controller.refresh_handover_row(row)
    assert not row.hand_over_button.isHidden() and row.take_over_button.isHidden()
    assert "runs read-only beside it" in row.status.text()

    # No server answers any more: the chip goes, as before 0.8.59.
    controller = window.writer_lease_controller
    controller.find_waiting_server = lambda _settings: None
    controller.probe_handover_server()
    qtbot.waitUntil(lambda: controller.handover_server is None, timeout=_WAIT_MS)
    assert _chip(window) == ""
    controller.refresh_handover_row(row)
    assert row.hand_over_button.isHidden()
    # Asking anyway changes nothing and says why.
    controller.hand_writing_to_server()
    assert "not available" in window.status_label.text()
    assert setup.dialogs.asked == []


def test_hand_writing_waits_for_the_window_s_work_then_the_server_writes(
    setup: _Setup, qtbot: Any
) -> None:
    window, writer, server = setup.window, setup.writer, setup.server
    controller = window.writer_lease_controller
    setup.work.append("Full Auto")

    window.top_bar.hand_writing_action.trigger()

    assert setup.dialogs.asked == ["confirm", "wait: Full Auto"]
    dialog = window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress")
    assert dialog is not None and dialog.cancel_button.isEnabled()
    assert "Full Auto" in dialog.detail_label.text()
    assert _chip(window) == HANDING_OVER_CHIP
    # While waiting nothing has changed: this window still writes, the server is read-only.
    assert writer.state == "ready" and not writer.handing_over
    assert not server.lease.held and server.requests == 0

    setup.work.clear()
    qtbot.waitUntil(
        lambda: window.status_label.text().startswith(HANDED_OVER_TITLE), timeout=_WAIT_MS
    )
    assert server.requests == 1 and server.lease.held
    assert writer.state == "read_only" and not writer.handing_over
    record = writer.holder_record
    assert record is not None and record.holder == server.lease.holder
    assert not controller.handover_active and controller.handover_server is None
    # The window is read-only beside the server that writes, and can take writing back.
    qtbot.waitUntil(lambda: _chip(window) == "Read-only", timeout=_WAIT_MS)
    assert window.top_bar.check_server_action.isVisible()
    controller._show_server_connection(record.holder, True, "")
    assert window.top_bar.take_over_writing_action.isVisible()
    assert not window.top_bar.hand_writing_action.isVisible()
    # The progress dialog is closed and deleted later, when the event loop next runs.
    qtbot.waitUntil(
        lambda: window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress") is None,
        timeout=_WAIT_MS,
    )


class _BackgroundRead:
    """One of the window's own run managers, with the background BPM, key and mood tag read
    running until a drain's pause has ended its chunk (``running`` False)."""

    def __init__(self) -> None:
        self.running = True
        self.asked: list[bool] = []

    def stop_all_for_drain(
        self, *, requested: dict[str, int] | None = None, background_only: bool = False
    ) -> list[str]:
        self.asked.append(background_only)
        return ["synthetic-tag-read"] if self.running else []

    def live_run_count(self, *, include_background: bool = True) -> int:
        return int(self.running and include_background)

    def writes_in_flight(self) -> tuple[str, ...]:
        return ()

    def pause_live_runs(self) -> list[str]:
        return []


def test_hand_writing_pauses_the_window_s_background_tag_read_first(
    setup: _Setup, qtbot: Any
) -> None:
    """0.9.7 final review: the hand-over (and Give writing back) pauses the window's own
    background tag read at its next chunk, as a drain does, and waits for that before letting
    writing go: the chunk is kept and the run is paused, not cut and left "running"."""

    window, writer, server = setup.window, setup.writer, setup.server
    runs = _BackgroundRead()
    window.local_run_managers().add(runs)  # type: ignore[arg-type]

    window.top_bar.hand_writing_action.trigger()

    assert runs.asked and all(runs.asked), "only the background runs are paused"
    dialog = window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress")
    assert dialog is not None
    assert "background read of BPM, key and mood tags" in dialog.detail_label.text()
    assert writer.state == "ready" and not writer.handing_over
    assert not server.lease.held and server.requests == 0

    runs.running = False  # its chunk ended and the pause is recorded
    qtbot.waitUntil(
        lambda: window.status_label.text().startswith(HANDED_OVER_TITLE), timeout=_WAIT_MS
    )
    assert server.requests == 1 and server.lease.held
    assert writer.state == "read_only"


def test_cancelling_a_question_or_the_wait_changes_nothing(setup: _Setup, qtbot: Any) -> None:
    window, writer, server = setup.window, setup.writer, setup.server
    controller = window.writer_lease_controller

    setup.dialogs.confirm_answer = False
    controller.hand_writing_to_server()
    assert "Hand-over cancelled" in window.status_label.text()

    setup.dialogs.confirm_answer = True
    setup.dialogs.wait_answer = False
    setup.work.append("an Undo")
    controller.hand_writing_to_server()
    assert setup.dialogs.asked[-1] == "wait: an Undo"
    assert "Hand-over cancelled" in window.status_label.text()
    assert not controller.handover_active

    setup.dialogs.wait_answer = True
    controller.hand_writing_to_server()
    assert controller.handover_active
    dialog = window.findChild(WriterHandoverProgressDialog, "writerHandoverProgress")
    assert dialog is not None
    dialog.cancel_button.click()
    assert not controller.handover_active
    assert "nothing changed" in window.status_label.text()
    assert writer.state == "ready" and not writer.handing_over
    assert server.requests == 0 and not server.lease.held
    qtbot.waitUntil(lambda: _chip(window) == WRITING_HERE_CHIP, timeout=_WAIT_MS)


def test_the_window_takes_writing_back_when_the_server_does_not_and_says_so(
    setup: _Setup, qtbot: Any
) -> None:
    window, writer, server = setup.window, setup.writer, setup.server
    server.take = False
    window.writer_lease_controller.handover_timeout_seconds = 0.5

    window.writer_lease_controller.hand_writing_to_server()

    qtbot.waitUntil(
        lambda: window.status_label.text().startswith("This window is writing again"),
        timeout=_WAIT_MS,
    )
    assert writer.state == "ready" and setup.lease.held and not server.lease.held
    banner = window.banners.area.banner(TAKEOVER_KEY)
    assert banner is not None and banner.spec.title == "This window is writing again"
    assert "did not take writing within 1 second" in banner.spec.text
    # The server is still there and read-only: the chip offers the hand-over again.
    qtbot.waitUntil(lambda: _chip(window) == WRITING_HERE_CHIP, timeout=_WAIT_MS)


def test_closing_waits_for_a_hand_over_that_has_started(setup: _Setup, qtbot: Any) -> None:
    window, server = setup.window, setup.server
    controller = window.writer_lease_controller
    server.gate = threading.Event()

    controller.hand_writing_to_server()
    qtbot.waitUntil(lambda: server.requests == 1, timeout=_WAIT_MS)
    assert controller.handover_running()

    assert not window.close()
    assert "Waiting for the hand-over" in window.status_label.text()

    server.gate.set()
    qtbot.waitUntil(lambda: not controller.handover_running(), timeout=_WAIT_MS)
    assert window.status_label.text().startswith(HANDED_OVER_TITLE)
    assert setup.writer.state == "read_only"


def test_the_questions_and_the_progress_dialog(qtbot: Any) -> None:
    box, accept = WriterHandoverDialogs.build_confirmation(None)
    qtbot.addWidget(box)
    assert accept.text() == CONFIRM_TEXT and box.defaultButton() is not accept
    assert "takes it back and says so" in box.text()
    assert "lease" not in box.text().casefold()
    question, wait = WriterHandoverDialogs.build_wait_question(None, ["Full Auto", "an Undo"])
    qtbot.addWidget(question)
    assert wait.text() == WAIT_TEXT
    assert "• Full Auto\n• An Undo" in question.text()

    dialog = WriterHandoverProgressDialog()
    qtbot.addWidget(dialog)
    cancelled: list[bool] = []
    dialog.cancel_requested.connect(lambda: cancelled.append(True))
    dialog.set_progress("asking", "asking the background server to take writing")
    assert not dialog.cancel_button.isEnabled()
    dialog.reject()  # Escape: the hand-over cannot stop halfway
    assert cancelled == []
    dialog.set_progress("waiting", "")
    dialog.reject()
    assert cancelled == [True]
    dialog.finish()


def test_the_work_in_progress_names_running_and_queued_writes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    assert desktop_work_in_progress(window) == []

    @dataclass
    class _Job:
        label: str
        key: str = "full_auto"
        closing_status: str | None = "Waiting for Full Auto before exit..."

        def active(self) -> bool:
            return True

    with monkeypatch.context() as patch:
        # Undone before the window closes: its close asks the real jobs.
        patch.setattr(window, "controller_jobs", lambda: [_Job("Full Auto")])
        queued = window.review_apply_controller._queued_review_applies
        queued.extend([object(), object()])  # type: ignore[list-item]
        window.plex_sync_controller._pending_automatic_plex_paths = (Path("a.mp3"),)
        assert desktop_work_in_progress(window) == [
            "Full Auto",
            "2 queued Review Applies",
            "a queued Plex update of 1 file",
        ]
        queued.clear()
        window.plex_sync_controller._pending_automatic_plex_paths = ()
        assert desktop_work_in_progress(window) == ["Full Auto"]
    assert desktop_work_in_progress(window) == []
