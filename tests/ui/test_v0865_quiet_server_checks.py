"""0.8.65: a background check of the automation server is silent.

Timers and view switches connect to the server that holds writing (the Genre explorer's plays
check, the automatic check-up, each track menu that opens). Unless the connection really changed,
that never touches the window's status line, its writer state, the banners or Review's buttons.

The server is a stand-in and no request leaves the test.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.desktop_server_stub import DesktopServerStub

from beatneat.automation import plex_plays_operations
from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.main_window import MainWindow
from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

HOLDER = LeaseHolder(API_SERVER_KIND, os.getpid(), "synthetic-host:1:writer")
SAVED = "12 covers were saved."
READING = {
    "configured": True,
    "reading": False,
    "reading_elsewhere": True,
    "reader_process_id": HOLDER.process_id,
}


class _Server(DesktopServerStub):
    def __init__(self) -> None:
        self.up = True

    def connect(self, *_args: object) -> _Server:
        if not self.up:
            raise DesktopServerUnavailable("The automation server did not answer.")
        return self

    def call(self, _operation: str, _arguments: Mapping[str, Any]) -> dict[str, Any]:
        return {**READING, "reading": True, "reading_elsewhere": False}


class _Window:
    """A window beside the server, counting what its writer state redraws."""

    def __init__(self, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.qtbot = qtbot
        self.window = MainWindow(
            create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
        )
        qtbot.addWidget(self.window)
        self.server = _Server()
        self.lease = self.window.writer_lease_controller
        monkeypatch.setattr(self.lease, "tool_server_holder", lambda: HOLDER)
        monkeypatch.setattr(DesktopServer, "connect", self.server.connect)
        monkeypatch.setattr(plex_plays_operations, "status", lambda _service: dict(READING))
        self.drawn: list[str] = []
        show = self.lease.show_database_writer_state
        monkeypatch.setattr(
            self.lease,
            "show_database_writer_state",
            lambda: (self.drawn.append("state"), show())[1],
        )
        for owner, name in (
            (self.window.banners, "follow_writer"),
            (self.window.review_selection_controller, "update_review_decision_actions"),
        ):
            monkeypatch.setattr(owner, name, self._counted(name, getattr(owner, name)))
        self.window.status_label.setText(SAVED)

    def _counted(self, name: str, original: Any) -> Any:
        def counted(*args: Any, **kwargs: Any) -> Any:
            self.drawn.append(name)
            return original(*args, **kwargs)

        return counted

    def settle(self) -> list[str]:
        self.qtbot.wait(1)
        drawn, self.drawn[:] = list(self.drawn), []
        return drawn


def test_an_unchanged_connection_draws_nothing_and_a_change_draws_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Window(qtbot, tmp_path, monkeypatch)
    control = DesktopPlexPlays(beside.window)
    monkeypatch.setattr(control, "service", SimpleNamespace)

    def check() -> list[str]:
        for _poll in range(3):
            control.status()
        return beside.settle()

    # Found: the window learns it once, then the same answer says nothing more.
    assert control.status()["reading_on_server"]
    assert beside.settle().count("state") == 1 and beside.lease.tool_server_connected()
    assert check() == []
    # Lost: once. Still lost: nothing. Back: once.
    beside.server.up = False
    assert check().count("state") == 1 and not beside.lease.tool_server_connected()
    assert check() == []
    beside.server.up = True
    assert check().count("state") == 1 and beside.lease.tool_server_connected()
    assert check() == []
    assert beside.window.status_label.text() == SAVED


def test_the_connection_made_at_the_start_still_says_so_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    beside = _Window(qtbot, tmp_path, monkeypatch)
    lease = beside.lease
    lease.probe_tool_server()
    qtbot.waitUntil(lambda: beside.window.status_label.text() == SERVER_MODE_LABEL, timeout=8_000)
    assert beside.settle().count("state") == 1
    # A track menu asks again each time it opens.
    beside.window.status_label.setText(SAVED)
    lease.probe_tool_server()
    qtbot.waitUntil(lambda: not lease._tool_server_probe.busy, timeout=8_000)
    assert beside.settle() == [] and beside.window.status_label.text() == SAVED
