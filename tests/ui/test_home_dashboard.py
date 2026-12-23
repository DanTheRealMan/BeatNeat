"""The Home dashboard keeps decisions and activity one click away."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QWidget,
)

from beatneat.application.home_overview import HomeOverview, RecentChange
from beatneat.application.home_status import HomeRuntime
from beatneat.config import HOME_SECTION_LABELS
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.home_workspace import HomeWorkspace, PipelineCounts, RunningJob
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_wiring import _StatusRead


def test_home_explains_the_file_protecting_the_old_library_name(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import platform_paths

    monkeypatch.setattr(platform_paths, "_BLOCKED_OLD_NAME", True, raising=False)
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1080, 680)
    home.show()
    notice = home.findChild(QLabel, "homeLibraryLocationNotice")
    assert notice is not None and notice.isVisibleTo(home)
    assert "BeatNeat" in notice.text() and "empty library" in notice.text()
    assert notice.wordWrap() and notice.accessibleName()
    assert notice.text() == platform_paths.library_location_notice()


def test_home_also_shows_a_live_server_notice_until_it_clears(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.show()
    runtime = HomeRuntime(datetime.now(UTC), None, None, None, None, (), ())
    home.set_runtime(replace(runtime, library_location_notice="The server checked this location."))
    notice = home.findChild(QLabel, "homeLibraryLocationNotice")
    assert notice is not None and notice.isVisibleTo(home)
    assert notice.text() == "The server checked this location."
    home.set_runtime(runtime)
    assert not notice.isVisibleTo(home)


@pytest.mark.parametrize("busy", [False, True], ids=["idle", "busy"])
def test_home_dashboard_groups_figures_decisions_quality_and_activity(
    qtbot: Any, busy: bool
) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1024, 768)
    home.show()
    now = datetime.now(UTC)
    change = RecentChange("tags", False, "file", ("example",), 1, 0, now, now)
    home.set_overview(HomeOverview(LibraryStatusCounts(18, 3, 2, now), (change,), now, 4))
    home.set_pipeline_counts(PipelineCounts(18, 2, 8, 3, 1, 18))
    home.set_duplicate_counts(groups=2, past_removals=1)

    assert home.findChild(QLabel, "homeTitle").text() == "Home"
    overview_order = (
        "homeLibraryFigures",
        "homeHealthPanel",
        "homeDecisions",
        "homeRecentChanges",
        "homeRunningJobs",
    )
    if busy:
        # A busy computer can stop after one pass of events, as soon as Your decisions exists.
        for _ in range(1_000):
            if home.findChild(QWidget, "homeDecisions") is not None:
                break
            QApplication.processEvents()
    else:
        qtbot.waitUntil(lambda: home.findChild(QWidget, "homeDecisions") is not None)
    scroll = home.findChild(QScrollArea, "homeScrollArea")

    def settled() -> bool:
        # The wrapped labels take their size in a later pass of the layout, never at a set time.
        ends = [
            home.findChild(QWidget, name).mapTo(home, home.rect().topLeft()).y()
            for name in overview_order
        ]
        return ends == sorted(set(ends)) and scroll.horizontalScrollBar().maximum() == 0

    qtbot.waitUntil(settled)

    # 0.8.59: Your decisions carries the queues; the Waiting for you strip is gone.
    assert home.findChild(QWidget, "homeQueues") is None
    clicked: list[str] = []
    home.destination_requested.connect(clicked.append)
    for name in (
        "homeDecisionsReviewButton",
        "homeDecisionsDuplicatesButton",
        "homeDecisionsPastRemovalsButton",
        "homeDecisionsIntakeButton",
    ):
        button = home.findChild(QPushButton, name)
        assert button is not None and button.isVisibleTo(home), name
        button.click()
    assert clicked == ["review", "duplicates", "past_removals", "intake"]
    # The only amber control is Apply… on the stage waiting to write.
    writes = [
        button for button in home.findChildren(QPushButton) if button.property("kind") == "write"
    ]
    assert [button.objectName() for button in writes] == ["homeDecisionsApplyButton"]
    assert writes[0].text() == "Apply 1…"
    assert home.change_rows()[0].findChild(QPushButton, "homeChangeViewButton") is not None


@pytest.mark.parametrize("width,height", [(1366, 768), (1920, 1080)])
def test_home_stacks_recent_activity_under_your_decisions(
    qtbot: Any, width: int, height: int
) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(width, height)
    home.show()

    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    decisions = home.findChild(QWidget, "homeDecisions")
    activity = home.findChild(QWidget, "homeRecentChanges")
    jobs = home.findChild(QWidget, "homeRunningJobs")
    assert decisions is not None and activity is not None and jobs is not None
    qtbot.waitUntil(lambda: decisions.isVisible() and activity.isVisible() and jobs.isVisible())

    def gap() -> int:
        anchor = decisions.mapTo(home, decisions.rect().topLeft())
        return activity.mapTo(home, activity.rect().topLeft()).y() - anchor.y() - decisions.height()

    # 0.8.59: at 1920 the card is narrow and its path turns vertical once laid out.
    qtbot.waitUntil(lambda: 0 < gap() <= 16)
    anchor = decisions.mapTo(home, decisions.rect().topLeft())
    under = activity.mapTo(home, activity.rect().topLeft())
    assert (under.x(), activity.width()) == (anchor.x(), decisions.width())
    assert jobs.mapTo(home, jobs.rect().topLeft()).y() >= under.y() + activity.height()


def test_home_reuses_activity_when_layout_or_saved_order_changes(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1920, 1080)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None)
    decisions = home.findChild(QWidget, "homeDecisions")
    activity = home.findChild(QWidget, "homeRecentChanges")
    changes_requested: list[bool] = []
    home.history_requested.connect(lambda: changes_requested.append(True))

    home.set_sections(("activity", "decisions", "jobs"))
    qtbot.waitUntil(
        lambda: (
            activity.isVisible()
            and decisions.isVisible()
            and activity.mapTo(home, activity.rect().topLeft()).y()
            < decisions.mapTo(home, decisions.rect().topLeft()).y()
        )
    )

    home.resize(1366, 768)
    qtbot.waitUntil(
        lambda: home._column_count == 2 and activity.isVisible() and decisions.isVisible()
    )
    assert activity.parentWidget() is home.findChild(QWidget, "homeContent")
    assert decisions.parentWidget() is activity.parentWidget()

    home.set_sections(tuple(HOME_SECTION_LABELS))
    # 0.8.59: one column keeps Your decisions too, above Recent activity.
    home.resize(740, 768)
    qtbot.waitUntil(
        lambda: (
            home._column_count == 1
            and activity.isVisible()
            and decisions.isVisible()
            and decisions.mapTo(home, decisions.rect().topLeft()).y()
            < activity.mapTo(home, activity.rect().topLeft()).y()
        )
    )
    home.resize(1366, 768)
    qtbot.waitUntil(
        lambda: home._column_count == 2 and activity.isVisible() and decisions.isVisible()
    )
    assert activity.parentWidget() is decisions.parentWidget()
    activity.findChild(QPushButton, "homeAllHistoryButton").click()
    assert changes_requested == [True]


def test_refresh_preserves_current_facts_until_the_next_read(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    now = datetime.now(UTC)
    home.set_overview(HomeOverview(LibraryStatusCounts(18, 3, 2, now), (), now))
    requested: list[bool] = []
    home.refresh_requested.connect(lambda: requested.append(True))

    home.findChild(QPushButton, "homeRefreshButton").click()

    assert requested == [True]
    assert "18 tracks" in home.status_label.text()


def test_home_opens_a_setting_by_its_key(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    opened: list[str] = []
    open_settings = window.navigation_controller.setup_open_settings

    def record(field: str) -> None:
        opened.append(field)
        open_settings(field)

    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", record)
    window.shell.home.destination_requested.emit("manifest")

    assert opened == ["library_manifest_check_schedule"]
    assert window.navigation.currentRow() == Workspace.SETTINGS
    assert window.settings_workspace.current_group() == "audio"


def test_home_sections_use_the_saved_order_and_keep_refresh_available(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1024, 768)
    home.show()
    home.set_sections(("activity", "jobs", "figures"))

    shown = tuple(
        name
        for name in ("homeRecentChanges", "homeRunningJobs", "homeLibraryFigures")
        if not home.findChild(QWidget, name).isHidden()
    )
    assert len(shown) == 3
    assert home.findChild(QWidget, "homeConfiguration").isHidden()
    assert home.findChild(QWidget, "homeQueues") is None
    qtbot.waitUntil(
        lambda: (
            home.findChild(QWidget, "homeRecentChanges").mapTo(home, home.rect().topLeft()).y()
            < home.findChild(QWidget, "homeRunningJobs").mapTo(home, home.rect().topLeft()).y()
        )
    )
    assert home.findChild(QPushButton, "homeRefreshButton").isVisibleTo(home)


def test_continue_on_home_opens_the_job_without_resuming_it(qtbot: Any) -> None:
    from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

    home = HomeWorkspace()
    qtbot.addWidget(home)
    continued: list[str] = []
    opened: list[str] = []

    def resume() -> bool:
        continued.append("scan")
        return True

    job = WindowJob(
        "scan",
        label="Scanning",
        controls=ITEM_LOOP,
        state="stopped",
        on_continue=resume,
        continue_ready=lambda: True,
    )
    home.local_job_requested.connect(lambda selected: opened.append(selected.key))
    home.set_local_job_controls((job,))
    button = home.findChild(QPushButton, "homeJobScanContinueButton")
    assert button.text() == "Continue…"
    button.click()
    assert opened == ["scan"]
    assert continued == []


def test_home_waits_for_facts_before_suggesting_first_run_actions(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.show()
    card = home.findChild(QWidget, "homeNextStepCard")

    assert "Reading" in home.status_label.text()
    assert not card.isVisibleTo(home)

    now = datetime.now(UTC)
    home.set_overview(HomeOverview(LibraryStatusCounts(0, 0, 0, None), (), now))

    assert card.isVisibleTo(home)
    assert home.next_step_title.text() == "Add your music folder"


def test_compact_configuration_keeps_warnings_and_can_show_every_row(qtbot: Any) -> None:
    # In a window with a 220 px rail beside Home, as in the application (0.8.61: Home's column
    # split depends on the room Home has, not only on the window's width).
    window = QWidget()
    qtbot.addWidget(window)
    row = QHBoxLayout(window)
    row.setContentsMargins(0, 0, 0, 0)
    rail = QWidget()
    rail.setFixedWidth(220)
    row.addWidget(rail)
    home = HomeWorkspace()
    row.addWidget(home, 1)
    window.resize(1366, 768)
    window.show()
    home.set_status_rows(
        (
            StatusRow("Writing", "Ready here", "Ready", "ok", destination="writer"),
            StatusRow("Assistant", "Available", "On", "ok", destination="assistant"),
            StatusRow("Updates", "An update is pending", "Needs you", "attention"),
        )
    )
    panel = home.findChild(QWidget, "homeConfiguration")
    show_all = panel.findChild(QPushButton, "homeShowAllConfigurationButton")
    assert show_all is not None and show_all.text() == "Show all 3"

    def listed() -> set[str]:
        # 0.8.59: needs are listed in the strip above the grouped checks.
        return {
            row.accessibleName().split(".", 1)[0]
            for name in ("homeConfigurationNeed", "homeConfigurationRow")
            for row in panel.findChildren(QWidget, name)
            if row.isVisibleTo(panel)
        }

    assert listed() == {"Writing", "Updates"}
    show_all.click()
    assert listed() == {"Writing", "Updates", "Assistant"}
    show_all.click()
    assert listed() == {"Writing", "Updates"}

    window.resize(1600, 1080)
    settings = panel.findChild(QPushButton, "homeConfigurationSettingsButton")
    assert settings.isVisibleTo(panel)
    # 0.8.59: three columns give the card under 640 px, so each
    # healthy group folds to its line; Show all opens them. 0.8.61: the card's column gets the
    # wide form's width only when the cards beside it keep 430 px each, which 1600 px is not.
    qtbot.waitUntil(lambda: listed() == {"Updates"}, timeout=3000)
    assert show_all.isVisibleTo(panel)
    show_all.click()
    assert listed() == {"Writing", "Updates", "Assistant"}
    opened: list[str] = []
    home.destination_requested.connect(opened.append)
    settings.click()
    assert opened == ["profile"]

    # 0.8.61: with room to spare the card's column takes the wide form's width (never a
    # squeezed one) and every check is listed on one line, the cards beside it still 430 px+.
    window.resize(2200, 1080)
    qtbot.waitUntil(lambda: not panel._narrow, timeout=3000)
    assert panel.width() >= panel.wide_width() - 2
    assert listed() == {"Writing", "Updates", "Assistant"}
    quality = home._section_widgets["quality"]
    assert quality.width() >= 430


def test_running_and_next_carries_the_running_summary(qtbot: Any) -> None:
    """0.8.59: the Waiting for you strip is gone; Running and next names the running job."""

    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.show()
    assert home.findChild(QLabel, "homeWaitingRunningSummary") is None
    home.set_running_jobs((RunningJob("Fingerprinting", "37% · about 4 min left"),))
    views = home.running_views()
    assert [(view.name, view.state) for view in views] == [("Fingerprinting", "running")]
    assert views[0].detail == "37% · about 4 min left"
    home.set_running_jobs(())
    assert home.running_views() == ()


def test_hidden_home_defers_creating_figure_widgets(qtbot: Any) -> None:
    from PySide6.QtWidgets import QStackedWidget

    from beatneat.ui.home_dashboard import FigureCard, LibraryFigures

    stack = QStackedWidget()
    qtbot.addWidget(stack)
    figures = LibraryFigures()
    other = QLabel("Library")
    stack.addWidget(figures)
    stack.addWidget(other)
    stack.setCurrentWidget(other)
    stack.show()
    figures.set_tracks(300_000, 0)
    assert not figures.findChildren(FigureCard)
    stack.setCurrentWidget(figures)
    # 0.8.60: built from the deferred layout timer after the show event.
    qtbot.waitUntil(lambda: len(figures.findChildren(FigureCard)) == 6)


def test_home_status_result_waits_until_home_is_visible(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.navigation_controller.go_to_workspace(Workspace.LIBRARY)
        shell = window.shell
        monkeypatch.setattr(shell, "_request_status", lambda **_kwargs: None)
        rendered: list[HomeRuntime] = []
        monkeypatch.setattr(
            shell.home, "set_runtime", lambda runtime, *_rest: rendered.append(runtime)
        )
        runtime = HomeRuntime(datetime.now(UTC), None, None, None, None, (), ())
        shell._on_status_read(
            f"home_status:{shell._status_epoch}", _StatusRead(runtime, None, None)
        )
        assert rendered == []
        window.navigation_controller.go_to_workspace(Workspace.HOME)
        assert rendered == [runtime]
    finally:
        window.close()
