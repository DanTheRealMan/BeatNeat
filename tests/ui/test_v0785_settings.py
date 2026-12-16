"""Desktop for 0.7.85: Duplicate copies: formats (one copy per format class), Duplicate
copies: matching fingerprints and Reviewed covers: Discogs reviewer download in Settings >
Library, saved, reloaded, in the settings reference with their informationals and found by the
Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.application.settings_profile import V0785_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

_ROWS = {
    "duplicate_copies_keep_per_format_class": (
        "duplicateCopiesFormatClassComboBox",
        "Duplicate copies: formats",
        "single_best",
    ),
    "duplicate_copies_acoustic_match": (
        "duplicateCopiesAcousticMatchComboBox",
        "Duplicate copies: matching fingerprints",
        "stored",
    ),
    "reviewed_cover_discogs_same_url": (
        "reviewedCoverDiscogsSameUrlCheckBox",
        "Reviewed covers: Discogs reviewer download",
        False,
    ),
    "plex_various_artists_after_sync": (
        "plexVariousArtistsAfterSyncCheckBox",
        "Various Artists items",
        False,
    ),
}
_TABS = {"plex_various_artists_after_sync": "integrations"}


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


def test_the_settings_have_a_reference_and_details_with_an_example() -> None:
    assert set(_ROWS) == set(V0785_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.duplicate_copies_keep_per_format_class == "per_format_class"
    assert defaults.duplicate_copies_acoustic_match == "measure"
    assert defaults.reviewed_cover_discogs_same_url is True
    assert defaults.plex_various_artists_after_sync is True
    for field, (object_name, label, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (
            _TABS.get(field, "library"),
            object_name,
            label,
        )
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120
        assert EXAMPLE_HEADING in details_html(reference, details)
    # The rule's own wording in the format classes' informational.
    rule = SETTING_DETAILS["duplicate_copies_keep_per_format_class"]
    assert "retain the best compressed track and the best uncompressed track" in rule.default
    assert rule.option_values() == {"per_format_class", "single_best"}
    assert SETTING_DETAILS["duplicate_copies_acoustic_match"].option_values() == {
        "measure",
        "stored",
        "off",
    }


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (object_name, label, changed) in _ROWS.items():
        control = window.findChild(
            QComboBox if isinstance(changed, str) else QCheckBox, object_name
        )
        assert control is not None, object_name
        assert _label(control) == label
        assert control.accessibleName()
        if isinstance(control, QComboBox):
            assert control.currentData() == getattr(defaults, field)
            recommended = [
                control.itemData(index)
                for index in range(control.count())
                if "Recommended" in control.itemText(index)
            ]
            assert recommended == [getattr(defaults, field)]
            control.setCurrentIndex(control.findData(changed))
        else:
            assert control.isChecked() is getattr(defaults, field)
            control.setChecked(bool(changed))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (_name, _label_text, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    values = {
        **reloaded.settings_controls.duplicate_copies_settings.values(),
        **reloaded.settings_controls.rereview_settings.values(),
        **reloaded.settings_controls.plex_artist_repair_settings.values(),
    }
    assert {field: values[field] for field in _ROWS} == {
        field: changed for field, (_n, _l, changed) in _ROWS.items()
    }


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("lossless", "Duplicates  \N{RIGHTWARDS ARROW}  Duplicate copies: formats"),
        (
            "chromaprint",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate copies: matching fingerprints",
        ),
        (
            "webp",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: Discogs "
            "reviewer download",
        ),
        (
            "vários artistas",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Various Artists items",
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
