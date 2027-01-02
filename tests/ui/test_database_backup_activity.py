from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QThread
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QMessageBox

from beatneat.application import database_maintenance
from beatneat.application.crash_reporting import CrashReportStore
from beatneat.application.database_maintenance import BackupDestination, DatabaseMaintenanceError
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import desktop_notifications
from beatneat.ui.database_size import open_make_smaller_dialog
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.main_window import MainWindow
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.window_banners import BACKUP_PROBLEM


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    data = tmp_path / "data"
    data.mkdir()
    result = MainWindow(create_session_factory(create_database(data / "inventory.sqlite3")))
    qtbot.addWidget(result)
    result.show()
    return result


def test_backup_button_names_the_blocker_and_recovers_when_it_releases(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    controls = window.settings_controls
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    controls.backup_directory_setting.setText(str(recovery))
    store = CrashReportStore(tmp_path)
    store.report_path.write_text('{"exception_type":"SyntheticFailure"}', encoding="utf-8")
    window._crash_report_store = store
    window.maintenance_controller._refresh_maintenance_status()
    opened: list[str] = []
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (opened.append("picker"), "")
    )

    buttons = (
        controls.database_backup_button,
        controls.database_restore_button,
        controls.review_backup_retention_button,
        controls.clear_all_backups_button,
        controls.free_recovery_space_button,
        controls.clear_interrupted_stage_button,
        controls.check_updates_button,
        controls.check_sqlite_button,
        controls.database_size_settings.make_smaller_button,
        controls.export_crash_report_button,
        controls.clear_crash_report_button,
    )
    window.scan_controller.job.thread = QThread(window)
    try:
        qtbot.waitUntil(lambda: all(not button.isEnabled() for button in buttons), timeout=3000)
        for label in (
            controls.database_maintenance_blocked,
            controls.backup_cleanup_blocked,
            controls.manual_update_blocked,
            controls.sqlite_check_blocked,
            controls.database_size_settings.blocked,
            controls.crash_report_blocked,
        ):
            assert "scanning" in label.text().casefold()
        for start in (
            window.maintenance_controller._create_database_backup,
            window.maintenance_controller._schedule_database_restore,
            window.backup_controls._review_backup_retention,
            window.backup_controls._clear_all_backups,
            window.backup_controls.free_recovery_space,
            window.backup_controls.clear_interrupted_stage,
            window.maintenance_controller._check_for_updates,
            window.maintenance_controller._check_sqlite_now,
            window.maintenance_controller._export_crash_report,
            window.maintenance_controller._clear_crash_report,
            lambda: open_make_smaller_dialog(window),
        ):
            window.status_label.clear()
            start()
            assert "scanning" in window.status_label.text().casefold()
        assert opened == []
    finally:
        window.scan_controller.job.thread = None

    qtbot.waitUntil(lambda: all(button.isEnabled() for button in buttons), timeout=3000)
    assert not controls.database_maintenance_blocked.text()


def test_restore_waits_for_this_window_to_hold_writing(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    choices: list[str] = []
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_a, **_k: (choices.append("backup"), "")
    )
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_a, **_k: (choices.append("restore"), "")
    )
    roles = ["read_only"]
    monkeypatch.setattr(type(window), "database_writer_state", property(lambda _window: roles[0]))
    from tests.ui.test_v0775_writer_takeover_window import _FakeLease

    from beatneat.ui.desktop_writer import DesktopWriter

    writer = DesktopWriter(_FakeLease(), recover=lambda: 0)
    assert writer.start() is False
    monkeypatch.setattr(window.writer_lease_controller, "_database_writer", writer)
    assert not window.writer_lease_controller.tool_server_connected()
    controller = window.maintenance_controller
    controls = window.settings_controls

    window.writer_lease_controller.show_database_writer_state()
    assert controls.database_backup_button.isEnabled()
    assert not controls.database_restore_button.isEnabled()
    assert "check the server" in controls.database_maintenance_blocked.text().casefold()
    assert "would wait until the server restarts" in controls.database_maintenance_blocked.text()
    window.status_label.clear()
    controller._schedule_database_restore()
    assert "check the server" in window.status_label.text().casefold()
    controller._create_database_backup()
    assert choices == ["backup"]

    roles[0] = "recovering"
    window.writer_lease_controller.show_database_writer_state()
    assert not controls.database_backup_button.isEnabled()
    assert (
        controls.database_maintenance_blocked.text() == "Available when start-up recovery finishes."
    )

    roles[0] = "ready"
    window.writer_lease_controller.show_database_writer_state()
    assert controls.database_backup_button.isEnabled()
    assert controls.database_restore_button.isEnabled()
    assert not controls.database_maintenance_blocked.text()


