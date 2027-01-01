"""Manual offscreen shutdown probe. Run this file with pytest -s on each revision.

Select test_exit[0] through test_exit[3] separately for shorter runs. Each RESULT gives
the trial number, process exit code and wall time in seconds. CLOSE gives the requested
delay in ms, click requested, worker at click, workshop opened, worker before and after
close, close accepted, actual delay in ms and synchronous close time in ms. The final
list records errors on stderr even if the interpreter exits with code zero.

Each case uses a fresh interpreter, the real main window, and an empty synthetic database.
The same seed pairs the requested close times between versions. The click series starts
load-ahead immediately, so even the shortest delay includes the click. On versions with a
worker, it waits at import entry only until the real Sound workshop button is pressed.
"""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _window(folder: Path, delay: int, click: bool) -> None:
    import socket
    import threading

    def offline(*args, **kwargs):
        raise RuntimeError("This probe is offline")

    socket.socket.connect = offline
    socket.socket.connect_ex = offline
    socket.getaddrinfo = offline
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from beatneat.config import AppPaths, UserSettings
    from beatneat.db.engine import create_database, create_session_factory

    AppPaths.from_platform = classmethod(lambda cls: cls.from_base(folder))
    from beatneat.ui import lazy_pages
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    app = QApplication([])
    engine = create_database(folder / "inventory.sqlite3")
    window = MainWindow(
        create_session_factory(engine), user_settings=UserSettings(), defer_startup_work=True
    )
    window.resize(1280, 860)
    clicked = False
    overlap = False
    worker = getattr(lazy_pages, "_load_tool_modules", None)
    entered, pressed = threading.Event(), threading.Event()

    def on_worker():
        entered.set()
        if not pressed.wait(5):
            raise RuntimeError("Missed the button press")
        worker()

    def active():
        thread = getattr(window.lazy_pages, "_tool_imports", None)
        return bool(thread and thread.is_alive())

    def close():
        at = time.monotonic()
        running = active()
        accepted = window.close()
        print(
            "CLOSE",
            delay,
            int(click),
            int(overlap),
            int(clicked),
            int(running),
            int(active()),
            int(accepted),
            round(1000 * (at - shown)),
            round(1000 * (time.monotonic() - at)),
            flush=True,
        )
        app.quit()

    def start():
        nonlocal clicked, overlap
        if click:
            window.navigation.setCurrentRow(Workspace.TOOLS)
            tools = window.tools_workspace
            button = tools.rows["sound_workshop"].open_button
            if worker:
                lazy_pages._load_tool_modules = on_worker
                button.pressed.connect(pressed.set)
            window.lazy_pages.load_ahead()
            window.lazy_pages._load_next()
            overlap = bool(worker and entered.wait(3) and active())
            button.click()
            pressed.set()
            clicked = tools._sound_workshop is not None
        elapsed = round(1000 * (time.monotonic() - shown))
        QTimer.singleShot(max(0, delay - elapsed), close)

    window.show()
    shown = time.monotonic()
    QTimer.singleShot(0, start)
    app.exec()
    window.deleteLater()
    engine.dispose()


if __name__ == "__main__":
    _window(Path(sys.argv[1]), int(sys.argv[2]), bool(int(sys.argv[3])))
else:
    import pytest

    _random = random.Random(198)
    _delays = [_random.randrange(3001) for _ in range(40)]

    @pytest.mark.parametrize("block", range(4))
    def test_exit(current_schema_template: Path, tmp_path: Path, block: int):
        from beatneat.ui import lazy_pages

        # Each process has its own Qt event loop, database and data directory.
        # Collect every exit, including failures that follow the close event.
        work = [
            (number, click)
            for number in range(10 * block, 10 * block + 10)
            for click in (False, True)
        ]
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(
                pool.map(lambda pair: _trial(current_schema_template, tmp_path, *pair), work)
            )
        for code, lines, errors in results:
            assert code == 0 and len(lines) == 1 and not errors
            fields = lines[0].split()
            assert fields[2] == fields[4] and fields[7] == "1"
            assert fields[6] == "0", "The import worker outlived the window"
            if fields[2] == "1" and hasattr(lazy_pages, "_load_tool_modules"):
                assert fields[3] == "1"

    def _trial(current_schema_template: Path, root: Path, number: int, click: bool):
        tmp_path = root / f"window-{number}-{int(click)}"
        tmp_path.mkdir()
        shutil.copyfile(current_schema_template, tmp_path / "inventory.sqlite3")
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            LOCALAPPDATA=str(tmp_path),
            APPDATA=str(tmp_path),
            XDG_CONFIG_HOME=str(tmp_path),
            XDG_CACHE_HOME=str(tmp_path),
        )
        began = time.monotonic()
        run = subprocess.run(
            [sys.executable, __file__, str(tmp_path), str(_delays[number]), str(int(click))],
            capture_output=True,
            env=env,
            timeout=50,
            check=False,
        )
        lines = [
            line
            for line in run.stdout.decode(errors="replace").splitlines()
            if line.startswith("CLOSE ")
        ]
        errors = [
            line.split(":")[0]
            for line in run.stderr.decode(errors="replace").splitlines()
            if "Error:" in line or "Exception:" in line or "QThread: Destroyed" in line
        ]
        print(
            "RESULT",
            number,
            run.returncode,
            round(time.monotonic() - began, 2),
            *lines,
            errors,
            flush=True,
        )
        return run.returncode, lines, errors
