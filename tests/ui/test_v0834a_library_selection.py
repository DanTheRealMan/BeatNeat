"""0.8.34 (part SA): Library's selection and reads without blocking the GUI thread.

The UI sweep of 0.8.33 on a production-size library (146,369 tracks) found:

* T-01: Clear during Select all did not hold: when the paging ended every row was selected
  again, and a selection made meanwhile was replaced.
* T-02: Select all paged every row into the table on the GUI thread (6.5 minutes, stalls of up
  to 34 s).
* T-03: with every row selected, each Review click walked every selected Library row (6-22 s).
* T-04: each filter key, state, format and sort read the table on the GUI thread (0.2-3.6 s), as
  did the start-up's first page.
* T-16: Ctrl+End and the scroll bar's end reached only the loaded rows and nothing said so.

Everything here is synthetic.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication
from sqlalchemy import text
from tests.ui.progress_wait import wait_for_progress

import beatneat.ui.library_actions_controller as actions_module
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.main_window import MainWindow

_WAIT_MS = 30_000


def _insert_tracks(factory_path: Path, count: int, *, ready_every: int = 0) -> SessionFactory:
    """A database of ``count`` tracks named track-000001.mp3 ... in one statement."""

    engine = create_database(factory_path)
    fingerprint = (
        f"CASE WHEN number % {ready_every} = 0 THEN 'ready' ELSE 'not_started' END"
        if ready_every
        else "'not_started'"
    )
    review = "CASE WHEN number % 7 = 0 THEN 'required' ELSE 'not_ready' END"
    # The key normalize_path gives each path (os.path.normcase: lower case on Windows only), so
    # the repository finds a row by its path on every platform.
    if os.name == "nt":
        path_sql = r"printf('C:\synthetic\track-%06d.mp3', number)"
        key_sql = r"printf('c:\synthetic\track-%06d.mp3', number)"
    else:
        path_sql = key_sql = "printf('/synthetic/track-%06d.mp3', number)"
    with engine.begin() as connection:
        connection.execute(
            text(
                f"""
                WITH RECURSIVE sequence(number) AS (
                    SELECT 1 UNION ALL SELECT number + 1 FROM sequence WHERE number < {count}
                )
                INSERT INTO inventory_records (
                    path, normalized_path, filename, size_bytes, modified_time_ns,
                    status, discovered_at, artwork_count, metadata_state,
                    fingerprint_state, provider_lookup_state, identification_state,
                    recording_confidence_band, release_confidence_band,
                    review_state, candidate_count
                )
                SELECT
                    {path_sql},
                    {key_sql},
                    printf('track-%06d.mp3', number),
                    1000 + number, number, 'ok', '2026-11-21 00:00:00.000000', 0, 'read',
                    {fingerprint}, 'not_started', 'not_started', 'unmatched', 'unmatched',
                    {review}, 0
                FROM sequence
                """
            )
        )
    return create_session_factory(engine)


def _paged_window(qtbot: object, tmp_path: Path, *, count: int = 30, page: int = 10) -> MainWindow:
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", count)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    window.inventory_model._page_size = page
    window.inventory_model.reload()
    qtbot.wait(20)  # type: ignore[attr-defined]  # the table's first-row selection settles
    assert window.inventory_model.rowCount() == min(page, count)
    return window


def _selected(window: MainWindow) -> list[int]:
    return sorted(
        index.row() for index in window.library_page.inventory_table.selectionModel().selectedRows()
    )


def _runner_idle(window: MainWindow) -> bool:
    runner = getattr(window.library_actions_controller, "_select_all_runner", None)
    return runner is None or not runner.busy


# --- T-01: Clear stops a Select all that is still being read ----------------------------------


def test_clear_during_select_all_keeps_the_selection_cleared(qtbot: object, tmp_path: Path) -> None:
    window = _paged_window(qtbot, tmp_path)
    header = window.library_page.inventory_header

    header.toggled_all.emit(True)
    assert window._inventory_select_all_pending
    # Clear before the first page or read lands.
    window.library_workspace.clear_selection_button.click()

    qtbot.waitUntil(lambda: not window._inventory_select_all_pending, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: _runner_idle(window), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(200)  # type: ignore[attr-defined]
    assert _selected(window) == []
    assert window.library_actions_controller.inventory_selection_count() == 0
    assert window.library_actions_controller.selected_inventory_paths() == ()
    assert header._check_state is Qt.CheckState.Unchecked


def test_a_row_chosen_during_select_all_stays_the_selection(qtbot: object, tmp_path: Path) -> None:
    window = _paged_window(qtbot, tmp_path)
    table = window.library_page.inventory_table

    window.library_page.inventory_header.toggled_all.emit(True)
    table.selectRow(2)  # a click on a row while every row is read

    qtbot.waitUntil(lambda: not window._inventory_select_all_pending, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: _runner_idle(window), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(200)  # type: ignore[attr-defined]
    assert _selected(window) == [2]
    expected = window.inventory_model.record_at(2).path
    assert window.library_actions_controller.selected_inventory_paths() == (expected,)


def test_escape_and_the_header_stop_a_select_all_being_read(qtbot: object, tmp_path: Path) -> None:
    window = _paged_window(qtbot, tmp_path)
    table = window.library_page.inventory_table
    header = window.library_page.inventory_header

    header.toggled_all.emit(True)
    qtbot.keyClick(table, Qt.Key.Key_Escape)  # type: ignore[attr-defined]
    assert not window._inventory_select_all_pending
    assert "stopped" in window.status_label.text()

    header.toggled_all.emit(True)
    header.toggled_all.emit(False)
    assert not window._inventory_select_all_pending
    qtbot.waitUntil(lambda: _runner_idle(window), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(200)  # type: ignore[attr-defined]
    assert _selected(window) == []


# --- T-02: Select all is a selection of the filter, read off the GUI thread -------------------


def test_select_all_selects_every_filtered_row_without_paging_them_in(
    qtbot: object, tmp_path: Path
) -> None:
    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    model = window.inventory_model
    actions = window.library_actions_controller
    with window._session_factory() as session:
        expected = tuple(
            record.path
            for record in InventoryRepository(session).list_page(
                limit=100, offset=0, inventory_filter=model.inventory_filter
            )
        )

    window.library_page.inventory_header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending, timeout=_WAIT_MS)  # type: ignore[attr-defined]

    # The table still holds one page; the selection is every row of the filter.
    assert model.rowCount() == 10
    assert _selected(window) == list(range(10))
    assert actions.inventory_selection_count() == 30
    assert actions.selected_inventory_paths() == expected
    assert window.status_label.text() == "Selected 30 filtered Library tracks"
    assert window.library_page.inventory_header._check_state is Qt.CheckState.Checked
    assert window.library_workspace.selection_count_label.text() == "30 selected"
    # Rows loaded later join the selection.
    model.fetchMore()
    assert _selected(window) == list(range(20))
    assert actions.inventory_selection_count() == 30
    assert window.status_label.text() == "Selected 30 filtered Library tracks"
    window.library_page.inventory_header.toggled_all.emit(False)
    assert not window.status_label.text()


def test_ctrl_deselects_rows_from_every_row_selection_and_a_click_replaces_it(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    model = window.inventory_model
    actions = window.library_actions_controller
    table = window.library_page.inventory_table
    window.library_page.inventory_header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: actions.every_filtered_row_selected is not None, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    all_paths = actions.selected_inventory_paths()
    excluded = model.record_at(3).path

    monkeypatch.setattr(
        QApplication, "keyboardModifiers", staticmethod(lambda: Qt.KeyboardModifier.ControlModifier)
    )
    table.selectionModel().select(
        model.index(3, 0),
        QItemSelectionModel.SelectionFlag.Deselect | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert actions.inventory_selection_count() == 29
    assert excluded not in actions.selected_inventory_paths()
    assert window.library_page.inventory_header._check_state is Qt.CheckState.PartiallyChecked
    table.selectionModel().select(
        model.index(3, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert actions.selected_inventory_paths() == all_paths

    monkeypatch.setattr(
        QApplication, "keyboardModifiers", staticmethod(lambda: Qt.KeyboardModifier.NoModifier)
    )
    table.selectRow(5)  # a plain click: the table's own selection again
    assert actions.every_filtered_row_selected is None
    assert actions.inventory_selection_count() == 1
    assert actions.selected_inventory_paths() == (model.record_at(5).path,)


def test_select_all_of_one_page_selects_at_once(qtbot: object, tmp_path: Path) -> None:
    window = _paged_window(qtbot, tmp_path, count=8, page=10)

    window.library_page.inventory_header.toggled_all.emit(True)

    assert not window._inventory_select_all_pending
    assert _selected(window) == list(range(8))
    assert window.library_actions_controller.every_filtered_row_selected is None
    assert window.status_label.text() == "Selected 8 filtered Library tracks"
    table = window.library_page.inventory_table
    table.selectRow(2)
    assert not window.status_label.text()
    window.library_page.inventory_header.toggled_all.emit(True)
    window.status_label.setText("Another message")
    table.clearSelection()
    assert window.status_label.text() == "Another message"


def test_select_all_keeps_the_gui_thread_free_on_a_large_library(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 60,000-track selection completes from a worker while the table keeps one page."""

    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 60_000, ready_every=3)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    window.show()
    actions = window.library_actions_controller
    read_entered = threading.Event()
    release_read = threading.Event()
    read_threads: list[threading.Thread] = []
    read_selection = actions_module.read_filter_selection
    chunks = 0

    def held_read(*args, **kwargs):
        thread = threading.current_thread()
        read_threads.append(thread)
        read_entered.set()
        assert thread is not threading.main_thread(), "Select all read ran on the GUI thread"
        assert release_read.wait(_WAIT_MS / 1000)
        stopped = kwargs["stopped"]

        def between_chunks() -> bool:
            nonlocal chunks
            chunks += 1
            return stopped()

        kwargs["stopped"] = between_chunks
        return read_selection(*args, **kwargs)

    monkeypatch.setattr(actions_module, "read_filter_selection", held_read)
    try:
        window.library_page.inventory_header.toggled_all.emit(True)
        runner = actions._select_all_runner
        assert runner is not None
        qtbot.waitUntil(read_entered.is_set, timeout=_WAIT_MS)  # type: ignore[attr-defined]
        assert read_threads and all(
            thread is not threading.main_thread() for thread in read_threads
        )
        assert window._inventory_select_all_pending

        # The event loop and action handlers both respond before the held read can finish.
        tick = QTimer()
        tick.setSingleShot(True)
        with qtbot.waitSignal(tick.timeout, timeout=_WAIT_MS):  # type: ignore[attr-defined]
            tick.start(0)
        actions.update_filename_rename_action()
        actions.update_library_actions()
        assert window._inventory_select_all_pending
        assert window.inventory_model.rowCount() == 500

        selected = QSignalSpy(runner.succeeded)
        release_read.set()
        wait_for_progress(qtbot, lambda: selected.count() > 0, lambda: chunks)
    finally:
        release_read.set()

    assert actions.inventory_selection_count() == 60_000
    assert window.inventory_model.rowCount() == 500
    assert not window._inventory_select_all_pending


