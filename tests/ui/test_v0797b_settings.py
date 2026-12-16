"""Desktop for 0.7.97 part B: the speech add-on's machine-local rows (Settings >
Naming below Speech recognition model), MPEG Layer II under .mp3 (Settings > Library below the
lossless conversion rows) and the Plex rows (Settings > Integrations below the Plex regroup rows):
saved, reloaded, in the settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import (
    V0797B_MACHINE_LOCAL_FIELDS,
    V0797B_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0797b_settings import LIBRARY_ROWS, PLEX_ROWS, ROW_LABELS, SPEECH_ROWS

_TABS = {
    **{row.field: "naming" for row in SPEECH_ROWS},
    **{row.field: "library" for row in LIBRARY_ROWS},
    **{row.field: "integrations" for row in PLEX_ROWS},
}
_CHANGED: dict[str, Any] = {
    "content_speech_device": "cuda",
    "content_speech_compute_type": "float16",
    "content_speech_cpu_threads": 6,
    "content_speech_model_download": "allow",
    "mp2_in_mp3_container": "report",
    "mp2_conversion_bitrate": "vbr_v0",
    "plex_regroup_verify_attempts": 6,
    "plex_regroup_verify_delay_seconds": 45,
    "plex_album_consolidation_mixed_groups": "whole_group",
    "plex_agent_mismatch_detection": "off",
    "plex_agent_mismatch_fix": "unmatch",
    "plex_agent_mismatch_min_files": 5,
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0797B_PROFILE_FIELDS) | set(V0797B_MACHINE_LOCAL_FIELDS)
    assert set(_CHANGED) == set(_TABS)
    for row in (*SPEECH_ROWS, *LIBRARY_ROWS, *PLEX_ROWS):
        reference = SETTINGS_BY_FIELD[row.field]
        assert reference.governs.strip(), row.field
        assert reference.tab == _TABS[row.field]
        assert reference.label == ROW_LABELS[row.field]
        assert reference.control == row.object_name
        details = SETTING_DETAILS[row.field]
        assert len(details.example) >= 120, row.field
        assert EXAMPLE_HEADING in details_html(reference, details)
        if row.choices:
            assert details.option_values() == {value for _label, value in row.choices}
            names = {option.value: option.name for option in details.options}
            for label, value in row.choices:
                assert names[value] == label, (row.field, value)
            assert getattr(UserSettings(), row.field) == row.choices[0][1]  # recommended first


def test_the_rows_sit_in_place_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    controls: dict[str, QComboBox | QSpinBox | None] = {}
    for row in (*SPEECH_ROWS, *LIBRARY_ROWS, *PLEX_ROWS):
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

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.part_b_0797_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "CUDA",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Speech "
            "recognition device",
        ),
        (
            "Hugging Face",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Speech model download",
        ),
        (
            "Layer II",
            "Audio and formats · Advanced  \N{RIGHTWARDS ARROW}  MPEG Layer II under .mp3",
        ),
        (
            "Blade Runner",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Duplicate albums "
            "across folders",
        ),
        (
            "The Other Ones",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex agent matches of "
            "same-named acts",
        ),
        (
            "LaserLight",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex regroup: "
            "verification checks",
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
