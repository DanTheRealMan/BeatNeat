"""Desktop for 0.7.78: Research beside writes and Run retention in Settings > Integrations, below
Automation access, saved, reloaded, with their reference rows, informationals and search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import V0778A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS


def _form_row(widget: Any) -> tuple[QFormLayout, str | None, int] | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            row, _role = layout.getWidgetPosition(widget)
            return layout, label.text() if isinstance(label, QLabel) else None, row
        parent = parent.parentWidget()
    return None


def test_the_settings_have_references_and_details() -> None:
    assert set(V0778A_PROFILE_FIELDS) == {
        "research_lane_concurrent",
        "operation_run_retention_days",
    }
    for field, control, label in (
        ("research_lane_concurrent", "researchLaneConcurrentCheckBox", "Research beside writes"),
        ("operation_run_retention_days", "operationRunRetentionDaysSpinBox", "Run retention"),
    ):
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (
            "integrations",
            control,
            label,
        )
        assert field in SETTING_DETAILS


def test_the_rows_follow_automation_access_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.operation_run_settings
    defaults = UserSettings()
    assert group.research_lane.isChecked() is defaults.research_lane_concurrent is True
    assert group.retention_days.value() == defaults.operation_run_retention_days == 30
    assert group.retention_days.minimum() == 1 and group.retention_days.maximum() == 3650
    access = _form_row(window.settings_controls.automation_access_settings.client_retry_seconds)
    lane = _form_row(group.research_lane)
    retention = _form_row(group.retention_days)
    assert access is not None and lane is not None and retention is not None
    assert lane[1] == "Research beside writes" and retention[1] == "Run retention"
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(
        window,
        "automation_client_retry_seconds",
        "research_lane_concurrent",
        "operation_run_retention_days",
    )
    assert group.research_lane.accessibleName() and group.retention_days.accessibleName()

    group.research_lane.setChecked(False)
    group.retention_days.setValue(90)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.research_lane_concurrent is False
    assert saved.operation_run_retention_days == 90
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.operation_run_settings.research_lane.isChecked() is False
    assert reloaded.settings_controls.operation_run_settings.retention_days.value() == 90


def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    for query, label in (
        ("research beside", "Research beside writes"),
        ("operation run", "Run retention"),
    ):
        search.setText(query)
        entries = [results.item(index).text() for index in range(results.count())]
        assert any(entry.endswith(label) for entry in entries), (query, entries)
