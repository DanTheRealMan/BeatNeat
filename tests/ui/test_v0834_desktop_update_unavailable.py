"""Desktop for 0.8.34 (part SC): an update check GitHub cannot answer says why it is unavailable.

Before, the desktop's explicit check showed only "Update check unavailable · verify the network
connection and try again" for any failed GitHub request (a redirect because the repository is not
public yet, a GitHub outage), and the scheduled check "Scheduled update check unavailable". The
real checker now names the cause (``UpdateCheckError`` kind ``unavailable``) and the status line
shows it. GitHub is a fake; no request leaves the process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtWidgets import QMessageBox

from beatneat.application.update_check import JsonRequester, ReleaseUpdateChecker
from beatneat.application.update_schedule import STATE_FILE_NAME
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.ui.main_window import MainWindow

REDIRECT = ProviderHttpError(
    "Provider redirect was rejected.", status=301, retryable=False, failure_kind="policy"
)
CAUSE = (
    "GitHub answered with a redirect (HTTP 301), which update checks never follow: the "
    "repository moved or is not public yet; the check is tried again later."
)


class MovedGitHub:
    """GitHub answering every request with a refused redirect."""

    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        raise REDIRECT

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self.requests.append(request)
        raise REDIRECT


def _window(qtbot: Any, tmp_path: Path, github: MovedGitHub) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        session_factory,
        update_state_path=tmp_path / "data" / STATE_FILE_NAME,
        update_checker_factory=lambda channel: ReleaseUpdateChecker(
            cast(JsonRequester, github), releases=cast(Any, channel)
        ),
    )
    qtbot.addWidget(window)
    return window


def test_the_explicit_check_names_why_github_is_unavailable(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = MovedGitHub()
    window = _window(qtbot, tmp_path, github)
    failures: list[tuple[str, str, tuple[str, ...]]] = []
    monkeypatch.setattr(
        window,
        "_show_operation_failure",
        lambda title, detail, *, actions=(): failures.append(
            (title, detail, tuple(action.label for action in actions))
        ),
    )

    window.settings_controls.check_updates_button.click()
    qtbot.waitUntil(lambda: window._maintenance_thread is None, timeout=10_000)

    status = window.settings_controls.update_check_status
    assert status.text() == f"Update check unavailable · {CAUSE}"
    assert status.toolTip() == CAUSE
    assert failures == [("Update check unavailable", CAUSE, ("Open Activity",))]
    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [(event.event_type, event.message) for event in reversed(events)] == [
        ("STARTED", "Check for verified updates"),
        ("FAILED", CAUSE),
    ]
    assert github.requests
    record = window._update_scheduler.store.load().record("prerelease")
    assert record.failures == 1 and record.failure == f"{CAUSE} [unavailable]"
    assert not window.findChildren(QMessageBox)


def test_a_scheduled_check_names_it_quietly(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_STARTUP_DELAY_MS", 0)
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_BUSY_RETRY_MS", 100)
    window = _window(qtbot, tmp_path, MovedGitHub())

    qtbot.waitUntil(
        lambda: CAUSE in window.settings_controls.update_check_status.text(), timeout=30_000
    )

    text = window.settings_controls.update_check_status.text()
    assert text.startswith(f"{CAUSE} · scheduled check, trying again at")
    assert window.settings_controls.update_check_status.toolTip().endswith("[unavailable]")
    assert not window.findChildren(QMessageBox)
