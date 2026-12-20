"""Desktop for 0.7.97 part A: the write path and accuracy settings (Settings > Naming
below the 0.7.96 rows, Settings > Fingerprinting below the short-clip rows, Settings >
Integrations below the tranche rows, Settings > Safety below Backup strategy): saved, reloaded, in
the settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0797A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.v0797a_settings import CHOICES, NUMBERS, ROW_LABELS

_TABS = {
    "manual_value_convergence": "naming",
    "album_artist_convergence_scope": "naming",
    "album_artist_convergence_spelling": "naming",
    "title_repeat_suffix": "naming",
    "write_display_only_spelling": "naming",
    "album_date_film_premiere": "naming",
    "stereo_rerecording_signal": "naming",
    "stereo_era_first_year": "naming",
    "fingerprint_decode_fallback": "fingerprinting",
    "fingerprint_window_compare": "fingerprinting",
    "tranche_source_checks": "integrations",
    "tranche_damaged_source_report": "integrations",
    "tranche_filename_collisions": "integrations",
    "approval_conflict_seconds": "integrations",
    "frames_only_backup": "safety",
}
_CHANGED: dict[str, Any] = {
    "manual_value_convergence": "record_substitution",
    "album_artist_convergence_scope": "album_title",
    "album_artist_convergence_spelling": "library_majority",
    "title_repeat_suffix": "off",
    "write_display_only_spelling": "never",
    "album_date_film_premiere": "allow",
    "stereo_rerecording_signal": "report",
    "stereo_era_first_year": 1962,
    "fingerprint_decode_fallback": "raw_only",
    "fingerprint_window_compare": "off",
    "tranche_source_checks": "refuse",
    "tranche_damaged_source_report": "list_only",
    "tranche_filename_collisions": "attention_only",
    "approval_conflict_seconds": 20,
    "frames_only_backup": "backup_strategy",
}


def test_every_setting_has_a_reference_and_details() -> None:
    assert set(_TABS) == set(V0797A_PROFILE_FIELDS) == set(CHOICES) | set(NUMBERS)
    for field in V0797A_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == _TABS[field]
        assert reference.label == ROW_LABELS[field]
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 80, field
        if field in CHOICES:
            assert details.option_values() == {value for _label, value in CHOICES[field]}, field
            names = {option.value: option.name for option in details.options}
            for label, value in CHOICES[field]:
                assert names[value] == label, (field, value)
            assert getattr(UserSettings(), field) == CHOICES[field][0][1]  # recommended first


def test_the_rows_sit_in_place_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    controls: dict[str, QComboBox | QSpinBox | None] = {
        field: window.findChild(
            QSpinBox if field in NUMBERS else QComboBox, SETTINGS_BY_FIELD[field].control
        )
        for field in _TABS
    }
    assert all(control is not None for control in controls.values()), controls
    for field, control in controls.items():
        assert control is not None
        placed = _form_row(control)
        assert placed is not None and placed[1] == ROW_LABELS[field], field
        if isinstance(control, QSpinBox):
            assert control.value() == getattr(UserSettings(), field)
            control.setValue(int(_CHANGED[field]))
        else:
            assert control.currentData() == getattr(UserSettings(), field)
            control.setCurrentIndex(control.findData(_CHANGED[field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.write_path_0797a_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "Saint Stephen",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Repeated titles",
        ),
        ("value_substituted", "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Reviewer values"),
        (
            "Four Aces",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Stereo re-recordings",
        ),
        (
            "corrupt frame",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Fingerprint decode fallback",
        ),
        (
            "needs_good_copy",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Damaged sources in the receipt",
        ),
        (
            "review.undo",
            "Backups and recovery · Advanced  \N{RIGHTWARDS ARROW}  Frames-only write backups",
        ),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]
