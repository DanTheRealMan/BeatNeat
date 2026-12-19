"""Application bootstrap side-effect ordering tests."""

import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QPushButton
from sqlalchemy.orm import sessionmaker

from beatneat.application import transaction_recovery
from beatneat.application.artwork_projection import ArtworkProjectionRecoverySummary
from beatneat.application.artwork_recovery import ArtworkRecoverySummary
from beatneat.application.bulk_file_recovery import BulkFileRecoverySummary
from beatneat.application.file_projection import FileProjectionRecoverySummary
from beatneat.application.file_recovery import FileRecoverySummary
from beatneat.application.lossless_conversion import LosslessRecoverySummary
from beatneat.application.startup_timings import save_screen_hint
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers import credential_entries
from beatneat.ui import app as app_module
from beatneat.ui.appearance import keyed_window_stylesheet
from beatneat.ui.theme import stylesheet_for_theme


@pytest.fixture(autouse=True)
def surface_startup_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def report(_presenter, _crash_store, _paths, error, **_options):
        raise error

    monkeypatch.setattr(app_module, "_handle_startup_failure", report)


class _FreeLeaseWriter:
    """0.7.80: the desktop's writer lease, free at start, so the recovery runs at once.

    The tests below fake the database (``create_database`` returns ``object()``), so the real
    lease cannot attach to it; ``tests/unit/test_v0775_desktop_writer_lease.py`` covers the lease.
    """

    def __init__(self, _engine: object, *, recover: Callable[[], int]) -> None:
        self._recover = recover
        self.recovered_jobs = 0
        self.holder = None

    def start(self) -> bool:
        self.recovered_jobs = self._recover()
        return True

    def stop(self) -> None:
        pass


def test_startup_preview_falls_back_from_invalid_saved_appearance(tmp_path: Path) -> None:
    # 0.8.64 (T1015c): before the database opens, the copy of the choices beside it decides.
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    save_screen_hint(paths.data_dir, "always", "unsupported", "too-large")

    view = app_module._startup_view(paths)

    assert (view.mode, view.theme, view.font_size) == ("always", "system", "medium")


