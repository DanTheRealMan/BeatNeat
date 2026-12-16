"""Desktop for 0.7.72 (part C): the optional GitHub token of the update checks.

Settings > Appearance & diagnostics > GitHub token: Store Token… asks for the token in a hidden
field and stores it in the Windows Credential Manager (here an in-memory ``keyring`` module, never
the user's store); the setting holds only the keyring reference. Remove Token removes it after a
confirmation. The desktop's scheduled and explicit checks resolve the saved reference through the
shared path and send the token to ``api.github.com`` only; a token that cannot be used is named
quietly in the status line. GitHub is a fake; no request leaves the process.
"""

from __future__ import annotations

import json
import sys
import types
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtWidgets import (
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QWidget,
)

from beatneat.application.update_check import (
    GITHUB_CREDENTIAL_REFERENCE,
    JsonRequester,
    ReleaseUpdateChecker,
    UpdateCheckResult,
)
from beatneat.application.update_schedule import STATE_FILE_NAME, UpdateCheckStateStore
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.http import HttpRequest, ProviderHttpError
from beatneat.ui import maintenance_controller
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.update_checks import GITHUB_TOKEN_ROW, GITHUB_TOKEN_STATUS_ROW

TOKEN = "github_pat_TESTONLY_" + "Q7w8E9" * 10
_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"


class PasswordDeleteError(Exception):
    pass


class MemoryKeyring:
    def __init__(self, values: dict[tuple[str, str], str] | None = None) -> None:
        self.values = dict(values or {})

    def install(self, monkeypatch: pytest.MonkeyPatch) -> MemoryKeyring:
        errors = types.ModuleType("keyring.errors")
        errors.PasswordDeleteError = PasswordDeleteError  # type: ignore[attr-defined]
        module = types.ModuleType("keyring")
        module.get_password = lambda service, user: self.values.get((service, user))  # type: ignore[attr-defined]
        module.set_password = self._set  # type: ignore[attr-defined]
        module.delete_password = self._delete  # type: ignore[attr-defined]
        module.errors = errors  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "keyring", module)
        monkeypatch.setitem(sys.modules, "keyring.errors", errors)
        return self

    def _set(self, service: str, user: str, value: str) -> None:
        self.values[(service, user)] = value

    def _delete(self, service: str, user: str) -> None:
        if (service, user) not in self.values:
            raise PasswordDeleteError("not found")
        del self.values[(service, user)]


class PrivateGitHub:
    def __init__(self, error: ProviderHttpError | None = None) -> None:
        self.error = error
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        raise AssertionError("the pre-release channel reads only the list")

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            raise ProviderHttpError("Provider returned HTTP 404.", status=404, retryable=False)
        return [
            {
                "tag_name": "v9.9.9",
                "html_url": _PAGE + "v9.9.9",
                "draft": False,
                "prerelease": True,
                "immutable": False,
                "assets": [],
            }
        ]


@pytest.fixture(autouse=True)
def _fast_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_STARTUP_DELAY_MS", 0)
    monkeypatch.setattr(MainWindow, "_UPDATE_CHECK_BUSY_RETRY_MS", 100)


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> PrivateGitHub:
    """The window's own checker (no injected factory), wired to the fake GitHub."""

    fake = PrivateGitHub()

    class Checker(ReleaseUpdateChecker):
        def __init__(
            self,
            requester: object = None,
            *,
            releases: Any = "prerelease",
            github_token: Callable[[], str | None] | None = None,
        ) -> None:
            super().__init__(
                cast(JsonRequester, fake), releases=releases, github_token=github_token
            )

    monkeypatch.setattr(maintenance_controller, "ReleaseUpdateChecker", Checker)
    return fake


@pytest.fixture
def no_dialogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(
            QMessageBox, name, staticmethod(lambda *args, _n=name, **kwargs: shown.append(_n))
        )
    return shown


def _window(
    qtbot: Any,
    tmp_path: Path,
    *,
    settings: UserSettings | None = None,
    state_path: Path | None = None,
) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    if settings is not None:
        with session_factory() as session:
            UserSettingsRepository(session).save(settings)
            session.commit()
    window = MainWindow(session_factory, user_settings=settings, update_state_path=state_path)
    qtbot.addWidget(window)
    return window


def _saved(window: MainWindow) -> UserSettings:
    with window._session_factory() as session:
        return UserSettingsRepository(session).load()


def _visible_texts(window: MainWindow) -> str:
    texts = [label.text() for label in window.findChildren(QLabel)]
    texts += [edit.text() for edit in window.findChildren(QLineEdit)]
    texts += [widget.toolTip() for widget in window.findChildren(QWidget)]
    return "\n".join(texts)


