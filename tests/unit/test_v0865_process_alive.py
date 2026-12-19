"""The process-alive check never signals a process on Windows (0.8.65).

On Windows ``os.kill(pid, 0)`` sends Ctrl+C (signal 0 is ``CTRL_C_EVENT``) to every process on
the console, or fails outright, so crash reporting used to interrupt other programs or count a
live session's marker as abandoned.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat import process_alive
from beatneat.application import local_peer
from beatneat.application.crash_reporting import CrashReportStore
from beatneat.db import writer_lease

# Well above any id Windows or Linux hands out, and a multiple of four (Windows ignores the
# low two bits of a process id).
NO_SUCH_PID = 2_000_000_000


def _forbid_os_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object) -> None:
        raise AssertionError("os.kill must not be called on Windows")

    monkeypatch.setattr(os, "kill", refuse)


@pytest.fixture
def finished_child() -> Iterator[int]:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=60)
    yield child.pid


class FakeWindowsProcesses:
    """kernel32 as the check sees it: live, finished and unknown process ids."""

    def __init__(self, *, live: set[int], finished: set[int], denied: set[int] | None = None):
        self.live = live
        self.finished = finished
        self.denied = denied or set()
        self.unreadable: set[int] = set()
        self.started: dict[int, int] = {}
        self.unopened: dict[int, int] = {}
        self.opened: list[int] = []
        self.closed: list[int] = []
        self._error = 0

    def open(self, pid: int) -> int | None:
        if pid in self.live or pid in self.finished or pid in self.unreadable:
            self.opened.append(pid)
            return pid + 1  # any non-zero handle
        self._error = 5 if pid in self.denied else 87  # access denied / no such process
        return None

    def last_error(self) -> int:
        return self._error

    def exit_code(self, handle: int) -> int | None:
        pid = handle - 1
        if pid in self.unreadable:
            return None
        return 259 if pid in self.live else 0

    def created(self, handle: int) -> int | None:
        return self.started.get(handle - 1)

    def created_unopened(self, pid: int) -> int | None:
        return self.unopened.get(pid)

    def close(self, handle: int) -> None:
        self.closed.append(handle - 1)


def _as_windows(monkeypatch: pytest.MonkeyPatch, fake: Any) -> None:
    _forbid_os_kill(monkeypatch)
    monkeypatch.setattr(process_alive, "_windows_processes", lambda: fake)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "name", "nt")


def test_windows_check_never_calls_os_kill(
    monkeypatch: pytest.MonkeyPatch, finished_child: int
) -> None:
    live_other = NO_SUCH_PID + 4
    denied = NO_SUCH_PID + 8
    unreadable = NO_SUCH_PID + 12
    fake = FakeWindowsProcesses(live={live_other}, finished={finished_child}, denied={denied})
    fake.unreadable.add(unreadable)

    with monkeypatch.context() as patch:
        _as_windows(patch, fake)
        results = {
            "self": process_alive.process_is_running(os.getpid()),
            "finished": process_alive.process_is_running(finished_child),
            "missing": process_alive.process_is_running(NO_SUCH_PID),
            "live": process_alive.process_is_running(live_other),
            "denied": process_alive.process_is_running(denied),
            "unreadable": process_alive.process_is_running(unreadable),
            "zero": process_alive.process_is_running(0),
            "negative": process_alive.process_is_running(-1),
            "too_large": process_alive.process_is_running(2**32 + finished_child),
            "lease": writer_lease._process_exists(NO_SUCH_PID),
        }

    assert results == {
        "self": True,
        "finished": False,
        "missing": False,
        "live": True,
        "denied": True,  # access refused: a process exists
        "unreadable": True,  # cannot tell: assume it runs
        "zero": False,
        "negative": False,
        "too_large": False,
        "lease": False,
    }
    assert sorted(fake.closed) == sorted(fake.opened)  # every handle closed
    assert os.getpid() not in fake.opened  # the current process needs no query


def test_windows_check_assumes_running_when_kernel32_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable() -> None:
        raise OSError("kernel32 could not be loaded")

    with monkeypatch.context() as patch:
        _forbid_os_kill(patch)
        patch.setattr(process_alive, "_windows_processes", unavailable)
        patch.setattr(sys, "platform", "win32")
        patch.setattr(os, "name", "nt")
        running = process_alive.process_is_running(NO_SUCH_PID)

    assert running is True


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (None, True),
        (ProcessLookupError(), False),
        (PermissionError(), True),  # it exists, under another user
        (OSError(), True),  # cannot tell: assume it runs
        (OverflowError(), False),  # wider than pid_t: no process has it
    ],
)
def test_posix_check_uses_signal_zero(
    monkeypatch: pytest.MonkeyPatch, raised: BaseException | None, expected: bool
) -> None:
    calls: list[tuple[int, int]] = []

    def fake_kill(pid: int, signal: int) -> None:
        calls.append((pid, signal))
        if raised is not None:
            raise raised

    with monkeypatch.context() as patch:
        patch.setattr(os, "kill", fake_kill)
        patch.setattr(os, "name", "posix")
        result = process_alive.process_is_running(NO_SUCH_PID)
        own = process_alive.process_is_running(os.getpid())

    assert result is expected
    assert own is True
    assert calls == [(NO_SUCH_PID, 0)]  # never for the current process


def test_crash_markers_keep_live_sessions_without_os_kill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, finished_child: int
) -> None:
    live_other = NO_SUCH_PID + 4
    (tmp_path / "session-live.json").write_text(json.dumps({"pid": live_other}), "utf-8")
    (tmp_path / "session-ended.json").write_text(json.dumps({"pid": finished_child}), "utf-8")
    (tmp_path / "session-missing.json").write_text(json.dumps({"pid": NO_SUCH_PID}), "utf-8")
    store = CrashReportStore(tmp_path)
    fake = FakeWindowsProcesses(live={live_other}, finished={finished_child})

    with monkeypatch.context() as patch:
        _as_windows(patch, fake)
        notice = store.begin_session(safe_mode=False)

    assert notice.abandoned_sessions == 2
    assert (tmp_path / "session-live.json").exists()
    assert not (tmp_path / "session-ended.json").exists()
    assert not (tmp_path / "session-missing.json").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows kernel")
def test_real_processes_on_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _forbid_os_kill(monkeypatch)
    process_alive._windows_processes.cache_clear()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert process_alive.process_is_running(os.getpid()) is True
        assert process_alive.process_is_running(sleeper.pid) is True
        assert writer_lease._process_exists(sleeper.pid) is True

        # A crash marker of the other, live session is kept.
        marker = tmp_path / "session-other.json"
        marker.write_text(json.dumps({"pid": sleeper.pid}), "utf-8")
        assert CrashReportStore(tmp_path).begin_session(safe_mode=False).abandoned_sessions == 0
        assert marker.exists()
    finally:
        sleeper.kill()
        sleeper.wait(timeout=60)

    # Ended, while this process still holds a handle to it: its exit code says so.
    assert process_alive.process_is_running(sleeper.pid) is False
    assert writer_lease._process_exists(sleeper.pid) is False
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait(timeout=60)
    assert process_alive.process_is_running(finished.pid) is False
    assert process_alive.process_is_running(NO_SUCH_PID) is False
    assert writer_lease._process_exists(NO_SUCH_PID) is False


# -- 0.8.65 review: zombies, start times and reused ids in crash markers ------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [("Z", False), ("X", False), ("S", True), ("R", True), (None, True)],
)
def test_posix_check_treats_an_ended_uncollected_process_as_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: str | None, expected: bool
) -> None:
    """A zombie (ended, not yet collected) still answers signal 0. Before, it counted as running;
    a /proc that can't be read leaves the answer as signal 0 gave it."""

    stat = tmp_path / "stat"
    if state is not None:
        # The command name may hold spaces and parentheses.
        stat.write_text(f"{NO_SUCH_PID} (fake (server) x) {state} 1 2 3", encoding="utf-8")

    with monkeypatch.context() as patch:
        patch.setattr(os, "kill", lambda _pid, _signal: None)
        patch.setattr(os, "name", "posix")
        patch.setattr(process_alive, "Path", lambda _text: stat)
        result = process_alive.process_is_running(NO_SUCH_PID)

    assert result is expected


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="a real Linux zombie")
def test_a_real_zombie_is_not_running_on_linux() -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        deadline = time.monotonic() + 30
        while process_alive._proc_state(child.pid) != "Z":  # ended, not collected
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert process_alive.process_is_running(child.pid) is False
    finally:
        child.wait(timeout=60)


