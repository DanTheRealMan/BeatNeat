"""Desktop for 0.7.70 (part B): Covers without a candidate and Compilation sleeves as folder art
(Settings > Library), Linked Discogs for singles and Discogs single releases (Settings >
Artwork), Check posters twice (Settings > Integrations): saved, reloaded, found by the Settings
search and named as the in-app reference names them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.cover_followup_settings import (
    COVER_ONLY_ROW,
    LINKED_SINGLES_ROW,
    SECOND_RECHECK_ROW,
    SINGLE_SEARCH_ROW,
    SLEEVE_ROW,
)
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow

_ROWS = {
    "full_auto_cover_only_without_candidate": ("full_auto_cover_settings", "cover_only"),
    "full_auto_quarantine_compilation_folder_art": ("full_auto_cover_settings", "sleeve"),
    "artwork_linked_discogs_for_singles": ("artwork_singles_settings", "linked_singles"),
    "artwork_discogs_single_search": ("artwork_singles_settings", "single_search"),
    "plex_second_poster_recheck": ("plex_poster_recheck_settings", "second_recheck"),
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _form_label(window: MainWindow, widget: QCheckBox) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
        parent = parent.parentWidget()
    return None


def _control(window: MainWindow, field: str) -> QCheckBox:
    group, name = _ROWS[field]
    return getattr(getattr(window.settings_controls, group), name)  # type: ignore[no-any-return]


def test_the_rows_are_on_by_default_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    for field in _ROWS:
        control = _control(window, field)
        reference = SETTINGS_BY_FIELD[field]
        assert control.isChecked(), field
        assert control.objectName() == reference.control
        assert _form_label(window, control) == reference.label
        assert control.accessibleName() and control.toolTip()
        control.setChecked(False)
    assert {SETTINGS_BY_FIELD[field].label for field in _ROWS} == {
        COVER_ONLY_ROW,
        SLEEVE_ROW,
        LINKED_SINGLES_ROW,
        SINGLE_SEARCH_ROW,
        SECOND_RECHECK_ROW,
    }

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert all(getattr(saved, field) is False for field in _ROWS)
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not any(_control(reloaded, field).isChecked() for field in _ROWS)


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("without candidate", f"Covers and art · Advanced  →  {COVER_ONLY_ROW}"),
        ("compilation sleeve", f"Covers and art · Advanced  →  {SLEEVE_ROW}"),
        ("78 rpm", f"Covers and art · Advanced  →  {SINGLE_SEARCH_ROW}"),
        ("discogs singles", f"Covers and art · Advanced  →  {LINKED_SINGLES_ROW}"),
        ("Check posters twice", f"Plex and media servers · Advanced  →  {SECOND_RECHECK_ROW}"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert results.count() >= 1
    assert entry in [results.item(index).text() for index in range(results.count())]
