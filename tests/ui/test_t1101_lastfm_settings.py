"""The Last.fm option starts off. Turning it on needs one local confirmation."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)

from beatneat.application.named_settings_profiles import NamedSettingsProfiles
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_details import SETTING_DETAILS

TERMS = "https://www.last.fm/api/tos"
WARNING = (
    "Last.fm's API terms (sections 4.1 and 5.1.8) don't allow programs to use its images. "
    "If you switch this on, you do so under your own Last.fm key and account."
)
YES = QMessageBox.StandardButton.Yes
CANCEL = QMessageBox.StandardButton.Cancel


@pytest.fixture
def decisions(monkeypatch):
    answers = []

    def decide(message):
        assert WARNING in message.text()
        assert TERMS in message.text()
        assert f"color: {theme_tokens(message)['accent2']}" in message.text()
        assert "active Last.fm Pro account" in message.text()
        assert message.standardButtons() == YES | CANCEL
        assert message.defaultButton() is message.button(CANCEL)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "exec", decide)
    return answers


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    monkeypatch.setattr(TaskRunner, "start", lambda *_a, **_kw: False)

    def make(saved=False, deferred=False):
        current = UserSettings(lastfm_enabled=saved, genre_lastfm_tags=saved)
        with factory.begin() as session:
            UserSettingsRepository(session).save(current)
        window = MainWindow(
            factory, user_settings=current if deferred else None, defer_startup_work=deferred
        )
        qtbot.addWidget(window)
        return window

    return make


@pytest.mark.parametrize("deferred", [True, False])
def test_lastfm_cancel_enable_and_save_ask_once_then_disable_silently(
    window, deferred, decisions, qtbot
):
    assert not UserSettings().lastfm_enabled
    main = window(deferred=deferred)
    main.settings_workspace.open_field("lastfm_enabled")
    check = main.findChild(QCheckBox, "lastfmArtworkEnabledCheckBox")
    assert check.isEnabled() and not check.isChecked()
    decisions.append(CANCEL)
    check.click()
    assert not check.isChecked() and not decisions
    assert not main.settings_form.settings_from_controls().lastfm_enabled
    decisions.append(YES)
    qtbot.keyClick(check, Qt.Key.Key_Space)
    assert check.isChecked() and not decisions
    main.save_settings()
    with main._session_factory() as session:
        assert UserSettingsRepository(session).load().lastfm_enabled
    check.click()
    assert not check.isChecked()
    main.save_settings()
    with main._session_factory() as session:
        assert not UserSettingsRepository(session).load().lastfm_enabled
    decisions.append(CANCEL)
    check.click()
    assert not check.isChecked() and not decisions


def test_saved_lastfm_choices_survive_an_unrelated_save_without_a_question(window, decisions):
    main = window(True)
    check = main.settings_controls.lastfm_artwork_enabled_setting
    assert check.isEnabled() and check.isChecked()
    main.settings_controls.backup_retention_setting.setValue(51)
    main.save_settings()
    with main._session_factory() as session:
        result = UserSettingsRepository(session).load()
    assert result.backup_retention_days == 51
    assert result.lastfm_enabled and result.genre_lastfm_tags


@pytest.mark.parametrize("another_change", [True, False])
def test_portable_profile_skips_only_the_new_opt_in_without_a_question(
    window, decisions, another_change, monkeypatch, tmp_path
):
    main = window()
    profile = tmp_path / "synthetic.json"
    batch_size = 750 if another_change else main._user_settings.scan_batch_size
    draft = main._user_settings.model_copy(
        update={"lastfm_enabled": True, "scan_batch_size": batch_size}
    )
    SettingsProfileService().export(draft, profile)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(profile), ""))
    main.findChild(QPushButton, "importSettingsProfileButton").click()
    assert not main.settings_controls.lastfm_artwork_enabled_setting.isChecked()
    note = main.settings_controls.settings_profile_status.text()
    assert "Last.fm" in note and "off" in note and "Settings" in note
    main.save_settings()
    with main._session_factory() as session:
        result = UserSettingsRepository(session).load()
    assert not result.lastfm_enabled
    assert result.scan_batch_size == batch_size


def test_reset_to_a_named_profile_cannot_activate_covers_without_consent(window, decisions):
    main = window()
    profiles = NamedSettingsProfiles(main._session_factory)
    profiles.save("Earlier", UserSettings(lastfm_enabled=True, scan_batch_size=750))
    main.named_profiles._set_committed(profiles.baseline("Earlier"))
    main.settings_form.reset_settings_to_profile(("lastfm_enabled", "scan_batch_size"))
    draft = main.settings_form.settings_from_controls()
    assert not draft.lastfm_enabled and draft.scan_batch_size == 750
    warning = main.settings_workspace.save_status
    assert "Last.fm" in warning.text() and "off" in warning.text()
    assert "Settings" in warning.toolTip()


def test_both_rows_explain_pro_and_offer_the_terms_only_when_clicked(window, monkeypatch):
    urls = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True
    )
    main = window(True, True)
    for field, kind in (("lastfm_enabled", "Artwork"), ("genre_lastfm_tags", "Genre")):
        main.settings_workspace.open_field(field)
        row = main.findChild(QWidget, f"lastfm{kind}Row")
        assert row is not None
        visible = " ".join(
            label.text() for label in row.findChildren(QLabel) if label.isVisibleTo(row)
        )
        assert visible.count(WARNING) == int(kind == "Artwork")
        assert "your own API key" in visible and "active Last.fm Pro account" in visible
        assert "personal, non-commercial use only" in visible.lower()
        if kind == "Genre":
            assert "approval" in visible
        terms = row.findChild(QPushButton, f"lastfm{kind}TermsButton")
        assert terms.isVisibleTo(row) and terms.isEnabled()
        assert terms.accessibleName() and terms.minimumHeight() >= 24
        assert not urls
        terms.click()
        assert urls.pop() == TERMS
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda _: False)
    terms.click()
    assert any(
        label.isVisibleTo(row) and TERMS in label.text() for label in row.findChildren(QLabel)
    )


def test_change_and_test_stay_usable_without_enabling_covers(window, monkeypatch):
    main = window()
    main.settings_workspace.open_field("lastfm_credential_ref")
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (object(), True))
    monkeypatch.setattr("beatneat.ui.maintenance_controller.store_keyring_secret", lambda *_: None)
    checks = []
    monkeypatch.setattr(TaskRunner, "start", lambda _, kind, *_a, **_k: checks.append(kind))
    change = main.findChild(QPushButton, "storeLastfmArtworkCredentialButton")
    test = main.findChild(QPushButton, "lastfmArtworkCredentialStatusLabelTestButton")
    assert change.isEnabled() and not test.isEnabled()
    change.click()
    assert test.isEnabled() and not checks
    outcome = main.settings_workspace.save_status.toolTip()
    assert "Test" in outcome and "enable" not in outcome
    test.click()
    assert checks == ["credential_test"]
    assert not main.settings_controls.lastfm_artwork_enabled_setting.isChecked()


@pytest.mark.parametrize("field", ["lastfm_enabled", "lastfm_credential_ref", "genre_lastfm_tags"])
def test_settings_explain_lastfm_use_and_terms(field):
    text = " ".join(SETTING_DETAILS[field].texts())
    assert "your own API key" in text and "active Last.fm Pro account" in text
    assert "personal, non-commercial use only" in text.lower() and TERMS in text
    if field == "lastfm_enabled":
        assert WARNING in text
    elif field == "lastfm_credential_ref":
        assert "Change" in text and "Test" in text
    else:
        assert "written approval" in text
