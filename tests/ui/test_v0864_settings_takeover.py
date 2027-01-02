"""0.8.64: a setting saved elsewhere is not lost when the desktop saves another one.

While the desktop is read-only, the automation server saves settings (from the browser, an agent
or another tool). Before 0.8.64 the window kept the copy it read at start-up and each of its saves
wrote that whole copy back, so taking over writing and then switching the theme, Always show
advanced, the evidence drawer or anything in the Save bar silently put the server's settings
back. Now every desktop save reads the committed document in its own write transaction and
applies only what this window changed since it last read or saved; taking over writing shows the
committed settings (keeping unsaved edits). When the user changed a setting that was also saved
elsewhere meanwhile, the user's value wins, and the Save bar says so.

Everything here is synthetic: temporary databases, a second engine standing in for the server's
process and a fake lease the test moves between held and not held.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton, QSpinBox

from beatneat.config import UserSettings
from beatneat.db import settings_repository
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY
from beatneat.ui import backup_controls
from beatneat.ui.assistant_settings import AssistantSettingsGroup
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.settings_credentials import SAFE_MODE_KEY_REASON
from beatneat.ui.settings_tracking import setting_topic

SERVER = "background server (process 4242, another-computer:4242:remote00)"
SERVER_BATCH_SIZE = 777


class _FakeLease:
    """A writer lease the test moves between held and not held."""

    def __init__(self) -> None:
        self.held = False
        self.other_holder: str | None = SERVER
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None
        self.free = False

    def start(self) -> bool:
        return self.held

    def acquire(self) -> bool:
        if self.held or not self.free:
            return self.held
        self.held = True
        self.other_holder = None
        if self.on_acquired is not None:
            self.on_acquired(False)
        return True

    def stop(self) -> None:
        self.held = False

    @contextmanager
    def exempt(self) -> Iterator[None]:
        yield


class _Threads:
    """``start_thread`` that keeps the target, so the test runs the "thread" when it wants."""

    def __init__(self) -> None:
        self.targets: list[Callable[[], None]] = []

    def __call__(self, target: Callable[[], None]) -> None:
        self.targets.append(target)


def _flush(qtbot: Any) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(20)


def _commit_elsewhere(database: Path, **changes: Any) -> None:
    """Another writer commits ``changes`` onto the committed document, as the automation server's
    ``settings.update`` does (written directly, so this process's settings stay as they were)."""

    engine = create_database(database)
    try:
        with create_session_factory(engine).begin() as session:
            model = session.get(AppSettingModel, USER_SETTINGS_KEY)
            current = (
                UserSettings()
                if model is None
                else UserSettings.model_validate_json(model.value, context="saved_settings")
            )
            value = current.model_copy(update=changes).model_dump_json()
            now = datetime.now(UTC)
            if model is None:
                session.add(AppSettingModel(key=USER_SETTINGS_KEY, value=value, updated_at=now))
            else:
                model.value = value
                model.updated_at = now
    finally:
        engine.dispose()


def _committed(database: Path) -> UserSettings:
    engine = create_database(database)
    try:
        with create_session_factory(engine)() as session:
            model = session.get(AppSettingModel, USER_SETTINGS_KEY)
            assert model is not None
            return UserSettings.model_validate_json(model.value, context="saved_settings")
    finally:
        engine.dispose()


def _desktop(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Path]:
    """A window whose settings were read from its database, as the desktop's are."""

    database = tmp_path / "inventory.sqlite3"
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    return window, database


def _read_only_desktop(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Path, _FakeLease, _Threads]:
    window, database = _desktop(qtbot, tmp_path)
    lease = _FakeLease()
    threads = _Threads()
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=threads)
    assert writer.start() is False
    window.attach_database_writer(writer)
    return window, database, lease, threads


def _check(window: MainWindow, name: str) -> QCheckBox:
    control = window.findChild(QCheckBox, name)
    assert control is not None, name
    return control


def _spin(window: MainWindow, name: str) -> QSpinBox:
    control = window.findChild(QSpinBox, name)
    assert control is not None, name
    return control


def _line(window: MainWindow, name: str) -> QLineEdit:
    control = window.findChild(QLineEdit, name)
    assert control is not None, name
    return control