def test_maintenance_names_the_conflicting_job_instead_of_a_tool_job(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        window.shell,
        "running_jobs",
        lambda: (
            RunningJob("Reading cover facts", key="cover_facts"),
            RunningJob("Scanning", key="scan"),
        ),
    )
    window.scan_controller.job.thread = QThread(window)
    try:
        assert window.maintenance_controller.busy_reason() == "Available when Scanning finishes."
    finally:
        window.scan_controller.job.thread = None


def test_safe_mode_names_why_maintenance_controls_are_disabled(window: MainWindow) -> None:
    window.set_safe_mode(True)
    window.job_surface_controller.refresh_job_bars()
    controls = window.settings_controls
    for button, label in (
        (controls.check_updates_button, controls.manual_update_blocked),
        (controls.check_sqlite_button, controls.sqlite_check_blocked),
        (
            controls.database_size_settings.make_smaller_button,
            controls.database_size_settings.blocked,
        ),
        (controls.review_backup_retention_button, controls.backup_cleanup_blocked),
    ):
        assert not button.isEnabled()
        assert not label.isHidden() and "Safe Mode" in label.text()


@pytest.mark.parametrize("bad_copy", [False, True])
def test_home_and_activity_follow_backup_verification(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_copy: bool
) -> None:
    target = tmp_path / "exports" / "backup.sqlite3"
    checking = Event()
    release = Event()
    validate = database_maintenance._validate_database

    def controlled_check(path: Path, **kwargs: Any) -> database_maintenance.DatabaseBackupReceipt:
        checking.set()
        if not release.wait(8):
            raise AssertionError("The desktop did not release the verification fixture.")
        if bad_copy:
            raise DatabaseMaintenanceError("The copy failed its integrity check.")
        return validate(path, **kwargs)

    monkeypatch.setattr(database_maintenance, "_validate_database", controlled_check)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(target), ""))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    completions: list[tuple[str, str]] = []
    notifications: list[str] = []
    log: list[str] = []
    from beatneat.application import maintenance_activity

    monkeypatch.setattr(
        maintenance_activity,
        "diagnostic_event",
        lambda _event, **fields: log.append(fields["event_type"]),
    )
    notifier = window.shell.notifier
    monkeypatch.setattr(desktop_notifications, "LONG_JOB_SECONDS", 0)
    monkeypatch.setattr(notifier, "_window_active", lambda: False)
    monkeypatch.setattr(notifier, "_tray_available", lambda: True)
    monkeypatch.setattr(notifier, "_setting", lambda: desktop_notifications.NOTIFICATIONS_ON)
    monkeypatch.setattr(
        notifier,
        "_tray_factory",
        lambda _parent: SimpleNamespace(
            show=lambda: None,
            hide=lambda: None,
            isVisible=lambda: False,
            showMessage=lambda title, *_args: notifications.append(title),
        ),
    )
    announce = window.shell.announce

    def announced(title: str, detail: str = "", **kwargs: Any) -> Any:
        completions.append((title, detail))
        return announce(title, detail, **kwargs)

    monkeypatch.setattr(window.shell, "announce", announced)
    store = WorkflowActivityEventStore(window._session_factory)

    def home_needs_backup() -> bool:
        return any(
            row.fact is not None and row.fact.need == "No database backup on record"
            for row in window.shell.home.configuration_panel.need_rows()
        )

    qtbot.waitUntil(home_needs_backup, timeout=8000)
    window.settings_controls.database_backup_button.click()
    try:
        qtbot.waitUntil(checking.is_set, timeout=8000)
        qtbot.waitUntil(
            lambda: any("Checking the copy" in job.detail for job in window.shell.running_jobs()),
            timeout=3000,
        )
        assert "Cancel takes effect after the check" in (
            window.settings_controls.database_maintenance_status.text()
        )
        assert not home_needs_backup()
        assert any(
            event.event_type == "STARTED" and "Database backup" in event.message
            for event in store.list_recent()
        )
        assert not target.exists()
    finally:
        release.set()

    qtbot.waitUntil(lambda: window.job_thread("maintenance") is None, timeout=8000)
    events = store.list_recent()
    terminal = next(event for event in events if event.event_type != "STARTED")
    assert terminal.event_type == ("FAILED" if bad_copy else "COMPLETED")
    assert log == ["STARTED", terminal.event_type]
    assert target.exists() is not bad_copy
    if bad_copy:
        assert "integrity check" in terminal.message
        assert completions == []
        assert notifications == []
        qtbot.waitUntil(home_needs_backup, timeout=8000)
    else:
        assert [title for title, _ in completions] == ["Database backup verified"]
        assert notifications == ["Database backup verified"]
        qtbot.waitUntil(
            lambda: (
                window.shell._home_configuration is not None
                and window.shell._home_configuration.last_backup is not None
            ),
            timeout=8000,
        )
        assert not home_needs_backup()


