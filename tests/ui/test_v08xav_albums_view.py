"""The Albums view: the Albums half of Library's Tracks | Albums switch.

The switch in Library's header; a grid by default and a list, remembered; Small, Medium and Large
tiles with a slider; the filter chips and More filters (Small cover and Mixed covers disabled with
why until the cover facts exist); every sort in both directions; one-track albums shown, hidden or
grouped as Singles; covers read off the GUI thread into a disk and memory cache; the details panel
with its Why sentence; the selection bar with the red Move N files to the Recycle Bin…, through
the Tracks button's path; Home's albums line; the window's close stops every timer and read.
A synthetic database and synthetic files only.
"""

from __future__ import annotations

import time
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2
from PIL import Image
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import QApplication, QWidget
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application.album_completeness import AlbumCompleteness
from beatneat.application.album_index import (
    AlbumEntry,
    AlbumIndex,
    album_tracks,
    read_album_index,
)
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.ui_state_repository import AlbumsViewState, AlbumsViewStateRepository
from beatneat.domain.cover_facts import CoverFacts
from beatneat.providers.musicbrainz_tracklists import ReleaseTrack
from beatneat.ui import albums_controller
from beatneat.ui.albums_controller import (
    AlbumsController,
    AlbumsHost,
    AlbumThumbnails,
    home_counts,
    home_line,
    thumbnail_token,
)
from beatneat.ui.albums_view import (
    ALBUM_ROLE,
    COMPLETENESS_COLUMN,
    SINGLES_KEY,
    TILE_SIZES,
    AlbumsView,
    tracks_line,
)
from beatneat.ui.design_system import STATE_KEY_ROLE
from beatneat.ui.help_topics import CONTROL_TOPICS, TOPIC_KEYS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import SETTINGS_SPLIT
from beatneat.ui.tour_steps import TOUR_STEPS


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def seeded(session_factory: SessionFactory, tmp_path: Path) -> list[Path]:
    return seed_tracks(session_factory, tmp_path / "Music")


def _window(qtbot: Any, session_factory: SessionFactory, **kwargs: Any) -> MainWindow:
    window = MainWindow(session_factory, **kwargs)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    return window


def _open_albums(qtbot: Any, window: MainWindow) -> AlbumsController:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.albums_view_button.click()
    controller = window.albums_controller
    _wait_read(qtbot, controller)
    return controller


def _wait_read(qtbot: Any, controller: AlbumsController) -> None:
    qtbot.waitUntil(
        lambda: controller.index is not None and controller.facts.loaded and not controller.reading,
        timeout=20_000,
    )


def _titles(view: AlbumsView) -> list[str]:
    return [entry.title for entry in view.model.rows]


def _select(controller: AlbumsController, *titles: str) -> None:
    from PySide6.QtCore import QItemSelection, QItemSelectionModel

    model = controller.view.model
    chosen = QItemSelection()
    for row, entry in enumerate(model.rows):
        if entry.title in titles:
            chosen.select(model.index(row, 0), model.index(row, model.columnCount() - 1))
    controller.view.grid.selectionModel().select(
        chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect
    )
    first = next(row for row, entry in enumerate(model.rows) if entry.title in titles)
    controller.view.grid.selectionModel().setCurrentIndex(
        model.index(first, 0), QItemSelectionModel.SelectionFlag.NoUpdate
    )


def test_the_switch_opens_albums_on_needs_attention_and_is_remembered(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        workspace = window.library_workspace
        switch = window.findChild(QWidget, "libraryViewSwitch")
        assert switch is not None and switch.parentWidget() is not None
        assert workspace.library_view == "tracks" and workspace.tracks_view_button.isChecked()
        controller = _open_albums(qtbot, window)
        assert workspace.library_view == "albums" and workspace.albums_view_button.isChecked()
        view = window.albums_view
        # Needs attention by default: no cover and some missing (Check cover once journaled).
        assert controller.state.filter == "needs_attention"
        assert view.chips["needs_attention"].isChecked()
        assert set(_titles(view)) == {"Glasshouse", "Live at the Orpheum", "Hymns for Low Water"}
        assert view.count_line.text().startswith("3 of 7 albums · Needs attention")
        assert "1 track without an album tag is only in Tracks" in view.count_line.text()
        assert view.stack.currentWidget() is view.grid
    finally:
        window.close()

    reopened = _window(qtbot, session_factory)
    try:
        assert reopened.library_workspace.library_view == "albums"
        reopened.library_workspace.tracks_view_button.click()
        assert reopened.library_workspace.library_view == "tracks"
    finally:
        reopened.close()
    with session_factory() as session:
        assert AlbumsViewStateRepository(session).load().view == "tracks"


def test_sort_and_size_keep_their_controls_together(qtbot: Any) -> None:
    from beatneat.ui.albums_view import AlbumsView

    view = AlbumsView()
    qtbot.addWidget(view)
    row = view.sort_combo.parentWidget()
    layout = row.layout()
    combo = view.sort_combo
    longest = max(
        combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count())
    )
    assert combo.sizeHint().width() >= longest + 20
    assert layout.hasHeightForWidth()
    for width in (460, 530, 610, 900):
        row.resize(width, layout.heightForWidth(width))
        layout.setGeometry(row.rect())
        assert (
            abs(combo.geometry().center().y() - view.direction_button.geometry().center().y()) <= 1
        )
        assert (
            abs(
                view.tile_size_label.geometry().center().y()
                - view.tile_slider.geometry().center().y()
            )
            <= 1
        )


