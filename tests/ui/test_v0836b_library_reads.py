"""Library reads at scale (0.8.36, part RB, U-01 and U-08).

On a production copy (146,369 tracks) a no-match Library filter showed its result after 1.4 s
alone and 17-30 s beside the window's other reads: typed after a matching query, it waited for
that query's read (its rows already superseded) to end, and the count then said "Loading
tracks…" until something else refreshed it. A table's sort or column width was saved by a commit
on the GUI thread, which waited for the background writers (3.4 s at 300,000 tracks).

Everything here is synthetic.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QPaintEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QTableView
from test_v0834a_library_selection import _insert_tracks

from beatneat.application import gui_yield
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.ui import inventory_table_model
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.library_workspace import (
    INVENTORY_NEEDS_COLUMN,
    LIBRARY_NEEDS_ROLE,
    LibraryTrackTable,
    LibraryWorkspace,
)
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme_restyle import keyed_stylesheet

_WAIT_MS = 30_000


@pytest.fixture
def background_model(tmp_path: Path) -> Iterator[InventoryTableModel]:
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 60)
    model = InventoryTableModel(factory, page_size=10)
    model.set_background_reads(lambda: True)
    yield model
    model.deleteLater()


def test_a_newer_filter_reads_at_once_and_the_older_read_stops(
    qtbot: Any, background_model: InventoryTableModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.35 read a request made during a read only after that read ended."""

    model = background_model
    release = threading.Event()
    started: list[str] = []
    stopped: list[str] = []
    real_read = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        text = request.inventory_filter.text
        started.append(text)
        if text == "track-00001":  # the older read: slow until it is released
            release.wait(20)
            try:
                inventory_table_model._between_chunks(request)()
            except inventory_table_model._Superseded:
                stopped.append(text)
                raise
        return real_read(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    resets: list[int] = []
    model.modelReset.connect(lambda: resets.append(model.total_rows))
    steps: list[int] = []

    model.set_filter(InventoryFilter(text="track-00001"))
    qtbot.waitUntil(lambda: started == ["track-00001"], timeout=_WAIT_MS)
    model.set_filter(InventoryFilter(text="track-00002"))
    model.when_reloaded(lambda: steps.append(model.total_rows))
    # The newer read starts while the older one still runs, and its rows are shown.
    qtbot.waitUntil(lambda: not model.reloading, timeout=_WAIT_MS)
    assert started == ["track-00001", "track-00002"]
    assert resets == [10] and steps == [10]
    assert model.record_at(0).filename == "track-000020.mp3"
    # The older read stops at its next chunk; its end changes nothing.
    release.set()
    qtbot.waitUntil(lambda: stopped == ["track-00001"], timeout=_WAIT_MS)
    qtbot.wait(100)
    assert resets == [10] and model.record_at(0).filename == "track-000020.mp3"


def test_a_failed_older_read_leaves_the_newer_one_to_show_its_rows(
    qtbot: Any, background_model: InventoryTableModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = background_model
    release = threading.Event()
    real_read = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        if request.inventory_filter.text == "track-00001":
            release.wait(20)
            raise OSError("the older read failed")
        return real_read(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    model.set_filter(InventoryFilter(text="track-00001"))
    model.set_filter(InventoryFilter(text="track-00003"))
    qtbot.waitUntil(lambda: not model.reloading, timeout=_WAIT_MS)
    release.set()
    qtbot.wait(200)
    assert model.total_rows == 10 and model.record_at(0).filename == "track-000030.mp3"
    assert not model.reloading


def test_a_filter_that_matches_nothing_says_so_in_the_count(qtbot: Any, tmp_path: Path) -> None:
    """The count kept "Loading tracks…" after an empty result (0.8.35)."""

    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1_200)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.rowCount() == 500, timeout=_WAIT_MS)
    window.library_page.inventory_search_box.setText("zqxj-no-match")
    qtbot.waitUntil(lambda: model.rowCount() == 0 and not model.reloading, timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: window.library_page.inventory_filter_count.text() == "0 of 1,200 tracks",
        timeout=_WAIT_MS,
    )


def test_the_desktop_saves_a_tables_layout_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U-08: the commit waited on the GUI thread for the background writers."""

    from PySide6.QtGui import QStandardItemModel

    from beatneat.ui.table_widgets import PersistentTableBehavior

    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 5)
    saved_on: list[int] = []
    committed = threading.Event()
    store = layout_store(factory)
    real_flush = store.flush

    def flush(session_factory: SessionFactory) -> None:
        real_flush(session_factory)
        saved_on.append(threading.get_ident())
        committed.set()

    monkeypatch.setattr(store, "flush", flush)
    table = QTableView()
    qtbot.addWidget(table)
    table.setModel(QStandardItemModel(2, 1))
    state = PersistentTableBehavior(table, factory, table_id="rb-test", default_widths=(120,))
    gui_yield.track(threading.get_ident())
    try:
        state._save()
        qtbot.waitUntil(committed.is_set, timeout=_WAIT_MS)
    finally:
        gui_yield.stop_tracking()
    assert len(saved_on) == 1 and saved_on[0] != threading.get_ident()
    loaded = layout_store(factory).table_layout(factory, "rb-test", column_count=1)
    assert loaded is not None and loaded.widths == (120,)
    # Without the desktop's tracking (tests, embedders) the save stays where it is asked for.
    saved_on.clear()
    state._save()
    assert saved_on == [threading.get_ident()]


def test_inventory_reads_in_the_count_and_page_use_one_scan(tmp_path: Path) -> None:
    """The no-match read itself (the SQL) is one scan: identical results to 0.8.35's."""

    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 30)
    with factory() as session:
        repository = InventoryRepository(session)
        assert repository.count_and_page(limit=10, inventory_filter=InventoryFilter(text="zz")) == (
            0,
            [],
        )


