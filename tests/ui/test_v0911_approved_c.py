"""Offline tests for local pickers and row help."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QWidget
from sqlalchemy import update
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel as Track

K = Qt.Key


@pytest.fixture
def library(tmp_path: Path) -> Any:
    factory = create_session_factory(create_database(tmp_path / "index.sqlite3"))
    paths = _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        for i, path in enumerate(paths):
            session.execute(
                update(Track)
                .where(Track.path == str(path))
                .values(
                    genre="Rock" if i else "Classic Rock",
                    artist="Écho, North" if i else "Delta",
                    album="Clouds",
                    year=2000 + i,
                    title="Same",
                    composer="River",
                )
            )
    return factory


def type_in(qtbot: Any, edit: QLineEdit, text: str) -> QListWidget:
    edit.show()
    edit.window().show()
    edit.window().activateWindow()
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)
    qtbot.keyClicks(edit, text)
    popup = edit.findChild(QListWidget, "localChoices")
    assert popup is not None
    qtbot.waitUntil(popup.isVisible)
    return popup


def test_genres_and_active_tag(qtbot: Any, library: Any) -> None:
    from beatneat.ui.local_suggestions import inventory_picker
    from beatneat.ui.tag_form import TagForm

    host = QWidget()
    qtbot.addWidget(host)
    host._session_factory = library  # type: ignore[attr-defined]
    edit = QLineEdit(host)
    inventory_picker(edit, "genre")
    popup = type_in(qtbot, edit, "rock")
    assert [popup.item(i).text() for i in range(2)] == ["Rock (2)", "Classic Rock (1)"]
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Escape)
    assert edit.text() == "rock" and not popup.isVisible()
    # The first arrow opens the list again. Only the next one chooses a row.
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.waitUntil(popup.isVisible)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() == "rock" and not popup.isVisible()
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.waitUntil(popup.isVisible)
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() == "Rock"
    edit.hide()
    form = TagForm(2, host)
    form.load({"artist": None, "album": None})
    form.show()
    artist = form.inputs["artist"]
    popup = type_in(qtbot, artist, "Old; ech")
    qtbot.keyClick(artist, K.Key_Down)
    qtbot.keyClick(artist, K.Key_Return)
    assert artist.text() == "Old; Écho, North"
    assert form.inputs["album"].text() == ""
    assert not popup.isVisible()
    artist.setText("Écho, North")
    album = form.inputs["album"]
    popup = type_in(qtbot, album, "clo")
    assert "2001" in popup.item(0).text()
    qtbot.keyClick(album, K.Key_Escape)
    qtbot.keyClicks(album, "ver")
    assert album.text() == "clover"


def test_search_and_cover_do_not_pick_a_partial_path(qtbot: Any, library: Any) -> None:
    from beatneat.ui.local_suggestions import inventory_picker

    host = QWidget()
    qtbot.addWidget(host)
    host._session_factory = library  # type: ignore[attr-defined]
    for mode in ("search", "path"):
        edit = QLineEdit(host)
        inventory_picker(edit, mode)
        popup = type_in(qtbot, edit, "same")
        assert edit.text() == "same"
        if mode == "search":
            assert "(3)" in popup.item(0).text()
        else:
            assert popup.count() == 3
            qtbot.keyClick(edit, K.Key_Down)
            label = popup.currentItem().text()
            qtbot.keyClick(edit, K.Key_Return)
            assert Path(edit.text()).is_absolute() and edit.text() in label
        edit.hide()


def test_filtering_a_fixed_choice_is_non_committing(qtbot: Any) -> None:
    from beatneat.ui.local_choices import SearchCombo

    box = SearchCombo()
    qtbot.addWidget(box)
    box.addItem("No line", None)
    box.addItem("North", 1)
    box.addItem("North", 2)
    box.setCurrentIndex(2)
    box.show()
    box.activateWindow()
    box.setFocus()
    qtbot.waitUntil(box.hasFocus)
    qtbot.keyClicks(box, "zzz")
    assert box.currentData() == 2
    qtbot.keyClick(box.filter_edit, K.Key_Return)
    assert box.currentData() == 2
    qtbot.keyClick(box.filter_edit, K.Key_Escape)
    assert box.currentData() == 2 and box.hasFocus()
    qtbot.keyClicks(box, "no")
    qtbot.waitUntil(box.results.isVisible)
    qtbot.keyClick(box.filter_edit, K.Key_Down)
    qtbot.keyClick(box.filter_edit, K.Key_Return)
    assert box.currentData() == 1


def test_complete_naming_part_inside_optional_group(qtbot: Any) -> None:
    from beatneat.ui.path_naming_settings import naming_suggestions

    edit = QLineEdit()
    qtbot.addWidget(edit)
    naming_suggestions(edit)
    edit.setText("<> - {title}")
    edit.setCursorPosition(1)
    popup = type_in(qtbot, edit, "{alb")
    assert any("{album_artist}" in popup.item(i).text() for i in range(popup.count()))
    for _ in range(popup.count()):
        if "{album}" in popup.currentItem().text():
            break
        qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() == "<{album}> - {title}"


def test_network_arrows_leave_the_graph_alone_until_enter(qtbot: Any) -> None:
    from tests.ui.test_genre_relations_views import _panel

    panel = _panel(qtbot, "network")
    before = panel.network.selected_key()
    focus = panel.network.focused_key()
    popup = type_in(qtbot, panel.find_edit, "o")
    assert popup.count() > 1 and "(" in popup.item(0).text()
    qtbot.keyClick(panel.find_edit, K.Key_Down)
    qtbot.keyClick(panel.find_edit, K.Key_Escape)
    assert panel.network.selected_key() == before
    assert panel.network.focused_key() == focus
    qtbot.keyClick(panel.find_edit, K.Key_Down)
    qtbot.waitUntil(popup.isVisible)
    qtbot.keyClick(panel.find_edit, K.Key_Down)
    target = popup.currentItem().text()
    qtbot.keyClick(panel.find_edit, K.Key_Return)
    assert panel.network.selected_key().split("|")[-1] in target


def test_guide_search_opens_directly(qtbot: Any) -> None:
    from beatneat.ui.documentation_workspace import DocumentationWorkspace

    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(1200, 750)
    guide.show()
    guide.activateWindow()
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    opened = []
    guide.contents.open_requested.connect(opened.append)
    edit = guide.contents_search
    edit.setFocus()
    edit.setText("Review")
    qtbot.keyClick(edit, K.Key_Down)
    assert edit.hasFocus() and not opened
    qtbot.keyClick(edit, K.Key_Return)
    assert opened


def test_recovery_known_directories_exclude_files_and_library(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.full_auto_setup import recovery_input

    widget = QWidget()
    qtbot.addWidget(widget)
    music = tmp_path / "Songs"
    music.mkdir()
    outside = tmp_path / "Other"
    outside.mkdir()
    file = tmp_path / "note"
    file.touch()
    edit = recovery_input(widget, [music], [music, music / "sub", outside, file])
    popup = type_in(qtbot, edit, str(tmp_path))
    assert popup.count() == 1
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() == str(outside)


def test_cross_page_history_search_only_navigates(qtbot: Any, monkeypatch: Any) -> None:
    from datetime import UTC, datetime

    from beatneat.db.duplicate_removal_history import PAGE, Removal
    from beatneat.ui import duplicate_history_view as history

    host = QWidget()
    qtbot.addWidget(host)
    host._session_factory = object()  # type: ignore[attr-defined]

    def page(_factory: Any, offset: int) -> Any:
        name = "Other" if not offset else "Echo"
        return [Removal(datetime(2024, 6, 1, tzinfo=UTC), (name,), 1, {}, 0, 1)], not offset

    monkeypatch.setattr(history, "removal_page", page)
    view = history.RemovalHistory(host)
    requests = []
    undos = []
    view.requested.connect(requests.append)
    view.undo.connect(undos.append)
    popup = type_in(qtbot, view.search, "echo")
    # Some locales write a short date with two digits for the year.
    assert "Echo" in popup.item(0).text() and "24" in popup.item(0).text()
    qtbot.keyClick(view.search, K.Key_Return)
    assert requests == [PAGE] and not undos


def test_small_cover_menu_keeps_counts_and_search(qtbot: Any) -> None:
    from beatneat.ui.albums_view import CHIP_FILTERS, AlbumsView

    view = AlbumsView()
    qtbot.addWidget(view)
    view.set_counts(dict.fromkeys(CHIP_FILTERS, 12345), facts_available=True, facts_loaded=True)
    row = view.search_box.parentWidget()
    row.setFixedWidth(560)
    view.show()
    qtbot.waitUntil(view.cover_status.isVisible)
    assert view.search_box.isVisible() and view.cover_status.count() == len(CHIP_FILTERS)
    assert all(
        view.cover_status.itemText(i) == view.chips[key].text()
        for i, key in enumerate(CHIP_FILTERS)
    )
    assert not any(chip.isVisible() for chip in view.chips.values())
    assert (
        view.cover_status.width()
        >= view.cover_status.fontMetrics().horizontalAdvance(view.cover_status.currentText()) + 32
    )


def test_cell_help_uses_the_hovered_row(qtbot: Any) -> None:
    from PySide6.QtCore import QEvent, QPoint, QRect
    from PySide6.QtGui import QHelpEvent, QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QLabel

    from beatneat.ui.library_workspace import LibraryTrackTable

    table = LibraryTrackTable()
    qtbot.addWidget(table)
    model = QStandardItemModel(table)
    for _ in range(24):
        model.appendRow(QStandardItem("Same"))
    table.setModel(model)
    table.resize(720, 410)
    table.show()
    qtbot.waitExposed(table)
    anchors = []
    for row in (0, 1, 9):
        box = table.visualRect(model.index(row, 0))
        pos = box.center()
        table.viewportEvent(QHelpEvent(QEvent.Type.ToolTip, pos, table.viewport().mapToGlobal(pos)))
        help_label = table.findChild(QLabel, "libraryCellHelp")
        assert help_label is not None and help_label.isVisible() and help_label.text() == "Same"
        global_row = QRect(table.viewport().mapToGlobal(QPoint(0, box.y())), box.size())
        global_row.setWidth(table.viewport().width())
        rect = QRect(help_label.mapToGlobal(QPoint()), help_label.size())
        assert not rect.intersects(global_row)
        assert table.screen().availableGeometry().contains(rect)
        anchors.append(rect.top())
    assert anchors[0] != anchors[1]
    qtbot.keyClick(table, K.Key_Escape)
    assert not help_label.isVisible()


def test_saved_pair_search_navigates_across_pages(qtbot: Any, library: Any) -> None:
    from beatneat.ui.duplicate_exclusions_dialog import DuplicateExclusionsDialog

    class Owner(QWidget):
        _session_factory = library

        def _create_ui_automation_service(self) -> Any:
            return self

        def duplicate_exclusions(self, *, limit: int, offset: int) -> Any:
            return {
                "total": 62,
                "exclusions": [
                    {
                        "id": str(i),
                        "remembered_at": "2024",
                        "paths": ["A/Track", "B/Track" + str(i)],
                        "bases": ["exact_file"] * 2,
                    }
                    for i in range(offset, min(62, offset + limit))
                ],
            }

    owner = Owner()
    qtbot.addWidget(owner)
    dialog = DuplicateExclusionsDialog(owner, changed=lambda: pytest.fail("forgot a pair"))
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    popup = type_in(qtbot, dialog.search, "track61")
    assert "B/Track61" in popup.item(0).text()
    qtbot.keyClick(dialog.search, K.Key_Return)
    qtbot.waitUntil(lambda: dialog._current_pair() == "61")
    assert dialog._offset == 50
    # Without a match, Enter belongs to nobody: "Forget this pair" was the default button.
    assert dialog.forget.isEnabled()
    dialog.search.selectAll()
    qtbot.keyClicks(dialog.search, "no such pair")
    qtbot.waitUntil(lambda: not dialog._finder.active)
    qtbot.keyClick(dialog.search, K.Key_Return)
    qtbot.wait(20)
    assert dialog.isVisible() and dialog._current_pair() == "61" and not dialog._runner.busy
    dialog.close()


def test_settings_and_column_menus(qtbot: Any, library: Any) -> None:
    from tests.ui.test_v08xs_settings_workspace import _open_settings

    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.settings_search import LINE_ROLE

    window = MainWindow(library)
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    _open_settings(window)
    settings = window.settings_workspace
    edit = settings.search_box
    edit.setFocus()
    edit.setText("moderate evidence")
    assert settings.search_results.item(0).data(LINE_ROLE).startswith("Moderate evidence")
    qtbot.keyClick(edit, K.Key_Down)
    assert settings.search_results.currentRow() == 1
    qtbot.keyClick(edit, K.Key_Escape)
    assert settings.search_results.isHidden() and settings.search_results.currentItem() is None
    for menu in (window.library_workspace.column_menu(), window.review_page.review_column_menu()):
        search = menu.findChild(QLineEdit, "columnSearch")
        assert search is not None
        search.setText("artist")
        shown = [a.text() for a in menu.actions() if a.isCheckable() and a.isVisible()]
        assert shown and all("artist" in label.lower() for label in shown)
    window.close()


def test_needs_chip_help_is_exact_and_closes_on_scroll(qtbot: Any) -> None:
    from PySide6.QtCore import QEvent, QPoint, QRect
    from PySide6.QtGui import QHelpEvent, QStandardItemModel
    from PySide6.QtWidgets import QLabel

    from beatneat.ui.library_workspace import (
        INVENTORY_NEEDS_COLUMN,
        LIBRARY_NEED_HELP,
        LIBRARY_NEEDS_ROLE,
        LibraryNeedsDelegate,
        LibraryTrackTable,
    )

    table = LibraryTrackTable()
    qtbot.addWidget(table)
    model = QStandardItemModel(40, INVENTORY_NEEDS_COLUMN + 1, table)
    table.setModel(model)
    for i in range(INVENTORY_NEEDS_COLUMN):
        table.hideColumn(i)
    table.resize(630, 420)
    table.setColumnWidth(INVENTORY_NEEDS_COLUMN, 400)
    index = model.index(2, INVENTORY_NEEDS_COLUMN)
    model.setData(index, (("no_genre", "Genre"), ("no_cover", "Cover")), LIBRARY_NEEDS_ROLE)
    table.show()
    qtbot.waitExposed(table)
    box = table.visualRect(index)
    for key, _, chip in LibraryNeedsDelegate.chips(box, table.font(), index):
        pos = chip.center()
        table.viewportEvent(QHelpEvent(QEvent.Type.ToolTip, pos, table.viewport().mapToGlobal(pos)))
        tip = table.findChild(QLabel, "libraryCellHelp")
        assert tip and tip.isVisible() and tip.text().startswith(LIBRARY_NEED_HELP[key]())
        row = QRect(table.viewport().mapToGlobal(QPoint(0, box.y())), box.size())
        assert not QRect(tip.mapToGlobal(QPoint()), tip.size()).intersects(row)
    table.verticalScrollBar().setValue(8)
    assert not tip.isVisible()


def test_stale_result_cannot_fill_a_reused_edit(qtbot: Any) -> None:
    from threading import Event

    from beatneat.ui.local_choices import Choice, Suggestions

    edit = QLineEdit()
    qtbot.addWidget(edit)
    started, release = Event(), Event()

    def delayed(_stop: Event) -> list[Choice]:
        started.set()
        release.wait(2)
        return [Choice("Obsolete", "Obsolete")]

    picker = Suggestions(edit, lambda _: delayed)
    edit.show()
    edit.activateWindow()
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)
    qtbot.keyClicks(edit, "a")
    qtbot.waitUntil(started.is_set)
    qtbot.keyClick(edit, K.Key_Escape)
    edit.setText("New")
    release.set()
    qtbot.waitUntil(lambda: not picker.runner.busy)
    assert not picker.popup.isVisible() and edit.text() == "New"


def test_cover_tool_accepts_one_exact_file_without_running(qtbot: Any, library: Any) -> None:
    from beatneat.config import UserSettings
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.write_cover_page import WriteCoverTool

    tool = WriteCoverTool(UserSettings(), lambda: pytest.fail("No service call"))
    page = ToolRunPage(object, session_factory=library)
    qtbot.addWidget(page)
    page.resize(1150, 780)
    page.open_tool(tool, last_audit=None)
    edit = page._filter_widgets["path"]
    page.set_filter_values({"whole_album": True})
    popup = type_in(qtbot, edit, "same")
    assert popup.count() == 3
    assert not tool.selected_songs(page.query()) and tool.scope_reason(page.query())
    qtbot.keyClick(edit, K.Key_Down)
    chosen = popup.currentItem().text()
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() in chosen
    assert page.query()["whole_album"] is False
    assert tool.selected_songs(page.query()) == (Path(edit.text()),)
    assert not page.apply_button.isEnabled()


@pytest.mark.performance
def test_suggestion_response_on_300000_indexed_tracks() -> None:
    from threading import Event
    from time import perf_counter

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from beatneat.domain.library import InventoryFilter
    from beatneat.ui.local_suggestions import _labels, _read_index, results

    engine = create_engine("sqlite://")
    factory = sessionmaker(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE inventory_records(id INTEGER PRIMARY KEY,status TEXT,artist TEXT,"
            "album TEXT,title TEXT,path TEXT,genre TEXT,genres TEXT,filename TEXT)"
        )
        connection.exec_driver_sql(
            "WITH RECURSIVE songs(id) AS (VALUES(1) UNION ALL SELECT id+1 FROM songs "
            "WHERE id<300000) INSERT INTO inventory_records SELECT id,'ok','Singer '||(id%5000),"
            "'Disc '||(id%20000),'Sóng '||id,'Collèction/'||id||'.mp3',"
            "CASE WHEN id%2=0 THEN 'Rock' ELSE 'Classic Rock' END,NULL,id||'.mp3' FROM songs"
        )
    for field, query in (("genre", "Rock"), ("search", "300000"), ("path", "300000")):
        start = perf_counter()
        index = _read_index(factory, InventoryFilter(include_unavailable=False), field, Event())
        indexed = perf_counter()
        found = results(index, field, query, "", _labels())
        elapsed = perf_counter() - indexed
        print(f"{field} background {indexed - start:.3f}s, match {elapsed:.4f}s")
        assert found and ("150000" if field == "genre" else query) in found[0].label
        assert elapsed < 0.25
        del index
    engine.dispose()


def test_current_custom_names_only_and_a_chosen_one_is_not_added_yet(
    qtbot: Any, library: Any
) -> None:
    from sqlalchemy import select

    from beatneat.db.custom_tag_values import CustomTagSnapshot, store_custom_tag_snapshots
    from beatneat.ui.saved_views_dialog import SavedViewsDialog, TrackViewLayout

    with library.begin() as session:
        snapshots = []
        for i, track in enumerate(session.scalars(select(Track))):
            snapshots.append(
                CustomTagSnapshot(
                    track.id,
                    track.normalized_path,
                    track.size_bytes + i,
                    track.modified_time_ns,
                    {"Caption" + str(i): ("A",)},
                )
            )
        store_custom_tag_snapshots(session, snapshots)

    def invoke(op: str, args: Any) -> Any:
        if op.endswith(".list"):
            return {"items": [], "columns": [{"key": "title", "label": "Title", "group": "Track"}]}
        return {"offset": 0, "total": 0, "items": [], "rows": [], "columns": [], "message": ""}

    dialog = SavedViewsDialog(
        None,
        TrackViewLayout(columns=("title",)),
        invoke=invoke,
        apply=lambda x: pytest.fail(),
        writable=True,
        session_factory=library,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    edit = dialog._custom_name
    popup = type_in(qtbot, edit, "capt")
    assert popup.count() == 1 and popup.item(0).text() == "Caption0"
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() == "Caption0" and dialog._keys() == ("title",)
    # Enter adds the name in the field, also while a list with a longer one is open.
    edit.selectAll()
    qtbot.keyClicks(edit, "Capt")
    qtbot.waitUntil(popup.isVisible)
    qtbot.keyClick(edit, K.Key_Return)
    assert dialog._keys()[-1].endswith("Capt") and not popup.isVisible()
    dialog.close()


def test_inventory_finishes_one_read_for_successive_edits(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    from threading import Event

    from beatneat.ui import local_suggestions as local

    host = QWidget()
    qtbot.addWidget(host)
    host._session_factory = library  # type: ignore[attr-defined]
    edit = QLineEdit(host)
    option = local.inventory_picker(edit, "genre")
    real = local._read_index
    started = Event()
    release = Event()
    reads = []

    def paused(*args: Any) -> Any:
        reads.append(1)
        started.set()
        release.wait(2)
        return real(*args)

    monkeypatch.setattr(local, "_read_index", paused)
    host.show()
    host.activateWindow()
    edit.setFocus()
    qtbot.waitUntil(edit.hasFocus)
    qtbot.keyClicks(edit, "r")
    qtbot.waitUntil(started.is_set)
    qtbot.keyClicks(edit, "ock")
    release.set()
    qtbot.waitUntil(option.popup.isVisible)
    assert option.popup.item(0).text() == "Rock (2)" and reads == [1]


def test_review_uses_only_visible_current_and_proposed_names(qtbot: Any) -> None:
    from types import SimpleNamespace

    from beatneat.ui.local_suggestions import review_picker
    from beatneat.ui.review_queue_index import review_cells
    from beatneat.ui.review_queue_model import ReviewQueueModel

    host = QWidget()
    qtbot.addWidget(host)
    edit = QLineEdit(host)
    model = ReviewQueueModel(host)
    host._review_items = [
        SimpleNamespace(
            current_artist="North",
            proposed_artist="North",
            current_title="Same",
            proposed_title="Sky",
            current_album="Cloud",
            proposed_album=name,
            path=f"Collection/{name}.mp3",
        )
        for name in ("Clouds", "Closed")
    ]  # type: ignore[attr-defined]
    model.reset_rows(
        [0],
        [
            review_cells(("a", "North", "Sky", "Cloud → " + name), None)
            for name in ("Clouds", "Closed")
        ],
    )
    review_picker(edit, model)
    popup = type_in(qtbot, edit, "clo")
    labels = [popup.item(i).text() for i in range(popup.count())]
    assert not any("Closed" in label or "→" in label for label in labels)
    assert any("Cloud (1)" in label for label in labels)
    assert any("Clouds (1)" in label for label in labels)
    qtbot.keyClick(edit, K.Key_Escape)
    model.reset_rows([], [])
    qtbot.wait(90)
    assert not popup.isVisible()


def test_stale_column_and_mouse_selection(qtbot: Any) -> None:
    from beatneat.ui.local_choices import SearchCombo

    combo = SearchCombo()
    qtbot.addWidget(combo)
    combo.addItem("Cloud", 1)
    combo.addItem("Cloud", 2)
    combo.show()
    combo.activateWindow()
    combo.setFocus()
    qtbot.waitUntil(combo.hasFocus)
    combo.showPopup()
    assert combo.results.item(0).text() != combo.results.item(1).text()
    point = combo.results.visualItemRect(combo.results.item(1)).center()
    qtbot.mouseClick(combo.results.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert combo.currentData() == 2
    combo.showPopup()
    combo.clear()
    assert not combo.results.isVisible()


def test_search_never_inserts_an_unusable_long_query(qtbot: Any, library: Any) -> None:
    from beatneat.domain.library import InventoryFilter
    from beatneat.ui.local_suggestions import inventory_picker

    with library.begin() as session:
        session.execute(
            update(Track)
            .values(title="long" + "word" * 55, path="x" * 210 + "/long.mp3")
            .where(Track.id == 1)
        )
    host = QWidget()
    qtbot.addWidget(host)
    host._session_factory = library  # type: ignore[attr-defined]
    edit = QLineEdit(host)
    inventory_picker(edit, "search")
    popup = type_in(qtbot, edit, "long")
    qtbot.keyClick(edit, K.Key_Down)
    qtbot.keyClick(edit, K.Key_Return)
    assert edit.text() != "long" and InventoryFilter(text=edit.text()).text
    assert not popup.isVisible()


def test_long_path_help_and_stale_data(qtbot: Any) -> None:
    from PySide6.QtCore import QEvent, QPoint, QRect
    from PySide6.QtGui import QHelpEvent, QStandardItemModel

    from beatneat.ui.library_workspace import LibraryTrackTable

    table = LibraryTrackTable()
    qtbot.addWidget(table)
    table.resize(720, 490)
    model = QStandardItemModel(30, 1, table)
    table.setModel(model)
    index = model.index(1, 0)
    path = "/".join(["LongFolder"] * 10 + ["First.mp3"])
    model.setData(index, path, Qt.ItemDataRole.ToolTipRole)
    table.show()
    qtbot.waitExposed(table)
    pos = table.visualRect(index).center()
    table.viewportEvent(QHelpEvent(QEvent.Type.ToolTip, pos, table.viewport().mapToGlobal(pos)))
    label = table.cell_help
    assert label.isVisible() and label.text() == path
    bounds = QRect(label.mapToGlobal(QPoint()), label.size())
    assert label.screen().availableGeometry().contains(bounds)
    model.clear()
    assert not label.isVisible()


def test_choice_filter_hides_old_caption_and_resizes(qtbot: Any) -> None:
    from beatneat.ui.local_choices import SearchCombo

    combo = SearchCombo()
    qtbot.addWidget(combo)
    combo.addItem("A very long name", 1)
    combo.addItem("Another", 2)
    combo.resize(310, 36)
    combo.show()
    combo.activateWindow()
    combo.setFocus()
    qtbot.waitUntil(combo.hasFocus)
    combo.showPopup()
    qtbot.keyClicks(combo.filter_edit, "another")
    qtbot.waitUntil(combo.results.isVisible)
    combo.resize(450, 42)
    assert combo.filter_edit.width() >= 400 and combo.filter_edit.text() == "another"
    assert combo.currentData() == 1
    qtbot.keyClick(combo.filter_edit, K.Key_Escape)
    assert combo.currentData() == 1


def test_cell_changed_under_pointer_hides_old_help(qtbot: Any) -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QHelpEvent, QStandardItemModel

    from beatneat.ui.library_workspace import LibraryTrackTable

    table = LibraryTrackTable()
    qtbot.addWidget(table)
    table.resize(720, 490)
    model = QStandardItemModel(4, 1, table)
    table.setModel(model)
    index = model.index(1, 0)
    model.setData(index, "Before")
    table.show()
    qtbot.waitExposed(table)
    pos = table.visualRect(index).center()
    table.viewportEvent(QHelpEvent(QEvent.Type.ToolTip, pos, table.viewport().mapToGlobal(pos)))
    assert table.cell_help.isVisible()
    model.setData(index, "After")
    assert not table.cell_help.isVisible()


def test_column_caption_tracks_available_width_when_opened(qtbot: Any, monkeypatch: Any) -> None:
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMenu, QTableWidget

    from beatneat.ui import table_fit
    from beatneat.ui.local_choices import column_choice

    table = QTableWidget(1, 1)
    qtbot.addWidget(table)
    fit = SimpleNamespace(given_way=set())
    monkeypatch.setattr(table_fit, "fitter_for", lambda _: fit)
    menu = QMenu(table)
    action = column_choice(menu, table, "Length", 0)
    assert action.text() == "Length"
    table.hideColumn(0)
    fit.given_way.add(0)
    changes = []
    action.toggled.connect(changes.append)
    menu.aboutToShow.emit()
    assert action.isChecked() and action.text() == "Length (hidden for space)"
    fit.given_way.clear()
    menu.aboutToShow.emit()
    assert not action.isChecked() and action.text() == "Length" and not changes


def test_refresh_of_choice_labels_cancels_old_filter(qtbot: Any) -> None:
    from beatneat.ui.local_choices import SearchCombo

    combo = SearchCombo()
    qtbot.addWidget(combo)
    combo.addItem("North", 1)
    combo.addItem("Cloud", 2)
    combo.show()
    combo.activateWindow()
    combo.setFocus()
    qtbot.waitUntil(combo.hasFocus)
    combo.showPopup()
    qtbot.keyClicks(combo.filter_edit, "cloud")
    qtbot.waitUntil(lambda: combo.results.isVisible() and combo.results.count() == 1)
    combo.setItemText(1, "Sea")
    assert combo.currentData() == 1 and not combo.results.isVisible()


def test_album_preference_also_recognizes_compilation_tracks(library: Any) -> None:
    from threading import Event

    from beatneat.domain.library import InventoryFilter
    from beatneat.ui.local_suggestions import _labels, _read_index, results

    with library.begin() as session:
        session.execute(update(Track).values(album_artist="Many singers"))
    index = _read_index(library, InventoryFilter(include_unavailable=False), "album", Event())
    found = results(index, "album", "clo", "Écho, North", _labels())
    assert "2001" in found[0].label and found[0].value == "Clouds"


def test_review_card_ignores_small_movements_and_discards_a_reset(qtbot: Any) -> None:
    from tests.ui.test_v08xh_review_hover_card import _controller
    from tests.ui.test_v0865_review_layout import _move_to

    window, controller, _builds = _controller(qtbot, delay=10)
    window.table.horizontalHeader().setStretchLastSection(True)
    _move_to(window, 3, 40)
    qtbot.waitUntil(lambda: controller.card_visible)
    start = controller.card.pos()
    _move_to(window, 3, 43)
    assert controller.card.pos() == start
    window.table.model().modelReset.emit()
    assert not controller.card_visible and controller.hovered_row == -1


def test_review_short_text_stays_beside_its_row(qtbot: Any) -> None:
    from PySide6.QtCore import QRect
    from tests.ui.test_v08xh_review_hover_card import _controller, _move

    window, controller, _builds = _controller(qtbot, mode="short_text", delay=10)
    for row in (2, 3):
        _move(window, row)
        qtbot.waitUntil(lambda i=row: controller.last_short_text.startswith(window.items[i].path))
        hint = controller.short_help
        band = QRect(controller._row_rect(row))
        band.moveTopLeft(window.table.viewport().mapToGlobal(band.topLeft()))
        assert hint.isVisible() and hint.text() == controller.last_short_text
        assert not hint.frameGeometry().intersects(band)
    qtbot.keyClick(window.table, K.Key_Escape)
    assert not hint.isVisible()


def test_row_help_leaves_the_checkbox_clickable_at_either_edge(qtbot: Any) -> None:
    from PySide6.QtCore import QEvent, QPoint, QRect
    from PySide6.QtGui import QHelpEvent, QStandardItemModel

    from beatneat.ui.library_workspace import INVENTORY_SELECT_COLUMN, LibraryTrackTable

    table = LibraryTrackTable()
    qtbot.addWidget(table)
    table.set_auto_initial_selection(False)  # The Library never checks the first song for us.
    model = QStandardItemModel(60, INVENTORY_SELECT_COLUMN + 1, table)
    table.setModel(model)
    for i in range(INVENTORY_SELECT_COLUMN):
        table.hideColumn(i)
    table.horizontalHeader().setStretchLastSection(True)
    table.resize(688, 480)
    table.show()
    qtbot.waitExposed(table)
    viewport = table.viewport()
    first = table.rowAt(2)
    last = table.rowAt(viewport.height() - 2)
    for row, x in ((first, 3), (last, viewport.width() - 5)):
        index = model.index(row, INVENTORY_SELECT_COLUMN)
        model.setData(index, f"Choice {row}", Qt.ItemDataRole.ToolTipRole)
        band = table.visualRect(index).intersected(viewport.rect())
        pos = QPoint(x, band.center().y())
        table.viewportEvent(QHelpEvent(QEvent.Type.ToolTip, pos, viewport.mapToGlobal(pos)))
        hint = table.cell_help
        assert hint.isVisible() and hint.text() == f"Choice {row}"
        rect = QRect(viewport.mapToGlobal(band.topLeft()), band.size())
        assert not hint.frameGeometry().intersects(rect)
        assert table.screen().availableGeometry().contains(hint.frameGeometry())
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pos)
        assert table.selectionModel().isRowSelected(row)
    table.resize(500, 410)
    assert not table.cell_help.isVisible()
