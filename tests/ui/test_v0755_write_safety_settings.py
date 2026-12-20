"""0.7.55: Safety > Rehearse tag writes and Isolate a refused class; Library > Approve values
without research."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


def test_the_v0755_settings_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    safety = window.settings_controls.write_safety_settings
    values = window.settings_controls.reviewer_values_settings

    assert safety.rehearse.objectName() == "rehearseTagWritesCheckBox"
    assert safety.isolate_class.objectName() == "isolateFailureClassCheckBox"
    assert values.without_research.objectName() == "approveValuesWithoutResearchCheckBox"
    assert safety.rehearse.isChecked()
    assert safety.isolate_class.isChecked()
    assert values.without_research.isChecked()
    assert values.import_blank_cells.currentData() == "keep"
    assert safety.rehearse.toolTip() and values.without_research.toolTip()

    safety.rehearse.setChecked(False)
    safety.isolate_class.setChecked(False)
    values.without_research.setChecked(False)
    values.import_blank_cells.setCurrentIndex(values.import_blank_cells.findData("clear"))
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.rehearse_tag_writes is False
    assert settings.isolate_failure_class is False
    assert settings.approve_values_without_research is False
    assert settings.tag_import_blank_cells == "clear"

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert not reloaded.settings_controls.write_safety_settings.rehearse.isChecked()
    assert not reloaded.settings_controls.write_safety_settings.isolate_class.isChecked()
    assert not reloaded.settings_controls.reviewer_values_settings.without_research.isChecked()
    assert reloaded.settings_controls.reviewer_values_settings.import_blank_cells.currentData() == (
        "clear"
    )