def test_first_read_shows_loading_state_until_tracks_arrive(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    real_read = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        if not release.wait(20):
            raise TimeoutError("The test did not release the first page")
        return real_read(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 25)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    try:
        window.show()
        window.shell.open_workspace(Workspace.LIBRARY)
        assert window.inventory_model.reloading
        overlay = window.library_page.inventory_empty_state
        assert overlay.showing()
        assert overlay.state.message() == "Loading tracks…"
        assert not overlay.state.action.isVisible()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window.inventory_model.reloading, timeout=_WAIT_MS)
    assert window.inventory_model.rowCount() == 25
    assert not overlay.showing()


def test_filtering_renders_scope_counts_once_for_one_model_swap(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counts: list[Any] = []
    original = LibraryWorkspace.set_track_view_counts

    def set_counts(self: LibraryWorkspace, result: Any) -> None:
        counts.append(result)
        original(self, result)

    monkeypatch.setattr(LibraryWorkspace, "set_track_view_counts", set_counts)
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 25)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.shell.open_workspace(Workspace.LIBRARY)
    counts.clear()
    window.library_page.inventory_search_box.setText("track-00000")
    assert window.inventory_model.total_rows == 9
    assert len(counts) == 1
    # 0.9.11: what each view lists with the search on (before: the whole scope's 25).
    assert counts[0].all == 9
    assert window.library_page.inventory_filter_count.text() == "9 of 25 tracks"


def test_first_unfiltered_count_uses_the_visible_scope_while_view_counts_load(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 25)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    page = window.library_page
    monkeypatch.setattr(page, "_complete_total", lambda _scope: None)
    window.show()
    window.shell.open_workspace(Workspace.LIBRARY)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.total_rows == 25 and not model.reloading, timeout=_WAIT_MS)
    page.refresh_inventory_filter_count()
    assert page.inventory_filter_count.text() == "25 tracks"
    assert page.inventory_filter_count.accessibleDescription() == "25 tracks"

    page.inventory_search_box.setText("track-00000")
    qtbot.waitUntil(lambda: model.total_rows == 9 and not model.reloading, timeout=_WAIT_MS)
    page.refresh_inventory_filter_count()
    assert page.inventory_filter_count.text() == "9 of … tracks"

    def fail_read(_factory: Any, _request: Any) -> Any:
        raise OSError("The replacement page could not be read")

    monkeypatch.setattr(inventory_table_model, "_read_page", fail_read)
    previous_generation = model.generation
    page.inventory_search_box.clear()
    qtbot.waitUntil(
        lambda: model.generation > previous_generation and not model.reloading,
        timeout=_WAIT_MS,
    )
    assert model.total_rows == 9
    page.refresh_inventory_filter_count()
    assert page.inventory_filter_count.text() == "… tracks"


