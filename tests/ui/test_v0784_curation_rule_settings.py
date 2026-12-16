"""Desktop for 0.7.84: rules (p)-(z) in Settings > Naming, below the accuracy-evidence
rows, saved, reloaded, in the settings reference with their informationals (each with a real
example) and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import V0784_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.accuracy_evidence_settings import ROWS as ACCURACY_EVIDENCE_ROWS
from beatneat.ui.curation_rule_settings import ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html, details_plain

# A non-default value of every setting.
_CHANGED: dict[str, str] = {
    "album_choice_edition_only_release": "review",
    "album_choice_same_day_single_soundtrack": "soundtrack",
    "album_choice_single_much_later_album": "later_album",
    "album_choice_band_credit": "off",
    "album_choice_duet_without_primary_album": "review",
    "album_choice_longer_take": "song_album",
    "album_choice_collection_remix": "original_album",
    "album_choice_promo_release": "any_official",
    "album_choice_split_soundtrack": "various_artists",
    "album_choice_repackage_release": "album",
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _form_row(widget: Any) -> tuple[QFormLayout, str | None, int] | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            row, _role = layout.getWidgetPosition(widget)
            return layout, label.text() if isinstance(label, QLabel) else None, row
        parent = parent.parentWidget()
    return None


def test_every_setting_has_a_row_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in ROWS} == set(_CHANGED) == set(V0784_PROFILE_FIELDS)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert reference.governs.strip()
        details = SETTING_DETAILS[row.field]
        assert {value for _label, value in row.choices} == details.option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]
        assert "owner" not in details.decides.lower()
        assert len(details.example) >= 120
        assert EXAMPLE_HEADING in details_html(reference, details)
        assert details.example.replace("`", "") in details_plain(reference, details)


def test_the_rows_follow_the_accuracy_evidence_rows_save_and_reload(
    qtbot: Any, tmp_path: Path
) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    last_evidence = _form_row(
        window.settings_controls.accuracy_evidence_settings.controls[
            ACCURACY_EVIDENCE_ROWS[-1].field
        ]
    )
    assert last_evidence is not None
    for row in ROWS:
        control = window.settings_controls.curation_rule_settings.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.objectName() == row.object_name
        assert control.currentData() == getattr(defaults, row.field), row.field
        placed = _form_row(control)
        assert placed is not None
        _layout, label, _position = placed
        assert label == row.label
        # The Settings refresh: where the layout table places it.
        assert_placed(window, row.field)
        assert control.accessibleName()
        control.setCurrentIndex(control.findData(_CHANGED[row.field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.curation_rule_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "deluxe edition",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Song only on an edition",
        ),
        (
            "same day",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single and soundtrack the same day",
        ),
        (
            "member of band",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Band's release, singer in the file",
        ),
        ("unedited", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Longer take"),
        (
            "budget LP",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "EP or budget LP of earlier releases",
        ),
        (
            "promotional",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Promotional releases",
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
