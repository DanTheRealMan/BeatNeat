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
from PySide6.QtCore import QPoint, Qt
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
from tests.ui.look_alikes_pages import check_look_alikes, seed_look_alikes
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


@pytest.mark.parametrize("via_viewport", [True, False])
def test_native_keyboard_menu_ignores_the_row_under_its_position(
    qtbot: Any, via_viewport: bool
) -> None:
    table = QTableWidget(3, 1)
    qtbot.addWidget(table)
    for row in range(3):
        table.setItem(row, 0, QTableWidgetItem(f"Track {row}"))
    table.setCurrentCell(0, 0)
    table.item(2, 0).setSelected(True)
    asked: list[list[int]] = []

    def provider() -> TrackMenuSpec:
        rows = sorted(index.row() for index in table.selectionModel().selectedRows())
        asked.append(rows)
        return TrackMenuSpec("test", len(rows), [_item("copy", TrackGroup.PLAY_SHOW)])

    installer = install_track_menu(table, provider)
    position = table.visualRect(table.model().index(1, 0)).center()
    target = table.viewport() if via_viewport else table
    event = QContextMenuEvent(
        QContextMenuEvent.Reason.Keyboard, position, target.mapToGlobal(position)
    )
    QApplication.sendEvent(target, event)
    assert installer.menu is not None
    installer.menu.close()
    assert asked == [[0, 2]]
    assert sorted(index.row() for index in table.selectionModel().selectedRows()) == [0, 2]

    table.clearSelection()
    assert table.currentRow() == 0
    QTest.keyClick(table, Qt.Key.Key_Menu)
    # Windows can follow the key press with a native context request over another row.
    QApplication.sendEvent(target, event)
    installer.menu.close()
    assert asked == [[0, 2], [0]]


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
    from beatneat.ui.leveling_workbench import LevelingWorkbench
    from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench

    window.library_page.inventory_table.selectAll()
    selected = window.library_actions_controller.selected_inventory_paths()
    assert len(selected) == 3
    menu, _spec = _open(window, "library")
    action = menu_action(menu, tool)
    assert action is not None and action.isEnabled()

    action.trigger()

    assert window.current_workspace() == Workspace.TOOLS
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, LevelingWorkbench | TempoKeyWorkbench)
    # 0.9.11: Audio leveling is a page of the Sound workshop.
    assert page.key == {"audio_leveling": "sound_leveling"}.get(tool, tool)
    assert page.tracks.value == "paths"
    assert page.tracks.selected == selected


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
        assert len([a for a in menu.actions() if not a.isSeparator()]) <= 16
        assert menu_action(menu, "open_in_tool").menu() is not None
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
    window.writer_lease_controller._database_writer = SimpleNamespace(
        state="read_only",
        changes_running=lambda: (),  # closing the window asks for it
    )


def _assert_writes_ask(menu: QMenu) -> int:
    """0.9.7 (owner ruling): every write item says that this window is read-only; blocked only
    by that, it stays clickable (its click asks to switch). The number that stay clickable."""

    clickable = 0
    for action in menu.actions():
        if action.isSeparator():
            continue
        if action.menu() is not None:
            clickable += _assert_writes_ask(action.menu())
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
    stop = window.library_workspace.stop_playback_button
    stop.setVisible(True)
    stop.setEnabled(True)
    library, _spec = _open(window, "library")
    for key in ("play", "rename", "sync_plex", "open_in_tool", "decode_verify"):
        action = menu_action(library, key)
        assert action is not None and not action.isEnabled()
        assert action.toolTip() == "Select at least one track."
    stop_action = menu_action(library, "stop")
    assert stop_action is not None and stop_action.isEnabled()
    with qtbot.waitSignal(stop.clicked):
        stop_action.trigger()

    review, _songs = _review_window(qtbot, tmp_path / "review")
    try:
        review.review_page.review_table.clearSelection()
        menu, _spec = _open(review, "review")
        for key in ("approve", "apply", "skip", "why_proposal"):
            action = menu_action(menu, key)
            assert action is not None and not action.isEnabled()
            assert action.toolTip() == "Select at least one track."
        toggle = menu_action(menu, "toggle_evidence")
        assert toggle is not None and toggle.isEnabled()
        with qtbot.waitSignal(review.review_workspace.inspector_toggle_button.clicked):
            toggle.trigger()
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

    # Research now opens on the chosen songs without starting the old one-click job.
    calls = []
    monkeypatch.setattr(
        window.identification_controller,
        "open_research_for_paths",
        lambda paths, *, start: calls.append((paths, start)),
    )
    menu, _spec = _open(window, "library")
    menu_action(menu, "research").trigger()
    assert calls == [((path,), False)]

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
                "open_in_tool",
            ],
            ["undo"],
        ]
        assert id(row.action_button) in _sources(installer.spec)
    finally:
        window.close()


