"""Graphical bootstrap and live setup screens without real machine changes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from tests.installer_fixtures import make_session

from beatneat.installer.bootstrap_qt import graphical_session_available, launch_graphical
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import Manifest
from beatneat.installer.logs import OperationLog
from beatneat.installer.progress import InstallControl
from beatneat.installer.setup_qt import apply_setup_theme
from beatneat.installer.setup_qt_runtime import DoneWindow, ManageWindow, ProgressWindow


def test_platform_gate_keeps_headless_and_offscreen_sessions_in_the_terminal() -> None:
    assert graphical_session_available("win32", {})
    assert graphical_session_available("darwin", {})
    assert not graphical_session_available("linux", {})
    assert graphical_session_available("linux", {"WAYLAND_DISPLAY": "wayland-0"})
    assert not graphical_session_available("linux", {"QT_QPA_PLATFORM": "offscreen"})


def test_setup_window_falls_back_when_a_scratch_directory_is_unavailable(
    make_env: Callable[[], InstallerEnvironment],
    tmp_path: Path,
) -> None:
    session = make_session(make_env())
    missing_temp = tmp_path / "unavailable"
    env = replace(session.env, locations=replace(session.env.locations, temp=missing_temp))
    assert launch_graphical(env, session.layout, tmp_path, [], session.console) is None
    assert not session.layout.root.exists()


def test_setup_menus_do_not_offer_a_desktop_that_was_not_installed(
    qtbot: Any, make_env: Callable[[], InstallerEnvironment]
) -> None:
    session = make_session(make_env())
    session.log.operation = "install"
    session.results["open_desktop"] = False
    done = DoneWindow(session, "", 0, 0.0)
    qtbot.addWidget(done)
    manifest = Manifest(root=str(session.layout.root), python="python", options={"desktop": False})
    manage = ManageWindow(session, manifest)
    qtbot.addWidget(manage)
    for window in (done, manage):
        assert "Open BeatNeat" not in [button.text() for button in window.findChildren(QPushButton)]


def test_qt_pause_and_stop_reach_the_shared_transaction_control(
    qtbot: Any,
    qapp: QApplication,
    make_env: Callable[[], InstallerEnvironment],
) -> None:
    previous = qapp.styleSheet()
    apply_setup_theme(qapp, "midnight")
    session = make_session(make_env())
    control = InstallControl()
    control.prepare([("Copy", 1), ("Check", 1)])
    control.begin(0)
    window = ProgressWindow(control, OperationLog("synthetic"), session)
    qtbot.addWidget(window)
    window.show()
    pause = window.findChild(QPushButton, "setupPause")
    stop = window.findChild(QPushButton, "setupStop")
    assert pause is not None and stop is not None
    pause.click()
    assert control.snapshot().state == "pause-requested"
    stop.click()
    assert control.snapshot().state == "stop-requested"
    assert window._headline.text() == "Stopping after the current step"
    assert not session.layout.root.exists()
    control.finish("rolled-back")
    window.close()
    qapp.setStyleSheet(previous)


def test_confirm_color_comes_from_explicit_write_scope(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    from beatneat.installer.setup_qt_runtime import _GuiCalls, _GuiConsole

    observed: list[tuple[bool, bool]] = []

    def inspect_dialog(dialog: QDialog) -> int:
        accept = next(
            button for button in dialog.findChildren(QPushButton) if button.text() == "Confirm"
        )
        observed.append(
            (bool(accept.property("setupWrite")), bool(accept.property("setupPrimary")))
        )
        return QDialog.DialogCode.Rejected.value

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)
    calls = _GuiCalls()
    monkeypatch.setattr(calls, "call", lambda callback: callback())
    console = _GuiConsole(calls)
    assert not console.confirm("Restore that backup and roll back?", False, writes=True)
    assert not console.confirm("Update to a new display label?", False, writes=False)
    assert observed == [(True, False), (False, True)]
