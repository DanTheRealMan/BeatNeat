"""0.8.61: Settings names the two AcoustID keys as acoustid.org does, and catches the swap.

Example: the key on acoustid.org's API key page went into the row then
named "AcoustID application key", and AcoustID refused every lookup with error 4. The rows are now
"AcoustID application API key" and "AcoustID user API key", each says where its key comes from
and links to that page, and Change… refuses a key that is already the other one.

Everything is synthetic: temporary databases, an in-memory keyring (never Windows Credential
Manager) and made-up key values that no text in the window may show.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers import acoustid
from beatneat.providers.acoustid import (
    ACOUSTID_APPLICATION_KEY_DESCRIPTION,
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_USER_KEY_DESCRIPTION,
    ACOUSTID_USER_KEY_LABEL,
)
from beatneat.providers.credential_health import CREDENTIALS
from beatneat.providers.credentials import SecureCredentialResolver
from beatneat.ui import maintenance_controller
from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.window_banners import PROVIDER_KEY_PREFIX

_REFERENCE = "keyring:beatneat/acoustid"
_SAME = "synthetic-same-key-0001"
_OTHER = "synthetic-other-key-0002"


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


def _flush() -> None:
    for _ in range(4):
        QCoreApplication.processEvents()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Iterator[_MemoryKeyring]:
    previous = keyring.get_keyring()
    memory = _MemoryKeyring()
    keyring.set_keyring(memory)
    monkeypatch.setattr(acoustid, "SecureCredentialResolver", SecureCredentialResolver)
    try:
        yield memory
    finally:
        keyring.set_keyring(previous)


@pytest.fixture
def window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: _MemoryKeyring
) -> Iterator[MainWindow]:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    engine = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(
        create_session_factory(engine),
        user_settings=UserSettings(acoustid_credential_ref=_REFERENCE),
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    _flush()
    try:
        yield window
    finally:
        window.close()
        engine.dispose()


def _row_label(widget: QWidget) -> SettingsRowLabel:
    node: QWidget | None = widget
    while node is not None:
        layout = node.parentWidget().layout() if node.parentWidget() is not None else None
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(node)
            if isinstance(label, SettingsRowLabel):
                return label
        node = node.parentWidget()
    raise AssertionError(f"no row label for {widget.objectName()}")


def _captions(label: SettingsRowLabel) -> list[str]:
    return [
        caption.text()
        for caption in label.findChildren(QLabel, "settingsRowSummary")
        if caption.parentWidget() is label
    ]


def _texts(window: MainWindow) -> str:
    return "\n".join(
        " ".join((label.text(), label.toolTip(), label.accessibleDescription()))
        for label in window.findChildren(QLabel)
    )


def _banner_words(banner: QWidget) -> str:
    """The banner's words, its line breaks as spaces."""

    return " ".join(" ".join(label.text() for label in banner.findChildren(QLabel)).split())


