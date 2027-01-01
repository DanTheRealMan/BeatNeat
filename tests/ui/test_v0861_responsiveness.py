"""0.8.61: the responsiveness regressions a quiet 300k timing gate found in 0.8.60.

Each fix is held by a count that does not depend on the machine's speed:

* Home draws the Configuration and health card again only when its facts (or their ages)
  change; the shell's poll hands the same rows over every 0.75-5 s;
* Recent activity builds each row once (a row measured that did not fit is kept for the next
  fit) and a fit asked again with the same rows and room draws nothing;
* rows shown together lay the page out once, not once per row, and Home's sections that stay
  shown when the columns change are not hidden and shown again;
* the next step that did not change draws nothing in Running and next;
* Settings settles only the shown group's own layout requests after a resize;
* the recovery folder's journal mark is read off the GUI thread.

Synthetic data only.
"""

from __future__ import annotations

import threading
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application.activity_feed import ActivityEntry
from beatneat.application.home_overview import HomeOverview
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui.deferred_layout import settle_layout_requests, showing_together
from beatneat.ui.home_configuration_panel import ConfigurationPanel
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.home_running import RunningPanel
from beatneat.ui.home_workspace import HomeWorkspace, NextStep
from beatneat.ui.navigation_map import Workspace

# The rows and Home share a clock, however long collection took.
NOW = local_moment(2026, 11, 25).astimezone(UTC)


def _flush(turns: int = 6) -> None:
    for _ in range(turns):
        QApplication.processEvents()


