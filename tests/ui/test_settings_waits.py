"""Settings connection checks may receive no answer."""

from pathlib import Path
from threading import Event

from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from beatneat.application import credential_test
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_credentials import CredentialStatusLabel, CredentialTestButton


def test_no_answer_can_be_cancelled_and_a_late_answer_is_ignored(qtbot: QtBot, monkeypatch):
    release, started, ended = Event(), Event(), Event()

    def wait(*_args, **_kwargs):
        started.set()
        release.wait(9)
        ended.set()
        raise RuntimeError("Late answer")

    monkeypatch.setattr(credential_test, "test_stored_credential", wait)
    status = CredentialStatusLabel("example", "Example")
    button = CredentialTestButton(status, "Example", lambda: (None, None), check_connection=True)
    qtbot.addWidget(button)
    qtbot.addWidget(status)
    button.click()
    try:
        qtbot.waitUntil(started.is_set)
        qtbot.waitUntil(lambda: "seconds" in status.text(), timeout=2900)
        button.click()
        qtbot.waitUntil(button.isEnabled, timeout=1900)
        assert not ended.is_set() and "cancelled" in status.text()
    finally:
        release.set()
        qtbot.waitUntil(ended.is_set)
        qtbot.wait(100)
    assert "cancelled" in status.text()


def test_elapsed_time_follows_the_current_step_without_repeating_old_text(qtbot: QtBot):
    label = QLabel("Checking the connection")
    qtbot.addWidget(label)
    runner = TaskRunner(label)
    runner.time_label(label)
    release = Event()
    try:
        runner.start("test", lambda _: release.wait(8))
        qtbot.waitUntil(lambda: "seconds" in label.text(), timeout=2800)
        label.setText("Looking for changes")
        qtbot.waitUntil(lambda: "seconds" in label.text(), timeout=2000)
        assert label.text().startswith("Looking for changes")
        assert label.text().count("elapsed") == 1
    finally:
        release.set()
        qtbot.waitUntil(lambda: not runner.busy)


def test_activity_preview_and_settings_copy_show_the_wait(qtbot: QtBot, tmp_path: Path):
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    maintenance = window.maintenance_controller
    activity = window.activity_controller
    gate = Event()

    def wait(*_):
        gate.wait(10)
        return {}

    try:
        assert maintenance.start_maintenance("backup", wait, "Preparing the copy")
        maintenance._show_database_copy_progress("copying", 100, 400)
        label = window.settings_controls.database_maintenance_status
        qtbot.waitUntil(lambda: "seconds" in label.text(), timeout=3000)
        assert "25%" in label.text() and "Copying" in label.text()
    finally:
        gate.set()
        qtbot.waitUntil(lambda: not maintenance.job.active(), timeout=8000)
    gate.clear()
    try:
        activity.workspace.show_notice("Checking the changes")
        activity._batch_runner.start("preview", wait)
        qtbot.waitUntil(lambda: "seconds" in activity.workspace.status_label.text(), timeout=3000)
    finally:
        gate.set()
        qtbot.waitUntil(lambda: not activity.busy)
