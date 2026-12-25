"""0.8.21: one right-click menu on every track list (``ui/track_context_menu.py``).

Right-clicking a file in Library or Review (or any track list) opens a pop-up menu of all
available file and track operations, grouped by related purpose.

* One builder: the groups in a fixed order with a line between them; read-only disables every
  item that changes records or files and says why; an item needing one track is off for several;
  Shift+F10 and the Menu key open it on the selection.
* It adds no operation: every item mirrors an existing button or menu action (the same
  ``click()``), so Library's menu holds every track action of its toolbar and More, and Review's
  every action of its decision row, Approve's menu and More (the parity tests below).
* The Albums view, Duplicates, a tool's results and Activity rows have it too.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from tests.albums_fixtures import seed_tracks
from tests.ui.lazy_pages import build_everything, build_page
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v08x_tools_workspace import FakeTool
from tests.ui.test_v08xl_duplicates_refresh import _drive, _group

from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.pipeline import IdentificationState
from beatneat.domain.scope import ScanRoot
from beatneat.ui import track_menu_controller
from beatneat.ui.activity_workspace import UndoState
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_run import AuditOutcome, ToolRow
from beatneat.ui.track_context_menu import (
    GROUP_TITLES,
    MENU_OBJECT_NAME,
    ONE_TRACK_REASON,
    TrackGroup,
    TrackMenuInstaller,
    TrackMenuItem,
    TrackMenuSpec,
    build_track_menu,
    install_track_menu,
    menu_action,
    menu_groups,
    mirror,
)
from beatneat.ui.track_menu_controller import SAFE_MODE_REASON

# A menu of all available file and track operations: the menu holds the actions
# on the selected tracks. Library's toolbar and More controls that do not act on them stay there:
LIBRARY_WIDE = {
    "librarySelectionClear": "clears the selection",
    "exportLibraryButton": "exports a report or playlist of the whole Library",
    "libraryIntegrityHelpButton": "opens Help",
    "syncPlexFolderButton": "synchronizes the selected library folders, not tracks",
    "approveAllProposalsButton": "approves every proposal of the queue",
    # The library-wide tools (each audits the whole library or a folder):
    "releaseIdsButton": "Release IDs",
    "creditsButton": "Credits",
    "artistNamesButton": "Artist name spellings",
    "commentFramesButton": "Comment frames",
    "plexArtistsButton": "Plex artist items",
    "duplicateAlbumsButton": "Duplicate albums in Plex",
    "folderArtworkButton": "Folder artwork",
    "duplicateCopiesButton": "the duplicate copies tool",
    "convertLosslessButton": "Convert WAV and SHN to FLAC",
    "contentMismatchButton": "Files named as another format",
    "openPlexSetupButton": "Plex setup",
}
# Review's controls the menu reaches by another item with the same handler.
REVIEW_SAME_HANDLER = {
    # Both run review_approvals_controller.keep_selected_unresolved with the same rule.
    "keepSelectedUnresolvedAction": "rejectProposalButton",
}
REVIEW_WIDE = {
    "auditOriginalAlbumsAction": "rechecks every proposal of the queue",
    "recheckFilenameConflictsAction": "rechecks every Ready proposal of the queue",
    # 0.8.62: More > Open Review in a browser opens the whole of Review, not one track.
    "openReviewInBrowserAction": "opens the whole of Review in a browser",
}


# -- the builder ---------------------------------------------------------------------------------


def _item(key: str, group: TrackGroup, **kwargs: Any) -> TrackMenuItem:
    return TrackMenuItem(key=key, group=group, text=key.title(), trigger=lambda: None, **kwargs)


def test_the_groups_show_in_order_with_a_line_between_them(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    items = [
        _item("undo", TrackGroup.UNDO),
        _item("audit", TrackGroup.AUDIO),
        _item("sync", TrackGroup.PLEX),
        _item("rename", TrackGroup.FILES),
        _item("cover", TrackGroup.COVERS),
        _item("approve", TrackGroup.REVIEW_TAGS),
        _item("identify", TrackGroup.IDENTIFY),
        _item("play", TrackGroup.PLAY_SHOW),
        None,
        _item("copy", TrackGroup.PLAY_SHOW),
    ]
    menu = build_track_menu(TrackMenuSpec("test", 1, items), host)

    assert menu.objectName() == MENU_OBJECT_NAME and menu.property("trackList") == "test"
    assert menu_groups(menu) == [
        ["play", "copy"],
        ["identify"],
        ["approve"],
        ["cover"],
        ["rename"],
        ["sync"],
        ["audit"],
        ["undo"],
    ]
    actions = menu.actions()
    assert not actions[0].isSeparator() and not actions[-1].isSeparator()
    assert sum(action.isSeparator() for action in actions) == len(TrackGroup) - 1
    assert [GROUP_TITLES[group] for group in TrackGroup] == [
        "Play and show",
        "Identify and research",
        "Review and tags",
        "Covers",
        "Files",
        "Plex",
        "Audio checks",
        "Undo",
    ]


def test_read_only_disables_every_item_that_changes_records_or_files(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    statuses: list[str] = []
    spec = TrackMenuSpec(
        "test",
        1,
        [
            _item("copy", TrackGroup.PLAY_SHOW),
            _item("identify", TrackGroup.IDENTIFY, changes="records"),
            _item("rename", TrackGroup.FILES, changes="files", tooltip="Rename it."),
        ],
    )
    menu = build_track_menu(
        spec,
        host,
        blocker=lambda _changes: "Read-only: Take over writing to change files.",
        status=statuses.append,
    )

    copy, identify, rename = (menu_action(menu, key) for key in ("copy", "identify", "rename"))
    assert copy is not None and copy.isEnabled()
    for action in (identify, rename):
        assert action is not None and not action.isEnabled()
        assert action.toolTip().startswith("Read-only: Take over writing")
    menu.hovered.emit(rename)
    assert statuses == ["Read-only: Take over writing to change files."]

    # Safe Mode's blocker refuses only what changes files.
    menu = build_track_menu(
        spec, host, blocker=lambda changes: SAFE_MODE_REASON if changes == "files" else None
    )
    assert menu_action(menu, "identify").isEnabled()
    assert menu_action(menu, "rename").toolTip() == SAFE_MODE_REASON


def test_an_item_for_one_track_is_disabled_for_several(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    items = [_item("play", TrackGroup.PLAY_SHOW, single=True), _item("copy", TrackGroup.PLAY_SHOW)]
    one = build_track_menu(TrackMenuSpec("test", 1, items), host)
    several = build_track_menu(TrackMenuSpec("test", 3, items), host)

    assert menu_action(one, "play").isEnabled()
    assert not menu_action(several, "play").isEnabled()
    assert menu_action(several, "play").toolTip() == ONE_TRACK_REASON
    assert menu_action(several, "copy").isEnabled()


def test_a_mirror_runs_its_control_with_its_state_and_leaves_hidden_ones_out(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    clicks: list[str] = []
    button = QPushButton("Approve && Apply", host)
    button.setToolTip("Records the approval.")
    button.clicked.connect(lambda: clicks.append("button"))
    action = QAction("Search MusicBrainz", host)
    action.triggered.connect(lambda: clicks.append("action"))
    hidden = QPushButton("Plex setup", host)
    hidden.hide()

    assert mirror(hidden, key="hidden", group=TrackGroup.PLEX) is None
    assert mirror(None, key="none", group=TrackGroup.PLEX) is None
    item = mirror(button, key="apply", group=TrackGroup.REVIEW_TAGS, changes="files")
    assert item is not None and item.source is button
    assert item.text == "Approve & Apply" and item.tooltip == "Records the approval."
    menu = build_track_menu(
        TrackMenuSpec("test", 1, [item, mirror(action, key="mb", group=TrackGroup.IDENTIFY)]),
        host,
    )
    menu_action(menu, "apply").trigger()
    menu_action(menu, "mb").trigger()
    assert clicks == ["button", "action"]

    button.setEnabled(False)
    disabled = mirror(button, key="apply", group=TrackGroup.REVIEW_TAGS)
    assert disabled is not None and not disabled.enabled
    shown = menu_action(build_track_menu(TrackMenuSpec("t", 1, [disabled]), host), "apply")
    assert shown is not None and not shown.isEnabled()
    action.setVisible(False)
    assert mirror(action, key="mb", group=TrackGroup.IDENTIFY) is None


def test_a_submenu_holds_mirrors_of_its_actions(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    fired: list[str] = []
    source = QAction("Keep the current tags", host)
    source.setObjectName("recordKeepDecisionAction")
    source.triggered.connect(lambda: fired.append("keep"))
    child = mirror(source, key="keep", group=TrackGroup.REVIEW_TAGS, changes="records")
    assert child is not None
    item = TrackMenuItem(
        key="decide",
        group=TrackGroup.REVIEW_TAGS,
        text="Record a decision",
        trigger=lambda: None,
        changes="records",
        children=(child,),
    )
    menu = build_track_menu(TrackMenuSpec("test", 1, [item]), host)
    submenu = menu.findChild(QMenu, "trackMenu_decideMenu")
    assert submenu is not None and menu_action(menu, "decide") is submenu.menuAction()
    menu_action(submenu, "keep").trigger()
    assert fired == ["keep"]


def test_the_menu_key_shift_f10_and_a_right_click_open_it_on_the_selection(qtbot: Any) -> None:
    table = QTableWidget(3, 1)
    qtbot.addWidget(table)
    table.setObjectName("testTracks")
    for row in range(3):
        table.setItem(row, 0, QTableWidgetItem(f"Track {row}"))
    table.show()
    asked: list[int] = []

    def provider() -> TrackMenuSpec | None:
        rows = table.selectionModel().selectedRows()
        asked.append(len(rows))
        return TrackMenuSpec("test", len(rows), [_item("copy", TrackGroup.PLAY_SHOW)])

    installer = install_track_menu(table, provider)
    assert isinstance(installer, TrackMenuInstaller) and installer.parent() is table
    assert table.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    table.selectRow(1)
    table.setFocus()

    QTest.keyClick(table, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
    assert installer.menu is not None and installer.menu.isVisible()
    installer.menu.close()
    QTest.keyClick(table, Qt.Key.Key_Menu)
    assert installer.menu.isVisible()
    installer.menu.close()
    # A plain F10 is not the menu key.
    first = installer.menu
    QTest.keyClick(table, Qt.Key.Key_F10)
    assert installer.menu is first and not first.isVisible()

    position = table.visualRect(table.model().index(2, 0)).center()
    event = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, position, table.viewport().mapToGlobal(position)
    )
    QApplication.sendEvent(table.viewport(), event)
    assert installer.menu is not first and installer.menu.isVisible()
    installer.menu.close()
    # The right-clicked row was outside the selection: it is the selection now.
    assert [index.row() for index in table.selectionModel().selectedRows()] == [2]
    assert asked == [1, 1, 1]


# -- Library and Review --------------------------------------------------------------------------


def _seed_library(session_factory: SessionFactory, root: Path) -> list[Path]:
    paths = [
        root / "Neon Atlas" / "01 - City of Sparks.mp3",
        root / "Neon Atlas" / "02 - Afterglow.mp3",
        root / "Harbor Lights" / "03 - Paper Boats.flac",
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
def window(qtbot: Any, session_factory: SessionFactory, tmp_path: Path) -> MainWindow:
    _seed_library(session_factory, tmp_path / "Music")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.wait(20)
    yield window
    window.writer_lease_controller._database_writer = None
    window.close()


def _sources(spec: TrackMenuSpec | None) -> set[int]:
    assert spec is not None
    found: set[int] = set()
    for item in spec.shown_items():
        for each in (item, *item.children):
            if each.source is not None:
                found.add(id(each.source))
    return found


def _open(window: MainWindow, name: str) -> tuple[QMenu, TrackMenuSpec]:
    installer = window.track_menu_controller.installers[name]
    menu = installer.build()
    assert menu is not None and installer.spec is not None
    return menu, installer.spec


def _assert_group_order(menu: QMenu) -> None:
    order = [group.name.lower() for group in TrackGroup]
    groups = [
        order.index(str(action.property("trackGroup")))
        for action in menu.actions()
        if not action.isSeparator()
    ]
    assert groups == sorted(groups)
    # A line between groups and only there.
    previous: Any = None
    for action in menu.actions():
        if action.isSeparator():
            assert previous is not None
            continue
        group = action.property("trackGroup")
        if previous is not None and previous != group:
            index = menu.actions().index(action)
            assert menu.actions()[index - 1].isSeparator()
        previous = group


def test_library_menu_offers_every_selection_action_of_the_toolbar_and_more(
    window: MainWindow,
) -> None:
    library = window.library_workspace
    window.library_page.inventory_table.selectRow(0)
    menu, spec = _open(window, "library")

    bar = library.selection_actions
    toolbar = [widget for _slot, widget in bar._slots if not widget.isHidden()]
    toolbar += [library.delete_button, library.clear_selection_button]
    # Every More button, hidden ones too (Plex setup shows only while it is due).
    more = [button for _title, buttons in bar.groups for button in buttons]
    mirrored = _sources(spec)
    selection_actions = 0
    for button in toolbar + more:
        assert isinstance(button, QAbstractButton)
        if button.objectName() in LIBRARY_WIDE:
            assert id(button) not in mirrored, button.objectName()
            continue
        if button.isHidden():
            continue  # a hidden control is left out (Deep research belongs to Research)
        assert id(button) in mirrored, button.objectName()
        selection_actions += 1
    assert selection_actions >= 12
    assert {name for name in LIBRARY_WIDE} <= {button.objectName() for button in toolbar + more}
    # Every item that mirrors a button keeps its enabled state.
    for item in spec.shown_items():
        if isinstance(item.source, QAbstractButton) and not item.single:
            action = menu_action(menu, item.key)
            assert action is not None and action.isEnabled() == item.source.isEnabled(), item.key
    _assert_group_order(menu)
    assert menu_groups(menu)[0][:2] == ["play", "open_folder"]
    assert menu_action(menu, "copy_path") is not None
    assert menu_action(menu, "show_in_activity") is not None


def _review_window(qtbot: Any, tmp_path: Path, count: int = 2) -> tuple[MainWindow, list[Path]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "review.sqlite3"))
    library = tmp_path / "library"
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    songs = []
    for index in range(count):
        song = library / f"song-{index}.mp3"
        song.parent.mkdir(parents=True, exist_ok=True)
        song.write_bytes(b"ID3" + b"\x00" * 64)
        _seed_review_candidate(factory, song, title=f"Reviewed {index}", album="Album")
        songs.append(song)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == count, timeout=20_000)
    return window, songs


@pytest.mark.parametrize("tool", ["audio_leveling", "tempo_key"])
def test_audio_tools_from_the_track_menu_use_the_exact_selection(
    window: MainWindow, tool: str
) -> None:
    from beatneat.ui.audio_leveling_page import AudioLevelingPage
    from beatneat.ui.tempo_key_page import TempoKeyPage

    window.library_page.inventory_table.selectAll()
    selected = window.library_actions_controller.selected_inventory_paths()
    assert len(selected) == 3
    menu, _spec = _open(window, "library")
    action = menu_action(menu, tool)
    assert action is not None and action.isEnabled()

    action.trigger()

    assert window.current_workspace() == Workspace.TOOLS
    page = window.tools_workspace.pages.currentWidget()
    expected = AudioLevelingPage if tool == "audio_leveling" else TempoKeyPage
    assert isinstance(page, expected)
    assert page.scope_kind.currentData() == "paths"
    assert page._selected == selected


@pytest.mark.parametrize("acoustid_enabled", [False, True])
def test_review_menu_offers_every_action_of_the_decision_row_approve_and_more(
    qtbot: Any, tmp_path: Path, acoustid_enabled: bool
) -> None:
    window, _songs = _review_window(qtbot, tmp_path)
    try:
        page = window.review_page
        window._user_settings = window._user_settings.model_copy(
            update={"acoustid_contributions_enabled": acoustid_enabled}
        )
        page.review_table.selectRow(0)
        menu, spec = _open(window, "review")
        mirrored = _sources(spec)
        assert (id(page.acoustid_contribution_action) in mirrored) is acoustid_enabled
        names = {id(obj): obj.objectName() for obj in (page.reject_button,)}
        # The last change's Undo (whichever file it changed) and Activity stay in More; the menu
        # offers a file's own Undo when the last change was that file's.
        wide = {
            id(page.undo_file_menu_action),
            id(page.undo_bulk_menu_action),
            id(page.open_apply_history_menu_action),
        }

        def covered(control: Any) -> bool:
            name = control.objectName()
            if name in REVIEW_WIDE or id(control) in wide:
                return id(control) not in mirrored
            same = REVIEW_SAME_HANDLER.get(name)
            if same is not None:
                return any(names.get(source) == same for source in mirrored)
            return id(control) in mirrored

        more = [action for action in page.group_tools_button.menu().actions()]
        controls: list[Any] = []
        for action in more:
            if action.isSeparator() or not action.isVisible():
                continue
            submenu = action.menu()
            if submenu is not None:
                controls.extend(a for a in submenu.actions() if not a.isSeparator())
                continue
            controls.append(action)
        controls.extend(
            action for action in page.approve_menu_button.menu().actions() if action.isVisible()
        )
        row = page.approve_button.parentWidget()
        assert row is not None
        controls.extend(
            button
            for button in (
                page.approve_button,
                page.reject_button,
                page.review_skip_button,
                page.inspector_toggle_button
                if hasattr(page, "inspector_toggle_button")
                else window.review_workspace.inspector_toggle_button,
            )
            if not button.isHidden()
        )
        assert len(controls) >= 15
        missing = [control.text() for control in controls if not covered(control)]
        assert missing == []
        why = window.review_workspace.why_panel
        detail = (
            page.reviewer_decision_panel.revoke_button,
            page.open_provider_source_button,
            page.search_musicbrainz_button,
            page.search_discogs_button,
            page.lookup_cover_art_button,
            page.artist_images_button,
            page.follow_best_artwork_button,
            page.view_full_artwork_button,
            page.choose_artwork_file_button,
            page.use_artwork_url_button,
            page.embed_selected_artwork_button,
            page.write_cover_only_button,
            why.open_evidence_button,
            why.copy_button,
            why.spectrogram_button,
        )
        assert [
            control.text() for control in detail if not control.isHidden() and not covered(control)
        ] == []
        _assert_group_order(menu)
        # Review's keys show beside their items.
        assert menu_action(menu, "approve").text().endswith("\tA")
        assert menu_action(menu, "undo_decision").text().endswith("\tU")
    finally:
        window.close()


def _read_only(window: MainWindow) -> None:
    window.writer_lease_controller._database_writer = SimpleNamespace(state="read_only")


def _assert_writes_ask(menu: QMenu) -> int:
    """0.9.7 (owner ruling): every write item says that this window is read-only; blocked only
    by that, it stays clickable (its click asks to switch). The number that stay clickable."""

    clickable = 0
    for action in menu.actions():
        if action.isSeparator():
            continue
        changes = action.property("changes")
        if changes in {"records", "files"}:
            assert action.toolTip() == (
                "This window is read-only while another BeatNeat process writes. "
                "You can keep reading here. Try again when the other process finishes."
            ), action.objectName()
            clickable += action.isEnabled()
    return clickable


def test_read_only_keeps_write_items_of_library_and_review_clickable_and_says_why(
    qtbot: Any, window: MainWindow, tmp_path: Path
) -> None:
    window.library_page.inventory_table.selectRow(0)
    _read_only(window)
    assert window.database_writer_state == "read_only"
    menu, _spec = _open(window, "library")
    assert _assert_writes_ask(menu) >= 10
    assert menu_action(menu, "copy_path").isEnabled()
    assert menu_action(menu, "open_folder").isEnabled()

    review, _songs = _review_window(qtbot, tmp_path / "review")
    try:
        _read_only(review)
        review.review_page.review_table.selectRow(0)
        menu, _spec = _open(review, "review")
        assert _assert_writes_ask(menu) >= 5  # others wait for something else too
        assert menu_action(menu, "copy_path").isEnabled()
    finally:
        review.writer_lease_controller._database_writer = None
        review.close()


def test_no_selection_lists_library_and_review_actions_with_a_reason(
    qtbot: Any, window: MainWindow, tmp_path: Path
) -> None:
    window.library_page.inventory_table.clearSelection()
    library, _spec = _open(window, "library")
    for key in ("play", "rename", "sync_plex"):
        action = menu_action(library, key)
        assert action is not None and not action.isEnabled()
        assert action.toolTip() == "Select at least one track."

    review, _songs = _review_window(qtbot, tmp_path / "review")
    try:
        review.review_page.review_table.clearSelection()
        menu, _spec = _open(review, "review")
        for key in ("approve", "apply", "skip", "why_proposal"):
            action = menu_action(menu, key)
            assert action is not None and not action.isEnabled()
            assert action.toolTip() == "Select at least one track."
    finally:
        review.close()


def test_verified_server_routes_sync_and_full_auto_for_the_library_selection(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.library_page.inventory_table.selectRow(0)
    _read_only(window)
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_connected", lambda: True)
    monkeypatch.setattr(window.plex_sync_controller, "plex_setup_blocker", lambda: None)
    window.library_actions_controller.update_library_actions()

    menu, _spec = _open(window, "library")
    sync = menu_action(menu, "sync_plex")
    assert sync is not None and sync.isEnabled()
    assert sync.property("changes") == "records"
    assert menu_action(menu, "full_auto").isEnabled()
    assert "verified background server" in menu_action(menu, "full_auto").toolTip()


def test_several_tracks_say_how_many_and_items_for_one_track_are_off(window: MainWindow) -> None:
    table = window.library_page.inventory_table
    table.selectAll()
    menu, _spec = _open(window, "library")

    assert menu_action(menu, "identify").text() == "Identify 3 tracks"
    assert menu_action(menu, "fingerprint").text() == "Fingerprint 3 tracks"
    assert menu_action(menu, "recycle").text() == "Remove 3 from Library…"
    assert menu_action(menu, "rename").text() == "Rename 3 files…"
    assert menu_action(menu, "copy_path").text() == "Copy 3 paths"
    assert not menu_action(menu, "play").isEnabled()
    write_cover = menu_action(menu, "write_cover")
    assert write_cover.isEnabled()
    assert "selected tracks" in write_cover.toolTip()
    # Two folders: no single containing folder to open.
    assert not menu_action(menu, "open_folder").isEnabled()
    assert not menu_action(menu, "show_in_activity").isEnabled()


def test_the_items_run_the_existing_handlers(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = window.library_page.inventory_table
    table.selectRow(0)
    path = window.library_actions_controller.selected_inventory_paths()[0]

    menu, _spec = _open(window, "library")
    menu_action(menu, "copy_path").trigger()
    assert QGuiApplication.clipboard().text() == str(path)

    played: list[Path] = []
    monkeypatch.setattr(
        window, "_desktop_playback", lambda: SimpleNamespace(play=played.append, stop=lambda: None)
    )
    menu, _spec = _open(window, "library")
    menu_action(menu, "play").trigger()
    assert played == [path]

    opened: list[str] = []
    monkeypatch.setattr(
        track_menu_controller.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    menu_action(menu, "open_folder").trigger()
    assert [Path(value) for value in opened] == [path.parent]

    # A mirror clicks its button (its own handler, here replaced by a spy).
    research = window.library_workspace.research_button
    research.clicked.disconnect()
    clicked: list[bool] = []
    research.clicked.connect(lambda: clicked.append(True))
    menu, _spec = _open(window, "library")
    menu_action(menu, "research").trigger()
    assert clicked == [True]

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    menu, _spec = _open(window, "library")
    menu_action(menu, "show_in_activity").trigger()
    assert window.current_workspace() == Workspace.ACTIVITY
    assert window.activity_workspace.search.text() == path.name


def test_library_rename_acts_on_the_library_selection(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "backups"), "path_update_mode": "standardized"}
    )
    window.library_page.inventory_table.selectRow(1)
    asked: list[tuple[tuple[Path, ...], str]] = []
    monkeypatch.setattr(
        window.filename_rename_controller,
        "_rename",
        lambda selected, source: asked.append((selected, source)),
    )
    menu, _spec = _open(window, "library")
    rename = menu_action(menu, "rename")
    assert rename.isEnabled(), rename.toolTip()
    rename.trigger()
    assert asked == [(window.library_actions_controller.selected_inventory_paths(), "Library")]


def test_shift_f10_and_the_menu_key_open_library_and_review_menus(
    qtbot: Any, window: MainWindow, tmp_path: Path
) -> None:
    table = window.library_page.inventory_table
    table.selectRow(0)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
    installer = window.track_menu_controller.installers["library"]
    assert installer.menu is not None and installer.menu.isVisible()
    installer.menu.close()
    QTest.keyClick(table, Qt.Key.Key_Menu)
    assert installer.menu.isVisible() and installer.menu.property("trackList") == "library"
    installer.menu.close()

    review, _songs = _review_window(qtbot, tmp_path / "review")
    try:
        queue = review.review_page.review_table
        queue.selectRow(0)
        queue.setFocus()
        QTest.keyClick(queue, Qt.Key.Key_Menu)
        installer = review.track_menu_controller.installers["review"]
        assert installer.menu is not None and installer.menu.isVisible()
        installer.menu.close()
    finally:
        review.close()


# -- the other lists -----------------------------------------------------------------------------


def test_the_albums_view_and_its_details_have_the_album_actions(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path
) -> None:
    seed_tracks(session_factory, tmp_path / "Music")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.albums_view_button.click()
        controller = window.albums_controller
        qtbot.waitUntil(
            lambda: controller.index is not None and not controller.reading, timeout=20_000
        )
        view = window.albums_view
        model = view.model
        row = next(index for index, entry in enumerate(model.rows) if entry.title == "Glasshouse")
        controller.select_album(model.rows[row].key)
        menu, spec = _open(window, "albums")
        mirrored = _sources(spec)
        bar = view.selection_actions
        buttons = [widget for _slot, widget in bar._slots if not widget.isHidden()]
        buttons += [b for _title, group in bar.groups for b in group if not b.isHidden()]
        buttons.append(view.recycle_button)
        for button in buttons:
            assert id(button) in mirrored, button.objectName()
        _assert_group_order(menu)
        assert menu_action(menu, "show_tracks").text() == "Show in Library"

        list_menu, _ = _open(window, "albumsList")
        assert menu_groups(list_menu) == menu_groups(menu)

        view.details_toggle.setChecked(True)
        qtbot.waitUntil(lambda: bool(view.details.track_lines), timeout=20_000)
        details_menu, details_spec = _open(window, "albumDetails")
        assert id(view.details.choose_cover_button) in _sources(details_spec)
        _assert_group_order(details_menu)

        # Show in Albums, from a track in Tracks: its album, selected (the filter gives way).
        window.library_workspace.tracks_view_button.click()
        table = window.library_page.inventory_table
        model = window.inventory_model
        row = next(
            index
            for index in range(model.rowCount())
            if model.record_at(index).album == "Hymns for Low Water"
        )
        table.selectRow(row)
        menu, _spec = _open(window, "library")
        menu_action(menu, "show_in_albums").trigger()
        qtbot.waitUntil(
            lambda: (
                [entry.title for entry in controller.selected_entries()] == ["Hymns for Low Water"]
            ),
            timeout=20_000,
        )
        assert window.library_workspace.library_view_stack.currentWidget() is view
    finally:
        window.close()


def test_duplicates_groups_and_copies_have_their_actions(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "dup.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    build_page(window, Workspace.DUPLICATES)  # 0.8.x: built when it is first opened
    try:
        _drive(window, qtbot, [_group()])
        workspace = window.duplicates_workspace
        workspace.group_list.setCurrentIndex(workspace.group_list.model().index(0, 0))
        qtbot.waitUntil(lambda: workspace.comparison.view is not None, timeout=5_000)
        menu, spec = _open(window, "duplicateGroups")
        mirrored = _sources(spec)
        comparison = workspace.comparison
        assert id(comparison.remove_button) in mirrored
        assert id(comparison.byte_check_button) in mirrored
        assert menu_action(menu, "copy_path").text() == "Copy 3 paths"
        _assert_group_order(menu)

        card = comparison.cards[1]
        installer = card.findChild(TrackMenuInstaller)
        assert installer is not None
        card_menu = installer.build()
        assert card_menu is not None
        assert id(card.play_button) in _sources(installer.spec)
        mark = menu_action(card_menu, "mark_remove")
        assert mark is not None and mark.text() == "Keep this copy"
    finally:
        window.close()


def test_a_tools_results_play_and_show_the_rows_file(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "tools.sqlite3")))
    qtbot.addWidget(window)
    build_page(window, Workspace.TOOLS)  # 0.8.x: built when it is first opened
    path = str(tmp_path / "Music" / "song.mp3")

    class FileTool(FakeTool):
        rows_are_files = True

        def audit(self, service: Any, progress: Any, is_cancelled: Any) -> AuditOutcome:
            return AuditOutcome(
                rows=(ToolRow(path, ("song.mp3", "x", "1"), "why", choices=("Other",)),),
                headline="1 file",
                read_note="",
                found=1,
            )

    try:
        page = window.tools_workspace.run_page
        page.open_tool(FileTool(), last_audit=None)  # type: ignore[arg-type]
        page.audit_button.click()
        qtbot.waitUntil(lambda: not page.busy and page.table.rowCount() == 1, timeout=10_000)
        page.table.selectRow(0)
        menu, _spec = _open(window, "toolRun")
        assert menu_groups(menu)[0][0] == "play"
        assert menu_action(menu, "choice_0").text() == "Use “Other”"
        menu_action(menu, "copy_path").trigger()
        assert QGuiApplication.clipboard().text() == path
    finally:
        window.close()


def test_an_activity_row_plays_its_tracks_and_offers_its_undo(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "activity.sqlite3")))
    qtbot.addWidget(window)
    path = str(tmp_path / "Music" / "song.mp3")
    try:
        now = datetime.now(UTC)
        entry = ActivityEntry(
            key="bulk:" + "b" * 32,
            kind="tool",
            filters=("file_changes", "tools"),
            title="Repaired credits in 1 file",
            detail="Credits tool",
            at=now,
            first_at=now,
            journal="bulk",
            operation_ids=("b" * 32,),
            count=1,
            writes_files=True,
            undo_operation="library.credits.repair.undo",
            undo_operation_id="b" * 32,
            tracks=(ActivityTrack("Song", "tags written", path),),
        )
        workspace = window.activity_workspace
        workspace.set_feed([entry], now, undo=UndoState(lambda _entry: True))
        row = workspace.row(entry.key)
        assert row is not None and row.track_paths() == (path,)
        installer = row.findChild(TrackMenuInstaller)
        assert installer is not None
        menu = installer.build()
        assert menu is not None
        assert menu_groups(menu) == [
            [
                "play",
                "open_folder",
                "show_in_library",
                "show_in_review",
                "show_in_albums",
                "copy_path",
            ],
            ["undo"],
        ]
        assert id(row.action_button) in _sources(installer.spec)
    finally:
        window.close()


def test_every_list_has_its_menu_and_the_controller_is_a_window_controller(
    window: MainWindow,
) -> None:
    build_everything(window)  # 0.8.x: Duplicates' and Tools' lists come with their pages
    installers = window.track_menu_controller.installers
    assert {
        "library",
        "review",
        "damagedSources",
        "decisions",
        "albums",
        "albumsList",
        "albumDetails",
        "duplicateGroups",
        "lookAlikes",
        "toolRun",
    } <= set(installers)
    assert installers["library"].widget is window.library_page.inventory_table
    assert installers["review"].widget is window.review_page.review_table
    assert window.track_menu_controller.parent() is window


def test_the_retired_tool_windows_rows_play_and_show_their_files_on_the_page(
    qtbot: Any, window: MainWindow, tmp_path: Path
) -> None:
    """The page's file rows keep their track menus. A Plex artist item has no track menu."""

    from beatneat.ui.tool_catalog import ADAPTERS

    song = tmp_path / "Music" / "song.mp3"
    build_page(window, Workspace.TOOLS)
    page = window.tools_workspace.run_page

    def menu_for(key: str, row: ToolRow) -> Any:
        page.open_tool(ADAPTERS[key], last_audit=None)
        page._rows = (row,)
        page._fill_table()
        page.table.selectRow(0)
        installer = page.table.findChild(TrackMenuInstaller)
        assert installer is not None
        return installer.build()

    files = [
        "play",
        "open_folder",
        "show_in_library",
        "show_in_review",
        "show_in_albums",
        "copy_path",
    ]
    copied = {"path": str(song), "status": "copied", "repairable": True}
    menu = menu_for("comment_frames", ToolRow(str(song), ("song.mp3", ""), "why", payload=copied))
    assert menu is not None and menu.property("trackList") == "toolRun"
    assert menu_groups(menu) == [files]
    assert "duplicate_copies" not in ADAPTERS
    # Plex artist items are not files: no track menu.
    assert menu_for("plex_artists", ToolRow("41", ("Artist", "", "", "", ""), "why")) is None


