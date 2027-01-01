"""Settings shortcuts store only keys. A profile reset is still an ordinary edit."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QSpinBox

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    result = MainWindow(
        create_session_factory(create_database(tmp_path / "lists.sqlite3")),
        user_settings=UserSettings(backup_retention_days=55),
        defer_startup_work=True,
    )
    qtbot.addWidget(result)
    result.settings_change_tracker.refresh()
    return result


def test_count_compares_saved_profile_and_pending_then_resets_only_one(window: MainWindow) -> None:
    workspace = window.settings_workspace
    retention = workspace.open_field("backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(61)
    workspace.open_field("tag_editor_enabled").click()
    window.settings_change_tracker.refresh()
    workspace.profile_change_count.click()
    dialog = workspace.setting_list
    dialog.search.setText("retention")
    assert dialog.table.rowCount() == 1
    assert [dialog.table.item(0, i).text() for i in (1, 2, 3)] == ["55", "30", "61"]
    dialog.reset_button.click()
    assert retention.value() == 30
    assert window._user_settings.backup_retention_days == 55
    assert window.settings_form.settings_from_controls().tag_editor_enabled
    assert dialog.table.rowCount() == 0
    assert not dialog.reset_button.isEnabled()
    dialog.close()
    workspace.discard_button.click()
    assert retention.value() == 55


def test_pins_survive_without_opening_the_editor_or_changing_a_profile(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace.pins_button.click()
    dialog = workspace.setting_list
    dialog.search.setText("Preview the first 50")
    assert dialog.table.rowCount() == 1
    dialog.pin_button.click()
    assert window._load_settings_pins() == ("tools_write_pilot_first",)
    assert workspace.find_control("toolsWritePilotFirstCheckBox", build=False) is None
    assert not workspace.pending_changes
    dialog.close()
    workspace.pins_button.click()
    assert dialog.table.rowCount() == 1
    dialog.open_button.click()
    assert workspace.current_group() == "automation"
    workspace.pins_button.click()
    dialog.pin_button.click()
    assert not window._load_settings_pins()
    assert window.settings_form.settings_from_controls() == window._user_settings


def test_read_only_comparison_can_open_but_not_reset_or_pin(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace.set_read_only(True)
    workspace.profile_change_count.click()
    dialog = workspace.setting_list
    assert dialog.table.rowCount() == 1
    assert not dialog.pin_button.isEnabled()
    assert not dialog.reset_button.isEnabled()
    assert dialog.open_button.isEnabled()
    assert not window._load_settings_pins()


def test_opening_a_pin_uses_incremental_category_navigation(window: MainWindow, qtbot: Any) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    assert workspace.toggle_pin("tag_editor_custom_fields")
    workspace.pins_button.click()
    workspace.setting_list.open_button.click()
    assert workspace.current_group() == "names"
    assert workspace._pending_search is not None
    qtbot.waitUntil(lambda: workspace._pending_search is None, timeout=30000)
    assert window.focusWidget() is workspace.find_control("tagEditorCustomFieldsEdit", build=False)


def test_ignored_pins_cannot_select_an_unknown_or_retired_control(window: MainWindow) -> None:
    with window._session_factory.begin() as session:
        session.add(
            AppSettingModel(
                key="ui-settings-pins-v1",
                updated_at=datetime.now(UTC),
                value='["missing", null, [], "tag_editor_enabled", "tag_editor_enabled", '
                '"mood_analysis_enabled"]',
            )
        )
    assert window._load_settings_pins() == ("tag_editor_enabled",)
    assert not window.settings_workspace.toggle_pin("missing")
    assert not window.settings_workspace.toggle_pin("mood_analysis_enabled")
