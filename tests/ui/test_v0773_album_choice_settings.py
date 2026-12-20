"""Desktop for 0.7.73: the album-choice rules in Settings > Naming, saved, reloaded, in the
settings reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget, QSpinBox

from beatneat.application.settings_profile import V0773_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.album_choice_settings import ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

# A non-default value of every setting.
_CHANGED: dict[str, Any] = {
    "album_choice_single_later_album": "original_single",
    "album_choice_much_later_album_years": 8,
    "album_choice_va_original_later_album": "keep_va_original",
    "album_choice_bonus_track_album": "review",
    "album_choice_late_edition_years": 2,
    "album_choice_duet_album": "earliest_album",
    "album_choice_hits_collection_debut": "single",
    "album_choice_hits_collection_album": "artist_album",
    "album_choice_b_side_before_soundtrack": "soundtrack",
    "album_choice_lead_single_before_soundtrack": "soundtrack",
    "album_choice_artist_soundtrack": "soundtrack",
    "album_choice_composer_soundtrack_artist": "release_credit",
    "album_choice_archival_score": "artist_album",
    "album_choice_archival_score_years": 20,
    "album_choice_several_name_soundtrack_artist": "joint_credit",
    "album_choice_mixed_credit_soundtrack": "various_artists",
    "album_choice_edit_album": "exact_version",
    "full_auto_single_only_automatic_last_year": 1969,
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _value(control: Any) -> Any:
    return control.currentData() if isinstance(control, QComboBox) else control.value()


def _form_label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
        parent = parent.parentWidget()
    return None


def test_every_album_choice_setting_has_a_row_a_reference_and_details() -> None:
    assert {row.field for row in ROWS} == set(_CHANGED) == set(V0773_PROFILE_FIELDS)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert reference.governs.strip()
        assert row.field in SETTING_DETAILS
        if row.choices:
            # Every stored value has its entry, and the recommended one is the default.
            assert {value for _label, value in row.choices} == SETTING_DETAILS[
                row.field
            ].option_values()
            recommended = [value for label, value in row.choices if "Recommended" in label]
            assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_show_the_defaults_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for row in ROWS:
        control = window.settings_controls.album_choice_settings.controls[row.field]
        assert control.objectName() == row.object_name
        assert _value(control) == getattr(defaults, row.field), row.field
        assert _form_label(control) == row.label
        assert control.accessibleName()
        value = _CHANGED[row.field]
        if isinstance(control, QComboBox):
            control.setCurrentIndex(control.findData(value))
        else:
            assert isinstance(control, QSpinBox)
            control.setValue(value)

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    for field, value in _CHANGED.items():
        assert _value(reloaded.settings_controls.album_choice_settings.controls[field]) == value, (
            field
        )


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("duet", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Duet"),
        (
            "B-side",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  B-side before a soundtrack",
        ),
        (
            "Magnolia",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Soundtrack credited to the artist",
        ),
        (
            "The Bodyguard",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Soundtrack credited to an artist and Various Artists",
        ),
        (
            "pre-LP",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single-only song, automatic until",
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
