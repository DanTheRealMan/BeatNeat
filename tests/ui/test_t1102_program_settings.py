"""Settings keeps a new local program as a draft until the existing Save action."""

from pathlib import Path

import pytest
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QLabel, QLineEdit, QPushButton, QWidget

from beatneat.audio.fingerprint import FingerprintAvailability
from beatneat.audio.lossless_codec import FfmpegAvailability
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.installer.programs import DOWNLOAD_PAGES
from beatneat.ui import program_download
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner


@pytest.fixture
def settings(tmp_path, qtbot, monkeypatch):
    class Adapter:
        def __init__(self, executable):
            self.executable = executable

        def availability(self):
            return FingerprintAvailability(True, Path(self.executable), None)

    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        "beatneat.ui.lossless_conversion_settings._ffmpeg_availability",
        lambda name: FfmpegAvailability(True, name, "ffprobe", "ok"),
    )
    monkeypatch.setattr(program_download, "can_download", lambda _: True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    def make(*, deferred=False):
        window = MainWindow(
            factory,
            user_settings=UserSettings() if deferred else None,
            fingerprint_adapter_factory=Adapter,
            defer_startup_work=deferred,
        )
        qtbot.addWidget(window)
        return window

    return make


@pytest.mark.parametrize("deferred", [True, False])
def test_download_sets_only_the_draft_then_save_records_the_paths(
    settings, deferred, monkeypatch, tmp_path
):
    calls = []

    def get(_parent, name, *, data_dir):
        calls.append((name, data_dir))
        return str(tmp_path / "programs" / (name + ".exe"))

    monkeypatch.setattr(program_download, "get_program", get)
    window = settings(deferred=deferred)
    entries = (
        ("fpcalc", "fingerprint_executable", "chromaprintStatusLabel"),
        ("ffmpeg", "ffmpeg_executable", "ffmpegStatusLabel"),
    )
    for name, field, status in entries:
        edit = window.settings_workspace.open_field(field)
        assert isinstance(edit, QLineEdit)
        get_button = window.findChild(QPushButton, f"settingsGet{name.capitalize()}Button")
        assert get_button is not None and get_button.isEnabled()
        assert get_button.accessibleName() and get_button.minimumHeight() >= 24
        get_button.click()
        assert edit.text() == str(tmp_path / "programs" / (name + ".exe"))
        assert getattr(window._user_settings, field) == name
        assert name + ".exe" in window.findChild(QLabel, status).text()
    assert calls == [("fpcalc", tmp_path), ("ffmpeg", tmp_path)]
    window.findChild(QPushButton, "saveSettingsButton").click()
    reopened = settings()
    for name, field, _ in entries:
        assert getattr(reopened._user_settings, field) == str(
            tmp_path / "programs" / (name + ".exe")
        )


def test_choose_and_website_remain_available_without_a_windows_download(
    settings, monkeypatch, tmp_path
):
    monkeypatch.setattr(program_download, "can_download", lambda _: False)
    chosen = str(tmp_path / "own.exe")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (chosen, ""))
    opened = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True
    )
    window = settings()
    for name, field in (("fpcalc", "fingerprint_executable"), ("ffmpeg", "ffmpeg_executable")):
        edit = window.settings_workspace.open_field(field)
        label = name.capitalize()
        assert window.findChild(QPushButton, f"settingsGet{label}Button") is None
        window.findChild(QPushButton, f"settingsChoose{label}Button").click()
        assert edit.text() == chosen
        window.findChild(QPushButton, f"settings{label}WebsiteButton").click()
    assert opened == [DOWNLOAD_PAGES["fpcalc"], DOWNLOAD_PAGES["ffmpeg"]]


def test_get_is_blocked_in_read_only_and_safe_mode_even_for_deferred_rows(settings, monkeypatch):
    monkeypatch.setattr(program_download, "get_program", lambda *_a, **_k: pytest.fail("blocked"))
    window = settings(deferred=True)
    window.settings_workspace.open_field("fingerprint_executable")
    button = window.findChild(QPushButton, "settingsGetFpcalcButton")
    assert button is not None and button.isEnabled()
    with monkeypatch.context() as change:
        change.setattr(MainWindow, "database_writer_state", property(lambda _: "read_only"))
        window.maintenance_controller.refresh_busy_controls()
        assert not button.isEnabled()
        button.click()
    window.maintenance_controller.refresh_busy_controls()
    assert button.isEnabled()
    window.set_safe_mode(True)
    window.settings_workspace.open_field("ffmpeg_executable")
    for name in ("settingsGetFpcalcButton", "settingsGetFfmpegButton"):
        button = window.findChild(QPushButton, name)
        assert not button.isEnabled() and "Safe Mode" in button.toolTip()
        button.click()


def test_cancelled_download_or_an_edit_while_waiting_does_not_replace_a_choice(
    settings, monkeypatch
):
    window = settings()
    edit = window.settings_workspace.open_field("fingerprint_executable")
    get = window.findChild(QPushButton, "settingsGetFpcalcButton")
    edit.setText("a choice")
    monkeypatch.setattr(program_download, "get_program", lambda *_a, **_kw: None)
    get.click()
    assert edit.text() == "a choice"

    def slow(*args, **kwargs):
        edit.setText("new choice")
        return "late"

    monkeypatch.setattr(program_download, "get_program", slow)
    get.click()
    assert edit.text() == "new choice"


def test_program_choices_wrap_in_a_narrow_settings_pane(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(program_download, "can_download", lambda _: True)
    owner = QWidget()
    qtbot.addWidget(owner)
    row = program_download.ProgramRow(owner, "fpcalc", QLineEdit(), lambda: None, tmp_path)
    qtbot.addWidget(row)
    large = row.font()
    large.setPointSize(18)
    row.setFont(large)
    buttons = (row.get, row.choose, row.website)
    width = max(button.sizeHint().width() for button in buttons)
    row.resize(width, 280)
    row.show()
    qtbot.waitExposed(row)
    assert row.width() == width
    for button in buttons:
        assert row.rect().contains(button.geometry())
        assert button.width() >= button.sizeHint().width()
    assert row.website.y() > row.get.y()