def test_each_look_alike_copy_has_its_actions(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "look.sqlite3"))
    seed_look_alikes(factory, [[tmp_path / "Music" / "a.mp3", tmp_path / "Music" / "b.mp3"]])
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        page = check_look_alikes(window)
        page.open_group(page.model.listed()[0])
        card = page.group.cards[0]
        installer = card.findChild(TrackMenuInstaller)
        assert installer is not None
        menu = installer.build()
        assert menu is not None
        assert id(card.play_button) in _sources(installer.spec)
        assert id(page.bar.apply_button) in _sources(installer.spec)
        assert menu_action(menu, "copy_path") is not None
        _assert_group_order(menu)
        mark = menu_action(menu, "mark_remove")
        assert mark is not None
        mark.trigger()
        assert page.marked_copies() == (card.path,)
        menu = installer.build()
        assert menu is not None and menu_action(menu, "mark_remove").text() == "Keep this copy"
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
        "open_in_tool",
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


def test_open_in_tool_covers_catalog_and_snapshots_library(window, qtbot, monkeypatch):
    from beatneat.ui import tools_open_audio
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    table = window.library_page.inventory_table
    table.selectAll()
    paths = window.library_actions_controller.selected_inventory_paths()
    menu, _ = _open(window, "library")
    action = menu_action(menu, "open_in_tool")
    assert action is not None and action.menu() is not None
    assert action.text() == "Open in Tool"
    assert sum(item.text() == action.text() for item in menu.actions()) == 1
    tools = action.menu()
    assert len([a for a in menu.actions() if not a.isSeparator()]) <= 16
    from beatneat.ui.selection_tools import EXCEPTIONS, SONG_TOOLS

    assert {"changed_files", "backup_compare"} <= SONG_TOOLS
    assert SONG_TOOLS.isdisjoint(EXCEPTIONS)
    assert SONG_TOOLS | EXCEPTIONS.keys() == TOOLS_BY_KEY.keys()
    assert all(EXCEPTIONS.values())
    listed = [item.data() for item in tools.actions() if item.data()]
    assert sorted(listed) == sorted(SONG_TOOLS)
    assert {"lossless", "audio_trim", "musicbrainz_recheck", "credits", "plex_sidecars"} <= set(
        listed
    )
    assert all(a.menu() is None for a in tools.actions())
    menu.popup(QPoint(10, 10))
    menu.setActiveAction(action)
    qtbot.keyClick(menu, Qt.Key.Key_Right)
    qtbot.waitUntil(tools.isVisible)
    tools.close()
    menu.close()
    sidecar = next(a for a in tools.actions() if a.data() == "plex_sidecars")
    assert not sidecar.isEnabled() and sidecar.toolTip()
    table.selectRow(1)
    opened = []
    monkeypatch.setattr(
        window.tools_wiring, "open_plex_playlists", lambda *, paths: opened.append(paths)
    )
    monkeypatch.setattr(
        tools_open_audio,
        "open_sound_workshop",
        lambda wiring, origin, *, named: opened.append(named),
    )
    for key in ("playlists", "sound_workshop"):
        next(a for a in tools.actions() if a.data() == key).trigger()
        assert opened.pop() == paths
    next(a for a in tools.actions() if a.data() == "decode_verify").trigger()
    page = window.shell._decode_page
    assert page.mode.value() == "selected" and page._selection == paths
    assert page.start_button.text() == "Check 3 files"
    assert not page.running


