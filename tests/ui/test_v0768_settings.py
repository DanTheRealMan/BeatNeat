"""Desktop for 0.7.68: Settings > Integrations > Merge spelling, several matches (the spelling
of duplicate artists with two or more agent matches, default MusicBrainz spelling) and
Settings > Library > Duplicate copies: compilation albums (the carry holds back a compilation
album), saved, reloaded and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.plex_artist_repair_settings import MULTI_MATCH_SPELLING_ROW

LABELS = [
    ("MusicBrainz spelling (default)", "musicbrainz"),
    ("Spelling of the item with more tracks", "most_tracks"),
    ("Leave for review", "review"),
]


def test_the_merge_spelling_choice_has_readable_labels_saves_and_reloads(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    combo = window.settings_controls.plex_artist_repair_settings.merge_multi_spelling
    assert combo.objectName() == "plexArtistMergeMultiMatchSpellingCombo"
    assert [(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())] == (
        LABELS
    )
    assert (
        combo.currentData()
        == "musicbrainz"
        == UserSettings().plex_artist_merge_multi_match_spelling
    )
    assert combo.accessibleName() and "MusicBrainz" in combo.toolTip()
    label = _form_label(window, combo)
    assert label == MULTI_MATCH_SPELLING_ROW == "Merge spelling, several matches"

    combo.setCurrentIndex(combo.findData("most_tracks"))
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.plex_artist_merge_multi_match_spelling == "most_tracks"
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert (
        reloaded.settings_controls.plex_artist_repair_settings.merge_multi_spelling.currentData()
        == "most_tracks"
    )
    reference = SETTINGS_BY_FIELD["plex_artist_merge_multi_match_spelling"]
    assert reference.control == "plexArtistMergeMultiMatchSpellingCombo"
    assert reference.default == "MusicBrainz spelling (default)"


def test_the_compilation_carry_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    box = window.settings_controls.duplicate_copies_settings.carry_skip_compilations
    assert box.objectName() == "duplicateCopiesCarrySkipCompilationsCheckBox"
    # 0.8.61 (plain names): the tooltip says what counts in plain words, without the series list.
    assert box.isChecked() and box.accessibleName() and "compilation" in box.toolTip()
    assert _form_label(window, box) == "Duplicate copies: compilation albums"
    box.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.duplicate_copies_carry_skip_compilations is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert (
        not reloaded.settings_controls.duplicate_copies_settings.carry_skip_compilations.isChecked()
    )
    assert SETTINGS_BY_FIELD["duplicate_copies_carry_skip_compilations"].default == "On"


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "musicbrainz spelling",
            f"Plex and media servers · Advanced  →  {MULTI_MATCH_SPELLING_ROW}",
        ),
        (
            "Merge spelling, several",
            f"Plex and media servers · Advanced  →  {MULTI_MATCH_SPELLING_ROW}",
        ),
        (
            "compilation carry",
            "Duplicates · Advanced  →  Duplicate copies: compilation albums",
        ),
        ("promo only", "Duplicates · Advanced  →  Duplicate copies: compilation albums"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert results.count() >= 1
    assert results.item(0).text() == entry


def _form_label(window: MainWindow, widget: Any) -> str:
    for form in window.settings_workspace.forms():
        layout = form.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
    raise AssertionError("no form row for the control")
