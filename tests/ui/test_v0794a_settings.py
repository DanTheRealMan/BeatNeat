"""Desktop for 0.7.94 (part A): the group-processing settings (Settings > Integrations below the
tranche rows; Settings > Library below the planned batches and below the held-row re-review):
saved, reloaded, in the settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0793_PROFILE_FIELDS, V0794A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.throughput_settings import CHOICES, ROW_LABELS

_TABS = {
    "tranche_gate_counts": "integrations",
    "tranche_pilot_auto_continue": "integrations",
    "tranche_plex_outage": "integrations",
    "tranche_post_write_audits": "integrations",
    "tranche_retry_round": "integrations",
    "full_auto_plex_tail": "library",
    "full_auto_preview_identity_reuse": "library",
    "reviewed_cover_caa_large_original": "library",
    "cover_retry_verification": "library",
}
_CHANGED = {
    "tranche_gate_counts": "all_problems",
    "tranche_pilot_auto_continue": "when_clean",
    "tranche_plex_outage": "fail",
    "tranche_post_write_audits": "off",
    "tranche_retry_round": "off",
    "full_auto_plex_tail": "blocking",
    "full_auto_preview_identity_reuse": "rehash",
    "reviewed_cover_caa_large_original": "drop",
    "cover_retry_verification": "off",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0794A_PROFILE_FIELDS) == set(CHOICES)
    assert not V0794A_PROFILE_FIELDS & V0793_PROFILE_FIELDS
    for field in V0794A_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.tab == _TABS[field]
        assert reference.label == ROW_LABELS[field]
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
        assert details.option_values() == {value for _label, value in CHOICES[field]}, field
        # The desktop's labels are the informational's choice names.
        names = {option.value: option.name for option in details.options}
        for label, value in CHOICES[field]:
            assert names[value] == label, (field, value)
        assert getattr(UserSettings(), field) == CHOICES[field][0][1]  # recommended first


def test_the_rows_sit_in_place_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    combos = {
        field: window.findChild(QComboBox, SETTINGS_BY_FIELD[field].control) for field in _TABS
    }
    assert all(combo is not None for combo in combos.values()), combos
    gate = _form_row(window.findChild(QComboBox, "trancheGateCountsComboBox"))
    assert gate is not None and gate[1] == "Tranche gate counts"
    for field, combo in combos.items():
        placed = _form_row(combo)
        assert placed is not None and placed[1] == ROW_LABELS[field], field
        assert combo.currentData() == getattr(UserSettings(), field)
        combo.setCurrentIndex(combo.findData(_CHANGED[field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.throughput_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("provider_error", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Tranche gate counts"),
        (
            "plex_unreachable",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Tranche Plex outage",
        ),
        ("not_planned", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Tranche retry round"),
        ("regroup", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Full Auto Plex tail"),
        (
            "escape",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  "
            "Reviewed covers: large Cover Art Archive originals",
        ),
        (
            "wrong sleeve",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: verify each retry",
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