def test_checked_rows_and_library_view_survive_right_click_and_back(window, qtbot):
    from PySide6.QtCore import QItemSelectionModel

    library = window.library_page
    table = library.inventory_table
    library.inventory_search_box.setText("Music")
    library.apply_inventory_filters()
    qtbot.waitUntil(lambda: not window.inventory_model.reloading and table.model().rowCount() == 3)
    table.setFixedHeight(table.horizontalHeader().height() + table.rowHeight(0) * 2)
    table.selectRow(0)
    flags = QItemSelectionModel.SelectionFlag
    index = table.model().index(2, table.columnAt(10))
    table.selectionModel().select(index, flags.Select | flags.Rows)
    table.scrollToBottom()
    position = table.visualRect(index).center()
    assert table.indexAt(position) == index and table.selectionModel().isSelected(index)
    paths = window.library_actions_controller.selected_inventory_paths()
    assert len(paths) == 2
    scroll = table.verticalScrollBar().value()
    assert scroll > 0
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.RightButton, pos=position)
    table.customContextMenuRequested.emit(position)
    installer = window.track_menu_controller.installers["library"]
    assert installer.spec.count == 2
    menu = installer.menu
    tools = menu_action(menu, "open_in_tool").menu()
    menu.close()
    next(a for a in tools.actions() if a.data() == "decode_verify").trigger()
    page = window.shell._decode_page
    assert page._selection == paths
    page.header.back_button.click()
    qtbot.waitUntil(lambda: window.navigation.currentRow() == Workspace.LIBRARY)
    assert window.library_actions_controller.selected_inventory_paths() == paths
    assert library.inventory_search_box.text() == "Music"
    assert table.verticalScrollBar().value() == scroll
    table.selectRow(1)
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_workspace._open_from_list("decode_verify")
    assert page._selection == window.library_actions_controller.selected_inventory_paths()
    assert page.mode.value() == "selected" and page.start_button.text() == "Check 1 file"


def test_song_tools_reach_other_menus_and_keep_album_paths(window, monkeypatch):
    from types import SimpleNamespace

    controller = window.track_menu_controller
    paths = (Path("One/Track.mp3"), Path("Two/Track.flac"))
    items = controller.path_items(paths, source="Tools")
    tool = next(i for i in items if i and i.key == "open_in_tool")
    calls = []
    monkeypatch.setattr(window.tools_wiring, "open_for_files", lambda *args: calls.append(args))
    next(i for i in tool.children if i.key == "decode_verify").trigger()
    assert calls == [("decode_verify", paths)]
    album = SimpleNamespace(owner="Artist", tracks=2, record_ids=(1, 2))
    monkeypatch.setattr(window.albums_controller, "selected_entries", lambda: [album])
    monkeypatch.setattr(
        window.albums_controller, "read_paths", lambda entries, action, **kw: kw["opened"](paths)
    )
    spec = controller.albums_menu()
    tool = next(i for i in spec.shown_items() if i.key == "open_in_tool")
    next(i for i in tool.children if i.tool_key == "integrity").trigger()
    assert calls[-1] == ("integrity", paths)


@pytest.mark.parametrize(
    "key", ["release_ids", "credits", "comment_frames", "content_mismatch", "backup_compare"]
)
def test_file_audits_request_only_named_paths_and_never_save_partial_as_whole(key):
    from beatneat.ui import selection_tools
    from beatneat.ui.tool_catalog import ADAPTERS

    paths = (Path("One/Song.mp3"), Path("Two/Other.mp3"))
    adapter = selection_tools.for_tracks(ADAPTERS[key], paths)

    class Stop(Exception):
        pass

    class Service:
        def __getattr__(self, name):
            def audit(**options):
                assert tuple(options["paths"]) == paths
                assert not options.get("folder") and not options.get("roots")
                raise Stop

            return audit

    assert not adapter.whole_scope({"target": "selected"})
    assert adapter.whole_scope({"target": "all"})
    assert not adapter.whole_scope({"folder": "One", "target": "all"})
    with pytest.raises(Stop):
        adapter.audit(Service(), lambda *_: None, lambda: False, query={"target": "selected"})


def test_selected_pages_send_named_files_to_their_jobs(qtbot, monkeypatch):
    from tests.ui import test_v099i_genres as genres
    from tests.ui import test_v099k_cover_facts as covers
    from tests.ui import test_v099l_musicbrainz_check as matches

    paths = (Path("One/Song.mp3"), Path("Two/Other.mp3"))
    names = [str(p) for p in paths]
    calls = []
    cover = covers._page(qtbot, monkeypatch)
    match = matches._page(
        qtbot,
        matches._job(matches.FakeService()),
        matches._Call(matches._LIBRARY),
        matches._Call({}),
    )
    for page in (cover, match):
        page.open_selection(paths)
        monkeypatch.setattr(page._job, "start_or_continue", lambda owner, args: calls.append(args))
    cover.start()
    match._start()
    assert calls == [{"paths": names, "reread": True}, {"scope": {"paths": names}}]
    service = genres.Service()
    genre = genres.make(qtbot, service)
    genre.open_selection(paths)
    assert genre.start_plan()
    genres.idle(qtbot, genre)
    assert tuple(service.plans[0]["paths"]) == paths
    genre.open_selection(paths[:1])
    assert genre._plan is None


