"""Desktop for 0.8.1 (unreleased): the Library row (below the 0.7.98 damaged-source rows) and the
Integrations rows (below the 0.8.0 credited-name and same-name split rows): saved, reloaded, in
the settings reference with their informationals and found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from annotated_types import Ge, Le
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0801_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0800_settings import PLEX_ROWS as V0800_PLEX_ROWS
from beatneat.ui.v0801_settings import LIBRARY_ROWS, PLEX_ROWS, ROW_LABELS

_TABS = {
    **{row.field: "library" for row in LIBRARY_ROWS},
    **{row.field: "integrations" for row in PLEX_ROWS},
}
_ROWS = (*LIBRARY_ROWS, *PLEX_ROWS)
_CHANGED: dict[str, Any] = {
    "riff_wrapped_mp3_repair": "off",
    "plex_check_unfetchable_poster": "presence_only",
    "plex_check_poster_size": "ignore",
    "plex_poster_upload_max_pixels": 2000,
    "plex_poster_upload_jpeg_quality": 75,
    "plex_poster_audit_workers": 8,
    "plex_poster_misidentified_check": "off",
    "plex_poster_repair_cover_choice": "plurality",
    "plex_regroup_shared_containers": "refuse",
    "plex_database_backup_fallback": "off",
    "plex_database_backup_log_hours": 24,
    "joint_credit_non_act_tails": "split",
    "joint_credit_single_artist_check": "off",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert set(_TABS) == set(V0801_PROFILE_FIELDS) == set(_CHANGED)
    assert len(_ROWS) == 13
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
            assert "Recommended" in row.choices[0][0]
        else:
            bounds = UserSettings.model_fields[row.field].metadata
            assert (row.minimum, row.maximum) == (
                next(item.ge for item in bounds if isinstance(item, Ge)),
                next(item.le for item in bounds if isinstance(item, Le)),
            ), row.field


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

    # The Integrations rows follow 0.8.0's, in their order; the Library row follows the
    # 0.7.98 damaged-source rows.
    last_0800 = window.findChild(QComboBox, V0800_PLEX_ROWS[-1].object_name)
    assert last_0800 is not None
    placed_0800 = _form_row(last_0800)
    assert placed_0800 is not None
    plex_placed = [_form_row(controls[row.field]) for row in PLEX_ROWS]
    assert all(placed is not None for placed in plex_placed)
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, *(row.field for row in PLEX_ROWS))
    replacement = window.findChild(QComboBox, "replacementCopySearchComboBox")
    riff = controls["riff_wrapped_mp3_repair"]
    assert replacement is not None and riff is not None
    replacement_row = _form_row(replacement)
    riff_row = _form_row(riff)
    assert replacement_row is not None and riff_row is not None
    assert_placed(window, "replacement_copy_search", "riff_wrapped_mp3_repair")

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert {field: getattr(saved, field) for field in _CHANGED} == _CHANGED
    reloaded, _factory = _window(qtbot, tmp_path)
    values = reloaded.settings_controls.v0801_settings.values()
    assert {field: values[field] for field in _CHANGED} == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "poster_missing",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex check: "
            "unfetchable posters",
        ),
        (
            "The Sign",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex check: poster size",
        ),
        (
            "upload limit",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex poster copy: "
            "longest side",
        ),
        (
            "covers_disagree",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex poster repair: "
            "cover choice",
        ),
        (
            "[Unknown Album]",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex poster audit: "
            "misidentified albums",
        ),
        (
            "Wanted! The Outlaws",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex regroup: shared "
            "containers",
        ),
        (
            "Download Logs",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex database "
            "backups: from Plex's logs",
        ),
        (
            "His Orchestra",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Joint credits: non-act tails",
        ),
        (
            "Crazy Horse",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Joint credits: single-artist check",
        ),
        (
            "invalid start code",
            "Audio and formats · Advanced  \N{RIGHTWARDS ARROW}  Damaged sources: "
            "RIFF-wrapped MP3s",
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
