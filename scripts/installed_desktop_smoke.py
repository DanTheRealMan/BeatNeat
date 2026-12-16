"""Smoke-test the offline guided installer and offscreen desktop in a disposable sandbox."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.installer.environment import (
    SANDBOX_VARIABLE,
    app_environment,
    is_within,
    run_command,
    sandbox_environment,
    sandbox_locations,
)
from beatneat.installer.layout import InstallLayout
from beatneat.installer.steps import BOOTSTRAP_CODE

_SCRIPT = Path(__file__).resolve()
_SOURCE = _SCRIPT.parents[1]
_PROCESS_ENVIRONMENT = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "UV_CACHE_DIR",
    "BEATNEAT_SQLITE_LIBRARY",
)


def _install_and_launch(sandbox: Path) -> None:
    uv = shutil.which("uv")
    if uv is None or not os.environ.get("UV_CACHE_DIR"):
        raise SystemExit("This smoke check requires uv and an already populated UV_CACHE_DIR.")

    locations = sandbox_locations(sandbox)
    runtime = sandbox / "runtime"
    library = sandbox / "library"
    for directory in (locations.home, locations.temp, runtime, library):
        directory.mkdir(parents=True, mode=0o700)
    allowed = {name: os.environ[name] for name in _PROCESS_ENVIRONMENT if name in os.environ}
    environment = sandbox_environment(sandbox, locations, allowed)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["XDG_RUNTIME_DIR"] = str(runtime)

    answers = sandbox / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "tools": {"fpcalc": "skip", "ffmpeg": "skip"},
                "library_folders": [str(library)],
                "add_to_path": False,
                "start_server_at_sign_in": False,
                "online_lookups": False,
            }
        ),
        encoding="utf-8",
    )
    result = run_command(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            BOOTSTRAP_CODE,
            str(_SOURCE / "src"),
            "--sandbox",
            str(sandbox),
            "--uv",
            uv,
            "--plain",
            "--answers",
            str(answers),
            "install",
            "--source",
            str(_SOURCE),
        ],
        cwd=sandbox,
        env=environment,
        timeout=600,
    )
    if (
        not result.ok
        or "is installed and validated" not in result.stdout
        or "[FAIL]" in result.stdout
    ):
        raise SystemExit(
            f"Installer sandbox did not validate.\n{result.stdout[-4000:]}\n{result.stderr[-2000:]}"
        )
    print("Installer sandbox installed and validated the checked-out source.", flush=True)

    layout = InstallLayout(locations.default_install_root)
    pointer = layout.read_pointer()
    if pointer is None:
        raise SystemExit("The installer did not leave an active version.")
    desktop_env = app_environment(environment, layout.venv(pointer.active))
    desktop_env["QT_QPA_PLATFORM"] = "offscreen"
    result = run_command(
        [
            str(layout.venv_python(pointer.active, sys.platform)),
            "-B",
            str(_SCRIPT),
            "--installed-sandbox",
            str(sandbox),
        ],
        cwd=sandbox,
        env=desktop_env,
        timeout=120,
    )
    if not result.ok:
        raise SystemExit(
            "Installed desktop did not close cleanly.\n"
            f"{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
        )
    print(result.stdout.strip())


def _launch_installed(sandbox: Path) -> None:
    if (
        os.environ.get(SANDBOX_VARIABLE) != str(sandbox)
        or os.environ.get("PYTHON_KEYRING_BACKEND") != "sandbox_keyring.SandboxKeyring"
        or os.environ.get("QT_QPA_PLATFORM") != "offscreen"
    ):
        raise SystemExit("The desktop smoke check requires the offscreen installer sandbox.")

    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtWidgets import QApplication, QWidget

    from beatneat.config import AppPaths
    from beatneat.ui.app import launch_app
    from beatneat.ui.main_window import MainWindow

    paths = AppPaths.from_platform()
    installed_db = sandbox_locations(sandbox).database_path
    if paths.database_path != installed_db or not all(
        is_within(path, sandbox) for path in (paths.data_dir, paths.cache_dir, paths.log_dir)
    ):
        raise SystemExit("The installed app selected storage different from the installer sandbox.")
    if not paths.database_path.is_file():
        raise SystemExit("The installer did not create the database the installed app will open.")
    if UpgradeReservationStore(paths.data_dir).pending():
        raise SystemExit("The installer left a restart reservation after validation.")

    class FirstPaint(QObject):
        painted = False

        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if (
                not self.painted
                and event.type() == QEvent.Type.Paint
                and isinstance(watched, QWidget)
            ):
                window = watched.window()
                if isinstance(window, MainWindow) and window.isVisible():
                    self.painted = True
                    QTimer.singleShot(0, window.close)
            return False

    app = QApplication(["mp3-cleaner-desktop-smoke"])
    watcher = FirstPaint()
    app.installEventFilter(watcher)
    QTimer.singleShot(90_000, lambda: app.exit(1))
    exit_code = launch_app(paths=paths, safe_mode=True)
    if exit_code != 0 or not watcher.painted or app.platformName() != "offscreen":
        raise SystemExit("The installed desktop did not paint and close on the offscreen platform.")
    print("The installed desktop painted its main window and exited cleanly offscreen.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--temporary-root", type=Path)
    mode.add_argument("--installed-sandbox", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.installed_sandbox is not None:
        _launch_installed(args.installed_sandbox)
        return
    with TemporaryDirectory(prefix="desktop-smoke-", dir=args.temporary_root) as temporary:
        _install_and_launch(Path(temporary).resolve())


if __name__ == "__main__":
    main()
