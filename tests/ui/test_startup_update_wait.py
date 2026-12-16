"""A desktop waits outside the library while an installation update holds admission."""

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from beatneat.application import startup_admission
from beatneat.application.startup_admission import (
    StartupAdmission,
    StartupCancelled,
    StartupRestartRequired,
)
from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.config import AppPaths
from beatneat.ui import app as desktop
from beatneat.ui.app import load_application_icon
from beatneat.ui.startup_screen import StartupPresenter, StartupView


def test_launch_app_waits_on_the_real_reservation_in_its_data_directory(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    UpgradeReservationStore(paths.data_dir).publish("test server", kind="upgrade")

    def start(
        _app: QApplication,
        _icon: QIcon,
        app_paths: AppPaths,
        *,
        safe_mode: bool,
        admission: StartupAdmission | None = None,
    ) -> int:
        assert app_paths == paths and not safe_mode
        assert admission is not None
        assert admission.update_pending()
        assert admission.installation_is_current()
        assert not paths.database_path.exists()
        return 0

    monkeypatch.setattr(desktop, "_start_desktop", start)
    assert desktop.launch_app(paths=paths) == 0


@pytest.mark.parametrize("during_restore", [False, True])
def test_desktop_honors_a_reservation_published_before_database_work(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    during_restore: bool,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    store = UpgradeReservationStore(paths.data_dir)
    observed: list[str] = []

    def before_restore(_self: object, *, safe_mode: bool) -> None:
        if not during_restore:
            store.publish("test server", kind="upgrade")

    def restore(_database: Path, _data_dir: Path) -> None:
        observed.append("restore")
        if not during_restore:
            pytest.fail("A reservation forbids scheduled restore.")
        store.publish("test server", kind="upgrade")

    def create(_database: Path) -> None:
        pytest.fail("A reservation forbids opening the desktop database.")

    def close_wait(presenter: StartupPresenter) -> None:
        observed.append("close")
        presenter.cancel_update_wait()

    monkeypatch.setattr(desktop.CrashReportStore, "install_exception_hooks", before_restore)
    monkeypatch.setattr(desktop, "apply_pending_restore_at_startup", restore)
    monkeypatch.setattr(desktop, "create_database", create)
    monkeypatch.setattr(StartupPresenter, "_enter_update_wait", close_wait)
    assert desktop.launch_app(paths=paths, safe_mode=True) == 0
    assert observed == (["restore", "close"] if during_restore else ["close"])
    assert store.pending()
    assert not paths.database_path.exists()


@pytest.mark.parametrize("is_current", [True, False])
def test_update_marker_is_rechecked_before_preferences_or_opening(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, is_current: bool
) -> None:
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.01)
    presenter = StartupPresenter(load_application_icon())
    checks = iter([True, True, False, False])
    order: list[str] = []
    gui_thread = threading.get_ident()

    def pending() -> bool:
        assert threading.get_ident() != gui_thread
        order.append("marker")
        return next(checks)

    def current() -> bool:
        order.append("identity")
        return is_current

    def preferences() -> StartupView:
        order.append("preferences")
        return StartupView("never", "midnight", "medium", None)

    def work(_check_update: Callable[[], None]) -> None:
        order.append("open")

    admission = StartupAdmission(pending, current)
    if is_current:
        presenter.run(work, preferences, admission=admission)
        assert order == ["marker", "marker", "marker", "identity", "marker", "preferences", "open"]
        assert presenter.dialog is None
    else:
        with pytest.raises(StartupRestartRequired):
            presenter.run(work, preferences, admission=admission)
        assert order == ["marker", "marker", "marker", "identity"]
    presenter.handoff()


def test_close_cancels_waiting_without_reading_the_database(qapp: QApplication) -> None:
    presenter = StartupPresenter(load_application_icon())
    completed = threading.Event()

    def close_when_ready() -> None:
        if presenter.dialog is not None and presenter.dialog.close_button.isVisible():
            assert presenter.dialog.message.text() == "Waiting for the update to finish"
            assert presenter.dialog.wait_elapsed.isVisible()
            assert presenter.dialog.wait_elapsed.text().endswith(" elapsed")
            assert not presenter.dialog.progress_panel.isVisible()
            completed.set()
            presenter.dialog.close_button.click()
        elif not completed.is_set():
            QTimer.singleShot(10, close_when_ready)

    def must_not_open() -> Any:
        pytest.fail("The desktop must not access the database while waiting.")

    cancel_deadline = QTimer(presenter)
    cancel_deadline.setSingleShot(True)
    cancel_deadline.timeout.connect(presenter.cancel_update_wait)
    cancel_deadline.start(5_000)
    QTimer.singleShot(0, close_when_ready)
    try:
        with pytest.raises(StartupCancelled):
            presenter.run(
                lambda _check_update: must_not_open(),
                must_not_open,
                admission=StartupAdmission(lambda: True, must_not_open),
            )
    finally:
        cancel_deadline.stop()
    assert completed.is_set()
    presenter.handoff()


def test_update_recheck_backs_off_to_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    polls = iter([True, True, True, True, True, False, False])
    delays: list[float] = []
    cancelled = threading.Event()
    monkeypatch.setattr(cancelled, "wait", lambda seconds: delays.append(seconds) or False)
    shown: list[bool] = []
    StartupAdmission(lambda: next(polls), lambda: True).wait(cancelled, lambda: shown.append(True))
    assert delays == [2, 4, 8, 10, 10]
    assert shown == [True]


def test_update_published_during_package_verification_is_not_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = UpgradeReservationStore(tmp_path)
    cancelled = threading.Event()
    order: list[str] = []

    def current() -> bool:
        order.append("current")
        store.publish("test server", kind="upgrade")
        return True

    def wait(_seconds: float) -> bool:
        reservation = store.current()
        assert reservation is not None
        assert store.clear(reservation)
        order.append("clear")
        return False

    def published() -> bool:
        order.append("published")
        return True

    monkeypatch.setattr(cancelled, "wait", wait)
    StartupAdmission(store.pending, current, published).wait(
        cancelled, lambda: order.append("show wait")
    )
    assert order == ["current", "show wait", "clear", "published"]


@pytest.mark.parametrize("initially_pending", [False, True])
def test_waiting_requires_a_published_installation(
    monkeypatch: pytest.MonkeyPatch, initially_pending: bool
) -> None:
    polls = iter([initially_pending, False])
    cancelled = threading.Event()
    checks: list[str] = []
    monkeypatch.setattr(cancelled, "wait", lambda _seconds: False)

    def current() -> bool:
        checks.append("current")
        return True

    def published() -> bool:
        checks.append("published")
        return False

    admission = StartupAdmission(lambda: next(polls), current, published)
    if initially_pending:
        with pytest.raises(StartupRestartRequired):
            admission.wait(cancelled, lambda: None)
        assert checks == ["published"]
    else:
        admission.wait(cancelled, lambda: None)
        assert checks == ["current"]
