"""Small album covers and tracks with no cover are separate decisions in Tools."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QPushButton
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root

from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list import ListBanner


def test_the_small_cover_audit_never_declares_write_a_cover_all_clear(qtbot: Any) -> None:
    opened: list[str] = []
    panel = LibraryCheckup(lambda: None, opened.append)
    qtbot.addWidget(panel)

    def check(found: int) -> None:
        audit = ToolAuditRecord(datetime.now(UTC), found, "Albums with a small cover.")
        panel.show_results(
            {"cover_only": ToolState("ready", "Uses selected tracks", audit=audit)},
            plex_enabled=False,
        )

    check(0)
    assert panel._all_clear == ("Small covers",)
    check(2)
    card = panel._cards["cover_only"]
    assert card.what.text() == "albums with a small cover"
    assert card.count.text() == "2"
    card.findChild(QPushButton, "toolsFindingReview").click()
    assert opened == ["cover_only"]


def test_missing_covers_have_their_own_count_and_route_to_the_exact_tracks(
    tmp_path: Path, qtbot: Any
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_rows(
        engine,
        root,
        [
            {"relative": "Artist/Album/01 Song.mp3", "artwork_count": 0, "album": "Album"},
            {"relative": "Artist/Album/02 Song.mp3", "artwork_count": 1, "album": "Album"},
            {"relative": "Loose/Song.mp3", "artwork_count": 0},
            {"relative": "Other/Still reading.mp3", "metadata_state": "pending"},
        ],
    )
    factory = create_session_factory(engine)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        panel = window.tools_workspace._checkup
        panel.show_results(read_tool_states(factory), plex_enabled=False)
        line = panel.findChild(ListBanner, "toolsMissingCovers")
        assert line is not None and "2 tracks have no cover." in line.text
        assert "1 track has tags not read yet." in line.text
        button = panel.findChild(QPushButton, "toolsShowMissingCovers")
        assert button.isVisibleTo(panel) and button.accessibleName()
        window.library_page.inventory_search_box.setText("never matches")
        button.click()
        assert window.navigation.currentRow() == Workspace.LIBRARY
        assert window.library_workspace.current_track_view == "no_cover"
        model = window.inventory_model
        assert model.total_rows == 2
        assert all("no_cover" in model.record_at(row).needs for row in range(2))
    finally:
        window.close()


def test_unknown_covers_get_a_note_without_a_zero_or_a_repair_action(
    tmp_path: Path, qtbot: Any
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_rows(engine, root, [{"relative": "Reading.mp3", "metadata_state": "pending"}])
    panel = LibraryCheckup(lambda: None, lambda _key: None)
    qtbot.addWidget(panel)
    panel.show_results(read_tool_states(create_session_factory(engine)), plex_enabled=False)
    line = panel.findChild(ListBanner, "toolsMissingCovers")
    assert line is not None and line.text == "1 track has tags not read yet."
    assert panel.findChild(QPushButton, "toolsShowMissingCovers").isHidden()