def test_low_disk_space_refuses_before_creating_a_backup(
    window: MainWindow,
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = window._database_maintenance
    assert service is not None
    target = tmp_path / "backup.sqlite3"
    monkeypatch.setattr(
        service,
        "check_backup_destination",
        lambda _target: BackupDestination(10_000_000, 1_000, False, False),
    )
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(target), ""))
    window.settings_controls.database_backup_button.click()
    qtbot.waitUntil(
        lambda: (
            "Choose a folder with more room"
            in window.settings_controls.database_maintenance_status.text()
        ),
        timeout=8000,
    )
    assert not target.exists()
    assert not window.maintenance_controller.job.active()
    assert window.job_surface_controller.strip_jobs.label.text().startswith("Failed ")
    controls = window.settings_controls
    assert not controls.backup_failure.isHidden()
    assert "Choose a folder with more room" in controls.backup_failure.reason.text()
    assert controls.backup_verified.isHidden()


def test_read_only_backup_sends_both_activity_events_to_the_writer(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "backup.sqlite3"
    calls: list[tuple[str, dict[str, str]]] = []
    holder = SimpleNamespace(holder="synthetic-writer")

    def call(operation: str, arguments: dict[str, str]) -> dict[str, bool]:
        assert QThread.currentThread() != window.thread()
        calls.append((operation, arguments))
        return {"recorded": True}

    def connect(*, expected_holder: object) -> SimpleNamespace:
        assert expected_holder is holder
        return SimpleNamespace(call=call)

    monkeypatch.setattr(type(window), "database_writer_state", property(lambda _w: "read_only"))
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(window.writer_lease_controller, "connect_tool_server", connect)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window.maintenance_controller._create_database_backup()
    qtbot.waitUntil(target.exists, timeout=8000)
    qtbot.waitUntil(lambda: not window.maintenance_controller.job.active(), timeout=8000)
    assert [operation for operation, _ in calls] == ["maintenance.activity.record"] * 2
    started, finished = [values for _, values in calls]
    assert started["event"] == "STARTED" and finished["event"] == "COMPLETED"
    assert started["operation_id"] == finished["operation_id"]
    assert started["scope"] == finished["scope"] == str(target)
    assert not WorkflowActivityEventStore(window._session_factory).list_recent()


@pytest.mark.parametrize("checking", [False, True])
def test_backup_refusal_names_folder_reason_and_alternative(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checking: bool
) -> None:
    folder = tmp_path / "Elsewhere"
    folder.mkdir()
    home = tmp_path / "Home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    target = folder / "backup.sqlite3"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: QMessageBox.StandardButton.Yes)

    def deny(*args: Any, **kwargs: Any) -> None:
        raise PermissionError(13, "Private diagnostic")

    if checking:
        monkeypatch.setattr(database_maintenance.shutil, "disk_usage", deny)
    else:
        monkeypatch.setattr(database_maintenance, "reserve_database_copy", deny)
    window.maintenance_controller._create_database_backup()
    status = window.settings_controls.database_maintenance_status
    qtbot.waitUntil(
        lambda: (
            not window.maintenance_controller._backup_check.busy
            and window.maintenance_controller._maintenance_action is None
        ),
        timeout=10000,
    )
    assert not target.exists()
    assert str(folder) in status.text() and str(home) in status.text()
    assert "permission" in status.text().lower() and "Private diagnostic" not in status.text()


def test_backup_failure_without_an_activity_writer_points_to_settings(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise DatabaseMaintenanceError("The database copy failed verification.")

    service = window._database_maintenance
    assert service is not None
    monkeypatch.setattr(service, "create_backup", fail)
    monkeypatch.setattr(type(window), "database_writer_state", property(lambda _w: "read_only"))
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(tmp_path / "backup.sqlite3"), "")
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    failures: list[tuple[str, tuple[BannerAction, ...]]] = []

    def show(
        _title: str, detail: str, *, actions: tuple[BannerAction, ...] = (), key: str = ""
    ) -> None:
        assert key == BACKUP_PROBLEM  # 0.9.13: the main menu names a failed backup
        failures.append((detail, actions))

    monkeypatch.setattr(window, "_show_operation_failure", show)
    window.maintenance_controller._create_database_backup()
    qtbot.waitUntil(lambda: bool(failures), timeout=8000)
    detail, actions = failures[0]
    assert "Settings" in detail and not actions
    assert "failed verification" in window.settings_controls.database_maintenance_status.text()
    qtbot.waitUntil(lambda: not window.maintenance_controller.job.active())
    assert window.job_surface_controller.strip_jobs.label.text().startswith("Failed ")
    assert "failed verification" in window.settings_controls.backup_failure.reason.text()


def test_failure_survives_other_refreshes_until_a_new_verified_copy(
    window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = window.maintenance_controller
    controls = window.settings_controls
    window.settings_workspace.open_group("updates")
    controller._maintenance_action = "backup"
    first = database_maintenance.DatabaseBackupReceipt(tmp_path / "first", 1024, "a" * 64, "1")
    controller._on_maintenance_finished(first)
    controller._show_maintenance_failure("Copy did not verify.")
    controller._refresh_maintenance_status()
    assert not controls.backup_failure.isHidden()
    assert "Database backup failed" in controls.backup_failure.heading.text()
    assert "Copy did not verify" in controls.backup_failure.reason.text()
    assert "Last verified backup" in controls.backup_verified.text()
    assert "first" in controls.backup_verified.text()
    controls.backup_failure.details.click()
    details = controls.backup_failure.findChild(QMessageBox)
    assert details is not None and "Copy did not verify" in details.informativeText()
    details.close()
    choices = []

    def decline(*args: object, **kwargs: object) -> tuple[str, str]:
        choices.append(True)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", decline)
    controls.backup_failure.retry.click()
    assert choices and not controls.backup_failure.isHidden()
    second = database_maintenance.DatabaseBackupReceipt(tmp_path / "second", 2048, "b" * 64, "1")
    controller._on_maintenance_finished(second)
    controller._maintenance_action = None
    assert controls.backup_failure.isHidden()
    from datetime import UTC, datetime

    controller.show_verified_backup(
        database_maintenance.DatabaseBackupRecord(datetime(2000, 1, 1, tzinfo=UTC), 1024, "1")
    )
    assert "second" in controls.backup_verified.text()
    assert "first" not in controls.backup_verified.text()


def test_restore_records_staging_and_leaves_the_running_database_in_place(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = window._database_maintenance
    assert service is not None
    source = service.create_backup(tmp_path / "restore.sqlite3").path
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window.settings_controls.database_restore_button.click()
    assert window.maintenance_controller.job.active()
    qtbot.waitUntil(lambda: not window.maintenance_controller.job.active(), timeout=8000)

    pending = service.pending_restore()
    assert pending is not None and pending.staged_path.is_file()
    assert service.database_path.is_file()
    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [(event.event_type, event.source_path) for event in reversed(events)] == [
        ("STARTED", f"Maintenance · {source}"),
        ("COMPLETED", f"Maintenance · {source}"),
    ]
    assert "staged" in events[0].message


def test_restore_shows_staging_progress_and_can_cancel_its_copy(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = window._database_maintenance
    assert service is not None
    source = service.create_backup(tmp_path / "restore.sqlite3").path
    copy = database_maintenance._copy_verified
    release = Event()

    def hold_copy(*args: Any, **kwargs: Any) -> None:
        report = kwargs["progress"]

        def report_and_hold(phase: str, done: int, total: int | None) -> None:
            report(phase, done, total)
            if total is not None and 0 < done < total and not release.wait(8):
                pytest.fail("The test did not release the staging worker.")

        copy(*args, **{**kwargs, "progress": report_and_hold})

    monkeypatch.setattr(database_maintenance, "_copy_verified", hold_copy)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window.settings_controls.database_restore_button.click()
    job = window.maintenance_controller.job
    try:
        qtbot.waitUntil(
            lambda: any(
                "Staging the restore copy" in running.detail and "%" in running.detail
                for running in window.shell.running_jobs()
            ),
            timeout=8000,
        )
        assert job.cancel()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not job.active(), timeout=8000)
    assert "Database restore cancelled" in (
        window.settings_controls.database_maintenance_status.text()
    )
    assert service.pending_restore() is None
    assert list(service.staging_dir.iterdir()) == []


def test_manual_sqlite_check_is_a_running_and_completed_maintenance_job(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = Event()
    release = Event()
    notices: list[str] = []
    log: list[str] = []
    from beatneat.application import maintenance_activity

    def check(**_options: object) -> dict[str, object]:
        entered.set()
        if not release.wait(8):
            raise AssertionError("The desktop did not release the SQLite check fixture.")
        return {}

    monkeypatch.setattr(window._sqlite_monitor.updates, "check", check)
    monkeypatch.setattr(
        window.shell, "announce", lambda title, *_args, **_kwargs: notices.append(title)
    )
    monkeypatch.setattr(
        maintenance_activity,
        "diagnostic_event",
        lambda _event, **fields: log.append(fields["event_type"]),
    )
    events = WorkflowActivityEventStore(window._session_factory)
    window.settings_controls.check_sqlite_button.click()
    try:
        qtbot.waitUntil(entered.is_set, timeout=8000)
        assert any(job.key == "manual_sqlite_check" for job in window.shell.running_jobs())
        assert [event.message for event in events.list_recent()] == ["Check for SQLite updates"]
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(notices), timeout=8000)

    assert notices == ["SQLite check finished"]
    assert log == ["STARTED", "COMPLETED"]
    assert [event.event_type for event in events.list_recent()] == ["COMPLETED", "STARTED"]


@pytest.mark.parametrize("export", [True, False], ids=["export", "clear"])
def test_local_report_action_is_a_tracked_job(
    window: MainWindow, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, export: bool
) -> None:
    store = CrashReportStore(tmp_path)
    payload = '{"exception_type":"SyntheticFailure"}'
    store.report_path.write_text(payload, encoding="utf-8")
    window._crash_report_store = store
    window.maintenance_controller._refresh_maintenance_status()
    destination = tmp_path / "export.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(destination), ""))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    controls = window.settings_controls
    button = controls.export_crash_report_button if export else controls.clear_crash_report_button
    notices: list[tuple[str, dict[str, Any]]] = []
    opened: list[str] = []
    monkeypatch.setattr(
        window.shell,
        "announce",
        lambda title, _detail="", **actions: notices.append((title, actions)),
    )
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    button.click()
    assert window.maintenance_controller.job.active()
    qtbot.waitUntil(lambda: not window.maintenance_controller.job.active(), timeout=8000)

    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [event.event_type for event in reversed(events)] == ["STARTED", "COMPLETED"]
    assert events[-1].message == ("Export crash report" if export else "Clear crash report")
    [(title, actions)] = notices
    if export:
        assert destination.read_text(encoding="utf-8") == payload
        assert store.report_path.is_file()
        assert title == "Crash report exported"
        assert actions["view_label"] == "Open report"
        assert opened == []
        actions["view"]()
        assert [Path(path) for path in opened] == [destination]
    else:
        assert not store.report_path.exists()
        assert title == "Local crash report cleared"
        assert actions.get("view") is None
