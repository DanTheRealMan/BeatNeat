"""Desktop integration for Folder artwork and its restart-safe history."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QPushButton
from tests.unit.application.test_v0743_folder_art import write_track

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_text import folder_art_attention_notice


def test_main_window_opens_folder_artwork_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "folderArtworkButton")
    assert button is not None and button.accessibleName()
    button.click()
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == "folder_art"
    assert page.origin == "Library"
    assert window.tools_workspace.pages.currentWidget() is page


def test_albums_lands_on_the_selected_folder_and_back_returns_to_library(
    qtbot: Any, tmp_path: Path
) -> None:
    folder = tmp_path / "Music" / "An album"
    write_track(folder / "01 Song.mp3", album="An album", artist="Example Act")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page._open_folder_art_for(folder)
    page = window.tools_workspace.run_page
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy)
    assert page.origin == "Albums"
    assert page.filter_value("folder") == str(folder)
    assert [row.key for row in page.rows] == [str(folder)]
    page.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY


def test_full_auto_and_plex_sync_notices_name_the_folder_artwork_action(
    qtbot: Any, tmp_path: Path
) -> None:
    attention = {"folder_count": 2, "track_count": 5, "message": "5 written track(s) ..."}
    assert folder_art_attention_notice(attention) == (
        "5 tracks in 2 mixed-album folders whose folder artwork Plex shows on every album "
        "(Tools > Folder artwork)"
    )
    assert folder_art_attention_notice({"folder_count": 0}) is None
    assert folder_art_attention_notice(None) is None

    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "Song.mp3"
    panel.begin((path,))
    panel.apply_event({"event": "folder_art_attention", "message": "Quarantine Club Style art"})
    panel.set_finished(
        {"count": 1, "applied_count": 1, "items": [], "folder_art_attention": attention}
    )
    assert "2 mixed-album folders" in panel.summary_label.text()
    assert "Folder artwork" in panel.summary_label.text()


def test_history_labels_folder_art_and_keeps_older_removals_visible(
    qtbot: Any, tmp_path: Path
) -> None:
    from tests.unit.db.test_v0743_recovery_lookup import _add_folder_art_events

    from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(session_factory)
    store.append(
        operation_id="a" * 32,
        transaction_kind="library_delete",
        event_type="STARTED",
        source_path=tmp_path / "Copy.mp3",
        message="Confirmed recoverable Library deletion started.",
    )
    _add_folder_art_events(engine, count=120)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.history_controller.reload_operation_history()
    model = window.history_controller.operation_history_model
    operations = [model.item(row, 0).text() for row in range(model.rowCount())]
    assert "Library Delete" in operations
    assert "Folder Artwork Quarantine" in operations