def test_this_process_has_a_start_time_that_stays_the_same() -> None:
    first = process_alive.process_started_at(os.getpid())

    assert isinstance(first, int) and first > 0
    assert process_alive.process_started_at(os.getpid()) == first
    assert process_alive.process_started_at(NO_SUCH_PID) is None
    assert process_alive.process_started_at(0) is None


def test_a_crash_marker_whose_process_id_was_reused_counts_as_abandoned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reused, same, older = NO_SUCH_PID + 8, NO_SUCH_PID + 12, NO_SUCH_PID + 16
    markers = {
        "reused": {"pid": reused, "process_started": 1_000},
        "same": {"pid": same, "process_started": 2_000},
        "older": {"pid": older},  # a marker from before start times: kept while the id runs
    }
    for name, document in markers.items():
        (tmp_path / f"session-{name}.json").write_text(json.dumps(document), "utf-8")
    store = CrashReportStore(tmp_path)
    fake = FakeWindowsProcesses(live={reused, same, older}, finished=set())
    fake.started = {reused: 1_500, same: 2_000, older: 3_000}

    with monkeypatch.context() as patch:
        _as_windows(patch, fake)
        notice = store.begin_session(safe_mode=False)

    # Before, the reused id held the crash notice back for as long as the other process ran.
    assert notice.abandoned_sessions == 1
    assert not (tmp_path / "session-reused.json").exists()
    assert (tmp_path / "session-same.json").exists()
    assert (tmp_path / "session-older.json").exists()


