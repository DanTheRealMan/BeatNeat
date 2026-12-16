"""Desktop for 0.7.93: the storage-outage settings (Settings >
Integrations, below Runs a drain paused): saved, reloaded, in the settings reference with their
informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0792_PROFILE_FIELDS, V0793_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {
        "source_outage_wait_seconds",
        "operation_runs_resume_after_outage",
    } == V0793_PROFILE_FIELDS
    assert not V0793_PROFILE_FIELDS & V0792_PROFILE_FIELDS
    for field in V0793_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == "integrations"
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert "WinError 1231" in details.example or "M:" in details.example
        assert EXAMPLE_HEADING in details_html(reference, details)
    assert SETTING_DETAILS["operation_runs_resume_after_outage"].option_values() == {
        "automatic",
        "manual",
    }


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    wait = window.findChild(QSpinBox, "sourceOutageWaitSecondsSpinBox")
    resume = window.findChild(QComboBox, "operationRunsResumeAfterOutageComboBox")
    restart = window.findChild(QComboBox, "operationRunsResumeAfterRestartComboBox")
    assert wait is not None and resume is not None and restart is not None
    assert wait.value() == UserSettings().source_outage_wait_seconds == 120
    assert (wait.minimum(), wait.maximum()) == (0, 1800)
    assert resume.currentData() == "automatic"
    previous = _form_row(restart)
    for control, field in (
        (wait, "source_outage_wait_seconds"),
        (resume, "operation_runs_resume_after_outage"),
    ):
        placed = _form_row(control)
        assert previous is not None and placed is not None
        assert placed[1] == SETTINGS_BY_FIELD[field].label
        assert_placed(window, field)
        previous = placed
    wait.setValue(300)
    resume.setCurrentIndex(resume.findData("manual"))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.source_outage_wait_seconds == 300
    assert saved.operation_runs_resume_after_outage == "manual"
    reloaded, _factory = _window(qtbot, tmp_path)
    values = reloaded.settings_controls.operation_run_settings.values()
    assert values["source_outage_wait_seconds"] == 300
    assert values["operation_runs_resume_after_outage"] == "manual"


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "WinError 1231",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Unreachable storage wait",
        ),
        (
            "source_unreachable",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Unreachable storage wait",
        ),
        ("outage", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Runs paused by an outage"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]


def test_the_recovery_usage_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    """0.7.93 (F1): Settings > Safety, below the recovery limits; machine-local."""

    from beatneat.application.settings_profile import V0793_MACHINE_LOCAL_FIELDS

    window, session_factory = _window(qtbot, tmp_path)
    check = window.findChild(QComboBox, "recoveryUsageCheckComboBox")
    refresh = window.findChild(QSpinBox, "recoveryUsageRefreshMinutesSpinBox")
    headroom = window.findChild(QSpinBox, "recoveryUsageHeadroomPercentSpinBox")
    assert check is not None and refresh is not None and headroom is not None
    assert check.currentData() == "background_refresh"
    assert (refresh.value(), headroom.value()) == (15, 10)
    assert (refresh.minimum(), refresh.maximum()) == (1, 120)
    assert (headroom.minimum(), headroom.maximum()) == (1, 50)
    for control, field in (
        (check, "recovery_usage_check"),
        (refresh, "recovery_usage_refresh_minutes"),
        (headroom, "recovery_usage_headroom_percent"),
    ):
        placed = _form_row(control)
        assert placed is not None and placed[1] == SETTINGS_BY_FIELD[field].label
        assert SETTINGS_BY_FIELD[field].tab == "safety"
        assert SETTINGS_BY_FIELD[field].governs.strip()
        assert len(SETTING_DETAILS[field].example) >= 120
        assert field in V0793_MACHINE_LOCAL_FIELDS
    check.setCurrentIndex(check.findData("walk_when_stale"))
    refresh.setValue(30)
    headroom.setValue(20)

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (
        saved.recovery_usage_check,
        saved.recovery_usage_refresh_minutes,
        saved.recovery_usage_headroom_percent,
    ) == ("walk_when_stale", 30, 20)
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.recovery_usage_settings.values() == {
        "recovery_usage_check": "walk_when_stale",
        "recovery_usage_refresh_minutes": 30,
        "recovery_usage_headroom_percent": 20,
    }
