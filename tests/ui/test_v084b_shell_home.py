"""0.8.4 part B: the shell's navigation map, the Home workspace, completion messages and the
Windows-notification gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, get_ident
from typing import Any

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QWidget,
)
from tests.ui.lazy_pages import build_everything
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve

from beatneat.application.home_overview import RecentChange
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui import toast as toast_module
from beatneat.ui.desktop_notifications import (
    LONG_JOB_SECONDS,
    CompletionNotifier,
    should_notify,
)
from beatneat.ui.home_workspace import (
    HomeWorkspace,
    change_detail,
    change_title,
    first_step_for,
    status_line,
)
from beatneat.ui.library_workspace import PipelineCounts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import (
    NAV_ENTRIES,
    SHORTCUT_WORKSPACES,
    Workspace,
    workspace_shortcuts,
)
from beatneat.ui.toast import (
    FOCUS_SHORTCUT,
    MAX_MESSAGES,
    MESSAGE_LIFETIME_MS,
    CompletionMessage,
    ToastHost,
)

_WAIT_MS = 60_000


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_refresh_retires_the_previous_totals_until_the_read_arrives(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    window = _window(qtbot, tmp_path)
    home = window.home_workspace
    window.shell.refresh_home()
    previous = home.status_label.text()
    assert "No tracks" in previous
    monkeypatch.setattr(window, "_defer_startup_work", True)
    monkeypatch.setattr(window, "_when_constructed", lambda *_: None)
    window.shell.refresh_home()
    assert "Updating" in home.status_label.text()
    assert home.first_step is None and home.running_panel.step_card.isHidden()
    assert "Updating" in home._figures._cards["library"].accessibleName()
    window.shell._home_wanted = False  # the queued read starts
    window.shell._on_home_read_failed("library", "busy")
    assert "Updating" not in home.status_label.text()
    assert "Updating" not in home._figures._cards["library"].accessibleName()
    monkeypatch.setattr(window, "_defer_startup_work", False)
    window.shell.refresh_home()
    assert home.status_label.text() == previous
    assert home.first_step is not None and not home.running_panel.step_card.isHidden()


def _counts(**values: int) -> PipelineCounts:
    base = {
        "indexed": 0,
        "not_fingerprinted": 0,
        "ready_to_identify": 0,
        "awaiting_review": 0,
        "approved": 0,
        "scope_items": 0,
    }
    base.update(values)
    return PipelineCounts(**base)  # type: ignore[arg-type]


# The navigation map ------------------------------------------------------------------------


def test_the_rail_follows_the_workspace_map_and_the_window_opens_on_home(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    navigation = window.findChild(QListWidget, "navigationRail")
    assert navigation is not None

    labels = [navigation.item(row).text() for row in range(navigation.count())]
    # 0.8.9: Tools and Activity in History's place, as the workspace map orders them. 0.8.61:
    # Documentation is back, directly below Settings.
    assert labels == [
        "Home",
        "Library",
        "Review",
        "Duplicates",
        "Tools",
        "Activity",
        "Research",
        "Analytics",
        "Settings",
        "Documentation",
    ]
    assert [entry.workspace for entry in NAV_ENTRIES] == list(range(navigation.count()))
    assert navigation.item(Workspace.RESEARCH).isHidden()
    # 0.8.x: Duplicates, Tools and Analytics hold a placeholder until they are first opened.
    for workspace, name in (
        (Workspace.DUPLICATES, "lazyDuplicatesPage"),
        (Workspace.TOOLS, "lazyToolsPage"),
        (Workspace.ANALYTICS, "lazyAnalyticsPage"),
    ):
        assert window.workspace_stack.widget(workspace).objectName() == name
    build_everything(window)
    # Every rail row's page is the stack page of the same index.
    for workspace, name in (
        (Workspace.HOME, "homeWorkspace"),
        (Workspace.LIBRARY, "libraryPage"),
        (Workspace.REVIEW, "reviewPage"),
        (Workspace.DUPLICATES, "duplicatesPage"),
        (Workspace.TOOLS, "toolsPage"),
        (Workspace.ACTIVITY, "activityPage"),
        (Workspace.RESEARCH, "researchRoutePlaceholder"),
        (Workspace.ANALYTICS, "analyticsWorkspace"),
        (Workspace.SETTINGS, "settingsPage"),
        (Workspace.DOCUMENTATION, "documentationPage"),
    ):
        assert window.workspace_stack.widget(workspace).objectName() == name
    assert navigation.currentRow() == Workspace.HOME
    assert window.workspace_stack.currentWidget().objectName() == "homeWorkspace"
    # The objects the tour and Help point at.
    for name in ("homeWorkspace", "toastHost", "homeNavItem", "homeRunNextStepButton"):
        assert window.findChild(QWidget, name) is not None, name
    assert not navigation.item(Workspace.HOME).icon().isNull()
    assert navigation.toolTip() == "Switch workspaces with Ctrl+1 through Ctrl+9."


def test_ctrl_numbers_follow_the_rail_order(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    assert workspace_shortcuts() == (
        ("Ctrl+1", Workspace.HOME),
        ("Ctrl+2", Workspace.LIBRARY),
        ("Ctrl+3", Workspace.REVIEW),
        ("Ctrl+4", Workspace.DUPLICATES),
        ("Ctrl+5", Workspace.TOOLS),
        ("Ctrl+6", Workspace.ACTIVITY),
        ("Ctrl+7", Workspace.ANALYTICS),
        ("Ctrl+8", Workspace.SETTINGS),
        ("Ctrl+9", Workspace.DOCUMENTATION),
    )
    # Activity replaced History: the old name opens it.
    assert Workspace.HISTORY is Workspace.ACTIVITY
    assert Workspace.RESEARCH not in SHORTCUT_WORKSPACES
    shortcuts = {shortcut.key().toString(): shortcut for shortcut in window._workspace_shortcuts}
    for sequence, workspace in workspace_shortcuts():
        shortcuts[sequence].activated.emit()
        assert window.navigation.currentRow() == workspace, sequence


def test_count_chips_show_only_when_there_is_something_to_do(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    rail = window.navigation_rail
    review = rail.overlays[Workspace.REVIEW]
    item = window.navigation.item(Workspace.REVIEW)
    assert not review.chip.isVisible()  # an empty library has nothing to review

    rail.set_count(Workspace.REVIEW, 14)
    assert review.chip.isVisible() and review.chip.text() == "14"
    assert item.data(Qt.ItemDataRole.AccessibleTextRole) == "Review, 14 proposals waiting"
    rail.set_count(Workspace.DUPLICATES, 1)
    assert rail.overlays[Workspace.DUPLICATES].chip.text() == "1"
    assert "1 duplicate group" in window.navigation.item(Workspace.DUPLICATES).toolTip()

    # 0.9.13: the narrow menu shows the count as a badge; never a "0".
    window.findChild(QPushButton, "navigationCollapseButton").click()
    assert review.chip.isVisible() and review.chip.text() == "14"
    rail.set_count(Workspace.REVIEW, 1_234)
    assert review.chip.text() == "999+" and "1,234" in item.toolTip()
    window.findChild(QPushButton, "navigationCollapseButton").click()
    assert review.chip.isVisible() and review.chip.text() == "1,234"
    rail.set_count(Workspace.REVIEW, 0)
    assert not review.chip.isVisible()
    assert item.data(Qt.ItemDataRole.AccessibleTextRole) == "Review"
    # Overlays never take the mouse: the row below is clicked.
    assert review.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def test_documentation_links_open_the_guide_on_its_rail_row(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    # Help's "Open the full guide" (F1 opens Help since 0.8.4) and the documentation links;
    # 0.8.61: the rail marks Documentation, its row below Settings.
    window.show_documentation("library")

    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert window.navigation.currentRow() == Workspace.DOCUMENTATION
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert window.current_workspace() == Workspace.REVIEW
    window.navigation.setCurrentRow(Workspace.HOME)
    window.show_documentation("overview")
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert window.documentation_workspace.contents.currentItem() is not None


# Home -------------------------------------------------------------------------------------


def test_home_in_an_empty_library(qtbot: Any, tmp_path: Path, monkeypatch: Any) -> None:
    window = _window(qtbot, tmp_path)
    home = window.home_workspace
    chosen: list[bool] = []
    monkeypatch.setattr(window.scan_controller, "choose_folder", lambda: chosen.append(True))

    assert home.status_label.text() == "No tracks yet · add a music folder to begin"
    assert home.running_panel.step_title.text() == "Add your music folder"
    button = window.findChild(QPushButton, "homeRunNextStepButton")
    assert button is not None and button.text() == "Add folder" and button.isVisibleTo(home)
    assert button.property("kind") == "primary"
    assert home.changes_empty.isVisibleTo(home)
    assert home.change_rows() == ()
    assert home.jobs_empty.isVisibleTo(home)
    # 0.8.6: the library health panel says plainly that there is no snapshot yet.
    panel = window.findChild(QFrame, "homeHealthPanel")
    assert panel is not None
    assert "saved its first statistics" in panel.findChild(QLabel, "homeHealthNote").text()
    # Read-only: the only amber (write) control Home may show is Undo, and there is none.
    assert not [
        widget for widget in home.findChildren(QPushButton) if widget.property("kind") == "write"
    ]

    button.click()

    assert chosen == [True]
    assert window.current_workspace() == Workspace.HOME


@pytest.mark.parametrize(
    ("counts", "action", "title", "button"),
    [
        (_counts(), "add_folder", "Add your music folder", "Add folder"),
        (_counts(scope_items=1), "scan", "Scan your library", "Scan now"),
        (
            _counts(indexed=10, not_fingerprinted=4),
            "process",
            "Find out what my songs are",
            "Identify 10 songs",
        ),
        (
            _counts(indexed=10, ready_to_identify=1),
            "process",
            "Find out what my songs are",
            "Identify 10 songs",
        ),
    ],
)
def test_the_first_step_follows_the_pipeline_rule(
    qtbot: Any, counts: PipelineCounts, action: str, title: str, button: str
) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    requested: list[str] = []
    home.next_step_requested.connect(requested.append)

    home.set_pipeline_counts(counts)

    step = first_step_for(counts)
    assert step is not None
    assert (step.action, step.title, step.button) == (action, title, button)
    panel = home.running_panel
    assert panel.step_title.text() == title
    assert panel.step_button.text() == button
    panel.step_button.click()
    assert requested == [action]


@pytest.mark.parametrize(
    ("counts", "button", "text"),
    [
        (_counts(indexed=10, awaiting_review=14), "homeDecisionsReviewButton", "Start review"),
        (_counts(indexed=10, approved=3), "homeDecisionsApplyButton", "Apply 3…"),
        (_counts(indexed=10, applied=2), "homeAllHistoryButton", "All activity"),
        (_counts(indexed=10, not_fingerprinted=2, identified=8), "", ""),
        (_counts(indexed=10, ready_to_identify=2, no_changes=8), "", ""),
        (_counts(indexed=10), "", ""),
    ],
)
def test_a_library_in_use_has_its_buttons_in_the_cards(
    qtbot: Any, counts: PipelineCounts, button: str, text: str
) -> None:
    """0.9.11: no next step above them (the owner: Start review was there twice). Your decisions
    has Start review and Apply, Recent activity what was written."""

    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)

    home.set_pipeline_counts(counts)

    assert first_step_for(counts) is None and home.first_step is None
    assert home.running_panel.step_card.isHidden()
    if button:
        shown = home.findChild(QPushButton, button)
        assert shown is not None and shown.text() == text and shown.isVisibleTo(home)


def test_your_decisions_and_the_ribbons_name_one_action(qtbot: Any, tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v084b-next-step")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    home = window.home_workspace
    assert home.first_step is None
    window.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    review = window.findChild(QPushButton, "homeDecisionsReviewButton")
    assert review is not None and review.isVisibleTo(home)
    assert home.decisions_panel.review_stage.number.text() == "1"
    # 0.8.10: Library's header counts the proposals to review. 0.8.58: Review has no ribbon;
    # its state segment counts the proposal to decide.
    assert window.review_workspace.state_segment.buttons["decide"].text() == "To decide 1"
    assert window.library_page.library_pipeline_counts.buttons["to_review"].text() == "1 to review"
    assert window.navigation_rail.count(Workspace.REVIEW) == 1
    assert home.status_label.text().startswith("1 track · 1 album · 1 artist")

    review.click()

    assert window.current_workspace() == Workspace.REVIEW


def test_home_opens_the_write_in_activity_for_undo_through_confirmation(
    qtbot: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v084b-home-undo")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    # Home fits the recent activity rows into the visible height.
    window.resize(1500, 1100)
    window.show()
    original = seeded.source_path.read_bytes()
    _select_and_approve(window)
    window.findChild(QPushButton, "applySelectedChangesButton").click()
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=_WAIT_MS,
    )
    applied = seeded.source_path.read_bytes()

    # The completion message: past tense with its count, View and an amber Undo.
    message = window.toast_host.toasts[-1]
    assert message.message.title == "Wrote 1 track."
    assert message.undo_button is not None and message.undo_button.property("kind") == "write"
    assert message.view_button is not None

    window.navigation.setCurrentRow(Workspace.HOME)
    home = window.home_workspace
    qtbot.waitUntil(lambda: bool(home.change_rows()), timeout=_WAIT_MS)
    row = home.change_rows()[0]
    assert row.findChild(QLabel, "homeChangeTitle").text() == "Wrote 1 track"
    days = [label.text() for label in home.findChildren(QLabel, "homeActivityDay")]
    assert days == ["TODAY"]
    # 0.8.59: Undo… shows on Home where Activity offers it, through the same Undo and its one
    # confirmation (declined here: nothing changes).
    home_undo = row.findChild(QPushButton, "homeUndoButton")
    assert home_undo is not None and home_undo.property("kind") == "write"
    assert home_undo.text() == "Undo…"
    qtbot.waitUntil(home_undo.isEnabled, timeout=_WAIT_MS)
    asked_on_home: list[str] = []

    def decline_on_home(_parent: object, title: str, *_args: object) -> Any:
        asked_on_home.append(title)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline_on_home)
    home_undo.click()
    # The click reads the latest change off the window's thread, then asks.
    qtbot.waitUntil(lambda: bool(asked_on_home), timeout=_WAIT_MS)
    assert asked_on_home == ["Undo this Review change"]
    assert seeded.source_path.read_bytes() == applied
    row.findChild(QPushButton, "homeChangeViewButton").click()
    activity = window.activity_workspace
    assert window.workspace_stack.currentWidget() is activity
    change = next(entry for entry in activity.entries if entry.title == "Wrote 1 track")
    activity_row = activity.row(change.key)
    assert activity_row is not None
    undo = activity_row.action_button
    assert undo is not None and undo.property("kind") == "write"
    qtbot.waitUntil(lambda: undo.isEnabled(), timeout=_WAIT_MS)

    # Declined: the existing Undo's confirmation was asked, and nothing changed.
    asked: list[tuple[str, str]] = []

    def decline(_parent: object, title: str, text: str, *_args: object) -> Any:
        asked.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    undo.click()
    qtbot.waitUntil(lambda: bool(asked), timeout=_WAIT_MS)
    assert [title for title, _text in asked] == ["Undo this Review change"]
    assert seeded.source_path.read_bytes() == applied

    # Confirmed: the same Undo path restores the backup. Activity now groups the
    # restoration with the original write, and Home shows that same entry.
    _accept_confirmations(monkeypatch, confirmations)
    prior_questions = len(confirmations)
    undo.click()
    qtbot.waitUntil(lambda: len(confirmations) > prior_questions, timeout=_WAIT_MS)
    assert len(confirmations) == prior_questions + 1
    qtbot.waitUntil(
        lambda: (
            window._file_mutation_thread is None
            and not window.activity_controller._undo_runner.busy
        ),
        timeout=_WAIT_MS,
    )
    assert seeded.source_path.read_bytes() == original
    window.navigation.setCurrentRow(Workspace.HOME)
    qtbot.waitUntil(
        lambda: any(row.entry.outcome == "undone" for row in home.change_rows()),
        timeout=_WAIT_MS,
    )
    (restored,) = home.change_rows()
    assert restored.entry.operation_ids == change.operation_ids
    ((journal, undo_id),) = restored.entry.related_steps
    assert journal == "file" and undo_id and undo_id not in change.operation_ids
    assert restored.findChild(QLabel, "homeChangeTitle").text() == "Wrote 1 track"
    assert restored.findChild(QLabel, "homeChangeState").text() == "Undone"
    assert restored.findChild(QPushButton, "homeUndoButton") is None
    assert window.toast_host.toasts[-1].message.title == "Restored 1 track."


def test_home_text_for_changes_and_status() -> None:
    now = datetime(2026, 11, 8, 15, 0, tzinfo=UTC)
    status = LibraryStatusCounts(
        tracks=18_402, albums=1_846, artists=1_120, last_scan_at=now - timedelta(hours=2)
    )
    line = status_line(status, now)
    assert line.startswith("18,402 tracks · 1,846 albums · 1,120 artists · last scan ")
    assert status_line(LibraryStatusCounts(1, 1, 1, None), now) == (
        "1 track · 1 album · 1 artist · not scanned yet"
    )
    batch = RecentChange(
        category="batch",
        is_undo=False,
        journal="bulk",
        operation_ids=("a" * 32,),
        count=12,
        moved=0,
        last_at=now,
        first_at=now,
    )
    assert change_title(batch) == "Wrote 12 tracks"
    assert change_detail(batch, now).endswith("one reviewed batch")
    run = RecentChange(
        category="tags",
        is_undo=False,
        journal="file",
        operation_ids=("b" * 32, "c" * 32),
        count=2,
        moved=1,
        last_at=now,
        first_at=now - timedelta(minutes=5),
    )
    assert change_title(run) == "Wrote 2 tracks"
    assert " to " in change_detail(run, now) and change_detail(run, now).endswith("1 moved")
    removal = RecentChange(
        category="duplicate_removal",
        is_undo=False,
        journal="recovery",
        operation_ids=("d" * 32,),
        count=1,
        moved=0,
        last_at=now,
        first_at=now,
        name="Afterglow.mp3",
    )
    assert change_title(removal) == "Recycled 1 duplicate copy"
    assert change_detail(removal, now).startswith("Afterglow.mp3 · ")


def test_home_reads_off_the_gui_thread_in_the_desktop_application(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory, defer_startup_work=True)
    qtbot.addWidget(window)
    home = window.home_workspace
    assert home.overview is None  # nothing was read while the window was built

    qtbot.waitUntil(lambda: home.overview is not None, timeout=_WAIT_MS)

    assert home.status_label.text() == "No tracks yet · add a music folder to begin"
    qtbot.waitUntil(lambda: home.changes_empty.text() == "Nothing changed yet.", timeout=_WAIT_MS)


def test_home_publishes_facts_while_albums_are_still_reading(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import shell_wiring

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    read_album_index = shell_wiring.read_album_index
    started = Event()
    release = Event()
    threads: list[int] = []

    def slow_albums(factory: Any) -> Any:
        threads.append(get_ident())
        started.set()
        if not release.wait(60):
            raise TimeoutError("The test did not release the album reader")
        return read_album_index(factory)

    monkeypatch.setattr(shell_wiring, "read_album_index", slow_albums)
    window = MainWindow(session_factory, defer_startup_work=True)
    qtbot.addWidget(window)
    home = window.home_workspace
    window.show()
    try:
        qtbot.waitUntil(started.is_set, timeout=_WAIT_MS)
        assert threads == [threads[0]] and threads[0] != get_ident()
        qtbot.waitUntil(lambda: home.overview is not None, timeout=1_000)
        assert home.changes_empty.text() == "Nothing changed yet."
        assert window.albums_controller.index is None
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window.shell._home_runner.busy, timeout=_WAIT_MS)
    assert window.albums_controller.index is not None


def test_home_library_read_precedes_hidden_review_preload(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import shell_wiring
    from beatneat.ui.review_queue_controller import ReviewQueueController

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    read_library = shell_wiring.read_home_overview
    library_started = Event()
    library_released = Event()
    overview_available: list[bool] = []

    def slow_library(*args: Any, **kwargs: Any) -> Any:
        library_started.set()
        if not library_released.wait(60):
            raise TimeoutError("The test did not release the Home reader")
        return read_library(*args, **kwargs)

    def record_review_preload(controller: ReviewQueueController) -> None:
        overview_available.append(controller._window.home_workspace.overview is not None)

    monkeypatch.setattr(shell_wiring, "read_home_overview", slow_library)
    monkeypatch.setattr(ReviewQueueController, "load_review_queue_at_start", record_review_preload)
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    try:
        qtbot.waitUntil(library_started.is_set, timeout=_WAIT_MS)
        assert overview_available == []
    finally:
        library_released.set()
        qtbot.waitUntil(lambda: bool(overview_available), timeout=_WAIT_MS)
    assert overview_available == [True]


def test_home_lists_the_running_jobs(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    home = window.home_workspace

    window.scan_controller.job.thread = object()  # type: ignore[assignment]
    window.status_label.setText("Scanning 1,204 of 3,000")
    window.progress_bar.setRange(0, 3000)
    window.progress_bar.setValue(1204)
    window.progress_bar.show()
    try:
        window.shell.follow_window()
        jobs = home.running_jobs
        assert [(job.label, job.detail, job.done, job.total) for job in jobs] == [
            ("Scanning", "Scanning 1,204 of 3,000", 1204, 3000)
        ]
        assert not home.jobs_empty.isVisibleTo(home)
    finally:
        window.scan_controller.job.thread = None
    window.shell.follow_window()
    assert home.running_jobs == ()
    assert home.jobs_empty.isVisibleTo(home)


@pytest.mark.parametrize(("groups", "past"), [(6, 3), (0, 3), (6, 0), (0, 0)])
def test_home_counts_past_removals_once(qtbot: Any, tmp_path: Path, groups: int, past: int) -> None:
    """0.9.11: the menu's chip adds groups and past removals; Home has a row for each."""

    window = _window(qtbot, tmp_path)
    home = window.home_workspace
    window.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    window.tools_wiring._on_duplicate_menu_read("duplicates menu", (groups, past))
    window.shell._past_removals = past

    window.shell.follow_window()

    rows = home.decisions_panel.queue_rows()
    for key, count, words in (
        ("duplicates", groups, "6 duplicate groups"),
        ("past_removals", past, "3 past removals to review"),
    ):
        assert rows[key].isVisibleTo(home.decisions_panel) is bool(count), key
        if count:
            assert rows[key].number.text() == str(count)
            assert rows[key].accessibleName().startswith(words)
    assert window.navigation_rail.count(Workspace.DUPLICATES) == groups + past