def _window_applications(monkeypatch: pytest.MonkeyPatch) -> list[UserSettings]:
    """The process-wide settings the window applies from now on (on the GUI thread). Every
    settings read applies the settings of its own database, so a read on another thread (an
    earlier test's job still finishing, in a Qt lane) added its defaults: "on" four times in
    0.8.64's matrix rerun 0864e."""

    applied: list[UserSettings] = []

    def record(settings: UserSettings) -> None:
        if threading.current_thread() is threading.main_thread():
            applied.append(settings)

    monkeypatch.setattr(settings_repository, "_apply_process_settings", record)
    return applied


def _take_over(qtbot: Any, lease: _FakeLease, threads: _Threads) -> None:
    """The server stopped; a change takes the lease, and startup recovery runs and ends."""

    lease.free = True
    assert lease.acquire()
    _flush(qtbot)
    assert len(threads.targets) == 1
    threads.targets.pop()()
    _flush(qtbot)


# --- each desktop save path ----------------------------------------------------------------------


def _switch_theme(window: MainWindow) -> tuple[str, object]:
    switch = window.top_bar.theme_switch
    switch.setCurrentIndex(switch.findData("light"))
    return "theme", "light"


def _always_show_advanced(window: MainWindow) -> tuple[str, object]:
    window.settings_workspace.show_advanced_box.setChecked(True)
    return "settings_show_advanced", True


def _always_show_evidence(window: MainWindow) -> tuple[str, object]:
    window.review_selection_controller.save_review_evidence_preference(True)
    return "review_evidence_drawer", "always"


def _save_bar(window: MainWindow) -> tuple[str, object]:
    _check(window, "scanHiddenFoldersCheckBox").setChecked(True)
    window.save_settings()
    assert window.settings_save_status.text().startswith("Settings saved just now"), (
        window.settings_save_status.text()
    )
    return "scan_hidden_folders", True


def _whole_copy_save(window: MainWindow) -> tuple[str, object]:
    """The recovery-location choice and the first-run setup save the window's copy with their
    changes through the Save bar's ``persist_and_activate_settings``."""

    settings = window._user_settings
    updated = settings.model_copy(update={"backup_retention_days": 9})
    assert window.settings_form.persist_and_activate_settings(
        updated, previous_cache_ttl=settings.cache_ttl_days, status="Saved just now"
    )
    return "backup_retention_days", 9


SAVES = pytest.mark.parametrize(
    "save",
    [_switch_theme, _always_show_advanced, _always_show_evidence, _save_bar, _whole_copy_save],
    ids=["theme-switch", "always-show-advanced", "evidence-drawer", "save-bar", "whole-copy"],
)


@SAVES
def test_a_setting_the_server_saved_survives_each_desktop_save_after_taking_over(
    qtbot: Any, tmp_path: Path, save: Callable[[MainWindow], tuple[str, object]]
) -> None:
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    assert window._user_settings.scan_batch_size == 500
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE)

    _take_over(qtbot, lease, threads)
    field, value = save(window)
    _flush(qtbot)

    committed = _committed(database)
    assert committed.scan_batch_size == SERVER_BATCH_SIZE
    assert getattr(committed, field) == value
    assert window._user_settings == committed


@SAVES
def test_a_desktop_save_keeps_a_setting_another_writer_saved_meanwhile(
    qtbot: Any, tmp_path: Path, save: Callable[[MainWindow], tuple[str, object]]
) -> None:
    """The window writes; meanwhile its own automation service (an agent's settings.update)
    saved a setting this window never read. The window's next save keeps it and shows it."""

    window, database = _desktop(qtbot, tmp_path)
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE)

    field, value = save(window)
    _flush(qtbot)

    committed = _committed(database)
    assert committed.scan_batch_size == SERVER_BATCH_SIZE
    assert getattr(committed, field) == value
    assert window._user_settings == committed
    # The Settings controls show it too, so no later Save puts the old value back.
    assert _spin(window, "scanBatchSizeSpinBox").value() == SERVER_BATCH_SIZE
    tracker = window.settings_change_tracker
    tracker.refresh()
    assert "scan_batch_size" not in {change.field for change in tracker.pending}


# --- the same setting changed on both sides ------------------------------------------------------


def test_the_users_edit_wins_over_the_same_setting_saved_meanwhile_and_the_save_bar_says_so(
    qtbot: Any, tmp_path: Path
) -> None:
    window, database = _desktop(qtbot, tmp_path)
    loaded = window._user_settings.library_recent_changes_days
    _commit_elsewhere(database, library_recent_changes_days=loaded + 3, scan_batch_size=640)

    _spin(window, "libraryRecentChangesDaysSpinBox").setValue(loaded + 5)
    window.save_settings()

    committed = _committed(database)
    assert committed.library_recent_changes_days == loaded + 5
    assert committed.scan_batch_size == 640
    assert window._user_settings == committed
    status = window.settings_save_status
    assert status.text().startswith("Settings saved just now"), status.text()
    assert setting_topic("library_recent_changes_days") in status.toolTip()
    assert setting_topic("scan_batch_size") not in status.toolTip()


