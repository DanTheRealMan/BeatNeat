"""0.8.64 review, third round: before the database opens, the start-up window follows the hint
file alone (no hint: the defaults); the saved setting reconciles once after the database opened;
Close during the update wait does not wait for the installation check.

Offscreen Qt; synthetic databases and folders in a temporary folder.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from beatneat.application import startup_admission
from beatneat.application.startup_admission import StartupAdmission
from beatneat.application.startup_progress import StartupCancelled
from beatneat.application.startup_timings import load_screen_hint, save_screen_hint
from beatneat.config import AppPaths, UserSettings
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.ui import app as desktop
from beatneat.ui import startup_launch
from beatneat.ui.startup_launch import EarlyStart, load_application_icon
from beatneat.ui.startup_screen import StartupPresenter, StartupView, startup_view_from


def _run_events_for(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _events_until(done: Callable[[], bool], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        _run_events_for(20)
    assert done()


def _presenter(**options: Any) -> StartupPresenter:
    return StartupPresenter(load_application_icon(), **options)


def _visible(presenter: StartupPresenter) -> bool:
    return presenter.dialog is not None and presenter.dialog.isVisible()


def _alive(before: set[threading.Thread], name: str) -> bool:
    return any(
        thread not in before and thread.name == name and thread.is_alive()
        for thread in threading.enumerate()
    )


def _saved_screen(path: Path, mode: str) -> None:
    with closing(sqlite_library.connect(path)) as connection:
        connection.execute("CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT)")
        connection.execute("CREATE TABLE alembic_version(version_num TEXT)")
        connection.execute(
            "INSERT INTO app_settings VALUES (?, ?)",
            (USER_SETTINGS_KEY, json.dumps({"startup_screen": mode})),
        )
        connection.commit()


@pytest.fixture
def launch_at(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], EarlyStart]]:
    """``begin_desktop_start`` in a sandbox (the data and cache folders are ``tmp_path``)."""

    database = tmp_path / "inventory.sqlite3"
    monkeypatch.setattr(startup_launch, "platform_database_path", lambda: database)
    monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    started: list[EarlyStart] = []

    def start() -> EarlyStart:
        early = startup_launch.begin_desktop_start([], installation_seconds=0.01)
        assert early is not None
        started.append(early)
        return early

    yield start
    for early in started:
        early.close()
    startup_launch.take_early_start()


def _no_connections(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    opened: list[object] = []
    real_connect = sqlite_library.connect

    def connect(*args: Any, **options: Any) -> Any:
        opened.append(args)
        return real_connect(*args, **options)

    monkeypatch.setattr(sqlite_library, "connect", connect)
    return opened


# ---- before the database opens: the hint alone ------------------------------------------------


@pytest.mark.parametrize(("hint", "saved"), [("always", "never"), ("never", "always")])
def test_the_hint_decides_at_once_and_the_database_is_not_read(
    launch_at: Callable[[], EarlyStart],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hint: str,
    saved: str,
) -> None:
    _saved_screen(tmp_path / "inventory.sqlite3", saved)
    save_screen_hint(tmp_path, hint, "light", "medium")
    opened = _no_connections(monkeypatch)
    before = set(threading.enumerate())
    presenter = launch_at().presenter
    QApplication.processEvents()
    assert presenter.view is not None and presenter.view.mode == hint
    assert presenter.answering is (hint != "never")
    assert _visible(presenter) is (hint == "always")
    # The file checks on the thread bring the timings and the forecast, not other choices.
    _events_until(lambda: not _alive(before, "startup-preferences"))
    _run_events_for(50)
    assert presenter.view is not None and presenter.view.mode == hint
    assert presenter.view.timings is not None
    assert _visible(presenter) is (hint == "always")
    assert opened == []


def test_without_a_hint_the_defaults_decide(
    launch_at: Callable[[], EarlyStart], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved_screen(tmp_path / "inventory.sqlite3", "always")
    opened = _no_connections(monkeypatch)
    before = set(threading.enumerate())
    presenter = launch_at().presenter
    assert presenter.view is not None
    assert (presenter.view.mode, presenter.view.theme, presenter.view.font_size) == (
        "slow",
        "system",
        "medium",
    )
    _events_until(lambda: not _alive(before, "startup-preferences"))
    _run_events_for(50)
    assert presenter.view is not None and presenter.view.mode == "slow"
    assert opened == []


# ---- after the database opened: the saved setting, once ---------------------------------------


class _Window:
    first_data_reads = staticmethod(lambda: ())

    def show(self) -> None:
        return None


def _prepared() -> Any:
    return desktop._PreparedDesktop(
        engine=SimpleNamespace(dispose=lambda: None),  # type: ignore[arg-type]
        session_factory=object(),  # type: ignore[arg-type]
        settings=UserSettings(),
        writer=SimpleNamespace(stop=lambda: None),  # type: ignore[arg-type]
        writer_held=True,
        first_install=False,
        restore=SimpleNamespace(status="none"),  # type: ignore[arg-type]
        recovery_notice=SimpleNamespace(),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(("hint", "saved"), [("always", "never"), ("never", "always")])
def test_the_saved_setting_reconciles_once_the_database_is_open(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hint: str,
    saved: str,
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    paths.data_dir.mkdir(parents=True)
    engine = create_database(paths.database_path)
    factory = create_session_factory(engine)
    with factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(startup_screen=saved, theme="midnight", font_size="large")  # type: ignore[arg-type]
        )
    # The copy beside the database is out of date (say, a restore brought other settings back).
    save_screen_hint(paths.data_dir, hint, "light", "medium", force=True)
    presenter = _presenter(delay_ms=60_000)
    presenter.preferences_ready(
        startup_view_from(load_screen_hint(paths.data_dir), None, confirmed=False)
    )
    QApplication.processEvents()
    assert _visible(presenter) is (hint == "always")
    seen: dict[str, object] = {}

    def prepare(*_args: object, database_opened: Any = None, **_options: object) -> Any:
        seen["reconciled"] = database_opened is not None
        if database_opened is not None:
            database_opened(factory)
        return _prepared()

    def build(*_args: object, **_options: object) -> _Window:
        view = presenter.view
        seen["mode"] = None if view is None else view.mode
        seen["visible"] = _visible(presenter)
        return _Window()

    monkeypatch.setattr(desktop, "_prepare_desktop", prepare)
    monkeypatch.setattr(desktop, "_build_desktop_window", build)
    monkeypatch.setattr(desktop, "_wait_for_first_reads", lambda *_args: None)
    monkeypatch.setattr(desktop, "_run_desktop", lambda *_args, **_options: 0)
    try:
        exit_code = desktop._start_desktop(
            qapp, load_application_icon(), paths, safe_mode=False, presenter=presenter
        )
    finally:
        engine.dispose()
    assert exit_code == 0
    assert seen == {"reconciled": True, "mode": saved, "visible": saved == "always"}
    assert load_screen_hint(paths.data_dir) == {
        "startup_screen": saved,
        "theme": "midnight",
        "font_size": "large",
    }


# ---- Close during the update wait does not wait for the installation check --------------------


def test_closing_the_update_wait_does_not_wait_for_the_installation_check(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup_admission, "_FIRST_RECHECK_SECONDS", 0.01)
    checking = threading.Event()
    release = threading.Event()
    calls: list[int] = []

    def pending() -> bool:
        calls.append(1)
        return len(calls) == 1

    def verify() -> bool:
        checking.set()
        release.wait(5)
        return True

    presenter = _presenter()
    closed: list[float] = []
    timer = QTimer()
    timer.setInterval(10)

    def close() -> None:
        if checking.is_set() and presenter.dialog is not None:
            timer.stop()
            closed.append(time.monotonic())
            presenter.dialog.close()

    timer.timeout.connect(close)
    timer.start()
    try:
        with pytest.raises(StartupCancelled):
            presenter.run(
                lambda _check: pytest.fail("Close must stop the start"),
                lambda: StartupView("never", "system", "medium", None, confirmed=False),
                admission=StartupAdmission(pending, verify),
            )
        assert closed and time.monotonic() - closed[0] < 0.3
    finally:
        release.set()
        timer.stop()
        presenter.handoff()