# Completion messages ----------------------------------------------------------------------


def _host(qtbot: Any, *, lifetime_ms: int = MESSAGE_LIFETIME_MS) -> tuple[QWidget, ToastHost]:
    parent = QWidget()
    parent.resize(900, 600)
    qtbot.addWidget(parent)
    host = ToastHost(parent, lifetime_ms=lifetime_ms)
    parent.show()
    return parent, host


def test_a_message_lives_eight_seconds_and_pauses_while_hovered_or_focused(
    qtbot: Any, monkeypatch: Any
) -> None:
    assert MESSAGE_LIFETIME_MS == 8_000
    announced: list[str] = []
    now_ms = 0

    class Clock:
        def start(self) -> None:
            self.started_at = now_ms

        def elapsed(self) -> int:
            return now_ms - self.started_at

    monkeypatch.setattr(toast_module, "announce", lambda _widget, text: announced.append(text))
    monkeypatch.setattr(toast_module, "QElapsedTimer", Clock)
    parent, host = _host(qtbot)

    toast = host.show_message(CompletionMessage("Wrote 3 tracks.", "Every backup verified."))
    assert announced == ["Wrote 3 tracks. Every backup verified."]
    assert host.isVisible() and not toast.paused
    assert toast.remaining_ms == 8_000

    # Hovered: the clock stops; left: it runs on.
    now_ms += 2_000
    QApplication.sendEvent(toast, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
    assert toast.paused
    now_ms += 8_000
    assert toast.remaining_ms == 6_000 and toast in host.toasts
    toast.leaveEvent(QEnterEvent(QPointF(-1, -1), QPointF(-1, -1), QPointF(-1, -1)))
    assert not toast.paused
    assert toast._timer.interval() == 6_000
    with qtbot.waitSignal(toast.closed, timeout=3_000):
        toast._timer.start(0)
    assert toast not in host.toasts
    assert host.isHidden()

    # Focused: the clock stops until the focus leaves the message.
    focused = host.show_message(CompletionMessage("Scanned 3,000 files.", view=lambda: None))
    host.window().activateWindow()
    assert host.focus_newest()
    qtbot.waitUntil(
        lambda: QApplication.focusWidget() is focused.view_button and focused.paused,
        timeout=3_000,
    )
    now_ms += 8_000
    assert focused.remaining_ms == 8_000 and focused in host.toasts
    parent.setFocus()
    qtbot.waitUntil(lambda: not focused.paused, timeout=3_000)
    focused.dismiss()
    assert focused not in host.toasts


def test_at_most_three_messages_stack_and_the_newest_is_at_the_bottom(qtbot: Any) -> None:
    parent, host = _host(qtbot)
    for number in range(1, 5):
        host.show_message(CompletionMessage(f"Scanned {number} files."))

    assert MAX_MESSAGES == 3
    assert [toast.message.title for toast in host.toasts] == [
        "Scanned 2 files.",
        "Scanned 3 files.",
        "Scanned 4 files.",
    ]
    tops = [toast.geometry().top() for toast in host.toasts]
    assert tops == sorted(tops)  # oldest on top, newest nearest the activity strip
    # Bottom-right of the parent, above the margin it keeps for the activity strip.
    host.set_bottom_margin(40)
    assert host.geometry().right() <= parent.width()
    assert host.geometry().bottom() <= parent.height() - 40


def test_messages_are_reachable_and_operable_with_the_keyboard(qtbot: Any) -> None:
    _parent, host = _host(qtbot)
    viewed: list[bool] = []
    undone: list[bool] = []
    toast = host.show_message(
        CompletionMessage(
            "Wrote 1 track.",
            "Afterglow.mp3 · verified backup kept",
            view=lambda: viewed.append(True),
            undo=lambda: undone.append(True),
        )
    )
    assert toast.view_button is not None and toast.undo_button is not None
    assert toast.undo_button.property("kind") == "write"
    assert toast.undo_button.text() == "Undo…"
    assert toast.accessibleName() == "Wrote 1 track."
    assert toast.accessibleDescription() == "Afterglow.mp3 · verified backup kept"

    host.window().activateWindow()
    assert host.focus_newest()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is toast.view_button, timeout=3_000)
    QTest.keyClick(toast.view_button, Qt.Key.Key_Space)
    assert viewed == [True] and toast not in host.toasts

    second = host.show_message(
        CompletionMessage("Wrote 2 tracks.", undo=lambda: undone.append(True))
    )
    assert second.undo_button is not None
    second.undo_button.click()
    assert undone == [True] and second not in host.toasts

    third = host.show_message(CompletionMessage("Scanned 4 files."))
    third.setFocus()
    QTest.keyClick(third, Qt.Key.Key_Escape)
    assert third not in host.toasts