class _CountingLayout(QVBoxLayout):
    """A top-level layout that counts how often it is laid out (each activation sets it)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.laid_out = 0

    def setGeometry(self, rect: Any) -> None:
        self.laid_out += 1
        super().setGeometry(rect)


class _Requests(QObject):
    """Counts the layout requests delivered to each watched widget."""

    def __init__(self) -> None:
        super().__init__()
        self.counts: dict[int, int] = {}

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self.counts[id(watched)] = self.counts.get(id(watched), 0) + 1
        return False


# -- Configuration and health ----------------------------------------------------------------


def _status_rows(minutes: int = 2) -> tuple[StatusRow, ...]:
    checked = NOW - timedelta(minutes=minutes)
    return (
        StatusRow(
            "Database", "12.3 GB", "OK", "ok", checked, "database", group="", icon="database"
        ),
        StatusRow("Writing", "This window writes", "OK", "ok", checked, "writer", icon="pencil"),
        StatusRow(
            "Database backup",
            "9 days old",
            "Needs you",
            "attention",
            checked,
            "backup",
            need="Database backup is overdue",
            why="A backup puts the database back as it was.",
            due="9 days old",
            due_at=NOW - timedelta(days=2),
            action="Create backup…",
            icon="database",
        ),
    )


def test_the_same_status_rows_draw_the_configuration_card_once(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze_home_clock(monkeypatch, NOW)
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    panel = ConfigurationPanel()
    layout.addWidget(panel)
    host.resize(760, 900)
    host.show()
    qtbot.waitExposed(panel)
    rows = _status_rows()

    assert panel.set_rows(rows)
    drawn = panel.renders
    age = panel.check_rows()[0].findChild(QLabel, "homeConfigurationAge")
    assert age is not None and age.text() == "checked 2 min ago"
    freeze_home_clock(monkeypatch, NOW + timedelta(seconds=59))
    for _ in range(5):
        assert not panel.set_rows(tuple(rows))  # Home's poll: equal facts, equal ages
    assert panel.renders == drawn

    # One second later the very same facts need a new age, drawn just once.
    freeze_home_clock(monkeypatch, NOW + timedelta(minutes=1))
    assert panel.set_rows(rows)
    assert age.text() == "checked 3 min ago"
    assert not panel.set_rows(rows)
    assert panel.renders == drawn + 1
    assert panel.set_rows(_status_rows(minutes=7))
    assert panel.renders == drawn + 2


def test_home_lays_nothing_out_for_status_rows_it_already_shows(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze_home_clock(monkeypatch, NOW)
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 900)
    home.show()
    qtbot.waitExposed(home)
    _flush()
    rows = _status_rows()
    home.set_status_rows(rows)
    _flush()
    renders = home._configuration.renders
    fits: list[int] = []
    original = home._render_changes

    def counted() -> None:
        fits.append(1)
        original()

    home._activity_fit.timeout.disconnect()
    home._activity_fit.timeout.connect(counted)
    for _ in range(4):
        home.set_status_rows(tuple(rows))
        _flush(2)
    assert home._configuration.renders == renders
    assert fits == []


# -- Recent activity ---------------------------------------------------------------------------


def _entry(index: int, *, title: str = "") -> ActivityEntry:
    at = NOW - timedelta(minutes=5 * index + 1)
    return ActivityEntry(
        key=f"workflow:{index:032d}",
        kind="plex",
        filters=("plex",),
        title=title or f"Plex synced {index}",
        detail=f"Album {index} and 2 more albums refreshed",
        at=at,
        first_at=at,
        journal="workflow",
        operation_ids=(f"{index:032d}",),
        source="plex_sync",
    )


def _overview(entries: tuple[ActivityEntry, ...]) -> HomeOverview:
    return HomeOverview(LibraryStatusCounts(500, 40, 20, NOW), (), NOW, 0, activity=entries)


def test_recent_activity_builds_each_row_once_and_a_repeated_fit_builds_nothing(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze_home_clock(monkeypatch, NOW)
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 700)
    home.show()
    qtbot.waitExposed(home)
    _flush()
    entries = tuple(_entry(index) for index in range(24))
    home.set_overview(_overview(entries))
    _flush()
    shown = len(home.change_rows())
    assert 0 < shown < len(entries)  # the card is shorter than all 24 rows
    built = home.rows_built
    assert built <= shown + 1  # at most the one measured that did not fit

    # The same read again, and fits asked again with the same room, build and place nothing.
    home.set_overview(_overview(entries))
    for _ in range(3):
        home._render_changes()
    _flush()
    assert home.rows_built == built
    assert len(home.change_rows()) == shown

    # Taller, shorter and taller again: each row is built at most once.
    for height in (1400, 700, 1400, 700):
        home.resize(1366, height)
        _flush()
    assert home.rows_built <= len(entries)
    rebuilt = home.rows_built
    home.resize(1366, 1400)
    _flush()
    assert home.rows_built == rebuilt


def test_rows_shown_together_lay_the_page_out_once(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    top = _CountingLayout(page)
    box = QWidget(page)
    box_layout = QVBoxLayout(box)
    top.addWidget(box)
    top.addStretch(1)
    page.resize(400, 900)
    page.show()
    qtbot.waitExposed(page)
    _flush()

    def add_rows(count: int) -> None:
        for index in range(count):
            label = QLabel(f"Row {index}", box)
            box_layout.addWidget(label)
            label.show()

    before = top.laid_out
    add_rows(10)
    one_by_one = top.laid_out - before
    _flush()
    before = top.laid_out
    with showing_together(box) as batched:
        add_rows(10)
    together = top.laid_out - before
    assert batched
    assert one_by_one >= 10
    assert together <= 2

    # The focus inside the box keeps it shown (hiding it would move the focus).
    focused = QLabel("focus", box)
    box_layout.addWidget(focused)
    focused.show()
    _flush()
    page.activateWindow()
    focused.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    focused.setFocus()
    if QApplication.focusWidget() is focused:
        with showing_together(box) as batched:
            pass
        assert not batched


def test_sections_that_stay_shown_are_not_hidden_when_home_changes_columns(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1300, 900)
    home.show()
    qtbot.waitExposed(home)
    _flush()
    hides: list[str] = []

    class _Hides(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.Hide:
                hides.append(watched.objectName())
            return False

    watcher = _Hides()
    running = home.running_panel
    running.installEventFilter(watcher)
    home._changes_panel.installEventFilter(watcher)
    for columns in (3, 2, 3, 2):
        home._arrange_sections(columns=columns)
        _flush(2)
    assert hides == []


def test_the_same_next_step_draws_nothing_in_running_and_next(qtbot: Any) -> None:
    panel = RunningPanel()
    qtbot.addWidget(panel)
    renders: list[int] = []
    original = panel._render_jobs

    def counted(now: Any = None) -> None:
        renders.append(1)
        original(now)

    panel._render_jobs = counted  # type: ignore[method-assign]
    step = NextStep("add_folder", "Add your music folder", "Then scan it.", "Add folder")
    panel.set_next_step(step)
    panel.set_next_step(
        NextStep("add_folder", "Add your music folder", "Then scan it.", "Add folder")
    )
    panel.set_next_step(step)
    assert renders == [1]
    panel.set_next_step(NextStep("scan", "Scan your library", "It only reads.", "Scan now"))
    assert renders == [1, 1]


# -- Settings ----------------------------------------------------------------------------------


def test_a_settle_delivers_only_the_requests_of_its_part_of_the_window(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    QVBoxLayout(page)
    inside = QWidget(page)
    inner = QWidget(inside)
    QVBoxLayout(inside).addWidget(inner)
    outside = QWidget(page)
    page.layout().addWidget(inside)
    page.layout().addWidget(outside)
    page.show()
    qtbot.waitExposed(page)
    _flush()
    counter = _Requests()
    application = QCoreApplication.instance()
    assert application is not None
    application.installEventFilter(counter)
    try:
        for widget in (inner, outside):
            QCoreApplication.postEvent(widget, QEvent(QEvent.Type.LayoutRequest))
        visited = settle_layout_requests(inside)
        assert counter.counts.get(id(inner)) == 1
        assert id(outside) not in counter.counts
        assert visited >= 2
        _flush(1)
        assert counter.counts.get(id(outside)) == 1
    finally:
        application.removeEventFilter(counter)


def test_a_settings_resize_settles_only_the_shown_group(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.main_window import MainWindow

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    workspace = window.settings_workspace
    window.navigation.setCurrentRow(int(Workspace.SETTINGS))
    workspace.open_group("library")
    _flush()
    counter = _Requests()
    application = QCoreApplication.instance()
    assert application is not None
    outside = window.navigation
    application.installEventFilter(counter)
    try:
        QCoreApplication.postEvent(outside, QEvent(QEvent.Type.LayoutRequest))
        workspace._follow_width()
        # 0.8.60 sent every posted request of the application, three times, from here.
        assert id(outside) not in counter.counts
    finally:
        application.removeEventFilter(counter)
    window.close()


# -- the recovery folder's journal mark ------------------------------------------------------


def test_the_recovery_journal_mark_is_read_off_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.recovery_capacity import clear_recovery_usage_cache
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui import backup_controls
    from beatneat.ui.main_window import MainWindow

    clear_recovery_usage_cache()
    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", lambda *_a, **_k: [])
    root = tmp_path / "backups"
    (root / ("a" * 32)).mkdir(parents=True)
    (root / ("a" * 32) / "one.mp3").write_bytes(b"1234")
    threads: list[threading.Thread] = []
    real_mark = backup_controls.recovery_journal_mark

    def mark(session_factory: Any) -> tuple[int, ...]:
        threads.append(threading.current_thread())
        return real_mark(session_factory)

    monkeypatch.setattr(backup_controls, "recovery_journal_mark", mark)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory, user_settings=UserSettings(backup_directory=str(root)), defer_startup_work=False
    )
    qtbot.addWidget(window)
    controls = window.backup_controls
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("1 file"), timeout=20_000)
    qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=10_000)
    _flush()
    # A Settings visit, the end of a walk and a cleanup preview's totals.
    controls.refresh_backup_usage()
    controls._resume_backup_usage()
    assert controls._known_backup_usage(root) is not None
    qtbot.waitUntil(
        lambda: not controls._backup_mark_runner.busy and not controls._backup_usage_runner.busy,
        timeout=10_000,
    )
    assert threads
    assert all(thread is not threading.main_thread() for thread in threads)
    window.close()


# -- Running and next --------------------------------------------------------------------------


def test_running_and_next_reuses_the_cards_of_finished_jobs(qtbot: Any) -> None:
    from beatneat.ui.home_running import other_view

    panel = RunningPanel()
    qtbot.addWidget(panel)
    panel.resize(900, 400)
    panel.show()
    qtbot.waitExposed(panel)
    for index in range(6):  # start-up's jobs come and go, one after the other
        panel.set_jobs((other_view(f"job{index}", f"Job {index}", "Reading", index, 10),))
        _flush(1)
    assert panel.cards_built == 1
    assert [card.view.name for card in panel.cards()] == ["Job 5"]
    panel.set_jobs(
        (
            other_view("job6", "Job 6", "Reading", 1, 10),
            other_view("job7", "Job 7", "Reading", 2, 10),
        )
    )
    assert panel.cards_built == 2
    assert [card.view.name for card in panel.cards()] == ["Job 6", "Job 7"]


# -- Library's view counts ---------------------------------------------------------------------


def test_library_counts_its_views_once_it_is_shown(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_v0834a_library_selection import _insert_tracks

    from beatneat.ui.library_page import LibraryPage
    from beatneat.ui.main_window import MainWindow

    reads: list[int] = []
    real = LibraryPage._read_complete_total

    def counted(factory: Any, scope: Any) -> Any:
        reads.append(1)
        return real(factory, scope)

    monkeypatch.setattr(LibraryPage, "_read_complete_total", staticmethod(counted))
    factory = _insert_tracks(tmp_path / "inventory.sqlite3", 120)
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.rowCount() == 120 and not model.reloading, timeout=30_000)
    _flush()
    qtbot.wait(200)
    assert window.workspace_stack.currentIndex() != int(Workspace.LIBRARY)
    assert reads == []  # Home is shown: the counts wait for Library
    window.navigation.setCurrentRow(int(Workspace.LIBRARY))
    qtbot.waitUntil(lambda: bool(reads), timeout=10_000)
    qtbot.waitUntil(
        lambda: window.library_page.inventory_filter_count.text().endswith("120 tracks"),
        timeout=10_000,
    )
    window.close()
