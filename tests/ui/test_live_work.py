"""Use a real worker and Qt events. Never open a provider connection."""

import time
from typing import Any

from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import FakeTool, _page, _wait_idle

from beatneat.ui.job_choices import answer_with
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.job_inventory import TOOL_JOBS
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY
from beatneat.ui.tool_status_line import ToolRunJob


def test_silent_plex_scan_keeps_the_real_count_and_drops_a_stale_estimate(qtbot):
    from tests.ui.test_v099d_plex_sync import _page as sync_page

    from beatneat.ui.window_jobs import WindowJob

    page, controller = sync_page(qtbot)
    job = WindowJob("plex_sync")
    controller.sync_job = job
    now = 0.0
    job.progress.clock = lambda: now
    job.begin(100)
    page.begin("preview")
    job.advance(56, 100)
    page.progress("Reading Plex · ETA calculating", 56, 100)
    now = 45
    try:
        qtbot.waitUntil(lambda: "45 seconds" in page.run_line.progress_label.text(), timeout=1800)
        line = page.run_line.progress_label.text()
        assert "56%" in line and "Reading Plex" in line and "calculating" not in line
        assert "Waiting for Plex · 45 seconds waiting" in line and " left" not in line
        # News again: the time left is back.
        page.progress("Reading Plex", 60, 100)
        assert "60%" in (line := page.run_line.progress_label.text())
        assert " left" in line and "waiting" not in line
        # A silent step of BeatNeat's own does not blame Plex.
        page.progress("Comparing tags", 60, 100)
        now = 56
        qtbot.waitUntil(
            lambda: "No news for 11 seconds." in page.run_line.progress_label.text(), timeout=1800
        )
        assert "Waiting for Plex" not in page.run_line.progress_label.text()
    finally:
        page.show_result("")


def test_server_strip_uses_the_server_wait_instead_of_estimating(qtbot: QtBot) -> None:
    from PySide6.QtWidgets import QPushButton

    button = QPushButton()
    qtbot.addWidget(button)
    job = OperationRunJob(
        "example", "Check", pause=button, continue_=button, cancel=button, send_cancel=lambda: None
    )
    line = "Waiting for another check · 22 seconds waiting"
    job.update({"status": "queued", "progress": {"line": line, "waiting_seconds": 22}})
    assert job.line() == line


def test_cancel_while_preparing_a_question_discards_the_plan(qtbot: QtBot) -> None:
    class Planning(FakeTool):
        preview_progress = True

        def preview(self, service: Any, rows: Any, **options: Any) -> Any:
            self.started.set()
            while not self.release.wait(0.02):
                options["progress"](1, 10, "Example")
            return super().preview(service, rows)

    tool = Planning()
    page = _page(qtbot, lambda *_: False)
    page.open_tool(tool, last_audit=None)
    page.audit()
    _wait_idle(qtbot, page)
    page.set_checked(["a"])
    tool.release.clear()
    tool.started.clear()
    try:
        page.preview()
        qtbot.waitUntil(tool.started.is_set)
        assert page.cancel_button.isVisibleTo(page)
        page.cancel_button.click()
        qtbot.waitUntil(lambda: not page.busy, timeout=1900)
        assert not page.apply_button.isEnabled()
        assert "cancel" in page.message_label.text().lower()
    finally:
        tool.release.set()
        _wait_idle(qtbot, page)
        page.shutdown()


def test_every_tool_has_live_words_between_callbacks_and_for_every_control_state() -> None:
    names = {key: entry.name for key, entry in TOOLS_BY_KEY.items()}
    names.update({key: adapter.name for key, adapter in ADAPTERS.items()})
    for key, _ in TOOL_JOBS:
        names.setdefault(key, "Example job")
    for key, name in names.items():
        now = 0.0
        job = ToolRunJob(key, label=name)
        job.progress.clock = lambda: 0.0
        job.begin(None)
        last = ""
        for now in (0.0, 3.0, 7.0, 11.0, 15.0, 19.0):
            job.progress.clock = lambda now=now: now
            line = job.line()
            assert line and line != last and "%" not in line, key
            last = line
        assert "No news" in last
        for state, words in (
            ("cancelling", "Cancelling"),
            ("pausing", "Pausing"),
            ("stopping", "Pausing"),
            ("paused", "Paused"),
            ("stopped", "Paused"),
        ):
            job.state = state
            assert words in job.line(), (key, state)


def test_slow_tool_and_strip_keep_the_item_while_the_worker_is_quiet(qtbot: QtBot) -> None:
    class Slow(FakeTool):
        page_style = "scope"

        def audit(self, service: Any, progress: Any, is_cancelled: Any) -> Any:
            progress(0, 0, "Starting")
            progress(12_345, 0, "Example")
            self.started.set()
            while not self.release.wait(0.02):
                if is_cancelled():
                    raise RuntimeError("cancelled")
            return super().audit(service, progress, is_cancelled)

    tool = Slow()
    tool.release.clear()
    page = _page(qtbot, lambda *_: False)
    page.open_tool(tool, last_audit=None)
    page.show()
    try:
        page.audit_button.click()
        qtbot.waitUntil(lambda: "Example" in page.progress_label.text(), timeout=1800)
        assert page.progress_bar.maximum() == 0
        assert "12,345" in page.progress_label.text()
        assert "Step 2 of 5" in page.progress_label.text()
        clock = page.job.progress.clock
        page.job.progress.clock = lambda: clock() + 20
        qtbot.waitUntil(lambda: "No news" in page.progress_label.text(), timeout=1800)
        assert "Example" in page.job.line() and "No news" in page.job.line()
        assert page.progress_label.accessibleName() == page.progress_label.text()
        start = time.monotonic()
        with answer_with(cancel=True):
            page.cancel_button.click()
        qtbot.waitUntil(lambda: not page.busy, timeout=1900)
        assert time.monotonic() - start < 2
        assert "12,345" in page.message_label.text()
        assert not page.rows
    finally:
        tool.release.set()
        _wait_idle(qtbot, page)
        page.shutdown()


def test_large_check_does_not_queue_a_widget_refresh_per_song(qtbot: QtBot) -> None:
    class Large(FakeTool):
        def audit(self, service: Any, progress: Any, is_cancelled: Any) -> Any:
            for done in range(1, 300_001):
                progress(done, 300_000, "Example")
            return super().audit(service, progress, is_cancelled)

    page = _page(qtbot, lambda *_: False)
    page.open_tool(Large(), last_audit=None)
    updates = []
    counts = []
    page._runner.progress.connect(lambda _phase, done, _total, _text: counts.append(done))
    page.progress_bar.valueChanged.connect(updates.append)
    page.audit()
    _wait_idle(qtbot, page)
    assert len(updates) < 300
    # All songs reached the window. While the worker finishes, the bar stays at 99%.
    assert 300_000 in counts
    assert 99 in updates
    page.shutdown()
