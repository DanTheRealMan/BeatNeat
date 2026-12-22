"""0.7.80: the read-only window's "Take over writing…" (top-bar chip and read-only banner).

The window reads what the automation API server holding the database writer lease is doing,
confirms with the user (naming the holder and that activity), waits by default until the server
is idle, asks it to drain and exit on a background thread, and then takes the lease (startup
recovery first). After a timeout or a stopped wait, the "Still read-only" banner (a box before
0.8.15) offers "Let the server continue (cancel the drain)". Everything here is synthetic: a
temporary database, a fake lease the test moves between held and not held, and a fake HTTP
transport in place of the server (no request leaves the process; the connection and token files
live in the test's temporary folder).
"""

from __future__ import annotations

import io
import json
import socket
import threading
import urllib.error
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from beatneat import APP_NAME
from beatneat.automation.desktop_server import (
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerUnavailable,
    DesktopVersionMismatch,
)
from beatneat.automation.drain_client import DrainClient, DrainTarget
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.installation_guard import (
    InstallationChangedError,
    InstallationGuard,
    installed_code_protected,
)
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.shell_banners import Banner
from beatneat.ui.writer_takeover import (
    API_SERVER_KIND,
    CANCEL_DRAIN_TEXT,
    MCP_SERVER_KIND,
    DrainAccess,
    ServerActivity,
    ServerCheck,
    TakeoverRoute,
    idle_choice_text,
    takeover_route,
)
from beatneat.ui.writer_takeover_dialog import (
    DRAIN_NOW_TEXT,
    WAIT_TEXT,
    WriterTakeoverDialog,
    WriterTakeoverProgressDialog,
)

HOST = socket.gethostname()
SERVER_PID = 4242
SERVER = LeaseHolder(API_SERVER_KIND, SERVER_PID, f"{HOST}:{SERVER_PID}:abcd1234")
TOKEN = "window-token-0775"
URL = "http://127.0.0.1:59998"
_WAIT_MS = 10_000


class _Response:
    def __init__(self, document: object) -> None:
        self._body = json.dumps(document).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass

    def read(self) -> bytes:
        return self._body


class _FakeLease:
    """A writer lease another process holds until the test frees it."""

    def __init__(self, holder: LeaseHolder = SERVER) -> None:
        self.held = False
        self.other_holder: str | None = holder.describe()
        self.other_holder_record: LeaseHolder | None = holder
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None
        self.free = False
        self.acquire_calls = 0

    def start(self) -> bool:
        return False

    def acquire(self) -> bool:
        self.acquire_calls += 1
        if self.held or not self.free:
            return self.held
        self.held = True
        self.other_holder = None
        self.other_holder_record = None
        if self.on_acquired is not None:
            self.on_acquired(False)
        return True

    def stop(self) -> None:
        self.held = False

    @contextmanager
    def exempt(self) -> Iterator[None]:
        yield


class _Threads:
    def __init__(self) -> None:
        self.targets: list[Callable[[], None]] = []

    def __call__(self, target: Callable[[], None]) -> None:
        self.targets.append(target)


class _Transport:
    """The automation API server: idle (or writing) until asked; drains until ``release``."""

    def __init__(self, lease: _FakeLease) -> None:
        self.lease = lease
        self.requests: list[tuple[str, str]] = []
        self.release = threading.Event()
        self.drain_requested = threading.Event()
        # While cleared, a status read waits (the test acts during the read).
        self.status_open = threading.Event()
        self.status_open.set()
        self.busy_error: Exception | None = None
        self.writing = False  # a write in flight before the drain request
        self.exited = False
        # The answer to a cancel: "answer" (cancelled while draining), "exiting" (HTTP 400, as the
        # server refuses once it has started exiting) or "crash" (an unexpected error).
        self.cancel_answer = "answer"
        self.cancel_threads: list[threading.Thread] = []
        self.cancel_gate: threading.Event | None = None  # holds the cancel's answer back
        self.pid = SERVER_PID

    def open(self, request: Any, timeout: float) -> _Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        self.requests.append((request.get_method(), request.full_url))
        if request.full_url.endswith("/v1/system/drain"):
            self.drain_requested.set()
            return _Response({"writer": {"state": "draining"}})
        if request.full_url.endswith("/v1/system/drain/cancel"):
            self.cancel_threads.append(threading.current_thread())
            if self.cancel_gate is not None:
                assert self.cancel_gate.wait(_WAIT_MS / 1000)
            if self.cancel_answer == "crash":
                raise RuntimeError("transport broke")
            if self.cancel_answer in ("exiting", "legacy_exiting"):
                legacy = self.cancel_answer == "legacy_exiting"
                detail = json.dumps(
                    {
                        "detail": "The server is already exiting; start it again."
                        if legacy
                        else "Shutdown started."
                    }
                )
                raise urllib.error.HTTPError(
                    request.full_url,
                    400,
                    "Bad Request",
                    {} if legacy else {"X-BeatNeat-Error": "writer_exiting"},  # type: ignore[arg-type]
                    io.BytesIO(detail.encode("utf-8")),
                )
            cancelled = self.drain_requested.is_set()
            self.drain_requested.clear()
            return _Response({"writer": {"state": "ready", "drain": None}, "cancelled": cancelled})
        self.status_open.wait(_WAIT_MS / 1000)
        if self.busy_error is not None:
            raise self.busy_error
        if self.drain_requested.is_set() and self.release.is_set():
            self.exited = True
            self.lease.free = True  # the server's process ended and released the lease
            raise urllib.error.URLError("connection refused")
        now = datetime.now(UTC)
        drain = {"drained": False} if self.drain_requested.is_set() else None
        writing = self.writing or self.drain_requested.is_set()
        operations = (
            [
                {
                    "operation": "library.full_auto.execute",
                    "writes": True,
                    "started_at": (now - timedelta(minutes=2)).isoformat(),
                }
            ]
            if writing
            else []
        )
        return _Response(
            {
                "busy": bool(operations),
                "in_flight": len(operations),
                "writes_in_flight": len(operations),
                "operations": operations,
                "completed_since_start": 7,
                "last_finished": {
                    "operation": "review.approve",
                    "outcome": "completed",
                    "finished_at": (now - timedelta(minutes=10)).isoformat(),
                },
                "process": {
                    "pid": self.pid,
                    "started_at": (now - timedelta(hours=1)).isoformat(),
                },
                "writer": {"state": "draining" if drain else "ready", "drain": drain},
            }
        )

    def access(self, **options: Any) -> DrainAccess:
        def resolve(**_options: Any) -> DrainTarget:
            return DrainTarget(URL, TOKEN, "token_file")

        def client(
            target: DrainTarget,
            *,
            sleep: Callable[[float], None],
            clock: Callable[[], float],
        ) -> DrainClient:
            return DrainClient(
                target,
                opener=self.open,
                sleep=sleep,
                clock=clock,
                process_exists=lambda _pid: not self.exited,
                poll_seconds=0.01,
            )

        defaults: dict[str, Any] = {
            "resolve": resolve,
            "client": client,
            "lease_retry_interval": 0.0,
            "idle_seconds": 60.0,
            "idle_poll_seconds": 0.02,
        }
        defaults.update(options)
        return DrainAccess(**defaults)

    def drains(self) -> int:
        return sum(1 for _method, url in self.requests if url.endswith("/v1/system/drain"))

    def cancels(self) -> int:
        return sum(1 for _method, url in self.requests if url.endswith("/v1/system/drain/cancel"))


