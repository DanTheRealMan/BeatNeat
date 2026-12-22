"""0.8.64 review, fourth round: a clean close no longer writes the hint (a read-only window's
choices may be older than the committed ones), the start's reconcile writes what is committed
when it writes, also after a restore brought older settings back, and a re-read of the hint
that finds nothing keeps the choices the first read found.

Offscreen Qt; synthetic databases and folders in a temporary folder.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from sqlalchemy import delete, update

from beatneat.application import startup_timings
from beatneat.application.startup_timings import load_screen_hint, save_screen_hint
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db import saved_settings, settings_repository
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.ui import app as desktop
from beatneat.ui import startup_launch
from beatneat.ui.startup_launch import EarlyStart, load_application_icon
from beatneat.ui.startup_screen import StartupPresenter


def _paths(tmp_path: Path) -> AppPaths:
    paths = AppPaths.from_base(tmp_path / "app")
    for folder in (paths.data_dir, paths.cache_dir, paths.log_dir):
        folder.mkdir(parents=True, exist_ok=True)
    return paths


def _commit(database: Path, mode: str) -> None:
    engine = create_database(database)
    try:
        with create_session_factory(engine).begin() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.load().model_copy(update={"startup_screen": mode}))
    finally:
        engine.dispose()


def _saved(database: Path) -> str | None:
    document = saved_settings.read_saved_settings_document(database)
    return None if document is None else str(document["startup_screen"])


def _hint(folder: Path) -> str | None:
    hint = load_screen_hint(folder)
    return None if hint is None else hint["startup_screen"]


def _run_events_for(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _visible(presenter: StartupPresenter) -> bool:
    return presenter.dialog is not None and presenter.dialog.isVisible()


@pytest.fixture
def launch_in(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[Path], EarlyStart]]:
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    started: list[EarlyStart] = []

    def start(data_dir: Path) -> EarlyStart:
        monkeypatch.setattr(
            startup_launch, "platform_database_path", lambda: data_dir / "inventory.sqlite3"
        )
        monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: data_dir)
        monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: data_dir)
        early = startup_launch.begin_desktop_start([], installation_seconds=0.01)
        assert early is not None
        started.append(early)
        return early

    yield start
    for early in started:
        early.close()
    startup_launch.take_early_start()


# ---- a clean close writes no hint --------------------------------------------------------------


class _Window:
    first_data_reads = staticmethod(lambda: ())

    def __init__(self, settings: UserSettings) -> None:
        self._user_settings = settings

    def show(self) -> None:
        return None

    def show_read_only_notice(self) -> None:
        return None


def test_a_read_only_close_keeps_the_never_the_server_committed_meanwhile(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    launch_in: Callable[[Path], EarlyStart],
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    engine = create_database(paths.database_path)
    try:
        with create_session_factory(engine)() as session:
            at_start = UserSettingsRepository(session).load()  # the read-only window's copy
    finally:
        engine.dispose()
    # While the window is open read-only, the writer (the local web or MCP server) saves Never.
    with closing(AutomationService.open(paths)) as service:
        service.update_settings({"startup_screen": "never"})
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")

    prepared = desktop._PreparedDesktop(
        engine=SimpleNamespace(dispose=lambda: None),  # type: ignore[arg-type]
        session_factory=object(),  # type: ignore[arg-type]
        settings=at_start,
        writer=SimpleNamespace(  # type: ignore[arg-type]
            stop=lambda: None, holder="BeatNeat automation server", recovered_jobs=()
        ),
        writer_held=False,
        first_install=False,
        restore=SimpleNamespace(  # type: ignore[arg-type]
            status="none", receipt=None, holder=None, compaction=None
        ),
        recovery_notice=SimpleNamespace(recovery_recommended=False),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(desktop, "_prepare_desktop", lambda *_args, **_options: prepared)
    monkeypatch.setattr(desktop, "_build_desktop_window", lambda *_a, **_k: _Window(at_start))
    monkeypatch.setattr(desktop, "_wait_for_first_reads", lambda *_args: None)
    monkeypatch.setattr(desktop, "start_library_statistics", lambda *_a, **_k: None)
    monkeypatch.setattr(desktop, "start_navidrome_scans", lambda *_a, **_k: None)
    monkeypatch.setattr(desktop, "freeze_start_up_objects", lambda: None)
    monkeypatch.setattr(desktop, "track_gui_activity", lambda _app: lambda: None)
    monkeypatch.setattr(desktop, "finish_background_threads", lambda _window: 0)
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    exit_code = desktop._start_desktop(
        SimpleNamespace(exec=lambda: 0),  # type: ignore[arg-type]
        load_application_icon(),
        paths,
        safe_mode=False,
        presenter=presenter,
    )
    assert exit_code == 0
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")
    next_start = launch_in(paths.data_dir).presenter
    QApplication.processEvents()
    assert not _visible(next_start)


# ---- the reconcile writes what is committed when it writes ------------------------------------


def _session_factory(paths: AppPaths) -> tuple[Any, Any]:
    engine = create_database(paths.database_path)
    return engine, create_session_factory(engine)


def test_the_reconcile_writes_the_setting_committed_after_the_settings_step(
    qapp: QApplication, tmp_path: Path
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    engine, factory = _session_factory(paths)
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    try:
        # After the start's settings step loaded Always, the server commits Never.
        with closing(AutomationService.open(paths)) as service:
            service.update_settings({"startup_screen": "never"})
        desktop._reconcile_screen_choices(presenter, paths.data_dir, factory)
        _run_events_for(50)
        assert presenter.view is not None and presenter.view.mode == "never"
    finally:
        presenter.handoff()
        engine.dispose()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_a_commit_between_the_reconciles_read_and_its_write_still_wins(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    engine, factory = _session_factory(paths)
    real_write = desktop.save_screen_hint
    raced: list[bool] = []
    published: list[str | None] = []

    def write_after_a_commit(*arguments: Any, **options: Any) -> None:
        if not raced:
            raced.append(True)
            # The server commits Never (and writes its hint) just before the reconcile writes.
            with closing(AutomationService.open(paths)) as service:
                service.update_settings({"startup_screen": "never"})
        real_write(*arguments, **options)
        # Even briefly publishing the stale copy could affect a launch at this point.
        published.append(_hint(paths.data_dir))

    monkeypatch.setattr(desktop, "save_screen_hint", write_after_a_commit)
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    try:
        desktop._reconcile_screen_choices(presenter, paths.data_dir, factory)
        _run_events_for(50)
    finally:
        presenter.handoff()
        engine.dispose()
    assert raced
    assert published and set(published) == {"never"}
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_a_restore_that_brings_older_settings_back_still_reconciles(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "never")
    # A restore brought back a database whose settings (Always) were saved before the hint was.
    engine, factory = _session_factory(paths)
    try:
        pending: list[Callable[[], None]] = []
        publish = settings_repository.save_screen_hint

        def postpone(*args: Any, **kwargs: Any) -> None:
            pending.append(lambda: publish(*args, **kwargs))

        with monkeypatch.context() as patch:
            patch.setattr(settings_repository, "save_screen_hint", postpone)
            _commit(paths.database_path, "slow")
        assert len(pending) == 1
        with factory.begin() as session:
            row = session.get(AppSettingModel, USER_SETTINGS_KEY)
            assert row is not None
            document = UserSettings.model_validate_json(row.value).model_copy(
                update={"startup_screen": "always"}
            )
            session.execute(
                update(AppSettingModel)
                .where(AppSettingModel.key == USER_SETTINGS_KEY)
                .values(
                    value=document.model_dump_json(),
                    updated_at=datetime.now(UTC) - timedelta(days=30),
                )
            )
            # A backup made before saves had sequence numbers.
            session.execute(
                delete(AppSettingModel).where(AppSettingModel.key == "startup-screen-sequence-v1")
            )
        assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("always", "never")
        presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
        try:
            desktop._reconcile_screen_choices(presenter, paths.data_dir, factory)
            _run_events_for(50)
            assert presenter.view is not None and presenter.view.mode == "always"
        finally:
            presenter.handoff()
    finally:
        engine.dispose()
    assert _hint(paths.data_dir) == "always"
    pending[0]()  # even a higher sequence in the replaced database has lost its authority
    assert _hint(paths.data_dir) == "always"
    # The next save, with a new commit stamp, replaces the reconciled hint as usual.
    _commit(paths.database_path, "never")
    assert _hint(paths.data_dir) == "never"


# ---- a re-read that finds no hint keeps what the first read found -----------------------------


def test_a_failed_reread_keeps_the_never_the_first_read_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launch_in: Callable[[Path], EarlyStart]
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _commit(data_dir / "inventory.sqlite3", "never")
    real_load = startup_launch.load_screen_hint
    reads: list[str] = []

    def load(folder: Path) -> dict[str, str] | None:
        reads.append(threading.current_thread().name)
        return real_load(folder) if len(reads) == 1 else None  # the re-reads fail

    monkeypatch.setattr(startup_launch, "load_screen_hint", load)
    presenter = launch_in(data_dir).presenter
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and len(reads) < 2:
        _run_events_for(20)
    _run_events_for(100)
    assert len(reads) >= 2
    assert presenter.view is not None and presenter.view.mode == "never"
    assert presenter.view.timings is not None  # the re-read's timings still arrived
    assert not _visible(presenter)


def test_a_reader_retrying_a_held_hint_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_screen_hint(tmp_path, "never", "system", "medium")
    real_open = Path.open
    failures: list[int] = []

    def flaky_open(path: Path, *arguments: Any, **options: Any) -> Any:
        if path.name == "startup-screen.json" and len(failures) < 2:
            failures.append(1)
            raise PermissionError(13, "synthetic: the file is being replaced")
        return real_open(path, *arguments, **options)

    monkeypatch.setattr(Path, "open", flaky_open)
    hint = startup_timings.load_screen_hint(tmp_path)
    assert hint is not None and hint["startup_screen"] == "never"
