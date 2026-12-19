"""Independent verification of 0.8.65: the window still shows every real change of writer.

Since only a changed connection redraws the writer state, each event here is followed by one
background check (what a timer or a view switch does), and what the window shows must then be
what a fresh drawing of the same state shows. The lease and the desktop's writer are the real
ones on a temporary database; the server is a stand-in and no request leaves the test.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.ui.desktop_server_stub import DesktopServerStub

from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.automation.desktop_versions import version_refusal
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder, WriterLease, live_holder_record
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow


class _Beside:
    """A real window with its own writer beside stand-in servers."""

    def __init__(
        self,
        qtbot: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        writing: bool = False,
        answers: bool = True,
    ) -> None:
        self.qtbot = qtbot
        self.database = tmp_path / "inventory.sqlite3"
        self.answers = answers  # the published connection answers and accepts writes
        monkeypatch.setattr(DesktopServer, "connect", self._connect)
        self.other_engine = create_database(self.database)
        if not writing:
            self.server = self.start_server()
        engine = create_database(self.database)
        self.engine = engine
        self.local = WriterLease(engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
        self.writer = DesktopWriter(self.local, recover=lambda: 0)
        assert self.writer.start() is writing
        self.window = MainWindow(create_session_factory(engine))
        qtbot.addWidget(self.window)
        self.lease = self.window.writer_lease_controller
        self.window.attach_database_writer(self.writer)
        self.settle()

    def _connect(self, database: Path, holder: LeaseHolder, _settings: object) -> object:
        if live_holder_record(database) != holder or not self.answers:
            raise DesktopServerUnavailable("The automation server did not answer.")
        return DesktopServerStub()

    def start_server(self, kind: str = API_SERVER_KIND) -> WriterLease:
        lease = WriterLease(self.other_engine, kind=kind, acquire_in_background=False)
        assert lease.acquire()
        return lease

    def settle(self) -> None:
        self.qtbot.waitUntil(lambda: not self.lease._tool_server_probe.busy, timeout=8_000)
        self.qtbot.wait(20)

    def background_check(self) -> None:
        with suppress(DesktopServerUnavailable):
            self.lease.connect_tool_server()
        self.settle()

    def quiet_write(self) -> None:
        """A write this window starts by itself: refused, and only the lease learns who writes."""

        self.local._last_attempt = float("-inf")  # the ten seconds between two tries are over
        with suppress(Exception), self.engine.begin() as connection:
            connection.execute(text("DELETE FROM jobs WHERE 0"))

    def shown(self) -> dict[str, Any]:
        window = self.window
        chip = window.top_bar.writer_chip
        page = window.review_page
        banner = next(
            (
                b.spec
                for b in window.banners.area.shown_banners()
                if "read" in b.spec.key.lower() or b.spec.name == "readOnlyStartupNotice"
            ),
            None,
        )
        return {
            "chip": None if chip.isHidden() else (chip.text(), chip.toolTip()),
            "banner": None
            if banner is None
            else (banner.title, banner.text, tuple(a.label for a in banner.actions)),
            "approve": page.approve_button.toolTip(),
            "approve and apply": page.approve_and_apply_button.toolTip(),
            "title": window.windowTitle(),
        }

    def check(self) -> dict[str, Any]:
        """One background check; what is shown then is what a fresh drawing shows."""

        self.background_check()
        shown = self.shown()
        self.lease.show_database_writer_state()
        assert shown == self.shown()
        return shown


def test_mismatched_writer_explains_the_update_until_the_writer_changes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch, answers=False)
    reason = version_refusal(None)
    server = DesktopServerStub()
    server.write_refusal = reason
    monkeypatch.setattr(DesktopServer, "connect", lambda *_args: server)
    assert beside.lease.connect_tool_server() is server  # Queries still have a client.
    shown = beside.check()
    assert not beside.lease.tool_server_connected()
    assert reason in shown["banner"][1]
    assert reason in shown["chip"][1]
    assert beside.lease.read_only_change_reason("approve") == reason
    assert beside.check() == shown
    old_holder = beside.server.holder
    beside.server.release()
    beside.server = beside.start_server()
    beside.quiet_write()
    server.write_refusal = ""
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL
    beside.lease._show_server_connection(old_holder, False, reason)
    assert beside.lease.tool_server_connected()
    assert reason not in beside.shown()["banner"][1]


def test_the_first_connection_and_a_server_that_stops(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch)
    assert beside.window.status_label.text() == SERVER_MODE_LABEL
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL
    beside.server.release()
    assert beside.check()["banner"][0] != SERVER_MODE_LABEL


def test_a_server_that_is_not_ready_at_the_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch, answers=False)
    assert beside.check()["banner"][0] != SERVER_MODE_LABEL
    beside.answers = True
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL


def test_a_restarted_server_and_one_that_comes_back_read_only(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch)
    beside.check()
    # It restarts: a new holder id. The window learns it from its next refused write.
    beside.server.release()
    beside.check()
    beside.server = beside.start_server()
    beside.quiet_write()
    shown = beside.check()
    assert shown["banner"][0] == SERVER_MODE_LABEL and beside.server.holder in shown["banner"][1]
    # The same server refuses writes (read-only, or its port or token no longer fits), then not.
    beside.answers = False
    assert beside.check()["banner"][0] != SERVER_MODE_LABEL
    beside.answers = True
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL


def test_a_restart_between_two_checks(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch)
    beside.check()
    beside.server.release()
    beside.server = beside.start_server()
    beside.quiet_write()
    beside.answers = False
    assert beside.check()["banner"][0] != SERVER_MODE_LABEL
    beside.answers = True
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL


def test_another_server_takes_over_while_none_answers(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch)
    beside.answers = False
    beside.check()
    beside.server.release()
    beside.server = beside.start_server()
    beside.quiet_write()
    assert beside.server.holder in beside.check()["banner"][1]


# 0.9.1: a program that still runs on this computer keeps writing, however long it slept. Only the
# silent row of another computer is free, so the row names one.
_STALE = text(
    "UPDATE writer_leases SET heartbeat_at = '2020-01-01T00:00:00+00:00', "
    "holder = 'another-computer' || substr(holder, instr(holder, ':'))"
)


def test_a_server_takes_writing_from_this_window_and_does_not_answer(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch, writing=True)
    assert beside.shown()["banner"] is None
    beside.answers = False
    with beside.other_engine.begin() as connection:  # the PC slept: this window's lease is stale
        connection.execute(_STALE)
    beside.server = beside.start_server()
    beside.local.renew()
    beside.quiet_write()
    assert beside.check()["banner"] is not None


def test_a_server_takes_writing_from_this_window_and_answers(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Beside(qtbot, tmp_path, monkeypatch, writing=True)
    with beside.other_engine.begin() as connection:
        connection.execute(_STALE)
    beside.server = beside.start_server()
    beside.local.renew()
    beside.quiet_write()
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL


def test_a_server_takes_writing_back_from_this_window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same server wrote before: both slept, this window wrote for a while, then it again."""

    beside = _Beside(qtbot, tmp_path, monkeypatch)
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL
    with beside.other_engine.begin() as connection:
        connection.execute(_STALE)
    assert beside.local.acquire()
    qtbot.waitUntil(lambda: beside.window.database_writer_state == "ready", timeout=8_000)
    beside.settle()
    assert beside.shown()["banner"] is None
    with beside.other_engine.begin() as connection:
        connection.execute(_STALE)
    assert beside.server.acquire()
    beside.local.renew()
    beside.quiet_write()
    assert beside.check()["banner"][0] == SERVER_MODE_LABEL