def test_github_credential_row_shows_status_without_the_reference(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    MemoryKeyring({("mp3-cleaner", "github"): TOKEN}).install(monkeypatch)
    window = _window(
        qtbot,
        tmp_path,
        settings=UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE),
    )
    row = window.settings_controls.update_check_settings

    assert row.github_reference.isHidden()
    assert row.store_github_token.text() == "Change…"
    assert row.github_token_status.text() == "Set"
    assert GITHUB_CREDENTIAL_REFERENCE not in row.github_token_status.toolTip()


def test_the_token_row_sits_with_the_update_settings_and_explains_the_token(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.update_check_settings
    reference = SETTINGS_BY_FIELD["github_credential_ref"]

    assert reference.tab == "appearance_diagnostics" and reference.label == GITHUB_TOKEN_ROW
    assert reference.control == group.github_reference.objectName() == "githubCredentialRefEdit"
    assert window.findChild(QLineEdit, "githubCredentialRefEdit") is group.github_reference
    assert window.findChild(QPushButton, "storeGithubTokenButton") is group.store_github_token
    assert window.findChild(QPushButton, "removeGithubTokenButton") is group.remove_github_token
    assert group.github_reference.text() == "" and group.values()["github_credential_ref"] is None
    assert group.github_reference.placeholderText() == GITHUB_CREDENTIAL_REFERENCE
    for widget in (group.github_reference, group.store_github_token, group.remove_github_token):
        assert widget.accessibleName() and widget.toolTip()
        assert widget.minimumSizeHint().height() >= 20
    status = group.github_token_status
    assert status.objectName() == "githubTokenStatusLabel"
    for phrase in (
        "Update checks are anonymous",
        "fine-grained",
        "DanTheRealMan/beatneat",
        "Contents: Read-only",
        "Metadata",
    ):
        assert phrase in status.toolTip(), phrase
    assert status.text() == "Not set"
    assert GITHUB_TOKEN_STATUS_ROW == "GitHub token status"
    details = SETTING_DETAILS["github_credential_ref"]
    for phrase in ("Windows Credential Manager", "api.github.com", "Remove Token", "404"):
        assert phrase in " ".join(details.texts()), phrase
    # 0.8.61 (plain reasons): the related settings name the token row in plain words, never
    # by its setting key.
    for field in ("update_check_schedule", "update_check_releases"):
        assert GITHUB_TOKEN_ROW in SETTING_DETAILS[field].interactions
        assert "github_credential_ref" not in SETTING_DETAILS[field].interactions

    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText("personal access token")
    texts = [results.item(index).text() for index in range(results.count())]
    assert any(text.endswith(GITHUB_TOKEN_ROW) for text in texts), texts


def test_store_token_keeps_it_in_the_credential_store_and_settings_hold_the_reference(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyring = MemoryKeyring().install(monkeypatch)
    asked: list[tuple[Any, ...]] = []

    def ask(*args: Any) -> tuple[str, bool]:
        asked.append(args)
        return TOKEN, True

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(ask))
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.update_check_settings

    group.store_github_token.click()

    # A hidden field (password echo); the token went to the credential store only.
    assert asked and asked[0][3] == QLineEdit.EchoMode.Password
    assert keyring.values == {("mp3-cleaner", "github"): TOKEN}
    assert group.github_reference.text() == GITHUB_CREDENTIAL_REFERENCE
    assert group.github_token_status.text() == "Set"
    assert TOKEN not in _visible_texts(window)

    window.save_settings()

    saved = _saved(window)
    assert saved.github_credential_ref == GITHUB_CREDENTIAL_REFERENCE
    assert TOKEN not in json.dumps(saved.model_dump(mode="json"))
    assert group.github_token_status.text() == "Set"
    assert TOKEN not in _visible_texts(window)
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    assert (
        reloaded.settings_controls.update_check_settings.github_reference.text()
        == GITHUB_CREDENTIAL_REFERENCE
    )


def test_a_value_that_is_not_a_token_or_a_cancel_stores_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyring = MemoryKeyring().install(monkeypatch)
    answers = [("not a token\r\nX: 1", True), (TOKEN, False)]
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *args: answers.pop(0)))
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.update_check_settings

    group.store_github_token.click()
    assert keyring.values == {}
    assert group.github_token_status.text() == "Not set"
    assert "token was not stored" in group.github_token_status.toolTip()
    assert "X: 1" not in group.github_token_status.toolTip()
    assert group.github_reference.text() == ""

    group.store_github_token.click()
    assert keyring.values == {} and group.github_reference.text() == ""


