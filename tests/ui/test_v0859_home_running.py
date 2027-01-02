"""0.8.59 Home's Running and next card: lanes.

Synthetic runs and window jobs only. The server's controls go to a stand-in for the automation
server; the closed window's paused run continues through ``operations.runs.resume`` in this
window's own automation service.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application.home_status import HomeRuntime, ScheduledCheck
from beatneat.automation.desktop_server import DesktopServer
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository, RunCard
from beatneat.ui.home_running import (
    DENSE_BELOW,
    LANES_FROM,
    ElidedLabel,
    JobView,
    RunBar,
    clock_text,
    count_line,
    day_words,
)
from beatneat.ui.home_workspace import HomeWorkspace, PipelineCounts
from beatneat.ui.journal_time import short_time_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_wiring import HOME_IDLE_POLL_MS, HOME_POLL_MS, HOME_RUN_POLL_MS
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

SERVER = "automation API server"
CURRENT = r"D:\Music\Artist\Album\04 A Song.flac"


def _card(run_id: str = "a" * 32, **fields: Any) -> RunCard:
    base = RunCard(
        run_id,
        "library.duplicates.reaudit.execute",
        "running",
        524,
        845,
        480.0,
        datetime.now(UTC).isoformat(),
        transport="http",
        steps_done=8,
        steps_total=13,
        name="Re-auditing past removals",
        unit="files",
        writes=True,
        can_pause=True,
        can_stop=True,
        can_cancel=True,
    )
    return replace(base, **fields)


def _runtime(
    runs: tuple[RunCard, ...] = (),
    *,
    writer: str | None = SERVER,
    scheduled: tuple[ScheduledCheck, ...] = (),
) -> HomeRuntime:
    now = datetime.now(UTC)
    return HomeRuntime(
        checked_at=now,
        writer=writer,
        writer_process_id=None,
        server_version="0.8.59",
        server_started_at=now,
        runs=runs,
        scheduled=scheduled,
    )


def _texts(widget: QWidget) -> list[str]:
    found: list[str] = []
    for label in widget.findChildren(QLabel):
        found.append(label.full_text() if isinstance(label, ElidedLabel) else label.text())
        found.append(label.accessibleName())
    for button in widget.findChildren(QPushButton):
        found.extend((button.text(), button.accessibleName(), button.toolTip()))
    return found


@pytest.fixture
def home(qtbot: Any) -> HomeWorkspace:
    workspace = HomeWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 1400)
    workspace.show()
    return workspace


def test_a_server_run_shows_its_plain_name_progress_current_file_and_pages(
    home: HomeWorkspace,
) -> None:
    home.set_runtime(_runtime((_card(),)), {"a" * 32: CURRENT})
    panel = home.running_panel
    card = panel.card(f"run:{'a' * 32}")
    assert card is not None and card.view.lane == "now"

    assert card.name_label.full_text() == "Re-auditing past removals"
    assert card.state_badge.word() == "Running"
    assert card.where_chip.word() == "Running on the background server"
    assert card.writes_chip.isVisibleTo(card) and card.property("writes") is True
    assert card.percent_label.text() == "62%"
    assert card.count_label.full_text().startswith("524 of 845 files done · 62% · about 8 min left")
    assert "done around" in card.count_label.full_text()
    assert card.current_label.full_text() == CURRENT
    assert card.current_label.property("typeStyle") == "mono"
    assert card.step_label.full_text().endswith("page 9 of 13")
    assert isinstance(card.bar, RunBar) and card.bar.steps() == 13
    # 0.8.61: Pause, Continue and Cancel (no Stop).
    buttons = (card.pause_button, card.continue_button, card.cancel_button)
    assert [button.text() for button in buttons] == ["Pause", "Continue", "Cancel…"]
    assert not hasattr(card, "stop_button")
    assert not card.continue_button.isEnabled()
    assert card.pause_button.isEnabled() and card.cancel_button.isEnabled()
    assert "Undo" in card.cancel_button.toolTip()  # it writes files
    # Plain names and units only: no operation id, and never "Restart".
    words = " ".join(_texts(panel))
    assert "library." not in words and "reaudit" not in words
    assert "Restart" not in words and "Resume" not in words
    # 0.8.59: Running and next carries the running summary (the Waiting for you strip is gone).
    assert home.findChild(QLabel, "homeWaitingRunningSummary") is None


def test_running_now_and_coming_up_sit_side_by_side_then_stack_then_go_dense(
    home: HomeWorkspace, qtbot: Any
) -> None:
    queued = _card(
        "b" * 32, status="queued", done=0, total=18, operation="x", name="Embedding covers"
    )
    home.set_runtime(_runtime((_card(), queued)))
    home.set_pipeline_counts(PipelineCounts(232, 0, 214, 0, 0, 18, identified=18))
    panel = home.running_panel
    qtbot.waitUntil(lambda: panel.width() >= LANES_FROM)

    now, coming, later = (panel.now_lane, panel.next_lane, panel.later_lane)
    tops = {lane.mapTo(panel, lane.rect().topLeft()).y() for lane in (now, coming, later)}
    assert len(tops) == 1
    assert now.x() < coming.x() < later.x()
    assert panel.card(f"run:{'b' * 32}").parentWidget() is coming
    assert panel.step_card.isHidden()
    assert home.first_step is None
    assert (
        "starts after re-auditing past removals"
        in panel.card(f"run:{'b' * 32}").count_label.full_text()
    )

    home.resize(820, 1400)
    # The layout settles over a few passes of the event loop; a busy machine can show an
    # in-between arrangement first, so wait for the settled one.
    qtbot.waitUntil(lambda: panel.stacked and not panel.dense)
    qtbot.waitUntil(lambda: now.y() < coming.y() < later.y())
    home.resize(560, 1400)
    qtbot.waitUntil(lambda: panel.dense)
    # Dense by Home's own width, even where another card holds Home's content wider.
    assert home.width() - 24 < DENSE_BELOW
    running = panel.card(f"run:{'a' * 32}")
    assert running.pause_button.text() == "" and running.pause_button.accessibleName() == (
        "Pause: Re-auditing past removals"
    )
    assert not running.current_label.isVisibleTo(panel)
    assert running.where_chip.text() == "" and running.where_chip.toolTip()
    assert panel.findChild(QPushButton, "homeRunActivityButton").text() == ""


def test_paused_runs_wait_in_running_now_with_continue_and_cancel(home: HomeWorkspace) -> None:
    closed = _card(
        "c" * 32,
        operation="library.tempo_key.batch.execute",
        status="paused",
        transport="desktop",
        done=3120,
        total=8600,
        estimated_seconds=None,
        steps_done=None,
        steps_total=None,
        name="Writing BPM and key tags",
        can_pause=False,
        can_stop=False,
        can_continue=True,
        can_cancel=True,
    )
    interrupted = replace(
        closed, run_id="d" * 32, status="interrupted", name="Checking the library", writes=False
    )
    home.set_runtime(_runtime((closed, interrupted)))
    panel = home.running_panel

    for key in (f"run:{'c' * 32}", f"run:{'d' * 32}"):
        card = panel.card(key)
        assert card is not None and card.view.lane == "now"
        assert card.state_badge.word() == "Paused"
        assert card.percent_label.text() == "36%"
        assert card.continue_button.isEnabled() and card.continue_button.text() == "Continue"
        assert card.continue_button.property("primary") is True
        # A paused run can be cancelled (it asks first); its progress is discarded.
        assert card.cancel_button.text() == "Cancel…" and card.cancel_button.isEnabled()
        assert "discard" in card.cancel_button.toolTip()
        assert not card.dismiss_button.isVisibleTo(card)
    closed_card = panel.card(f"run:{'c' * 32}")
    assert closed_card.where_chip.word() == "This computer"
    assert closed_card.count_label.full_text().startswith(
        "3,120 of 8,600 files done · 36% · 5,480 left"
    )
    assert "program closed" in panel.card(f"run:{'d' * 32}").count_label.full_text()
    assert panel.badges["paused"].word() == "2 paused"


def test_a_paused_window_job_shows_in_running_now_and_continue_opens_its_page(
    home: HomeWorkspace,
) -> None:
    opened: list[str] = []
    job: WindowJob[Any] = WindowJob(
        "fingerprint",
        label="Fingerprinting",
        controls=ITEM_LOOP,
        state="stopped",
        on_continue=lambda: True,
        continue_ready=lambda: True,
    )
    job.begin(3254)
    job.advance(1204, 3254)
    job.state = "stopped"
    home.local_job_requested.connect(lambda selected: opened.append(selected.key))
    home.set_local_job_controls((job,))

    card = home.running_panel.card("job:fingerprint")
    assert card is not None and card.view.lane == "now"
    button = home.findChild(QPushButton, "homeJobFingerprintContinueButton")
    assert button is card.continue_button and button.text() == "Continue…"
    assert card.count_label.full_text() == "1,204 of 3,254 files done · 37% · 2,050 left"
    assert card.state_badge.word() == "Paused"
    button.click()
    assert opened == ["fingerprint"]


def test_later_lists_the_schedule_with_the_deep_checkup_and_the_accuracy_report(
    home: HomeWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.8.61: a Wednesday at noon, which Home reads too. From the real clock, "the coming
    # Sunday" was next week's on a Sunday, and Home rightly showed its date ("Sun 6 Dec").
    now = local_moment(2026, 11, 25).astimezone(UTC)
    freeze_home_clock(monkeypatch, now)
    deep = local_moment(2026, 11, 29, 2)
    checks = (
        ScheduledCheck(
            "Intake check", now + timedelta(hours=3), "intake_settings", "Daily", "2 intake folders"
        ),
        ScheduledCheck("Deep check-up", deep, "deep_checkup", "Weekly", "reads only", "writer"),
        ScheduledCheck(
            "Library manifest check", deep + timedelta(hours=1), "manifest", "Weekly", "file hashes"
        ),
        ScheduledCheck(
            "Monthly accuracy report", deep + timedelta(days=3), "accuracy_report", "On the 1st"
        ),
        ScheduledCheck(
            "Application update check",
            deep + timedelta(days=4),
            "updates",
            "Daily",
            "",
            "this_computer",
        ),
    )
    opened: list[str] = []
    home.destination_requested.connect(opened.append)
    home.set_runtime(_runtime(scheduled=checks))
    lane = home.running_panel.later_lane

    rows = lane.findChildren(QWidget, "homeScheduleRow")
    names = [row.check.label for row in rows if row.isVisibleTo(lane)]
    assert names == [check.label for check in checks[:4]]
    deep_row = next(row for row in rows if row.check.label == "Deep check-up")
    # 0.8.59: the user's Windows short time format.
    assert deep_row.time_label.text() == short_time_text(deep)
    assert deep_row.day_label.text() == "Sunday"
    assert "Weekly · reads only · server" in deep_row.accessibleName()
    more = home.findChild(QPushButton, "homeRunLaterMoreButton")
    assert more.isVisibleTo(lane) and more.text().startswith("1 more: Application update check")
    more.click()
    assert (
        len([row for row in lane.findChildren(QWidget, "homeScheduleRow") if row.isVisibleTo(lane)])
        == 5
    )
    deep_row = next(
        row
        for row in lane.findChildren(QWidget, "homeScheduleRow")
        if row.check.label == "Deep check-up"
    )
    deep_row.findChild(QPushButton, "homeScheduleSettingsButton").click()
    assert opened == ["deep_checkup"]


def test_a_check_under_later_is_never_cut(home: HomeWorkspace, qtbot: Any) -> None:
    """0.9.9: beside the two other lanes, "Library mani…" was all that a row said."""

    now = datetime.now(UTC)
    check = ScheduledCheck(
        "Library manifest check", now + timedelta(days=2), "manifest", "Weekly", "file hashes"
    )
    panel = home.running_panel
    home.resize(1080, 760)
    home.show()
    home.set_runtime(_runtime(scheduled=(check,)))
    qtbot.waitUntil(lambda: panel._columns == 3 and bool(panel.width() < 1100), timeout=15_000)
    row = panel.later_lane.findChild(QWidget, "homeScheduleRow")
    for name, text in (
        ("homeScheduleName", "Library manifest check"),
        ("homeScheduleDetail", "Weekly · file hashes · server"),
    ):
        label = row.findChild(QLabel, name)
        qtbot.waitUntil(lambda shown=label: shown.width() < 200)  # the lane has its real width
        assert label.text() == text
        qtbot.waitUntil(lambda shown=label: shown.height() >= shown.heightForWidth(shown.width()))


def test_nothing_running_names_the_next_check_and_a_new_librarys_first_step(
    home: HomeWorkspace,
) -> None:
    soon = ScheduledCheck(
        "Intake check",
        datetime.now(UTC) + timedelta(hours=2, minutes=5),
        "intake_settings",
        "Daily",
        "2 intake folders",
    )
    home.set_runtime(_runtime(scheduled=(soon,), writer=None))
    home.set_pipeline_counts(PipelineCounts(18, 0, 0, 37, 4, 18))
    panel = home.running_panel

    assert home.jobs_empty is panel.calm and panel.calm.isVisibleTo(home)
    assert "the background server is not running" in panel.calm_detail.full_text()
    assert "Inbox check" in panel.soon_title.full_text()
    assert clock_text(soon.at) in panel.soon_title.full_text()
    assert "waits for the background server" in panel.soon_title.toolTip()
    assert "2 intake folders" in panel.soon_title.toolTip()
    assert panel.badges["idle"].isVisibleTo(panel)
    assert panel.server_label.full_text().startswith("Background server not running")
    assert panel.step_card.isHidden()  # Your decisions has Start review
    home.set_pipeline_counts(PipelineCounts(0, 0, 0, 0, 0, 1))
    assert panel.step_card.isVisibleTo(home)
    assert panel.step_button.text() == "Scan now"
    assert panel.step_button.property("kind") == "primary"
    asked: list[str] = []
    home.next_step_requested.connect(asked.append)
    panel.step_button.click()
    assert asked == ["scan"]


def test_scheduled_check_shows_one_clock_even_when_due_now(home: HomeWorkspace) -> None:
    soon = ScheduledCheck("Application update check", datetime.now(UTC), "application_settings")
    home.set_runtime(_runtime(scheduled=(soon,), writer=None))
    panel = home.running_panel
    assert panel.soon_title.full_text().count(clock_text(soon.at)) == 1
    assert panel.soon.findChild(QLabel, "homeRunSoonDetail") is None


def test_the_card_has_no_grey_band(home: HomeWorkspace) -> None:
    home.set_runtime(
        _runtime(
            (_card(),),
            scheduled=(ScheduledCheck("Intake check", datetime.now(UTC), "intake_settings"),),
        )
    )
    panel = home.running_panel
    for widget in panel.findChildren(QWidget):
        if isinstance(widget, QPushButton) or widget.objectName() in {"homePanelHeading", ""}:
            continue
        if type(widget).__name__ in {"QScrollBar", "QFocusFrame"}:
            continue
        assert widget.property("homeRun") is True, (type(widget).__name__, widget.objectName())


def test_count_and_time_words() -> None:
    view = JobView("run:x", "Embedding covers", "queued", total=18, unit="albums")
    assert count_line(view) == "18 albums"
    paused = JobView("run:y", "Fingerprinting", "paused", done=1204, total=3254)
    assert count_line(paused) == "1,204 of 3,254 files done · 37% · 2,050 left"
    # 0.8.61: while it runs without an estimate yet, and while it counts.
    running = JobView("run:z", "Fingerprinting", "running", done=10, total=3254)
    assert count_line(running) == "10 of 3,254 files done · 0% · Working out the time"
    counting = JobView("run:w", "Scanning", "running", done=12)
    assert count_line(counting) == "Counting… 12 files so far"
    now = datetime(2026, 11, 26, 14, 27).astimezone()
    assert day_words(now.replace(hour=20), now) == "Tonight"
    assert day_words(now + timedelta(days=1, hours=-11), now) == "Tonight"
    assert day_words(now + timedelta(days=1), now) == "Tomorrow"
    assert re.fullmatch(
        r"[A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2}", day_words(now + timedelta(days=10), now)
    )


def test_on_a_sunday_the_weekly_deep_checkup_reads_today_until_it_has_run(
    tmp_path: Path,
) -> None:
    """0.8.61: Home's schedule on the deep check-up's own day. Before its hour it runs today;
    once its hour has passed the next one is a week away, shown by its date ("Sunday" alone
    would read as today)."""

    from beatneat.application.home_status import _scheduled
    from beatneat.config import UserSettings

    settings = UserSettings(library_checkup_deep_schedule="02:00")
    early = local_moment(2026, 11, 29, 1)  # a Sunday
    deep = next(
        check
        for check in _scheduled(settings, tmp_path, early.astimezone(UTC), None)
        if check.label == "Deep check-up"
    )
    assert deep.at == local_moment(2026, 11, 29, 2)
    assert day_words(deep.at, early) == "Today"
    evening = local_moment(2026, 11, 29, 23, 59)
    assert day_words(evening, evening) == "Tonight"
    week_on = day_words(local_moment(2026, 12, 6, 2), local_moment(2026, 11, 29, 3))
    assert re.fullmatch(r"[A-Z][a-z]{2} 6 [A-Z][a-z]{2}", week_on), week_on


# -- the window: controls, Continue and polling --------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    main = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(main)
    main.show()
    main.navigation.setCurrentRow(Workspace.HOME)
    return main


class _Server(DesktopServer):
    """A stand-in for the automation server holding the writer lease (no network)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def control(self, run_id: str, action: str, **_options: Any) -> dict[str, Any]:
        self.calls.append((f"operations.runs.{action}", run_id))
        return {"run_id": run_id, "status": "running"}

    def resume(self, run_id: str, arguments: Any) -> dict[str, Any]:
        self.calls.append(("resume", run_id))
        return {"run_id": run_id, "status": "completed", "progress": {"done": 8, "total": 8}}

    def get(self, run_id: str, **_options: Any) -> dict[str, Any]:
        return {"run_id": run_id, "status": "completed", "progress": {"done": 8, "total": 8}}


