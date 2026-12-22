"""0.8.64 review, third round: the start-up window's choices come from the hint file alone before
the database opens, every saved setting rewrites that file, and Cancel or Close never waits for
optional work.

Synthetic databases and folders in a temporary folder; the child processes run Qt offscreen.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.test_v0864_startup_light_imports import child_environment

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.application.startup_admission import StartupAdmission
from beatneat.application.startup_progress import StartupCancelled
from beatneat.application.startup_timings import load_screen_hint, save_screen_hint
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository

# ---- the start-up window itself loads no SQLite and reads no database -------------------------
# Scope: begin_desktop_start and its own thread, called directly. In a real launch the optional
# SQLite self-test (__main__ starts it first) does load SQLite, on its own temporary databases;
# it never opens inventory.sqlite3, which is allowed.

_EARLY_START_CHILD = """
import json, sys, threading, time
from pathlib import Path
from types import SimpleNamespace

root = Path(sys.argv[1])
from beatneat import platform_paths

platform_paths.PlatformDirs = lambda name, author, version: SimpleNamespace(
    user_data_dir=str(root / ("data" if name == "BeatNeat" else "unused")),
    user_cache_dir=str(root / "cache"), user_log_dir=str(root / "logs")
)
from beatneat.ui import startup_launch

startup_launch.configure_windows_app_identity = lambda: None
early = startup_launch.begin_desktop_start([])
assert early is not None
deadline = time.monotonic() + 10
while time.monotonic() < deadline and any(
    thread.name == "startup-preferences" for thread in threading.enumerate()
):
    early.application.processEvents()
    time.sleep(0.01)
early.application.processEvents()
view = early.presenter.view
loaded = sorted(
    name
    for name in sys.modules
    if name in {"sqlite3", "_sqlite3"}
    or name.split(".")[0] == "pysqlite3"
    or name == "beatneat.db"
    or name.startswith("beatneat.db.")
)
print(json.dumps({"loaded": loaded, "mode": None if view is None else view.mode}))
early.close()
"""


def _saved_screen(database: Path, mode: str) -> None:
    engine = create_database(database)
    try:
        with create_session_factory(engine).begin() as session:
            UserSettingsRepository(session).save(UserSettings(startup_screen=mode))  # type: ignore[arg-type]
    finally:
        engine.dispose()


def test_the_start_up_window_itself_loads_no_sqlite_and_reads_no_database(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (tmp_path / "cache").mkdir()
    _saved_screen(data_dir / "inventory.sqlite3", "never")
    # Deliberately install an out-of-date copy, as a restored database can have.
    save_screen_hint(data_dir, "always", "system", "medium", force=True)
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", _EARLY_START_CHILD, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
        # Without the coverage hooks: coverage itself loads SQLite in the child.
        env=child_environment(),
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout.strip().splitlines()[-1])
    # The hint decides; the database (saved "never") is not read before maintenance.
    assert report == {"loaded": [], "mode": "always"}


# ---- every saved setting rewrites the hint ------------------------------------------------------


def test_a_committed_settings_save_rewrites_the_hint_beside_the_database(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            UserSettingsRepository(session).save(
                UserSettings(startup_screen="always", theme="midnight", font_size="large")
            )
        assert load_screen_hint(tmp_path) == {
            "startup_screen": "always",
            "theme": "midnight",
            "font_size": "large",
        }
        # A save that is rolled back leaves the hint as the database has it.
        with factory() as session:
            UserSettingsRepository(session).save(UserSettings(startup_screen="never"))
            session.rollback()
        hint = load_screen_hint(tmp_path)
        assert hint is not None and hint["startup_screen"] == "always"
    finally:
        engine.dispose()


def test_another_database_in_the_folder_does_not_write_the_hint(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "rehearsal-copy.sqlite3")
    try:
        with create_session_factory(engine).begin() as session:
            UserSettingsRepository(session).save(UserSettings(startup_screen="never"))
    finally:
        engine.dispose()
    assert load_screen_hint(tmp_path) is None


def test_the_automation_service_and_a_settings_import_rewrite_the_hint(tmp_path: Path) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    with closing(AutomationService.open(paths)) as service:
        # The local web server and the MCP server change settings through this.
        service.update_settings({"startup_screen": "never"})
        hint = load_screen_hint(paths.data_dir)
        assert hint is not None and hint["startup_screen"] == "never"
        profile = tmp_path / "profile.json"
        SettingsProfileService().export(
            UserSettings(startup_screen="always", theme="light"), profile
        )
        preview = service.preview_settings_import(profile)
        service.apply_settings_import(profile, confirmation_id=preview["preview_id"])
    hint = load_screen_hint(paths.data_dir)
    assert hint is not None
    assert (hint["startup_screen"], hint["theme"]) == ("always", "light")


# ---- Close never waits for the installation check ---------------------------------------------


def test_close_during_the_installation_check_returns_at_once() -> None:
    checking = threading.Event()
    release = threading.Event()
    cancelled = threading.Event()

    def verify() -> bool:
        checking.set()
        release.wait(5)
        return True

    admission = StartupAdmission(lambda: False, verify)
    outcome: list[object] = []

    def wait() -> None:
        try:
            admission.wait(cancelled, lambda: None)
            outcome.append("continued")
        except StartupCancelled:
            outcome.append(time.monotonic())

    waiter = threading.Thread(target=wait, daemon=True)
    waiter.start()
    try:
        assert checking.wait(5)
        closed_at = time.monotonic()
        cancelled.set()
        waiter.join(2)
        assert outcome and outcome[0] != "continued"
        assert isinstance(outcome[0], float) and outcome[0] - closed_at < 0.3
        # The check itself runs on, on a daemon thread nothing waits for.
        checks = [thread for thread in threading.enumerate() if thread.name == _CHECK_THREAD]
        assert checks and all(thread.daemon for thread in checks)
    finally:
        release.set()


_CHECK_THREAD = "startup-installation-check"


@pytest.mark.parametrize("verdict", [True, False])
def test_the_installation_check_still_decides_when_nobody_closes(verdict: bool) -> None:
    from beatneat.application.startup_admission import StartupRestartRequired

    admission = StartupAdmission(lambda: False, lambda: verdict)
    if verdict:
        admission.wait(threading.Event(), lambda: None)
    else:
        with pytest.raises(StartupRestartRequired):
            admission.wait(threading.Event(), lambda: None)