def test_lost_approvals_resolve_only_selected_inventory_ids(window):
    from beatneat.ui.selection_tools import for_tracks
    from beatneat.ui.tool_catalog import ADAPTERS

    table = window.library_page.inventory_table
    table.selectAll()
    selected = window.library_actions_controller.selected_inventory_records()
    adapter = for_tracks(ADAPTERS["rolled_back_approvals"], (selected[-1].path,))
    calls = []

    class Service:
        session_factory = staticmethod(window._session_factory)

        def preview_rolled_back_approvals(self, **kwargs):
            calls.append(kwargs["record_ids"])
            return {}

    adapter.audit(Service(), lambda *_: None, lambda: False, query={"target": "selected"})
    assert calls == [[selected[-1].id]]
    assert not adapter.whole_scope({"target": "selected"})


def test_explicit_single_song_trim_never_defaults_to_library(window):
    named = window.library_actions_controller.selected_inventory_paths()[:1]
    assert len(named) == 1
    window.tools_wiring.open_for_files("audio_trim", named)
    page = window.tools_workspace._audio_trim_page
    assert page.scope_cards.value() == "paths"
    assert page._selected == named


def test_explicit_sync_ignores_a_remembered_folder_and_waits(window, monkeypatch):
    from beatneat.ui.plex_sync_form import FOLDERS, TRACKS

    window.library_page.inventory_table.selectAll()
    named = window.library_actions_controller.selected_inventory_paths()[:2]
    controller = window.plex_sync_controller
    monkeypatch.setattr(controller, "selected_sync_roots", lambda: (named[0].parent,))
    window.tools_wiring.open_for_files("plex_sync", named)
    page = window.tools_wiring._plex_sync_form
    page._chosen_scope = FOLDERS
    window.tools_wiring.open_for_files("plex_sync", named[:1])
    assert page.scope_cards.value() == TRACKS
    assert controller.chosen_tracks == named[:1]
    assert not page.busy


def test_scoped_adapters_open_with_the_snapshot_both_from_tools_and_from_library(window):
    from beatneat.ui.selection_tools import FILE_AUDITS

    window.library_page.inventory_table.selectAll()
    paths = window.library_actions_controller.selected_inventory_paths()
    window.tools_wiring.open_for_files("release_ids", paths[:2])
    tools = window.tools_workspace
    page = tools.current_moved_page()
    assert page.filter_value("target") == "selected"
    assert page.adapter.selected_files == paths[:2]
    for key in sorted(FILE_AUDITS):
        tools.show_list()
        tools._open_from_list(key)
        page = tools.current_moved_page() or tools.run_page
        assert page.adapter.key == key
        assert page.adapter.selected_files == paths
        assert page.filter_value("target") == "selected"
        assert not page.busy


def test_changed_files_takes_a_new_snapshot_without_starting(window, qtbot):
    table = window.library_page.inventory_table
    table.selectAll()
    paths = window.library_actions_controller.selected_inventory_paths()
    window.tools_wiring.open_for_files("changed_files", paths[:2])
    page = window._changed_files_page
    assert page is not None
    qtbot.waitUntil(lambda: not page.reading_results())
    assert page.folder.currentText() == "Selected in Library (2)"
    assert page._scope_arguments() == {"paths": list(map(str, paths[:2]))}
    assert not page.job.active
    table.selectRow(2)
    window.tools_workspace._open_from_list("changed_files")
    qtbot.waitUntil(lambda: not page.reading_results())
    assert page.folder.currentText() == "Selected in Library (1)"
    assert page._scope_arguments() == {"paths": [str(paths[2])]}
    page.folder.setCurrentIndex(0)
    assert page._scope_arguments() == {"folder": None}
    qtbot.waitUntil(lambda: not page.reading_results())


def test_selected_backup_has_no_library_wide_actions_or_claims():
    from beatneat.ui.selection_tools import for_tracks
    from beatneat.ui.tool_catalog import ADAPTERS

    paths = (Path("First/Song.mp3"), Path("Last/Song.mp3"))
    adapter = for_tracks(ADAPTERS["backup_compare"], paths)
    assert not adapter.actions and not adapter.options
    query = {"target": "selected"}
    assert adapter.scope_text(query) == "Selected in Library (2)"

    class Service:
        def backup_compare_audit(self, **options):
            assert tuple(options["paths"]) == paths
            assert not options.get("manifest_check")
            return dict(selected_count=2, listed=2, mirrors=[{"files": 2, "matched": 2}], rows=[])

    result = adapter.audit(Service(), lambda *_: None, lambda: False, query=query)
    assert not result.unread
    assert "selected" in result.headline.lower()
    assert ADAPTERS["backup_compare"].actions and ADAPTERS["backup_compare"].options