class _ReadOnly:
    def derived_writes_allowed(self) -> bool:
        return False


def test_server_runs_get_pause_stop_and_continue_on_the_automation_server(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _Server()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: _ReadOnly())
    monkeypatch.setattr(window.writer_lease_controller, "connect_tool_server", lambda **_: server)
    # The stand-in runs are not in the database: keep them on Home between the controls.
    qtbot.waitUntil(lambda: window.home_workspace._home_runtime is not None, timeout=30_000)
    qtbot.waitUntil(lambda: not window.shell._status_runner.busy, timeout=30_000)
    monkeypatch.setattr(window.shell, "_request_status", lambda **_: None)
    running = _card()
    paused = _card("e" * 32, status="paused", can_pause=False, can_stop=False, can_continue=True)
    home = window.home_workspace
    home.set_runtime(_runtime((running, paused)))
    panel = home.running_panel

    panel.card(f"run:{'a' * 32}").pause_button.click()
    qtbot.waitUntil(lambda: ("operations.runs.pause", "a" * 32) in server.calls)
    qtbot.waitUntil(lambda: not window.shell.run_controls.busy)
    # 0.8.61: Cancel asks first; "Keep it" sends nothing, "Cancel the job" sends the cancel.
    from beatneat.ui.job_choices import answer_with

    with answer_with(cancel=False) as asked:
        panel.card(f"run:{'a' * 32}").cancel_button.click()
    assert asked and "discarded" in asked[0].text and "Undo" in asked[0].detail
    assert ("operations.runs.cancel", "a" * 32) not in server.calls
    with answer_with(cancel=True):
        panel.card(f"run:{'a' * 32}").cancel_button.click()
    qtbot.waitUntil(lambda: ("operations.runs.cancel", "a" * 32) in server.calls)
    qtbot.waitUntil(lambda: not window.shell.run_controls.busy)
    panel.card(f"run:{'e' * 32}").continue_button.click()
    qtbot.waitUntil(lambda: ("resume", "e" * 32) in server.calls)


