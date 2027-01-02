"""Desktop for 0.7.72 (part A): scheduled update checks.

The requirement: "Update check should run whenever necessary / scheduled, not
just when clicked." A window given the shared state file schedules checks (the desktop
application passes ``update-check-state.json`` in the data folder); every check here is a fake
(no network). On 0.7.71 (``c9dda48``) none of this exists: the window takes no state path, no
check runs unless clicked and the settings rows are missing.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
)

from beatneat.application.update_check import UpdateCheckResult
from beatneat.application.update_schedule import (
    NETWORK_NOTE,
    STATE_FILE_NAME,
    UpdateCheckStateStore,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.http import ProviderHttpError
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.update_checks import schedule_text

_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"


@pytest.mark.parametrize(
    "notice", [NETWORK_NOTE, schedule_text("daily")], ids=["status", "settings"]
)
def test_schedule_explains_both_checks(notice: str) -> None:
    assert "SQLite" in notice and "GitHub" in notice
    assert "library data" in notice
    assert "source" in notice


def _newer_prerelease(version: str = "9.9.9") -> UpdateCheckResult:
    return UpdateCheckResult(
        status="prerelease_available",
        current_version="0.7.71",
        latest_version=version,
        release_url=f"{_PAGE}v{version}",
        summary=f"A newer pre-release v{version} is available.",
        prerelease=True,
        channel="prerelease",
    )


def _current() -> UpdateCheckResult:
    return UpdateCheckResult(
        status="current",
        current_version="0.7.71",
        latest_version="0.7.71",
        summary="This installation is current.",
        channel="prerelease",
    )


class FakeChecker:
    """Counts calls, notes the thread and the channel; never touches the network."""

    def __init__(
        self,
        outcome: UpdateCheckResult | Exception,
        *,
        block_until_cancelled: bool = False,
        delay: float = 0.0,
        delays: list[float] | None = None,
    ) -> None:
        self.outcome = outcome
        self.block_until_cancelled = block_until_cancelled
        self.delay = delay
        self.delays = list(delays or [])
        self.calls = 0
        self.channels: list[str] = []
        self.threads: list[int] = []
        self.cancelled = threading.Event()
        self.entered = threading.Event()

    def factory(self, channel: str) -> FakeChecker:
        self.channels.append(channel)
        return self

    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult:
        self.calls += 1
        self.threads.append(threading.get_ident())
        self.entered.set()
        if self.block_until_cancelled:
            assert is_cancelled is not None
            while not is_cancelled():
                time.sleep(0.01)
            self.cancelled.set()
            raise ProviderHttpError("cancelled", status=None, retryable=False)
        delay = self.delays.pop(0) if self.delays else self.delay
        if delay:
            time.sleep(delay)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture(autouse=True)
def _fast_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_STARTUP_DELAY_MS", 0)
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_BUSY_RETRY_MS", 100)


def _window(
    qtbot: Any,
    tmp_path: Path,
    checker: FakeChecker,
    *,
    settings: UserSettings | None = None,
    state_path: Path | None = None,
    safe_mode: bool = False,
) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    if settings is not None:
        with session_factory() as session:
            UserSettingsRepository(session).save(settings)
            session.commit()
    window = MainWindow(
        session_factory,
        user_settings=settings,
        update_state_path=state_path or tmp_path / "data" / STATE_FILE_NAME,
        update_checker_factory=checker.factory,
    )
    if safe_mode:
        window.set_safe_mode(True)
    qtbot.addWidget(window)
    return window


def _form_label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
        parent = parent.parentWidget()
    return None


# --- settings ------------------------------------------------------------------------------------


def test_the_settings_rows_show_the_defaults_save_reload_and_are_found(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    group = window.settings_controls.update_check_settings
    for field, control, default in (
        ("update_check_schedule", group.schedule, "daily"),
        ("update_check_releases", group.releases, "prerelease"),
    ):
        reference = SETTINGS_BY_FIELD[field]
        assert isinstance(control, QComboBox)
        assert control.currentData() == default == getattr(UserSettings(), field)
        assert reference.tab == "appearance_diagnostics"
        assert reference.control == control.objectName()
        assert _form_label(control) == reference.label
        assert control.accessibleName() and control.toolTip()
        assert set(SETTING_DETAILS[field].option_values()) == {
            control.itemData(index) for index in range(control.count())
        }
        assert "Network privacy" in SETTING_DETAILS[field].interactions
    assert [group.schedule.itemText(index) for index in range(group.schedule.count())] == [
        "Only when I check",
        "At each start",
        "Daily",
        "Weekly",
    ]

    group.schedule.setCurrentIndex(group.schedule.findData("weekly"))
    group.releases.setCurrentIndex(group.releases.findData("final"))
    window.save_settings()

    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert (saved.update_check_schedule, saved.update_check_releases) == ("weekly", "final")
    assert "weekly" in window.settings_controls.update_check_status.text()
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.update_check_settings.schedule.currentData() == "weekly"
    assert reloaded.settings_controls.update_check_settings.releases.currentData() == "final"

    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    for query, topic in (("update check", "Update checks"), ("pre-release", "Releases to check")):
        search.setText(query)
        texts = [results.item(index).text() for index in range(results.count())]
        assert any(text.endswith(topic) for text in texts), (query, texts)


def test_without_a_state_file_no_check_is_scheduled(qtbot: Any, tmp_path: Path) -> None:
    """Every other window (tests, tools) checks only when asked: no network by surprise."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    qtbot.wait(200)
    assert not window._update_scheduler.enabled
    assert window._update_scheduler.checks_started == 0