def test_the_users_theme_wins_over_a_theme_saved_meanwhile(qtbot: Any, tmp_path: Path) -> None:
    window, database = _desktop(qtbot, tmp_path)
    _commit_elsewhere(database, theme="midnight", scan_batch_size=640)

    _switch_theme(window)
    _flush(qtbot)

    committed = _committed(database)
    assert committed.theme == "light"
    assert committed.scan_batch_size == 640
    assert window._user_settings == committed


# --- taking over shows the committed settings ----------------------------------------------------


def test_taking_over_shows_the_settings_saved_meanwhile_and_keeps_unsaved_edits(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    # An edit made while read-only, not saved: it stays an unsaved edit.
    _check(window, "scanHiddenFoldersCheckBox").setChecked(True)
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE, theme="light")
    applied = _window_applications(monkeypatch)

    _take_over(qtbot, lease, threads)

    assert window._user_settings.scan_batch_size == SERVER_BATCH_SIZE
    assert window._user_settings.theme == "light"
    assert _spin(window, "scanBatchSizeSpinBox").value() == SERVER_BATCH_SIZE
    assert window.settings_controls.theme_setting.currentData() == "light"
    assert window.top_bar.theme_switch.currentData() == "light"
    assert _check(window, "scanHiddenFoldersCheckBox").isChecked()
    tracker = window.settings_change_tracker
    tracker.refresh()
    assert [change.field for change in tracker.pending] == ["scan_hidden_folders"]
    # No process-wide setting changed, so none was applied again.
    assert applied == []


def test_taking_over_applies_a_process_wide_setting_only_when_it_changed(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    loaded: str = window._user_settings.database_compression
    assert loaded == "on"
    _commit_elsewhere(database, database_compression="off")
    applied = _window_applications(monkeypatch)

    _take_over(qtbot, lease, threads)

    current: str = window._user_settings.database_compression
    assert current == "off"
    assert [settings.database_compression for settings in applied] == ["off"]


def test_a_window_still_read_only_after_a_failed_takeover_saves_nothing(
    qtbot: Any, tmp_path: Path
) -> None:
    """A takeover that did not happen (the server still writes) changes nothing here."""

    window, database, lease, _threads = _read_only_desktop(qtbot, tmp_path)
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE)

    assert lease.acquire() is False
    _flush(qtbot)

    assert window._user_settings.scan_batch_size == 500
    assert _committed(database).scan_batch_size == SERVER_BATCH_SIZE


def test_a_save_after_taking_over_with_an_unreadable_value_keeps_the_servers_setting(
    qtbot: Any, tmp_path: Path
) -> None:
    """T1019: a value that cannot be read when the window takes over (a naming template being
    typed) leaves only its own control as it is: the others show the settings saved meanwhile,
    so the Save that follows cannot put the old value back."""

    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    naming = _line(window, "namingTemplateEdit")
    good = naming.text()
    naming.setText("{artist")  # not a valid template yet
    _check(window, "scanHiddenFoldersCheckBox").setChecked(True)  # another edit, not saved
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE)

    _take_over(qtbot, lease, threads)

    assert window._user_settings.scan_batch_size == SERVER_BATCH_SIZE
    assert _spin(window, "scanBatchSizeSpinBox").value() == SERVER_BATCH_SIZE
    assert naming.text() == "{artist"
    assert _check(window, "scanHiddenFoldersCheckBox").isChecked()

    naming.setText(good)  # the template is fixed, then saved
    window.save_settings()
    _flush(qtbot)

    committed = _committed(database)
    assert committed.scan_batch_size == SERVER_BATCH_SIZE
    assert committed.scan_hidden_folders is True
    assert committed.naming_template == good


# --- Safe Mode saves nothing ---------------------------------------------------------------------

# ui/app._prepare_desktop: Safe Mode turns these off for its session only.
_SAFE_MODE_OFF = (
    "automatic_fingerprinting",
    "online_lookup_enabled",
    "musicbrainz_enabled",
    "embed_artwork",
)


