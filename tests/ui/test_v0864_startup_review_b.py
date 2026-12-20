"""0.8.64 review, second round: a locked settings database, nothing waits on the GUI thread, the
update wait, the bar and the labels. (T1015c: the early read of the settings is gone, and with it
the tests of its turns with a restore or compaction; nothing opens the database before them.)

Offscreen Qt; synthetic databases, plans and reservations in a temporary folder. The network path
is a stub: no share is contacted.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from beatneat import __main__ as entry
from beatneat.application import startup_admission, update_bootstrap
from beatneat.application.database_compaction import DatabaseCompactionService
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.application.startup_admission import StartupAdmission
from beatneat.application.startup_forecast import RESTORE_PLAN_NAME
from beatneat.application.startup_progress import StartupCancelled, StartupEvent, StartupStep
from beatneat.application.startup_timings import StartupTimings, save_screen_hint
from beatneat.application.upgrade_reservation import API_SERVER_KIND, UpgradeReservationStore
from beatneat.config import AppPaths
from beatneat.db import saved_settings, sqlite_library
from beatneat.db.engine import create_database
from beatneat.ui import app as desktop
from beatneat.ui import startup_launch, startup_screen
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.startup_launch import EarlyStart, load_application_icon
from beatneat.ui.startup_screen import StartupDialog, StartupPresenter, StartupView


def _run_events_for(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _events_until(done: Callable[[], bool], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        _run_events_for(20)
    assert done()


def _view(mode: str) -> StartupView:
    return StartupView(mode, "light", "medium", None)


def _presenter(**options: Any) -> StartupPresenter:
    return StartupPresenter(load_application_icon(), **options)


def _visible(presenter: StartupPresenter) -> bool:
    return presenter.dialog is not None and presenter.dialog.isVisible()


def _alive(before: set[threading.Thread], name: str) -> list[threading.Thread]:
    return [
        thread
        for thread in threading.enumerate()
        if thread not in before and thread.name == name and thread.is_alive()
    ]


def _minimal_settings(path: Path, mode: str) -> None:
    with closing(sqlite_library.connect(path)) as connection:
        connection.execute("CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT)")
        connection.execute("CREATE TABLE alembic_version(version_num TEXT)")
        connection.execute(
            "INSERT INTO app_settings VALUES (?, ?)",
            (saved_settings.USER_SETTINGS_KEY, json.dumps({"startup_screen": mode})),
        )
        connection.commit()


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


@pytest.fixture
def launch_at(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], EarlyStart]]:
    """``begin_desktop_start`` in a sandbox (the data and cache folders are ``tmp_path``)."""

    database = tmp_path / "inventory.sqlite3"
    monkeypatch.setattr(startup_launch, "platform_database_path", lambda: database)
    monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    started: list[EarlyStart] = []

    def start() -> EarlyStart:
        early = startup_launch.begin_desktop_start([], installation_seconds=0.01)
        assert early is not None
        started.append(early)
        return early

    yield start
    for early in started:
        early.close()
    startup_launch.take_early_start()


# ---- the database is not opened before the restore and the compaction ------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows network (UNC) path")
@pytest.mark.parametrize("plan_there", [True, False])
def test_a_network_database_is_never_opened_before_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plan_there: bool
) -> None:
    remote = Path(r"\\synthetic.invalid\share\inventory.sqlite3")
    local = tmp_path / "fixture.sqlite3"
    _minimal_settings(local, "never")
    if plan_there:
        (tmp_path / RESTORE_PLAN_NAME).write_text("{}", encoding="utf-8")
    opens: list[str] = []
    real_stat = Path.stat

    def stat(path: Path, *arguments: Any, **options: Any) -> Any:
        return real_stat(local if path == remote else path, *arguments, **options)

    def connect(target: str, **options: Any) -> Any:
        opens.append(target)
        raise AssertionError("the start-up window opened the database")

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(sqlite_library, "connect", connect)
    view = startup_launch.read_startup_view(tmp_path, remote, tmp_path)
    assert opens == []
    assert not view.confirmed and view.mode == "slow"  # no copy of the choices: the default
    assert (StartupStep.RESTORE in view.not_needed) is not plan_there


# ---- a locked settings database ---------------------------------------------------------------


@pytest.mark.parametrize("mode", ["always", "never"])
def test_a_locked_settings_database_follows_the_cached_choice(
    tmp_path: Path, launch_at: Callable[[], EarlyStart], mode: str
) -> None:
    database = tmp_path / "inventory.sqlite3"
    _minimal_settings(database, mode)
    save_screen_hint(tmp_path, mode, "light", "medium")
    lock = sqlite_library.connect(database)
    lock.execute("BEGIN EXCLUSIVE")
    before = set(threading.enumerate())
    try:
        presenter = launch_at().presenter
        _run_events_for(800)
        shown_in_time = _visible(presenter)
        # T1015c: the database is not read before it opens; the copy of the choices decides.
        _events_until(lambda: not _alive(before, "startup-preferences"), seconds=8)
        _run_events_for(50)
        shown_after = _visible(presenter)
        view = presenter.view
    finally:
        lock.rollback()
        lock.close()
    assert view is not None and view.mode == mode and not view.confirmed
    assert (shown_in_time, shown_after) == ((True, True) if mode == "always" else (False, False))


def test_a_locked_settings_database_without_a_cached_choice_uses_the_default(
    tmp_path: Path, launch_at: Callable[[], EarlyStart]
) -> None:
    database = tmp_path / "inventory.sqlite3"
    _minimal_settings(database, "never")
    lock = sqlite_library.connect(database)
    lock.execute("BEGIN EXCLUSIVE")
    before = set(threading.enumerate())
    try:
        presenter = launch_at().presenter
        _events_until(lambda: not _alive(before, "startup-preferences"), seconds=8)
        _run_events_for(50)
        view = presenter.view
    finally:
        lock.rollback()
        lock.close()
    assert view is not None and view.mode == "slow" and not view.confirmed


def test_the_cached_choice_does_not_look_at_the_database_on_the_gui_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launch_at: Callable[[], EarlyStart]
) -> None:
    database = tmp_path / "inventory.sqlite3"
    _minimal_settings(database, "always")
    save_screen_hint(tmp_path, "always", "light", "medium")
    gui = threading.get_ident()
    looked: list[str] = []
    real_stat = Path.stat

    def stat(path: Path, *arguments: Any, **options: Any) -> Any:
        if path == database and threading.get_ident() == gui:
            looked.append(str(path))
        return real_stat(path, *arguments, **options)

    monkeypatch.setattr(Path, "stat", stat)
    launch_at()
    assert looked == []


# ---- nothing waits on the GUI thread ----------------------------------------------------------


def test_the_hand_over_does_not_wait_for_the_settings_read(qapp: QApplication) -> None:
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(_view("always"))
    reading = threading.Event()
    release = threading.Event()
    before = set(threading.enumerate())

    def read() -> StartupView:
        reading.set()
        release.wait(5)
        return _view("always")

    presenter.read_view_in_background(read)
    assert reading.wait(2)
    started = time.monotonic()
    try:
        presenter.handoff()
        assert time.monotonic() - started < 0.3
        assert not _visible(presenter)
    finally:
        release.set()
    _events_until(lambda: not _alive(before, "startup-preferences"))
    _run_events_for(50)
    assert not _visible(presenter)  # its late result changed nothing


def test_closing_the_update_wait_returns_at_once_and_ignores_the_check(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checking = threading.Event()
    release = threading.Event()
    closed_at: list[float] = []
    monkeypatch.setattr(UpgradeReservationStore, "pending", lambda _self: False)

    def check() -> None:
        checking.set()
        release.wait(5)
        raise update_bootstrap.InstallationChangedError()  # a late result nobody acts on

    def close_while_checking() -> None:
        dialog = QApplication.activeModalWidget()
        if checking.is_set() and isinstance(dialog, QProgressDialog) and not closed_at:
            closed_at.append(time.monotonic())
            dialog.close()

    monkeypatch.setattr(update_bootstrap, "check_published_installation", check)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_arguments: pytest.fail("warned"))
    timer = QTimer()
    timer.timeout.connect(close_while_checking)
    timer.start(5)
    try:
        assert update_bootstrap.wait_for_update(tmp_path) is None
        returned = time.monotonic()
    finally:
        timer.stop()
        release.set()
    assert closed_at and returned - closed_at[0] < 0.5


# ---- the update wait ---------------------------------------------------------------------------


def test_a_late_settings_result_does_not_end_an_update_wait(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.02)
    # (238fbac0c waited for the read before the update check: shortened, the wait comes first.)
    monkeypatch.setattr(startup_screen, "_READER_CLEANUP_SECONDS", 0.1, raising=False)
    store = UpgradeReservationStore(tmp_path)
    reading = threading.Event()
    finish_read = threading.Event()
    seen: list[tuple[bool, bool]] = []
    before = set(threading.enumerate())

    def early_read() -> StartupView:
        reading.set()
        finish_read.wait(5)
        return _view("never")

    presenter = _presenter(launched_at=time.monotonic())
    presenter.read_view_in_background(early_read)
    assert reading.wait(2)
    reservation = store.publish("synthetic updater", kind=API_SERVER_KIND)

    def track() -> None:
        dialog = presenter.dialog
        waiting = dialog is not None and dialog.close_button.isVisible()
        if not finish_read.is_set():
            if waiting:
                finish_read.set()
            return
        if not _alive(before, "startup-preferences") and not seen:
            seen.append((store.pending(), waiting))
            store.clear(reservation)

    timer = QTimer()
    timer.timeout.connect(track)
    timer.start(15)
    try:
        result = presenter.run(
            lambda _check: 7,
            lambda: _view("never"),
            admission=StartupAdmission(store.pending, lambda: True),
        )
    finally:
        timer.stop()
        finish_read.set()
        store.clear(reservation)
        presenter.handoff()
    assert result == 7
    assert seen == [(True, True)]  # the wait was still up while the update was pending


def test_cancel_during_the_installation_check_wins_over_its_result() -> None:
    cancelled = threading.Event()
    answers = iter((True, False, False))

    def changed_after_cancel() -> bool:
        cancelled.set()  # Close while the package was being checked
        return False

    admission = StartupAdmission(lambda: next(answers, False), lambda: True, changed_after_cancel)
    with pytest.raises(StartupCancelled):
        admission.wait(cancelled, lambda: None)


@pytest.mark.parametrize(
    ("close", "current", "expected"), [(True, True, 0), (True, False, 0), (False, False, 1)]
)
def test_close_during_the_desktop_update_check_is_a_clean_exit(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    close: bool,
    current: bool,
    expected: int,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    store = UpgradeReservationStore(paths.data_dir)
    reservation = store.publish("synthetic updater", kind=API_SERVER_KIND)
    checking = threading.Event()
    release = threading.Event()
    clicked: list[bool] = []
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.02)

    def check() -> bool:
        checking.set()
        release.wait(5)
        return current

    def track() -> None:
        dialog = presenter.dialog
        if dialog is None or not dialog.close_button.isVisible():
            return
        if store.pending():
            store.clear(reservation)
        if checking.is_set() and not release.is_set():
            if close:
                dialog.close_button.click()
                clicked.append(presenter.cancelled)
            release.set()

    monkeypatch.setattr(desktop, "_handle_startup_failure", lambda *_a, **_k: False)
    monkeypatch.setattr(
        desktop, "_prepare_desktop", lambda *_a, **_k: pytest.fail("the data was opened")
    )
    presenter = _presenter(launched_at=time.monotonic())
    timer = QTimer()
    timer.timeout.connect(track)
    timer.start(10)
    try:
        result = desktop._start_desktop(
            qapp,
            load_application_icon(),
            paths,
            safe_mode=True,
            admission=StartupAdmission(store.pending, lambda: True, check),
            presenter=presenter,
        )
    finally:
        timer.stop()
        release.set()
        presenter.handoff()
    assert clicked == ([True] if close else [])
    assert result == expected


def test_the_update_waited_for_before_the_program_loaded_keeps_its_row(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import cli

    database = tmp_path / "inventory.sqlite3"
    _minimal_settings(database, "always")
    monkeypatch.setattr(startup_launch, "platform_database_path", lambda: database)
    monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    store = UpgradeReservationStore(tmp_path)
    reservation = store.publish("synthetic updater", kind=API_SERVER_KIND)
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(update_bootstrap, "check_published_installation", lambda: None)
    seen: list[StartupEvent] = []

    def clear_when_shown() -> None:
        if isinstance(QApplication.activeModalWidget(), QProgressDialog):
            timer.stop()
            store.clear(reservation)

    def look_at_the_checklist(early: EarlyStart) -> None:
        _events_until(lambda: early.presenter.dialog is not None, seconds=4)
        seen.extend(event for event in early.presenter.events if event.step == StartupStep.UPDATE)

    monkeypatch.setattr(EarlyStart, "load_program", look_at_the_checklist)
    monkeypatch.setattr(cli, "main", lambda _argv: 0)
    timer = QTimer()
    timer.timeout.connect(clear_when_shown)
    timer.start(10)
    try:
        assert entry.main([], early_window=True) == 0
    finally:
        timer.stop()
    assert seen and seen[-1].state == "done" and seen[-1].elapsed > 0, seen


# ---- labels a screen reader reads, and the bar ------------------------------------------------


def test_shortened_texts_keep_their_full_accessible_names(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_bundled_fonts()
    monkeypatch.setattr(StartupDialog, "_available_width", lambda _self: 310)
    timings = StartupTimings(
        tmp_path / "timings.json", 100, {step.name: (100, 86400.0) for step in StartupStep}
    )
    dialog = StartupDialog(
        load_application_icon(), StartupView("always", "light", "large", timings)
    )
    try:
        dialog.show()
        dialog.update_progress(StartupEvent(StartupStep.INSTALLATION, "done", 1.0))
        shortened = [(s, label) for s, label in dialog._names.items() if label.text() != s.value]
        assert shortened
        for step, label in shortened:
            interface = QAccessible.queryAccessibleInterface(label)
            assert interface is not None
            assert interface.text(QAccessible.Text.Name) == step.value
        count = dialog.count_label
        assert count.toolTip() and count.text() != count.toolTip()
        interface = QAccessible.queryAccessibleInterface(count)
        assert interface is not None
        spoken = (interface.text(QAccessible.Text.Name), interface.text(QAccessible.Text.Value))
        assert count.toolTip() in spoken
    finally:
        dialog.handoff()


def test_the_bar_stays_short_of_full_while_a_step_overruns(
    qapp: QApplication, tmp_path: Path
) -> None:
    timings = StartupTimings(
        tmp_path / "timings.json", 100, {step.name: (100, 0.2) for step in StartupStep}
    )
    dialog = StartupDialog(
        load_application_icon(),
        StartupView("always", "light", "medium", timings),
        started_at=time.monotonic() - 2.0,
    )
    try:
        for step in StartupStep:
            state = "working" if step == StartupStep.FIRST_DATA else "done"
            dialog.update_progress(StartupEvent(step, state, 0.5))
        assert dialog.overall.value() < dialog.overall.maximum()
        dialog.update_progress(StartupEvent(StartupStep.FIRST_DATA, "done", 0.6))
        assert dialog.overall.value() == dialog.overall.maximum()
    finally:
        dialog.handoff()