def test_the_session_marker_records_when_this_process_started(tmp_path: Path) -> None:
    store = CrashReportStore(tmp_path)

    store.begin_session(safe_mode=False)

    (marker,) = tmp_path.glob(f"session-{os.getpid()}-*.json")
    document = json.loads(marker.read_text(encoding="utf-8"))
    assert document["process_started"] == process_alive.process_started_at(os.getpid())


@pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows kernel")
def test_windows_tells_the_start_of_programs_this_one_may_not_open() -> None:
    """0.9.1: of 438 running programs 131 hid their start, most of them Windows services."""

    process_alive._windows_processes.cache_clear()
    processes = process_alive._windows_processes()
    own = os.getpid()
    assert processes.created_unopened(own) == process_alive.process_started_at(own)
    assert processes.created_unopened(NO_SUCH_PID) is None
    closed = [pid for pid in range(8, 4_000, 4) if _is_closed_to_us(processes, pid)]
    unknown = [pid for pid in closed if not _start_known_or_ended(pid)]
    if unknown:
        # A program that ends while the test looks keeps its number a moment after it has left
        # the system's list (0.9.1: one in 438 on the laptop). Look again, then allow one in 50.
        time.sleep(1)
        unknown = [pid for pid in unknown if not _start_known_or_ended(pid)]
    assert len(unknown) <= max(1, len(closed) // 50), (unknown, len(closed))


def _start_known_or_ended(pid: int) -> bool:
    return bool(process_alive.process_started_at(pid)) or not process_alive.process_is_running(pid)


def _is_closed_to_us(processes: process_alive._WindowsProcesses, pid: int) -> bool:
    if handle := processes.open(pid):
        processes.close(handle)
        return False
    return processes.last_error() != process_alive._ERROR_INVALID_PARAMETER


@pytest.mark.skipif(sys.platform != "darwin", reason="asks the real macOS kernel")
def test_macos_tells_the_start_of_programs_of_other_accounts() -> None:
    own = os.getpid()
    assert process_alive.process_started_at(own) == local_peer.birth_of(own)
    assert process_alive.process_started_at(1)  # launchd runs as root
    assert local_peer.birth_of(1) is None


def test_an_old_id_that_a_system_program_has_now_frees_writing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a power cut the old writer's id can belong to a Windows service. BeatNeat would have
    stayed read-only, asking for a program to be closed that nobody can close."""

    service = NO_SUCH_PID + 8
    fake = FakeWindowsProcesses(live=set(), finished=set(), denied={service})
    fake.unopened = {service: 900}
    host = socket.gethostname()
    with monkeypatch.context() as patch:
        _as_windows(patch, fake)
        reused = writer_lease._local_owner(f"{host}:{service}:1234abcd.p500", service)
        same = writer_lease._local_owner(f"{host}:{service}:1234abcd.p900", service)
        fake.unopened = {}
        unreadable = writer_lease._local_owner(f"{host}:{service}:1234abcd.p500", service)
    assert (reused, same, unreadable) == (False, True, True)
