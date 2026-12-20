"""Layout saves and restarts on temporary desktop data."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import ListLayoutState
from beatneat.ui import list_layout_store, table_widgets
from beatneat.ui.list_layout_store import LocalLayoutStore

COLUMNS = ("title", "artist")
FIRST = ListLayoutState(COLUMNS, {"title": 240}, "title", True, 25)
SECOND = ListLayoutState(COLUMNS, {}, None, False, 50)


def _factory(folder: Path) -> Any:
    return create_session_factory(create_database(folder / "inventory.sqlite3"))


def _drain() -> None:
    table_widgets._layout_saver().submit(lambda: None).result(timeout=10)


# -- The per-user file: a save that fails ---------------------------------------------------------


def test_a_save_that_failed_once_is_written_by_the_next_save_that_succeeds(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A transient replacement failure is retried together with the next choice."""

    factory = _factory(tmp_path)
    monkeypatch.setattr(table_widgets, "gui_tracked", lambda: True)  # as in the desktop app
    store = list_layout_store.layout_store(factory)
    assert store.list_layout(factory, "probe-first", COLUMNS) is None
    write = list_layout_store._write_layouts
    refusals = [PermissionError(13, "The file is in use by another program")]

    def write_once_refused(path: Path, records: dict[str, object]) -> None:
        if refusals:
            raise refusals.pop()
        write(path, records)

    monkeypatch.setattr(list_layout_store, "_write_layouts", write_once_refused)
    table_widgets.save_list_preferences(factory, "probe-first", FIRST)
    _drain()
    table_widgets.save_list_preferences(factory, "probe-second", SECOND)
    _drain()

    restarted = LocalLayoutStore(tmp_path / "list-layouts.json")
    assert restarted.list_layout(factory, "probe-second", COLUMNS) == SECOND
    assert restarted.list_layout(factory, "probe-first", COLUMNS) == FIRST


def test_a_damaged_file_met_during_a_save_does_not_cost_the_other_lists(tmp_path: Path) -> None:
    """A bad disk snapshot preserves a running window's other lists."""

    path = tmp_path / "list-layouts.json"
    path.write_text('{"schema":1,"layouts":{}}', "utf-8")
    store = LocalLayoutStore(path)
    store.save_list(None, "probe-first", FIRST)  # type: ignore[arg-type]
    store.save_list(None, "probe-second", SECOND)  # type: ignore[arg-type]
    path.write_text('{"schema":1,"layouts":{"probe-first":', "utf-8")  # cut short from outside

    store.save_list(None, "probe-third", SECOND)  # type: ignore[arg-type]

    assert store.list_layout(None, "probe-first", COLUMNS) == FIRST  # type: ignore[arg-type]
    restarted = LocalLayoutStore(path)
    assert restarted.list_layout(None, "probe-first", COLUMNS) == FIRST  # type: ignore[arg-type]


def test_opening_another_list_does_not_wait_for_a_save_that_is_stuck(tmp_path: Path) -> None:
    """Binding reads memory while another process holds the file lock."""

    path = tmp_path / "list-layouts.json"
    path.write_text('{"schema":1,"layouts":{}}', "utf-8")
    store = LocalLayoutStore(path)
    store.save_list(None, "probe-first", FIRST)  # type: ignore[arg-type]
    held = list_layout_store._layout_lock(path)  # another process is writing, slowly
    held.acquire()
    outcome: list[str] = []

    def save() -> None:
        try:
            store.save_list(None, "probe-second", SECOND)  # type: ignore[arg-type]
            outcome.append("saved")
        except OSError as error:
            outcome.append(type(error).__name__)

    saver = threading.Thread(target=save)
    saver.start()
    try:
        time.sleep(0.2)  # the save is now waiting for the file lock
        started = time.perf_counter()
        store.list_layout(None, "probe-first", COLUMNS)  # type: ignore[arg-type]
        waited = time.perf_counter() - started
    finally:
        saver.join()
        held.release()
    assert waited < 0.5, f"the read of another list waited {waited:.2f} s behind {outcome}"


# -- A read-only window: the Albums list's sort ---------------------------------------------------


