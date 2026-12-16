"""Desktop for 0.7.98 part B: the Library rows (below the MPEG Layer II rows) and the
Integrations rows (below the Plex agent-match rows, with the machine-local Plex database folder):
saved, reloaded, in the settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import (
    V0798B_MACHINE_LOCAL_FIELDS,
    V0798B_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0798b_settings import (
    FOLDER_FIELD,
    FOLDER_LABEL,
    FOLDER_OBJECT,
    LIBRARY_ROWS,
    PLEX_ROWS,
    ROW_LABELS,
)

_TABS = {
    **{row.field: "library" for row in LIBRARY_ROWS},
    **{row.field: "integrations" for row in PLEX_ROWS},
    FOLDER_FIELD: "integrations",
}
_CHANGED: dict[str, Any] = {
    "scan_unsupported_audio": "skip",
    "zero_length_audio_report": "on_audit",
    "damaged_source_container": "off",
    "library_manifest_decoded_md5": "off",
    "library_manifest_scope": "audio_only",
    "duplicates_plex_outage": "refuse",
    "duplicate_copies_numbered_titles": "copy_marker",
    "replacement_copy_search": "library_and_recovery",
    "plex_agent_match_reviewer_override": "mismatch_only",
    "plex_agent_match_identity_check": "off",
    "plex_agent_match_file_ids": "flag_only",
    "plex_database_backup_check": "off",
    "plex_database_backup_max_age_days": 14,
    "plex_outage_alert_minutes": 60,
    "plex_health_check_minutes": 0,
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0798B_PROFILE_FIELDS) | set(V0798B_MACHINE_LOCAL_FIELDS)
    assert set(_CHANGED) == set(V0798B_PROFILE_FIELDS)
    for field in _TABS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == _TABS[field]
        assert reference.label == ROW_LABELS[field]
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 90, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    assert SETTINGS_BY_FIELD[FOLDER_FIELD].control == FOLDER_OBJECT
    for row in (*LIBRARY_ROWS, *PLEX_ROWS):
        assert SETTINGS_BY_FIELD[row.field].control == row.object_name
        if row.choices:
            details = SETTING_DETAILS[row.field]
            assert details.option_values() == {value for _label, value in row.choices}
            names = {option.value: option.name for option in details.options}
            for label, value in row.choices:
                assert names[value] == label, (row.field, value)
            assert getattr(UserSettings(), row.field) == row.choices[0][1]  # recommended first


def test_the_rows_sit_in_place_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    controls: dict[str, QComboBox | QSpinBox | None] = {}
    for row in (*LIBRARY_ROWS, *PLEX_ROWS):
        kind = QComboBox if row.choices else QSpinBox
        controls[row.field] = window.findChild(kind, row.object_name)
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
    folder = window.findChild(QLineEdit, FOLDER_OBJECT)
    assert folder is not None
    placed = _form_row(folder)
    assert placed is not None and placed[1] == FOLDER_LABEL
    folder.setText("P:/Plex Media Server/Plug-in Support/Databases")

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    assert saved.plex_database_folder == "P:/Plex Media Server/Plug-in Support/Databases"
    reloaded, _factory = _window(qtbot, tmp_path)
    values = reloaded.settings_controls.part_b_0798_settings.values()
    assert {field: values[field] for field in _CHANGED} == _CHANGED
    assert values[FOLDER_FIELD] == "P:/Plex Media Server/Plug-in Support/Databases"


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("Shorten", "Audio and formats · Advanced  \N{RIGHTWARDS ARROW}  Unsupported audio files"),
        (
            "Saint Stephen",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicates: numbered titles",
        ),
        (
            "@Recycle",
            "Audio and formats · Advanced  \N{RIGHTWARDS ARROW}  Replacement copies: where to look",
        ),
        (
            "Grateful Dead",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex agent match: "
            "identity check",
        ),
        (
            "Service Unavailable",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex outage alert",
        ),
        (
            "Plug-in Support",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex database folder",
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
