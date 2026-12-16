"""Desktop for 0.8.4 (part C): the Library row of the library statistics history (below the
library coverage rows): saved, reloaded, in the settings reference with its informational and
found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0804C_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.library_statistics_settings import ROW_LABELS, ROWS
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html


def test_the_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in ROWS} == set(V0804C_PROFILE_FIELDS)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "library",
            row.object_name,
            ROW_LABELS[row.field],
        )
        details = SETTING_DETAILS[row.field]
        assert len(details.example) >= 90
        assert EXAMPLE_HEADING in details_html(reference, details)
        assert details.option_values() == {value for _label, value in row.choices}
        names = {option.value: option.name for option in details.options}
        for label, value in row.choices:
            assert names[value] == label, value
        assert getattr(UserSettings(), row.field) == row.choices[0][1] == "standard"
        assert "Recommended" in row.choices[0][0]


def test_the_row_sits_below_the_coverage_rows_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    control = window.findChild(QComboBox, "libraryStatisticsRetentionComboBox")
    assert control is not None
    placed = _form_row(control)
    assert placed is not None and placed[1] == "Statistics history"
    coverage = window.findChild(QSpinBox, "libraryCoverageCheckDaysSpinBox")
    assert coverage is not None
    coverage_row = _form_row(coverage)
    assert coverage_row is not None
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, "library_coverage_check_days", "library_statistics_retention")
    assert control.currentData() == "standard"
    control.setCurrentIndex(control.findData("keep_all"))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.library_statistics_retention == "keep_all"
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.library_statistics_settings.values() == {
        "library_statistics_retention": "keep_all"
    }


def test_the_settings_search_finds_it(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("snapshots")

    assert "Library and scanning · Advanced  \N{RIGHTWARDS ARROW}  Statistics history" in [
        results.item(index).text() for index in range(results.count())
    ]