def test_grid_and_list_and_the_tile_size_are_remembered(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        medium = view.grid.tile_delegate.cover_side
        assert medium == TILE_SIZES["medium"]
        view.tile_slider.setValue(2)
        assert view.grid.tile_delegate.cover_side == TILE_SIZES["large"]
        assert view.tile_slider.toolTip().startswith("Tile size: Large")
        view.tile_slider.setValue(0)
        assert view.grid.tile_delegate.cover_side == TILE_SIZES["small"]
        view.list_button.click()
        assert view.stack.currentWidget() is view.table
        assert controller.state.layout == "list" and controller.state.tile_size == "small"
        # The standard columns include completeness.
        header = view.table.horizontalHeader()
        shown = [
            view.model.headerData(column, Qt.Orientation.Horizontal)
            for column in range(view.model.columnCount())
            if not view.table.isColumnHidden(column)
        ]
        assert shown == [
            "Cover",
            "Album",
            "Album artist",
            "Year",
            "Tracks",
            "Cover state",
            "Completeness",
        ]
        assert header.isSortIndicatorShown()
        state_index = view.model.index(0, 5)
        assert state_index.data(STATE_KEY_ROLE) in {"no_cover", "some_missing", "check_cover"}
    finally:
        window.close()
    reopened = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, reopened)
        assert reopened.albums_view.stack.currentWidget() is reopened.albums_view.table
        assert reopened.albums_view.grid.tile_delegate.cover_side == TILE_SIZES["small"]
    finally:
        reopened.close()


