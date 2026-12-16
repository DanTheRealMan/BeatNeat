"""Desktop: closing the main window stops the shell's Home poll and removes its completion messages
(0.8.5). Before, ``ShellWiring.shutdown`` was never called, so a closed window kept the poll timer
running and every message connected to the application's ``focusChanged`` until its deferred
delete."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.toast import CompletionMessage


def test_closing_the_window_stops_home_polling_and_removes_every_message(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    shell = window.shell
    shell.on_workspace_changed(Workspace.HOME)
    assert shell._home_timer.isActive()

    message = window.toast_host.show_message(CompletionMessage("3 changes applied", "Example"))
    sample = window.toast_host.show_sample("Example: 3 changes applied", "A tour example")
    assert window.toast_host.toasts == (message,)
    assert window.toast_host.sample is sample

    assert window.close()

    assert not shell._home_timer.isActive()
    assert window.toast_host.toasts == ()
    assert window.toast_host.sample is None
    # Dismissed messages have dropped their application focusChanged connection.
    assert message._closed and sample._closed
