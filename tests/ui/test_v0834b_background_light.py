"""0.8.34 (part SB): background work leaves the interpreter lock to a busy GUI thread, and the
fixes of the UI sweep's Tools and Albums findings.

* ``gui_yield.pause_for_gui`` sleeps while the GUI thread is busy (``track_gui_activity``: the
  event loop's ``awake`` until ``aboutToBlock``), at most a bounded time, never on the GUI thread
  and never outside the desktop application; the Review index and the queue read ask it between
  rows.
* T-14: Albums' list draws a selected row's cover without QPainter warnings.
* T-15: while one tool runs or stops, opening another says it opens when the first ends, and it
  then opens; the artist-name audit stops between its reads.

Synthetic data only; the tools here are fakes, so nothing touches a file.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QAbstractEventDispatcher, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QColor, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QTableView

from beatneat.application import gui_yield
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.domain.identification import ReviewQueueItem
from beatneat.ui import tools_workspace as tools_module
from beatneat.ui.albums_view import CoverCellDelegate
from beatneat.ui.gui_thread_priority import track_gui_activity
from beatneat.ui.review_queue_index import build_review_queue_index
from beatneat.ui.tool_run import AuditOutcome, ToolRow
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


@pytest.fixture(autouse=True)
def _untracked() -> Iterator[None]:
    gui_yield.stop_tracking()
    yield
    gui_yield.stop_tracking()


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


# --- pause_for_gui ------------------------------------------------------------------------------


def test_a_worker_pauses_while_the_gui_thread_is_busy_and_never_for_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0.0
    phase = "untracked"
    waits: list[tuple[str, bool, float]] = []

    def wait(timeout: float) -> bool:
        waits.append((phase, gui_yield._IDLE.is_set(), timeout))
        return False

    monkeypatch.setattr(gui_yield, "time", SimpleNamespace(perf_counter=lambda: now))
    monkeypatch.setattr(gui_yield, "_SLICE", threading.local())
    monkeypatch.setattr(gui_yield._IDLE, "wait", wait)
    work_slice = gui_yield.WORK_SLICE_SECONDS

    def worker() -> None:
        nonlocal now, phase
        gui_yield.set_gui_busy(True)
        gui_yield.pause_for_gui()
        now = work_slice * 2
        gui_yield.pause_for_gui()

        phase = "idle"
        gui_yield.track(gui_thread)
        gui_yield.pause_for_gui()
        now = work_slice * 4
        gui_yield.pause_for_gui()

        phase = "short slice"
        gui_yield.set_gui_busy(True)
        now = work_slice * 4.5
        gui_yield.pause_for_gui()

        phase = "busy"
        now = work_slice * 6
        gui_yield.pause_for_gui()

        phase = "idle again"
        gui_yield.set_gui_busy(False)
        now = work_slice * 8
        gui_yield.pause_for_gui()

    gui_thread = threading.get_ident()
    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert waits == [("busy", False, gui_yield.MAX_PAUSE_SECONDS)]
    assert gui_yield._IDLE.is_set()

    phase = "GUI thread"
    gui_yield.set_gui_busy(True)
    gui_yield.pause_for_gui()
    now += work_slice * 2
    gui_yield.pause_for_gui()
    assert waits == [("busy", False, gui_yield.MAX_PAUSE_SECONDS)]


def test_the_gui_thread_is_busy_while_its_event_loop_works_and_idle_while_it_waits(
    qtbot: Any,
) -> None:
    app = QApplication.instance()
    assert app is not None
    dispatcher = QAbstractEventDispatcher.instance(app.thread())
    assert dispatcher is not None
    stop = track_gui_activity(app)
    idle: list[bool] = []
    busy: list[bool] = []

    def record_idle() -> None:
        idle.append(gui_yield.gui_busy())

    def record_busy() -> None:
        if idle:
            busy.append(gui_yield.gui_busy())

    dispatcher.aboutToBlock.connect(record_idle)
    dispatcher.awake.connect(record_busy)
    try:
        assert gui_yield.tracking()
        qtbot.waitUntil(lambda: bool(busy), timeout=5_000)
        assert idle and not any(idle)
        assert busy and all(busy)
    finally:
        dispatcher.aboutToBlock.disconnect(record_idle)
        dispatcher.awake.disconnect(record_busy)
        stop()
    assert not gui_yield.tracking()


def test_desktop_maintenance_defers_to_activity_and_waits_afterwards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(gui_yield, "_LAST_DESKTOP_ACTIVITY", float("-inf"), raising=False)
    monkeypatch.setattr(gui_yield, "monotonic", lambda: now, raising=False)
    assert gui_yield.desktop_quiet_for(1.0)

    gui_yield.note_desktop_activity()
    assert not gui_yield.desktop_quiet_for(1.0)
    now += 1.0
    assert gui_yield.desktop_quiet_for(1.0)

    with gui_yield.desktop_task():
        now += 3.0
        assert not gui_yield.desktop_quiet_for(1.0)
    assert not gui_yield.desktop_quiet_for(1.0)
    now += 1.0
    assert gui_yield.desktop_quiet_for(1.0)

    with gui_yield.foreground_read():
        assert not gui_yield.desktop_quiet_for(1.0)
    assert not gui_yield.desktop_quiet_for(1.0)


def _item(folder: Path, index: int) -> ReviewQueueItem:
    return ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(folder / f"Artist {index % 7}" / f"track-{index:05d}.mp3"),
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"Title {index % 13}",
        proposed_artist=f"Artist {index % 7}",
        proposed_album="Album",
        confidence_score=(index % 10) / 10,
        candidate_count=1,
        review_state="required" if index % 3 else "approved",
        provider="Synthetic",
        reason="Synthetic evidence",
        candidate_status="proposed" if index % 3 else "selected",
    )


def test_the_review_index_asks_to_pause_between_every_two_rows(tmp_path: Path) -> None:
    items = [_item(tmp_path / "lib", index) for index in range(150)]
    asked: list[int] = []
    settings = UserSettings()
    index = build_review_queue_index(
        items, settings=settings, roots=(tmp_path / "lib",), yield_gil=lambda: asked.append(1)
    )
    assert len(asked) == len(items)
    plain = build_review_queue_index(items, settings=settings, roots=(tmp_path / "lib",))
    assert index.cells == plain.cells and index.counts == plain.counts
    # A rebuild that reuses rows asks as often, and once more per row while it matches the rows
    # it keeps (0.8.36, part RA: that pass ran without a pause; at 300,000 rows it was a stall).
    asked.clear()
    changed = list(items)
    changed[3] = replace(items[3], proposed_title="Another")
    build_review_queue_index(
        changed,
        settings=settings,
        roots=(tmp_path / "lib",),
        reuse=index,
        yield_gil=lambda: asked.append(1),
    )
    assert len(asked) == 2 * len(items)


# --- T-14: Albums' list cover cell --------------------------------------------------------------


def test_a_selected_album_row_draws_its_cover_without_qpainter_warnings(qtbot: Any) -> None:
    messages: list[str] = []

    def handler(kind: QtMsgType, _context: object, text: str) -> None:
        messages.append(text)

    previous = qInstallMessageHandler(handler)
    try:
        model = QStandardItemModel(3, 2)
        cover = QPixmap(32, 32)
        cover.fill(QColor("red"))
        for row in range(3):
            item = QStandardItem("")
            item.setData(cover if row != 1 else QPixmap(), 1)  # DecorationRole
            model.setItem(row, 0, item)
            model.setItem(row, 1, QStandardItem(f"Album {row}"))
        view = QTableView()
        qtbot.addWidget(view)
        view.setModel(model)
        view.setItemDelegateForColumn(0, CoverCellDelegate(view))
        view.resize(400, 200)
        view.show()
        for row in range(3):
            view.selectRow(row)
            view.grab()
    finally:
        qInstallMessageHandler(previous)
    assert [text for text in messages if "QPainter" in text] == []


# --- T-15: one tool at a time -------------------------------------------------------------------


class _SlowTool:
    """A tool whose audit runs until released (or stopped); nothing is written."""

    help_topic = "tools"
    columns = ("Use this", "Other", "Files")
    why_column = "Why"
    noun = "artist"
    cancellable = True

    def __init__(self, key: str, name: str) -> None:
        self.key = key
        self.name = name
        self.description = f"{name}, a test tool."
        self.started = threading.Event()
        self.release = threading.Event()

    def audit(
        self, service: Any, progress: Callable[[int, int, str], None], is_cancelled: Any
    ) -> AuditOutcome:
        self.started.set()
        deadline = time.monotonic() + 10
        while not self.release.is_set() and time.monotonic() < deadline:
            if is_cancelled():
                raise RuntimeError("stopped")
            time.sleep(0.01)
        return AuditOutcome(
            rows=(ToolRow("a", ("A", "a", "1"), "why"),),
            headline="1 found",
            read_note="1 file",
            found=1,
        )


def _tools(qtbot: Any, session_factory: SessionFactory) -> ToolsWorkspace:
    workspace = ToolsWorkspace(
        session_factory,
        lambda: object(),
        ToolsCallbacks(
            open_dialog=lambda _key: None,
            show_help=lambda _key: None,
            open_plex_setup=lambda: None,
            wrote=lambda _key: None,
        ),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
    )
    qtbot.addWidget(workspace)
    return workspace


def test_another_tool_opens_when_the_running_one_has_stopped_and_says_so_meanwhile(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _SlowTool("slow_first", "First tool")
    second = _SlowTool("slow_second", "Second tool")
    monkeypatch.setitem(tools_module.ADAPTERS, first.key, first)
    monkeypatch.setitem(tools_module.ADAPTERS, second.key, second)
    tools = _tools(qtbot, session_factory)
    try:
        tools.open_tool(first.key)
        page = tools.run_page
        page.audit()
        assert first.started.wait(5)
        assert page.busy
        # Back to the list, then Open on another tool while the first audits.
        tools.show_list()
        tools.open_tool(second.key)
        assert tools.pages.currentWidget() is page
        assert page.adapter is first
        assert tools.pending_tool == second.key
        assert page.waiting
        text = page.waiting_label.text()
        assert "Second tool opens here when First tool is done" in text
        assert "still auditing" in text
        # Cancel (0.8.61: it asks first; answered yes here): the line says the first tool is
        # ending its audit; once it has, the second opens.
        monkeypatch.setattr("beatneat.ui.tool_run.ask_cancel", lambda *_a, **_k: True)
        page.cancel()
        assert "still ending its audit" in page.waiting_label.text()
        qtbot.waitUntil(lambda: page.adapter is second, timeout=10_000)
        assert not page.waiting
        assert tools.pending_tool is None
        assert page.title_label.text() == "Second tool"
        assert page.audit_button.isEnabled()
    finally:
        first.release.set()
        second.release.set()
        tools.shutdown()


def test_going_back_to_the_list_forgets_the_tool_that_was_waiting(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _SlowTool("slow_first", "First tool")
    second = _SlowTool("slow_second", "Second tool")
    monkeypatch.setitem(tools_module.ADAPTERS, first.key, first)
    monkeypatch.setitem(tools_module.ADAPTERS, second.key, second)
    tools = _tools(qtbot, session_factory)
    try:
        tools.open_tool(first.key)
        tools.run_page.audit()
        assert first.started.wait(5)
        tools.open_tool(second.key)
        assert tools.pending_tool == second.key
        tools.show_list()
        assert tools.pending_tool is None and not tools.run_page.waiting
        first.release.set()
        qtbot.waitUntil(lambda: not tools.run_page.busy, timeout=10_000)
        QApplication.processEvents()
        assert tools.run_page.adapter is first
        assert tools.pages.currentIndex() == 0
    finally:
        first.release.set()
        second.release.set()
        tools.shutdown()


def test_a_stopped_artist_name_audit_ends_after_the_read_it_is_in(tmp_path: Path) -> None:
    from beatneat.automation.artist_name_operations import (
        ArtistNameAuditStopped,
        invalidate_artist_name_model_cache,
    )
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    invalidate_artist_name_model_cache()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        with pytest.raises(ArtistNameAuditStopped):
            service.audit_artist_names(refresh=True, is_cancelled=lambda: True)
        # Not stopped: the audit answers as before.
        result = service.audit_artist_names(refresh=True, is_cancelled=lambda: False)
        assert result["read_only"] is True
    finally:
        close = getattr(service, "close", None)
        if callable(close):
            close()
        invalidate_artist_name_model_cache()


# --- T-07: one recovery walk, never restarted by a visit ----------------------------------------


def _backup_folder(tmp_path: Path) -> Path:
    root = tmp_path / "backups"
    (root / ("a" * 32)).mkdir(parents=True)
    (root / ("a" * 32) / "one.mp3").write_bytes(b"1234")
    (root / ("a" * 32) / "two.mp3").write_bytes(b"56")
    return root


def test_a_settings_visit_keeps_recent_figures_and_a_warm_up_joins_the_measurement(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.recovery_capacity import clear_recovery_usage_cache
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui import backup_controls
    from beatneat.ui.main_window import MainWindow

    clear_recovery_usage_cache()
    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", lambda *_a, **_k: [])
    root = _backup_folder(tmp_path)
    walks: list[Path] = []
    hold = threading.Event()
    hold.set()
    real_measure = backup_controls.measure_recovery_usage

    def measure(path: Path, **options: Any) -> Any:
        walks.append(path)
        hold.wait(10)
        return real_measure(path, **options)

    monkeypatch.setattr(backup_controls, "measure_recovery_usage", measure)
    warm_threads: list[str] = []
    monkeypatch.setattr(
        backup_controls,
        "warm_recovery_usage",
        lambda path, **_options: warm_threads.append(str(path)) or {"status": "started"},
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(backup_directory=str(root), recovery_usage_refresh_minutes=15),
        defer_startup_work=False,
    )
    qtbot.addWidget(window)
    controls = window.backup_controls
    status = window.settings_controls.backup_usage_status
    try:
        qtbot.waitUntil(lambda: status.text().startswith("2 files ·"), timeout=20_000)
        walked = len(walks)
        measurement = controls._backup_usage_measurement
        assert measurement is not None
        # Twelve minutes after its walk began (past the ten minutes a measurement is current
        # for) and one minute after it ended, with no write since: a visit keeps it.
        now = time.monotonic()
        controls._backup_usage_measurement = replace(
            measurement, started_monotonic=now - 720, finished_monotonic=now - 60
        )
        assert not controls._backup_usage_is_current(controls._backup_usage_measurement)
        controls.refresh_backup_usage()
        assert len(walks) == walked and not controls._backup_usage_runner.busy
        # Past the refresh period after its walk ended: walked again.
        controls._backup_usage_measurement = replace(
            measurement, started_monotonic=now - 2_000, finished_monotonic=now - 16 * 60
        )
        hold.clear()
        controls.refresh_backup_usage()
        qtbot.waitUntil(lambda: len(walks) == walked + 1, timeout=10_000)
        assert controls._backup_usage_runner.busy
        # A Review visit's warm-up while that walk runs starts no second walk.
        controls.warm_recovery_figures()
        assert warm_threads == [] and len(walks) == walked + 1
        hold.set()
        qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=10_000)
        # With fresh figures the warm-up does nothing either; with stale ones (the folder
        # Settings shows) it is the measurement that walks.
        controls.warm_recovery_figures()
        assert warm_threads == [] and len(walks) == walked + 1
        clear_recovery_usage_cache()
        controls.warm_recovery_figures()
        qtbot.waitUntil(lambda: len(walks) == walked + 2, timeout=10_000)
        assert warm_threads == []
        qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=10_000)
    finally:
        hold.set()
        window.close()


# --- T-11: Activity's long lists ----------------------------------------------------------------


def test_adding_a_row_to_a_long_activity_list_does_not_measure_every_row_again(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from PySide6.QtWidgets import QLabel

    from beatneat.application.activity_feed import ActivityEntry, ActivityTrack
    from beatneat.ui import activity_workspace

    asked: list[int] = []

    class CountingLabel(QLabel):
        def heightForWidth(self, width: int) -> int:
            asked.append(width)
            return super().heightForWidth(width)

    monkeypatch.setattr(activity_workspace, "QLabel", CountingLabel)
    callbacks = activity_workspace.ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    workspace = activity_workspace.ActivityWorkspace(QLabel("journal"), callbacks)
    qtbot.addWidget(workspace)
    workspace.resize(1200, 800)
    workspace.show()
    now = datetime.now(UTC)

    def entry(index: int) -> ActivityEntry:
        return ActivityEntry(
            key=f"row:{index}",
            kind="write",
            filters=("file_changes",),
            title=f"Wrote {index % 9 + 1} tracks of Album {index} by an artist with a long name",
            detail="From Review · 3 files tagged, 3 moved to album folders · backups verified",
            at=now - timedelta(minutes=index * 7),
            first_at=now - timedelta(minutes=index * 7),
            writes_files=True,
            tracks=(ActivityTrack("Track", "tagged", f"C:/Music/Album {index}/track.mp3"),)
            if index == 3
            else (),
        )

    workspace.set_feed([entry(index) for index in range(150)], now)
    qtbot.wait(300)  # the rows are shown, fitted and laid out
    assert len(workspace.rows()) == 150
    # Rows sit in blocks; each row's height is fitted to its width.
    assert workspace.list_layout.count() < 20
    row = workspace.row("row:3")
    assert row is not None and not row.hasHeightForWidth()
    layout = row.layout()
    assert layout is not None
    assert row.height() == layout.totalHeightForWidth(row.width())
    # One more row: the rows already shown are not asked for their height again.
    asked.clear()
    workspace._plan.append(("entry", entry(150)))
    workspace.finish_render()
    qtbot.wait(300)
    assert len(asked) < 40, len(asked)
    # Expanding a row grows it to its contents; folding it shrinks it back.
    folded = row.height()
    row.set_expanded(True)
    qtbot.waitUntil(lambda: row.height() > folded, timeout=5_000)
    assert row.height() == layout.totalHeightForWidth(row.width())
    row.set_expanded(False)
    qtbot.waitUntil(lambda: row.height() == folded, timeout=5_000)


# --- T-10: Tools builds its groups one per turn -------------------------------------------------


def test_tools_opens_with_its_notes_and_builds_its_groups_and_steps_later(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    from PySide6.QtWidgets import QLabel, QToolButton

    from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY

    tools = _tools(qtbot, session_factory)
    built: list[object] = []
    tools.widgets_built.connect(built.append)
    try:
        # Nothing but the page's frame at first: no group, no five-step page. The Plex setup
        # note sits above the folded catalog, so it shows while the catalog is closed.
        assert tools._groups_to_build and not tools.run_page_built
        assert tools.plex_note.isVisibleTo(tools)
        assert not tools.list_widget.isVisibleTo(tools)
        tools.show()
        QApplication.processEvents()
        assert not built
        # The notes get their text after the first frame; the groups wait for the catalog.
        qtbot.waitUntil(
            lambda: any(
                "once Plex is set up" in label.text()
                for label in tools.plex_note.findChildren(QLabel)
            ),
            timeout=5_000,
        )
        QApplication.processEvents()
        assert not built and len(tools._groups_to_build) == len(TOOL_GROUPS)
        catalog = tools.findChild(QToolButton, "toolsCatalogToggle")
        assert catalog is not None
        catalog.click()
        qtbot.waitUntil(lambda: not tools._groups_to_build, timeout=5_000)
        assert len(built) == len(TOOL_GROUPS)
        assert set(tools.rows) == set(TOOLS_BY_KEY)
        assert tools.groups["plex"].isVisibleTo(tools)
        assert tools.rows["plex_sidecars"].isVisibleTo(tools)
        assert all(
            not row.isVisibleTo(tools) for row in tools.rows.values() if row.entry.requires_plex
        )
        order = [
            tools.list_widget.layout().itemAt(index).widget()
            for index in range(tools.list_widget.layout().count())
        ]
        assert tools.plex_note not in order and tools.duplicates_note not in order
        assert [frame for frame in order if frame in tools.groups.values()] == [
            tools.groups[group.key] for group in TOOL_GROUPS
        ]
        # The check-up leads; the Duplicates link and the Plex setup note follow, then the
        # catalog's toggle and its list.
        hub_layout = tools.list_widget.parentWidget().layout()
        positions = [
            hub_layout.indexOf(widget)
            for widget in (
                tools._checkup,
                tools.duplicates_note,
                tools.plex_note,
                catalog,
                tools.list_widget,
            )
        ]
        assert -1 not in positions and positions == sorted(positions), positions
        # The five-step page is built when asked for, and handed to the window.
        page = tools.run_page
        assert tools.run_page_built and built[-1] is page
    finally:
        tools.shutdown()


def test_asking_for_the_rows_builds_every_group_at_once(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    tools = _tools(qtbot, session_factory)
    try:
        assert set(tools.rows) == set(TOOLS_BY_KEY)
        assert not tools._groups_to_build
        assert tools.rows["artist_names"].open_button.objectName() == "toolOpen_artist_names"
    finally:
        tools.shutdown()


def test_finder_can_reach_any_tool_before_the_catalog_loads(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    tools = _tools(qtbot, session_factory)
    tools.show()
    try:
        assert tools._groups_to_build
        tools._finder.setText("Loudness tags")
        assert not tools._groups_to_build
        assert tools.rows["audio_leveling"].isVisibleTo(tools)
        assert not tools.rows["release_ids"].isVisibleTo(tools)
    finally:
        tools.shutdown()


# --- the early import of the automation service -------------------------------------------------


def test_a_background_import_pauses_before_each_module_while_the_gui_thread_is_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    package = tmp_path / "sb34_probe_package"
    package.mkdir()
    (package / "__init__.py").write_text("from . import one, two\n", encoding="utf-8")
    (package / "one.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "two.py").write_text("VALUE = 2\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    asked: list[int] = []
    monkeypatch.setattr(gui_yield, "pause_for_gui", lambda: asked.append(threading.get_ident()))
    before = list(sys.meta_path)
    try:
        with gui_yield.imports_pause_for_gui():
            import sb34_probe_package  # noqa: F401

        assert len(asked) >= 3 and set(asked) == {threading.get_ident()}
        # Another thread's imports never pause, and the finder goes with the block.
        assert sys.meta_path == before
    finally:
        for name in [name for name in sys.modules if name.startswith("sb34_probe_package")]:
            del sys.modules[name]