def test_the_window_focuses_the_newest_message_with_its_shortcut(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    window.activateWindow()
    toast = window.shell.announce("Scanned 3 files.", "Library shows what changed.")
    shortcut = window.shell._focus_messages
    assert shortcut.key().toString() == FOCUS_SHORTCUT

    shortcut.activated.emit()

    # The window's focus widget (the keyboard focus once the window is active).
    assert window.focusWidget() is toast.dismiss_button


@pytest.mark.parametrize("stay_on_page", [True, False])
def test_a_duplicate_removal_finishes_with_a_message_instead_of_a_dialog(
    qtbot: Any, tmp_path: Path, monkeypatch: Any, stay_on_page: bool
) -> None:
    window = _window(qtbot, tmp_path)
    dialogs: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, *_a: dialogs.append(title))
    from beatneat.ui.look_alikes_controller import Removed

    controller = window.look_alikes_controller
    controller.open_tool()
    if not stay_on_page:
        window.navigation.setCurrentRow(Workspace.HOME)
    controller._on_auto_deduplicate_finished(Removed({tmp_path / "copy.mp3": "1" * 32}))

    assert dialogs == []
    if stay_on_page:
        assert not window.toast_host.toasts
        assert "the recovery folder" in controller.page.outcome.message_label.text()
        assert controller._undoable == {"1" * 32: tmp_path / "copy.mp3"}
        return
    message = window.toast_host.toasts[-1]
    assert message.message.title == "1 copy removed"
    assert "the recovery folder" in message.message.detail
    assert message.message.detail == controller.page.outcome.message_label.text()
    assert message.undo_button is not None  # a managed removal can be restored


