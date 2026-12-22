"""0.8.64 review: the start-up window's early read, its hand-over, the update wait, the Cancel
message, the cached choices, the bar and a narrow screen.

Offscreen Qt; synthetic databases, plans and reservations in a temporary folder.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QProgressDialog, QPushButton

from beatneat import __main__ as entry
from beatneat.application import startup_admission, update_bootstrap
from beatneat.application.database_compaction import DatabaseCompactionService
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.application.startup_admission import StartupAdmission
from beatneat.application.startup_progress import StartupEvent, StartupStep, observe_startup
from beatneat.application.startup_restore import apply_pending_restore_at_startup
from beatneat.application.startup_timings import StartupTimings, save_screen_hint
from beatneat.application.upgrade_reservation import API_SERVER_KIND, UpgradeReservationStore
from beatneat.config import UserSettings
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.installation_guard import InstallationChangedError
from beatneat.ui import startup_launch, startup_screen
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.startup_launch import load_application_icon, read_startup_view
from beatneat.ui.startup_screen import (
    StartupDialog,
    StartupPresenter,
    StartupView,
    StatusLabel,
)


def _run_events_for(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _events_until(done: Callable[[], bool], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        _run_events_for(20)
    assert done()


def _view(mode: str, **options: object) -> StartupView:
    return StartupView(mode, "light", "medium", None, **options)  # type: ignore[arg-type]


def _presenter(**options: object) -> StartupPresenter:
    return StartupPresenter(load_application_icon(), **options)  # type: ignore[arg-type]


def _shown(presenter: StartupPresenter) -> StartupDialog:
    dialog = presenter.dialog
    assert dialog is not None and dialog.isVisible()
    return dialog


def _save_settings(database: Path, **values: str) -> None:
    engine = create_database(database)
    try:
        with create_session_factory(engine).begin() as session:
            UserSettingsRepository(session).save(UserSettings(**values))  # type: ignore[arg-type]
    finally:
        engine.dispose()


def _schedule(kind: str, database: Path, data_dir: Path) -> Path:
    if kind == "compaction":
        compaction = DatabaseCompactionService(database, data_dir)
        compaction.schedule()
        return compaction.plan_path
    backup = data_dir / "backup.sqlite3"
    create_database(backup).dispose()
    maintenance = DatabaseMaintenanceService(database, data_dir)
    maintenance.schedule_restore(backup)
    return maintenance.pending_plan_path


def _new_threads(before: set[threading.Thread], name: str) -> list[threading.Thread]:
    return [
        thread
        for thread in threading.enumerate()
        if thread not in before and thread.name == name and thread.is_alive()
    ]


# ---- 1. a scheduled restore or compaction is never held up: nothing opens the database first ---


@pytest.mark.parametrize("kind", ["restore", "compaction"])
def test_a_scheduled_replacement_keeps_the_early_read_out_of_the_database(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    database = tmp_path / "inventory.sqlite3"
    _save_settings(database, startup_screen="always")
    plan = _schedule(kind, database, tmp_path)
    opened_by: list[str] = []
    connect = sqlite_library.connect

    def recording_connect(*arguments: object, **options: object) -> object:
        opened_by.append(threading.current_thread().name)
        return connect(*arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(sqlite_library, "connect", recording_connect)
    presenter = _presenter(delay_ms=60_000)
    order: list[str] = []

    def read_view() -> StartupView:
        order.append("choices")
        return _view("always", confirmed=False)

    def work(_check: Callable[[], None]) -> object:
        order.append("work")
        assert opened_by == []  # T1015c: nothing opened the database before the work
        return apply_pending_restore_at_startup(database, tmp_path)

    before = set(threading.enumerate())
    try:
        presenter.read_view_in_background(partial(read_startup_view, tmp_path, database, tmp_path))
        _events_until(lambda: not _new_threads(before, "startup-preferences"))
        _run_events_for(20)
        early = presenter.view
        assert early is not None and not early.confirmed
        step = StartupStep.RESTORE if kind == "restore" else StartupStep.COMPACTION
        assert step not in early.not_needed
        # The save above wrote the copy of the choices beside the database: Always shows.
        assert early.mode == "always" and presenter.dialog is not None
        outcome = presenter.run(work, read_view)
        _events_until(lambda: presenter.dialog is not None)
    finally:
        presenter.handoff()
    assert order == ["choices", "work"]
    phase = outcome.compaction if kind == "compaction" else outcome  # type: ignore[attr-defined]
    assert phase is not None and phase.status == "applied", phase.message()
    assert not plan.exists()


# ---- 2. after the hand-over, the settings read changes nothing and ends -----------------------


def test_a_settings_read_that_ends_after_the_hand_over_changes_nothing(
    qapp: QApplication,
) -> None:
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(_view("never"))
    reading = threading.Event()
    release = threading.Event()
    before = set(threading.enumerate())

    def read() -> StartupView:
        reading.set()
        release.wait(5)
        return _view("always")

    presenter.read_view_in_background(read)
    assert reading.wait(2)
    threading.Timer(0.2, release.set).start()
    presenter.handoff()
    _events_until(lambda: not _new_threads(before, "startup-preferences"))
    _run_events_for(50)
    assert presenter.dialog is None


# ---- 3. Close on the update wait at launch is a clean exit; its check ends with it -----------


def _click_close_when_shown(clicked: list[bool]) -> QTimer:
    def click() -> None:
        if clicked:
            return
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QProgressDialog) and widget.isVisible():
                button = next(b for b in widget.findChildren(QPushButton) if b.text() == "Close")
                clicked.append(True)
                button.click()
                return

    timer = QTimer()
    timer.timeout.connect(click)
    timer.start(10)
    return timer


def test_closing_the_update_wait_at_launch_exits_cleanly(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = UpgradeReservationStore(tmp_path)
    reservation = store.publish("synthetic holder", kind=API_SERVER_KIND)
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    clicked: list[bool] = []
    timer = _click_close_when_shown(clicked)
    try:
        result = entry.main([], early_window=True)
    finally:
        timer.stop()
    assert clicked == [True]
    assert store.current() == reservation
    assert not (tmp_path / "inventory.sqlite3").exists()
    assert result == 0


def test_a_changed_installation_after_the_update_wait_is_a_failed_start(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = UpgradeReservationStore(tmp_path)
    reservation = store.publish("synthetic installer", kind=API_SERVER_KIND)
    warnings: list[str] = []

    def changed() -> None:
        store.clear(reservation)
        raise InstallationChangedError()

    monkeypatch.setattr(update_bootstrap, "check_published_installation", changed)
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, _text, *_rest: warnings.append(title)
    )
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    store_pending = UpgradeReservationStore.pending
    # The wait finds the marker gone at once (no two-second pause), then verifies.
    monkeypatch.setattr(
        UpgradeReservationStore,
        "pending",
        lambda self: (
            False
            if threading.current_thread().name == "mp3-cleaner-update-wait"
            else store_pending(self)
        ),
    )
    with pytest.raises(InstallationChangedError):
        update_bootstrap.prepare_launch([])
    assert warnings == ["Restart BeatNeat"]


# ---- 4. a finished update wait keeps its row ---------------------------------------------------


def test_an_update_waited_for_keeps_its_done_row_and_time(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.05)
    answers = iter((True, False, False))
    admission = StartupAdmission(lambda: next(answers, False), lambda: True)
    presenter = _presenter(delay_ms=60_000)
    view = _view("always")
    presenter.preferences_ready(view)
    try:
        assert presenter.run(lambda _check: 7, lambda: view, admission=admission) == 7
        _run_events_for(50)
        update = {event.step: event for event in presenter.events}[StartupStep.UPDATE]
        assert update.state == "done" and update.elapsed > 0
        row = _shown(presenter).rows[StartupStep.UPDATE]
        assert row.status.text() == "Done"
        assert row.elapsed.text().endswith(" s")
    finally:
        presenter.handoff()


def test_an_update_that_arrives_during_the_start_keeps_its_done_row(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.05)
    # The first check finds no update; the one before the database opens finds one, which ends.
    answers = iter((False, False, True, True, False, False))
    admission = StartupAdmission(lambda: next(answers, False), lambda: True)
    presenter = _presenter(delay_ms=60_000)
    view = _view("always")
    presenter.preferences_ready(view)

    def work(check: Callable[[], None]) -> int:
        check()
        return 7

    try:
        assert presenter.run(work, lambda: view, admission=admission) == 7
        _run_events_for(50)
        update = {event.step: event for event in presenter.events}[StartupStep.UPDATE]
        assert update.state == "done"
        assert _shown(presenter).rows[StartupStep.UPDATE].status.text() == "Done"
    finally:
        presenter.handoff()


# ---- 6. the Cancel message is true once something was changed --------------------------------


@pytest.mark.parametrize(
    ("before", "changed"),
    [
        ([StartupEvent(StartupStep.FOLDERS, "working", 0.0)], False),
        (
            [
                StartupEvent(StartupStep.RESTORE, "done", 1.0),
                StartupEvent(StartupStep.RECOVERY, "working", 0.1),
            ],
            True,
        ),
        (
            [
                StartupEvent(StartupStep.MIGRATIONS, "done", 2.0),
                StartupEvent(StartupStep.SETTINGS, "working", 0.0),
            ],
            True,
        ),
        ([StartupEvent(StartupStep.RECOVERY, "working", 0.1, 0, 4)], True),
    ],
)
def test_the_stop_message_says_what_the_start_has_changed(
    qapp: QApplication, before: list[StartupEvent], changed: bool
) -> None:
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(_view("always"))
    try:
        for event in before:
            presenter.report(event)
        dialog = _shown(presenter)
        dialog.cancel_button.click()
        assert presenter.cancelled
        message = dialog.message.text()
        if changed:
            assert "nothing has been changed" not in message
            assert "kept" in message
        else:
            assert message == "Stopping… nothing has been changed."
    finally:
        presenter.handoff()


# ---- 7. the copy of the choices decides at once; the saved choice reconciles ------------------


@pytest.fixture
def launch_sandbox(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, threading.Event]:
    database = tmp_path / "inventory.sqlite3"
    release = threading.Event()
    real_read = startup_launch.read_startup_view

    def slow_read(*paths: Path) -> StartupView:
        release.wait(5)
        return real_read(*paths)

    monkeypatch.setattr(startup_launch, "read_startup_view", slow_read)
    monkeypatch.setattr(startup_launch, "platform_database_path", lambda: database)
    monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    return database, release


@pytest.mark.parametrize(("cached", "saved"), [("always", "never"), ("never", "always")])
def test_the_copy_decides_at_once_and_the_saved_choice_reconciles(
    qapp: QApplication,
    tmp_path: Path,
    launch_sandbox: tuple[Path, threading.Event],
    cached: str,
    saved: str,
) -> None:
    database, release = launch_sandbox
    _save_settings(database, startup_screen=saved)
    # Deliberately install a copy that disagrees with the database.
    save_screen_hint(tmp_path, cached, "light", "medium", force=True)
    early = startup_launch.begin_desktop_start([], installation_seconds=0.01)
    assert early is not None
    presenter = early.presenter
    try:
        QApplication.processEvents()
        # T1015c: the copy beside the database decides at once (the database is not read).
        assert (presenter.dialog is not None) == (cached == "always")
        # A slow look at the timings changes nothing.
        _run_events_for(300)
        assert (presenter.dialog is not None) == (cached == "always")
        release.set()
        _run_events_for(100)
        assert presenter.view is not None and presenter.view.mode == cached
        # Once the database is open, the saved choice decides.
        presenter.use_saved_choices(saved, "light", "medium")
        _run_events_for(50)
        assert presenter.view is not None and presenter.view.confirmed
        assert presenter.view.mode == saved
        if saved == "never":
            assert presenter.dialog is None  # the saved Never hides what the copy showed
        else:
            _shown(presenter)
    finally:
        release.set()
        early.close()
        startup_launch.take_early_start()


# ---- 8. the bar, and steps forecast "Not needed" ----------------------------------------------


def test_the_bar_counts_steps_while_work_ahead_has_no_usual_time(
    qapp: QApplication, tmp_path: Path
) -> None:
    timings = StartupTimings(tmp_path / "timings.json", 100, {"INSTALLATION": (100, 0.1)})
    presenter = _presenter(launched_at=time.monotonic() - 3.0)
    presenter.preferences_ready(StartupView("always", "light", "medium", timings))
    try:
        presenter.report(StartupEvent(StartupStep.INSTALLATION, "done", 0.1))
        presenter.report(StartupEvent(StartupStep.PROGRAM, "working", 0.1, 0, 6))
        dialog = _shown(presenter)
        assert dialog.overall.maximum() == len(StartupStep)
        assert dialog.overall.value() == 1
        assert dialog.count_label.text() == f"1 of {len(StartupStep)} steps"
    finally:
        presenter.handoff()


def test_steps_forecast_not_needed_stay_settled_through_their_quick_checks(
    qapp: QApplication, tmp_path: Path
) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    forecast = read_startup_view(tmp_path, database, tmp_path).not_needed
    assert {StartupStep.RESTORE, StartupStep.COMPACTION} <= forecast
    # T1015c: the database is not read before it opens; its updates decide when they run.
    assert StartupStep.MIGRATIONS not in forecast
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(_view("always", not_needed=forecast))
    dialog = _shown(presenter)
    seen: list[tuple[StartupStep, str, str]] = []

    def report(event: StartupEvent) -> None:
        presenter.report(event)
        status = dialog.rows[event.step].status.text()
        seen.append((event.step, status, dialog.count_label.text()))

    try:
        with observe_startup(report):
            apply_pending_restore_at_startup(database, tmp_path)
    finally:
        presenter.handoff()
    assert [step for step, status, _ in seen if step in forecast and status != "Not needed"] == []
    running = len(StartupStep) - len(forecast)
    totals = {re.match(r"\d+ of (\d+) steps", count).group(1) for _, _, count in seen}  # type: ignore[union-attr]
    assert totals == {str(running)}


def test_a_step_forecast_not_needed_that_runs_after_all_shows_as_running(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_screen, "_NO_OP_GRACE_SECONDS", 0.05)
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(_view("always", not_needed=frozenset({StartupStep.MIGRATIONS})))
    try:
        dialog = _shown(presenter)
        status = dialog.rows[StartupStep.MIGRATIONS].status
        presenter.report(StartupEvent(StartupStep.MIGRATIONS, "working", 0.0))
        assert status.text() == "Not needed"
        _events_until(lambda: status.text().startswith("Working"), seconds=2.0)
        presenter.report(StartupEvent(StartupStep.MIGRATIONS, "working", 0.5, 1, 4))
        assert status.text().startswith("Working · 25%")
        presenter.report(StartupEvent(StartupStep.MIGRATIONS, "done", 1.0))
        assert status.text() == "Done"
    finally:
        presenter.handoff()


# ---- 9. a narrow screen ------------------------------------------------------------------------


@pytest.mark.parametrize("width", [400, 533])
@pytest.mark.parametrize("size", ["medium", "large"])
def test_the_window_fits_a_narrow_screen_without_cutting_text(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, width: int, size: str
) -> None:
    # Match begin_desktop_start even when this is the process's first window.
    register_bundled_fonts()
    monkeypatch.setattr(StartupDialog, "_available_width", lambda _self: width)
    monkeypatch.setattr(StartupDialog, "_available_height", lambda _self: 1040)
    dialog = StartupDialog(load_application_icon(), StartupView("always", "light", size, None))
    try:
        dialog.show()
        dialog.update_progress(StartupEvent(StartupStep.RECOVERY, "working", 3.2, 3, 8))
        dialog.update_progress(StartupEvent(StartupStep.FOLDERS, "done", 0.5))
        QApplication.processEvents()
        assert dialog.frameGeometry().width() <= width
        for label in dialog.findChildren(QLabel):
            if label.isVisible() and not label.wordWrap() and label.text():
                # 0.8.65: a row's status keeps its whole text and paints what fits.
                text = label.shown_text() if isinstance(label, StatusLabel) else label.text()
                shown = label.fontMetrics().horizontalAdvance(text)
                assert shown <= label.contentsRect().width() + 1, text
    finally:
        dialog.handoff()
