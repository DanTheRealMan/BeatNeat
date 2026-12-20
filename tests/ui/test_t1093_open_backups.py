"""A desktop request is navigation only, delivered on the UI thread."""

from __future__ import annotations

from threading import current_thread, main_thread
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QWidget


@pytest.fixture
def private_session(monkeypatch):
    from beatneat import tray_runtime

    name = uuid4().hex
    monkeypatch.setattr(tray_runtime, "_session", lambda: name)
    monkeypatch.setattr(tray_runtime, "installation_id", lambda _: "d" * 64)
    return Mock()


@pytest.mark.allow_unix_ipc
@pytest.mark.parametrize("modal", [True, False])
def test_existing_window_comes_forward_and_preserves_an_unsaved_dialog(
    qtbot, qapp, monkeypatch, private_session, modal
):
    from beatneat import desktop_pages
    from beatneat.ui.desktop_pages import watch_pages

    guard = private_session
    opened = []

    class Window(QWidget):
        def _open_documented_setting(self, tab, control):
            assert current_thread() is main_thread()
            opened.append((tab, control))

    window = Window()
    qtbot.addWidget(window)
    window.showMinimized()
    raised = Mock()
    monkeypatch.setattr(window, "activateWindow", raised)

    def request():
        with desktop_pages.listen(guard, backups=True) as start:
            assert not start

    with desktop_pages.listen(guard, backups=False), watch_pages(window):
        request()
        qtbot.waitUntil(lambda: len(opened) == 1)
        assert not window.isMinimized()
        assert raised.called
        assert opened == [("appearance_diagnostics", "databaseBackupButton")]
        dialog = QDialog(window)
        edit = QLineEdit(dialog)
        if modal:
            dialog.open()
        else:
            dialog.show()
            # The status panel in another process has the foreground.
            monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
        edit.insert("unfinished")
        request()
        request()
        qapp.processEvents()
        assert dialog.isVisible() and edit.text() == "unfinished" and edit.isModified()
        assert len(opened) == 1
        dialog.reject()
        qtbot.waitUntil(lambda: len(opened) == 2)
        assert opened[1] == opened[0]
        request()
    qapp.processEvents()
    assert len(opened) == 2


def test_first_request_finds_the_real_button_in_lazy_settings_without_clicking(
    qtbot, monkeypatch, tmp_path, private_session
):
    from beatneat import desktop_pages
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.desktop_pages import watch_pages
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.maintenance_controller import MaintenanceController
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.window_banners import WindowBanners

    monkeypatch.setattr(WindowBanners, "_read_provider_credentials", lambda _: {})
    backup = Mock()
    monkeypatch.setattr(MaintenanceController, "_create_database_backup", backup)
    factory = create_session_factory(create_database(tmp_path / "synthetic.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    with desktop_pages.listen(private_session, backups=True), watch_pages(window):
        qtbot.waitUntil(lambda: window.current_workspace() == Workspace.SETTINGS)
        assert window.settings_workspace.current_group() == "updates"
        assert window.settings_controls.database_backup_button.isVisible()
        backup.assert_not_called()
    window.close()
