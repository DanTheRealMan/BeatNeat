"""Desktop verification with the same deferred reads as a normal start."""

import json
import threading
from datetime import UTC, datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QLabel
from test_v0834a_library_selection import _insert_tracks

from beatneat.application.named_settings_profiles import NamedSettingsProfiles
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.domain.analytics import AnalyticsFacet, AnalyticsFilters, AnalyticsSlice
from beatneat.ui import inventory_table_model, main_window
from beatneat.ui.named_profiles_controller import SavedProfilesDialog
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_banners import Banner, BannerSpec


def test_newer_profile_keeps_settings_and_explains_what_to_do(qtbot, tmp_path, monkeypatch):
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1)
    window = main_window.MainWindow(factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    before = window._user_settings
    profile = tmp_path / "Settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), profile)
    document = json.loads(profile.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v999"
    profile.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(profile), ""))
    window.settings_form._import_settings_profile()
    message = window.settings_controls.settings_profile_status.text()
    assert "newer BeatNeat" in message and "Nothing was changed" in message
    assert "update BeatNeat" in message
    assert window._user_settings == before
    with factory() as session:
        assert UserSettingsRepository(session).read() == before


def test_paths_in_both_parts_can_be_copied_by_keyboard(qtbot):
    banner = Banner(BannerSpec("folders", "warning", "Folders", "Music"))
    qtbot.addWidget(banner)
    for label in (banner.text_label, banner.more_label):
        assert label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard
        assert label.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_settings_names_a_careful_choice_and_a_saved_list(qtbot, tmp_path):
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1)
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=USER_SETTINGS_KEY,
                updated_at=datetime.now(UTC),
                value='{"sqlite_auto_update": 1, "intake_folders": [7]}',
            )
        )
    with factory.begin() as session:
        repo = UserSettingsRepository(session)
        before = repo.read()
        repo.save_changes(
            before, before.model_copy(update={"intake_folders": [str(tmp_path / "In")]})
        )
        settings = repo.read()
    window = main_window.MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    area = window.settings_workspace
    for field, expected in (("sqlite_auto_update", "careful"), ("intake_folders", "kept")):
        area.open_field(field)
        assert any(
            expected in line.text() and not line.isHidden()
            for line in area.findChildren(QLabel, "settingsUnreadChoice")
        )


def test_settings_can_choose_an_empty_mirror_and_keep_a_careful_value(qtbot, tmp_path):
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1)
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=USER_SETTINGS_KEY,
                updated_at=datetime.now(UTC),
                value='{"musicbrainz_mirror_url":7,"musicbrainz_enabled":true,"move_folder_rest":7}',
            )
        )
        settings = UserSettingsRepository(session).read()
    window = main_window.MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    area = window.settings_workspace
    area.open_field("musicbrainz_enabled")
    window.settings_controls.musicbrainz_enabled_setting.click()
    window.save_settings()
    with factory() as session:
        repo = UserSettingsRepository(session)
        assert repo.read().musicbrainz_enabled
        assert repo.read().musicbrainz_mirror_url is None
        assert repo.unread().names == ("move_folder_rest",)
    area.open_field("move_folder_rest")
    switch = area._form_editors["move_folder_rest"][1]
    switch.click()
    switch.click()
    window.save_settings()
    with factory() as session:
        assert UserSettingsRepository(session).unread() is None
    assert area._unread_rows["move_folder_rest"].isHidden()


@pytest.mark.parametrize("way", ["import", "saved profile", "starting profile", "reset"])
def test_a_profile_leaves_musicbrainz_off_while_the_mirror_is_unread(
    qtbot, tmp_path, monkeypatch, way
):
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1)
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=USER_SETTINGS_KEY,
                updated_at=datetime.now(UTC),
                value='{"online_lookup_enabled":true,"musicbrainz_mirror_url":7}',
            )
        )
        settings = UserSettingsRepository(session).read()
    window = main_window.MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    form = window.settings_form
    if way == "import":
        profile = tmp_path / "Mine.json"
        SettingsProfileService().export(UserSettings(theme="light"), profile)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(profile), ""))
        form._import_settings_profile()
    elif way == "saved profile":
        NamedSettingsProfiles(factory).save("Mine", UserSettings(theme="light"))
        window.show()
        window.settings_workspace.saved_profiles_button.click()
        dialog = window.findChild(SavedProfilesDialog, "settingsSavedProfilesDialog")
        qtbot.waitUntil(dialog.load_button.isEnabled, timeout=7_000)
        dialog.load_button.click()
        qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=7_000)
    elif way == "starting profile":
        form.change_settings_profile(settings.settings_starting_profile)
    else:
        form.reset_settings_to_profile(("musicbrainz_enabled",))
    switch = window.settings_controls.musicbrainz_enabled_setting
    status = window.settings_save_status
    assert not switch.isChecked()
    assert "mirror" in status.text() + status.toolTip() + status.accessibleDescription()
    window.save_settings()
    with factory() as session:
        repo = UserSettingsRepository(session)
        assert not repo.read().musicbrainz_enabled
        assert "musicbrainz_mirror_url" in repo.unread().replaced
    # The person's own switch is the choice.
    switch.click()
    window.save_settings()
    with factory() as session:
        assert UserSettingsRepository(session).read().musicbrainz_enabled


def test_the_setup_guide_saves_what_it_uses(qtbot, tmp_path):
    """MusicBrainz chosen there stays on at the next start too."""
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1)
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=USER_SETTINGS_KEY,
                updated_at=datetime.now(UTC),
                value='{"online_lookup_enabled":true,"musicbrainz_mirror_url":7}',
            )
        )
        settings = UserSettingsRepository(session).read()
    window = main_window.MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    chosen = window._user_settings.model_copy(update={"musicbrainz_enabled": True})
    assert window.navigation_controller._persist_setup(chosen)
    with factory() as session:
        saved = UserSettingsRepository(session).read()
    assert saved.musicbrainz_enabled and window._user_settings.musicbrainz_enabled


def test_desktop_genre_reads_use_workers(qtbot, tmp_path, monkeypatch):
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 25)
    ui = threading.get_ident()
    seen = []
    page = inventory_table_model._read_page
    tab = main_window.compute_tab

    def read_page(factory, request):
        result = page(factory, request)
        scope = request.inventory_filter.analytics
        if scope is not None:
            seen.append(("songs", threading.get_ident()))
        return result

    def read_tab(factory, tab_id, *args, **kwargs):
        result = tab(factory, tab_id, *args, **kwargs)
        if tab_id == "genres":
            seen.append(("figures", threading.get_ident()))
        return result

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    monkeypatch.setattr(main_window, "compute_tab", read_tab)
    window = main_window.MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() == 25, timeout=30000)
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    window.analytics_workspace.show_tab("genres")
    qtbot.waitUntil(lambda: any(k == "figures" for k, _ in seen), timeout=30000)
    for name in ("Rock", ""):
        count = len(seen)
        window.library_page.show_library_slice(
            AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet("genre", name))
        )
        qtbot.waitUntil(
            lambda count=count: len(seen) > count and not window.inventory_model.reloading,
            timeout=30000,
        )
    assert [k for k, _ in seen].count("songs") >= 2
    assert all(ident != ui for _, ident in seen)