def test_incomplete_filter_and_details_use_background_tracklist_results(
    qtbot: Any,
    session_factory: SessionFactory,
    seeded: list[Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[AlbumIndex] = []

    def cached(
        _factory: SessionFactory, index: AlbumIndex, *, mirror_url: str | None
    ) -> dict[str, AlbumCompleteness]:
        reads.append(index)
        album = next(album for album in index.albums if album.title == "Glasshouse")
        return {
            album.key: AlbumCompleteness(
                "synthetic-edition",
                2,
                3,
                (ReleaseTrack(2, 1, "A missing song", "Band", None, None),),
                (2,),
                (),
                1,
            )
        }

    monkeypatch.setattr(albums_controller, "read_album_completeness", cached)
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = controller.view
        assert reads == []
        view.list_button.click()
        _wait_read(qtbot, controller)
        assert len(reads) == 1
        values = {
            album.title: view.model.index(row, COMPLETENESS_COLUMN).data()
            for row, album in enumerate(view.model.rows)
        }
        assert values["Glasshouse"] == "2 of 3"
        assert values["Hymns for Low Water"] == "Unknown"
        view.more_filters_actions["incomplete"].trigger()
        assert _titles(view) == ["Glasshouse"]
        _select(controller, "Glasshouse")
        view.details_toggle.click()
        assert "A missing song" in view.details.completeness_note.text()
        view.details.copy_completeness.click()
        assert "A missing song" in QGuiApplication.clipboard().text()
    finally:
        window.close()


def test_every_filter_is_present_and_the_facts_filters_say_why_they_are_disabled(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path], monkeypatch: Any
) -> None:
    window = _window(qtbot, session_factory)
    opened: list[bool] = []
    monkeypatch.setattr(window, "open_cover_facts_dialog", lambda: opened.append(True))
    window.albums_controller.host = AlbumsHost(
        **{
            **window.albums_controller.host.__dict__,
            "read_cover_facts": lambda: opened.append(True),
        }
    )
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        assert [chip.text() for chip in view.chips.values()] == [
            "Needs attention 3",
            "No cover 2",
            "Some songs lack covers 1",
            "All 7",
        ]
        actions = view.more_filters_actions
        assert set(actions) == {
            "check_cover",
            "small_cover",
            "mixed_covers",
            "not_identified",
            "incomplete",
        }
        for key in ("small_cover", "mixed_covers"):
            assert not actions[key].isEnabled()
            assert actions[key].text().endswith("not read yet")
            assert "cover facts" in actions[key].toolTip()
            assert "Read cover facts" in actions[key].toolTip()
        assert (
            actions["check_cover"].isEnabled() and actions["check_cover"].text() == "Check cover 0"
        )
        assert view.read_facts_action.isVisible()
        # A disabled filter cannot be chosen; Check cover and Not identified can.
        controller.set_filter("small_cover")
        assert controller.state.filter == "needs_attention"
        actions["not_identified"].trigger()
        assert controller.state.filter == "not_identified"
        assert view.more_filters_button.isChecked()
        assert view.more_filters_button.text() == "Not identified 7"
        assert not any(chip.isChecked() for chip in view.chips.values())
        view.chips["all"].click()
        assert len(_titles(view)) == 7 and not view.more_filters_button.isChecked()
        # The once-only offer to read the cover facts: Read cover facts… or Not now.
        assert not view.facts_banner.isHidden()
        view.facts_read_button.click()
        assert opened == [True]
        view.facts_dismiss_button.click()
        assert view.facts_banner.isHidden() and controller.state.facts_offer_dismissed
    finally:
        window.close()


def test_every_sort_orders_the_whole_library_both_ways(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        view.chips["all"].click()
        assert _titles(view)[0] == "Northern Line"  # album artist A to Z: Harbor Lights first
        view.sort_combo.setCurrentIndex(view.sort_combo.findData("tracks"))
        view.direction_button.click()
        assert controller.state.sort == "tracks" and controller.state.descending
        counts = [entry.tracks for entry in view.model.rows]
        assert counts == sorted(counts, reverse=True)
        assert view.direction_button.accessibleName().startswith("Sorted descending")
        # A column title of the list sorts the same way and moves the Sort choice.
        view.model.sort(1, Qt.SortOrder.AscendingOrder)
        assert controller.state.sort == "album" and not controller.state.descending
        assert view.sort_combo.currentData() == "album"
        titles = [title.casefold() for title in _titles(view)]
        assert titles == sorted(titles)
        for index in range(view.sort_combo.count()):
            view.sort_combo.setCurrentIndex(index)
            assert len(view.model.rows) == 7
    finally:
        window.close()


def test_one_track_albums_show_hide_or_group_as_singles(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        view.chips["all"].click()
        single = next(entry for entry in view.model.rows if entry.title == "Radio Heart")
        assert tracks_line(single) == "2011 · 1 track: Radio Heart"
        box = next(entry for entry in view.model.rows if entry.title == "Box")
        assert tracks_line(box).endswith("2 discs · 2 tracks")
        view.one_track_combo.setCurrentIndex(view.one_track_combo.findData("hide"))
        assert "Radio Heart" not in _titles(view) and len(_titles(view)) == 5
        view.one_track_combo.setCurrentIndex(view.one_track_combo.findData("singles"))
        rows = view.model.rows
        assert rows[0].key == SINGLES_KEY and rows[0].owner == "2 one-track albums"
        assert "Radio Heart" not in _titles(view)
        # Opening the Singles tile lists them; Back to albums returns.
        view.grid.setCurrentIndex(view.model.index(0, 0))
        controller.act("activate")
        assert set(_titles(view)) == {"Radio Heart", "Cornell, 1977-05-08"}
        assert not view.singles_chip.isHidden()
        view.findChild(QWidget, "albumsSinglesBackButton").click()
        assert view.model.rows[0].key == SINGLES_KEY and view.singles_chip.isHidden()
        assert controller.state.one_track == "singles"
    finally:
        window.close()


def test_the_details_panel_says_why_and_offers_the_actions(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        _select(controller, "Live at the Orpheum")
        view.details_toggle.setChecked(True)
        details = view.details
        qtbot.waitUntil(lambda: details.track_lines[:1] == ["1. City of Sparks · no cover"])
        fields = dict(details.fields)
        assert fields["Cover in files"] == "None of its 2 tracks embeds a cover"
        assert fields["Source"] == "None"
        assert fields["Tracks agree"] == "Known once the cover facts are read"
        assert fields["Live show"].startswith("Yes")
        assert details.why.text().startswith("None of its 2 tracks has a cover.")
        assert "live show" in details.why.text() and "poster" in details.why.text()
        assert details.title.text() == "Live at the Orpheum"
        assert details.badge is not None and details.badge.property("stateKey") == "no_cover"
        assert details.choose_cover_button.isEnabled()
        # 0.8.36 (V-01): it opens Write a cover, which changes files: a write.
        assert details.choose_cover_button.property("kind") == "write"
        assert not details.more_actions["show_in_review"].isEnabled()
        assert details.width() == 400
        assert controller.state.details
    finally:
        window.close()


def test_restored_album_without_pictures_has_no_cover_badge(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        title = "Live at the Orpheum"
        _select(controller, title)
        key = next(album.key for album in controller.index.albums if album.title == title)
        # A write is remembered for the session. After Undo the refreshed inventory
        # once again has two songs with no embedded pictures.
        controller._cover_written(key)
        _wait_read(qtbot, controller)
        _select(controller, title)
        if not view.details_toggle.isChecked():
            view.details_toggle.click()
        qtbot.waitUntil(lambda: bool(view.details.track_lines))
        assert key in controller.applied
        assert view.details.badge.property("stateKey") == "no_cover"
        index = view.model.index(view.grid.currentIndex().row(), 5)
        assert index.data(STATE_KEY_ROLE) == "no_cover"
        assert "Applied" not in index.data(Qt.ItemDataRole.AccessibleTextRole)
    finally:
        window.close()


def test_one_album_box_edits_the_whole_selection(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    window.show()
    try:
        controller = _open_albums(qtbot, window)
        view = controller.view
        grid = view.grid
        qtbot.waitUntil(grid.isVisible)
        qtbot.keyClick(grid, Qt.Key_A, Qt.ControlModifier)
        keys = controller.selected_keys()
        assert len(keys) == view.model.rowCount() > 2
        index = view.model.index(1, 0)
        point = grid.tile_delegate.check_rect(grid.visualRect(index)).center()
        assert grid.indexAt(point) == index
        qtbot.mouseClick(grid.viewport(), Qt.LeftButton, pos=point)
        assert controller.selected_keys() == keys[:1] + keys[2:]
        qtbot.mouseClick(grid.viewport(), Qt.LeftButton, pos=point)
        assert controller.selected_keys() == keys
        qtbot.keyClick(grid, Qt.Key_Space)
        assert controller.selected_keys() == keys[:1] + keys[2:]
        first = view.model.index(0, 0)
        start = grid.tile_delegate.check_rect(grid.visualRect(first)).center()
        qtbot.mouseClick(grid.viewport(), Qt.LeftButton, Qt.ShiftModifier, start)
        assert controller.selected_keys() == keys[2:]
        qtbot.mouseClick(grid.viewport(), Qt.LeftButton, pos=grid.visualRect(index).center())
        assert controller.selected_keys() == keys[1:2]
    finally:
        window.close()


def test_the_selection_bar_counts_tracks_and_recycles_through_the_tracks_path(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path], monkeypatch: Any
) -> None:
    window = _window(qtbot, session_factory)
    removed: list[tuple[Path, ...]] = []
    monkeypatch.setattr(
        window.library_delete_controller,
        "start_recoverable_library_delete",
        lambda paths: removed.append(paths),
    )
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        assert view.selection_count_label.text() == "No albums selected"
        assert not view.recycle_button.isEnabled()
        _select(controller, "Glasshouse", "Hymns for Low Water")
        assert view.selection_count_label.text() == "2 albums selected · 4 tracks"
        assert view.recycle_button.text() == "Remove 4 files…"
        assert view.recycle_button.property("kind") == "remove"
        assert view.recycle_button.isEnabled()
        assert view.research_button.text() == "Research albums"
        assert view.choose_cover_button.isEnabled()
        assert "review each album's front cover" in view.choose_cover_button.toolTip()
        assert not view.show_in_review_button.isEnabled()
        view.recycle_button.click()
        qtbot.waitUntil(lambda: len(removed) == 1)
        assert {path.name for path in removed[0]} == {
            seeded[0].name,
            seeded[1].name,
            seeded[2].name,
            seeded[3].name,
        }
        assert window._library_delete_origin == "library"
        # Safe Mode: no file leaves the library.
        window.set_safe_mode(True)
        _select(controller, "Glasshouse")
        assert not view.recycle_button.isEnabled()
        assert "Safe Mode" in view.recycle_button.toolTip()
    finally:
        window.close()


def test_album_card_counts_tagged_positions_and_shows_tracks_below(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    from sqlalchemy import select

    from beatneat.db.models import InventoryRecordModel
    from beatneat.ui.albums_view import COMPLETENESS_LABEL_ROLE

    with session_factory.begin() as session:
        rows = session.scalars(
            select(InventoryRecordModel)
            .where(InventoryRecordModel.album == "Live at the Orpheum")
            .order_by(InventoryRecordModel.id)
        ).all()
        assert len(rows) == 2
        for position, row in enumerate(rows, start=1):
            row.track_number = position
            row.track_total = 3
            row.disc_number = row.disc_total = 1
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        _select(controller, "Live at the Orpheum")
        index = view.grid.selectionModel().currentIndex()
        assert index.data(COMPLETENESS_LABEL_ROLE) == "2 of 3 tracks"
        assert not view.details_toggle.isChecked()
        qtbot.waitUntil(lambda: view.album_track_list.count() == 2)
        assert "Live at the Orpheum" in view.album_tracks_title.text()
        assert "City of Sparks" in view.album_track_list.item(0).text()
    finally:
        window.close()


def test_same_album_refreshes_song_lines_after_cover_write_and_undo(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        controller.set_filter("all")
        _select(controller, "Live at the Orpheum")
        view = controller.view
        view.details_toggle.setChecked(True)
        qtbot.waitUntil(lambda: view.album_track_list.count() == 2)
        entry = controller._details_entry()
        assert entry is not None and entry.with_cover == 0
        for count, label in ((1, "cover"), (0, "no cover")):
            with session_factory.begin() as session:
                session.execute(
                    update(InventoryRecordModel)
                    .where(InventoryRecordModel.id.in_(entry.record_ids))
                    .values(artwork_count=count)
                )
            if count:
                controller._cover_written(entry.key)
            else:
                controller.mark_stale()
            controller.on_shown()
            _wait_read(qtbot, controller)
            qtbot.waitUntil(lambda: not controller.details_runner.busy)
            assert controller._details_entry().with_cover == 2 * count
            lines = [view.album_track_list.item(i).text() for i in range(2)]
            assert lines == view.details.track_lines
            assert [line.split(" · ")[-1] for line in lines] == [label, label]
    finally:
        window.close()


def test_choose_a_cover_opens_write_a_cover_on_the_albums_files(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path], monkeypatch: Any
) -> None:
    from beatneat.ui.write_cover_cards import CoverCards
    from beatneat.ui.write_cover_page import WriteCoverTool, _HeldWrite

    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        _select(controller, "Glasshouse")
        window.albums_view.choose_cover_button.click()
        page = window.tools_workspace.run_page
        qtbot.waitUntil(lambda: not page.busy)
        assert page.origin == "Albums"
        assert len(page.rows) == 2, page.message_label.text()
        assert {row.payload.album for row in page.rows} == {"Glasshouse"}
        assert seeded[0].absolute() in {row.payload.path for row in page.rows}
        panel = page.picture_panel
        assert isinstance(panel, CoverCards)
        ((group, card),) = panel.cards.items()
        # The library knows these files, but they aren't on this disk: the card says so and
        # offers no source. A search opened for the album starts from its own names.
        assert card.sources is None and card.choose.isHidden() and card.hint.text()
        panel.open_card(group)
        assert card.sources is not None
        from beatneat.ui.cover_chooser import CoverChooser

        assert isinstance(card.sources.chooser, CoverChooser)
        card.sources.chooser._settings_changed({"albums_small_cover_min_pixels": 450})
        assert window._user_settings.albums_small_cover_min_pixels == 450
        assert page.adapter.settings.albums_small_cover_min_pixels == 450
        picker = card.sources.picker
        assert picker.album_edit.text() == "Glasshouse"
        assert picker.album_artist_edit.text() == "Juniper Vale"
        # A write marks the album Applied for the rest of the session.
        tool = page.adapter
        assert isinstance(tool, WriteCoverTool)
        # History supports Undo even when the full file isn't kept. The album badge
        # must come from the completed write, independently of the pending Undo list.
        receipt = {
            "source_path": str(seeded[0].absolute()),
            "operation_id": "receipt",
            "backup_retained": False,
        }
        tool._parts, tool._part = [[{"cohort_paths": [str(seeded[0])], "cohort_count": 1}]], 0
        outcome = tool._wait_for_apply(
            _HeldWrite(tool.service(), (), False),
            {"run_id": "covers", "status": "completed", "result": {"receipts": [receipt]}},
            lambda *_: None,
        )
        assert outcome.count == 1 and outcome.undo_operation_id == "receipt"
        assert tool._pending_undo == {"receipt": ("receipt", seeded[0].absolute())}
        tool._pending_undo.clear()
        tool.on_applied(outcome)
        assert controller.selection is not None
        qtbot.waitUntil(lambda: not controller.reading, timeout=20_000)
        _wait_read(qtbot, controller)
        key = next(entry.key for entry in controller.index.albums if entry.title == "Glasshouse")
        assert controller.selection.states[key].badge == "applied"
        page.back_button.click()
    finally:
        window.close()


def test_show_tracks_lists_the_albums_tracks_in_tracks(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        _select(controller, "Glasshouse")
        window.albums_view.show_tracks_button.click()
        qtbot.waitUntil(lambda: window.library_workspace.library_view == "tracks")
        assert window.inventory_model.rowCount() == 2
        assert window.library_workspace.analytics_filter_label.text() == (
            "From Albums: Glasshouse · Juniper Vale"
        )
        assert "from Albums" in window.library_page.inventory_filter_count.text()
        window.library_page.clear_inventory_filters_button.click()
        assert window.library_workspace.analytics_filter_chip.isHidden()
        assert window.inventory_model.rowCount() == len(seeded)
    finally:
        window.close()


def _mp3_with_cover(path: Path, *, album: str, color: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = BytesIO()
    Image.new("RGB", (640, 480), color).save(buffer, format="JPEG")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Song"]))
    tags.add(TPE1(encoding=3, text=["Band"]))
    tags.add(TPE2(encoding=3, text=["Band"]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=buffer.getvalue()))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=40, kbps=128))
    return path


def test_covers_are_read_off_the_gui_thread_into_a_disk_and_a_memory_cache(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, monkeypatch: Any
) -> None:
    music = tmp_path / "Music"
    track = _mp3_with_cover(music / "a.mp3", album="Painted", color="navy")
    seed_tracks(session_factory, music, [SeedTrack("Painted", "Band", "Song")], files=[track])
    index = read_album_index(session_factory)
    entry = index.albums[0]
    cache = tmp_path / "cache"
    owner = QObject()
    thumbnails = AlbumThumbnails(owner, lambda: session_factory, cache)
    try:
        assert thumbnails.pixmap(entry) is None  # a placeholder until the picture lands
        with qtbot.waitSignal(thumbnails.ready, timeout=20_000) as ready:
            pass
        assert ready.args == [entry.key]
        pixmap = thumbnails.pixmap(entry)
        assert isinstance(pixmap, QPixmap) and not pixmap.isNull()
        assert max(pixmap.width(), pixmap.height()) <= albums_controller.THUMBNAIL_SIDE
        meta = thumbnails.meta(entry)
        assert meta is not None and (meta.width, meta.height) == (640, 480)
        assert meta.text().startswith("640 \u00d7 480") and "JPEG" in meta.text()
        stored = list((cache / albums_controller.THUMBNAIL_FOLDER).rglob("*.jpg"))
        assert len(stored) == 1
    finally:
        thumbnails.shutdown()

    # A second cache reads the stored thumbnail: the music file is not read again.
    def refuse(_path: object, **_kwargs: object) -> object:
        raise AssertionError("the cover was read from the file again")

    monkeypatch.setattr(albums_controller, "read_media_embedded_front_cover", refuse)
    again = AlbumThumbnails(owner, lambda: session_factory, cache)
    try:
        again.request(entry)
        qtbot.waitUntil(lambda: again.pixmap(entry) is not None, timeout=20_000)
        meta = again.meta(entry)
        assert meta is not None and meta.width == 640
        assert thumbnail_token(entry) is not None
    finally:
        again.shutdown()


def test_closing_the_window_stops_the_albums_timers_and_reads(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    controller = _open_albums(qtbot, window)
    controller.mark_stale()
    controller.refresh()
    window.close()
    assert controller.closed and controller.thumbnails.closed
    assert not any(timer.isActive() for timer in controller.timers)
    # A read still running delivers nowhere, and nothing starts again.
    controller.refresh()
    controller.mark_stale()
    assert not controller.refresh_timer.isActive()


class _WindowShows(QObject):
    """Records every widget shown as a window of its own (no parent) while installed."""

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.shown.append(f"{type(watched).__name__} {watched.objectName()}")
        return False


def test_building_the_albums_view_never_flashes_a_window_of_its_own(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    host_widget = QWidget()
    qtbot.addWidget(host_widget)
    host_widget.resize(1200, 800)
    host_widget.show()
    recorder = _WindowShows()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(recorder)
    try:
        view = AlbumsView(host_widget)
        view.resize(1200, 800)
        view.show()
        controller = AlbumsController(
            view,
            AlbumsHost(session_factory=lambda: session_factory, settings=lambda: None),
            host_widget,
        )
        controller.offer_index(read_album_index(session_factory))
        controller.on_shown()
        _wait_read(qtbot, controller)
        controller.set_filter("all")
        _select(controller, "Box")
        view.set_details_visible(True)
        controller._current_changed()
        qtbot.waitUntil(lambda: bool(view.details.track_lines), timeout=10_000)
        controller.set_one_track("singles")
        QApplication.processEvents()
        # Every read has ended before the host widget (the threads' owner) is deleted.
        qtbot.waitUntil(
            lambda: (
                not controller.reading
                and not controller.details_runner.busy
                and not controller.thumbnails.busy
            ),
            timeout=20_000,
        )
        controller.shutdown()
    finally:
        application.removeEventFilter(recorder)
    assert recorder.shown == []


def test_home_counts_the_albums_without_a_cover_and_opens_albums(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    try:
        window.shell.refresh_home()
        panel = window.home_workspace.health_panel
        assert panel.albums_line.text() == "2 albums have no cover"
        assert panel.albums_button.text() == "Open Albums"
        # Home's read is handed to the Albums view: opening it needs no read of its own.
        assert window.albums_controller.index is not None
        panel.albums_button.click()
        assert window.current_workspace() == Workspace.LIBRARY
        assert window.library_workspace.library_view == "albums"
        assert window.albums_controller.state.filter == "needs_attention"
    finally:
        window.close()
    assert home_line((0, 0, 0)) == "No albums yet"
    assert home_line((0, 3, 9)) == "3 albums have tracks without a cover"
    assert home_line((0, 0, 9)) == "Every album has a cover (9 albums)"
    assert home_line(None) == "Reading albums…"


def test_layouts_hold_at_small_and_large_text(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path]
) -> None:
    window = _window(qtbot, session_factory)
    window.resize(1280, 860)
    window.show()
    qtbot.waitExposed(window)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        view.chips["all"].click()
        view.set_details_visible(True)
        QApplication.processEvents()
        for factor in (0.9, 1.25):
            view.set_text_factor(factor)
            for size in ("small", "medium", "large"):
                view.apply_tile_size(size)
                QApplication.processEvents()
                hint = view.grid.tile_delegate.sizeHint(
                    view.grid.viewOptions() if hasattr(view.grid, "viewOptions") else _option(view),
                    view.model.index(0, 0),
                )
                assert hint.width() >= round(TILE_SIZES[size] * factor)
                # The grid fills its width: each cell is the row's width over its columns.
                cell = view.grid.gridSize().width()
                assert hint.width() == cell
                columns = max(1, view.grid.viewport().width() // cell)
                if size == "small":
                    assert columns >= 3, (factor, size, columns)
        # The options row fits the window at Large text (no control pushed off-screen).
        row = view.findChild(QWidget, "albumsOptionsRow")
        assert row is not None and row.minimumSizeHint().width() <= view.width()
        controller.set_layout("list")
        assert view.table.property("uniformRows") is True
    finally:
        window.close()


def _option(view: AlbumsView) -> Any:
    from PySide6.QtWidgets import QStyleOptionViewItem

    option = QStyleOptionViewItem()
    option.initFrom(view.grid)
    option.font = view.grid.font()
    return option


def test_a_chip_switch_at_production_size_stays_in_memory_and_quick(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    """22,269 albums, as many as the production library has: a chip, the text filter and a sort
    reclassify nothing and read nothing."""

    albums = [
        AlbumEntry(
            key=f"artist {number % 9000}\x1falbum {number}",
            title=f"Album {number}",
            owner=f"Artist {number % 9000}",
            tracks=1 if number % 2 else 12,
            with_cover=0 if number % 23 == 0 else (1 if number % 2 else 12 - number % 3),
            discs=1,
            year_min=1960 + number % 60,
            year_max=1960 + number % 60,
            genre="Rock",
            formats=("mp3",),
            added_at=f"2026-01-{1 + number % 28:02d}",
            live_genre_tracks=0,
            record_ids=(number,),
            cover_record_id=None,
            first_title="Song",
        )
        for number in range(22_269)
    ]
    index = AlbumIndex.build(albums)
    host_widget = QWidget()
    qtbot.addWidget(host_widget)
    view = AlbumsView(host_widget)
    controller = AlbumsController(
        view,
        AlbumsHost(session_factory=lambda: session_factory, settings=lambda: None),
        host_widget,
    )
    try:
        controller.offer_index(index)
        assert len(view.model.rows) > 900
        timings = {}
        for chosen in ("no_cover", "some_missing", "all", "needs_attention"):
            started = time.perf_counter()
            controller.set_filter(chosen)
            timings[chosen] = time.perf_counter() - started
        started = time.perf_counter()
        controller.set_sort("year", True)
        timings["sort"] = time.perf_counter() - started
        # Generous for a loaded CI runner; the production-size measurement is in the report.
        assert max(timings.values()) < 1.5, timings
        assert view.model.index(0, 0).data(ALBUM_ROLE) is not None
    finally:
        controller.shutdown()


def test_the_view_is_in_help_the_tour_and_settings() -> None:
    assert CONTROL_TOPICS["libraryAlbumsView"] == "albums"
    assert {key.text for key in TOPIC_KEYS["albums"]} >= {"Space", "Enter", "Esc", "Ctrl+A"}
    stops = {step.key: step.target for step in TOUR_STEPS}
    assert stops["library-albums"] == "libraryViewSwitch"
    assert stops["albums-filters"] == "albumsCoverFilter"
    assert "albums_small_cover_min_pixels" in SETTINGS_SPLIT
    assert "albums_live_show_detection" in SETTINGS_SPLIT


def test_the_settings_rows_round_trip(qtbot: Any, session_factory: SessionFactory) -> None:
    window = _window(qtbot, session_factory)
    try:
        controls = window.settings_controls.albums_settings.controls
        assert window.findChild(QWidget, "albumsSmallCoverMinPixelsSpinBox") is not None
        controls["albums_small_cover_min_pixels"].setValue(500)  # type: ignore[union-attr]
        combo = controls["albums_live_show_detection"]
        combo.setCurrentIndex(combo.findData("either"))  # type: ignore[union-attr]
        settings = window.settings_form.settings_from_controls()
        assert settings.albums_small_cover_min_pixels == 500
        assert settings.albums_live_show_detection == "either"
        window.settings_controls.albums_settings.set_values(
            settings.model_copy(update={"albums_small_cover_min_pixels": 300})
        )
        assert controls["albums_small_cover_min_pixels"].value() == 300  # type: ignore[union-attr]
    finally:
        window.close()


def test_the_state_document_survives_a_bad_value(session_factory: SessionFactory) -> None:
    with session_factory.begin() as session:
        AlbumsViewStateRepository(session).save(AlbumsViewState(layout="list", sort="year"))
    with session_factory() as session:
        loaded = AlbumsViewStateRepository(session).load()
    assert loaded.layout == "list" and loaded.sort == "year" and loaded.filter == "needs_attention"
    from beatneat.db.models import AppSettingModel
    from beatneat.db.ui_state_repository import ALBUMS_VIEW_KEY

    with session_factory.begin() as session:
        model = session.get(AppSettingModel, ALBUMS_VIEW_KEY)
        assert model is not None
        model.value = '{"layout": "mosaic", "sort": "year", "descending": "yes"}'
    with session_factory() as session:
        loaded = AlbumsViewStateRepository(session).load()
    assert loaded.layout == "grid" and loaded.sort == "year" and loaded.descending is False
    assert home_counts(AlbumIndex.build(())) == (0, 0, 0)


def _picture(width: int, sha: str, fingerprint: str) -> CoverFacts:
    return CoverFacts(
        status="picture",
        width=width,
        height=width,
        byte_count=width * 40,
        mime_type="image/jpeg",
        sha256=sha * 64,
        fingerprint=fingerprint,
    )


@pytest.mark.parametrize("choice", ["mixed_covers", "small_cover"])
def test_result_link_waits_for_album_facts_and_clears_an_old_search(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path], choice: str
) -> None:
    window = _window(qtbot, session_factory)
    try:
        controller = _open_albums(qtbot, window)
        controller.set_filter("all")
        controller.view.search_box.setText("Box")
        window.open_cover_facts_dialog()
        album = next(a for a in controller.index.albums if a.title == "Northern Line")
        CoverFactsStore(session_factory).put_many(
            [
                FactEntry(
                    record_id=track.record_id,
                    size_bytes=track.size_bytes,
                    modified_time_ns=track.modified_time_ns,
                    facts=_picture(240, sha, sha * 16),
                )
                for track, sha in zip(
                    album_tracks(session_factory, album.record_ids), "0f", strict=True
                )
            ]
        )
        window.cover_facts_changed.emit()
        window._cover_facts_page.albums_requested.emit(choice)
        _wait_read(qtbot, controller)
        assert controller.state.filter == choice
        assert _titles(controller.view) == ["Northern Line"]
    finally:
        window.close()


def test_cover_facts_enable_small_and_mixed_covers(
    qtbot: Any, session_factory: SessionFactory, seeded: list[Path], monkeypatch: Any
) -> None:
    """With part AF's facts stored (its own store, synthetic facts), Small cover and Mixed covers
    enable, count, follow albums_small_cover_min_pixels and badge their tiles; the view reads them
    again on cover_facts_changed, and Read cover facts… opens AF's window."""

    window = _window(qtbot, session_factory)
    window.show()
    qtbot.waitExposed(window)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        assert not view.more_filters_actions["small_cover"].isEnabled()
        by_title = {entry.title: entry for entry in controller.index.albums}
        wanted = {
            # Two different pictures of 240 px: Mixed covers and Small cover.
            by_title["Northern Line"].record_ids[0]: _picture(240, "a", "0000000000000000"),
            by_title["Northern Line"].record_ids[1]: _picture(240, "b", "ffffffffffffffff"),
            # One picture of 280 px (and a track without a cover): Small cover at 300 px.
            by_title["Hymns for Low Water"].record_ids[0]: _picture(280, "c", "0f0f0f0f0f0f0f0f"),
            # Large pictures: neither.
            by_title["Radio Heart"].record_ids[0]: _picture(1200, "d", "00ff00ff00ff00ff"),
            by_title["Box"].record_ids[0]: _picture(600, "e", "3333333333333333"),
            by_title["Box"].record_ids[1]: _picture(600, "e", "3333333333333333"),
        }
        tracks = {track.record_id: track for track in album_tracks(session_factory, list(wanted))}
        CoverFactsStore(session_factory).put_many(
            [
                FactEntry(
                    record_id=record,
                    size_bytes=tracks[record].size_bytes,
                    modified_time_ns=tracks[record].modified_time_ns,
                    facts=facts,
                )
                for record, facts in wanted.items()
            ]
        )
        window.cover_facts_changed.emit()
        qtbot.waitUntil(
            lambda: controller.facts.facts_available and not controller.reading, timeout=20_000
        )
        actions = view.more_filters_actions
        assert actions["small_cover"].isEnabled() and actions["mixed_covers"].isEnabled()
        assert actions["small_cover"].text() == "Small cover 2"
        assert actions["mixed_covers"].text() == "Mixed covers 1"
        assert not view.read_facts_action.isVisible()
        assert "covers read for 6 of 13 tracks" in view.count_line.text()
        states = controller.selection.states
        assert states[by_title["Northern Line"].key].badge == "mixed_covers"
        assert states[by_title["Hymns for Low Water"].key].badge == "small_cover"
        assert states[by_title["Radio Heart"].key].badge is None
        actions["small_cover"].trigger()
        assert set(_titles(view)) == {"Northern Line", "Hymns for Low Water"}
        row = view.model.row_of(by_title["Northern Line"].key)
        assert view.model.index(row, 5).data(STATE_KEY_ROLE) == "mixed_covers"
        # The threshold is the Albums view's own setting.
        settings = window._user_settings.model_copy(update={"albums_small_cover_min_pixels": 250})
        monkeypatch.setattr(window, "_user_settings", settings)
        controller.settings_changed(settings)
        assert set(_titles(view)) == {"Northern Line"}
        assert actions["small_cover"].text() == "Small cover 1"
        _select(controller, "Northern Line")
        view.set_details_visible(True)
        controller._current_changed()
        fields = dict(view.details.fields)
        assert fields["Tracks agree"] == "No: more than one picture"
        assert fields["Covers read"] == "2 of 2 tracks"
        # Read cover facts… opens part AF's window.
        window.open_cover_facts_dialog()
        assert window._cover_facts_page is not None
        assert window._cover_facts_page.isVisible()
        window._cover_facts_page.close()
    finally:
        window.close()
