"""Desktop for 0.7.98 part A: the duplicate user-data rows (Settings > Library below
the duplicate-copies rows): saved, reloaded, in the settings reference with their informationals
and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0798A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0798a_settings import LIBRARY_ROWS, ROW_LABELS

_CHANGED: dict[str, Any] = {
    "duplicate_copies_carry_user_data": "carry_best_effort",
    "duplicate_copies_user_data_target": "same_class",
    "duplicate_copies_user_data_rating": "prefer_highest",
    "duplicate_copies_user_data_play_counts": "highest",
    "duplicate_copies_user_data_tags": "collections_labels",
    "duplicate_copies_user_data_file_frames": "same_format_only",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in LIBRARY_ROWS} == set(V0798A_PROFILE_FIELDS) == set(_CHANGED)
    for row in LIBRARY_ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert reference.governs.strip(), row.field
        assert reference.tab == "library"
        assert reference.label == ROW_LABELS[row.field]
        assert reference.control == row.object_name
        details = SETTING_DETAILS[row.field]
        assert len(details.example) >= 120, row.field
        assert EXAMPLE_HEADING in details_html(reference, details)
        assert details.option_values() == {value for _label, value in row.choices}
        names = {option.value: option.name for option in details.options}
        for label, value in row.choices:
            assert names[value] == label, (row.field, value)
        assert getattr(UserSettings(), row.field) == row.choices[0][1]  # recommended first


def test_the_rows_sit_in_place_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    for row in LIBRARY_ROWS:
        control = window.findChild(QComboBox, row.object_name)
        assert control is not None, row.field
        placed = _form_row(control)
        assert placed is not None and placed[1] == ROW_LABELS[row.field], row.field
        assert control.currentData() == getattr(UserSettings(), row.field)
        control.setCurrentIndex(control.findData(_CHANGED[row.field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.part_a_0798_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "scrobble",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate copies: play counts",
        ),
        (
            "POPM",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate copies: rating frames",
        ),
        (
            "collection",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate copies: Plex tags",
        ),
        ("stars", "Duplicates  \N{RIGHTWARDS ARROW}  Duplicate copies: user data"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]
