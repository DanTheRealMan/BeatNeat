"""New libraries and playlists offer the same setup actions as the rest of BeatNeat."""

from contextlib import closing

import pytest
from PySide6.QtCore import Qt
from tests.unit.automation.test_changed_files import song

from beatneat.automation.service import AutomationService
from beatneat.platform_paths import AppPaths
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def guest(qtbot, tmp_path, monkeypatch):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    with closing(AutomationService.open(paths)) as service:
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        yield window, service
        window.close()


def test_empty_comparison_uses_home_folder_action_until_there_is_music(guest, qtbot, monkeypatch):
    window, service = guest
    chosen = []
    monkeypatch.setattr(window.scan_controller, "choose_folder", lambda: chosen.append(True))
    window.tools_wiring.open_tool("changed_files")
    form = window._changed_files_page.form
    qtbot.waitUntil(lambda: bool(form._preview), timeout=15_000)
    assert form.totals.text() == "Add your music folder first."
    assert form.add_folder.isVisible() and form.add_folder.text() == "Add folder"
    assert not form.remember.isEnabled() and not form.compare.isEnabled()
    form.speed.setCurrentIndex(1)
    assert form.totals.text() == "Add your music folder first."
    qtbot.keyClick(form.add_folder, Qt.Key.Key_Space)
    assert chosen == [True]
    assert window.navigation.currentRow() == Workspace.LIBRARY
    (service.paths.data_dir / "Music").mkdir()
    song(service)
    window.tools_wiring.open_tool("changed_files")
    qtbot.waitUntil(form.remember.isEnabled, timeout=15_000)
    assert "1 file" in form.totals.text()
    assert form.add_folder.isHidden()


def test_playlist_setup_replaces_the_builder_and_opens_the_plex_setting(guest, qtbot, monkeypatch):
    window, _ = guest
    fields = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", fields.append)
    window.tools_wiring.open_plex_playlists()
    page = window.tools_wiring._playlists_dialog
    qtbot.waitUntil(lambda: page.available and page._needs_setup, timeout=15_000)
    assert page.outcome.isHidden()
    assert page.setup_panel.isVisible() and page.setup_button.isVisible()
    assert not page.builder.isVisible()
    qtbot.keyClick(page.setup_button, Qt.Key.Key_Space)
    page.setup_file_button.click()
    assert fields == ["plex_enabled", "media_server_navidrome"]
    page._fill_lists({"recipes": [], "targets": [], "changes": []})
    page._refresh_page()
    assert page.setup_panel.isHidden() and page.builder.isVisible()
    page._failed("list", "Another problem")
    assert page.outcome.message_label.text() == "Another problem"
