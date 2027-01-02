"""0.8.10: the refreshed Library workspace.

One header line (the library folder chooser, the pipeline counts, Scan now); one filter row
(Filter tracks, State, Format); one selection bar (Identify, Research album, Play, Show in Review,
More with every other action, Move to the Recycle Bin…); the table's own columns (Title, Artist,
Album, Year, Length, Format, State, Folder) with neutral rows and a State badge; the track details;
every write through the one structured confirmation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
from tests.ui.lazy_pages import build_page

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.ui.design_system import STATE_BY_KEY, STATE_KEY_ROLE
from beatneat.ui.library_labels import badge_word
from beatneat.ui.library_page import LibraryPage
from beatneat.ui.library_workspace import (
    DETAIL_COLUMN_COUNT,
    INVENTORY_COVER_COLUMN,
    INVENTORY_FOLDER_COLUMN,
    INVENTORY_FORMAT_COLUMN,
    INVENTORY_LENGTH_COLUMN,
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    INVENTORY_YEAR_COLUMN,
    SelectionActionBar,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner

# Every Library action of 0.8.5 and where it is now: the selection bar, More, or the header.
SELECTION_BAR = (
    "identifySelectedButton",
    "researchSelectedButton",
    "editLibraryTagsButton",
    "playSelectedTrackButton",
    "showInReviewButton",
)
MORE_MENU = (
    "fingerprintSelectedButton",
    "processLibraryButton",
    "fullAutoProcessButton",
    "auditSelectedButton",
    "repairTruncatedFramesButton",
    "convertLosslessButton",
    "contentMismatchButton",
    "coverOnlyButton",
    "syncPlexButton",
    "syncPlexFolderButton",
    "plexArtistsButton",
    "duplicateAlbumsButton",
    "folderArtworkButton",
    "artistNamesButton",
    "releaseIdsButton",
    "creditsButton",
    "commentFramesButton",
    "duplicateCopiesButton",
    "exportLibraryButton",
)


def _seed(session_factory: SessionFactory, root: Path) -> list[Path]:
    paths = [
        root / "Neon Atlas" / "Afterglow" / "01 - City of Sparks.mp3",
        root / "Harbor Lights" / "Low Tide Radio" / "02 - Paper Boats.flac",
        root / "Downloads" / "track.mp3",
    ]
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        for index, path in enumerate(paths):
            inventory.upsert_discovered_file(
                path=path, size_bytes=1000 + index, modified_time_ns=index, status="ok"
            )
        session.commit()
    return paths


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    yield window
    window.close()


def test_the_header_names_the_folders_counts_and_scan_now(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    workspace = window.library_workspace
    assert workspace.folder_button.text() == "Add"
    assert window.library_page.scan_button.text() == "Scan now"
    window.close()

    root = tmp_path / "Music"
    _seed(session_factory, root)
    with session_factory() as session:
        RootRepository(session).upsert_root(
            ScanRoot(tmp_path / "More", recursive=True), available=True
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    workspace = window.library_workspace

    assert set(workspace.folder_buttons) == {root, tmp_path / "More"}
    workspace.folder_button.folder_menu.aboutToShow.emit()
    names = {action.objectName() for action in workspace.folder_button.folder_menu.actions()}
    assert {"libraryAddFolderAction", "libraryAddFilesAction", "libraryFolderListAction"} <= names
    assert not workspace.scope_panel.isHidden()
    assert not workspace.folder_panel.isHidden()
    folder_list = next(
        action
        for action in workspace.folder_button.folder_menu.actions()
        if action.objectName() == "libraryFolderListAction"
    )
    folder_list.trigger()
    assert workspace.folder_panel.isHidden()
    assert not workspace.scope_panel.isHidden()
    folder_list.trigger()
    assert not workspace.folder_panel.isHidden()
    counts = workspace.pipeline_counts.buttons
    assert [
        counts[key].text() for key in ("scanned", "fingerprinted", "identified", "to_review")
    ] == [
        "3 scanned",
        "0 fingerprinted",
        "0 identified",
        "0 to review",
    ]
    window.close()


def test_each_count_opens_its_tracks_and_to_review_opens_review(window: MainWindow) -> None:
    counts = window.library_workspace.pipeline_counts.buttons

    counts["fingerprinted"].click()
    assert window.library_page.inventory_pipeline_filter.currentData() == "fingerprinted"
    counts["identified"].click()
    assert window.library_page.inventory_pipeline_filter.currentData() == "identified"
    counts["scanned"].click()
    assert window.library_page.inventory_pipeline_filter.currentData() == "all"
    counts["to_review"].click()
    assert window.current_workspace() == Workspace.REVIEW


def test_views_and_folders_share_the_library_rail(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    _seed(session_factory, tmp_path / "Music")
    with session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(metadata_state="read", artwork_count=1))
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "02 - Paper Boats.flac")
            .values(artwork_count=0)
        )
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    workspace = window.library_workspace

    assert workspace.scope_panel.isVisible()
    assert workspace.scope_panel.isAncestorOf(workspace.scope_view)
    assert workspace.scope_panel.isAncestorOf(workspace.add_button)
    assert workspace.track_view_buttons["all"].isChecked()
    no_cover = workspace.track_view_buttons["no_cover"]
    assert no_cover.accessibleName() == "No cover, 1 track"
    no_cover.click()
    qtbot.waitUntil(lambda: window.inventory_model.total_rows == 1)
    assert window.inventory_model.record_at(0).filename == "02 - Paper Boats.flac"
    window.library_page.clear_inventory_filters()
    assert workspace.track_view_buttons["all"].isChecked()
    qtbot.waitUntil(lambda: window.inventory_model.total_rows == 3)
    window.close()


def test_one_selection_bar_with_more_and_the_recycle_bin(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    _seed(session_factory, tmp_path / "Music")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.wait(50)
    workspace = window.library_workspace
    bar = window.findChild(SelectionActionBar, "librarySelectionActions")
    assert bar is not None
    assert workspace.selection_bar.geometry().top() >= workspace.table_splitter.geometry().bottom()

    shown = [widget.objectName() for _slot, widget in bar._slots if not widget.isHidden()]
    assert shown == list(SELECTION_BAR)
    assert window.library_page.identify_button.property("kind") == "primary"
    assert window.library_page.research_selected_button.text() == "Research album"
    assert window.library_page.delete_library_files_button.property("kind") == "remove"
    assert bar.more_button.isVisible()
    bar.more_menu.aboutToShow.emit()
    listed = {
        item.objectName()
        for action in bar.more_menu.actions()
        for item in (action.menu().actions() if action.menu() else [action])
    }
    for name in MORE_MENU:
        assert f"{name}MenuAction" in listed, name
        button = window.findChild(QPushButton, name)
        assert button is not None and button.window() is window

    window.library_page.inventory_table.selectRow(0)
    assert workspace.selection_count_label.text() == "1 selected"
    assert workspace.selection_bar.property("hasSelection") is True
    assert window.library_page.delete_library_files_button.text() == "Remove 1 from Library…"
    workspace.clear_selection_button.click()
    assert workspace.selection_count_label.text() == "No tracks selected"
    window.close()


def test_the_table_shows_the_library_columns_with_neutral_rows(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    root = tmp_path / "Music"
    paths = _seed(session_factory, root)
    with session_factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(paths[0]))
            .values(metadata_state="read", artwork_count=0, duration_seconds=183.0)
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    table = window.library_page.inventory_table
    header = window.library_page.inventory_header
    model = window.inventory_model

    visual = [
        header.logicalIndex(position)
        for position in range(header.count())
        if not header.isSectionHidden(header.logicalIndex(position))
    ]
    assert [model.headerData(column, Qt.Orientation.Horizontal) for column in visual] == [
        "Select",
        "Cover",
        "Title",
        "Artist",
        "Album",
        "Year",
        "Length",
        "Quality",
        "State",
        "Needs",
    ]
    assert header.checkbox_section == visual[0]
    assert table.isColumnHidden(INVENTORY_FOLDER_COLUMN)
    assert all(table.isColumnHidden(column) for column in range(DETAIL_COLUMN_COUNT))
    row = next(row for row in range(model.rowCount()) if model.record_at(row).path == paths[0])
    folder = model.index(row, INVENTORY_FOLDER_COLUMN)
    assert model.data(folder) == str(Path("Neon Atlas") / "Afterglow")
    assert model.data(folder, Qt.ItemDataRole.ToolTipRole) == str(paths[0])
    assert model.data(model.index(row, INVENTORY_TITLE_COLUMN)) == paths[0].name
    assert model.data(model.index(row, INVENTORY_YEAR_COLUMN)) == "—"
    length = model.index(row, INVENTORY_LENGTH_COLUMN)
    assert model.data(length) == "183.0 s"
    model.set_duration_display("minutes_seconds")
    assert model.data(length) == "3:03"
    assert model.data(model.index(row, INVENTORY_FORMAT_COLUMN)) == "MP3"
    assert "No title" in model.data(model.index(row, visual[-1]))
    check = model.index(row, visual[0])
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.waitUntil(table.isVisible)
    table.clearSelection()
    table.scrollTo(check)
    assert table.indexAt(table.visualRect(check).center()) == check
    qtbot.mouseClick(
        table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(check).center()
    )
    assert model.data(check, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    qtbot.mouseClick(
        table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(check).center()
    )
    assert model.data(check, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    state = model.data(model.index(row, INVENTORY_STATE_COLUMN), STATE_KEY_ROLE)
    assert state in STATE_BY_KEY
    assert model.data(model.index(row, INVENTORY_STATE_COLUMN)) == badge_word(state) == "Scanned"
    assert model.data(model.index(row, 4), Qt.ItemDataRole.BackgroundRole) is None
    # The column menu shows a detail column, and Title can never be hidden.
    menu = window.library_workspace.column_menu()
    actions = {action.objectName(): action for action in menu.actions()}
    assert not actions[f"libraryColumnAction{INVENTORY_TITLE_COLUMN}"].isEnabled()
    actions["libraryColumnAction3"].setChecked(True)
    assert not table.isColumnHidden(3)
    window.close()


def test_the_format_and_state_filters(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    paths = _seed(session_factory, tmp_path / "Music")
    with session_factory() as session:
        InventoryRepository(session).mark_fingerprint_ready(
            paths[0], fingerprint="algorithm-2", duration_seconds=180
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    model = window.inventory_model

    window.library_page.inventory_format_filter.setCurrentIndex(
        window.library_page.inventory_format_filter.findText("FLAC")
    )
    assert [model.record_at(row).path for row in range(model.rowCount())] == [paths[1]]
    assert window.library_page.inventory_filter_count.text() == "1 of 3 tracks"
    window.library_page.clear_inventory_filters_button.click()
    assert model.rowCount() == 3
    window.library_page.inventory_pipeline_filter.setCurrentIndex(
        window.library_page.inventory_pipeline_filter.findData("fingerprinted")
    )
    assert [model.record_at(row).path for row in range(model.rowCount())] == [paths[0]]
    assert window.library_workspace.pipeline_counts.buttons["fingerprinted"].text() == (
        "1 fingerprinted"
    )
    window.close()

    with session_factory() as session:
        count = InventoryRepository(session).count(
            inventory_filter=InventoryFilter(formats=("flac", "MP3"))
        )
    assert count == 3
    with pytest.raises(ValueError):
        InventoryFilter(formats=("../x",))


def test_show_in_review_and_the_track_details(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    paths = _seed(session_factory, tmp_path / "Music")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    workspace = window.library_workspace
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    window.library_page.inventory_table.selectRow(0)
    assert not window.library_page.show_in_review_button.isEnabled()
    assert "waits in Review" in window.library_page.show_in_review_button.toolTip()

    assert workspace.track_details_toggle.isChecked()
    qtbot.waitUntil(workspace.track_details.isVisible)
    workspace.track_details_toggle.click()
    assert not workspace.track_details.isVisible()
    workspace.track_details_toggle.click()
    qtbot.waitUntil(lambda: workspace.track_details.isVisible())
    labels = [label for label, _value in workspace.track_details.fields]
    assert labels[0] == "Full path" and "Integrity" in labels and "State" in labels
    record = window.inventory_model.record_at(0)
    assert workspace.track_details.fields[0][1] == str(record.path)
    assert record.path in paths
    window.close()


def test_track_shortcuts_search_play_open_details_and_edit_tags(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(session_factory, tmp_path / "Music")
    actions: list[str] = []
    monkeypatch.setattr(
        MainWindow, "_play_selected_inventory_file", lambda _self: actions.append("play")
    )
    monkeypatch.setattr(LibraryPage, "open_tag_editor", lambda _self: actions.append("edit"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    workspace = window.library_workspace
    opened: list[object] = []
    table = workspace.inventory_table
    table.file_activated.connect(opened.append)
    table.setCurrentIndex(window.inventory_model.index(0, INVENTORY_TITLE_COLUMN))
    workspace.track_details_toggle.setChecked(False)
    table.setFocus()
    QApplication.processEvents()

    qtbot.keyClick(table, Qt.Key.Key_Return)
    assert workspace.track_details.isVisible()
    assert workspace.track_details.hasFocus()
    assert opened == []

    table.setFocus()
    qtbot.keyClick(table, Qt.Key.Key_Space)
    qtbot.keyClick(table, Qt.Key.Key_F2)
    assert actions == ["play", "edit"]
    qtbot.keyClick(table, Qt.Key.Key_Slash)
    assert workspace.inventory_search_box.hasFocus()
    window.close()


def test_library_view_settings_supply_initial_display_and_recent_window(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from beatneat.config import UserSettings

    paths = _seed(session_factory, tmp_path / "Music")
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=paths[0], size_bytes=200, modified_time_ns=300, status="ok", observed_by_scan=True
        )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            library_track_details_open=False,
            library_track_cover_thumbnails=False,
            library_recent_changes_days=7,
            library_recent_changes_include_outside=True,
        ),
    )
    qtbot.addWidget(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        workspace = window.library_workspace
        assert not workspace.track_details_toggle.isChecked()
        assert workspace.inventory_table.isColumnHidden(INVENTORY_COVER_COLUMN)
        workspace.track_view_buttons["recently_changed"].click()
        browse = window.inventory_model.inventory_filter.browse
        assert (browse.view, browse.recent_days) == ("recently_changed", 7)
        assert browse.recent_include_outside is True
        model = window.inventory_model
        assert model.rowCount() == 1
        assert "Changed outside BeatNeat" in model.data(model.index(0, INVENTORY_NEEDS_COLUMN))
        workspace.track_details_toggle.setChecked(True)
        workspace.inventory_table.selectRow(0)
        qtbot.waitUntil(
            lambda: any(
                "Changed outside BeatNeat" in field for field in workspace.track_details.fields
            )
        )
    finally:
        window.close()


def test_move_to_the_recycle_bin_asks_once_with_the_remove_confirmation(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "Music"
    paths = _seed(session_factory, root)
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(
        update={"local_removal_destination": "windows_recycle_bin"}
    )
    asked: list[tuple[str, str]] = []

    def question(_parent: object, title: str, text: str, *_args: object) -> object:
        asked.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(
        window,
        "_automation_service_for_window",
        lambda: type(
            "Fake",
            (),
            {
                "preview_library_delete": lambda _self, files: {
                    "file_count": len(files),
                    "total_bytes": 10,
                    "confirmation_id": "c",
                    "removal_destinations": {str(path): "windows_recycle_bin" for path in files},
                }
            },
        )(),
    )
    window.library_page.inventory_table.selectRow(0)

    window.library_page.delete_library_files_button.click()
    qtbot.waitUntil(lambda: bool(asked))
    qtbot.waitUntil(lambda: window._library_delete_thread is None)

    assert [title for title, _text in asked] == ["Remove 1 file"]
    assert "Windows Recycle Bin" in asked[0][1]
    window.close()


def test_closing_the_window_with_the_selection_bar_raises_nothing(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.close()
    QApplication.processEvents()


def test_each_row_has_one_honest_state_word(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    from dataclasses import replace

    from beatneat.domain.pipeline import (
        FingerprintState,
        IdentificationState,
        MetadataState,
        ProviderLookupState,
        ReviewState,
    )
    from beatneat.ui.inventory_table_model import inventory_state_key

    paths = _seed(session_factory, tmp_path / "Music")
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(paths[0])
    assert record is not None
    read = replace(record, metadata_state=MetadataState.READ)
    identified = replace(read, identification_state=IdentificationState.IDENTIFIED)

    assert inventory_state_key(replace(record, metadata_state=MetadataState.PENDING)) == (
        "not_started"
    )
    assert inventory_state_key(read) == "read"
    assert inventory_state_key(identified) == "up_to_date"
    assert inventory_state_key(replace(identified, review_state=ReviewState.REQUIRED)) == "ready"
    assert inventory_state_key(replace(identified, review_state=ReviewState.APPROVED)) == (
        "approved"
    )
    assert inventory_state_key(replace(identified, applied=True)) == "applied"
    assert (
        inventory_state_key(replace(read, provider_lookup_state=ProviderLookupState.NO_MATCH))
        == "no_match"
    )
    assert (
        inventory_state_key(
            replace(read, provider_lookup_state=ProviderLookupState.FAILED_RETRYABLE)
        )
        == "retryable"
    )
    assert (
        inventory_state_key(replace(read, identification_state=IdentificationState.UNRESOLVED))
        == "unresolved"
    )
    assert inventory_state_key(replace(read, fingerprint_state=FingerprintState.BLOCKED)) == (
        "blocked"
    )
    assert inventory_state_key(replace(read, fingerprint_state=FingerprintState.FAILED)) == (
        "failed"
    )


def test_library_more_and_tools_open_the_same_tools(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from beatneat.ui.leveling_workbench import LevelingWorkbench
    from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    track = tmp_path / "selected.mp3"
    with session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=track, size_bytes=100, modified_time_ns=1, status="ok"
        )

    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    build_page(window, Workspace.TOOLS)  # 0.8.x: built when it is first opened
    tools = window.tools_workspace
    run_tools = {entry.key for entry in TOOLS_BY_KEY.values() if entry.opens == "run"}
    assert run_tools == {
        "artist_names",
        "release_ids",
        "credits",
        "comment_frames",
        "content_mismatch",
        # 0.8.37 part QX: compares the whole Library with its backup copies, not a Library
        # selection, so it opens from Tools only.
        "backup_compare",
        # 0.8.61: an artist's missing albums open from a track's or an album's right-click menu
        # (Missing albums of this artist…) and from Tools, not from Library > More.
        "missing_albums",
        # 0.8.63: approvals a failed Apply marked as used (Tools and its notice only).
        "rolled_back_approvals",
        # 0.8.37 (part RD2, 6A stage 2).
        "plex_artists",
        "album_duplicates",
        "audio_leveling",
        "tempo_key",
        "mood",
        "genres",
        "research",
        "folder_art",
        "cover_only",
        "plex_sidecars",
        "media_servers",
        "cover_facts",
        "decode_verify",
        "integrity",
        # 0.9.10: the four audio repairs are one tool, and Integrity check took in Check files
        # again (their old keys still open them).
        "repair_files",
        # 0.9.1: finds songs to trim in the whole Library or a folder (Tools only).
        "audio_trim",
        "changed_files",
        # 0.9.11: took in Plex playlists and Plex playlist repeats (their old keys still open it).
        "playlists",
        "plex_sync",
        # 0.9.11: opens from Tools and from the right-click menu of tracks.
        "sound_workshop",
        # 0.9.13: opens from Tools and from the right-click menu of tracks.
        "split_album",
    }

    # These Library > More shortcuts share the same tool page as their Tools entries.
    for name, key in (
        ("artistNamesButton", "artist_names"),
        ("releaseIdsButton", "release_ids"),
        ("creditsButton", "credits"),
        ("commentFramesButton", "comment_frames"),
        ("contentMismatchButton", "content_mismatch"),
        ("plexArtistsButton", "plex_artists"),
        ("duplicateAlbumsButton", "album_duplicates"),
    ):
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        button = window.findChild(QPushButton, name)
        assert button is not None
        button.click()
        repair = key in {"release_ids", "credits", "comment_frames"}
        assert window.navigation.currentRow() == (Workspace.ACTIVITY if repair else Workspace.TOOLS)
        page = tools.current_moved_page() if repair else tools.run_page
        assert page.adapter is not None and page.adapter.key == key
        tools.show_list()

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)
    selected = window.library_actions_controller.selected_inventory_paths()
    assert selected == (track,)
    leveling = window.findChild(QPushButton, "audioLevelingButton")
    assert leveling is not None
    leveling.click()
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = tools.pages.currentWidget()
    assert isinstance(page, LevelingWorkbench)
    assert page.tracks.value == "paths"
    assert page.tracks.selected == selected
    page.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY

    musical_tags = window.findChild(QPushButton, "tempoKeyButton")
    assert musical_tags is not None
    musical_tags.click()
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = tools.pages.currentWidget()
    assert isinstance(page, TempoKeyWorkbench)
    assert page.tracks.value == "paths"
    assert page.tracks.selected == selected
    page.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY

    # The duplicate tools stay in Duplicates > More; a row of Tools opens Duplicates (0.9.9).
    duplicates = tools.list_page.duplicates_row
    assert duplicates is not None and "Broken albums" in duplicates.accessibleDescription()
    duplicates.click()
    assert window.navigation.currentRow() == Workspace.DUPLICATES
    menu_items = {action.objectName() for action in window.duplicates_workspace.more_menu.actions()}
    assert {"duplicatesBrokenAlbumsAction", "duplicatesRepairPlaylistsAction"} <= menu_items
    # 0.8.63: the pages' plans and the track's reads this test started have ended before it does.
    qtbot.waitUntil(
        lambda: not any(runner.busy for runner in window.findChildren(TaskRunner)), timeout=20_000
    )
    window.close()