def _flush(qtbot: Any) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(20)


def _settings(tmp_path: Path) -> UserSettings:
    # The connection file is looked for beside these files: the test's folder, never the real one.
    return UserSettings(
        automation_token_file=str(tmp_path / "automation-api-token.txt"),
        automation_playback_token_file=str(tmp_path / "automation-api-playback-token.txt"),
    )


def _publish(tmp_path: Path, *, pid: int = SERVER_PID) -> Path:
    connection = tmp_path / "automation-api.json"
    connection.write_text(json.dumps({"url": URL, "pid": pid}), encoding="utf-8")
    return connection


def _window(
    qtbot: Any, tmp_path: Path, holder: LeaseHolder = SERVER
) -> tuple[MainWindow, DesktopWriter, _FakeLease, _Threads, _Transport]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=_settings(tmp_path))
    qtbot.addWidget(window)
    lease = _FakeLease(holder)
    threads = _Threads()
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=threads)
    assert writer.start() is False
    window.attach_database_writer(writer)
    transport = _Transport(lease)
    window.writer_takeover_access = transport.access()
    return window, writer, lease, threads, transport


def test_window_prompts_to_restart_and_refuses_takeover_after_an_installation_change(
    qtbot: Any, tmp_path: Path
) -> None:
    source = tmp_path / "synthetic_installation"
    source.mkdir()
    initializer = source / "__init__.py"
    initializer.write_text('__version__ = "1.0"\n', encoding="utf-8")
    guard = InstallationGuard.capture(source, version="1.0")
    with installed_code_protected(guard):
        window, _writer, _lease, _threads, transport = _window(qtbot, tmp_path)
        window.show()
        initializer.write_text('__version__ = "2.0"\n', encoding="utf-8")
        with pytest.raises(InstallationChangedError):
            guard.check()
        window.take_over_writing()
        notice = window.findChild(QMessageBox, "installationChangedNotice")
        assert notice is not None and notice.isVisible()
        assert notice.windowTitle() == "Restart BeatNeat"
        assert not transport.requests
        qtbot.mouseClick(notice.button(QMessageBox.StandardButton.Close), Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.isVisible(), timeout=_WAIT_MS)


def _confirm(monkeypatch: pytest.MonkeyPatch, answer: str | None) -> list[ServerCheck]:
    checks: list[ServerCheck] = []

    def confirm(
        _parent: object, route: TakeoverRoute, check: ServerCheck, _access: DrainAccess
    ) -> str | None:
        assert route.available and route.holder == SERVER
        checks.append(check)
        return answer

    monkeypatch.setattr(WriterTakeoverDialog, "confirm", staticmethod(confirm))
    return checks


def _no_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    def confirm(*_args: object) -> str | None:
        raise AssertionError("no confirmation expected")

    monkeypatch.setattr(WriterTakeoverDialog, "confirm", staticmethod(confirm))


def _notices(window: MainWindow, name: str) -> list[Any]:
    """The banners of that name (0.8.15), and the boxes that answer a click."""

    banners = [banner for banner in window.banners.area.banners() if banner.objectName() == name]
    boxes = [box for box in window.findChildren(QMessageBox, name) if box.isVisible()]
    return [*banners, *boxes]


def _progress(window: MainWindow) -> WriterTakeoverProgressDialog | None:
    return window.writer_lease_controller._writer_takeover_dialog


def _idle(qtbot: Any, window: MainWindow) -> None:
    qtbot.waitUntil(
        lambda: not window.writer_lease_controller._writer_takeover_runner.busy, timeout=_WAIT_MS
    )
    _flush(qtbot)