def test_a_paused_run_of_a_closed_window_continues_through_operations_runs_resume(
    window: MainWindow, qtbot: Any
) -> None:
    """The coordinator's case: a run paused in a window that was closed since (no window job
    follows it) is listed on Home with Continue, which resumes it through the existing run
    operation in this window's automation service."""

    run_id = uuid4().hex
    factory = window._session_factory
    with factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=run_id,
            operation="library.checkup.run",
            lane=None,
            status="running",
            transport="desktop",
            arguments={},
            items=(),
            owner=None,
            owner_process_id=None,
            progress={"done": 1, "total": 4},
        )
        repository.update(run_id, status="paused", stop_reason="paused")
    window.shell._request_status()
    qtbot.waitUntil(lambda: window.home_workspace.run_card(run_id) is not None, timeout=30_000)
    card = window.home_workspace.running_panel.card(f"run:{run_id}")
    assert card is not None and card.state_badge.word() == "Paused"
    assert card.continue_button.isEnabled()

    card.continue_button.click()

    def status() -> str:
        with factory() as session:
            row = OperationRunRepository(session.connection()).get(run_id)
            return "" if row is None else row.status

    qtbot.waitUntil(lambda: status() == "completed", timeout=60_000)
    window.shell._request_status()
    qtbot.waitUntil(lambda: window.home_workspace.run_card(run_id) is None, timeout=30_000)


