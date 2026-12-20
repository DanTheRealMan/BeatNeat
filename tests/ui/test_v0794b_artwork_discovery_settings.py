"""Desktop for 0.7.94 part B, artwork discovery: Settings > Artwork >
"Discogs: Various Artists masters" (``artwork_discogs_various_artists_master``) is saved,
reloaded, in the settings reference with its informational and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

_FIELD = "artwork_discogs_various_artists_master"
_CONTROL = "artworkDiscogsVariousArtistsMasterComboBox"
_LABEL = "Discogs: Various Artists masters"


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


def test_the_setting_has_a_reference_and_details_with_an_example() -> None:
    reference = SETTINGS_BY_FIELD[_FIELD]
    assert (reference.tab, reference.control, reference.label) == ("artwork", _CONTROL, _LABEL)
    details = SETTING_DETAILS[_FIELD]
    assert details.option_values() == {"same_year", "another_act"}
    assert "278046" in details.example
    assert EXAMPLE_HEADING in details_html(reference, details)


def test_the_cover_write_protections_have_informationals_and_persist(
    qtbot: Any, tmp_path: Path
) -> None:
    window, factory = _window(qtbot, tmp_path)
    fields = ("cover_write_skip_identical", "cover_write_keep_larger_existing")
    for field in fields:
        reference = SETTINGS_BY_FIELD[field]
        assert SETTING_DETAILS[field].decides
        control = window.findChild(QCheckBox, reference.control)
        assert control is not None and control.isChecked()
        assert _label(control) == reference.label
        control.setChecked(False)
    window.save_settings()
    with factory() as session:
        settings = UserSettingsRepository(session).load()
    assert not any(getattr(settings, field) for field in fields)


def test_the_row_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    control = window.findChild(QComboBox, _CONTROL)
    assert control is not None
    assert _label(control) == _LABEL
    assert control.accessibleName()
    assert control.currentData() == UserSettings().artwork_discogs_various_artists_master
    recommended = [
        control.itemData(index)
        for index in range(control.count())
        if "Recommended" in control.itemText(index)
    ]
    assert recommended == ["same_year"]

    control.setCurrentIndex(control.findData("another_act"))
    window.save_settings()

    with session_factory() as session:
        assert UserSettingsRepository(session).load().artwork_discogs_various_artists_master == (
            "another_act"
        )
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.candidate_artwork_settings.values()[_FIELD] == "another_act"


def test_the_settings_search_finds_it(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("various artists master")

    assert f"Covers and art · Advanced  \N{RIGHTWARDS ARROW}  {_LABEL}" in [
        results.item(index).text() for index in range(results.count())
    ]