def _answered(qtbot: Any, window: MainWindow) -> None:
    """Supply a verified answer for tests of the subsequent takeover command."""
    controller = window.writer_lease_controller
    qtbot.waitUntil(lambda: not controller._tool_server_probe.busy, timeout=_WAIT_MS)
    controller._show_server_connection(SERVER.holder, True, "")
    assert window.top_bar.take_over_writing_action.isVisible()


def _start(qtbot: Any, window: MainWindow) -> None:
    """Take over writing…: the status read runs, then the (replaced) confirmation."""

    _answered(qtbot, window)
    window.top_bar.take_over_writing_action.trigger()
    assert (
        window.writer_lease_controller._writer_takeover_runner.busy
    )  # the status read is off the GUI thread
    assert window.top_bar.writer_chip.text() == "Taking over…"
    qtbot.waitUntil(
        lambda: (
            window.writer_lease_controller._writer_takeover_runner.phase != "writer_takeover_check"
        ),
        timeout=_WAIT_MS,
    )
    _flush(qtbot)


def _cancel_idle(qtbot: Any, window: MainWindow) -> None:
    qtbot.waitUntil(
        lambda: not window.writer_lease_controller._drain_cancel_runner.busy, timeout=_WAIT_MS
    )
    _flush(qtbot)


def _cancel_button(box: QMessageBox | Banner) -> QPushButton | None:
    return box.findChild(QPushButton, "writerTakeoverCancelDrainButton")