def test_albums_list_sort_survives_a_session_that_could_not_write_the_database(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """The local sort survives a read-only session and takes precedence over the legacy sort."""

    from beatneat.ui import albums_controller
    from beatneat.ui.albums_view import SORT_COLUMNS
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.table_widgets import PersistentTableBehavior

    # What a read-only window does with this save: nothing, without a word.
    monkeypatch.setattr(albums_controller, "_save_albums_state", lambda _factory, _state: None)
    year = SORT_COLUMNS["year"]

    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    header = window.albums_view.table.horizontalHeader()
    header.setSortIndicator(year, Qt.SortOrder.DescendingOrder)  # as a click on Year does
    behavior = header.findChild(PersistentTableBehavior)
    assert behavior is not None
    behavior.flush()
    assert (tmp_path / "list-layouts.json").is_file()
    window.close()

    reopened = MainWindow(_factory(tmp_path))
    qtbot.addWidget(reopened)
    restored = reopened.albums_view.table.horizontalHeader()
    try:
        assert (restored.sortIndicatorSection(), restored.sortIndicatorOrder()) == (
            year,
            Qt.SortOrder.DescendingOrder,
        )
    finally:
        reopened.close()


@pytest.mark.parametrize("refusal", ["file_in_use", "lock_timeout", "read_only_folder"])
def test_a_save_failure_is_visible_once_and_close_retries_it(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refusal: str,
) -> None:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    factory = _factory(tmp_path)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.lazy_pages.ensure(Workspace.ACTIVITY)
    store = list_layout_store.layout_store(factory)
    store.flush(factory)
    monkeypatch.setattr(table_widgets, "gui_tracked", lambda: True)
    path = tmp_path / "list-layouts.json"

    write = list_layout_store._write_layouts
    lock = list_layout_store._layout_lock
    held = lock(path)
    refused = True

    def write_with_refusal(path: Path, records: dict[str, object]) -> None:
        if refused and refusal == "file_in_use":
            raise PermissionError("The layout file is open")
        if refused and refusal == "read_only_folder":
            raise PermissionError("The layout folder is read-only")
        write(path, records)

    monkeypatch.setattr(list_layout_store, "_write_layouts", write_with_refusal)
    monkeypatch.setattr(list_layout_store, "_LOCK_TIMEOUT_SECONDS", 0.05)
    if refusal == "lock_timeout":
        held.acquire()

    try:
        assert not window.isActiveWindow()
        with caplog.at_level(logging.WARNING, logger=list_layout_store.__name__):
            table_widgets.save_list_preferences(factory, "failed-first", FIRST)
            _drain()
            qtbot.waitUntil(lambda: "Could not save list layouts" in window.status_label.text())
            assert "Could not save list layouts" in window.activity_workspace.status_label.text()
            table_widgets.save_list_preferences(factory, "failed-second", SECOND)
            _drain()
        assert sum("Could not save" in message for message in caplog.messages) == 1
        assert store.list_layout(factory, "failed-first", COLUMNS) == FIRST
    finally:
        refused = False
        held.release()
        window.close()
        _drain()

    opened = LocalLayoutStore(path)
    assert opened.list_layout(factory, "failed-first", COLUMNS) == FIRST
    assert opened.list_layout(factory, "failed-second", COLUMNS) == SECOND


@pytest.mark.parametrize("when", ["startup", "save"])
@pytest.mark.parametrize(
    "raw",
    [b'{"schema":1,"layouts":', b'{"schema":2,"layouts":{}}', b" " * 1025],
    ids=["truncated", "newer_schema", "oversized"],
)
def test_bad_layout_file_is_kept_and_known_layouts_are_restored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    when: str,
    raw: bytes,
) -> None:
    from beatneat.db.ui_state_repository import ListLayoutRepository

    factory = _factory(tmp_path)
    path = tmp_path / "list-layouts.json"
    monkeypatch.setattr(list_layout_store, "_MAX_LAYOUT_BYTES", 1024)

    if when == "startup":
        with factory.begin() as session:
            ListLayoutRepository(session).save("known", FIRST)
        path.write_bytes(raw)
        store = LocalLayoutStore(path)
        assert store.list_layout(factory, "known", COLUMNS) == FIRST
        assert path.read_bytes() == raw
        store.flush(factory)
    else:
        store = LocalLayoutStore(path)
        store.save_list(factory, "known", FIRST)
        path.write_bytes(raw)
        store.save_list(factory, "new", SECOND)

    backups = list(tmp_path.glob("list-layouts.json.damaged-*"))
    assert len(backups) == 1 and backups[0].read_bytes() == raw
    assert any(backups[0].name in message for message in caplog.messages)
    assert LocalLayoutStore(path).list_layout(factory, "known", COLUMNS) == FIRST


