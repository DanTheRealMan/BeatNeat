"""Desktop: Tools > Plex > Duplicate albums over a synthetic Plex library (0.7.44).

0.8.37 (part RD2): the Duplicate Albums window retired onto the
five-step tool page, with every option it had (the artists and proposal filters, Load more, the
group in full, the merge journal, the Various Artists splits); these tests drive the page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton
from tests.ui.tool_pages import cell, idle, log, open_page, preview, run_menu_action
from tests.unit.automation.test_v0744_plex_album_duplicates import _library

from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_details import album_group_details_text, proposal_text
from beatneat.ui.tool_adapters_plex import AlbumDuplicatesTool
from beatneat.ui.tool_run import ToolRunPage


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_album_catalog_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0,))


def _row(page: ToolRunPage, album: str) -> int:
    for row in range(page.table.rowCount()):
        if cell(page, row, 2) == album and cell(page, row, 1) != "Various Artists":
            return row
    raise AssertionError(album)


def _key(page: ToolRunPage, album: str) -> str:
    return next(
        row.key for row in page.rows if row.cells[1] == album and row.cells[0] != "Various Artists"
    )


def test_page_audits_previews_merges_and_lists_the_journal(qtbot: Any, tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    page, specs = open_page(qtbot, service, AlbumDuplicatesTool())
    assert page.title_label.text() == "Duplicate albums"
    assert page.full_tool_button.isHidden()
    status = page.findChild(QComboBox, "toolRunFilter_status")
    assert isinstance(status, QComboBox) and status.currentData() == "all"
    assert not page.preview_button.isEnabled()

    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 4)
    assert "4 duplicate groups" in log(page)
    revolver = _row(page, "Revolver")
    assert cell(page, revolver, 3) == "3"
    assert cell(page, revolver, 7) == "Merge 2 into 201"
    queen = _row(page, "Greatest Hits")
    assert cell(page, queen, 7) == "Keep separate: different Plex releases"
    assert page.select_key(_key(page, "Revolver"))
    details = page.details.toPlainText()
    assert "Album 201 (primary)" in details and "album_artist" in details

    preview(qtbot, page, [_key(page, "Revolver")])
    page.apply_button.click()
    idle(qtbot, page, lambda: "Merged and verified" in page.message_label.text())
    (spec,) = specs
    assert spec.eyebrow == "Changes Plex" and "No automatic Undo" in spec.reversibility
    assert plex.merges == [("201", ["202", "203"])]
    assert "Merged and verified 1 group in Plex." in page.message_label.text()
    assert "merged and verified" in log(page)
    assert not page.undo_button.isVisible()  # a Plex merge has no automatic Undo
    idle(qtbot, page, lambda: len(page.rows) >= 3)

    run_menu_action(qtbot, page, "journal")
    idle(qtbot, page, lambda: "journaled merge" in page.message_label.text())
    assert "VERIFIED" in log(page)


def test_declined_confirmation_sends_nothing_and_pages_load_more(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _library_root = _library(tmp_path)
    monkeypatch.setattr("beatneat.ui.tool_adapters_plex.ALBUM_PAGE", 2)
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool(), confirm=lambda _spec: False)

    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 2)
    assert page.load_more_button.isVisible()
    page.load_more_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 4)
    assert not page.load_more_button.isVisible()

    preview(qtbot, page)
    page.apply_button.click()
    idle(qtbot, page, lambda: "cancelled" in page.message_label.text())
    assert plex.merges == [] and plex.writes() == []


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
    assert {row.cells[0] for row in page.rows} == {"The Beatles", "DJ Skribble"}


def test_the_audit_pauses_and_continue_reads_the_page_again(qtbot: Any, tmp_path: Path) -> None:
    import threading

    service, _plex, _library_root = _library(tmp_path)
    audit = service.audit_plex_album_duplicates
    calls: list[int] = []
    waiting, go = threading.Event(), threading.Event()

    def held_once(**arguments: Any) -> Any:
        calls.append(int(arguments.get("offset") or 0))
        if len(calls) == 1:
            waiting.set()
            assert go.wait(30)
            arguments["progress"](1, 4, "reading the album catalog")  # stops here, paused
        return audit(**arguments)

    service.audit_plex_album_duplicates = held_once  # type: ignore[method-assign]
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool())
    page.audit_button.click()
    assert waiting.wait(30)
    assert page.pause_button.isVisible() and page.cancel_button.isVisible()
    page.pause_button.click()
    go.set()
    idle(qtbot, page, lambda: page.audit_run.state == "paused")
    assert page.rows == () and page.continue_button.isVisible()
    page.continue_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 4)
    assert calls == [0, 0] and page.audit_run.state == "finished"