def _timed_out(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[MainWindow, DesktopWriter, _FakeLease, _Transport, Banner]:
    """A take-over whose server has not exited in time: the "Still read-only" banner."""

    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    window.writer_takeover_access = transport.access(wait_seconds=0)
    _publish(tmp_path)
    _confirm(monkeypatch, "now")
    _answered(qtbot, window)
    window.take_over_writing()
    _idle(qtbot, window)
    [box] = _notices(window, "writerTakeoverNotice")
    return window, writer, lease, transport, box


# --- the chip ----------------------------------------------------------------------------------


def test_writer_chip_explains_a_quiet_process_until_it_answers(qtbot: Any, tmp_path: Path) -> None:
    window, writer, lease, *_ = _window(qtbot, tmp_path)
    controller = window.writer_lease_controller
    before = controller._writer_facts()
    lease.other_holder_record = replace(SERVER, quiet_since="2026-01-02 03:04:05 UTC")
    lease.other_holder = lease.other_holder_record.describe()
    assert controller._writer_facts() != before
    controller.show_database_writer_state()
    chip = window.top_bar.writer_chip
    assert chip.text() == "Read-only"
    for detail in (API_SERVER_KIND, str(SERVER_PID), "03:04:05 UTC", "Ending that program"):
        assert detail in chip.toolTip()
    lease.other_holder_record = SERVER
    lease.other_holder = SERVER.describe()
    controller.show_database_writer_state()
    assert "03:04:05 UTC" not in chip.toolTip()
    assert writer.state == "read_only"


def _writer_actions(window: MainWindow) -> tuple[list[str], list[str], list[str]]:
    """Use the actual three surfaces, including Settings' wiring."""
    [notice] = _notices(window, "readOnlyStartupNotice")
    row = window.settings_controls.writer_handover_row
    return (
        [a.text() for a in window.top_bar.writer_menu.actions() if a.isVisible()],
        [button.text() for button in notice.action_buttons()],
        [b.text() for b in row.actions.findChildren(QPushButton) if not b.isHidden()],
    )


@pytest.mark.parametrize("where", ["chip", "banner", "settings"])
def test_check_only_reads_status_then_offers_takeover_in_all_three_places(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    window, writer, lease, _, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    controller = window.writer_lease_controller
    qtbot.waitUntil(lambda: not controller._tool_server_probe.busy, timeout=_WAIT_MS)
    assert _writer_actions(window) == (["Check the server"],) * 3
    assert "Take over writing" not in window.top_bar.writer_chip.toolTip()
    transport.status_open.clear()
    if where == "chip":
        window.top_bar.check_server_action.trigger()
    elif where == "banner":
        _notices(window, "readOnlyStartupNotice")[0].action_buttons()[0].click()
    else:
        window.settings_controls.writer_handover_row.check_button.click()
    try:
        qtbot.waitUntil(lambda: bool(transport.requests), timeout=_WAIT_MS)
        assert "Taking over" not in window.top_bar.writer_chip.text()
        assert not window.top_bar.take_over_writing_action.isVisible()
    finally:
        transport.status_open.set()
    _idle(qtbot, window)
    assert _writer_actions(window) == (["Take over writing…"],) * 3
    assert "Take over writing to approve." in controller.review_read_only_hint("approve")
    assert not controller.tool_server_connected()  # status is not authority to route changes
    assert transport.requests == [("GET", f"{URL}/v1/status/busy")]
    assert writer.state == "read_only" and lease.acquire_calls == 0
    controller._show_server_connection(SERVER.holder, False, "")
    assert _writer_actions(window) == (["Check the server"],) * 3
    controller._show_server_connection(SERVER.holder, True, "")
    assert _writer_actions(window) == (["Take over writing…"],) * 3


@pytest.mark.parametrize(
    ("refusal", "expected"),
    [
        (DesktopVersionMismatch, "Take over writing…"),
        (None, "Take over writing…"),
        (DesktopServerUnavailable, "Take over writing…"),
        (DesktopServerDisconnected, "Check the server"),
    ],
    ids=("different-version", "queries-only", "no-connection-file", "no-reply"),
)
def test_automatic_tool_refusal_after_a_successful_manual_check(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusal: type[DesktopServerUnavailable] | None,
    expected: str,
) -> None:
    window, writer, lease, _, transport = _window(qtbot, tmp_path)
    controller = window.writer_lease_controller
    qtbot.waitUntil(lambda: not controller._tool_server_probe.busy, timeout=_WAIT_MS)
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    window.top_bar.check_server_action.trigger()
    _idle(qtbot, window)
    assert _writer_actions(window) == (["Take over writing…"],) * 3

    def refused(*_args: object, **_kwargs: object) -> object:
        if refusal is None:
            return SimpleNamespace(
                write_refusal="Different version", review_request_blocker=lambda: None
            )
        raise refusal("The tool connection is unavailable.")

    monkeypatch.setattr(DesktopServer, "connect", staticmethod(refused))
    if refusal is None:
        assert controller.connect_tool_server(expected_holder=SERVER) is not None
    else:
        with pytest.raises(refusal):
            controller.connect_tool_server(expected_holder=SERVER)
    assert _writer_actions(window) == ([expected],) * 3
    assert not controller.tool_server_connected()
    assert writer.state == "read_only" and not lease.acquire_calls and not transport.drains()


@pytest.mark.parametrize("automatic", [False, True])
def test_newer_failed_status_read_retracts_an_earlier_offer(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    window, writer, lease, _, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    if automatic:
        _answered(qtbot, window)
    else:
        window.top_bar.check_server_action.trigger()
        _idle(qtbot, window)
    assert _writer_actions(window) == (["Take over writing…"],) * 3
    transport.busy_error = urllib.error.URLError("unreachable")
    window.top_bar.take_over_writing_action.trigger()
    _idle(qtbot, window)
    assert _writer_actions(window) == (["Check the server"],) * 3
    assert "Take over writing" not in window.top_bar.writer_chip.toolTip()
    assert writer.state == "read_only" and not lease.acquire_calls and not transport.drains()
    window.writer_lease_controller._show_server_connection(SERVER.holder, True, "")
    assert _writer_actions(window) == (["Take over writing…"],) * 3


def test_failed_or_stale_manual_check_never_offers_takeover(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _, lease, _, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.pid += 1
    window.top_bar.check_server_action.trigger()
    _idle(qtbot, window)
    assert _writer_actions(window) == (["Check the server"],) * 3
    assert "keep reading" in window.status_label.text()
    transport.status_open.clear()
    window.top_bar.check_server_action.trigger()
    try:
        qtbot.waitUntil(lambda: len(transport.requests) == 2, timeout=_WAIT_MS)
        window.status_label.setText("Later job")
        # A new notice can have the very same words. Its ownership must survive.
        window.status_label.setText("Checking the server…")
    finally:
        transport.status_open.set()
    _idle(qtbot, window)
    assert window.status_label.text() == "Checking the server…"
    transport.pid = SERVER_PID
    transport.status_open.clear()
    window.top_bar.check_server_action.trigger()
    try:
        qtbot.waitUntil(lambda: len(transport.requests) == 3, timeout=_WAIT_MS)
        lease.other_holder_record = replace(SERVER, holder=f"{HOST}:{SERVER_PID}:replacement")
        window.writer_lease_controller.show_database_writer_state()
        window.status_label.setText("New work")
    finally:
        transport.status_open.set()
    _idle(qtbot, window)
    assert _writer_actions(window) == (["Check the server"],) * 3
    assert window.status_label.text() == "New work"
    assert transport.drains() == 0 and lease.acquire_calls == 0


def test_the_read_only_chip_offers_take_over_writing(qtbot: Any, tmp_path: Path) -> None:
    window, *_rest = _window(qtbot, tmp_path)
    _answered(qtbot, window)
    bar = window.top_bar

    assert not bar.writer_chip.isHidden() and bar.writer_chip.text() == "Read-only"
    assert bar.writer_chip.menu() is bar.writer_menu
    # 0.8.4: the neutral read-only chip shows its word beside a padlock (not the icon every
    # tool button is given); a chip without the lock shows its words only.
    assert bar.writer_chip.has_lock()
    assert bar.writer_chip.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    assert not bar.writer_chip.icon().isNull()
    assert bar.writer_chip.property("tone") == "neutral"
    assert bar.take_over_writing_action.isVisible()
    assert bar.take_over_writing_action.text() == "Take over writing…"
    assert not bar.stop_takeover_action.isVisible()
    assert "Take over writing…" in bar.writer_chip.toolTip()


# --- the whole take-over -----------------------------------------------------------------------


def test_take_over_waits_for_idle_drains_then_takes_the_lease_with_recovery_first(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, lease, threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    checks = _confirm(monkeypatch, "wait")
    bar = window.top_bar

    _start(qtbot, window)

    # The confirmation had what the server was doing: idle for 10 minutes.
    [check] = checks
    assert check.holder == SERVER and not check.activity.busy
    assert check.activity.last_finished is not None
    assert check.activity.last_finished.operation == "review.approve"
    assert transport.drain_requested.wait(_WAIT_MS / 1000)
    qtbot.waitUntil(lambda: "draining" in window.status_label.text(), timeout=_WAIT_MS)
    dialog = _progress(window)
    assert dialog is not None and dialog.isVisible()
    assert dialog.stage_label.text() == "The automation API server is draining…"
    assert dialog.drain_now_button.isHidden()
    assert bar.writer_chip.text() == "Taking over…"
    assert bar.stop_takeover_action.isVisible() and not bar.take_over_writing_action.isVisible()
    assert writer.state == "read_only" and lease.acquire_calls == 0

    transport.release.set()  # the running batch finished; the server exits
    _idle(qtbot, window)

    assert transport.drains() == 1
    assert _progress(window) is None  # closed and deleted at the end
    assert writer.state == "recovering" and len(threads.targets) == 1
    assert bar.writer_chip.text() == "Recovering"
    assert window.status_label.text().startswith("Took over writing")
    assert window.windowTitle() == f"{APP_NAME} — Read-only"
    assert _notices(window, "writerTakeoverNotice") == []

    threads.targets[0]()  # startup recovery ends
    _flush(qtbot)
    assert writer.state == "ready"
    assert bar.writer_chip.isHidden()
    assert window.windowTitle() == APP_NAME


def test_a_busy_server_is_waited_for_until_drain_now(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, _threads, transport = _window(qtbot, tmp_path)
    transport.writing = True  # a Full Auto batch is running
    _publish(tmp_path)
    checks = _confirm(monkeypatch, "wait")

    _start(qtbot, window)

    assert checks[0].activity.busy
    dialog = _progress(window)
    assert dialog is not None
    qtbot.waitUntil(
        lambda: "an operation is running" in dialog.detail_label.text(), timeout=_WAIT_MS
    )
    assert dialog.stage_label.text() == "Waiting until the automation API server is idle…"
    assert "Writing now: library.full_auto.execute" in dialog.detail_label.text()
    assert dialog.drain_now_button.isVisible() and dialog.drain_now_button.text() == DRAIN_NOW_TEXT
    qtbot.wait(150)
    assert transport.drains() == 0  # nothing asked while the server writes

    dialog.drain_now_button.click()  # the user's explicit choice
    assert transport.drain_requested.wait(_WAIT_MS / 1000)
    transport.release.set()
    _idle(qtbot, window)

    assert transport.drains() == 1
    assert writer.state == "recovering"


@pytest.mark.parametrize("how", ["dialog_stop", "chip_stop"])
def test_stopping_the_idle_wait_asks_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    transport.writing = True
    _publish(tmp_path)
    _confirm(monkeypatch, "wait")

    _start(qtbot, window)
    dialog = _progress(window)
    assert dialog is not None
    qtbot.waitUntil(
        lambda: "an operation is running" in dialog.detail_label.text(), timeout=_WAIT_MS
    )
    if how == "dialog_stop":
        dialog.stop_button.click()
    else:
        window.top_bar.stop_takeover_action.trigger()
    _idle(qtbot, window)

    assert transport.drains() == 0 and lease.acquire_calls == 0
    assert writer.state == "read_only"
    [box] = _notices(window, "writerTakeoverNotice")
    assert "while waiting for the automation API server to be idle" in box.text()
    assert "Nothing was asked of the server" in box.text()
    assert box.tone == "info"
    assert _progress(window) is None


def test_the_progress_dialog_closes_only_by_stop_or_the_end(qtbot: Any) -> None:
    dialog = WriterTakeoverProgressDialog()
    qtbot.addWidget(dialog)
    stops: list[bool] = []
    dialog.stop_requested.connect(lambda: stops.append(True))
    dialog.show()
    dialog.set_progress("waiting_for_idle", "idle for 5 s of 2 min")
    assert dialog.detail_label.text() == "Idle for 5 s of 2 min"
    assert dialog.drain_now_button.isVisible()

    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    dialog.close()
    assert dialog.isVisible() and stops == []
    dialog.stop_button.click()
    assert stops == [True] and not dialog.stop_button.isEnabled()
    dialog.set_progress("waiting_for_idle", "still")
    assert dialog.drain_now_button.isHidden()  # no Drain now once stopped
    dialog.finish()
    assert not dialog.isVisible()


def test_cancelling_the_confirmation_asks_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    checks = _confirm(monkeypatch, None)

    _start(qtbot, window)

    assert len(checks) == 1
    assert not window.writer_lease_controller._writer_takeover_runner.busy
    # Only the status was read.
    assert transport.requests == [("GET", f"{URL}/v1/status/busy")]
    assert lease.acquire_calls == 0 and writer.state == "read_only"
    assert window.top_bar.writer_chip.text() == "Read-only"
    assert window.status_label.text().startswith("Take over cancelled · nothing was asked")


def test_stopping_while_the_status_is_read_opens_no_confirmation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, _threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _no_confirmation(monkeypatch)
    transport.status_open.clear()

    _answered(qtbot, window)
    window.top_bar.take_over_writing_action.trigger()
    window.top_bar.stop_takeover_action.trigger()
    transport.status_open.set()
    _idle(qtbot, window)

    assert transport.drains() == 0 and writer.state == "read_only"
    assert window.status_label.text().startswith("Take over stopped · nothing was asked")


@pytest.mark.parametrize("answer", ["cancel", "escape", "wait", "now"])
def test_the_confirmation_names_the_holder_and_the_activity(
    qtbot: Any, tmp_path: Path, answer: str
) -> None:
    window, *_rest = _window(qtbot, tmp_path)
    route = takeover_route(SERVER)
    now = datetime.now(UTC)
    activity = ServerActivity.from_document(
        {
            "operations": [
                {
                    "operation": "library.full_auto.execute",
                    "writes": True,
                    "started_at": (now - timedelta(seconds=75)).isoformat(),
                }
            ],
            "last_finished": {
                "operation": "review.approve",
                "finished_at": (now - timedelta(seconds=90)).isoformat(),
            },
            "process": {"pid": SERVER_PID},
        },
        effects={"review.approve": "writes database"},
    )
    check = ServerCheck(SERVER, DrainTarget(URL, TOKEN, "token_file"), activity, now)
    access = DrainAccess(idle_seconds=120, idle_cap_seconds=1800)
    box, wait, drain_now = WriterTakeoverDialog.build(window, route, check, access)
    text_ = box.text()
    assert SERVER.describe() in text_
    assert "a batch it is already running finishes first" in text_
    assert "this window starts it again when it closes" in text_
    assert "The server is in use:" in text_
    assert "• Writing now: library.full_auto.execute started" in text_ and "1 min 15 s ago" in text_
    assert "• Last finished: review.approve (a write)" in text_ and "1 min 30 s ago" in text_
    assert "run no operation for 2 min" in text_ and "Drain now asks at once" in text_
    assert box.icon() == QMessageBox.Icon.Warning
    assert wait.text() == WAIT_TEXT and drain_now.text() == DRAIN_NOW_TEXT
    cancel = box.button(QMessageBox.StandardButton.Cancel)
    assert box.defaultButton() is cancel and box.escapeButton() is cancel
    assert TOKEN not in text_
    box.deleteLater()

    attempts = {"left": 200}

    def answer_modal() -> None:
        modal = QApplication.activeModalWidget()
        if not isinstance(modal, QMessageBox):
            attempts["left"] -= 1
            if attempts["left"] > 0:
                QTimer.singleShot(10, answer_modal)
            return
        names = {"wait": "writerTakeoverWaitButton", "now": "writerTakeoverDrainNowButton"}
        if answer == "escape":
            QTest.keyClick(modal, Qt.Key.Key_Escape)
        elif answer == "cancel":
            modal.button(QMessageBox.StandardButton.Cancel).click()
        else:
            button = modal.findChild(QPushButton, names[answer])
            if button is None:
                modal.reject()
            else:
                button.click()

    QTimer.singleShot(0, answer_modal)
    expected = {"cancel": None, "escape": None, "wait": "wait", "now": "now"}[answer]
    assert WriterTakeoverDialog.confirm(window, route, check, access) == expected


# --- endings that leave the window read-only --------------------------------------------------


def test_a_drain_that_times_out_leaves_the_window_read_only_and_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    window.writer_takeover_access = transport.access(wait_seconds=0)
    _publish(tmp_path)
    _confirm(monkeypatch, "now")

    _start(qtbot, window)
    _idle(qtbot, window)

    assert transport.drains() == 1
    assert writer.state == "read_only" and lease.acquire_calls == 0
    [box] = _notices(window, "writerTakeoverNotice")
    assert isinstance(box, Banner)  # 0.8.15: a banner, not a box
    assert box.title() == "Still read-only"
    assert box.tone == "warning"
    assert "has not exited within 1 minute" in box.text()
    assert "beatneat automation drain --cancel" in box.text()
    # The banner offers to cancel the drain as an action of its own; Dismiss asks nothing.
    button = _cancel_button(box)
    assert button is not None and button.text() == CANCEL_DRAIN_TEXT
    assert CANCEL_DRAIN_TEXT in box.text()
    assert not button.isDefault() and box.dismiss_button.text() == "Dismiss"
    assert transport.cancels() == 0  # nothing is cancelled without the click
    assert window.status_label.text().startswith("Still read-only · ")
    assert window.top_bar.writer_chip.text() == "Read-only"
    assert window.top_bar.take_over_writing_action.isVisible()


@pytest.mark.parametrize("case", ["no_connection", "wrong_server", "unreachable", "refused"])
def test_a_status_that_cannot_be_read_asks_nothing_and_confirms_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    if case != "no_connection":
        _publish(tmp_path, pid=SERVER_PID + (1 if case == "wrong_server" else 0))
    if case == "unreachable":
        transport.busy_error = urllib.error.URLError("connection refused")
    if case == "refused":
        transport.busy_error = urllib.error.HTTPError(
            f"{URL}/v1/status/busy",
            401,
            "unauthorized",
            {},  # type: ignore[arg-type]
            None,
        )
    _no_confirmation(monkeypatch)

    window.take_over_writing()
    _idle(qtbot, window)

    expected = {
        "no_connection": "connection file",
        "wrong_server": "an earlier or another server",
        "unreachable": "did not answer",
        "refused": "HTTP 401",
    }[case]
    [box] = _notices(window, "writerTakeoverNotice")
    assert expected in box.text() and "Nothing was asked of the server" in box.text()
    assert TOKEN not in box.text()
    assert _cancel_button(box) is None  # no drain was asked for: nothing to cancel
    assert transport.drains() == 0 and lease.acquire_calls == 0
    assert writer.state == "read_only"
    assert window.top_bar.writer_chip.text() == "Read-only"


@pytest.mark.parametrize("kind", [DESKTOP_WRITER_KIND, MCP_SERVER_KIND])
def test_a_desktop_or_mcp_holder_is_explained_and_nothing_is_offered(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    holder = LeaseHolder(kind, 5151, f"{HOST}:5151:0badf00d")
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path, holder)
    _publish(tmp_path, pid=5151)
    _no_confirmation(monkeypatch)

    assert _writer_actions(window) == ([], [], [])
    assert window.top_bar.writer_chip.menu() is None
    window.top_bar.writer_chip.click()
    _flush(qtbot)

    [box] = _notices(window, "writerTakeoverNotice")
    assert isinstance(box, QMessageBox)
    assert box.icon() == QMessageBox.Icon.Information
    expected = (
        "Close the other window or work there."
        if kind == DESKTOP_WRITER_KIND
        else "Close the AI app that started it, or keep reading here."
    )
    assert expected in box.text()
    assert expected in window.top_bar.writer_chip.toolTip()
    assert expected in window.settings_controls.writer_handover_row.status.text()
    assert box.standardButtons() == QMessageBox.StandardButton.Ok
    assert _cancel_button(box) is None
    assert not window.writer_lease_controller._writer_takeover_runner.busy
    assert transport.requests == [] and lease.acquire_calls == 0
    assert writer.state == "read_only"
    assert "Take over writing" not in box.text()

    # The read-only banner explains the same and has no take-over button.
    window.show_read_only_notice()
    [notice] = _notices(window, "readOnlyStartupNotice")
    assert isinstance(notice, Banner)
    assert expected in notice.text()
    assert notice.findChild(QPushButton, "readOnlyTakeOverButton") is None


def test_the_startup_notice_offers_take_over_writing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, _lease, _threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    checks = _confirm(monkeypatch, None)
    _answered(qtbot, window)
    window.show_read_only_notice()

    [notice] = _notices(window, "readOnlyStartupNotice")
    assert isinstance(notice, Banner)  # 0.8.15: the read-only banner
    # 0.8.x (unreleased; part Y): who is writing, in plain words; the process number and the
    # holder id with the computer name stay in the details.
    from beatneat.automation.desktop_server import SERVER_MODE_LABEL

    assert notice.title() == SERVER_MODE_LABEL
    assert SERVER.describe() not in notice.title()
    assert SERVER.describe() in notice.text()
    button = notice.findChild(QPushButton, "readOnlyTakeOverButton")
    assert button is not None and button.text() == "Take over writing…"
    button.click()
    _idle(qtbot, window)

    assert len(checks) == 1 and checks[0].holder == SERVER
    assert transport.drains() == 0 and writer.state == "read_only"
    assert window.status_label.text().startswith("Take over cancelled")


@pytest.mark.parametrize("how", ["stop_action", "window_closed"])
def test_stopping_the_exit_wait_leaves_the_server_draining_and_the_window_read_only(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _confirm(monkeypatch, "now")

    _start(qtbot, window)
    assert transport.drain_requested.wait(_WAIT_MS / 1000)
    if how == "stop_action":
        window.top_bar.stop_takeover_action.trigger()
    else:
        window.close()
    _idle(qtbot, window)

    assert transport.drains() == 1 and not transport.exited
    assert writer.state == "read_only" and lease.acquire_calls == 0
    assert "keeps draining" in window.status_label.text()
    if how == "window_closed":
        # 0.8.15: a closed window shows nothing more (its banners went with it).
        assert _notices(window, "writerTakeoverNotice") == []
    else:
        [box] = _notices(window, "writerTakeoverNotice")
        assert "Stopped waiting" in box.text() and "keeps draining" in box.text()
        assert box.tone == "info"
        assert _cancel_button(box) is not None
    assert transport.cancels() == 0
    assert window.top_bar.writer_chip.text() == "Read-only"


def test_a_window_holding_the_lease_has_nothing_to_take_over(qtbot: Any, tmp_path: Path) -> None:
    window, writer, lease, _threads, transport = _window(qtbot, tmp_path)
    lease.free = True
    assert writer.check_change() is not None  # took the lease; recovering
    _flush(qtbot)

    window.take_over_writing()

    assert (
        not window.writer_lease_controller._writer_takeover_runner.busy and transport.requests == []
    )
    assert window.top_bar.writer_chip.menu() is None
    assert window.status_label.text().startswith("Take over writing is not available")


# --- "Let the server continue (cancel the drain)" ---------------------------------------------


def test_let_the_server_continue_cancels_the_drain_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, writer, lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    button = _cancel_button(box)
    assert button is not None

    button.click()

    assert not box.isVisible()
    assert window.status_label.text().startswith("Cancelling the drain · ")
    _cancel_idle(qtbot, window)

    # Checked first (the busy document's process is the lease holder's), then one cancel, sent
    # from the runner's thread, never the GUI thread.
    assert transport.requests[-2][1].endswith("/v1/status/busy")
    assert transport.cancels() == 1
    [thread] = transport.cancel_threads
    assert thread is not threading.main_thread()
    [notice] = _notices(window, "drainCancelNotice")
    assert notice.title() == "The server accepts writes again"
    assert notice.tone == "info"
    assert "cancelled its drain and accepts writes again" in notice.text()
    assert TOKEN not in notice.text() and _cancel_button(notice) is None
    assert window.status_label.text().startswith("The server accepts writes again · ")
    # The window stays read-only and can take over again later.
    assert writer.state == "read_only" and lease.acquire_calls == 0
    assert window.top_bar.writer_chip.text() == "Read-only"
    assert window.top_bar.take_over_writing_action.isVisible()


@pytest.mark.parametrize("key", [Qt.Key.Key_Escape, Qt.Key.Key_Return])
def test_the_keyboard_never_cancels_the_drain(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: Qt.Key
) -> None:
    window, _writer, _lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)

    QTest.keyClick(box, key)
    _flush(qtbot)

    # Esc dismisses the banner; Enter does nothing (the banner has no default button).
    shown = _notices(window, "writerTakeoverNotice")
    assert (shown == []) == (key == Qt.Key.Key_Escape)
    assert not window.writer_lease_controller._drain_cancel_runner.busy and transport.cancels() == 0


@pytest.mark.parametrize("answer", ["exiting", "legacy_exiting"])
def test_a_stopped_wait_offers_the_cancel_and_an_exiting_server_refuses_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    window, writer, _lease, _threads, transport = _window(qtbot, tmp_path)
    _publish(tmp_path)
    _confirm(monkeypatch, "now")
    _start(qtbot, window)
    assert transport.drain_requested.wait(_WAIT_MS / 1000)
    window.top_bar.stop_takeover_action.trigger()
    _idle(qtbot, window)
    [box] = _notices(window, "writerTakeoverNotice")
    button = _cancel_button(box)
    assert button is not None
    transport.cancel_answer = answer

    button.click()
    _cancel_idle(qtbot, window)

    assert transport.cancels() == 1 and transport.drain_requested.is_set()
    [notice] = _notices(window, "drainCancelNotice")
    assert notice.title() == "The server is already exiting"
    assert notice.tone == "info"
    assert "can no longer be cancelled" in notice.text()
    assert "the next change made here takes the database writer lease" in notice.text()
    assert writer.state == "read_only"


def test_a_server_no_longer_draining_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    transport.drain_requested.clear()  # cancelled elsewhere meanwhile
    button = _cancel_button(box)
    assert button is not None

    button.click()
    _cancel_idle(qtbot, window)

    [notice] = _notices(window, "drainCancelNotice")
    assert notice.title() == "The server was not draining"
    assert transport.cancels() == 1


def test_another_server_answering_is_not_asked_to_cancel(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    transport.pid = SERVER_PID + 1  # a restarted server answers at the published address
    button = _cancel_button(box)
    assert button is not None

    button.click()
    _cancel_idle(qtbot, window)

    assert transport.cancels() == 0
    [notice] = _notices(window, "drainCancelNotice")
    assert notice.title() == "Drain not cancelled"
    assert notice.tone == "warning"
    assert f"process {SERVER_PID} holds the database writer lease" in notice.text()
    assert "Nothing was asked of the server" in notice.text()


def test_a_failed_cancel_says_the_drain_may_continue(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    transport.cancel_answer = "crash"
    button = _cancel_button(box)
    assert button is not None

    button.click()
    _cancel_idle(qtbot, window)

    [notice] = _notices(window, "drainCancelNotice")
    assert notice.title() == "Drain not cancelled"
    assert notice.tone == "warning"
    assert "Cancelling the server's drain failed" in notice.text()
    assert "may still be draining" in notice.text()
    assert window.status_label.text().startswith("Drain not cancelled")


def test_the_cancel_and_a_new_take_over_never_overlap(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    button = _cancel_button(box)
    assert button is not None

    # A new take-over waits for the same drain: the old notice's cancel asks nothing then.
    window.writer_takeover_access = transport.access()
    window.take_over_writing()
    assert window.writer_lease_controller._writer_takeover_runner.busy
    button.click()
    assert window.status_label.text().startswith("Drain not cancelled · Take over writing is")
    # The new take-over reads the status, confirms ("now") and drains the server again.
    qtbot.waitUntil(lambda: transport.drains() == 2, timeout=_WAIT_MS)
    assert not window.writer_lease_controller._drain_cancel_runner.busy and transport.cancels() == 0
    window.stop_writer_takeover()
    _idle(qtbot, window)

    # While a cancel waits for the server's answer, Take over writing… asks nothing.
    [stopped] = _notices(window, "writerTakeoverNotice")
    routes = _confirm(monkeypatch, "now")
    transport.cancel_gate = threading.Event()
    stop_button = _cancel_button(stopped)
    assert stop_button is not None
    stop_button.click()
    qtbot.waitUntil(lambda: bool(transport.cancel_threads), timeout=_WAIT_MS)
    drains = transport.drains()
    window.take_over_writing()
    assert routes == [] and transport.drains() == drains
    assert window.status_label.text().startswith("Take over writing · still cancelling")
    transport.cancel_gate.set()
    _cancel_idle(qtbot, window)
    assert transport.cancels() == 1


# --- the saved take-over times (Settings > Integrations > Automation access) -------------------


def test_the_saved_take_over_times_reach_the_confirmation_and_the_take_over(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = _settings(tmp_path).model_copy(
        update={"desktop_takeover_wait_minutes": 5, "desktop_takeover_idle_seconds": 30}
    )
    window = MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    access = window.writer_takeover_access
    assert (access.wait_seconds, access.idle_seconds, access.idle_cap_seconds) == (
        300.0,
        30.0,
        1800.0,
    )

    # A save (this window writes: no lease attached yet) applies to the next take-over.
    rows = window.settings_controls.automation_access_settings
    rows.takeover_wait_minutes.setValue(10)
    rows.takeover_idle_seconds.setValue(45)
    window.save_settings()
    assert (
        window.writer_takeover_access.wait_seconds,
        window.writer_takeover_access.idle_seconds,
    ) == (
        600.0,
        45.0,
    )

    # Read-only beside the server: the confirmation and the take-over use the saved times.
    lease = _FakeLease()
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=_Threads())
    assert writer.start() is False
    window.attach_database_writer(writer)
    fake = _Transport(lease).access()
    window.writer_takeover_access = replace(
        window.writer_takeover_access,
        resolve=fake.resolve,
        client=fake.client,
        idle_poll_seconds=0.02,
        lease_retry_interval=0.0,
    )
    _publish(tmp_path)
    seen: list[tuple[TakeoverRoute, DrainAccess]] = []

    def confirm(
        _parent: object, route: TakeoverRoute, _check: ServerCheck, access: DrainAccess
    ) -> str | None:
        seen.append((route, access))
        return None  # Cancel: nothing is asked of the server

    monkeypatch.setattr(WriterTakeoverDialog, "confirm", staticmethod(confirm))

    _start(qtbot, window)
    _idle(qtbot, window)

    [(route, used)] = seen
    assert "within 10 minutes" in route.message
    assert (used.wait_seconds, used.idle_seconds) == (600.0, 45.0)
    assert "45 s" in idle_choice_text(used)
    assert writer.state == "read_only" and lease.acquire_calls == 0