# --- T-03: no handler walks every selected row --------------------------------------------------


def test_actions_and_review_handlers_do_not_walk_every_selected_row(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _paged_window(qtbot, tmp_path, count=30, page=40)
    actions = window.library_actions_controller
    window.library_page.inventory_table.selectAll()
    actions.update_library_actions()
    calls = [0]
    record_at = InventoryTableModel.record_at

    def counted(model: InventoryTableModel, row: int) -> object:
        calls[0] += 1
        return record_at(model, row)

    monkeypatch.setattr(InventoryTableModel, "record_at", counted)
    # A Review click updates the rename button and Library's actions; the selection did not
    # change, so nothing is walked again.
    actions.update_filename_rename_action()
    actions.update_library_actions()
    actions.update_audio_integrity_selection_status()
    assert calls[0] == 0
    assert window.library_workspace.selection_count_label.text() == "30 selected"


def test_every_row_selection_counts_refreshed_rows_as_they_are(
    qtbot: object, tmp_path: Path
) -> None:
    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    actions = window.library_actions_controller
    model = window.inventory_model
    window.library_page.inventory_header.toggled_all.emit(True)
    qtbot.waitUntil(lambda: actions.every_filtered_row_selected is not None, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert not actions.inventory_selection_fingerprinted()
    with window._session_factory() as session:
        session.execute(text("UPDATE inventory_records SET fingerprint_state = 'ready'"))
        session.commit()
    for row in range(model.rowCount()):
        model.refresh_record(model.record_at(row).path)
    # Rows not loaded still count as read for Select all (not fingerprinted).
    assert not actions.inventory_selection_fingerprinted()
    assert len(actions._select_all_not_ready) == 20


# --- T-04 and T-16: the table's reads on a worker; how many rows are listed ---------------------


@pytest.fixture
def background_model(tmp_path: Path) -> Iterator[InventoryTableModel]:
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 50)
    model = InventoryTableModel(factory, page_size=10)
    model.set_background_reads(lambda: True)
    yield model
    model.deleteLater()


def test_a_reload_runs_on_a_worker_and_drops_superseded_results(
    qtbot: object, background_model: InventoryTableModel
) -> None:
    model = background_model
    resets: list[tuple[int, str]] = []
    model.modelReset.connect(lambda: resets.append((model.total_rows, model.record_at(0).filename)))
    steps: list[int] = []

    model.set_filter(InventoryFilter(text="track-00001"))  # 10 rows: track-000010 .. 000019
    model.when_reloaded(lambda: steps.append(model.total_rows))
    # The rows on screen stay until the newest request's rows arrive.
    assert model.rowCount() == 10 and model.total_rows == 50
    model.set_filter(InventoryFilter(text="track-00002"))
    model.when_reloaded(lambda: steps.append(model.total_rows))

    qtbot.waitUntil(lambda: not model.reloading, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert resets == [(10, "track-000020.mp3")]
    assert steps == [10, 10]


def test_a_further_page_is_read_on_a_worker(
    qtbot: object, background_model: InventoryTableModel
) -> None:
    model = background_model
    started = time.perf_counter()
    model.fetchMore()
    model.fetchMore()  # asked again while it is read: not read twice
    assert time.perf_counter() - started < 0.5
    assert model.rowCount() == 10 and model.fetching
    qtbot.waitUntil(lambda: not model.fetching, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert model.rowCount() == 20
    assert model.record_at(19).filename == "track-000020.mp3"


def test_the_desktop_reads_library_off_the_gui_thread_and_says_how_many_are_listed(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 1_200)
    reads: list[str] = []
    count_and_page = InventoryRepository.count_and_page

    def recorded(repository: InventoryRepository, **kwargs: object) -> object:
        import threading

        reads.append(threading.current_thread().name)
        return count_and_page(repository, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(InventoryRepository, "count_and_page", recorded)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    model = window.inventory_model

    # The start-up's first page arrives from a worker.
    qtbot.waitUntil(lambda: model.rowCount() == 500, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert reads and all(name != "MainThread" for name in reads)
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.library_page.inventory_filter_count.text() == "1,200 tracks",
        timeout=_WAIT_MS,
    )
    assert (
        window.library_workspace.inventory_paging_hint.text()
        == "The first 500 listed · scroll down for more"
    )

    # Typing reads once the typing pauses, on a worker.
    reads.clear()
    box = window.library_page.inventory_search_box
    for text_now in ("t", "tr", "tra", "track-00011"):
        box.setText(text_now)
    assert model.total_rows == 1_200  # nothing read yet
    qtbot.waitUntil(lambda: model.total_rows == 10, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert len(reads) == 1 and reads[0] != "MainThread"
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.library_page.inventory_filter_count.text() == "10 of 1,200 tracks",
        timeout=_WAIT_MS,
    )
    assert not window.library_workspace.inventory_paging_hint.text()
    # 0.8.36: the track selected before is not among the matches, so no
    # track is selected (the first match was selected before).
    assert window.library_actions_controller.inventory_selection_count() == 0