def _open_sources(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    assert workspace.open_group("identification") is not None
    workspace.install_info_buttons("identification")
    _flush()


def test_the_rows_use_acoustids_names_descriptions_and_links(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(
        maintenance_controller.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )
    _open_sources(window)
    controls = window.settings_controls

    application = _row_label(controls.acoustid_credential_status)
    assert application.text() == ACOUSTID_APPLICATION_KEY_LABEL == "AcoustID application API key"
    assert _captions(application) == [ACOUSTID_APPLICATION_KEY_DESCRIPTION]
    user = _row_label(controls.acoustid_user_key_status)
    assert user.text() == ACOUSTID_USER_KEY_LABEL == "AcoustID user API key"
    assert _captions(user) == [ACOUSTID_USER_KEY_DESCRIPTION]
    assert ACOUSTID_USER_KEY_DESCRIPTION == (
        "Your own API key, shown on acoustid.org's API key page after you sign in."
    )
    assert controls.acoustid_credential_status.accessibleName() == (
        "AcoustID application API key credential status"
    )

    register = window.findChild(QPushButton, "registerAcoustidApplicationButton")
    assert register is not None and register.text() == "Register your own application"
    assert register.minimumHeight() >= 24 and register.accessibleName()
    register.click()
    assert window.findChild(QPushButton, "getAcoustidUserKeyButton") is None

    def open_manual_page(dialog: QDialog) -> int:
        link = dialog.findChild(QPushButton, "getAcoustidUserKeyButton")
        assert link is not None and link.text() == "Open your API key page"
        assert link.minimumHeight() >= 24 and link.accessibleName()
        link.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", open_manual_page)
    window.maintenance_controller.store_acoustid_user_key()
    assert opened == ["https://acoustid.org/new-application", "https://acoustid.org/api-key"]
    assert "https://acoustid.org/new-application" in register.toolTip()
    change = window.findChild(QPushButton, "storeAcoustidCredentialButton")
    assert change is not None
    assert change.accessibleName() == "Change the AcoustID application API key"


def test_change_refuses_the_user_api_key_as_the_application_key(
    window: MainWindow, store: _MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.entries[("beatneat", "acoustid-user")] = _SAME
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kw: (_SAME, True))

    window.maintenance_controller._store_acoustid_credential()

    assert ("beatneat", "acoustid") not in store.entries
    assert warnings == [
        (ACOUSTID_APPLICATION_KEY_LABEL, f"{ACOUSTID_SAME_KEYS_MESSAGE} Nothing was stored.")
    ]
    # A different key is stored as before.
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kw: (_OTHER, True))
    window.maintenance_controller._store_acoustid_credential()
    assert store.entries[("beatneat", "acoustid")] == _OTHER
    assert len(warnings) == 1
    assert _SAME not in _texts(window) and _OTHER not in _texts(window)


def test_a_reference_saved_by_an_earlier_version_needs_no_new_save(
    window: MainWindow, store: _MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = "keyring:mp3-cleaner/acoustid"
    window._user_settings = window._user_settings.model_copy(
        update={"acoustid_credential_ref": saved}
    )
    editor = window.settings_controls.acoustid_credential_setting
    editor.setText(saved)
    store.entries[("mp3-cleaner", "acoustid")] = _SAME
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kw: (_OTHER, True))

    window.maintenance_controller._store_acoustid_credential()

    assert store.entries == {
        ("beatneat", "acoustid"): _OTHER,
        ("mp3-cleaner", "acoustid"): _OTHER,
    }
    assert editor.text() == saved
    assert "Lookups use this application API key at once." in _texts(window)


def test_change_refuses_the_application_key_as_the_user_api_key(
    window: MainWindow, store: _MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.entries[("beatneat", "acoustid")] = _SAME
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(
        maintenance_controller, "ask_acoustid_user_key", lambda *_: (f" {_SAME} ", True)
    )

    window.maintenance_controller.store_acoustid_user_key()

    assert ("beatneat", "acoustid-user") not in store.entries
    assert warnings == [
        (ACOUSTID_USER_KEY_LABEL, f"{ACOUSTID_SAME_KEYS_MESSAGE} Nothing was stored.")
    ]
    assert _SAME not in _texts(window)


def test_the_banner_names_the_refused_key_and_the_swap(window: MainWindow) -> None:
    CREDENTIALS.rejected(
        "acoustid",
        secret="synthetic",
        reason="invalid API key (AcoustID error 4)",
        http_status=400,
        code=4,
        same_keys=True,
    )
    window.banners.provider_credentials(CREDENTIALS.snapshot())
    banner = window.banners.banner(PROVIDER_KEY_PREFIX + "acoustid")
    assert banner is not None
    words = _banner_words(banner)
    assert "AcoustID rejected the application API key" in words
    assert ACOUSTID_SAME_KEYS_MESSAGE in words
    CREDENTIALS.rejected(
        "acoustid",
        secret="synthetic-2",
        reason="invalid user API key (AcoustID error 6)",
        http_status=400,
        code=6,
    )
    window.banners.provider_credentials(CREDENTIALS.snapshot())
    banner = window.banners.banner(PROVIDER_KEY_PREFIX + "acoustid")
    assert banner is not None
    words = _banner_words(banner)
    assert "AcoustID rejected your user API key" in words
    assert "https://acoustid.org/api-key" in words
    assert ACOUSTID_SAME_KEYS_MESSAGE not in words
    QApplication.processEvents()


def test_connect_account_buttons_use_the_dialog_language(request: pytest.FixtureRequest) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_acoustid_link as link

    with using_catalog(load_catalog("fr")):
        # Settings builds the buttons when the window is created.
        window = request.getfixturevalue("window")
        _open_sources(window)
        connect = window.findChild(QPushButton, "connectAcoustidAccountButton")
        change = window.findChild(QPushButton, "storeAcoustidUserKeyButton")
        assert connect.text() == link.ACOUSTID_LINK_CONNECT()
        assert connect.accessibleName() == link.ACOUSTID_LINK_TITLE()
        assert change.text() == link.ACOUSTID_LINK_ENTER()
        assert connect.toolTip() == link.ACOUSTID_LINK_APPROVAL_TIP()


def test_connect_account_shares_the_user_key_row_and_explains_when_blocked(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_sources(window)
    connect = window.findChild(QPushButton, "connectAcoustidAccountButton")
    change = window.findChild(QPushButton, "storeAcoustidUserKeyButton")
    reason = window.findChild(QLabel, "acoustidAccountLinkBlocked")
    assert connect is not None and change is not None and reason is not None
    assert connect.text() == "Connect account…" and change.text() == "Enter a key…"
    assert _row_label(connect) is _row_label(change)
    assert connect.minimumHeight() >= 24 and connect.accessibleName()
    assert change.isEnabled()
    assert connect.isEnabled() and reason.isHidden()

    window.set_safe_mode(True)
    assert not connect.isEnabled()
    assert "Safe Mode" in reason.text() and not reason.isHidden()

    window.set_safe_mode(False)
    assert connect.isEnabled() and reason.isHidden()

    monkeypatch.setattr(
        window.writer_lease_controller,
        "account_connection_hint",
        lambda: "This window is read-only while another window writes.",
    )
    window.maintenance_controller.refresh_busy_controls()
    assert not connect.isEnabled()
    assert "read-only" in reason.text() and not reason.isHidden()


def test_link_also_refuses_an_unsaved_application_reference_to_the_personal_slot(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_sources(window)
    entered: list[str] = []
    monkeypatch.setattr(window, "_show_operation_warning", lambda _, text: entered.append(text))

    def do_not_connect() -> None:
        pytest.fail("Do not create a session for the same slot")

    monkeypatch.setattr(window, "_create_ui_automation_service", do_not_connect)
    window.settings_controls.acoustid_credential_setting.setText(
        acoustid.ACOUSTID_USER_KEY_REFERENCE
    )
    window.maintenance_controller.connect_acoustid_account()
    assert len(entered) == 1 and "own keyring reference" in entered[0]


def test_one_notice_and_one_way_to_change_a_saved_key(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_sources(window)
    controls = window.settings_controls
    notice = controls.acoustid_user_key_policy
    connect = controls.connect_acoustid_account_button
    enter = window.findChild(QPushButton, "storeAcoustidUserKeyButton")
    change = window.findChild(QPushButton, "changeAcoustidUserKeyButton")
    assert enter is not None and change is not None
    missing = {"acoustid_user_key": {"state": "missing"}}
    for online, enabled in ((False, True), (True, False), (True, True)):
        window._user_settings = window._user_settings.model_copy(
            update={"online_lookup_enabled": online, "acoustid_enabled": enabled}
        )
        window.banners.provider_credentials(missing)
        assert notice.isHidden() is not (online and enabled)
    assert notice.text() == (
        "Finding songs by sound needs your own AcoustID key. "
        "Connect your account, it takes a minute."
    )
    assert not enter.isHidden() and not connect.isHidden() and change.isHidden()
    called = []
    monkeypatch.setattr(
        window.maintenance_controller, "connect_acoustid_account", lambda: called.append("connect")
    )
    window.shell._home_destination("acoustid_connect")
    assert called == ["connect"]
    window.banners.provider_credentials({"acoustid_user_key": {"state": "set"}})
    assert notice.isHidden() and enter.isHidden() and connect.isHidden()
    assert not change.isHidden() and change.text() == "Change…"
    menu = change.menu()
    assert menu is not None
    assert [action.text() for action in menu.actions()] == ["Connect account…", "Enter a key…"]
    window.banners.provider_credentials(missing)
    assert change.isHidden() and not enter.isHidden() and not connect.isHidden()


def test_approval_refreshes_the_user_key_row_and_the_window_closes_the_session(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_sources(window)
    closed: list[bool] = []
    refreshed: list[bool] = []
    created: list[bool] = []

    class LinkSession:
        def close_acoustid_link(self) -> None:
            closed.append(True)

    def link_service() -> LinkSession:
        created.append(True)
        return LinkSession()

    monkeypatch.setattr(window, "_create_ui_automation_service", link_service)
    monkeypatch.setattr(
        window.banners, "refresh_provider_credentials", lambda: refreshed.append(True)
    )
    controls = window.settings_controls
    controls.connect_acoustid_account_button.click()
    dialog = window.findChild(AcoustIdLinkDialog)
    assert dialog is not None
    window.maintenance_controller.connect_acoustid_account()
    assert created == [True]
    prior_epoch = window.shell._status_epoch
    dialog.approved.emit()
    assert controls.acoustid_user_key_status.text() == "Set"
    assert window.shell._status_epoch > prior_epoch
    assert refreshed == [True]
    window.close()
    assert closed == [True]
