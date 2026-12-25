"""Desktop: Duplicate albums over a synthetic Plex library (0.7.44): the full account of a group,
the way in from Library, and artist names with a comma. The page itself is driven in
``test_v099e_duplicate_albums.py`` (0.9.9).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLineEdit, QPushButton
from tests.ui.tool_pages import idle, open_page
from tests.unit.automation.test_v0744_plex_album_duplicates import _library

from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_details import album_group_details_text, proposal_text


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_album_catalog_cache()


def test_texts_explain_a_group() -> None:
    item = {
        "group_id": "110:greatesthits",
        "artist": {"title": "Queen"},
        "title": "Greatest Hits",
        "status": "keep_separate",
        "causes": ["year_differs"],
        "agent_identity": "different_agent_matches",
        "keep_separate_reasons": ["different_agent_releases", "year_conflict_unproven"],
        "keep_separate_messages": [{"message": "Plex matched the containers to different."}],
        "containers": [
            {"rating_key": "211", "title": "Greatest Hits", "track_count": 1, "folders": ["M:\\Q"]}
        ],
        "tag_disagreements": {"fields": {}},
    }
    assert proposal_text(item) == ("Keep separate: different Plex releases, years differ, unproven")
    text = album_group_details_text(item)
    assert "Queen — Greatest Hits" in text and "Year differs" in text and "M:\\Q" in text
    assert "· 1 track ·" in text


def test_main_window_opens_duplicate_albums_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "duplicateAlbumsButton")
    assert button is not None and button.accessibleName()
    button.click()
    # 0.8.37 (part RD2): the five-step page, no window.
    assert window.navigation.currentRow() == Workspace.TOOLS
    run_page = window.tools_workspace.run_page
    assert run_page.adapter is not None and run_page.adapter.key == "album_duplicates"
    artists = run_page.findChild(QLineEdit, "toolRunFilter_artists")
    assert isinstance(artists, QLineEdit)


def test_typed_artists_are_separated_by_semicolons(qtbot: Any, tmp_path: Path) -> None:
    service, _plex, _library_root = _library(tmp_path)
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    page.set_filter_values({"artists": "Beatles, The; DJ Skribble"})

    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert {row.cells[1] for row in page.rows} == {"The Beatles", "DJ Skribble"}
