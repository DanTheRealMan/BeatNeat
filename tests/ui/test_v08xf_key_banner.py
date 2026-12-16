"""0.8.x (unreleased), part F (F3): a rejected provider key is a banner pointing to its setting.

Example: AcoustID refused every lookup ("invalid API key", error 4): the stored key had been
overwritten, and nothing said so. Now a rejected key (AcoustID, Discogs or Plex) shows a warning
banner with the button that opens its Store Key setting; storing a new key ends it. Synthetic:
a temporary database and a fake rejection, never a real key.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton

from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers import acoustid
from beatneat.providers.credential_health import CREDENTIALS
from beatneat.providers.credentials import ACOUSTID_USER_KEY_REFERENCE
from beatneat.ui import maintenance_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_banners import PROVIDER_KEY_PREFIX


def _flush(ms: int = 20) -> None:
    QCoreApplication.processEvents()
    QTest.qWait(ms)


def test_a_rejected_acoustid_key_is_a_banner_to_its_store_key_button(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    try:
        window.banners.follow_provider_credentials()
        assert window.banners.banner(PROVIDER_KEY_PREFIX + "acoustid") is None
        CREDENTIALS.rejected(
            "acoustid", secret="synthetic", reason="invalid API key (AcoustID error 4)"
        )
        window.banners.check_provider_credentials()
        banner = window.banners.banner(PROVIDER_KEY_PREFIX + "acoustid")
        assert window.settings_controls.acoustid_credential_status.text() == "Rejected"
        index = window.settings_workspace.group_index
        identification = next(
            index.item(row)
            for row in range(index.count())
            if "Identification" in index.item(row).text()
        )
        assert "needs attention" in identification.toolTip()
        assert banner is not None
        assert banner.objectName() == "providerKeyRejectedBanner"
        button = banner.findChild(QPushButton, "acoustidKeyRejectedSettingsButton")
        assert button is not None and button.text() == "Open AcoustID settings"
        button.click()
        _flush()
        assert window.navigation.currentRow() == Workspace.SETTINGS
        store = window.findChild(QPushButton, "storeAcoustidCredentialButton")
        assert store is not None and window.focusWidget() is store
        # A key that works again (or a new one stored) removes the banner.
        CREDENTIALS.accepted("acoustid")
        window.banners.check_provider_credentials()
        assert window.banners.banner(PROVIDER_KEY_PREFIX + "acoustid") is None
        assert window.settings_controls.acoustid_credential_status.text() == "Not set"
    finally:
        window.close()
    # The window's close stops the check.
    assert not window.banners._key_timer.isActive()


def test_storing_a_new_key_clears_the_rejection(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        CREDENTIALS.rejected("discogs", secret="synthetic", reason="key refused (HTTP 401)")
        window.banners.provider_credentials(CREDENTIALS.snapshot())
        assert window.banners.banner(PROVIDER_KEY_PREFIX + "discogs") is not None
        window.maintenance_controller._forget_rejected_key("discogs")
        assert window.banners.banner(PROVIDER_KEY_PREFIX + "discogs") is None
        assert CREDENTIALS.snapshot()["rejected"] == []
    finally:
        window.close()


def test_personal_key_settings_show_status_and_open_the_get_key_page(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored: dict[str, str] = {}
    opened: list[str] = []

    class Credentials:
        def resolve(self, reference: str) -> str | None:
            return stored.get(reference)

    monkeypatch.setattr(acoustid, "SecureCredentialResolver", Credentials)

    def enter(dialog: QDialog) -> int:
        get_key = dialog.findChild(QPushButton, "getAcoustidUserKeyButton")
        assert get_key is not None
        get_key.click()
        edit = dialog.findChild(QLineEdit)
        assert edit is not None and edit.echoMode() == QLineEdit.EchoMode.Password
        edit.setText("synthetic-personal-key")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", enter)
    monkeypatch.setattr(maintenance_controller, "store_keyring_secret", stored.__setitem__)
    monkeypatch.setattr(
        maintenance_controller.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toString()),
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    try:
        _flush()
        status = window.findChild(QLabel, "acoustidUserKeyStatusLabel")
        assert status is not None and status.text() == "Not set"
        assert "Fingerprint lookups are paused" in status.toolTip()
        assert status.accessibleDescription().endswith(status.toolTip())
        policy = window.findChild(QLabel, "acoustidUserKeyPolicyLabel")
        assert policy is not None and policy.isHidden()  # Online identification is off.
        store = window.findChild(QPushButton, "storeAcoustidUserKeyButton")
        assert store is not None
        store.click()
        assert opened == ["https://acoustid.org/api-key"]
        assert stored == {ACOUSTID_USER_KEY_REFERENCE: "synthetic-personal-key"}
        assert status.text() == "Set"
        assert "synthetic-personal-key" not in status.text()
        assert not window._user_settings.acoustid_contributions_enabled
    finally:
        window.close()
