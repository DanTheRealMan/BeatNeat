"""0.7.60: Settings > Naming > the renderer's file-name limits and the full-path limit."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_path_limit_settings_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    group = window.settings_controls.path_limit_settings

    assert group.max_characters.objectName() == "filenameMaxCharactersSpinBox"
    assert group.max_bytes.objectName() == "filenameMaxUtf8BytesSpinBox"
    assert group.path_limit.objectName() == "pathLengthLimitComboBox"
    assert (group.max_characters.value(), group.max_bytes.value()) == (180, 255)
    assert (group.max_characters.minimum(), group.max_characters.maximum()) == (32, 255)
    assert (group.max_bytes.minimum(), group.max_bytes.maximum()) == (64, 255)
    assert group.path_limit.currentData() == "auto"
    assert [group.path_limit.itemData(index) for index in range(group.path_limit.count())] == [
        "auto",
        "windows_max_path",
        "long_paths",
    ]
    assert "UTF-8 bytes" in group.max_bytes.toolTip()
    assert all(
        control.accessibleName()
        for control in (group.max_characters, group.max_bytes, group.path_limit)
    )

    group.max_characters.setValue(150)
    group.max_bytes.setValue(200)
    group.path_limit.setCurrentIndex(group.path_limit.findData("windows_max_path"))
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert (settings.filename_max_characters, settings.filename_max_utf8_bytes) == (150, 200)
    assert settings.path_length_limit == "windows_max_path"

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert reloaded.settings_controls.path_limit_settings.max_characters.value() == 150
    assert reloaded.settings_controls.path_limit_settings.max_bytes.value() == 200
    assert (
        reloaded.settings_controls.path_limit_settings.path_limit.currentData()
        == "windows_max_path"
    )
