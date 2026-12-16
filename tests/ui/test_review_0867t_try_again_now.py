"""Claude review of T1059 (0.8.67): "Try again now" moves files, so nothing may cut it off."""

import threading
from contextlib import contextmanager

import pytest
from tests.ui.test_v0775_read_only_window import _FakeLease, _flush, _Recovery, _window

from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.writer_lease_controller import desktop_work_in_progress


@contextmanager
def _putting_back(qtbot, tmp_path, monkeypatch):
    """A window whose Try again now is in the middle of a group (200 songs, minutes)."""
    window, _factory = _window(qtbot, tmp_path, defer_startup_work=True)
    writer = DesktopWriter(_FakeLease(held=True), recover=_Recovery())
    assert writer.start()
    window.attach_database_writer(writer)
    started, finish = threading.Event(), threading.Event()

    class Service:
        def retry_file_recovery(self, operation_id):
            started.set()
            finish.wait(30)
            return {"operation_id": operation_id, "outcome": "committed", "detail": "Done."}

    monkeypatch.setattr(window, "_automation_service_for_window", Service)
    window.home_workspace.file_retry_requested.emit("a" * 32)
    assert started.wait(5)
    try:
        yield window
    finally:
        finish.set()
        qtbot.waitUntil(lambda: not window.shell.home_cards._retry.busy, timeout=10_000)
        _flush(qtbot)


@pytest.mark.parametrize("step", ["close", "hand over", "another write"])
def test_the_window_waits_for_try_again_now(qtbot, tmp_path, monkeypatch, step):
    """Every other file write of the window refuses the close, holds the hand-over to the
    server and keeps the next write waiting until it has finished.

    Otherwise closing ends the process in the middle of a file, and after a hand-over the server
    recovers the same group while this window still puts its songs back.
    """
    with _putting_back(qtbot, tmp_path, monkeypatch) as window:
        waits = {
            "close": lambda: not window.close(),
            "hand over": lambda: bool(desktop_work_in_progress(window)),
            "another write": window._has_active_job,
        }[step]()
    assert waits
