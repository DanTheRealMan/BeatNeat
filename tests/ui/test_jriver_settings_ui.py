"""Settings > Plex and media servers > Other media servers: the JRiver rows (0.8.63)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.media_server_settings import TrustedCertificate
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.media_server_jriver import decode_jriver_credential
from beatneat.ui import jriver_settings, media_server_settings
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.jriver_settings import line_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

FIELDS = (
    "media_server_jriver",
    "media_server_trusted_certificates",
    "jriver_update_mode",
    "jriver_moved_files",
    "media_server_history_copy",
    "media_server_request_pace",
)


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_the_jriver_rows_start_off_named_and_placed(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    row = window.findChild(QWidget, "jriverMediaServerSettings")
    enabled = window.findChild(QCheckBox, "jriverMediaServerEnabled")
    address = window.findChild(QLineEdit, "jriverMediaServerUrl")
    assert row is not None and enabled is not None and address is not None
    assert not enabled.isChecked() and not address.text()
    assert address.placeholderText() == "http://127.0.0.1:52199"
    for name in (
        "jriverMediaServerCredentialStatusTestButton",
        "jriverMediaServerCheck",
        "jriverMediaServerSendWaiting",
        "jriverMediaServerCopyHistory",
        "jriverMediaServerStoreCredential",
        "jriverMediaServerRemoveCredential",
        "jriverMediaServerFolders",
    ):
        button = window.findChild(QPushButton, name)
        assert button is not None and button.accessibleName(), name
        assert button.minimumHeight() >= 24, name
    # Test is enabled once a password is stored.
    test = window.findChild(QPushButton, "jriverMediaServerCredentialStatusTestButton")
    assert test is not None and not test.isEnabled()
    for field in FIELDS:
        assert field in SETTING_DETAILS
        control = window.findChild(QWidget, SETTINGS_BY_FIELD[field].control)
        assert control is not None and control.accessibleName(), field
    mode = window.findChild(QComboBox, "jriverUpdateModeComboBox")
    assert mode is not None and mode.currentData() == "on_request"
    assert_placed(window, *FIELDS)


def test_the_jriver_settings_save_and_reload(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    window.findChild(QCheckBox, "jriverMediaServerEnabled").setChecked(True)
    window.findChild(QLineEdit, "jriverMediaServerUrl").setText("http://127.0.0.1:52199")
    answers = iter((("fixture-user", True), ("test-password", True)))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args: next(answers))
    stored: dict[str, str] = {}
    monkeypatch.setattr(media_server_settings, "store_keyring_secret", stored.__setitem__)
    window.findChild(QPushButton, "jriverMediaServerStoreCredential").click()
    assert len(stored) == 1
    assert decode_jriver_credential(next(iter(stored.values()))) == (
        "fixture-user",
        "test-password",
    )
    mode = window.findChild(QComboBox, "jriverUpdateModeComboBox")
    mode.setCurrentIndex(mode.findData("with_apply"))
    pace = window.findChild(QComboBox, "mediaServerRequestPaceComboBox")
    pace.setCurrentIndex(pace.findData(5))
    window.save_settings()
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    settings = reloaded.settings_form.settings_from_controls()
    assert settings.media_server_jriver.url == "http://127.0.0.1:52199"
    assert "fixture-user" not in settings.model_dump_json()
    assert settings.jriver_update_mode == "with_apply"
    assert settings.media_server_request_pace == 5


def test_a_trusted_certificate_is_shown_and_removed(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    now = datetime.now(UTC)
    group.jriver.certificates.trust(
        TrustedCertificate(
            server="jriver",
            url="https://192.168.1.20:52200",
            sha256="ab" * 32,
            names=("192.168.1.20",),
            not_before=(now - timedelta(days=1)).isoformat(),
            not_after=(now + timedelta(days=90)).isoformat(),
            approved_at=now.isoformat(),
        )
    )
    summary = group.jriver.certificates.summary.text()
    assert "https://192.168.1.20:52200" in summary and "ABABABAB" in summary
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, _t, text: shown.append(text))
    group.jriver.certificates.show_button.click()
    assert "SHA-256 fingerprint: " + "AB" * 32 in shown[0]
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    group.jriver.certificates.remove_button.click()
    assert group.jriver.certificates.values() == []
    assert not group.jriver.certificates.remove_button.isEnabled()


def test_the_test_result_offers_trust_and_the_suggested_mapping(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    now = datetime.now(UTC)
    result = {
        "status": "certificate_untrusted",
        "address": "https://192.168.1.20:52200",
        "message": "JRiver uses a certificate no authority vouches for.",
        "certificate": {
            "sha256": "cd" * 32,
            "fingerprint": ":".join(["CD"] * 32),
            "subject": "CN=JRiver",
            "names": ["jriver"],
            "not_before": (now - timedelta(days=1)).isoformat(),
            "not_after": (now + timedelta(days=30)).isoformat(),
            "host_name_matches": False,
            "can_trust": True,
        },
        "suggested_mapping": {"local_root": r"M:\Music", "server_root": r"\\NAS\Music"},
    }

    def accept(dialog: QDialog) -> int:
        assert dialog.findChild(QWidget, "jriverCertificateOtherName") is not None
        trust = dialog.findChild(QPushButton, "jriverTrustCertificateButton")
        assert trust is not None
        trust.click()
        return 1

    monkeypatch.setattr(jriver_settings._TestDialog, "exec", accept)
    group.jriver._finished("test", result)
    (trusted,) = group.jriver.certificates._values
    assert trusted.sha256 == "cd" * 32 and trusted.other_name


def test_preview_lines_read_as_plain_words() -> None:
    assert line_text(
        {"action": "point", "file": r"M:\Music\a.mp3", "now": r"M:\a.mp3", "new": r"M:\b.mp3"}
    ) == (r"M:\Music\a.mp3", "File name", r"M:\a.mp3", r"M:\b.mp3")
    _file, field, now, new = line_text(
        {
            "action": "carry",
            "file": "f",
            "now": {"Rating": "", "Number Plays": "0", "Last Played": ""},
            "new": {"Rating": "4", "Number Plays": "12", "Last Played": ""},
        }
    )
    assert (field, now, new) == (
        "Rating, Number Plays",
        "Rating -, Number Plays 0",
        "Rating 4, Number Plays 12",
    )
    assert line_text({"action": "report", "file": "f", "reason": "removed"})[3].startswith(
        "Removed files"
    )
