"""Cancellation and fresh results when a shared tool talks to a slow service."""

import time
from itertools import pairwise
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from pytestqt.qtbot import QtBot
from tests.ui.test_v08x_tools_workspace import FakeTool, _page, _wait_idle
from tests.ui.test_v099h_media_servers import JRIVER_PLACES, _message, _open, _Service
from tests.ui.tool_pages import apply, audit

from beatneat.ui.job_choices import answer_with
from beatneat.ui.server_job_watch import job_end
from beatneat.ui.tool_run import ApplyOutcome
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_DONE


@pytest.mark.parametrize("planning", [False, True])
def test_cancel_frees_the_page_before_the_service_answers(qtbot: QtBot, planning: bool):
    returned = Event()

    class Silent(FakeTool):
        def hang(self):
            self.started.set()
            self.release.wait(10)
            returned.set()

        def audit(self, service, progress, is_cancelled):
            if not planning and not self.started.is_set():
                self.hang()
                progress(2, 2, "Late answer")
            return super().audit(service, progress, lambda: False)

        def preview(self, service, rows):
            self.hang()
            return super().preview(service, rows)

    page = _page(qtbot, lambda *_: pytest.fail("Stale question"))
    tool = Silent()
    page.open_tool(tool, last_audit=None)
    if planning:
        page.audit()
        _wait_idle(qtbot, page)
        page.set_checked(["a"])
    tool.started.clear()
    tool.release.clear()
    ticks = [time.monotonic()]
    clock = QTimer(page)
    clock.timeout.connect(lambda: ticks.append(time.monotonic()))
    clock.start(25)
    try:
        (page.preview if planning else page.audit)()
        qtbot.waitUntil(tool.started.is_set)
        before = page.progress_label.text()
        qtbot.wait(2150)
        assert before != page.progress_label.text()
        with answer_with(cancel=True) as asked:
            page.cancel_button.click()
        qtbot.waitUntil(lambda: not page.busy, timeout=1900)
        assert not asked and not returned.is_set()
        assert "cancel" in page.message_label.text().lower()
        assert page.audit_button.isEnabled()
        page.audit()
        _wait_idle(qtbot, page)
        assert page.rows
        assert max(b - a for a, b in pairwise(ticks)) < 0.25
    finally:
        clock.stop()
        tool.release.set()
        qtbot.waitUntil(returned.is_set)
        _wait_idle(qtbot, page)
    qtbot.wait(80)
    assert "Late answer" not in page.progress_label.text()
    assert not page.apply_button.isEnabled()


def test_cancelled_change_does_not_advertise_success_or_lose_undo(qtbot: QtBot):
    class Remote(FakeTool):
        page_style = "scope"
        apply_kind = "change"

        def apply_with_stop(self, service, preview, progress, stopped):
            self.started.set()
            self.release.wait(5)
            return ApplyOutcome("Verified", "a" * 32, 1)

    page = _page(qtbot, lambda *_: True)
    tool = Remote()
    page.open_tool(tool, last_audit=None)
    page.audit()
    _wait_idle(qtbot, page)
    page.set_checked(["a"])
    tool.release.clear()
    tool.started.clear()
    page.apply_button.click()
    try:
        qtbot.waitUntil(tool.started.is_set, timeout=3000)
        with answer_with(cancel=True):
            page.cancel_button.click()
        assert page.busy
    finally:
        tool.release.set()
        _wait_idle(qtbot, page)
    assert page.current_step() != PAGE_DONE
    assert "cancel" in _message(page).lower() and "verified" not in _message(page).lower()
    assert page.undo_button.isEnabled()


def test_a_server_job_waiting_for_an_answer_is_not_done(qtbot: QtBot):
    release = Event()

    class Server(_Service):
        def get_operation_run(self, *args: Any, **kwargs: Any):
            release.wait(8)
            return {"status": "cancelled", "result": {"message": "Verified"}}

    page, _questions = _open(qtbot, Server(), JRIVER_PLACES)
    audit(qtbot, page, 5)
    try:
        apply(qtbot, page, [row.key for row in page.rows[:3]])
        first = _message(page)
        qtbot.wait(3200)
        assert page.current_step() == PAGE_APPLY
        assert _message(page) != first and "seconds" in _message(page)
    finally:
        release.set()
    qtbot.waitUntil(lambda: "cancel" in _message(page).lower())
    assert "verified" not in _message(page).lower()


def test_followed_job_rechecks_once_and_ignores_a_late_success_message(qtbot: QtBot):
    class Server(_Service):
        def get_operation_run(self, *args: Any, **kwargs: Any):
            return {
                "status": "completed",
                "result": {"status": "completed", "counts": {"repaired": 1}},
            }

    service = Server()
    page, questions = _open(qtbot, service, JRIVER_PLACES)
    audit(qtbot, page, 5)
    preview = "media_servers.jriver.playlists.repair.preview"
    apply(qtbot, page, [row.key for row in page.rows[:3]])
    qtbot.waitUntil(lambda: len(service.called(preview)) >= 2 and not page.busy, timeout=4000)
    assert len(questions) == len(service.jobs) == 1
    assert not page.checked_rows()
    end = job_end(page, {"status": "cancelled", "result": {"message": "Verified"}})
    assert "cancel" in end.text.lower() and "verified" not in end.text.lower()