# Windows notifications --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "active", "elapsed", "tray", "expected"),
    [
        ("long_jobs", False, LONG_JOB_SECONDS, True, True),
        ("long_jobs", False, 3600.0, True, True),
        ("long_jobs", True, 3600.0, True, False),  # the window is in front
        ("long_jobs", False, LONG_JOB_SECONDS - 0.1, True, False),  # a short job
        ("long_jobs", False, None, True, False),  # unknown run time
        ("off", False, 3600.0, True, False),  # the setting is off
        ("long_jobs", False, 3600.0, False, False),  # no notification area
    ],
)
def test_the_notification_gate(
    setting: str, active: bool, elapsed: float | None, tray: bool, expected: bool
) -> None:
    assert (
        should_notify(
            setting=setting, window_active=active, elapsed_seconds=elapsed, tray_available=tray
        )
        is expected
    )


class _FakeSignal:
    def __init__(self) -> None:
        self._slots: list[Any] = []

    def connect(self, slot: Any) -> None:
        self._slots.append(slot)

    def emit(self) -> None:
        for slot in self._slots:
            slot()


class _FakeTray:
    def __init__(self) -> None:
        self.messageClicked = _FakeSignal()
        self.messages: list[tuple[str, str]] = []
        self.visible = False

    def show(self) -> None:
        self.visible = True

    def hide(self) -> None:
        self.visible = False

    def isVisible(self) -> bool:
        return self.visible

    def showMessage(self, title: str, message: str, _icon: Any, _msecs: int) -> None:
        self.messages.append((title, message))


