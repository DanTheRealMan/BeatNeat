"""0.8.58: a read-only window stores and clears keys without taking over writing.

A read-only window could not store the AcoustID user key while the automation server held the
database writer lease. The credential store needs no lease: a read-only window now stores and
clears keys itself, shows the stored state at once, and saves a reference the key needs through
the automation server when that server holds the lease.

Everything is synthetic: temporary databases, a second engine holding the lease as the server
would, an in-memory credential store (never Windows Credential Manager), a fake server client and
a made-up key value that no assertion prints.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QInputDialog, QLabel, QMessageBox, QPushButton
from sqlalchemy import event

from beatneat.application import credential_test
from beatneat.application.media_server_settings import MediaServerConnection
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease
from beatneat.providers import acoustid
from beatneat.providers.credentials import SecureCredentialResolver
from beatneat.providers.http import HttpResponse
from beatneat.ui.assistant_settings import AssistantSettingsGroup
from beatneat.ui.credential_writes import SAVED_ON_SERVER, WAITS_FOR_SAVE
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.settings_credentials import CredentialStatusLabel
from beatneat.ui.settings_layout import GROUP_KEYS

# A made-up value with the GitHub token's form (letters, digits and underscores).
_SYNTHETIC_KEY = "synthetic_key_" + "0" * 26
_WAIT_MS = 10_000


class _MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.entries.pop((service, username), None) is None:
            raise PasswordDeleteError("missing")


@dataclass
class _ReadOnly:
    window: MainWindow
    writer: DesktopWriter
    lease: WriterLease
    store: _MemoryKeyring
    attempted: list[str]


@pytest.fixture
def read_only(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_ReadOnly]:
    previous = keyring.get_keyring()
    store = _MemoryKeyring()
    keyring.set_keyring(store)
    # The key status reads the in-memory store (tests/conftest.py patches it to "no key").
    monkeypatch.setattr(acoustid, "SecureCredentialResolver", SecureCredentialResolver)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kw: (_SYNTHETIC_KEY, True))
    monkeypatch.setattr(
        "beatneat.ui.maintenance_controller.ask_acoustid_user_key",
        lambda *_: (_SYNTHETIC_KEY, True),
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kw: QMessageBox.StandardButton.Yes
    )
    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    attempted: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        verb = statement.lstrip()[:8].upper()
        if verb.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")) and (
            "writer_leases" not in statement
        ):
            attempted.append(statement.split("\n", 1)[0][:120])

    def no_recovery() -> int:
        raise AssertionError("a read-only window must not recover")

    try:
        assert server.start()
        writer = DesktopWriter(lease, recover=no_recovery)
        assert writer.start() is False
        window = MainWindow(create_session_factory(desktop_engine), user_settings=UserSettings())
        qtbot.addWidget(window)
        window.attach_database_writer(writer)
        window.show()
        _flush(qtbot)
        event.listen(desktop_engine, "before_cursor_execute", record, insert=True)
        yield _ReadOnly(window, writer, lease, store, attempted)
    finally:
        if event.contains(desktop_engine, "before_cursor_execute", record):
            event.remove(desktop_engine, "before_cursor_execute", record)
        keyring.set_keyring(previous)
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


def _flush(qtbot: Any) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(20)


def _click(window: MainWindow, name: str) -> None:
    button = window.findChild(QPushButton, name)
    assert button is not None and button.isEnabled(), name
    button.click()


def _texts(window: MainWindow) -> str:
    return " ".join(
        f"{label.text()} {label.toolTip()} {label.accessibleDescription()}"
        for label in window.findChildren(QLabel)
    )


def _still_read_only(state: _ReadOnly) -> None:
    assert state.writer.state == "read_only"
    assert not state.lease.held  # nothing took over writing
    assert state.attempted == []  # and nothing tried to write the database


def test_waiting_for_save_does_not_assume_a_reachable_server() -> None:
    assert "Take over writing" not in WAITS_FOR_SAVE
    assert "Save" in WAITS_FOR_SAVE and "can write" in WAITS_FOR_SAVE


def test_a_read_only_window_stores_and_clears_keys_without_taking_over_writing(
    qtbot: Any, read_only: _ReadOnly, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = read_only.window
    lease_controller = window.writer_lease_controller
    # No automation server to ask: a reference waits for this window's next Save.
    monkeypatch.setattr(lease_controller, "tool_server_holder", lambda: None)
    assert window.database_writer_state == "read_only"

    _click(window, "storeAcoustidUserKeyButton")
    _flush(qtbot)
    assert ("beatneat", "acoustid-user") in read_only.store.entries
    assert window.settings_controls.acoustid_user_key_status.text() == "Set"  # at once

    github = window.settings_controls.update_check_settings
    _click(window, "storeGithubTokenButton")
    _flush(qtbot)
    assert ("beatneat", "github") in read_only.store.entries
    assert github.github_token_status.text() == "Set"
    assert WAITS_FOR_SAVE in github.github_token_status.toolTip()

    _click(window, "removeGithubTokenButton")
    _flush(qtbot)
    assert ("beatneat", "github") not in read_only.store.entries
    assert github.github_token_status.text() == "Not set"

    _still_read_only(read_only)
    assert _SYNTHETIC_KEY not in _texts(window)
    assert _SYNTHETIC_KEY not in window.status_label.text()


@dataclass
class _Server:
    calls: list[tuple[str, dict[str, Any]]]

    def call(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        return {}


def test_a_reference_the_key_needs_is_saved_through_the_automation_server(
    qtbot: Any, read_only: _ReadOnly, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = read_only.window
    lease_controller = window.writer_lease_controller
    holder = read_only.writer.holder_record
    assert holder is not None
    server = _Server([])
    monkeypatch.setattr(lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(
        lease_controller,
        "connect_tool_server",
        lambda *, expected_holder=None: server if expected_holder is holder else None,
    )
    assert window._user_settings.acoustid_credential_ref is None

    _click(window, "storeAcoustidCredentialButton")
    _click(window, "storePlexCredentialButton")
    qtbot.waitUntil(lambda: len(server.calls) == 2, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: not window.credential_references.busy, timeout=_WAIT_MS)
    _flush(qtbot)

    assert server.calls == [
        (
            "settings.update",
            {"changes": {"acoustid_credential_ref": "keyring:beatneat/acoustid"}},
        ),
        ("settings.update", {"changes": {"plex_credential_ref": "keyring:beatneat/plex"}}),
    ]
    assert ("beatneat", "acoustid") in read_only.store.entries
    assert ("beatneat", "plex") in read_only.store.entries
    assert window._user_settings.acoustid_credential_ref == "keyring:beatneat/acoustid"
    assert window._user_settings.plex_credential_ref == "keyring:beatneat/plex"
    status = window.settings_controls.acoustid_credential_status
    assert status.text() == "Set" and SAVED_ON_SERVER in status.toolTip()
    # Only the reference went to the server; the key went to the credential store alone.
    assert _SYNTHETIC_KEY not in repr(server.calls)
    assert _SYNTHETIC_KEY not in _texts(window)
    _still_read_only(read_only)


def test_test_key_is_immediate_read_only_and_cancellable(
    qtbot: Any, read_only: _ReadOnly, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = read_only.window
    monkeypatch.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
    started, stopped = Event(), Event()
    requests = []
    stall = Event()

    class FakeTransport:
        def send(self, request):
            requests.append(request)
            if stall.is_set():
                started.set()
                for _ in range(100):
                    if request.is_cancelled():
                        stopped.set()
                        break
                    stopped.wait(0.02)
            return HttpResponse(200, {}, b'{"login":"synthetic-listener"}')

    monkeypatch.setattr(credential_test, "UrllibTransport", lambda **_kwargs: FakeTransport())
    button_name = "githubTokenStatusLabelTestButton"
    button = window.findChild(QPushButton, button_name)
    assert button is not None and not button.isEnabled()
    _click(window, "storeGithubTokenButton")
    assert button.isEnabled()
    status = window.settings_controls.update_check_settings.github_token_status

    # Safe Mode sends nothing, whatever the key.
    window._safe_mode = True
    _click(window, button_name)
    assert "Safe Mode sends nothing" in status.text() and requests == []
    window._safe_mode = False

    # Network privacy is off here: GitHub follows update checks, which do not wait for it.
    assert not window._user_settings.online_lookup_enabled
    _click(window, button_name)
    qtbot.waitUntil(lambda: "account synthetic-listener" in status.text(), timeout=_WAIT_MS)
    qtbot.waitUntil(button.isEnabled, timeout=_WAIT_MS)
    assert len(requests) == 1
    requests.clear()
    stall.set()

    _click(window, button_name)
    qtbot.waitUntil(started.is_set, timeout=_WAIT_MS)
    assert button.text() == "Cancel"
    assert "Testing" in status.text()
    _click(window, button_name)
    qtbot.waitUntil(stopped.is_set, timeout=_WAIT_MS)
    qtbot.waitUntil(button.isEnabled, timeout=_WAIT_MS)
    assert "Test cancelled." in status.text()
    stall.clear()

    _click(window, button_name)
    qtbot.waitUntil(lambda: "account synthetic-listener" in status.text(), timeout=_WAIT_MS)
    assert len(requests) == 2
    assert _SYNTHETIC_KEY not in _texts(window)
    _still_read_only(read_only)


def test_every_stored_key_row_has_a_test_button(read_only: _ReadOnly) -> None:
    window = read_only.window
    for key in GROUP_KEYS:  # the deferred groups (AudD, the Assistant) build when opened
        assert window.settings_workspace.open_group(key) is not None
    _flush_events()
    statuses = window.findChildren(CredentialStatusLabel)
    names = {status.objectName() for status in statuses}
    # AcoustID (both keys), Discogs, the four artwork sources, Plex, GitHub, AudD, the
    # Assistant and the four media servers.
    assert len(names) >= 15, sorted(names)
    assert {"auddPrepaidKeyStatus", "assistantKeyStatusLabel"} <= names, sorted(names)
    for name in names:
        button = window.findChild(QPushButton, f"{name}TestButton")
        assert button is not None, name
        smallest = button.minimumSizeHint()
        assert smallest.width() >= button.sizeHint().width() and smallest.height() >= 24
        if name == "navidromeMediaServerCredentialStatus":
            assert button.text() == "Check connection"
            assert button.accessibleName() == "Check Navidrome connection"
        else:
            assert button.text() == "Test"
            assert button.accessibleName().startswith("Test ")
    _still_read_only(read_only)


def _flush_events() -> None:
    for _ in range(3):
        QCoreApplication.processEvents()


def test_each_key_test_follows_its_features_network_rule(read_only: _ReadOnly) -> None:
    """Network privacy off: an identification key is blocked; Plex, GitHub, the Assistant and
    the media servers follow their own switches (the unsaved draft can only turn them off)."""

    from beatneat.application.credential_test import (
        ASSISTANT_OFF,
        NETWORK_PRIVACY_OFF,
        network_block,
    )

    window = read_only.window
    for key in GROUP_KEYS:
        assert window.settings_workspace.open_group(key) is not None
    _flush_events()
    buttons = {button._label: button for button in window.settings_controls._credential_tests}
    assert not window._user_settings.online_lookup_enabled

    def blocked(label: str) -> str | None:
        settings, provider = buttons[label]._snapshot()
        return network_block(settings, provider)

    assert blocked("Discogs") == NETWORK_PRIVACY_OFF
    assert blocked("AcoustID application") == NETWORK_PRIVACY_OFF
    assert blocked("Plex") is None
    assert blocked("GitHub") is None

    # The Assistant: its saved switch is on; turning it off in the draft blocks its key.
    assistant = window.settings_controls.assistant_settings
    assert window._user_settings.assistant_enabled
    group = (
        assistant
        if isinstance(assistant, AssistantSettingsGroup)
        else next(
            source.editors
            for source in getattr(assistant, "_forms", ())
            if isinstance(source.editors, AssistantSettingsGroup)
        )
    )
    group.provider.setCurrentIndex(group.provider.findData("claude"))
    assert blocked("Assistant") is None
    group.enabled.setChecked(False)
    assert blocked("Assistant") == ASSISTANT_OFF

    # A media server: checked in the draft but off in the saved settings stays blocked.
    rows = {
        row.server: row
        for row in window.settings_controls.media_server_settings.credential_test_rows()
    }
    rows["jellyfin"].url.setText("https://jellyfin.example.test")
    rows["jellyfin"].enabled.setChecked(True)
    assert "Jellyfin is off" in (blocked("Jellyfin") or "")
    window._user_settings = window._user_settings.model_copy(
        update={
            "media_server_jellyfin": MediaServerConnection(
                enabled=True, url="https://jellyfin.example.test"
            )
        }
    )
    assert blocked("Jellyfin") is None
    _still_read_only(read_only)