# --- the scheduled check ----------------------------------------------------------------------


def test_a_due_check_runs_in_the_background_at_start_and_the_notice_appears(
    qtbot: Any, tmp_path: Path
) -> None:
    checker = FakeChecker(_newer_prerelease(), delay=0.3)
    state = tmp_path / "data" / STATE_FILE_NAME
    window = _window(qtbot, tmp_path, checker, state_path=state)
    gui_thread = threading.get_ident()

    qtbot.waitUntil(checker.entered.is_set, timeout=30_000)
    # While it runs the window answers and nothing is disabled for it.
    assert window._update_scheduler.running
    assert window.settings_controls.check_updates_button.isEnabled()
    assert window.settings_controls.database_backup_button.isEnabled()
    assert not window._has_active_job()

    qtbot.waitUntil(
        lambda: not window.job_surface_controller.update_notice_button.isHidden(), timeout=30_000
    )

    assert checker.calls == 1 and checker.channels == ["prerelease"]
    assert checker.threads != [gui_thread]
    assert (
        window.job_surface_controller.update_notice_button.text() == "Pre-release v9.9.9 available"
    )
    assert window.settings_controls.open_update_page_button.isEnabled()
    assert window._verified_update_url == f"{_PAGE}v9.9.9"
    assert (
        "A newer pre-release v9.9.9 is available."
        in window.settings_controls.update_check_status.text()
    )
    assert "(scheduled check)" in window.settings_controls.update_check_status.text()
    assert "Pre-release v9.9.9 available" in window.status_label.text()
    record = json.loads(state.read_text(encoding="utf-8"))["channels"]["prerelease"]
    assert record["trigger"] == "scheduled"
    assert record["result"]["status"] == "prerelease_available"
    # The next check waits for its time (wakes within 15 minutes to re-read the state).
    remaining = window._update_scheduler.next_decision_ms
    assert remaining is not None and remaining > 60_000

    window.job_surface_controller.update_notice_button.click()
    assert (
        window.settings_workspace.group_stack.currentWidget().findChild(
            QPushButton, "openUpdatePageButton"
        )
        is window.settings_controls.open_update_page_button
    )


def test_no_check_when_the_last_one_is_recent(qtbot: Any, tmp_path: Path) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    UpdateCheckStateStore(state).record_success(
        "prerelease", _current(), at=datetime.now(UTC) - timedelta(hours=2), trigger="scheduled"
    )
    checker = FakeChecker(_newer_prerelease())
    window = _window(qtbot, tmp_path, checker, state_path=state)

    qtbot.wait(300)

    assert checker.calls == 0
    assert window._update_scheduler.enabled
    assert window.job_surface_controller.update_notice_button.isHidden()


def test_only_when_i_check_never_checks_on_its_own(qtbot: Any, tmp_path: Path) -> None:
    checker = FakeChecker(_newer_prerelease())
    window = _window(
        qtbot, tmp_path, checker, settings=UserSettings(update_check_schedule="on_request")
    )

    qtbot.wait(300)

    assert checker.calls == 0
    assert window._update_scheduler.next_decision_ms is None
    assert window.settings_controls.update_check_status.text() == (
        "Checks GitHub when you ask. No library data is sent."
    )


def test_no_check_in_safe_mode(qtbot: Any, tmp_path: Path) -> None:
    checker = FakeChecker(_newer_prerelease())
    window = _window(qtbot, tmp_path, checker, safe_mode=True)

    qtbot.wait(300)

    assert checker.calls == 0
    assert not window._update_scheduler.enabled
    assert "Safe Mode" in window.settings_controls.update_check_status.text()


def test_a_running_job_defers_the_check_until_it_ends(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    busy = [True]
    checker = FakeChecker(_newer_prerelease())
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        update_state_path=tmp_path / "data" / STATE_FILE_NAME,
        update_checker_factory=checker.factory,
    )
    qtbot.addWidget(window)
    # A scan, Full Auto or a maintenance action counts as a job.
    monkeypatch.setattr(window, "_has_active_job", lambda **_flags: busy[0])
    deferrals: list[object] = []
    window._update_scheduler.deferred.connect(deferrals.append)

    qtbot.waitUntil(lambda: len(deferrals) >= 2, timeout=30_000)
    assert checker.calls == 0

    busy[0] = False
    qtbot.waitUntil(
        lambda: not window.job_surface_controller.update_notice_button.isHidden(), timeout=30_000
    )
    assert checker.calls == 1