def test_remove_token_removes_it_after_a_confirmation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyring = MemoryKeyring({("mp3-cleaner", "github"): TOKEN}).install(monkeypatch)
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    questions: list[str] = []

    def question(*args: Any) -> QMessageBox.StandardButton:
        questions.append(str(args[2]))
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    window = _window(
        qtbot, tmp_path, settings=UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE)
    )
    group = window.settings_controls.update_check_settings
    assert group.github_token_status.text() == "Set"

    group.remove_github_token.click()  # No: nothing changes
    assert keyring.values and group.github_reference.text() == GITHUB_CREDENTIAL_REFERENCE

    group.remove_github_token.click()  # Yes
    assert keyring.values == {}
    assert group.github_reference.text() == ""
    assert group.github_token_status.text() == "Not set"
    assert all(GITHUB_CREDENTIAL_REFERENCE not in text and TOKEN not in text for text in questions)

    window.save_settings()
    assert _saved(window).github_credential_ref is None
    assert group.github_token_status.text() == "Not set"


def test_the_scheduled_check_resolves_the_saved_reference_and_sends_the_token(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    github: PrivateGitHub,
    no_dialogs: list[str],
) -> None:
    MemoryKeyring({("mp3-cleaner", "github"): TOKEN}).install(monkeypatch)
    state = tmp_path / "data" / STATE_FILE_NAME
    window = _window(
        qtbot,
        tmp_path,
        settings=UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE),
        state_path=state,
    )

    qtbot.waitUntil(
        lambda: not window.job_surface_controller.update_notice_button.isHidden(), timeout=5000
    )

    assert github.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert (
        window.job_surface_controller.update_notice_button.text() == "Pre-release v9.9.9 available"
    )
    text = state.read_text(encoding="utf-8")
    assert TOKEN not in text
    assert json.loads(text)["channels"]["prerelease"]["result"]["authenticated"] is True
    assert TOKEN not in _visible_texts(window)
    assert no_dialogs == []


def test_a_refused_token_is_named_quietly_in_the_status_line(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    github: PrivateGitHub,
    no_dialogs: list[str],
) -> None:
    MemoryKeyring({("mp3-cleaner", "github"): TOKEN}).install(monkeypatch)
    github.error = ProviderHttpError("Provider returned HTTP 401.", status=401, retryable=False)
    window = _window(
        qtbot,
        tmp_path,
        settings=UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE),
        state_path=tmp_path / "data" / STATE_FILE_NAME,
    )

    qtbot.waitUntil(
        lambda: (
            "The GitHub token was refused" in window.settings_controls.update_check_status.text()
        ),
        timeout=5000,
    )

    status = window.settings_controls.update_check_status.text()
    assert "replace it" in status and "trying again at" in status
    assert window.settings_controls.update_check_status.toolTip().endswith("[token_refused]")
    assert no_dialogs == []
    assert TOKEN not in _visible_texts(window)


def test_the_explicit_check_names_a_token_that_is_not_stored(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, github: PrivateGitHub
) -> None:
    MemoryKeyring().install(monkeypatch)  # a reference without a stored token
    window = _window(
        qtbot, tmp_path, settings=UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE)
    )

    window.settings_controls.check_updates_button.click()
    qtbot.waitUntil(lambda: window._maintenance_thread is None, timeout=5000)

    status = window.settings_controls.update_check_status.text()
    assert status.startswith("Update check unavailable · No GitHub token is stored")
    assert github.requests == []  # never an anonymous check in its place
    record = window._update_scheduler.store.load().record("prerelease")
    assert record.failures == 1 and (record.failure or "").endswith("[credential_missing]")


def test_saving_a_new_token_makes_a_scheduled_check_due(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, github: PrivateGitHub
) -> None:
    keyring = MemoryKeyring().install(monkeypatch)
    state = tmp_path / "data" / STATE_FILE_NAME
    anonymous = UpdateCheckResult(
        status="no_release", current_version="0.7.71", channel="prerelease"
    )
    UpdateCheckStateStore(state).record_success(
        "prerelease", anonymous, at=datetime.now(UTC) - timedelta(hours=1), trigger="scheduled"
    )
    window = _window(qtbot, tmp_path, state_path=state)
    qtbot.wait(300)
    assert github.requests == []  # checked an hour ago: the next check is a day away
    remaining = window._update_scheduler.next_decision_ms
    assert remaining is not None and remaining > 60_000

    keyring.values[("mp3-cleaner", "github")] = TOKEN
    window.settings_controls.update_check_settings.github_reference.setText(
        GITHUB_CREDENTIAL_REFERENCE
    )
    window.save_settings()

    qtbot.waitUntil(
        lambda: not window.job_surface_controller.update_notice_button.isHidden(), timeout=5000
    )
    assert github.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"
    stored = UpdateCheckStateStore(state).load().record("prerelease").result
    assert stored is not None and stored.authenticated is True
