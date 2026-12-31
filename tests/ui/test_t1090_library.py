"""A tag edit and its Undo refresh one consistent view of each loaded Library row."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.ui.test_v08xl_library_refresh import _seed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.library_workspace import INVENTORY_NEEDS_COLUMN, LIBRARY_NEEDS_ROLE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.fixture
def library(qtbot: Any, tmp_path: Path) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed(factory, tmp_path / "Music")
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(
                title="Original", metadata_state="read", artwork_count=0
            )
        )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)
    yield window
    window.close()


def _write(window: MainWindow, title: str, rows: int = 1) -> None:
    model = window.inventory_model
    records = [model.record_at(index) for index in range(rows)]
    with window._session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id.in_([row.id for row in records]))
            .values(title=title)
        )
    for record in records:
        window._queue_live_list_refresh(record.path, review=True, history=True)
    window._live_list_refresh_timer.stop()
    window._flush_live_list_refreshes()


def test_closed_library_drops_pending_and_late_refreshes(library: MainWindow) -> None:
    model = library.inventory_model
    original = model.record_at(0)
    with library._session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == original.id)
            .values(title="Committed just before close")
        )
    library._queue_live_list_refresh(original.path, review=True, history=True)
    assert library._live_list_refresh_timer.isActive()
    assert library.close()
    # A queued timeout may already be in transit; emulate its delivery without sleeping.
    library._flush_live_list_refreshes()
    assert model.record_at(0).title == "Original"
    assert not library._live_list_refresh_timer.isActive()
    library._queue_live_list_refresh(original.path, duplicates=True)
    assert not library._live_list_refresh_timer.isActive()
    assert not library._live_list_refresh_paths
    assert not library._live_list_refresh_surfaces


def test_edit_and_undo_keep_the_inspector_and_needs_current(library: MainWindow) -> None:
    model = library.inventory_model
    table = library.library_page.inventory_table
    pane = library.library_workspace.track_details
    first = model.record_at(0)
    needs = model.index(0, INVENTORY_NEEDS_COLUMN)
    roles: list[int] = []
    model.dataChanged.connect(lambda _start, _end, changed: roles.extend(changed))
    assert {"no_cover", "no_genre"} <= set(first.needs)
    for title in ("New title", "Original"):
        roles.clear()
        _write(library, title)
        assert model.record_at(0).title == pane.track_heading.text() == title
        assert {"no_cover", "no_genre"} <= {need for need, _ in needs.data(LIBRARY_NEEDS_ROLE)}
        assert LIBRARY_NEEDS_ROLE in roles
        assert [index.row() for index in table.selectionModel().selectedRows()] == [0]
        assert model.record_at(0).id == first.id


def test_one_worker_read_per_burst_and_a_later_selection_wins(
    library: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = library.inventory_model
    model.set_background_reads(lambda: True)
    gui = threading.get_ident()
    reads = []
    release = threading.Event()
    read = InventoryRepository.list_rows

    def delayed(repository: InventoryRepository, ids: list[int], **options: Any) -> Any:
        reads.append((threading.get_ident(), tuple(ids), options))
        if threading.get_ident() != gui:
            release.wait(10)
        return read(repository, ids, **options)

    monkeypatch.setattr(InventoryRepository, "list_rows", delayed)
    try:
        _write(library, "Revised", rows=2)
        qtbot.waitUntil(lambda: bool(reads), timeout=2500)
        library.library_page.inventory_table.selectRow(2)
    finally:
        release.set()
    qtbot.waitUntil(lambda: model.record_at(0).title == "Revised")
    [(thread, ids, options)] = reads
    assert thread != gui
    assert set(ids) == {model.record_at(row).id for row in (0, 1)}
    assert options == {"inventory_filter": model.shown_filter, "include_needs": True}
    assert model.record_at(1).title == "Revised"
    assert library.library_workspace.track_details.track_heading.text() == "Original"


def test_an_old_row_read_cannot_overwrite_a_new_reload(
    library: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = library.inventory_model
    model.set_background_reads(lambda: True)
    started, release = threading.Event(), threading.Event()
    read = InventoryRepository.list_rows

    def delayed(repository: InventoryRepository, ids: list[int], **options: Any) -> Any:
        records = read(repository, ids, **options)
        started.set()
        release.wait(10)
        return records

    monkeypatch.setattr(InventoryRepository, "list_rows", delayed)
    try:
        _write(library, "Earlier")
        qtbot.waitUntil(started.is_set, timeout=2500)
        with library._session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(title="Latest"))
        model.reload()
        qtbot.waitUntil(lambda: model.record_at(0).title == "Latest")
    finally:
        release.set()
    qtbot.waitUntil(lambda: not model._refresh_runner.busy)
    assert model.record_at(0).title == "Latest"