def test_activity_refresh_audits_its_exact_receipt_and_returns_to_activity(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from beatneat.application.media_server_settings import MediaServerConnection
    from beatneat.ui.tool_run import ToolRunPage

    window = MainWindow(create_session_factory(create_database(tmp_path / "activity.sqlite3")))
    qtbot.addWidget(window)
    server = MediaServerConnection(enabled=True)
    window._user_settings = window._user_settings.model_copy(update={"media_server_emby": server})
    receipt = "f" * 32
    at = datetime.now(UTC)
    entry = ActivityEntry(
        key="file:" + receipt,
        kind="tool",
        filters=("file_changes",),
        title="Changed tags",
        detail="Verified",
        at=at,
        first_at=at,
        journal="file",
        operation_ids=(receipt,),
        writes_files=True,
    )
    audits: list[tuple[str, str]] = []

    def audit(page: ToolRunPage) -> None:
        audits.append((page.filter_value("scope"), page.filter_value("scope_value")))

    monkeypatch.setattr(ToolRunPage, "audit", audit)
    try:
        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        workspace = window.activity_workspace
        workspace.set_feed([entry], at)
        row = workspace.row(entry.key)
        assert row is not None
        installer = row.findChild(TrackMenuInstaller)
        assert installer is not None
        menu = installer.build()
        assert menu is not None
        menu_action(menu, "review_server_refresh").trigger()
        assert audits == [("one", receipt)]
        assert window.current_workspace() == Workspace.TOOLS
        window.tools_workspace.run_page.back_button.click()
        assert window.current_workspace() == Workspace.ACTIVITY
    finally:
        window.close()


def test_paid_recognition_menu_offers_only_one_unidentified_track_in_writable_desktop(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.library_page.inventory_table.selectRow(0)
    actions = window.library_actions_controller
    selected = actions.selected_inventory_records(limit=1)[0]
    unresolved = replace(selected, identification_state=IdentificationState.UNRESOLVED)
    calls: list[Path] = []
    monkeypatch.setattr(window.track_menu_controller, "_open_recognition", calls.append)
    monkeypatch.setattr(actions, "selected_inventory_records", lambda *, limit: (unresolved,))

    menu, _ = _open(window, "library")
    assert menu_action(menu, "recognition") is None
    window._user_settings = window._user_settings.model_copy(
        update={"commercial_recognition": "on", "online_lookup_enabled": False}
    )
    menu, _ = _open(window, "library")
    action = menu_action(menu, "recognition")
    assert action is not None and not action.isEnabled()
    assert "Network privacy" in action.toolTip()

    window._user_settings = window._user_settings.model_copy(update={"online_lookup_enabled": True})
    menu, _ = _open(window, "library")
    action = menu_action(menu, "recognition")
    assert action is not None and action.isEnabled()
    action.trigger()
    assert calls == [unresolved.path]

    _read_only(window)
    menu, _ = _open(window, "library")
    action = menu_action(menu, "recognition")
    assert action is not None and not action.isEnabled()
    monkeypatch.setattr(
        actions,
        "selected_inventory_records",
        lambda *, limit: (replace(unresolved, candidate_count=1),),
    )
    menu, _ = _open(window, "library")
    assert menu_action(menu, "recognition") is None
