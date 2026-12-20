"""Second check of the 0.8.65 Genre explorer: what the plays check does beside a server.

A read-only window beside the automation server asks for the plays'
status every half minute while the Genre explorer is shown, and every three seconds during a
read. That check is background work: it must not replace the window's status line, and a server
that is slow to answer must not hold back what the local plays cache already says.

Synthetic data only; the server is a stand-in and no request leaves the test.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QScrollArea
from tests.ui.desktop_server_stub import DesktopServerStub
from tests.ui.test_v0864_played_fallback_ui import CacheControl
from tests.ui.test_v0864_played_in_ui import _played_item, _section
from tests.ui.test_v0864_played_in_ui import plex_library as plex_library

from beatneat.automation import plex_plays_operations
from beatneat.automation.desktop_server import API_SERVER_KIND, DesktopServer
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.genres_time_section import SECTION_TAB, GenresTimeSection
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

HOLDER = LeaseHolder(API_SERVER_KIND, os.getpid(), "synthetic-host:1:writer")
IDLE = {"configured": True, "reading": False, "reading_elsewhere": False}


class _Server(DesktopServerStub):
    def __init__(self, answer: Mapping[str, Any]) -> None:
        self.answer = answer
        self.calls: list[str] = []

    def call(self, operation: str, _arguments: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(operation)
        return dict(self.answer)


def test_the_idle_plays_check_leaves_the_windows_status_line_alone(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    server = _Server(IDLE)
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_holder", lambda: HOLDER)
    monkeypatch.setattr(DesktopServer, "connect", lambda *_args: server)
    monkeypatch.setattr(plex_plays_operations, "status", lambda _service: dict(IDLE))
    states: list[str] = []
    show = lease.show_database_writer_state
    monkeypatch.setattr(
        lease, "show_database_writer_state", lambda: (states.append("shown"), show())[1]
    )
    control = DesktopPlexPlays(window)
    monkeypatch.setattr(control, "service", lambda: SimpleNamespace())
    window.status_label.setText("12 covers were saved.")
    for _poll in range(3):
        assert control.status()["configured"]
    qtbot.wait(1)
    assert window.status_label.text() == "12 covers were saved."
    assert len(states) <= 1  # the window's writer state (menus, banners, Review) is not redrawn


def test_a_slow_server_does_not_hold_back_played_in(
    qtbot: Any, tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = CacheControl(tmp_path / "cache")
    entered, release = Event(), Event()

    class Slow(_Server):
        def call(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
            entered.set()
            assert release.wait(20)
            return super().call(operation, arguments)

    server = Slow(local.status())
    monkeypatch.setattr(plex_plays_operations, "status", lambda _service: local.status())
    control = DesktopPlexPlays(
        SimpleNamespace(
            writer_lease_controller=SimpleNamespace(
                tool_server_holder=lambda: HOLDER,
                connect_tool_server=lambda *, expected_holder: server,
            )
        )
    )
    monkeypatch.setattr(control, "service", lambda: SimpleNamespace())
    plex_library.plays_control = control
    release.set()
    section = _section(qtbot, plex_library)
    release.clear()
    entered.clear()
    section._played_problem = None  # as when the explorer opens: the first check has not answered
    section._background = lambda: True  # type: ignore[method-assign]
    try:
        section.check_plays()
        # The local cache says at once that the plays have dates (nothing is being read).
        qtbot.waitUntil(lambda: _played_item(section).isEnabled(), timeout=4_000)
        assert section._played_problem is not None
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=12_000)


AGAIN = {"schedule": "monthly", "last": None, "paused": False, "next_night": "2026-12-20"}
SERVER_READS = {
    **IDLE,
    "reading": True,
    "reading_on_server": True,
    "progress": {"again": True, "tracks": 123_456},
    "read_all_again": AGAIN,
    "accounts": [],
}


class _Reading(DesktopPlexPlays):
    """The status the window gets while the automation server reads all plays again."""

    def status(self) -> Mapping[str, Any]:
        return SERVER_READS


def test_pause_and_cancel_are_on_screen_in_the_smallest_window(qtbot: Any, tmp_path: Path) -> None:
    register_bundled_fonts()
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.__dict__["_plex_plays_control"] = _Reading(window)
    window.resize(window.minimumSize())
    window.show()
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    window.analytics_workspace.show_tab(SECTION_TAB)
    section = window.findChild(GenresTimeSection)
    assert section is not None
    section.show_view("played")
    qtbot.wait(50)
    view = section._owned_view()
    assert view is not None and view.pause_button.isVisible() and view.cancel_button.isVisible()
    area = view.parentWidget()
    while area is not None and not isinstance(area, QScrollArea):
        area = area.parentWidget()
    assert area is not None
    shown = area.viewport()
    edges = {
        button.text(): button.mapTo(shown, button.rect().topRight()).x()
        for button in (view.pause_button, view.cancel_button)
    }
    print(
        f"window {window.width()} section {section.width()} pane {shown.width()}x{shown.height()} "
        f"controls {view.controls.width()}x{view.controls.height()} right edges {edges}"
    )
    # The buttons that control the read are in sight, and their row leaves room for the chart.
    assert max(edges.values()) <= shown.width(), edges
    assert view.controls.height() <= shown.height() / 3