def _safe_mode_desktop(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Path, UserSettings]:
    """A Safe Mode window as ui/app builds it: session-only values and no base copy."""

    database = tmp_path / "inventory.sqlite3"
    _commit_elsewhere(database, **dict.fromkeys(_SAFE_MODE_OFF, True))
    saved = _committed(database)
    session_only = saved.model_copy(update=dict.fromkeys(_SAFE_MODE_OFF, False))
    window = MainWindow(
        create_session_factory(create_database(database)),
        user_settings=session_only,
        settings_base=None,
    )
    qtbot.addWidget(window)
    window.set_safe_mode(True)
    return window, database, saved


def test_switching_the_theme_in_safe_mode_applies_for_the_session_and_saves_nothing(
    qtbot: Any, tmp_path: Path
) -> None:
    """T1019 (and on beca054d2): the theme switch saved the window's whole copy, which in Safe
    Mode holds its session-only values, so online lookups and the like stayed off for good."""

    window, database, saved = _safe_mode_desktop(qtbot, tmp_path)
    assert saved.theme != "light"

    _switch_theme(window)
    _flush(qtbot)

    assert _committed(database) == saved
    assert window._user_settings.theme == "light"
    assert window.top_bar.theme_switch.currentData() == "light"
    assert window.settings_controls.theme_setting.currentData() == "light"
    assert all(getattr(window._user_settings, field) is False for field in _SAFE_MODE_OFF)


def test_safe_mode_saves_no_settings_through_any_desktop_save(qtbot: Any, tmp_path: Path) -> None:
    """The immediate saves and ``persist_and_activate_settings`` (which the recovery-location
    choice calls without a Safe Mode check of its own) refuse to save in Safe Mode."""

    window, database, saved = _safe_mode_desktop(qtbot, tmp_path)

    assert window.settings_form.save_setting_changes({"settings_show_advanced": True}) is None
    assert window._user_settings.settings_show_advanced is True  # this session only
    settings = window._user_settings
    assert not window.settings_form.persist_and_activate_settings(
        settings.model_copy(update={"backup_retention_days": 9}),
        previous_cache_ttl=settings.cache_ttl_days,
        status="Recovery choice saved",
    )
    assert window.settings_save_status.text().startswith("Not saved · Safe Mode")
    assert window._user_settings.backup_retention_days == settings.backup_retention_days

    assert _committed(database) == saved


# --- T1019b: an unsaved edit at the takeover keeps its three-way merge ---------------------------

_SERVER_TEMPLATE = "{album_artist}/{album}/{disc_track} {title}.mp3"
_TYPED_TEMPLATE = "{artist}/{album}/{disc_track} - {title}.mp3"


def _unreadable_template_at_takeover(
    qtbot: Any, tmp_path: Path
) -> tuple[MainWindow, Path, QLineEdit, str]:
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    naming = _line(window, "namingTemplateEdit")
    original = naming.text()
    naming.setText("{artist")  # being typed while the server saves another template
    _commit_elsewhere(database, naming_template=_SERVER_TEMPLATE, scan_batch_size=SERVER_BATCH_SIZE)
    _take_over(qtbot, lease, threads)
    assert window._user_settings.naming_template == _SERVER_TEMPLATE
    assert naming.text() == "{artist"
    return window, database, naming, original


def test_an_edit_undone_after_taking_over_keeps_the_value_the_server_saved(
    qtbot: Any, tmp_path: Path
) -> None:
    window, database, naming, original = _unreadable_template_at_takeover(qtbot, tmp_path)

    naming.setText(original)  # undone: no change meant for this setting
    window.save_settings()
    _flush(qtbot)

    committed = _committed(database)
    assert committed.naming_template == _SERVER_TEMPLATE
    assert committed.scan_batch_size == SERVER_BATCH_SIZE
    assert window._user_settings == committed


def test_a_new_value_typed_through_a_takeover_wins_and_the_save_bar_names_it(
    qtbot: Any, tmp_path: Path
) -> None:
    window, database, naming, _original = _unreadable_template_at_takeover(qtbot, tmp_path)

    naming.setText(_TYPED_TEMPLATE)
    window.save_settings()
    _flush(qtbot)

    assert _committed(database).naming_template == _TYPED_TEMPLATE
    assert setting_topic("naming_template") in window.settings_save_status.toolTip()


def _quick_save_between(window: MainWindow) -> None:
    _switch_theme(window)


def _whole_copy_between(window: MainWindow) -> None:
    _whole_copy_save(window)


