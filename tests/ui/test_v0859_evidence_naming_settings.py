"""Desktop for 0.8.59 (part evidence-naming): Store songs as evidence offers Off and Apple only,
and Library container folders sits below the misidentified-albums row, saves, reloads and is
found by the search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QPlainTextEdit
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.v0801_settings import CONTAINER_ROW

FIELD = "library_container_folders"


def test_store_songs_offers_off_and_apple(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    combo = window.findChild(QComboBox, "researchCatalogIdentityEvidenceComboBox")
    assert combo is not None
    assert [combo.itemData(index) for index in range(combo.count())] == ["off", "apple"]
    assert all("Deezer" not in combo.itemText(index) for index in range(combo.count()))


def test_the_container_row_sits_in_place_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    edit = window.findChild(QPlainTextEdit, CONTAINER_ROW.object_name)
    assert edit is not None
    assert SETTINGS_BY_FIELD[FIELD].control == CONTAINER_ROW.object_name
    placed = _form_row(edit)
    assert placed is not None and placed[1] == "Library container folders"
    assert_placed(window, "plex_poster_misidentified_check", FIELD)
    assert ", ".join(edit.toPlainText().split("\n")) == UserSettings().library_container_folders

    edit.setPlainText("Music\n  Inbox")
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.library_container_folders == "Music, Inbox"
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.v0801_settings.values()[FIELD] == "Music, Inbox"


def test_the_settings_search_finds_the_container_row(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("bucket")

    assert "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Library container folders" in [
        results.item(index).text() for index in range(results.count())
    ]
