"""0.9.13: a tool page that isn't in view answers nothing while another one opens.

A plain stack of pages asks every page in it for the height that follows its width, shown or not,
each time that anything in the shown page changes. Tools keeps each page it opened."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_action_bar import ToolActionBar
from beatneat.ui.wrapping_row import WrappingRowLayout


def _settle() -> None:
    for _ in range(4):
        QApplication.processEvents()


@pytest.mark.parametrize("opened", ["tempo_key", "plex_artists"])
def test_a_hidden_tool_page_is_not_measured(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: str
) -> None:
    # Before the window: Qt remembers what a row answered with first.
    asked: list[QWidget] = []
    real = WrappingRowLayout.heightForWidth

    def counted(self: WrappingRowLayout, width: int) -> int:
        if (host := self.parentWidget()) is not None:
            asked.append(host)
        return real(self, width)

    monkeypatch.setattr(WrappingRowLayout, "heightForWidth", counted)
    window = _window(qtbot, tmp_path)
    window.resize(1366, 900)
    window.show()
    window.navigation_controller.go_to_workspace(Workspace.TOOLS)
    tools = window.tools_workspace
    for key in ("sound_workshop", "playlists", "mood", opened, "comment_frames"):
        window.navigation_controller.go_to_workspace(Workspace.TOOLS)
        tools.open_tool(key)
        _settle()

    asked.clear()
    window.navigation_controller.go_to_workspace(Workspace.TOOLS)
    tools.open_tool(opened)
    _settle()
    shown = tools.pages.currentWidget()
    bars = [bar.buttons for bar in window.findChildren(ToolActionBar)]
    hidden = [bar for bar in bars if not shown.isAncestorOf(bar)]
    assert len(hidden) >= 3, "the other pages are still there"
    assert shown.isVisible()
    # Its own size once, no more: with a plain stack it was ten times and more.
    assert len([host for host in asked if host in hidden]) <= len(hidden)
