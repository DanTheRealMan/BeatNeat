"""Settings > Safety > Maximum tracks per tag edit offers larger sizes and Unlimited; the choice
saves, reloads and travels in a settings profile."""

from __future__ import annotations

import json
from pathlib import Path

from beatneat.application.settings_profile import PROFILE_SCHEMA, SettingsProfileService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_safety_settings import TAG_EDITOR_BATCH_CHOICES, WriteSafetySettingsGroup


def test_the_choices_go_up_to_unlimited_and_keep_another_saved_number(qtbot: object) -> None:
    assert [size for _label, size in TAG_EDITOR_BATCH_CHOICES] == [50, 100, 256, 500, 1_000, None]
    group = WriteSafetySettingsGroup(UserSettings())
    combo = group.tag_editor_batch_size
    assert combo.objectName() == "tagEditorBatchSizeComboBox"
    assert combo.currentData() == 50
    assert combo.itemText(combo.count() - 1) == "Unlimited"
    assert group.values()["tag_editor_batch_size"] == 50

    custom = WriteSafetySettingsGroup(UserSettings(tag_editor_batch_size=37))
    assert custom.tag_editor_batch_size.currentText() == "37 tracks · current"
    assert custom.values()["tag_editor_batch_size"] == 37
    custom.set_values(UserSettings(tag_editor_batch_size=None))
    assert custom.values()["tag_editor_batch_size"] is None


def test_unlimited_saves_reloads_and_round_trips_a_profile(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    combo = window.settings_controls.write_safety_settings.tag_editor_batch_size
    combo.setCurrentIndex(combo.findData(None))
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.tag_editor_batch_size is None

    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    for size in (None, 1_000):
        service.export(UserSettings(tag_editor_batch_size=size), path, replace_existing=True)
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["schema"] == PROFILE_SCHEMA
        assert document["settings"]["tag_editor_batch_size"] == size
        imported = service.preview_import(path, UserSettings()).settings
        assert imported.tag_editor_batch_size == size


def test_name_overwrite_is_off_by_default_and_saves_from_settings(
    qtbot: object, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    box = window.settings_controls.write_safety_settings.tag_names_allow_overwrite
    assert not box.isChecked()
    box.setChecked(True)
    window.save_settings()
    with session_factory() as session:
        assert UserSettingsRepository(session).load().tag_names_allow_overwrite is True