def test_home_polls_rarely_when_idle_and_often_while_work_runs(
    window: MainWindow, qtbot: Any
) -> None:
    shell = window.shell
    shell.follow_window()
    assert shell._home_timer.interval() == HOME_IDLE_POLL_MS

    window.scan_controller.job.thread = object()  # type: ignore[assignment]
    try:
        shell.follow_window()
        assert shell._home_timer.interval() == HOME_POLL_MS
    finally:
        window.scan_controller.job.thread = None
    shell.follow_window()
    assert shell._home_timer.interval() == HOME_IDLE_POLL_MS

    run_id = uuid4().hex
    with window._session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation="library.manifest.check",
            lane=None,
            status="running",
            transport="http",
            arguments={},
            items=(),
            owner=None,
            owner_process_id=None,
            progress={"done": 3, "total": 12},
        )
    shell._request_status()
    qtbot.waitUntil(lambda: shell._runtime_timer.interval() == HOME_RUN_POLL_MS, timeout=30_000)
    with window._session_factory.begin() as session:
        OperationRunRepository(session.connection()).update(
            run_id, status="completed", finished_at=datetime.now(UTC).isoformat()
        )
    shell._request_status()
    qtbot.waitUntil(
        lambda: (
            shell._runtime_timer.interval()
            == window._user_settings.home_system_refresh_seconds * 1_000
        ),
        timeout=30_000,
    )


def test_a_card_that_stays_survives_when_the_list_changes(home: HomeWorkspace, qtbot: Any) -> None:
    from PySide6.QtWidgets import QApplication

    home.set_runtime(_runtime((_card(),)))
    first = home.running_panel.card(f"run:{'a' * 32}")
    queued = _card("f" * 32, status="queued", done=0, total=4)
    home.set_runtime(_runtime((queued, _card())))
    QApplication.sendPostedEvents(None, 0)  # deferred deletes run here
    QApplication.processEvents()

    assert home.running_panel.card(f"run:{'a' * 32}") is first
    assert first.isVisibleTo(home.running_panel) and first.name_label.full_text()
    home.set_runtime(_runtime((queued,)))
    QApplication.sendPostedEvents(None, 0)
    assert home.running_panel.card(f"run:{'a' * 32}") is None
    assert home.running_panel.card(f"run:{'f' * 32}") is not None
