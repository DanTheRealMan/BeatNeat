"""Home follows the writer's current recovery without requesting a write or showing private text."""

from __future__ import annotations

import os
import socket
from datetime import UTC, datetime
from typing import Any

import pytest
from tests.ui.test_v0775_read_only_window import _FakeLease, _flush, _Threads, _window

from beatneat import __version__
from beatneat.application import settings_conversions, transaction_recovery
from beatneat.automation import desktop_server
from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    DesktopServer,
    DesktopServerUnavailable,
    PublishedServer,
    writer_binding,
)
from beatneat.config import AppPaths
from beatneat.db.writer_lease import LeaseHolder, WriterLeaseUnavailableError
from beatneat.ui import app
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.home_recovery import server_recovery

START = datetime(2026, 12, 7, 22, 16, tzinfo=UTC)
STEP = "interrupted playlist file changes"


@pytest.mark.parametrize(
    ("key", "name"),
    [
        ("operation_runs_error", "interrupted operations"),
        ("restart_resume_error", "resuming paused work"),
        ("maintenance_activity_error", "interrupted maintenance"),
        ("settings_conversion_error", "settings from older versions"),
        ("plex_history_repair_error", "Plex history"),
        ("transactions_error", "interrupted changes"),
        ("unknown_error", "interrupted work"),
    ],
)
def test_only_plain_check_names_reach_home(key, name):
    result = server_recovery(1, {"state": "completed", "summary": {key: "private.mp3"}})
    assert name in result.text and "private" not in result.text
    assert "Restart the server" in result.text


def test_unknown_server_failure_never_shows_the_exception_or_invalid_date():
    result = server_recovery(1, {"state": "failed", "error": "private", "started_at": "private"})
    assert "interrupted changes" in result.text and "Restart the server" in result.text
    assert "private" not in result.text


class _Server:
    """Exercise the verified busy response in DesktopServer.connect, entirely in memory."""

    def __init__(self, qtbot, tmp_path, monkeypatch):
        self.window, _ = _window(qtbot, tmp_path, defer_startup_work=True)
        self.lease = _FakeLease()
        self.holder = LeaseHolder(API_SERVER_KIND, os.getpid(), f"{socket.gethostname()}:1:one")
        self.lease.other_holder_record = self.holder
        self.writer = DesktopWriter(self.lease, recover=lambda: 0)
        assert not self.writer.start()
        self.control = self.window.writer_lease_controller
        self.line = self.window.home_workspace.recovery_line
        self.recovery: dict[str, Any] = {
            "state": "completed",
            "runs": 1,
            "started_at": START.isoformat(),
            "summary": {
                "interrupted_jobs_error": "OSError",
                "transactions": {
                    "step_failures": [{"step": STEP, "kind": "playlist", "error": "OSError"}],
                    "file_failures": [{"name": "private.mp3"}],
                },
            },
        }
        self.verified = True
        monkeypatch.setattr(desktop_server, "live_holder_record", lambda _db: self.holder)
        monkeypatch.setattr(
            desktop_server,
            "read_publication",
            lambda _settings, **_options: PublishedServer(os.getpid(), ("127.0.0.1", 1), "fixture"),
        )
        monkeypatch.setattr(DesktopServer, "_request", self.busy)

    def busy(self, method, path):
        assert (method, path) == ("GET", "/v1/status/busy")
        return {
            "application_version": __version__,
            "desktop_writer_binding": writer_binding(self.holder.holder) if self.verified else "",
            "process": {"pid": self.holder.process_id},
            "ready": {"writes": self.recovery["state"] != "running"},
            "writer": {"recovery": self.recovery.copy()},
        }

    def attach(self, qtbot):
        self.window.attach_database_writer(self.writer)
        qtbot.waitUntil(lambda: not self.control._tool_server_probe.busy, timeout=8000)
        _flush(qtbot)


def test_read_only_home_tracks_the_verified_server_until_a_clean_run(qtbot, tmp_path, monkeypatch):
    server = _Server(qtbot, tmp_path, monkeypatch)
    server.attach(qtbot)
    assert server.writer.state == "read_only" and server.control.tool_server_connected()
    line = server.line
    assert not line.isHidden() and STEP in line.text()
    assert "scans" in line.text() and "research" in line.text()
    assert "since" in line.text() and START.astimezone().strftime("%H:%M") in line.text()
    assert "Restart the server" in line.text() and "private" not in line.text()
    assert line.accessibleName() == line.text()

    server.window.status_label.setText("A different task finished.")
    server.recovery.update(runs=2, summary={})
    server.control._recovery_timer.setInterval(20)
    qtbot.waitUntil(line.isHidden, timeout=8000)
    assert not line.text() and not server.control._recovery_timer.isActive()
    assert server.window.status_label.text() == "A different task finished."
    # A delayed result from the same acquisition must not reinstate the first run.
    server.recovery.update(runs=1, summary={"settings_conversion_error": "ValueError"})
    server.control.connect_tool_server()
    _flush(qtbot)
    assert line.isHidden()


