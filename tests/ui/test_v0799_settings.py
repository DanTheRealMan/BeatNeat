"""Desktop for 0.7.99 (unreleased): the Library rows (below the duplicates' user-data rows), the
Providers rows (below the per-provider rates), the Naming row (below the compilation-frames rows)
and the Integrations rows (below the Plex agent-match and health rows): saved, reloaded, in the
settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0799_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0799_settings import (
    LIBRARY_ROWS,
    NAMING_ROWS,
    PLEX_ROWS,
    PROVIDER_ROWS,
    ROW_LABELS,
)

_TABS = {
    **{row.field: "library" for row in LIBRARY_ROWS},
    **{row.field: "providers" for row in PROVIDER_ROWS},
    **{row.field: "naming" for row in NAMING_ROWS},
    **{row.field: "integrations" for row in PLEX_ROWS},
}
_ROWS = (*LIBRARY_ROWS, *PROVIDER_ROWS, *NAMING_ROWS, *PLEX_ROWS)
_CHANGED: dict[str, Any] = {
    "duplicate_user_data_backup_cache": "off",
    "duplicate_user_data_restore_plan": "replan",
    "duplicate_user_data_live_lookup": "paths",
    "duplicate_user_data_read_workers": 3,
    "musicbrainz_mirror_fallback": "wait",
    "musicbrainz_mirror_wait_seconds": 600,
    "musicbrainz_mirror_health_check_minutes": 15,
    "musicbrainz_mirror_alert_minutes": 20,
    "album_frames_without_date": "skip",
    "plex_agent_match_same_name_acts": "rewrite_all",
    "plex_agent_match_catalog_titles": "off",
    "plex_check_joint_credit_ids": "diagnose_only",
    "joint_credit_ids_lookups": "cached_only",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0799_PROFILE_FIELDS) == set(_CHANGED)
    for field in _TABS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == _TABS[field]
        assert reference.label == ROW_LABELS[field]
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 90, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    for row in _ROWS:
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
    for row in _ROWS:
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
    values = reloaded.settings_controls.v0799_settings.values()
    assert {field: values[field] for field in _CHANGED} == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "The Other Ones",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex agent match: "
            "same-name acts",
        ),
        (
            "Eric Burdon & War",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex check: joint "
            "credits' ids",
        ),
        (
            "WSL",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "MusicBrainz mirror: when it is down",
        ),
        (
            "no_album_frame_plan",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Compilation frames without a date",
        ),
        (
            "library.db",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  User-data restore: backup reads",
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