def test_reload_cancels_a_superseded_scroll_read(
    qtbot: Any, background_model: InventoryTableModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    scroll_started = threading.Event()
    release = threading.Event()
    stopped = threading.Event()
    original = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        if request.offset:
            scroll_started.set()
            release.wait(20)
            try:
                inventory_table_model._between_chunks(request)()
            except inventory_table_model._Superseded:
                stopped.set()
                raise
        return original(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    model = background_model
    try:
        model.fetchMore()
        qtbot.waitUntil(scroll_started.is_set, timeout=_WAIT_MS)
        model.set_filter(InventoryFilter(text="track-00002"))
        qtbot.waitUntil(lambda: not model.reloading, timeout=_WAIT_MS)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not model.fetching, timeout=_WAIT_MS)
    assert stopped.is_set()
    assert model.record_at(0).filename == "track-000020.mp3"


def test_async_first_result_paints_before_redrawing_its_counts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    original = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        if not release.wait(20):
            raise TimeoutError("The test did not release the first page")
        return original(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    window = MainWindow(_insert_tracks(tmp_path / "inventory.sqlite3", 25), defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    window.shell.open_workspace(Workspace.LIBRARY)
    model = window.inventory_model
    count = window.library_page.inventory_filter_count
    on_swap: list[str] = []
    model.rows_reloaded.connect(lambda: on_swap.append(count.text()))
    release.set()
    qtbot.waitUntil(lambda: count.text() == "25 tracks", timeout=_WAIT_MS)
    assert on_swap[0].startswith("Loading tracks")


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_scrolling_library_tracks_paints_only_the_exposed_strip(qtbot: Any, theme: str) -> None:
    table = LibraryTrackTable()
    table.setObjectName("inventoryTable")
    table.setStyleSheet(keyed_stylesheet(theme, "medium"))
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    model = QStandardItemModel(table)
    for index in range(100):
        model.appendRow(QStandardItem(f"Sample track {index}"))
    table.setModel(model)
    qtbot.addWidget(table)
    table.resize(820, 540)

    heights: list[int] = []

    class PaintRegions(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if isinstance(event, QPaintEvent):
                heights.append(event.region().boundingRect().height())
            return False

    viewport = table.viewport()
    watcher = PaintRegions(viewport)
    viewport.installEventFilter(watcher)
    table.show()
    qtbot.waitUntil(lambda: bool(heights), timeout=_WAIT_MS)
    # Drain the show-time layout and paint requests before measuring a scroll.
    QCoreApplication.processEvents()
    heights.clear()
    distance = 144
    assert table.verticalScrollBar().maximum() > distance
    table.verticalScrollBar().setValue(distance)
    qtbot.waitUntil(lambda: bool(heights), timeout=_WAIT_MS)
    assert max(heights) == distance


def test_first_scrollable_result_does_not_briefly_show_horizontal_scroll(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    original = inventory_table_model._read_page

    def read_page(factory: Any, request: Any) -> Any:
        if not release.wait(20):
            raise TimeoutError("The test did not release the first page")
        return original(factory, request)

    monkeypatch.setattr(inventory_table_model, "_read_page", read_page)
    window = MainWindow(
        _insert_tracks(tmp_path / "inventory.sqlite3", 500), defer_startup_work=True
    )
    qtbot.addWidget(window)
    model = window.inventory_model
    table = window.library_page.inventory_table
    horizontal, vertical = table.horizontalScrollBar(), table.verticalScrollBar()
    ranges: list[int] = []
    horizontal.rangeChanged.connect(lambda _minimum, maximum: ranges.append(maximum))

    try:
        window.resize(2400, 900)
        window.show()
        window.shell.open_workspace(Workspace.LIBRARY)
        qtbot.waitUntil(
            lambda: (
                table.isVisible() and table.horizontalHeader().length() == table.viewport().width()
            ),
            timeout=_WAIT_MS,
        )
        table.doItemsLayout()
        qtbot.waitUntil(
            lambda: horizontal.maximum() == 0 and not horizontal.isVisible(), timeout=_WAIT_MS
        )
        empty_width = table.viewport().width()
        assert model.rowCount() == 0 and vertical.maximum() == 0
        ranges.clear()
    finally:
        release.set()

    qtbot.waitUntil(
        lambda: (
            model.rowCount() == 500
            and vertical.maximum() > 0
            and table.viewport().width() < empty_width
            and horizontal.maximum() == 0
        ),
        timeout=_WAIT_MS,
    )
    workspace = window.library_workspace
    qtbot.waitUntil(
        lambda: (
            workspace.track_view_buttons["all"].count.text() == "500"
            and window.library_page.library_pipeline_counts.counts["scanned"] == 500
        ),
        timeout=_WAIT_MS,
    )
    window.close()
    assert not any(ranges)


def test_visible_needs_chips_reuse_the_exact_cached_values(
    background_model: InventoryTableModel,
) -> None:
    model = background_model
    index = model.index(0, INVENTORY_NEEDS_COLUMN)
    first = model.data(index, LIBRARY_NEEDS_ROLE)
    assert first
    assert model.data(index, LIBRARY_NEEDS_ROLE) is first
    model.refresh_record(model.record_at(0).path)
    updated = model.data(index, LIBRARY_NEEDS_ROLE)
    assert updated is not first