def test_launch_app_creates_dirs_before_configuring_file_logging(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    """The desktop bootstrap owns directory creation and structured file logging."""
    paths = AppPaths.from_base(tmp_path)
    events: list[str] = []
    application_versions: list[str] = []

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    def fake_configure_logging(*, log_path: Path | None) -> None:
        assert paths.data_dir.exists()
        assert paths.cache_dir.exists()
        assert paths.log_dir.exists()
        assert log_path == paths.log_dir / "beatneat.jsonl"
        events.append("logging")

    class FakeApplication:
        @staticmethod
        def instance() -> None:
            return None

        def __init__(self, _argv: list[str]) -> None:
            events.append("app")

        def setApplicationName(self, _name: str) -> None:
            pass

        def setApplicationVersion(self, version: str) -> None:
            application_versions.append(version)

        def setWindowIcon(self, _icon: object) -> None:
            pass

        def setStyleSheet(self, _stylesheet: str) -> None:
            pass

        def exec(self) -> int:
            return 0

    class FakeWindow:
        def __init__(
            self,
            _session_factory: object,
            *,
            user_settings: UserSettings,
            settings_base: UserSettings | None = None,
            diagnostics_log_path: Path,
            cache_dir: Path,
            show_disk_alerts: bool,
            update_state_path: Path,
            defer_startup_work: bool = False,
            sqlite_folder: Path | None = None,
        ) -> None:
            assert user_settings == UserSettings()
            # 0.8.64: the settings read from the database are the window's base copy.
            assert settings_base == user_settings
            assert diagnostics_log_path == paths.log_dir / "beatneat.jsonl"
            assert cache_dir == paths.cache_dir
            assert show_disk_alerts
            # 0.7.72: the desktop schedules update checks with the shared state file.
            assert update_state_path == paths.data_dir / "update-check-state.json"
            # 0.7.74: the desktop shows its window before the heavy reads.
            assert defer_startup_work
            events.append("window")

        def setWindowIcon(self, _icon: object) -> None:
            pass

        def show(self) -> None:
            events.append("show")

        def inspect_transaction_recovery_in_background(self) -> None:
            # 0.7.74: the recovery-attention inspection runs after the window is shown.
            events.append("recovery-attention")

    monkeypatch.setattr(app_module, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(app_module, "QApplication", FakeApplication)
    # Windows draws an .ico through the running application, which this stand-in is not.
    monkeypatch.setattr(app_module, "load_application_icon", QIcon)
    monkeypatch.setattr(
        app_module.StartupPresenter,
        "run",
        lambda _self, work, _read_view, **_options: work(lambda: None),
    )
    monkeypatch.setattr(app_module, "start_navidrome_scans", lambda *_a, **_kw: None)
    monkeypatch.setattr(app_module, "create_desktop_writer", _FreeLeaseWriter)
    monkeypatch.setattr(
        app_module,
        "recover_interrupted_jobs",
        lambda _session_factory: events.append("recovery"),
    )

    def recover_artwork(_event_store: object, **_options: object) -> ArtworkRecoverySummary:
        events.append("artwork-recovery")
        return ArtworkRecoverySummary()

    monkeypatch.setattr(transaction_recovery, "recover_artwork_transactions", recover_artwork)

    class FakeArtworkProjectionService:
        def __init__(self, *, session_factory: object) -> None:
            assert session_factory is not None

        def recover_pending(self) -> ArtworkProjectionRecoverySummary:
            events.append("artwork-projection-recovery")
            return ArtworkProjectionRecoverySummary()

    monkeypatch.setattr(
        transaction_recovery,
        "ArtworkProjectionService",
        FakeArtworkProjectionService,
        raising=False,
    )

    def recover_files(_event_store: object, **_options: object) -> FileRecoverySummary:
        events.append("file-recovery")
        return FileRecoverySummary()

    monkeypatch.setattr(transaction_recovery, "recover_file_transactions", recover_files)
    monkeypatch.setattr(
        transaction_recovery,
        "recover_bulk_file_transactions",
        lambda **_kwargs: BulkFileRecoverySummary(),
    )

    class FakeProjectionService:
        def __init__(self, *, session_factory: object) -> None:
            assert session_factory is not None

        def recover_pending(self) -> FileProjectionRecoverySummary:
            events.append("projection-recovery")
            return FileProjectionRecoverySummary()

        def project(self, _operation_id: str) -> None:
            pass

    monkeypatch.setattr(transaction_recovery, "FileProjectionService", FakeProjectionService)
    monkeypatch.setattr(
        transaction_recovery,
        "recover_interrupted_conversions",
        lambda _store: LosslessRecoverySummary(),
    )
    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)

    assert app_module.launch_app() == 0
    assert events == [
        "app",
        "logging",
        "recovery",
        "artwork-recovery",
        "artwork-projection-recovery",
        "file-recovery",
        "projection-recovery",
        "window",
        "show",
        "recovery-attention",
    ]
    assert application_versions == [app_module.__version__]


def test_launch_app_applies_saved_theme_and_diagnostics_before_window(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    """Persisted operational appearance and diagnostics settings apply at startup."""
    _launch_with_saved_settings(monkeypatch, tmp_path, safe_mode=False)


def test_a_safe_mode_launch_gives_the_window_no_settings_base(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    """0.8.64 (T1019): Safe Mode's session-only values have no base copy, so no save of the
    window can store them; the saved appearance still applies."""
    _launch_with_saved_settings(monkeypatch, tmp_path, safe_mode=True)


def _launch_with_saved_settings(monkeypatch: object, tmp_path: Path, *, safe_mode: bool) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    session_factory = create_session_factory(create_database(paths.database_path))
    expected = UserSettings(theme="system", diagnostics_enabled=False, scan_batch_size=432)
    with session_factory() as session:
        UserSettingsRepository(session).save(expected)
        session.commit()

    observed: dict[str, object] = {}
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    monkeypatch.setattr(
        app_module,
        "configure_logging",
        lambda *, log_path: observed.update(log_path=log_path),
    )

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

        def setStyleSheet(self, stylesheet: str) -> None:
            observed["stylesheet"] = stylesheet
            order.append("stylesheet")

        def exec(self) -> int:
            return 0

    order: list[str] = []
    monkeypatch.setattr(app_module, "register_bundled_fonts", lambda: order.append("fonts"))

    class FakeWindow:
        def __init__(
            self,
            _session_factory: object,
            *,
            user_settings: UserSettings,
            settings_base: UserSettings | None = None,
            diagnostics_log_path: Path,
            cache_dir: Path,
            show_disk_alerts: bool,
            update_state_path: Path,
            defer_startup_work: bool = False,
            sqlite_folder: Path | None = None,
        ) -> None:
            order.append("window")
            observed["settings"] = user_settings
            observed["settings_base"] = settings_base
            observed["diagnostics_log_path"] = diagnostics_log_path
            observed["cache_dir"] = cache_dir
            observed["show_disk_alerts"] = show_disk_alerts

        def setWindowIcon(self, _icon: object) -> None:
            pass

        def show(self) -> None:
            order.append("show")

    monkeypatch.setattr(app_module, "QApplication", FakeApplication)
    # Windows draws an .ico through the running application, which this stand-in is not.
    monkeypatch.setattr(app_module, "load_application_icon", QIcon)
    monkeypatch.setattr(
        app_module.StartupPresenter,
        "run",
        lambda _self, work, _read_view, **_options: work(lambda: None),
    )
    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)

    assert app_module.launch_app(safe_mode=safe_mode) == 0
    assert credential_entries._COPYING is not safe_mode, "Safe Mode copies no saved key"
    assert observed["log_path"] is None
    # Follow Windows: an unknown colour scheme (the test platform) shows Midnight.
    # 0.8.35 (part QA): the window keeps one keyed sheet, the theme's own sheet first and then
    # the other theme and Text sizes as keyed copies, so a switch restyles in turns.
    assert observed["stylesheet"] == keyed_window_stylesheet("system", "medium")
    assert observed["stylesheet"].startswith(stylesheet_for_theme("system", "medium"))
    assert observed["stylesheet"].startswith(stylesheet_for_theme("midnight", "medium"))
    # The bundled fonts are registered before the first window is built; 0.8.x: the style sheet
    # is applied once the window is built, before it is shown (each widget polished once).
    assert order == ["fonts", "window", "stylesheet", "show"]
    assert observed["diagnostics_log_path"] == paths.log_dir / "beatneat.jsonl"
    # 0.8.64: the window's base copy is the settings read from the database; Safe Mode's
    # session-only values (online lookups and the like turned off) have none, so nothing is
    # saved from them.
    if safe_mode:
        session_only = observed["settings"]
        assert isinstance(session_only, UserSettings)
        assert session_only.scan_batch_size == 432 and not session_only.online_lookup_enabled
        assert observed["settings_base"] is None
    else:
        assert observed["settings"] == expected
        assert observed["settings_base"] == expected


def test_launch_app_applies_packaged_icon_to_application_and_window(
    monkeypatch: object,
    tmp_path: Path,
) -> None:
    """The branded packaged icon reaches both taskbar/application and window surfaces."""
    paths = AppPaths.from_base(tmp_path)
    observed: dict[str, object] = {}
    branded_icon = object()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    monkeypatch.setattr(app_module, "configure_logging", lambda *, log_path: None)
    monkeypatch.setattr(app_module, "create_database", lambda _path: object())
    monkeypatch.setattr(app_module, "create_desktop_writer", _FreeLeaseWriter)
    monkeypatch.setattr(app_module, "create_session_factory", lambda _engine: sessionmaker())
    monkeypatch.setattr(app_module, "start_navidrome_scans", lambda *_a, **_kw: None)
    monkeypatch.setattr(app_module, "load_user_settings", lambda _factory: UserSettings())
    monkeypatch.setattr(app_module, "recover_interrupted_jobs", lambda _factory: 0)
    monkeypatch.setattr(
        transaction_recovery,
        "recover_media_transactions",
        lambda *_args, **_kwargs: transaction_recovery.TransactionRecoverySummary(0, 0, 0, 0),
    )
    monkeypatch.setattr(
        app_module,
        "load_application_icon",
        lambda: branded_icon,
        raising=False,
    )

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

        def setStyleSheet(self, _stylesheet: str) -> None:
            pass

        def setWindowIcon(self, icon: object) -> None:
            observed["application_icon"] = icon

        def exec(self) -> int:
            return 0

    class FakeWindow:
        def __init__(
            self,
            _session_factory: object,
            *,
            user_settings: UserSettings,
            settings_base: UserSettings | None = None,
            diagnostics_log_path: Path,
            cache_dir: Path,
            show_disk_alerts: bool,
            update_state_path: Path,
            defer_startup_work: bool = False,
            sqlite_folder: Path | None = None,
        ) -> None:
            assert user_settings == UserSettings()
            assert settings_base == user_settings
            assert diagnostics_log_path == paths.log_dir / "beatneat.jsonl"
            assert cache_dir == paths.cache_dir
            assert show_disk_alerts

        def setWindowIcon(self, icon: object) -> None:
            observed["window_icon"] = icon

        def show(self) -> None:
            pass

    monkeypatch.setattr(app_module, "QApplication", FakeApplication)
    monkeypatch.setattr(
        app_module.StartupPresenter,
        "run",
        lambda _self, work, _read_view, **_options: work(lambda: None),
    )
    monkeypatch.setattr(app_module, "MainWindow", FakeWindow)

    assert app_module.launch_app() == 0
    assert observed == {
        "application_icon": branded_icon,
        "window_icon": branded_icon,
    }


def test_packaged_application_icon_is_readable_at_windows_sizes(qtbot: object) -> None:
    """The shipped vector icon renders cleanly for title bars, taskbars, and large tiles."""
    icon = app_module.load_application_icon()

    assert not icon.isNull()
    for edge in (16, 24, 32, 48, 64, 128, 256):
        pixmap = icon.pixmap(QSize(edge, edge))
        assert not pixmap.isNull()
        assert pixmap.size() == QSize(edge, edge)


def test_windows_shell_identity_uses_stable_mp3_cleaner_application_id() -> None:
    """Taskbar grouping resolves to the branded application instead of Python."""

    observed: list[str] = []
    app_module.configure_windows_app_identity(platform="linux", setter=lambda value: 0)
    assert observed == []

    app_module.configure_windows_app_identity(
        platform="win32",
        setter=lambda value: observed.append(value) or 0,
    )

    assert observed == ["DanTheRealMan.MP3Cleaner"]


def test_light_theme_visually_distinguishes_disabled_actions(qtbot: object) -> None:
    """Unavailable Review actions must not look enabled in the Light theme."""
    button = QPushButton("Approve proposal")
    button.setObjectName("approveProposalButton")
    button.resize(180, 42)
    button.setStyleSheet(stylesheet_for_theme("light"))
    qtbot.addWidget(button)
    button.show()

    def rendered_hash(*, enabled: bool) -> str:
        button.setEnabled(enabled)
        button.ensurePolished()
        pixmap = QPixmap(button.size())
        pixmap.fill()
        button.render(pixmap)
        return hashlib.sha256(bytes(pixmap.toImage().constBits())).hexdigest()

    assert rendered_hash(enabled=True) != rendered_hash(enabled=False)


def test_midnight_theme_visually_distinguishes_disabled_primary_action(
    qtbot: object,
) -> None:
    button = QPushButton("Scan selected scope")
    button.setObjectName("scanButton")
    button.resize(180, 42)
    button.setStyleSheet(stylesheet_for_theme("midnight"))
    qtbot.addWidget(button)
    button.show()

    def rendered_hash(*, enabled: bool) -> str:
        button.setEnabled(enabled)
        button.ensurePolished()
        pixmap = QPixmap(button.size())
        pixmap.fill()
        button.render(pixmap)
        return hashlib.sha256(bytes(pixmap.toImage().constBits())).hexdigest()

    assert rendered_hash(enabled=True) != rendered_hash(enabled=False)


@pytest.mark.parametrize("failure", [False, True])
def test_move_arrival_uses_the_initial_recovery_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: bool
) -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from beatneat.application import data_move_start
    from beatneat.application.maintenance_activity import MaintenanceActivity

    paths = AppPaths.from_base(tmp_path)
    crash_store = SimpleNamespace(
        begin_session=lambda **_: SimpleNamespace(recovery_recommended=False),
        install_exception_hooks=lambda **_: None,
    )
    calls = []
    workers = []

    def create_writer(engine, *, recover):
        lease = app_module.WriterLease(
            engine, kind=app_module.DESKTOP_WRITER_KIND, acquire_in_background=False
        )
        return app_module.DesktopWriter(
            lease, recover=recover, defer_start=True, start_thread=workers.append
        )

    def recover(*_args, **_kwargs):
        calls.append("recovery")
        if failure:
            raise ValueError("failed to recover")
        return 0

    def arrival(root, factory, *, first_install, restored):
        assert root == paths.data_dir
        assert first_install and not restored
        job = MaintenanceActivity(factory, "Move library data", "Move library data", uuid4().hex)
        assert job.record("COMPLETED", "Moved a synthetic library.")
        calls.append("recorded")

    monkeypatch.setattr(app_module, "create_desktop_writer", create_writer)
    monkeypatch.setattr(app_module, "run_startup_recovery", recover)
    monkeypatch.setattr(app_module, "configure_logging", lambda **_: None)
    monkeypatch.setattr(data_move_start, "desktop_ready", arrival)
    prepared = app_module._prepare_desktop(paths, crash_store, lambda: None, safe_mode=False)
    try:
        assert not calls
        prepared.writer.start_pending_recovery()
        workers.pop()()
        assert calls == (["recovery"] if failure else ["recovery", "recorded"])
        assert prepared.writer.state == ("recovery_failed" if failure else "ready")
    finally:
        prepared.writer.stop()
        prepared.engine.dispose()
