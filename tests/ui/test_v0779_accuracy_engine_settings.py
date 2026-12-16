"""Desktop for 0.7.79 (part A): the accuracy engine in Settings > Naming, below the release-rule
rows, saved, reloaded, in the settings reference with their informationals and found by the
Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget, QSpinBox
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import V0779A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.accuracy_engine_settings import ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.release_rule_settings import ROWS as RELEASE_RULE_ROWS
from beatneat.ui.setting_details import SETTING_DETAILS

# A non-default value of every setting.
_CHANGED: dict[str, str | int] = {
    "album_choice_earliest_release": "research_order",
    "album_choice_earliest_release_lookups": 0,
    "album_choice_earliest_release_lead": "normal_gates",
    "album_choice_negative_marker_routing": "including_date_marks",
    "album_choice_version_identity": "research_order",
    "album_choice_version_tolerance_seconds": 5,
    "album_choice_fingerprint_identity": "file_name_vetoes",
    # 0.7.90 (part B): a tagger's identity the file's names contradict (its row follows).
    "research_embedded_identity_conflict": "off",
}
_V0790B_ROWS = {"research_embedded_identity_conflict"}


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


def test_every_engine_setting_has_a_row_a_reference_and_details() -> None:
    assert {row.field for row in ROWS} == set(_CHANGED)
    assert set(_CHANGED) - _V0790B_ROWS == set(V0779A_PROFILE_FIELDS)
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
        else:
            default = getattr(UserSettings(), row.field)
            assert row.minimum <= default <= row.maximum


def test_the_rows_follow_the_release_rule_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    last_release_rule = _form_row(
        window.settings_controls.release_rule_settings.controls[RELEASE_RULE_ROWS[-1].field]
    )
    assert last_release_rule is not None
    for row in ROWS:
        control = window.settings_controls.accuracy_engine_settings.controls[row.field]
        assert control.objectName() == row.object_name
        placed = _form_row(control)
        assert placed is not None
        _layout, label, _position = placed
        assert label == row.label
        # The Settings refresh: where the layout table places it.
        assert_placed(window, RELEASE_RULE_ROWS[-1].field, row.field)
        assert control.accessibleName()
        if isinstance(control, QComboBox):
            assert control.currentData() == getattr(defaults, row.field), row.field
            control.setCurrentIndex(control.findData(_CHANGED[row.field]))
        else:
            assert isinstance(control, QSpinBox)
            assert control.value() == getattr(defaults, row.field), row.field
            control.setValue(int(_CHANGED[row.field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.accuracy_engine_settings.values() == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "earliest release",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Earliest qualifying release",
        ),
        (
            "accuracy engine",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Version identity",
        ),
        ("postdates", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Flagged proposals"),
        (
            "AcoustID",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Fingerprint against the file name",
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