def test_library_shortcuts_distinguish_hints_from_only_these_files(window):
    window.library_page.inventory_table.selectAll()
    named = window.library_actions_controller.selected_inventory_paths()
    wiring = window.tools_wiring
    wiring.open_tool("release_ids")
    page = window.tools_workspace.current_moved_page()
    assert page.adapter.selected_files == named
    assert page.filter_value("target") == "selected"
    for key in ("artist_names", "album_duplicates"):
        wiring.open_tool(key)
        page = window.tools_workspace.run_page
        assert "search hint" in page._view.shell.header.description_label.text()
        assert not page.busy
    wiring.open_folder_art()
    assert "search hint" in page._view.shell.header.description_label.text()
    assert not page.busy and not page.rows


def test_look_alikes_explains_the_limits_before_starting(window):
    window.library_page.inventory_table.selectAll()
    named = window.library_actions_controller.selected_inventory_paths()
    window.tools_wiring.open_for_files("look_alikes", named[::2])
    controller = window.look_alikes_controller
    page = controller.page
    assert controller._scope().paths == named[::2]
    assert "for comparison only" in page.cards.cards["selected"].choice.note
    assert not page.checked and not page.run.kind


def test_look_alike_outside_selection_is_context_only(qtbot, tmp_path):
    factory = create_session_factory(create_database(tmp_path / "look.sqlite3"))
    a = tmp_path / "Music" / "chosen.mp3"
    b = tmp_path / "Music" / "other.mp3"
    seed_look_alikes(factory, [[a, b]])
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.tools_wiring.open_for_files("look_alikes", (a,))
    page = window.look_alikes_controller.page
    page.summary.check_button.click()
    qtbot.waitUntil(lambda: page.checked and not page.run.kind, timeout=15000)
    page.open_group(page.model.listed()[0])
    other = next(card for card in page.group.cards if card.path == b)
    assert not other.choice.isEnabled()
    assert not page.choose(b, keep=False)
    assert not page.marked_copies()
    menu = other.findChild(TrackMenuInstaller).build()
    assert menu_action(menu, "open_in_tool") is None
    assert menu_action(menu, "mark_remove") is None
    page.cards.set_value("all")
    assert not page.checked
    assert not page.model.listed()


def test_large_menu_and_open_use_one_ordered_snapshot_off_the_window(window, qtbot, monkeypatch):
    from threading import get_ident
    from time import perf_counter
    from types import SimpleNamespace

    gui = get_ident()
    reads = []
    opened = []

    class Names(tuple):
        def __iter__(self):
            reads.append(get_ident())
            return super().__iter__()

    actions = window.library_actions_controller
    actions._select_all = SimpleNamespace(
        ids=tuple(range(300_000)), paths=Names(f"Album/{i}.mp3" for i in range(300_000))
    )
    actions._select_all_excluded = {2, 50}

    def open_files(key, paths):
        start = perf_counter()
        unique = tuple(dict.fromkeys(paths))  # Full decode checks the selection on opening.
        opened.append((get_ident(), key, unique, perf_counter() - start))

    monkeypatch.setattr(window.tools_wiring, "open_for_files", open_files)
    start = perf_counter()
    menu = window.track_menu_controller.library_menu()
    elapsed = perf_counter() - start
    assert elapsed < 0.25
    assert menu.count == 299_998
    tools = next(item for item in menu.shown_items() if item.key == "open_in_tool")
    action = next(item for item in tools.children if item.tool_key == "decode_verify")
    assert not next(item for item in tools.children if item.tool_key == "plex_sidecars").enabled
    actions._select_all_excluded.add(3)
    actions._select_all = None
    start = perf_counter()
    action.trigger()
    assert perf_counter() - start < 0.25
    qtbot.waitUntil(lambda: bool(opened), timeout=30000)
    assert len(reads) == 1 and gui not in reads
    [(thread, key, paths, check_time)] = opened
    assert check_time < 0.25
    assert (thread, key, len(paths)) == (gui, "decode_verify", 299_998)
    assert all(
        path.name == f"{index}.mp3"
        for path, index in zip(paths, (i for i in range(300_000) if i not in {2, 50}), strict=True)
    )