@pytest.mark.parametrize(
    "between",
    [None, _quick_save_between, _whole_copy_between],
    ids=["save-bar-only", "after-a-quick-save", "after-a-whole-copy-save"],
)
def test_an_unsaved_edit_at_takeover_wins_and_the_save_bar_names_what_it_replaced(
    qtbot: Any, tmp_path: Path, between: Callable[[MainWindow], None] | None
) -> None:
    window, database, lease, threads = _read_only_desktop(qtbot, tmp_path)
    spin = _spin(window, "scanBatchSizeSpinBox")
    spin.setValue(640)  # an edit not saved yet
    _commit_elsewhere(database, scan_batch_size=SERVER_BATCH_SIZE)
    _take_over(qtbot, lease, threads)
    assert spin.value() == 640  # the edit stays an edit
    if between is not None:
        between(window)  # another save first: the edit is still measured from what it changed
        _flush(qtbot)
        assert _committed(database).scan_batch_size == SERVER_BATCH_SIZE

    window.save_settings()
    _flush(qtbot)

    assert _committed(database).scan_batch_size == 640
    assert setting_topic("scan_batch_size") in window.settings_save_status.toolTip()


# --- T1019b: Safe Mode says why, before asking anything -------------------------------------------


def test_safe_mode_refuses_the_recovery_location_choice_before_asking(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, database, saved = _safe_mode_desktop(qtbot, tmp_path)
    asked: list[object] = []

    def choose(*args: Any, **_kwargs: Any) -> SimpleNamespace:
        asked.append(args)
        return SimpleNamespace(folder=tmp_path / "recovery")

    monkeypatch.setattr(backup_controls, "choose_recovery_location", choose)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, message: warnings.append((title, message))
    )

    assert window.backup_controls.ensure_removal_location([tmp_path / "music" / "a.mp3"]) is False

    assert asked == []
    assert len(warnings) == 1 and "Safe Mode saves no settings" in warnings[0][1]
    assert _committed(database) == saved


def test_safe_mode_does_not_offer_the_setup_guide(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, database, saved = _safe_mode_desktop(qtbot, tmp_path)
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window,
        "_show_notice_box",
        lambda title, message, **_options: notices.append((title, message)),
    )

    assert window.navigation_controller.show_setup_checklist() is None

    assert window.guidance.first_run_dialog is None
    assert len(notices) == 1 and "Safe Mode saves no settings" in notices[0][1]
    assert _committed(database) == saved


# --- T1019b: Safe Mode offers no key storage -----------------------------------

_KEY_BUTTONS = (
    "storeAcoustidCredentialButton",
    "storeAcoustidUserKeyButton",
    "storePlexCredentialButton",
    "storeGithubTokenButton",
    "removeGithubTokenButton",
    "storeAssistantKeyButton",
    "removeAssistantKeyButton",
    "jellyfinMediaServerStoreCredential",
    "jellyfinMediaServerRemoveCredential",
)


def test_safe_mode_offers_no_key_storage_and_says_why(qtbot: Any, tmp_path: Path) -> None:
    window, _database, _saved = _safe_mode_desktop(qtbot, tmp_path)
    controls = window.settings_controls
    # Rows that turn their buttons on again keep them off: the Assistant's provider, a media
    # server's address.
    assistant = controls.assistant_settings
    assert isinstance(assistant, AssistantSettingsGroup)
    assistant.provider.setCurrentIndex(assistant.provider.findData("claude"))
    assistant.refresh_key_status()
    jellyfin = _line(window, "jellyfinMediaServerUrl")
    jellyfin.setText("http://192.0.2.10:8096")

    for name in _KEY_BUTTONS:
        button = window.findChild(QPushButton, name)
        assert button is not None, name
        assert not button.isEnabled(), name
        assert button.toolTip() == SAFE_MODE_KEY_REASON, name
    artwork = [
        button
        for button in window.findChildren(QPushButton)
        if button.objectName().startswith("store")
        and button.objectName().endswith("Button")
        and "Credential" in button.objectName()
    ]
    assert artwork and not any(button.isEnabled() for button in artwork)
    # Nothing is sent to the automation server for a Safe Mode window either.
    shown: list[str] = []
    window.credential_references.settle(
        "acoustid_credential_ref",
        "keyring:beatneat/acoustid",
        show=shown.append,
        saved_text="saved",
        unsaved_text="unsaved",
    )
    assert shown == [SAFE_MODE_KEY_REASON]
