"""Desktop for 0.7.79 part B: the Discogs release proof and the credit model in Settings > Naming,
below the release-rule rows and part A's accuracy-engine rows, saved, reloaded, in the settings
reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSpinBox,
)
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import (
    V0779B_PROFILE_FIELDS,
    V0840CXM_PROFILE_FIELDS,
    V0940_DISC_TITLE_PROFILE_FIELDS,
    V0960_CONDUCTOR_PROFILE_FIELDS,
    V0980_CLASSICAL_CREDITS_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.accuracy_engine_settings import ROWS as ACCURACY_ENGINE_ROWS
from beatneat.ui.accuracy_evidence_settings import ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.release_rule_settings import ROWS as RELEASE_RULE_ROWS
from beatneat.ui.setting_details import SETTING_DETAILS

# A non-default value of every setting.
_CHANGED: dict[str, Any] = {
    "discogs_release_proof": "corroborate_only",
    "discogs_release_proof_last_year": 1969,
    "discogs_release_proof_78s_any_year": False,
    "discogs_release_proof_full_auto": "automatic",
    "discogs_release_proof_requests": 4,
    "discogs_release_proof_length_tolerance_seconds": 5,
    "discogs_release_proof_albums": "any_tracklist",
    "discogs_release_proof_alternatives": 1,
    "discogs_release_proof_cover": "off",
    "credit_model_composer_artist": "report_only",
    "credit_model_classical_artist": "composer_performer",
    "credit_model_composer_field": "keep_current",
    "credit_model_full_auto": "automatic",
    "credit_model_work_lookups": "fetch",
    "credit_model_length_tolerance_seconds": 6,
    "credit_model_composer_names": "Leroy Anderson",
    "fill_missing_disc_titles": True,
    "classical_work_tags": True,
    "fill_missing_conductor": True,
    "fill_missing_orchestra": True,
    "fill_missing_soloists": True,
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


def _value(control: Any) -> Any:
    if isinstance(control, QComboBox):
        return control.currentData()
    if isinstance(control, QSpinBox):
        return control.value()
    if isinstance(control, QCheckBox):
        return control.isChecked()
    if isinstance(control, QPlainTextEdit):
        return control.toPlainText()
    return control.text()


def _set(control: Any, value: Any) -> None:
    if isinstance(control, QComboBox):
        control.setCurrentIndex(control.findData(value))
    elif isinstance(control, QSpinBox):
        control.setValue(value)
    elif isinstance(control, QCheckBox):
        control.setChecked(value)
    elif isinstance(control, QPlainTextEdit):
        control.setPlainText(value)
    else:
        control.setText(value)


def test_every_setting_has_a_row_a_reference_and_details() -> None:
    assert (
        {row.field for row in ROWS}
        == set(_CHANGED)
        == set(
            V0779B_PROFILE_FIELDS
            | V0840CXM_PROFILE_FIELDS
            | V0940_DISC_TITLE_PROFILE_FIELDS
            | V0960_CONDUCTOR_PROFILE_FIELDS
            | V0980_CLASSICAL_CREDITS_PROFILE_FIELDS
        )
    )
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
            assert {value for _label, value in row.choices} == SETTING_DETAILS[
                row.field
            ].option_values()
            recommended = [value for label, value in row.choices if "Recommended" in label]
            assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_follow_the_release_rule_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    # The release-rule rows, then part A's accuracy-engine rows, then these.
    last_release_rule = _form_row(
        window.settings_controls.accuracy_engine_settings.controls[ACCURACY_ENGINE_ROWS[-1].field]
    )
    release_rules = _form_row(
        window.settings_controls.release_rule_settings.controls[RELEASE_RULE_ROWS[-1].field]
    )
    assert release_rules is not None and last_release_rule is not None
    assert last_release_rule is not None
    for row in ROWS:
        control = window.settings_controls.accuracy_evidence_settings.controls[row.field]
        assert control.objectName() == row.object_name
        assert _value(control) == getattr(defaults, row.field), row.field
        placed = _form_row(control)
        assert placed is not None
        _layout, label, _position = placed
        assert label == row.label
        # The Settings refresh: where the layout table places it.
        assert_placed(window, row.field)
        assert control.accessibleName()
        _set(control, _CHANGED[row.field])

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    for field, value in _CHANGED.items():
        assert (
            _value(reloaded.settings_controls.accuracy_evidence_settings.controls[field]) == value
        ), field


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("shellac", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Discogs 78s"),
        (
            "label scan",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Discogs proposal cover",
        ),
        ("disc subtitle", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Disc titles"),
        ("conductor", "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Fill missing conductor"),
        ("orchestra", "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Classical artist"),
        ("lyricist", "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Work relationships"),
        (
            "accuracy evidence",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Composer as the artist",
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
