"""The Playlists page in Tools: one row, its two old names, and what the window does with it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.playlists_page import ARRANGE, BUILD, PlaylistsPage
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, resolve_tool
from beatneat.ui.tools_search import find_tools


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    made = MainWindow(create_session_factory(create_database(tmp_path / "library.sqlite3")))
    qtbot.addWidget(made)
    return made


def shown_page(window: MainWindow) -> PlaylistsPage:
    page = window.tools_workspace.pages.currentWidget()
    if not isinstance(page, PlaylistsPage):
        raise AssertionError(type(page).__name__)
    return page


def test_shell_names_the_plex_copy_until_recovery_finishes(window: MainWindow) -> None:
    from beatneat.ui.tools_open_plex import show_playlist_recovery

    row = {"playlist": "plex:41", "name": "Evening", "message": "Complete copy: Evening original"}
    show_playlist_recovery(window, [row])
    banner = window.banners.banner("playlist_recovery")
    assert banner is not None and "Evening original" in banner.text()
    show_playlist_recovery(window, [])
    assert window.banners.banner("playlist_recovery") is None


def test_one_row_of_tools_took_the_place_of_two() -> None:
    assert "playlists" in TOOLS_BY_KEY
    for old in ("plex_playlists", "plex_playlist_repeats"):
        assert old not in TOOLS_BY_KEY and old not in ADAPTERS
        assert resolve_tool(old)[0] == "playlists"


def test_the_old_names_open_the_part_they_stood_for(window: MainWindow) -> None:
    window.tools_wiring.open_tool_window("plex_playlist_repeats")
    page = shown_page(window)
    assert page.view == ARRANGE and page.panel.repeats.isChecked()
    window.tools_wiring.open_tool_window("plex_playlists")
    assert shown_page(window) is page and page.view == BUILD
    assert page.builder is window.tools_wiring._playlists_dialog
    # The new name shows the page as it was left.
    window.tools_wiring.open_tool_window("playlists")
    assert shown_page(window) is page


def test_a_track_menu_opens_build_before_tools_was_ever_shown(window: MainWindow) -> None:
    song = Path("M:/Music/Paper Moons/01 Lantern.mp3")
    window.tools_wiring.open_plex_playlists(paths=(song,))
    page = shown_page(window)
    assert page.view == BUILD and page.builder is not None
    assert page.builder._paths == (song,) and page.builder._from_selection
    # The next selection goes to the same page and builder.
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.open_plex_playlists(paths=(song.with_name("02 Harbor.mp3"),))
    assert shown_page(window) is page


def test_build_made_on_the_open_page_gets_what_every_page_gets(window: MainWindow) -> None:
    window.tools_wiring.open_tool_window("playlists")
    page, built = shown_page(window), []
    window.tools_workspace.widgets_built.connect(built.append)
    page.show_view(BUILD)
    assert page.builder is not None and built == [page.builder]
    assert page.builder.write_blocker is page.write_blocker is not None


@pytest.mark.parametrize(
    ("words", "key"),
    [
        ("playlist shuffle", "playlists"),
        ("repeated tracks", "plex_playlist_repeats"),
        ("plex playlist repeats", "plex_playlist_repeats"),
        ("rule-based playlists", "plex_playlists"),
    ],
)
def test_search_finds_the_tool_by_its_old_words_too(words: str, key: str) -> None:
    found = [match for match in find_tools(words, TOOLS_BY_KEY.values())]
    match = next(match for match in found if match.key == "playlists")
    assert (match.opens or match.key) == key
