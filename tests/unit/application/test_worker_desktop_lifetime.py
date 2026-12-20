"""Exercise the real spawn bootstrap and parent death with bounded subprocesses."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

_DESKTOP_SCRIPT = """\
import multiprocessing
from pathlib import Path


def check_desktop_entry_points():
    from unittest.mock import patch

    from beatneat import __main__, cli
    from beatneat.application import uat_seed
    from beatneat.ui import app

    denied = AssertionError("A multiprocessing child tried to start the desktop")
    with patch.object(app, "configure_windows_app_identity", side_effect=denied):
        assert app.launch_app() == 0
    with (patch.object(app, "launch_app", side_effect=denied),
          patch.object(uat_seed, "load_synthetic_uat", side_effect=denied)):
        assert cli.main([]) == 0
        assert cli.main(["launch-uat", "--root", "."]) == 0
        assert __main__.main(["--safe-mode"]) == 0


def check_started_worker():
    assert multiprocessing.parent_process() is not None
    check_desktop_entry_points()
    Path("started.checked").touch()


if __name__ == "__mp_main__":
    # Spawn imports the main script before multiprocessing.parent_process() is set.
    assert multiprocessing.parent_process() is None
    check_desktop_entry_points()
    Path("replay.checked").touch()
elif __name__ == "__main__":
    process = multiprocessing.get_context("spawn").Process(target=check_started_worker)
    process.start()
    process.join(120)
    if process.is_alive():
        process.kill()
        process.join(5)
        phase = "started worker" if Path("replay.checked").exists() else "spawn replay"
        raise AssertionError(f"The child did not finish the {phase} check within 120 seconds")
    assert process.exitcode == 0, process.exitcode
"""

_POOL_SCRIPT = """\
import sys
import threading
from pathlib import Path

from beatneat.application.parallel_work import READ_POOL, SHARED_POOL


def hold_worker(root):
    with (root / "worker.lock").open("r+b") as handle:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        (root / "worker.started").touch()
        threading.Event().wait(30)


if __name__ == "__main__":
    pool = READ_POOL if sys.argv[1] == "read" else SHARED_POOL
    root = Path(sys.argv[2])
    executor = pool.acquire(1)
    assert executor is not None
    executor.submit(hold_worker, root).result(timeout=40)
"""


def test_spawn_replay_and_started_worker_never_launch_the_desktop(tmp_path: Path) -> None:
    script = tmp_path / "spawn_desktop.py"
    script.write_text(_DESKTOP_SCRIPT, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script)], cwd=tmp_path, capture_output=True, timeout=150, check=False
    )
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert done.stdout == done.stderr == b""
    assert (tmp_path / "replay.checked").is_file()
    assert (tmp_path / "started.checked").is_file()


def _worker_stopped(lock: Path) -> bool:
    with lock.open("r+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
    return True


@pytest.mark.parametrize("pool", ["shared", "read"])
def test_worker_stops_after_its_parent_is_killed(tmp_path: Path, pool: str) -> None:
    script = tmp_path / "hold_pool.py"
    script.write_text(_POOL_SCRIPT, encoding="utf-8")
    lock = tmp_path / "worker.lock"
    lock.write_bytes(b"\0")
    with subprocess.Popen(
        [sys.executable, str(script), pool, str(tmp_path)], cwd=tmp_path
    ) as parent:
        try:
            until = time.monotonic() + 20
            while not (tmp_path / "worker.started").exists() and time.monotonic() < until:
                assert parent.poll() is None, "The pool parent exited before its worker started"
                time.sleep(0.05)
            assert (tmp_path / "worker.started").exists()
            assert not _worker_stopped(lock)
            parent.kill()
            parent.wait(timeout=5)
            until = time.monotonic() + 5
            while not _worker_stopped(lock) and time.monotonic() < until:
                time.sleep(0.05)
            assert _worker_stopped(lock), f"The {pool} worker outlived its parent"
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)
