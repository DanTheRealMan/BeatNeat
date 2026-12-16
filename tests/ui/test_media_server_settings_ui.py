"""Synthetic desktop tests for optional media server connection settings."""

from __future__ import annotations

from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from tests.ui.settings_layout_check import assert_placed

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.credential_test import CredentialTestResult
from beatneat.providers.media_server_http import media_server_credential_reference
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_media_connections_start_off_with_searchable_setting_details(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    fields = []
    for server in ("jellyfin", "emby", "navidrome", "lidarr"):
        field = f"media_server_{server}"
        fields.append(field)
        row = window.findChild(QWidget, f"{server}MediaServerSettings")
        enable = window.findChild(QCheckBox, f"{server}MediaServerEnabled")
        address = window.findChild(QLineEdit, f"{server}MediaServerUrl")
        assert row is not None and row.accessibleName()
        assert enable is not None and enable.accessibleName() and not enable.isChecked()
        assert address is not None and address.accessibleName() and not address.text()
        assert SETTINGS_BY_FIELD[field].control == row.objectName()
        assert field in SETTING_DETAILS
    assert_placed(window, *fields)


def test_store_uses_a_masked_prompt_and_binds_the_key_to_the_typed_address(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import media_server_settings

    window = _window(qtbot, tmp_path)
    address = window.findChild(QLineEdit, "jellyfinMediaServerUrl")
    store = window.findChild(QPushButton, "jellyfinMediaServerStoreCredential")
    status = window.findChild(QLabel, "jellyfinMediaServerCredentialStatus")
    assert address is not None and store is not None and status is not None
    writes: list[tuple[str, str]] = []

    def prompt(_parent: QWidget, _title: str, _label: str, echo: Any) -> tuple[str, bool]:
        assert echo == QLineEdit.EchoMode.Password
        return "test-media-key", True

    monkeypatch.setattr(QInputDialog, "getText", prompt)
    monkeypatch.setattr(
        media_server_settings,
        "store_keyring_secret",
        lambda reference, key: writes.append((reference, key)),
    )

    assert not store.isEnabled()
    address.setText("https://media.example/jellyfin")
    assert store.isEnabled()
    store.click()
    assert writes == [
        (
            media_server_credential_reference("jellyfin", "https://media.example/jellyfin"),
            "test-media-key",
        )
    ]
    assert status.text() == "Set"
    assert "test-media-key" not in window.settings_form.settings_from_controls().model_dump_json()
    removed: list[str] = []
    remove = window.findChild(QPushButton, "jellyfinMediaServerRemoveCredential")
    assert remove is not None

    def delete(reference: str) -> bool:
        removed.append(reference)
        return True

    monkeypatch.setattr(media_server_settings, "delete_keyring_secret", delete)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    remove.click()
    assert removed == []
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    remove.click()
    assert removed == [writes[0][0]]
    assert status.text() == "Not set"
    address.setText("https://different.example/jellyfin?api_key=test-pasted-key")
    assert status.text() == "Not set"
    assert "test-media-key" not in status.text()
    assert not store.isEnabled()
    window.save_settings()
    assert "test-pasted-key" not in window.settings_save_status.text()


def test_navidrome_mapping_editor_validates_and_preserves_settings(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import media_server_settings

    window = _window(qtbot, tmp_path)
    enable = window.findChild(QCheckBox, "navidromeMediaServerEnabled")
    field = window.findChild(QLineEdit, "navidromeMediaServerUsername")
    folders = window.findChild(QPushButton, "navidromeMediaServerFolders")
    assert enable is not None and field is not None and folders is not None
    enable.setChecked(True)
    field.setText("test-account")

    def edit(dialog: QDialog) -> int:
        table = dialog.findChild(QTableWidget, "mediaServerFolderMappings")
        add = dialog.findChild(QPushButton, "mediaServerAddFolderMapping")
        buttons = dialog.findChild(QDialogButtonBox)
        error = dialog.findChild(QLabel, "mediaServerFolderMappingProblem")
        assert table is not None and add is not None and buttons is not None and error is not None
        add.click()
        for column, text in enumerate((r"M:\Music", "unknown", "Jazz")):
            table.setItem(0, column, QTableWidgetItem(text))
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.click()
        assert "positive number" in error.text()
        assert dialog.result() == QDialog.DialogCode.Rejected
        table.setItem(0, 1, QTableWidgetItem("3"))
        ok.click()
        return dialog.result()

    monkeypatch.setattr(media_server_settings._FolderMappingsDialog, "exec", edit)
    folders.click()
    assert "1" in folders.text()
    window.save_settings()

    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    connection = reloaded.settings_form.settings_from_controls().media_server_navidrome
    assert connection.username == "test-account"
    assert [mapping.model_dump() for mapping in connection.mappings] == [
        {"local_root": r"M:\Music", "library_id": 3, "server_folder": "Jazz"}
    ]


def test_navidrome_settings_open_only_when_enabled_and_check_the_saved_connection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import credential_test

    window = _window(qtbot, tmp_path)
    row = window.findChild(QWidget, "navidromeMediaServerSettings")
    enable = window.findChild(QCheckBox, "navidromeMediaServerEnabled")
    url = window.findChild(QLineEdit, "navidromeMediaServerUrl")
    username = window.findChild(QLineEdit, "navidromeMediaServerUsername")
    check = window.findChild(QPushButton, "navidromeMediaServerCredentialStatusTestButton")
    status = window.findChild(QLabel, "navidromeMediaServerCredentialStatus")
    assert row and enable and url and username and check and status
    assert enable.isVisibleTo(row)
    assert not url.isVisibleTo(row)
    assert not username.isVisibleTo(row)
    assert not check.isVisibleTo(row)
    assert not check.isEnabled()

    requests = []
    main_thread = get_ident()

    def fake_test(settings: UserSettings, provider: str, **_kwargs: Any) -> CredentialTestResult:
        assert get_ident() != main_thread
        assert provider == "navidrome"
        assert settings.media_server_navidrome.enabled
        requests.append(settings.media_server_navidrome)
        return CredentialTestResult(
            provider="navidrome", status="missing_credential", message="Store a player API key."
        )

    check.click()
    assert requests == []
    enable.setChecked(True)
    assert url.isVisibleTo(row) and username.isVisibleTo(row)
    assert check.isVisibleTo(row)
    assert check.text() == "Check connection"
    assert check.accessibleName() == "Check Navidrome connection"
    url.setText("https://music.example/navidrome")
    username.setText("test-operator")
    window.save_settings()
    monkeypatch.setattr(credential_test, "test_stored_credential", fake_test)

    window._safe_mode = True
    check.click()
    assert "Safe Mode" in status.text()
    assert requests == []
    window._safe_mode = False
    check.click()
    qtbot.waitUntil(lambda: "Store a player API key." in status.text())
    assert len(requests) == 1
    assert requests[0].url == "https://music.example/navidrome"
    assert requests[0].username == "test-operator"

    enable.setChecked(False)
    assert not check.isVisibleTo(row) and not check.isEnabled()
    check.click()
    assert len(requests) == 1


def test_navidrome_stores_only_a_masked_player_key_for_an_allowed_address(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import media_server_settings

    window = _window(qtbot, tmp_path)
    enable = window.findChild(QCheckBox, "navidromeMediaServerEnabled")
    address = window.findChild(QLineEdit, "navidromeMediaServerUrl")
    store = window.findChild(QPushButton, "navidromeMediaServerStoreCredential")
    status = window.findChild(QLabel, "navidromeMediaServerCredentialStatus")
    assert enable and address and store and status
    writes: list[tuple[str, str]] = []
    key = "nds_" + "T" * 22
    replies = iter((("synthetic-password", False), (key, True), (key, False)))

    def prompt(
        _parent: QWidget, title: str, label: str, echo: QLineEdit.EchoMode
    ) -> tuple[str, bool]:
        assert "player API key" in title and "player API key" in label
        assert echo == QLineEdit.EchoMode.Password
        secret, safe_mode = next(replies)
        window._safe_mode = safe_mode
        return secret, True

    monkeypatch.setattr(QInputDialog, "getText", prompt)
    monkeypatch.setattr(
        media_server_settings,
        "store_keyring_secret",
        lambda reference, secret: writes.append((reference, secret)),
    )
    enable.setChecked(True)
    address.setText("http://8.8.8.8:4533")
    assert not store.isEnabled()
    address.setText("http://192.168.1.20:4533")
    assert store.isEnabled()
    address.setText("https://music.example/navidrome")
    assert store.isEnabled()

    store.click()
    assert not writes
    assert "Players & API keys" in status.text()
    assert "synthetic-password" not in status.text()
    store.click()
    assert not writes
    window._safe_mode = False
    store.click()
    assert writes == [
        (media_server_credential_reference("navidrome", "https://music.example/navidrome"), key)
    ]
    assert status.text() == "Set"
    assert key not in status.toolTip()
    assert key not in window.settings_form.settings_from_controls().model_dump_json()


def test_navidromes_own_certificate_is_shown_and_trusted_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from beatneat.application import jriver_library

    window = _window(qtbot, tmp_path)
    controls = window.settings_controls.media_server_settings
    enable = window.findChild(QCheckBox, "navidromeMediaServerEnabled")
    address = window.findChild(QLineEdit, "navidromeMediaServerUrl")
    show = window.findChild(QPushButton, "navidromeShowCertificate")
    assert enable and address and show
    enable.setChecked(True)
    address.setText("https://192.168.1.20:4533")
    assert show.isHidden()
    controls.navidrome_tested(False)
    assert show.isHidden()
    controls.navidrome_tested(True)
    assert not show.isHidden()

    facts = {
        "fingerprint": "AB:" * 31 + "AB",
        "sha256": "ab" * 32,
        "subject": "CN=music",
        "names": ["music.home"],
        "not_before": "2026-01-01T00:00:00+00:00",
        "not_after": "2028-01-01T00:00:00+00:00",
        "host_name_matches": False,
        "can_trust": True,
    }
    monkeypatch.setattr(jriver_library, "certificate_document", lambda view, now: dict(facts))
    shown: list[str] = []
    answer = ["Cancel"]

    def choose(box: QMessageBox) -> int:
        shown.append(box.informativeText())
        button = next(b for b in box.buttons() if b.text().replace("&", "") == answer[0])
        button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", choose)
    show.click()
    qtbot.waitUntil(lambda: len(shown) == 1)
    assert facts["fingerprint"] in shown[0] and "another name" in shown[0]
    assert not controls.jriver.certificates.values() and not show.isHidden()

    answer[0] = "Trust this certificate"
    qtbot.waitUntil(lambda: not controls._navidrome_runner.busy)
    show.click()
    qtbot.waitUntil(lambda: bool(controls.jriver.certificates.values()))
    (trusted,) = window.settings_form.settings_from_controls().media_server_trusted_certificates
    assert (trusted.server, trusted.url) == ("navidrome", "https://192.168.1.20:4533")
    assert trusted.sha256 == "ab" * 32 and trusted.other_name
    assert show.isHidden()


def test_editing_navidrome_address_discards_a_pending_check_without_a_key(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.media_server_settings import NavidromeConnection

    window = _window(qtbot, tmp_path)
    connection = NavidromeConnection(
        enabled=True, url="https://old.example/navidrome", username="test-operator"
    )
    window._user_settings = window._user_settings.model_copy(
        update={"media_server_navidrome": connection}
    )
    window.settings_controls.media_server_settings.set_values(window._user_settings)
    address = window.findChild(QLineEdit, "navidromeMediaServerUrl")
    check = window.findChild(QPushButton, "navidromeMediaServerCredentialStatusTestButton")
    status = window.findChild(QLabel, "navidromeMediaServerCredentialStatus")
    assert address and check and status

    entered, release = Event(), Event()

    def pending_test(settings: UserSettings, provider: str, **kwargs: Any) -> CredentialTestResult:
        assert provider == "navidrome"
        assert settings.media_server_navidrome.url == connection.url
        entered.set()
        assert release.wait(10)
        assert kwargs["is_cancelled"]()
        return CredentialTestResult(
            provider="navidrome", status="missing_credential", message="Old address result."
        )

    monkeypatch.setattr("beatneat.application.credential_test.test_stored_credential", pending_test)
    check.click()
    try:
        qtbot.waitUntil(entered.is_set)
        assert check.text() == "Cancel"
        address.setText("https://new.example/navidrome")
    finally:
        release.set()
    qtbot.waitUntil(check.isEnabled)
    assert check.text() == "Check connection"
    assert status.text() == "Not set"


def test_lidarr_check_runs_off_thread_and_ignores_an_edited_connection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    address = window.findChild(QLineEdit, "lidarrMediaServerUrl")
    enable = window.findChild(QCheckBox, "lidarrMediaServerEnabled")
    check = window.findChild(QPushButton, "checkLidarrTagSettings")
    status = window.findChild(QLabel, "lidarrTagSettingsStatus")
    assert address is not None and enable is not None and check is not None and status is not None
    address.setText("https://media.example/lidarr")
    enable.setChecked(True)
    window.save_settings()
    entered, release = Event(), Event()
    main_thread = get_ident()

    def fake_check() -> dict[str, str]:
        assert get_ident() != main_thread
        entered.set()
        assert release.wait(10)
        return {
            "status": "warning",
            "message": "Lidarr may retag music in a mapped folder.",
            "ignored": "raw remote detail",
        }

    monkeypatch.setattr(
        window,
        "_create_ui_automation_service",
        lambda: SimpleNamespace(check_lidarr_tag_settings=fake_check),
    )
    check.click()
    try:
        qtbot.waitUntil(entered.is_set)
        assert not check.isEnabled()
        address.setText("https://other.example/lidarr")
    finally:
        release.set()
    qtbot.waitUntil(check.isEnabled)
    assert status.text() == ""
    check.click()
    assert "Save" in status.text()

    address.setText("https://media.example/lidarr")
    check.click()
    qtbot.waitUntil(lambda: "may retag" in status.text())
    assert "raw remote detail" not in status.text()
