"""Desktop for 0.7.96 part C: the Plex tail, stored covers and the analysis's Tier 3
settings (Settings > Integrations below the tranche rows; Settings > Library below the reviewed
covers; Settings > Providers below the research completion rows): saved, reloaded, in the
settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0796C_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0796c_settings import CHOICES, NUMBERS, ROW_LABELS

_TABS = {
    "tranche_plex_rechecks": "integrations",
    "plex_recheck_delay_seconds": "integrations",
    "plex_artist_wait": "integrations",
    "plex_retry_kept_differences": "integrations",
    "plex_poster_upload": "integrations",
    "research_lane_conflict": "integrations",
    "full_auto_reviewed_cover_resolution": "library",
    "research_skip_known_holds": "providers",
    "artwork_discover_cooldown": "providers",
    "processing_lanes_deep_research": "providers",
}
_CHANGED: dict[str, Any] = {
    "tranche_plex_rechecks": "per_run",
    "plex_recheck_delay_seconds": 30,
    "plex_artist_wait": "flag",
    "plex_retry_kept_differences": "every_pass",
    "plex_poster_upload": "per_track",
    "research_lane_conflict": "refuse",
    "full_auto_reviewed_cover_resolution": "discover_first",
    "research_skip_known_holds": "research_again",
    "artwork_discover_cooldown": "wait",
    "processing_lanes_deep_research": 12,
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0796C_PROFILE_FIELDS) == set(CHOICES) | set(NUMBERS)
    for field in V0796C_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == _TABS[field]
        assert reference.label == ROW_LABELS[field]
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
        if field in CHOICES:
            assert details.option_values() == {value for _label, value in CHOICES[field]}, field
            names = {option.value: option.name for option in details.options}
            for label, value in CHOICES[field]:
                assert names[value] == label, (field, value)
            assert getattr(UserSettings(), field) == CHOICES[field][0][1]  # recommended first
    # The lanes' informational names the MusicBrainz mirror (0.8.61: by its label).
    assert "MusicBrainz mirror" in " ".join(
        SETTING_DETAILS["processing_lanes_deep_research"].texts()
    )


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
    assert reloaded.settings_controls.group_processing_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("plex step", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Tranche Plex re-checks"),
        (
            "Harry Nilsson",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex differences kept "
            "after a repair",
        ),
        (
            "skipped_lane_conflict",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Research beside writes: held files",
        ),
        (
            "larger rendition",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: resolution",
        ),
        ("held for", "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Known holds"),
        (
            "sources_not_searched",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Artwork discovery during a cooldown",
        ),
        (
            "mirror",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Deep Research lanes",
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
