"""Desktop for 0.7.92: rules (bu)-(by) (fourth set, review group 38) in
Settings > Naming below the rulings of 0.7.91, and the review group 38 findings' settings: saved,
reloaded, in the settings reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0791_PROFILE_FIELDS, V0792_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.curation_rule_0791_settings import ROWS as RULING_ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

# The rulings (bu)-(by): combo boxes appended to the 0.7.91 group.
_RULINGS: dict[str, str] = {
    "album_choice_near_match_mix": "own_release",
    "album_choice_themes_collection": "compilation",
    "album_artist_split_single": "a_side_act",
    "album_choice_hits_bonus_disc": "research_order",
    "album_choice_soundtrack_rerecording": "soundtrack",
}
# The review group 38 findings' settings, each with the window attribute of its group and the
# object name of its control.
_FINDINGS: dict[str, tuple[str, str, str]] = {
    "duration_mismatch_hold": (
        "rereview_settings",
        "durationMismatchHoldComboBox",
        "decoded_length",
    ),
    # Finding 7: resuming runs after a restart (Settings > Integrations, below Run retention).
    "operation_runs_resume_after_restart": (
        "operation_run_settings",
        "operationRunsResumeAfterRestartComboBox",
        "manual",
    ),
    # Finding 5: re-encoded and unavailable reviewed covers.
    "reviewed_cover_reencoded_pin": (
        "rereview_settings",
        "reviewedCoverReencodedPinComboBox",
        "exact_bytes",
    ),
    "reviewed_cover_caa_rendition_fallback": (
        "rereview_settings",
        "reviewedCoverCaaRenditionFallbackComboBox",
        "pinned_url_only",
    ),
}
ROWS = tuple(row for row in RULING_ROWS if row.field in _RULINGS)


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_RULINGS) | set(_FINDINGS) == set(V0792_PROFILE_FIELDS)
    assert not V0792_PROFILE_FIELDS & V0791_PROFILE_FIELDS
    assert [row.field for row in RULING_ROWS[-len(ROWS) :]] == list(_RULINGS)
    for field in V0792_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
        values = details.option_values()
        assert getattr(UserSettings(), field) in values, field
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        details = SETTING_DETAILS[row.field]
        assert "owner" not in (details.decides + details.default).lower(), row.field
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert {value for _label, value in row.choices} == details.option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.curation_rule_0791_settings
    previous = _form_row(group.controls[RULING_ROWS[-len(ROWS) - 1].field])
    assert previous is not None
    for row in ROWS:
        control = group.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), row.field), row.field
        placed = _form_row(control)
        assert placed is not None and placed[1] == row.label
        assert_placed(window, row.field)
        control.setCurrentIndex(control.findData(_RULINGS[row.field]))
    for field, (attribute, object_name, value) in _FINDINGS.items():
        control = window.findChild(QComboBox, object_name)
        assert control is not None, field
        assert control.currentData() == getattr(UserSettings(), field)
        placed = _form_row(control)
        assert placed is not None and placed[1] == SETTINGS_BY_FIELD[field].label
        assert getattr(window.settings_controls, attribute) is not None
        control.setCurrentIndex(control.findData(value))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _RULINGS.items():
        assert getattr(saved, field) == value, field
    for field, (_attribute, _object_name, value) in _FINDINGS.items():
        assert getattr(saved, field) == value, field
    reloaded, _factory = _window(qtbot, tmp_path)
    values = reloaded.settings_controls.curation_rule_0791_settings.values()
    assert {field: values[field] for field in _RULINGS} == _RULINGS
    for field, (attribute, _object_name, value) in _FINDINGS.items():
        assert getattr(reloaded.settings_controls, attribute).values()[field] == value


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "Days of Thunder",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Soundtrack mix close to the album version",
        ),
        (
            "Rawhide",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Album of the act's earlier themes",
        ),
        (
            "Around the World",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Single split between two acts",
        ),
        (
            "Recurring Dream",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Hits collection's bonus disc",
        ),
        (
            "Black Lab",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Soundtrack original and its re-recording",
        ),
        (
            "concatenated",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Damaged or joined file (length mismatch)",
        ),
        ("stop-runs", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Runs a drain paused"),
        (
            "re-encoded",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: re-encoded image",
        ),
        (
            "perceptual_reencoded",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: re-encoded image",
        ),
        (
            "HTTP 500",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: Cover Art "
            "Archive rendition",
        ),
        (
            "caa_rendition_fallback",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: Cover Art "
            "Archive rendition",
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