def test_a_long_job_in_the_background_also_notifies_windows(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    window.show()
    tray = _FakeTray()
    active = {"value": False}
    notifier = CompletionNotifier(
        window,
        setting=lambda: window._user_settings.windows_notifications,
        tray_factory=lambda _parent: tray,
        tray_available=lambda: True,
        window_active=lambda: active["value"],
    )
    window.shell.notifier = notifier
    assert window._user_settings.windows_notifications == "long_jobs"

    window.shell.announce("Scanned 3 files.", "Quick.", elapsed_seconds=5)
    assert tray.messages == []  # a short job: the in-window message only

    window.shell.announce(
        "Fingerprinted 3,000 files.",
        "12 need attention.",
        view=window.shell.view_workspace(Workspace.LIBRARY),
        elapsed_seconds=1200,
    )
    assert tray.messages == [("Fingerprinted 3,000 files.", "12 need attention.")]
    assert tray.visible
    assert window.toast_host.toasts[-1].message.title == "Fingerprinted 3,000 files."

    # Clicking it brings the window forward on the result and retires the icon.
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    tray.messageClicked.emit()
    assert window.current_workspace() == Workspace.LIBRARY
    assert not tray.visible

    # In front, or with the setting off, nothing more is sent.
    active["value"] = True
    window.shell.announce("Wrote 12 tracks.", "", elapsed_seconds=600)
    active["value"] = False
    window._user_settings = window._user_settings.model_copy(
        update={"windows_notifications": "off"}
    )
    window.shell.announce("Wrote 12 tracks.", "", elapsed_seconds=600)
    assert len(tray.messages) == 1


def test_home_shows_saved_checkup_and_opens_tools(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository

    window = _window(qtbot, tmp_path)
    now = datetime.now(UTC)
    with window._session_factory.begin() as session:
        audits = ToolAuditRepository(session)
        audits.save("genres", ToolAuditRecord(now, 3, "Tracks without a genre."))
        audits.save("integrity", ToolAuditRecord(now, 1, "Tracks with saved damage."))

    # 0.8.59: Your decisions lists the check-up findings (the Waiting for you strip is gone).
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    window.shell.refresh_home()
    home = window.shell.home
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    panel = home.decisions_panel
    assert panel is not None
    row = panel.queue_rows()["checkup"]
    qtbot.waitUntil(lambda: not row.isHidden(), timeout=10000)
    # A line per finding. The largest line still reports its own song count.
    assert row.number.text() == "2"
    assert "check-up findings" in row.words.plain()
    assert "Genres, 3" in row.words.plain()
    button = panel.findChild(QPushButton, "homeDecisionsCheckupButton")
    button.click()
    assert window.navigation.currentRow() == Workspace.TOOLS
