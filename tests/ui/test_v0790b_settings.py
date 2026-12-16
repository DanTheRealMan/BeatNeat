"""Desktop for 0.7.90 (part B): the four settings' rows (Artwork "Representative covers: generated
cover text", Providers "Research share of provider rates", Naming "Tagger's identity against the
file name" and "Approved credit spelling"), saved, reloaded, referenced with their informationals
and found by the Settings search.

The settings window's startup reads run in the background; every wait below is bounded and
generous so a busy machine (the full matrix beside production work) does not fail it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget, QSpinBox

from beatneat.application.settings_profile import V0790B_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

# field: (tab, object name, row label, changed value)
_ROWS: dict[str, tuple[str, str, str, object]] = {
    "representative_generated_cover_text": (
        "artwork",
        "representativeGeneratedCoverTextComboBox",
        "Representative covers: generated cover text",
        "artist_only",
    ),
    "provider_rate_research_share": (
        "providers",
        "providerRateResearchShareSpinBox",
        "Research share of provider rates",
        80,
    ),
    "research_embedded_identity_conflict": (
        "naming",
        "researchEmbeddedIdentityConflictComboBox",
        "Tagger's identity against the file name",
        "off",
    ),
    "approved_credit_spelling": (
        "naming",
        "approvedCreditSpellingComboBox",
        "Approved credit spelling",
        "as_researched",
    ),
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            return label.text() if isinstance(label, QLabel) else None
        parent = parent.parentWidget()
    return None


def test_the_settings_have_a_reference_and_details() -> None:
    assert set(_ROWS) == set(V0790B_PROFILE_FIELDS)
    for field, (tab, object_name, label, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (tab, object_name, label)
        details = SETTING_DETAILS[field]
        assert details.decides and details.safety and details.when_to_change
    assert SETTING_DETAILS["representative_generated_cover_text"].option_values() == {
        "album_and_artist",
        "artist_only",
        "album_only",
    }
    assert SETTING_DETAILS["research_embedded_identity_conflict"].option_values() == {
        "review",
        "off",
    }
    assert SETTING_DETAILS["approved_credit_spelling"].option_values() == {
        "library",
        "as_researched",
    }


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (_tab, object_name, label, changed) in _ROWS.items():
        if isinstance(changed, int):
            spin = window.findChild(QSpinBox, object_name)
            assert spin is not None, object_name
            assert _label(spin) == label and spin.accessibleName()
            assert spin.value() == getattr(defaults, field)
            assert (spin.minimum(), spin.maximum()) == (10, 90)
            spin.setValue(changed)
            continue
        control = window.findChild(QComboBox, object_name)
        assert control is not None, object_name
        assert _label(control) == label and control.accessibleName()
        assert control.currentData() == getattr(defaults, field)
        recommended = [
            control.itemData(index)
            for index in range(control.count())
            if "Recommended" in control.itemText(index)
        ]
        assert recommended == [getattr(defaults, field)]
        control.setCurrentIndex(control.findData(changed))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (_tab, _name, _label_text, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.representative_cover_settings.values()[
        "representative_generated_cover_text"
    ] == ("artist_only")
    spelling = reloaded.findChild(QComboBox, "approvedCreditSpellingComboBox")
    assert spelling is not None and spelling.currentData() == "as_researched"
    share = reloaded.findChild(QSpinBox, "providerRateResearchShareSpinBox")
    assert share is not None and share.value() == 80


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "artist only",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Representative covers: "
            "generated cover text",
        ),
        (
            "fair share",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Research share of provider rates",
        ),
        (
            "Media Center",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Tagger's identity against the file name",
        ),
        ("split artist", "Tags and names  \N{RIGHTWARDS ARROW}  Approved credit spelling"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText(query)
    assert entry in [results.item(index).text() for index in range(results.count())]