def test_a_failed_scheduled_check_is_quiet_and_retried_later(qtbot: Any, tmp_path: Path) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    checker = FakeChecker(ProviderHttpError("down", status=503, retryable=True))
    window = _window(qtbot, tmp_path, checker, state_path=state)

    qtbot.waitUntil(
        lambda: (
            "Scheduled update check unavailable"
            in window.settings_controls.update_check_status.text()
        ),
        timeout=30_000,
    )

    assert "trying again at" in window.settings_controls.update_check_status.text()
    assert "HTTP 503" in window.settings_controls.update_check_status.toolTip()
    # Quiet: no message box at all (a scheduled check never opens a dialog).
    assert not window.findChildren(QMessageBox)
    assert not window._operation_message_boxes
    assert window.job_surface_controller.update_notice_button.isHidden()
    assert UpdateCheckStateStore(state).load().record("prerelease").failures == 1
    remaining = window._update_scheduler.next_decision_ms
    assert remaining is not None and remaining > 60_000  # the 15-minute backoff, not a loop
    qtbot.wait(200)
    assert checker.calls == 1


def test_the_remembered_result_is_shown_at_start(qtbot: Any, tmp_path: Path) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    UpdateCheckStateStore(state).record_success(
        "prerelease",
        _newer_prerelease(),
        at=datetime.now(UTC) - timedelta(hours=1),
        trigger="scheduled",
    )
    checker = FakeChecker(_current())
    window = _window(qtbot, tmp_path, checker, state_path=state)

    assert not window.job_surface_controller.update_notice_button.isHidden()
    assert window.settings_controls.open_update_page_button.isEnabled()
    assert "(last check)" in window.settings_controls.update_check_status.text()
    qtbot.wait(200)
    assert checker.calls == 0  # an hour ago: not due


def test_a_remembered_release_that_is_not_newer_is_not_announced(
    qtbot: Any, tmp_path: Path
) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    UpdateCheckStateStore(state).record_success(
        "prerelease",
        _newer_prerelease("0.7.0"),
        at=datetime.now(UTC) - timedelta(hours=1),
        trigger="scheduled",
    )
    window = _window(qtbot, tmp_path, FakeChecker(_current()), state_path=state)

    assert window.job_surface_controller.update_notice_button.isHidden()
    assert not window.settings_controls.open_update_page_button.isEnabled()


def test_the_explicit_check_is_recorded_for_the_schedule(qtbot: Any, tmp_path: Path) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    UpdateCheckStateStore(state).record_success(
        "prerelease", _current(), at=datetime.now(UTC) - timedelta(hours=1), trigger="scheduled"
    )
    checker = FakeChecker(_newer_prerelease())
    window = _window(qtbot, tmp_path, checker, state_path=state)

    window.settings_controls.check_updates_button.click()
    qtbot.waitUntil(lambda: window._maintenance_thread is None, timeout=30_000)

    assert checker.calls == 1
    assert (
        window.settings_controls.update_check_status.text()
        == "A newer pre-release v9.9.9 is available."
    )
    assert window.settings_controls.open_update_page_button.isEnabled()
    assert not window.job_surface_controller.update_notice_button.isHidden()
    record = UpdateCheckStateStore(state).load().record("prerelease")
    assert record.trigger == "manual" and record.result == _newer_prerelease()
    qtbot.wait(200)
    assert checker.calls == 1  # the schedule counts it: nothing more is due


def test_the_users_check_supersedes_a_running_scheduled_one_and_planning_resumes(
    qtbot: Any, tmp_path: Path
) -> None:
    # The scheduled check ends after the user's (its discarded outcome arrives last).
    checker = FakeChecker(_current(), delays=[1.5, 0.1])
    window = _window(qtbot, tmp_path, checker)
    qtbot.waitUntil(checker.entered.is_set, timeout=30_000)
    assert window._update_scheduler.running

    # The button stays usable while the scheduled check runs.
    assert window.settings_controls.check_updates_button.isEnabled()
    window.settings_controls.check_updates_button.click()
    qtbot.waitUntil(
        lambda: window._maintenance_thread is None and not window._update_scheduler.running,
        timeout=30_000,
    )

    assert checker.calls == 2
    assert window.settings_controls.update_check_status.text() == "This installation is current."
    remaining = window._update_scheduler.next_decision_ms
    assert remaining is not None and remaining > 60_000


def test_closing_the_window_cancels_a_running_scheduled_check(qtbot: Any, tmp_path: Path) -> None:
    state = tmp_path / "data" / STATE_FILE_NAME
    checker = FakeChecker(_current(), block_until_cancelled=True)
    window = _window(qtbot, tmp_path, checker, state_path=state)
    qtbot.waitUntil(checker.entered.is_set, timeout=30_000)

    assert window.close()
    qtbot.waitUntil(checker.cancelled.is_set, timeout=30_000)
    assert not window._update_scheduler.enabled
    assert window._update_scheduler.next_decision_ms is None
    # A cancelled check is neither a result nor a failure.
    assert UpdateCheckStateStore(state).load().record("prerelease").failures == 0
