"""The two hand-test findings. Never play an actual sound or send a system notice."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QListWidget, QMessageBox, QWidget
from tests.ui.test_v0784_curation_rule_settings import _window

from beatneat.application.settings_profile import (
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog


def test_sound_is_portable_and_an_older_profile_cannot_unmute() -> None:
    assert UserSettings().notification_sounds == "attention"
    for old, current in (("off", "never"), ("warnings", "attention")):
        loaded = UserSettings.model_validate({"notification_sounds": old})
        assert loaded.model_dump()["notification_sounds"] == current
    quiet = UserSettings(notification_sounds="never")
    profiles = SettingsProfileService()
    doc = profiles.portable_document(quiet)
    assert doc["schema"].endswith("-v119")
    assert profiles.preview_document(doc, UserSettings()).settings == quiet
    doc["schema"] = "mp3-cleaner-settings-profile-v116"
    for key in V09100_PROFILE_FIELDS | V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del doc["settings"][key]
    assert profiles.preview_document(doc, quiet).settings.notification_sounds == "never"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"notification_sounds": "always"})


def test_search_save_reopen_and_keep_the_notice(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    for term in [
        "chime",
        "sound",
        "beep",
        "mute",
        "silent",
        "notification",
        "ton",
        "klingelton",
        "piepton",
        "stumm",
        "lautlos",
        "benachrichtigung",
        "son",
        "carillon",
        "bip",
        "muet",
        "silencieux",
        "sonido",
        "campanilla",
        "pitido",
        "silenciar",
        "silencio",
        "notificación",
    ]:
        search.setText(term)
        entries = [results.item(i).text() for i in range(results.count())]
        assert any(entry.endswith("Sounds") for entry in entries), term
        if term == "sound":
            assert entries[0].endswith("Sounds")
    search.clear()
    combo = window.findChild(QComboBox, "notificationSoundsComboBox")
    assert combo.currentText() == "Only when something needs me"
    combo.setCurrentIndex(combo.findData("never"))
    assert combo.currentText() == "Off"
    window.save_settings()
    assert window._user_settings.notification_sounds == "never"
    reopened, _ = _window(qtbot, tmp_path)
    assert reopened._user_settings.notification_sounds == "never"
    assert reopened._user_settings.windows_notifications == "long_jobs"


@pytest.mark.parametrize(
    "language,never", [("de", "Aus"), ("fr", "Désactivé"), ("es", "Desactivado")]
)
def test_local_choices(qapp: Any, language: str, never: str) -> None:
    from beatneat.ui.notification_settings import NotificationSettingsGroup

    with using_catalog(load_catalog(language)):
        group = NotificationSettingsGroup(UserSettings())
        combo = group.controls["notification_sounds"]
        assert combo.itemText(1) == never
        assert combo.currentText() != "Only when something needs me"


def test_click_notice_is_a_quiet_widget(qtbot: Any, tmp_path: Path) -> None:
    window, _ = _window(qtbot, tmp_path)
    window._show_notice_box("Example", "Check the selection.", warning=True)
    box = next(iter(window._operation_message_boxes))
    try:
        assert box.testOption(QMessageBox.Option.DontUseNativeDialog)
        assert box.icon() == QMessageBox.Icon.Warning
    finally:
        box.close()


def test_pages_cannot_bypass_the_notice_policy() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "beatneat"
    direct = re.compile(
        r"\bQMessageBox(?:\.(?:question|warning|information|critical|about|aboutQt))?\s*\("
        r"|\.(?:showMessage|alert|beep)\s*\(|\b(?:MessageBeep|PlaySound|FlashWindowEx?)\s*\("
    )
    violations = [
        path.name
        for path in (root / "ui").rglob("*.py")
        if path.name != "notices.py" and direct.search(path.read_text(encoding="utf-8"))
    ]
    assert not violations


def test_click_question_keeps_buttons_and_default(qtbot: Any, monkeypatch: Any) -> None:
    from beatneat.ui.notices import show_notice

    heard = []
    monkeypatch.setattr(QApplication, "beep", lambda: heard.append(True))
    observed = []

    def decline() -> None:
        box = QApplication.activeModalWidget()
        observed.append((box.testOption(QMessageBox.Option.DontUseNativeDialog), box.icon()))
        box.defaultButton().click()

    QTimer.singleShot(0, decline)
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    answer = show_notice("question", None, "Example", "Continue?", yes | no, no)
    assert answer == no
    assert observed == [(True, QMessageBox.Icon.Question)]
    assert not heard


def test_only_one_sound_when_work_needs_help(qtbot: Any, monkeypatch: Any) -> None:
    from types import SimpleNamespace

    from beatneat.ui import notices, thread_lifetime

    window = QWidget()
    qtbot.addWidget(window)
    window._user_settings = UserSettings()
    heard = []
    monkeypatch.setattr(QApplication, "beep", lambda: heard.append(True))
    monkeypatch.setattr(notices, "time", SimpleNamespace(monotonic=lambda: 100.0))
    job = QThread(window)
    job.setProperty(thread_lifetime.STARTED_AT_PROPERTY, 70.01)
    notices.job_notice(window, job, "failed")
    assert not heard
    job.setProperty(thread_lifetime.STARTED_AT_PROPERTY, 70.0)
    notices.job_notice(window, job, "failed")
    notices.job_notice(window, job, "failed")
    assert len(heard) == 1
    waiting = QThread(window)
    notices.job_notice(window, waiting, "blocked")
    notices.job_notice(window, waiting, "blocked")
    assert len(heard) == 2
    window._user_settings = UserSettings(notification_sounds="never")
    silent = QThread(window)
    silent.setProperty(thread_lifetime.STARTED_AT_PROPERTY, 0.0)
    notices.job_notice(window, silent, "failed")
    notices.job_notice(window, silent, "blocked")
    assert len(heard) == 2


def test_windows_notice_disables_the_shell_chime_and_bounds_utf16() -> None:
    from beatneat.ui.windows_balloon import _data

    data = _data(10, "x" * 62 + "🎵", "y" * 253 + "🎵" + "!")
    assert data.dwInfoFlags & 16  # NIIF_NOSOUND
    assert data.szInfoTitle == "x" * 62
    assert data.szInfo == "y" * 253 + "🎵"
    assert data.uCallbackMessage and data.uFlags & 1  # keep the click


def test_status_and_long_success_stay_visible_and_quiet(
    qtbot: Any, monkeypatch: Any, caplog: Any
) -> None:
    import logging

    from tests.ui.test_v084b_shell_home import _FakeTray

    from beatneat.ui.desktop_notifications import CompletionNotifier
    from beatneat.ui.notices import show_notice

    owner = QWidget()
    qtbot.addWidget(owner)
    heard = []
    monkeypatch.setattr(QApplication, "beep", lambda: heard.append(True))
    tray = _FakeTray()
    notifier = CompletionNotifier(
        owner,
        setting=lambda: "long_jobs",
        window_active=lambda: False,
        tray_available=lambda: True,
        tray_factory=lambda _: tray,
    )
    with caplog.at_level(logging.DEBUG, logger="beatneat.ui.notices"):
        assert not notifier.notify("Finished", "Example result", elapsed_seconds=29.99)
        assert notifier.notify("Finished", "Example result", elapsed_seconds=30)
        for message in ("Unavailable", "Retrying", "Running again"):
            show_notice("tray", tray, "Example", message)
    assert [detail for _, detail in tray.messages] == [
        "Example result",
        "Unavailable",
        "Retrying",
        "Running again",
    ]
    assert not heard
    assert "channel=tray" in caplog.text and "visual only" in caplog.text
    assert "Example result" not in caplog.text


def test_refused_input_is_still_reported_without_an_alert(qtbot: Any, monkeypatch: Any) -> None:
    line = QLineEdit()
    qtbot.addWidget(line)
    line.setMaxLength(1)
    heard = []
    monkeypatch.setattr(QApplication, "beep", lambda: heard.append(True))
    line.setText("A")
    with qtbot.waitSignal(line.inputRejected):
        qtbot.keyClicks(line, "b")
    assert line.text() == "A"
    assert not heard


def test_long_tool_failure_obeys_saved_choice(qtbot: Any, monkeypatch: Any) -> None:
    from beatneat.ui import desktop_notifications
    from beatneat.ui.service_task import TaskRunner

    window = QWidget()
    qtbot.addWidget(window)
    window._user_settings = UserSettings()
    heard = []
    monkeypatch.setattr(QApplication, "beep", lambda: heard.append(True))
    monkeypatch.setattr(desktop_notifications, "LONG_JOB_SECONDS", 0)
    runner = TaskRunner(window, alert_failure=lambda phase: phase == "check")

    def fail(_progress: Any) -> None:
        raise ValueError("Failed")

    with qtbot.waitSignal(runner.failed):
        runner.start("check", fail)
    with qtbot.waitSignal(runner.succeeded):
        runner.start("check", lambda _: True)
    with qtbot.waitSignal(runner.failed):
        runner.start("preview", fail)
    assert len(heard) == 1
    window._user_settings = UserSettings(notification_sounds="never")
    with qtbot.waitSignal(runner.failed):
        runner.start("check", fail)
    assert len(heard) == 1
