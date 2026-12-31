"""0.8.4 part D: the guided first-run setup.

It opens by itself only on a first install (no database before the start), walks welcome, music
folders, identification, Plex and a summary without any command line, saves through the validated
settings path, never writes to the music library (a scan starts only when chosen) and offers the
tour at the end.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton, QScrollArea
from sqlalchemy import delete

from beatneat.application.assistant_setup import MemoryAssistantKeys
from beatneat.application.volume_reachability import volume_root
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import FIRST_START_KEY, FirstStartRepository
from beatneat.providers.credentials import CredentialStorageError
from beatneat.ui import app as app_module
from beatneat.ui import desktop_writer as desktop_writer_module
from beatneat.ui import (
    first_run,
    maintenance_controller,
    navigation_controller,
    plex_sync_controller,
)
from beatneat.ui.first_run import (
    STEP_TITLES,
    FirstRunDialog,
    FirstRunPlan,
    apply_first_run_plan,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.removal_recovery import RecoveryLocationChoice, suggest_recovery_folder


class _NoKeyring:
    """Never reads the real Windows credential store."""

    def resolve(self, _reference: str) -> str | None:
        return "stored"


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    secrets: list[tuple[str, str]] = []
    monkeypatch.setattr(maintenance_controller, "acoustid_key_matches_stored", lambda *_: False)
    for module in (navigation_controller, maintenance_controller):
        monkeypatch.setattr(
            module,
            "store_keyring_secret",
            lambda reference, secret: secrets.append((reference, secret)),
        )
    for module in (maintenance_controller, plex_sync_controller):
        monkeypatch.setattr(module, "SecureCredentialResolver", _NoKeyring)
    return secrets


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


@pytest.fixture
def music(tmp_path: Path) -> Path:
    folder = tmp_path / "Music"
    (folder / "Artist").mkdir(parents=True)
    (folder / "Artist" / "01 - Song.mp3").write_bytes(b"ID3" + bytes(64))
    return folder


def _snapshot(folder: Path) -> dict[str, tuple[str, int]]:
    return {
        str(path.relative_to(folder)): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _open_setup(window: MainWindow, music: Path | None = None) -> FirstRunDialog:
    if music is not None:
        window.guidance.choose_folder = lambda _parent, _start: music
    dialog = window.guidance.show_first_run()
    QApplication.processEvents()
    return dialog


def _button(dialog: FirstRunDialog, name: str) -> QPushButton:
    button = dialog.findChild(QPushButton, name)
    assert button is not None, name
    return button


def test_first_song_connect_saves_only_disclosed_choices(
    qtbot, monkeypatch, session_factory, tmp_path, music, stored
):
    from beatneat.providers import acoustid_keys
    from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog

    resource = tmp_path / "identifier.txt"
    resource.write_bytes(b"A1b2C3d4E5")
    monkeypatch.setattr(acoustid_keys, "_application_key_file", lambda: resource, raising=False)
    with session_factory.begin() as session:
        FirstStartRepository(session).expect()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    controls = window.settings_controls
    window.maintenance_controller.refresh_acoustid_credential_status()
    assert controls.acoustid_credential_status.text() == "Built in"
    assert not controls.acoustid_credential_setting.text()
    own = window.findChild(QPushButton, "storeAcoustidCredentialButton")
    assert own.text() == "Use my own key…"
    assert window.findChild(QPushButton, "registerAcoustidApplicationButton").isHidden()
    assert "A1b2C3d4E5" not in controls.acoustid_credential_status.toolTip()
    scanned = []
    monkeypatch.setattr(window.scan_controller, "start_scan", lambda: scanned.append(True))
    opened = []
    monkeypatch.setattr(AcoustIdLinkDialog, "begin", lambda self: opened.append(self))
    dialog = _open_setup(window, music)
    dialog._show_page(1)
    _button(dialog, "firstRunAddFolderButton").click()
    dialog.go_next()
    connect = _button(dialog, "firstRunConnectAcoustidButton")
    assert not connect.isEnabled() and not dialog.acoustid_key_edit.isVisible()
    dialog.online_checkbox.setChecked(True)
    assert dialog.acoustid_checkbox.isChecked() and dialog.musicbrainz_checkbox.isChecked()
    assert connect.isEnabled()
    dialog.acoustid_checkbox.setChecked(False)
    dialog.online_checkbox.setChecked(False)
    dialog.online_checkbox.setChecked(True)
    assert not dialog.acoustid_checkbox.isChecked() and not connect.isEnabled()
    dialog.acoustid_checkbox.setChecked(True)
    assert any("even if you close setup" in item.text() for item in dialog.findChildren(QLabel))
    before = window._user_settings
    connect.click()
    assert len(opened) == 1 and opened[0].parent() == dialog
    with session_factory() as session:
        saved = UserSettingsRepository(session).read()
        assert saved == before.model_copy(update={"online_lookup_enabled": True})
        assert not RootRepository(session).list_roots()
    assert not stored and not scanned
    opened[0].approved.emit()
    opened[0].accept()
    assert "Connected" in dialog.summary_lines()[2]
    _button(dialog, "firstRunToSummaryButton").click()
    assert dialog.page_index == len(STEP_TITLES) - 1
    dialog.go_back()
    assert dialog.page_index == 2
    _button(dialog, "firstRunToSummaryButton").click()
    dialog.scan_checkbox.setChecked(True)
    dialog.finish(start_tour=False)
    assert scanned == [True] and window._provider_settings_ready()
    assert window._user_settings.acoustid_credential_ref is None


def test_first_song_missing_app_requires_an_override_before_connecting(
    window, monkeypatch, stored, session_factory
):
    from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog

    opened = []
    monkeypatch.setattr(AcoustIdLinkDialog, "begin", lambda self: opened.append(self))
    dialog = _open_setup(window)
    dialog._show_page(2)
    dialog.online_checkbox.setChecked(True)
    dialog.acoustid_checkbox.setChecked(True)
    connect = _button(dialog, "firstRunConnectAcoustidButton")
    assert not connect.isEnabled() and dialog.acoustid_key_edit.isVisible()
    dialog.acoustid_key_edit.setText("example-test-only")
    assert connect.isEnabled()
    monkeypatch.setattr(window, "_safe_mode", True)
    connect.click()
    assert not opened and not stored and not window._user_settings.online_lookup_enabled
    monkeypatch.setattr(window, "_safe_mode", False)
    connect.click()
    assert len(opened) == 1
    assert not dialog.acoustid_key_edit.text()
    opened[0].reject()
    dialog.reject()
    with session_factory() as session:
        saved = UserSettingsRepository(session).read()
        assert (
            saved.online_lookup_enabled
            and saved.acoustid_credential_ref == first_run.ACOUSTID_REFERENCE
        )
        assert saved.acoustid_enabled is False
    assert stored == [(first_run.ACOUSTID_REFERENCE, "example-test-only")]


@pytest.mark.parametrize("included", [True, False])
def test_first_song_connection_is_reachable_at_the_default_size(
    window, packaged_acoustid, included
):
    if included:
        packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    dialog = _open_setup(window)
    dialog._show_page(2)
    dialog.online_checkbox.setChecked(True)
    dialog.acoustid_checkbox.setChecked(True)
    QApplication.processEvents()
    view = dialog.findChild(QScrollArea, "firstRunIdentificationScroll").viewport()
    button = _button(dialog, "firstRunConnectAcoustidButton")
    assert button.isVisible() and button.height() >= 24
    assert button.mapTo(view, button.rect().bottomLeft()).y() < view.height()
    assert dialog.summary_button.isDefault()
    assert button.accessibleName()


def test_first_song_connection_refuses_a_stale_writer_or_unsaved_permission(
    window, monkeypatch, stored, packaged_acoustid
):
    from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog

    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    started = []
    monkeypatch.setattr(AcoustIdLinkDialog, "begin", lambda self: started.append(self))
    dialog = _open_setup(window)
    dialog._show_page(2)
    dialog.online_checkbox.setChecked(True)
    dialog.acoustid_checkbox.setChecked(True)
    button = dialog.connect_button
    with monkeypatch.context() as blocked:
        blocked.setattr(type(window), "database_writer_state", property(lambda _: "read_only"))
        button.click()
        reason = dialog.connection_status.text()
        assert "read-only" in reason and "keep reading" in reason
        assert "Take over writing" not in reason
    with monkeypatch.context() as failed:
        failed.setattr(
            window.settings_form, "persist_and_activate_settings", lambda *a, **kw: False
        )
        button.click()
        assert "Permission could not be saved" in dialog.connection_status.text()
    assert not started and not stored and not window._user_settings.online_lookup_enabled


def test_first_song_cannot_store_the_included_identifier_as_a_user_key(
    window, monkeypatch, stored, packaged_acoustid
):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    warnings = []
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(
        maintenance_controller, "ask_acoustid_user_key", lambda *_: ("A1b2C3d4E5", True)
    )
    window.maintenance_controller.store_acoustid_user_key()
    assert not stored and len(warnings) == 1 and "A1b2C3d4E5" not in str(warnings)


def test_first_song_get_tool_is_separate_from_website_and_saved_at_finish(
    window, monkeypatch, tmp_path
):
    from beatneat.ui import program_download

    chosen = str(tmp_path / "synthetic" / "fpcalc.exe")
    checks = []
    visits = []
    downloads = []
    answers = iter([None, chosen])

    def get(parent, program, *, data_dir):
        assert data_dir == window._data_dir
        downloads.append((parent, program))
        return next(answers)

    monkeypatch.setattr(program_download, "can_download", lambda program: program == "fpcalc")
    monkeypatch.setattr(program_download, "get_program", get)
    monkeypatch.setattr(window, "_data_dir", tmp_path / "app-data")
    window.guidance.open_url = visits.append
    window.guidance._check_fpcalc = lambda path: (True, checks.append(path) or "synthetic")
    initial = window._user_settings
    dialog = _open_setup(window)
    dialog._show_page(2)
    get_button = _button(dialog, "firstRunGetFpcalcButton")
    get_button.click()
    assert not checks and not visits
    get_button.click()
    assert downloads == [(dialog, "fpcalc")] * 2
    assert checks == [chosen] and not visits
    assert window._user_settings == initial
    _button(dialog, "firstRunOpenChromaprintButton").click()
    assert visits == [first_run.CHROMAPRINT_URL]
    dialog.finish(start_tour=False)
    assert window._user_settings.fingerprint_executable == chosen


def test_setup_suggests_undo_outside_music_and_allows_opting_out(
    window, music, tmp_path, monkeypatch
):
    monkeypatch.setattr("beatneat.ui.removal_recovery.volume_roots", lambda _: [tmp_path])
    dialog = _open_setup(window, music)
    dialog.next_button.click()
    _button(dialog, "firstRunAddFolderButton").click()
    dialog.next_button.click()
    dialog._environment = first_run.replace(dialog._environment, fpcalc_detail="x" * 240)
    dialog._fpcalc_available = True
    dialog._show_fpcalc_status()
    QApplication.processEvents()
    scroll = dialog.findChild(QScrollArea, "firstRunIdentificationScroll")
    assert scroll.widget().width() <= scroll.viewport().width()
    dialog.summary_button.click()
    choice = dialog.plan().undo_folder
    assert choice and choice == suggest_recovery_folder([music], [music])
    assert not choice.exists()
    assert dialog.scan_checkbox.isChecked()
    dialog.scan_checkbox.setChecked(False)
    dialog.recovery_edit.clear()
    dialog.go_back()
    dialog.summary_button.click()
    assert dialog.plan().undo_folder is None
    assert not dialog.scan_checkbox.isChecked()


def test_setup_saves_only_an_explicit_recovery_choice(
    window: MainWindow,
    session_factory: SessionFactory,
    music: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recovery = tmp_path / "chosen-recovery"
    seen: list[Path | None] = []
    monkeypatch.setattr("beatneat.ui.removal_recovery.volume_roots", lambda _: [tmp_path])

    def choose(
        _parent: Any, paths: tuple[Path, ...], roots: tuple[Path, ...], **_kwargs: Any
    ) -> Any:
        seen.append(suggest_recovery_folder(paths, roots))
        return RecoveryLocationChoice(recovery)

    monkeypatch.setattr(first_run, "choose_recovery_location", choose)
    dialog = _open_setup(window, music)
    dialog._show_page(1)
    _button(dialog, "firstRunAddFolderButton").click()
    dialog._show_page(len(STEP_TITLES) - 1)
    _button(dialog, "firstRunChooseRecoveryButton").click()
    volume = volume_root(music)
    assert seen == [tmp_path / "BeatNeat Recovery"]
    assert suggest_recovery_folder([music], [volume]) is None
    with session_factory() as session:
        assert UserSettingsRepository(session).load().backup_directory is None
    dialog.finish(start_tour=False)
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.backup_directory == str(recovery)
    assert settings.local_removal_destination == "managed_recovery"
    assert not recovery.exists()


def test_the_setup_walks_six_steps_and_saves_without_touching_the_library(
    qtbot: Any,
    window: MainWindow,
    session_factory: SessionFactory,
    music: Path,
    stored: list[tuple[str, str]],
) -> None:
    before = _snapshot(music)
    scans: list[str] = []
    window.scan_controller.start_scan = lambda: scans.append("scan")  # type: ignore[method-assign]
    dialog = _open_setup(window, music)

    assert dialog.isVisible() and dialog.isModal()
    assert dialog.windowTitle() == "Set up BeatNeat"
    assert [item.text().split("  ", 1)[1] for item in dialog.step_items] == list(STEP_TITLES)
    assert dialog.step_count.text() == "Step 1 of 6"
    assert dialog.step_items[0].property("stepState") == "current"
    # No command line anywhere in the setup.
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    for command in ("winget", "uv run", "keyring set", "powershell"):
        assert command not in texts

    _button(dialog, "firstRunNextButton").click()
    assert dialog.page_index == 1
    _button(dialog, "firstRunAddFolderButton").click()
    assert dialog.new_folders == (music,)
    _button(dialog, "firstRunNextButton").click()

    assert dialog.page_index == 2
    online = dialog.findChild(QCheckBox, "firstRunOnlineLookupCheckBox")
    acoustid = dialog.findChild(QCheckBox, "firstRunAcoustidCheckBox")
    key = dialog.findChild(QLineEdit, "firstRunAcoustidKeyEdit")
    assert online is not None and acoustid is not None and key is not None
    assert not online.isChecked() and not acoustid.isEnabled()
    assert key.echoMode() == QLineEdit.EchoMode.Password
    online.setChecked(True)
    acoustid.setChecked(True)
    key.setText("client-key-123")
    _button(dialog, "firstRunNextButton").click()

    assert dialog.page_index == 3
    _button(dialog, "firstRunNextButton").click()

    assert dialog.page_index == 4
    assert _button(dialog, "firstRunNextButton").text() == "Skip this step"
    _button(dialog, "firstRunNextButton").click()

    assert dialog.page_index == 5
    assert _button(dialog, "firstRunFinishButton").isVisible()
    assert _button(dialog, "firstRunFinishTourButton").isVisible()
    assert not _button(dialog, "firstRunNextButton").isVisible()
    summary = dialog.findChild(QLabel, "firstRunSummaryText")
    assert summary is not None
    assert f"Music folders: 1 to add ({music})." in summary.text()
    assert "Online lookups: on (AcoustID, MusicBrainz)." in summary.text()
    assert (
        "The AcoustID application API key will be stored in Credential Manager." in summary.text()
    )
    assert "Plex: not used." in summary.text()
    scan_now = dialog.findChild(QCheckBox, "firstRunScanNowCheckBox")
    assert scan_now is not None and scan_now.isEnabled() and scan_now.isChecked()
    scan_now.setChecked(False)

    _button(dialog, "firstRunFinishButton").click()

    assert not dialog.isVisible()
    assert stored == [("keyring:beatneat/acoustid", "client-key-123")]
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
        roots = [root.path for root in RootRepository(session).list_roots()]
    assert settings.online_lookup_enabled and settings.acoustid_enabled
    assert settings.musicbrainz_enabled
    assert settings.acoustid_credential_ref == "keyring:beatneat/acoustid"
    assert roots == [music]
    # The Settings controls show the saved values.
    assert window.settings_controls.online_lookup_setting.isChecked()
    assert (
        window.settings_controls.acoustid_credential_setting.text() == "keyring:beatneat/acoustid"
    )
    # No scan was chosen, no tour either; the music folder is exactly as it was.
    QApplication.processEvents()
    assert scans == []
    assert not window.guidance.tour.running
    assert _snapshot(music) == before


def test_finish_and_take_the_tour_offers_the_tour_and_a_chosen_scan(
    qtbot: Any, window: MainWindow, music: Path, stored: list[tuple[str, str]]
) -> None:
    scans: list[str] = []
    window.scan_controller.start_scan = lambda: scans.append("scan")  # type: ignore[method-assign]
    dialog = _open_setup(window, music)
    for _page in range(1):
        _button(dialog, "firstRunNextButton").click()
    _button(dialog, "firstRunAddFolderButton").click()
    for _page in range(4):
        _button(dialog, "firstRunNextButton").click()
    scan_now = dialog.findChild(QCheckBox, "firstRunScanNowCheckBox")
    assert scan_now is not None
    scan_now.setChecked(True)
    tour_button = _button(dialog, "firstRunFinishTourButton")
    assert tour_button.text() == "Finish and take the tour"
    assert tour_button.property("kind") == "primary"

    tour_button.click()

    tour = window.guidance.tour
    qtbot.waitUntil(lambda: tour.running)
    assert scans == ["scan"]
    assert 2 <= tour.total <= 7
    tour.next()
    tour.skip()
    window.home_workspace.tour_button.click()
    tour.offer.resume_button.click()
    assert tour.position == 1 and tour.total <= 7
    while tour.position + 1 < tour.total:
        tour.next()
    assert tour.current_step.key == "home"
    tour.next()
    window.guidance.request_tour()
    assert tour.total > 7
    assert tour.current_step is not None and tour.current_step.key == "navigation"
    assert tour.popover.count.text() == f"Step 1 of {tour.total}"
    assert stored == []


def test_welcome_and_direct_summary_skip_building_the_optional_assistant(
    window: MainWindow,
) -> None:
    dialog = _open_setup(window)
    assert dialog.findChild(first_run.AssistantStep) is None
    dialog.go_next()
    dialog.go_next()
    dialog.summary_button.click()
    assert dialog.page_index == 5
    assert dialog.plan().assistant is None
    assert dialog.findChild(first_run.AssistantStep) is None
    dialog.go_back()
    dialog.go_next()
    dialog.go_next()
    assert dialog.page_index == 4
    assert dialog.findChild(first_run.AssistantStep) is dialog.assistant_step
    dialog.reject()


def test_the_setup_opens_by_itself_only_on_a_first_install(qtbot: Any, window: MainWindow) -> None:
    window.start_guidance(first_install=False)
    QApplication.processEvents()
    assert not [dialog for dialog in window.findChildren(FirstRunDialog) if dialog.isVisible()]
    assert not window.guidance.tour.offer_visible

    window.start_guidance(first_install=True)

    qtbot.waitUntil(
        lambda: any(dialog.isVisible() for dialog in window.findChildren(FirstRunDialog))
    )


def test_safe_mode_opens_nothing_at_start(qtbot: Any, window: MainWindow) -> None:
    window.set_safe_mode(True)

    window.start_guidance(first_install=True)
    QApplication.processEvents()

    assert not window.findChildren(FirstRunDialog)


def _launch_with_fake_window(
    monkeypatch: pytest.MonkeyPatch, paths: AppPaths, observed: dict[str, object]
) -> None:
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    monkeypatch.setattr(app_module, "configure_logging", lambda *, log_path: None)

    class FakeApplication:
        @staticmethod
        def instance() -> None:
            return None

        def __init__(self, _argv: list[str]) -> None:
            pass

        def setApplicationName(self, _name: str) -> None:
            pass

        def setApplicationVersion(self, _version: str) -> None:
            pass

        def setWindowIcon(self, _icon: object) -> None:
            pass

        def setStyleSheet(self, _stylesheet: str) -> None:
            pass

        def exec(self) -> int:
            return 0

    class FakeWindow:
        def __init__(self, _session_factory: object, **_options: object) -> None:
            pass

        def setWindowIcon(self, _icon: object) -> None:
            pass

        def show(self) -> None:
            pass

        def start_guidance(self, *, first_install: bool) -> None:
            observed["first_install"] = first_install

    monkeypatch.setattr(app_module, "QApplication", FakeApplication)
    monkeypatch.setattr(
        app_module.StartupPresenter,
        "run",
        lambda _self, work, _read_view, **_options: work(lambda: None),
    )
    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)
    # 0.9.0: on a busy CI machine the previous launch's recovery thread could still hold the
    # writer lease when the next launch started, which then opened read-only without the guide.
    # Run the recovery inline so each launch has given the lease back before it returns.
    monkeypatch.setattr(desktop_writer_module, "_start_recovery_thread", lambda target: target())
    assert app_module.launch_app(paths=paths) == 0


def test_a_fresh_profile_is_a_first_install_and_an_existing_one_is_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fresh = AppPaths.from_base(tmp_path / "fresh")
    assert app_module.is_first_install(fresh)
    observed: dict[str, object] = {}

    _launch_with_fake_window(monkeypatch, fresh, observed)

    assert observed["first_install"] is True
    # The database now exists: the next start is not a first install.
    assert not app_module.is_first_install(fresh)
    _launch_with_fake_window(monkeypatch, fresh, observed)
    # 0.8.67: the guide was neither finished nor closed, so it opens again.
    assert observed["first_install"] is True
    with create_session_factory(create_database(fresh.database_path)).begin() as session:
        assert FirstStartRepository(session).finish()
    _launch_with_fake_window(monkeypatch, fresh, observed)
    assert observed["first_install"] is False

    existing = AppPaths.from_base(tmp_path / "existing")
    existing.data_dir.mkdir(parents=True)
    engine = create_database(existing.database_path)
    # Before the guide existed a library had no waiting mark at all.
    with engine.begin() as connection:
        connection.execute(delete(AppSettingModel).where(AppSettingModel.key == FIRST_START_KEY))
    engine.dispose()
    _launch_with_fake_window(monkeypatch, existing, observed)
    assert observed["first_install"] is False


def test_an_existing_profile_shows_its_folders_and_keeps_its_keys(
    qtbot: Any, session_factory: SessionFactory, music: Path, stored: list[tuple[str, str]]
) -> None:
    from beatneat.domain.scope import ScanRoot

    with session_factory() as session:
        UserSettingsRepository(session).save(
            UserSettings(
                online_lookup_enabled=True,
                acoustid_enabled=True,
                acoustid_credential_ref="keyring:beatneat/acoustid",
            )
        )
        RootRepository(session).upsert_root(ScanRoot(music, recursive=True), available=True)
        session.commit()
    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)
    dialog = _open_setup(window)

    folders = dialog.folder_list
    assert folders.count() == 1 and folders.item(0).text() == f"{music}  (already added)"
    folders.setCurrentRow(0)
    assert not _button(dialog, "firstRunRemoveFolderButton").isEnabled()
    key = dialog.findChild(QLineEdit, "firstRunAcoustidKeyEdit")
    assert key is not None and key.placeholderText().startswith("A key is stored.")
    for _page in range(5):
        dialog.go_next()
    summary = dialog.findChild(QLabel, "firstRunSummaryText")
    assert summary is not None and "Music folders: 1 already added." in summary.text()

    _button(dialog, "firstRunFinishButton").click()

    # Nothing changed: no secret stored, the reference and the folder kept.
    assert stored == []
    assert window._user_settings.acoustid_credential_ref == "keyring:beatneat/acoustid"
    with session_factory() as session:
        assert [root.path for root in RootRepository(session).list_roots()] == [music]


def test_plex_needs_an_address_and_stores_its_token(
    qtbot: Any, window: MainWindow, stored: list[tuple[str, str]]
) -> None:
    dialog = _open_setup(window)
    for _page in range(3):
        dialog.go_next()
    plex = dialog.findChild(QCheckBox, "firstRunPlexEnabledCheckBox")
    address = dialog.findChild(QLineEdit, "firstRunPlexUrlEdit")
    token = dialog.findChild(QLineEdit, "firstRunPlexTokenEdit")
    assert plex is not None and address is not None and token is not None
    assert not address.isEnabled()
    plex.setChecked(True)
    address.setText("plex.local:32400")

    dialog.go_next()

    assert dialog.page_index == 3
    assert "http:// or https://" in dialog.plex_status.text() and dialog.plex_status.isVisible()

    address.setText("http://plex.local:32400")
    token.setText("plex-token")
    dialog.go_next()
    assert dialog.page_index == 4
    dialog.go_next()
    assert "Plex: on, http://plex.local:32400." in dialog.summary_text.text()

    _button(dialog, "firstRunFinishButton").click()

    assert stored == [("keyring:beatneat/plex", "plex-token")]
    assert window._user_settings.plex_enabled
    assert window._user_settings.plex_server_url == "http://plex.local:32400"
    assert window._user_settings.plex_credential_ref == "keyring:beatneat/plex"
    assert window.settings_controls.plex_enabled_setting.isChecked()


def test_a_refused_secret_keeps_the_setup_open_and_says_why(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_reference: str, _secret: str) -> None:
        raise CredentialStorageError("Windows credential storage is unavailable.")

    for module in (navigation_controller, maintenance_controller):
        monkeypatch.setattr(module, "store_keyring_secret", refuse)
    dialog = _open_setup(window)
    dialog.go_next()
    dialog.go_next()
    dialog.online_checkbox.setChecked(True)
    dialog.acoustid_checkbox.setChecked(True)
    dialog.acoustid_key_edit.setText("client-key")
    dialog.go_next()
    dialog.go_next()
    dialog.go_next()

    _button(dialog, "firstRunFinishButton").click()

    assert dialog.isVisible()
    assert dialog.finish_status.isVisible()
    assert "The AcoustID application API key was not stored" in dialog.finish_status.text()
    assert dialog.finish_status.property("statusTone") == "danger"
    # The other choices were saved; the reference stays unset.
    assert window._user_settings.online_lookup_enabled
    assert window._user_settings.acoustid_credential_ref is None


def test_closing_the_setup_early_saves_nothing(
    qtbot: Any, window: MainWindow, music: Path, session_factory: SessionFactory
) -> None:
    dialog = _open_setup(window, music)
    dialog.go_next()
    _button(dialog, "firstRunAddFolderButton").click()
    dialog.go_next()
    dialog.online_checkbox.setChecked(True)

    _button(dialog, "firstRunCloseButton").click()

    assert not dialog.isVisible()
    with session_factory() as session:
        assert RootRepository(session).list_roots() == []
        assert not UserSettingsRepository(session).load().online_lookup_enabled


def test_the_plan_is_applied_secrets_first_then_settings_then_folders(tmp_path: Path) -> None:
    order: list[str] = []
    plan = FirstRunPlan(
        folders=(tmp_path / "A", tmp_path / "B"),
        recursive=False,
        fingerprint_executable="C:/Tools/fpcalc.exe",
        online_lookup_enabled=True,
        acoustid_enabled=True,
        musicbrainz_enabled=False,
        plex_enabled=False,
        plex_server_url="",
        acoustid_key="key",
    )

    def persist(settings: UserSettings) -> bool:
        order.append("settings")
        return True

    def add_root(path: Path, recursive: bool) -> None:
        order.append(f"root {path.name} {recursive}")
        if path.name == "B":
            raise ValueError("not a folder")

    result = apply_first_run_plan(
        plan,
        settings=UserSettings(),
        persist=persist,
        add_root=add_root,
        store_secret=lambda reference, _secret: order.append(f"secret {reference}"),
        assistant_keys=MemoryAssistantKeys(),
        confirm_assistant=lambda _consent: order.append("consent"),
    )

    assert order == [
        "secret keyring:beatneat/acoustid",
        "settings",
        "root A False",
        "root B False",
    ]
    assert result.settings.fingerprint_executable == "C:/Tools/fpcalc.exe"
    assert not result.settings.musicbrainz_enabled
    assert result.settings.plex_server_url == UserSettings().plex_server_url
    assert set(result.changed) == {
        "fingerprint_executable",
        "online_lookup_enabled",
        "acoustid_enabled",
        "musicbrainz_enabled",
        "acoustid_credential_ref",
    }
    assert result.folders_added == (tmp_path / "A",)
    assert result.problems == (f"{tmp_path / 'B'} was not added: not a folder",)
    assert not result.complete
    assert "key" not in repr(plan)

    # A read-only window saves nothing and says so.
    refused = apply_first_run_plan(
        plan,
        settings=UserSettings(),
        persist=lambda _settings: False,
        add_root=lambda _path, _recursive: None,
        store_secret=lambda _reference, _secret: None,
        assistant_keys=MemoryAssistantKeys(),
        confirm_assistant=lambda _consent: None,
    )
    assert refused.changed == ()
    assert refused.problems[0].startswith("Settings were not saved")


def test_saved_account_does_not_claim_online_access_when_lookups_are_off(
    window: MainWindow,
) -> None:
    dialog = _open_setup(window)
    dialog.online_checkbox.setChecked(False)
    dialog.account_connected()
    assert "off" in dialog.connection_status.text().lower()
    dialog.online_checkbox.setChecked(True)
    dialog.acoustid_checkbox.setChecked(True)
    assert dialog.connection_status.text() == "Connected to AcoustID."
    dialog.acoustid_checkbox.setChecked(False)
    assert "off" in dialog.connection_status.text().lower()
    dialog.reject()