def test_running_check_does_not_show_the_previous_summary_or_enable_writes(
    qtbot, tmp_path, monkeypatch
):
    server = _Server(qtbot, tmp_path, monkeypatch)
    server.recovery.update(state="running", runs=2)
    server.attach(qtbot)
    assert not server.control.tool_server_connected()
    line = server.line
    assert not line.isHidden() and "checking" in line.text()
    assert STEP not in line.text() and "Restart" not in line.text()
    server.recovery.update(state="completed")
    server.control._recovery_timer.setInterval(20)
    qtbot.waitUntil(lambda: STEP in line.text(), timeout=8000)
    assert server.control.tool_server_connected()
    server.verified = False
    with pytest.raises(DesktopServerUnavailable):
        server.control.connect_tool_server()
    _flush(qtbot)
    assert line.isHidden() and not server.control.tool_server_connected()


def test_home_never_uses_a_late_answer_from_the_previous_writer(qtbot, tmp_path, monkeypatch):
    server = _Server(qtbot, tmp_path, monkeypatch)
    server.attach(qtbot)
    assert STEP in server.line.text()
    previous = server.control._server_recovery
    server.lease.other_holder_record = None
    server.window._database_writer_changed.emit()
    _flush(qtbot)
    server.control._show_server_connection(server.holder.holder, True, "", "", previous[1])
    assert server.line.isHidden() and not server.control._recovery_timer.isActive()


def test_newer_answer_after_retry_wins_even_within_one_run(qtbot, tmp_path, monkeypatch):
    server = _Server(qtbot, tmp_path, monkeypatch)
    server.recovery["summary"]["interrupted_jobs_steps"] = ["interrupted research"]
    server.attach(qtbot)
    assert "interrupted research" in server.line.text() and "scans" not in server.line.text()
    previous = server.control._server_recovery
    server.recovery["summary"] = {"transactions": {"file_failures": [{"name": "private.mp3"}]}}
    server.control.connect_tool_server()
    _flush(qtbot)
    # Individual files have their own live Activity rows. A stale startup summary must
    # never manufacture an extra failure or outlive a successful retry.
    assert server.line.isHidden()
    server.control._show_server_connection(server.holder.holder, True, "", "", previous[1])
    assert server.line.isHidden()


@pytest.mark.parametrize("blocking", [True, False])
def test_desktop_finishes_other_steps_and_names_just_the_failed_checks(
    qtbot, tmp_path, monkeypatch, blocking
):
    window, factory = _window(qtbot, tmp_path, defer_startup_work=True)
    threads = _Threads()
    calls = []
    first = OSError("synthetic private details")
    first.recovery_steps = ("interrupted scans",)

    def jobs(_factory):
        calls.append("jobs")
        if blocking:
            raise first
        return 0

    def media(_factory, **kwargs):
        calls.append("media")
        kwargs["before_part"](STEP)
        if blocking:
            issue = RuntimeError("synthetic private details")
            issue.recovery_steps = (STEP,)
            raise issue
        kwargs["on_frame_trim_error"](first)
        return transaction_recovery.TransactionRecoverySummary(0, 0, 0, 0)

    def settings(_factory):
        calls.append("settings")
        if not blocking:
            raise ValueError("synthetic private details")

    monkeypatch.setattr(app, "recover_interrupted_jobs", jobs)
    monkeypatch.setattr(transaction_recovery, "recover_media_transactions", media)
    monkeypatch.setattr(settings_conversions, "convert_retired_settings", settings)

    def recover():
        try:
            return app.run_startup_recovery(
                factory,
                AppPaths.from_base(tmp_path),
                report=writer.report_recovery,
                warn_checks=writer.warn_checks,
            )
        except OSError as error:
            assert error is first
            raise

    writer = DesktopWriter(
        _FakeLease(held=True), recover=recover, start_thread=threads, defer_start=True
    )
    assert writer.start()
    window.attach_database_writer(writer)
    writer.start_pending_recovery()
    threads.targets[0]()
    _flush(qtbot)
    assert calls == ["jobs", "media", "settings"]
    assert writer.state == ("recovery_failed" if blocking else "ready")
    line = window.home_workspace.recovery_line
    assert not line.isHidden() and "private" not in line.text()
    assert "Restart BeatNeat" in line.text() and "since" in line.text()
    if blocking:
        assert "interrupted scans" in line.text() and STEP in line.text()
        assert "settings" not in line.text()
        assert "OSError while checking interrupted scans" in writer.recovery_error
        with pytest.raises(WriterLeaseUnavailableError):
            writer.admit()
    else:
        assert "frame repairs" in line.text() and "settings" in line.text()
        writer.admit()
