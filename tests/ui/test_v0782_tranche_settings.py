"""Desktop for 0.7.82 part A: the tranche jobs' Pilot size and Gate failures in
Settings > Integrations, below Run retention, saved, reloaded, with their reference rows,
informationals and search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.application.settings_profile import V0782A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

_ROWS = (
    ("tranche_pilot_size", "tranchePilotSizeSpinBox", "Tranche pilot"),
    ("tranche_gate_max_failures", "trancheGateMaxFailuresSpinBox", "Tranche gate failures"),
)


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
    assert set(V0782A_PROFILE_FIELDS) == {field for field, _control, _label in _ROWS}
    for field, control, label in _ROWS:
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (
            "integrations",
            control,
            label,
        )
        assert field in SETTING_DETAILS


def test_the_rows_follow_run_retention_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.tranche_settings
    defaults = UserSettings()
    assert group.pilot_size.value() == defaults.tranche_pilot_size == 40
    assert group.gate_failures.value() == defaults.tranche_gate_max_failures == 0
    assert (group.pilot_size.minimum(), group.pilot_size.maximum()) == (0, 256)
    assert (group.gate_failures.minimum(), group.gate_failures.maximum()) == (0, 256)
    retention = _form_row(window.settings_controls.operation_run_settings.retention_days)
    # 0.7.92: Runs a drain paused (operation_runs_resume_after_restart) follows Run retention.
    resume = _form_row(window.settings_controls.operation_run_settings.resume_after_restart)
    # 0.7.93: Unreachable storage wait and Runs paused by an outage follow it.
    outage = _form_row(window.settings_controls.operation_run_settings.resume_after_outage)
    rows = [_form_row(control) for control in (group.pilot_size, group.gate_failures)]
    assert retention is not None and resume is not None and all(row is not None for row in rows)
    assert outage is not None and outage[2] == resume[2] + 2
    assert resume[2] == retention[2] + 1
    assert [row[1] for row in rows if row is not None] == [label for *_rest, label in _ROWS]
    # 0.8.60: the Tranches sub-group's heading row sits between the runs and the tranche rows.
    assert [row[2] for row in rows if row is not None] == [outage[2] + 2, outage[2] + 3]
    assert all(control.accessibleName() for control in (group.pilot_size, group.gate_failures))

    group.pilot_size.setValue(12)
    group.gate_failures.setValue(2)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (saved.tranche_pilot_size, saved.tranche_gate_max_failures) == (12, 2)
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.tranche_settings.values() == {
        "tranche_pilot_size": 12,
        "tranche_gate_max_failures": 2,
    }


def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    for query, label in (
        ("tranche pilot", "Tranche pilot"),
        ("gate failures", "Tranche gate failures"),
    ):
        search.setText(query)
        entries = [results.item(index).text() for index in range(results.count())]
        assert any(entry.endswith(label) for entry in entries), (query, entries)
