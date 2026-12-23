"""0.8.20: the window that drained the API server starts it again on close.

Example: Take over writing drained and stopped the automation API server (by design); the
desktop was then closed and every background job stayed stopped until the server was
restarted by hand. Now the window remembers the server it drained (from the connection
file it read before the drain) and, when it closes, starts it again
(``restart_drained_server_on_close``: ``restart``, the default, or ``leave``). The take-over runs
against the fake server transport of the 0.7.80 tests; the restart either starts a fake server
process (a few lines of Python) or is recorded.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.ui.test_v0775_writer_takeover_window import (
    SERVER,
    SERVER_PID,
    TOKEN,
    URL,
    _cancel_button,
    _cancel_idle,
    _confirm,
    _FakeLease,
    _flush,
    _idle,
    _settings,
    _Threads,
    _timed_out,
    _window,
)

from beatneat.automation.drain_client import DrainTarget
from beatneat.automation.server_restart import (
    RestartCommand,
    RestartResult,
    describe_process,
    record_failure,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.writer_takeover import DrainedServer, TakeoverOutcome

_FAKE_SERVER = (
    "import os, sys, time\n"
    "open(sys.argv[1], 'w', encoding='utf-8').write(os.environ.get('BEATNEAT_API_TOKEN', ''))\n"
    "print('fake server listening', flush=True)\n"
    "time.sleep(15)\n"
)


def _publish_with_restart(tmp_path: Path, *, restart: bool = True) -> dict[str, Any]:
    folder = tmp_path / "deployed"
    folder.mkdir(exist_ok=True)
    document: dict[str, Any] = {"url": URL, "pid": SERVER_PID, "host": "127.0.0.1", "port": 59998}
    if restart:
        document["restart"] = describe_process(
            executable=sys.executable,
            arguments=["-c", _FAKE_SERVER, str(tmp_path / "marker.txt")],
            cwd=str(folder),
            log_file=str(tmp_path / "api-server-128.log"),
            environment={"BEATNEAT_API_TOKEN": "set"},
        )
    (tmp_path / "automation-api.json").write_text(json.dumps(document), encoding="utf-8")
    return document


def _take_over(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **publish: Any) -> Any:
    window, writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _publish_with_restart(tmp_path, **publish)
    _confirm(monkeypatch, "now")
    transport.release.set()  # the server exits once it is asked to drain
    window.take_over_writing()
    _idle(qtbot, window)
    assert writer.state == "recovering", window.status_label.text()
    threads.targets[0]()  # startup recovery ends
    _flush(qtbot)
    assert writer.state == "ready"
    return window


class _Starts:
    def __init__(self, result: RestartResult | None = None) -> None:
        self.calls: list[tuple[RestartCommand, dict[str, Any]]] = []
        self.result = result or RestartResult(True, process_id=4343)

    def __call__(self, command: RestartCommand, **options: Any) -> RestartResult:
        self.calls.append((command, options))
        return self.result


def _record_starts(window: MainWindow, result: RestartResult | None = None) -> _Starts:
    starts = _Starts(result)
    controller = window.writer_lease_controller
    controller.start_server = starts
    controller.process_exists = lambda _pid: False  # the drained server's process has exited
    return starts


def test_closing_starts_the_drained_fake_server_with_its_token_folder_and_log(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch)
    controller = window.writer_lease_controller
    drained = controller.drained_server
    assert drained is not None and drained.holder == SERVER
    assert drained.command is not None and drained.command.cwd == str(tmp_path / "deployed")
    controller.process_exists = lambda _pid: False
    marker = tmp_path / "marker.txt"
    started: list[int] = []
    real_start = controller.start_server

    def start(command: RestartCommand, **options: Any) -> RestartResult:
        result = real_start(command, early_exit_seconds=0.3, **options)
        if result.process_id is not None:
            started.append(result.process_id)
        return result

    controller.start_server = start
    try:
        window.close()
        deadline = time.monotonic() + 30
        while not (marker.is_file() and marker.read_text(encoding="utf-8")):
            assert time.monotonic() < deadline, "the fake server never started"
            time.sleep(0.1)
        assert marker.read_text(encoding="utf-8") == TOKEN
        log = (tmp_path / "api-server-128.log").read_text(encoding="utf-8")
        assert "restarted by the BeatNeat desktop at" in log
        assert controller.drained_server is None
    finally:
        for process_id in started:
            with contextlib.suppress(OSError):
                os.kill(process_id, signal.SIGTERM)


def test_leave_keeps_the_server_stopped(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch)
    starts = _record_starts(window)
    window._user_settings = window._user_settings.model_copy(
        update={"restart_drained_server_on_close": "leave"}
    )

    window.close()

    assert starts.calls == []


def test_a_drained_server_still_running_is_not_started_twice(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch)
    starts = _record_starts(window)
    window.writer_lease_controller.process_exists = lambda pid: pid == SERVER_PID

    window.close()

    assert starts.calls == []


def test_the_recorded_restart_passes_the_command_and_the_token(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch)
    starts = _record_starts(window)

    window.close()
    # 0.9.7: the server starts on a background thread; the closed window waits for it later.
    assert window.writer_lease_controller.wait_for_server_restart(10)

    [(command, options)] = starts.calls
    assert command.command[:2] == (sys.executable, "-c")
    assert command.log_file == str(tmp_path / "api-server-128.log")
    assert options["token"] == TOKEN
    assert TOKEN not in command.display()


def test_an_unknown_command_line_says_how_to_start_the_server(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch, restart=False)
    starts = _record_starts(window)
    boxes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, text, *_args: boxes.append((title, text)),
    )
    window.show()

    window.close()

    assert starts.calls == []
    [(title, text)] = boxes
    assert title == "Start the automation API server again"
    assert "beatneat automation api --host 127.0.0.1 --port 59998" in text
    assert TOKEN not in text


def test_a_failed_restart_is_a_banner_at_the_next_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch)
    _record_starts(window, RestartResult(False, reason="it exited at once (code 3)."))
    window.close()
    assert window.writer_lease_controller.wait_for_server_restart(10)
    failure_file = tmp_path / "server-restart-failed.json"
    assert failure_file.is_file()

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    later = MainWindow(factory, user_settings=_settings(tmp_path))
    qtbot.addWidget(later)
    writer = DesktopWriter(_FakeLease(), recover=lambda: 0, start_thread=_Threads())
    writer.start()
    later.attach_database_writer(writer)

    banner = later.banners.banner("server-restart-failed")
    assert banner is not None
    assert banner.objectName() == "serverRestartFailedBanner"
    assert banner.title() == "The automation API server didn't restart"
    assert "it exited at once (code 3)." in banner.text()
    assert "Start it again with:" in banner.text() and sys.executable in banner.text()
    assert not failure_file.exists()
    later.close()


def test_a_cancelled_drain_leaves_nothing_to_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, _transport, box = _timed_out(qtbot, tmp_path, monkeypatch)
    controller = window.writer_lease_controller
    assert controller.drained_server is not None  # asked to drain: started again on close

    button = _cancel_button(box)
    assert button is not None
    button.click()
    _cancel_idle(qtbot, window)

    assert controller.drained_server is None
    starts = _record_starts(window)
    window.close()
    assert starts.calls == []


def test_a_take_over_outcome_records_the_drained_server(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    drained = DrainedServer(SERVER, DrainTarget(URL, TOKEN, "token_file"), {"pid": 1}, None)

    window.writer_lease_controller._on_writer_takeover_finished(
        "writer_takeover", TakeoverOutcome("held_by_other", "another process took it")
    )
    assert window.writer_lease_controller.drained_server is None
    window.writer_lease_controller._on_writer_takeover_finished(
        "writer_takeover", TakeoverOutcome("taken", "took it", drained=drained)
    )

    assert window.writer_lease_controller.drained_server is drained
    window.writer_lease_controller.drained_server = None
    window.close()


def test_a_failure_is_recorded_beside_the_database(tmp_path: Path) -> None:
    record_failure(tmp_path, reason="r", command="c")
    assert (
        json.loads((tmp_path / "server-restart-failed.json").read_text(encoding="utf-8"))["reason"]
        == "r"
    )


def test_a_hidden_window_records_the_unknown_command_for_the_next_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _take_over(qtbot, tmp_path, monkeypatch, restart=False)
    starts = _record_starts(window)
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *_args: pytest.fail("a window that is not shown opens no box"),
    )

    window.close()

    assert starts.calls == []
    failure = json.loads((tmp_path / "server-restart-failed.json").read_text(encoding="utf-8"))
    assert "did not say how it was started" in failure["reason"]
    assert "--port 59998" in failure["command"]