def test_loading_a_missing_layout_never_tries_to_create_its_lock_on_the_ui_thread(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _factory(tmp_path)
    monkeypatch.setattr(
        list_layout_store,
        "_layout_lock",
        lambda _path: pytest.fail("A table binding tried to lock the filesystem"),
    )
    store = LocalLayoutStore(tmp_path / "list-layouts.json")
    assert store.list_layout(factory, "known", COLUMNS) is None


def test_real_lists_restore_preferences_with_a_new_window_and_factory(
    qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QComboBox, QTableView

    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.tag_editor_dialog import TagEditorDialog
    from beatneat.ui.tool_catalog import ArtistNamesTool
    from beatneat.ui.tool_run import AuditOutcome, ToolRow, ToolRunPage

    def open_views() -> tuple[MainWindow, TagEditorDialog, ToolRunPage, tuple[QTableView, ...]]:
        factory = _factory(tmp_path)
        window = MainWindow(factory)
        qtbot.addWidget(window)
        window.lazy_pages.ensure(Workspace.ACTIVITY)
        window.lazy_pages.ensure(Workspace.DUPLICATES)
        window.look_alikes_controller._build_look_alikes(window.duplicates_workspace)

        tools = ToolRunPage(object, session_factory=factory)
        qtbot.addWidget(tools)
        tool = ArtistNamesTool()
        tools.open_tool(tool, last_audit=None)
        row = ToolRow("row", tuple("Example" for _ in tool.columns), "Synthetic row")
        tools._on_done("audit", AuditOutcome((row,), "Audit complete", "One synthetic row", 1))

        path = tmp_path / "Track.flac"
        editor = TagEditorDialog(((1, path),), lambda: None, session_factory=factory)
        qtbot.addWidget(editor)
        editor._batch = {
            "items": [
                {
                    "path": str(path),
                    "changes": [{"field": "title", "before": ["Old"], "after": ["New"]}],
                }
            ]
        }
        editor._load_page(0)
        return (
            window,
            editor,
            tools,
            (
                tools.table,
                window.review_page.reviewer_decisions_view.table,
                window.albums_view.table,
                window.look_alikes_controller.duplicate_groups_table,
                editor.page_table,
            ),
        )

    def close_views(window: MainWindow, editor: TagEditorDialog, tools: ToolRunPage) -> None:
        editor.close()
        tools.close()
        window.close()
        _drain()

    first, first_editor, first_tools, tables = open_views()
    widths = (401, 402, 403, 404, 405)
    try:
        for table, width in zip(tables, widths, strict=True):
            table.setColumnWidth(1, width)
            binding = table.horizontalHeader().findChild(table_widgets.PersistentTableBehavior)
            assert binding is not None, table.objectName()
            binding.flush()
        first.activity_workspace.pager.page_size_changed.emit(25)
    finally:
        close_views(first, first_editor, first_tools)

    second, second_editor, second_tools, tables = open_views()
    try:
        assert tuple(table.columnWidth(1) for table in tables) == widths
        picker = second.activity_workspace.pager.findChild(QComboBox, "pageControlsRowsPerPage")
        assert picker is not None and picker.currentData() == 25
    finally:
        close_views(second, second_editor, second_tools)


def test_album_sort_is_imported_once_and_choices_write_only_the_layout(
    qtbot: Any, tmp_path: Path
) -> None:
    from beatneat.db.ui_state_repository import AlbumsViewState, AlbumsViewStateRepository
    from beatneat.ui.main_window import MainWindow

    first_factory = _factory(tmp_path)
    with first_factory.begin() as session:
        AlbumsViewStateRepository(session).save(AlbumsViewState(sort="genre", descending=True))
    first = MainWindow(first_factory)
    qtbot.addWidget(first)
    try:
        assert first.albums_controller.state.sort == "genre"
        assert first.albums_controller.state.descending
        combo = first.albums_view.sort_combo
        combo.setCurrentIndex(combo.findData("year"))
        first.albums_view.direction_button.setChecked(False)
        first.albums_controller.set_layout("list")
    finally:
        first.close()
        _drain()

    with first_factory() as session:
        legacy = AlbumsViewStateRepository(session).load()
        assert (legacy.sort, legacy.descending) == ("genre", True)
        assert legacy.layout == "list"

    second = MainWindow(_factory(tmp_path))
    qtbot.addWidget(second)
    try:
        assert second.albums_controller.state.sort == "year"
        assert not second.albums_controller.state.descending
        assert second.albums_view.sort_combo.currentData() == "year"
    finally:
        second.close()
        _drain()


def test_a_read_error_keeps_the_existing_layouts_until_the_file_can_be_read(
    tmp_path, monkeypatch
) -> None:
    from beatneat.ui import list_layout_store as storage

    factory = _factory(tmp_path)
    path = tmp_path / "list-layouts.json"
    original = LocalLayoutStore(path)
    original.save_list(factory, "original", FIRST)
    before = path.read_bytes()
    real_read = storage._read_layouts
    disk_available = False

    def read(path):
        if not disk_available:
            raise PermissionError("Synthetic read failure")
        return real_read(path)

    def no_legacy_import(_factory):
        raise AssertionError("Unreadable layouts must not import old database preferences")

    monkeypatch.setattr(storage, "_read_layouts", read)
    monkeypatch.setattr(storage, "_legacy_layouts", no_legacy_import)
    reopened = LocalLayoutStore(path)
    reopened.load(factory)
    assert reopened.read_failed
    reopened.stage_list("new", SECOND)
    reopened.flush(factory)
    assert path.read_bytes() == before
    assert reopened.read_failed

    disk_available = True
    reopened.flush(factory)
    assert not reopened.read_failed
    assert reopened.list_layout(factory, "original", COLUMNS) == FIRST
    assert reopened.list_layout(factory, "new", COLUMNS) == SECOND
