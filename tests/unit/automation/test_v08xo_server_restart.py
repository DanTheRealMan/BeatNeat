"""0.8.20: the drained automation API server is started again on close.

``automation/server_restart.py``: the server publishes how it was started (its connection file's
``restart`` block); the desktop that drained it starts the same command, from the same folder,
with its output appended to the same log, detached, with the API token in its environment; a
failure is recorded for the next desktop start. A fake server process (a few lines of Python)
stands in for the server; nothing else is started.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XO_MACHINE_LOCAL_FIELDS,
    SettingsProfileService,
)
from beatneat.automation import server_restart
from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.server_restart import (
    RESTART_SCHEMA,
    RestartCommand,
    describe_process,
    manual_start_hint,
    record_failure,
    redacted,
    start_detached,
    take_failure,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.process_alive import process_started_at

# Each fake server reports its own id and start time first, to the file beside its marker
# (``_REPORT_SUFFIX``): the fixture ends exactly the processes reported there (0.8.65 review).
_REPORT_SUFFIX = ".who"
# A fake server or launcher the fixture never identified (it died, or never got as far as
# reporting) is not ended by the fixture: it ends by itself after this long, with this code.
_LIFE_LIMIT_SECONDS = 120.0
_LIFE_LIMIT_EXIT = 70


def _life_limited(body: str, seconds: float = _LIFE_LIMIT_SECONDS) -> str:
    """``body`` with a life limit of its own, armed before anything else runs (even before an
    import that could hang): a daemon timer ends the process with ``_LIFE_LIMIT_EXIT``."""

    return (
        "import os, threading\n"
        f"_limit = threading.Timer({seconds!r}, os._exit, ({_LIFE_LIMIT_EXIT},))\n"
        "_limit.daemon = True\n"
        "_limit.start()\n" + body
    )


_FAKE_SERVER_BODY = (
    "import os, sys, time\n"
    "from beatneat.process_alive import process_started_at\n"
    "with open(sys.argv[1] + '.who', 'a', encoding='utf-8') as who:\n"
    "    who.write(f'{os.getpid()} {process_started_at(os.getpid())}\\n')\n"
    "open(sys.argv[1], 'w', encoding='utf-8').write("
    "os.environ.get('MP3_CLEANER_API_TOKEN', '') + '|' + os.getcwd())\n"
    "print('fake server listening', flush=True)\n"
    "time.sleep(float(sys.argv[2]))\n"
    "sys.exit(int(sys.argv[3]))\n"
)
_FAKE_SERVER = _life_limited(_FAKE_SERVER_BODY)


class _Started(list[int]):
    """The processes a test started, each with when it started, and the processes that reported
    themselves: ended afterwards, and only those (0.8.65; the review's ruling).

    In a virtual environment on Windows, ``sys.executable`` is a launcher that runs the real
    interpreter as its child, so the server the test starts is a child of the id it gets back.
    Each fake server (and each launcher of this file) reports its own id and start time to the
    report file, so no process is ever chosen by its parent id. Each is ended through a handle
    opened before its start time is checked: Windows never gives an id to another process while
    a handle to the first one is open. A process that never reported itself is not ended here,
    and the process table is never read: a fake server that died or never reported ends by
    itself (``_LIFE_LIMIT_SECONDS``)."""

    def __init__(self, report: Path | None = None) -> None:
        super().__init__()
        self.created: dict[int, int] = {}
        self.report = report

    def append(self, process_id: int) -> None:
        super().append(process_id)
        created = _created(process_id)
        if created is not None:
            self.created[process_id] = created

    def reported(self) -> list[tuple[int, int]]:
        """The ids and start times the started servers reported, in the order they did."""

        if self.report is None or not self.report.is_file():
            return []
        found: list[tuple[int, int]] = []
        for line in self.report.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                found.append((int(parts[0]), int(parts[1])))
        return found

    def end(self) -> None:
        for process_id, created in reversed(self.reported()):  # the server before its launchers
            _end_identity(process_id, created)
        for process_id in self:
            _end_identity(process_id, self.created.get(process_id))


# A launcher, as a virtual environment's python.exe can be: it runs the fake server as its
# child (outside its own job on Windows, as CPython's venv launcher leaves it) and waits for it.
_LAUNCHER_BODY = (
    "import os, subprocess, sys\n"
    "from beatneat.process_alive import process_started_at\n"
    "server = [sys.executable, '-c', sys.argv[1], *sys.argv[2:]]\n"
    "if sys.platform == 'win32':\n"
    "    try:\n"
    "        child = subprocess.Popen(server, creationflags=0x01000000)\n"
    "    except OSError:\n"
    "        child = subprocess.Popen(server)\n"
    "else:\n"
    "    child = subprocess.Popen(server)\n"
    # It reports itself and the process it started (the server reports itself in turn).
    "with open(sys.argv[2] + '.who', 'a', encoding='utf-8') as who:\n"
    "    for pid in (os.getpid(), child.pid):\n"
    "        who.write(f'{pid} {process_started_at(pid)}\\n')\n"
    "sys.exit(child.wait())\n"
)
_LAUNCHER = _life_limited(_LAUNCHER_BODY)


@pytest.fixture
def started(tmp_path: Path) -> Iterator[_Started]:
    """Process ids the test started; each is ended afterwards, with the processes that reported
    themselves (the fake servers and launchers of this file report to ``marker.txt.who``)."""

    processes = _Started(tmp_path / f"marker.txt{_REPORT_SUFFIX}")
    yield processes
    processes.end()


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
    _QUERY = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    _TERMINATE = 0x0001

    _KERNEL.OpenProcess.restype = wintypes.HANDLE

    def _created(process_id: int) -> int | None:
        """When the process started (FILETIME ticks), or None when it is gone."""

        return process_started_at(process_id)

    def _end_identity(process_id: int, created: int | None) -> None:
        """End the process with this id and start time, and no other: its handle is opened
        first, so the id can't pass to another process while its start time is checked, and
        it is ended through that handle (no second OpenProcess)."""

        if created is None:
            return
        handle = _KERNEL.OpenProcess(_QUERY | _TERMINATE, False, process_id)
        if not handle:
            return
        try:
            if _created(process_id) == created:
                _KERNEL.TerminateProcess(handle, 1)
        finally:
            _KERNEL.CloseHandle(handle)

    _STILL_ACTIVE = 259

    def _running(process_id: int) -> bool:
        """Whether the process still runs (an ended one answers while a handle to it is open)."""

        handle = _KERNEL.OpenProcess(_QUERY, False, process_id)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not _KERNEL.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            _KERNEL.CloseHandle(handle)

else:

    def _stat_fields(process_id: int) -> list[str] | None:
        """The fields of /proc/<id>/stat after the command name, or None (gone, or no /proc)."""

        try:
            text = Path(f"/proc/{process_id}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return text.rsplit(")", 1)[1].split()

    def _created(process_id: int) -> int | None:
        """When the process started (``/proc/<id>/stat``'s start time), or None when it is
        gone."""

        return process_started_at(process_id)

    def _end_identity(process_id: int, created: int | None) -> None:
        """End the process with this id and start time, checked right before. Only that
        process: its group is never signalled, since the group may hold a process that never
        reported itself."""

        if created is None or _created(process_id) != created:
            return
        with contextlib.suppress(OSError):
            os.kill(process_id, signal.SIGTERM)

    def _running(process_id: int) -> bool:
        """Whether the process still runs: an ended process nobody has reaped yet (a zombie; in a
        container nothing may reap it) still answers ``kill(id, 0)`` (Linux CI 48716289962)."""

        try:
            os.kill(process_id, 0)
        except OSError:
            return False
        fields = _stat_fields(process_id)
        return fields is None or fields[0] not in {"Z", "X"}


def _command(tmp_path: Path, *, seconds: float, code: int, log: bool = True) -> RestartCommand:
    folder = tmp_path / "server"
    folder.mkdir(exist_ok=True)
    return RestartCommand(
        (sys.executable, "-c", _FAKE_SERVER, str(tmp_path / "marker.txt"), str(seconds), str(code)),
        str(folder),
        str(tmp_path / "api-server-7.log") if log else None,
        ("MP3_CLEANER_API_TOKEN",),
    )


def _wait_for(path: Path, timeout: float = 30.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file() and path.read_text(encoding="utf-8"):
            return path.read_text(encoding="utf-8")
        time.sleep(0.1)
    raise AssertionError(f"{path} was never written")


def test_the_server_describes_how_it_was_started() -> None:
    described = describe_process(
        executable=r"C:\venv\Scripts\python.exe",
        arguments=[r"C:\venv\Scripts\mp3-cleaner.exe", "automation", "api", "--port", "8765"],
        cwd=r"C:\deployed",
        log_file=r"C:\logs\api-server-7.log",
        environment={"BEATNEAT_API_TOKEN": "secret", "OTHER": "x"},
    )

    assert described == {
        "schema": RESTART_SCHEMA,
        "command": [
            r"C:\venv\Scripts\python.exe",
            r"C:\venv\Scripts\mp3-cleaner.exe",
            "automation",
            "api",
            "--port",
            "8765",
        ],
        "cwd": r"C:\deployed",
        "log_file": r"C:\logs\api-server-7.log",
        "token_environment": ["BEATNEAT_API_TOKEN"],
    }
    assert "secret" not in json.dumps(described)
    command = RestartCommand.from_connection({"restart": described})
    assert command is not None
    assert command.command[0] == r"C:\venv\Scripts\python.exe"
    assert command.log_file == r"C:\logs\api-server-7.log"


def test_this_process_describes_itself() -> None:
    described = describe_process()

    assert described["command"][0] == sys.executable
    assert described["command"][1:] == list(sys.orig_argv[1:])
    assert described["cwd"] == os.getcwd()


def test_the_connection_file_carries_the_restart_block(tmp_path: Path) -> None:
    settings = UserSettings(
        automation_token_file=str(tmp_path / "token.txt"),
        automation_playback_token_enabled=False,
    )
    restart = describe_process(executable="python", arguments=["-m", "x"], cwd=str(tmp_path))

    published = publish_api_access(
        settings,
        ApiTokens(full="full-token-0820", full_source="argument"),
        host="127.0.0.1",
        port=8765,
        restart=restart,
    )

    assert published.connection_file is not None
    document = json.loads(published.connection_file.read_text(encoding="utf-8"))
    assert document["restart"] == restart
    assert "full-token-0820" not in published.connection_file.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "block",
    [
        None,
        {"schema": "other", "command": ["x"], "cwd": "c"},
        {"schema": RESTART_SCHEMA, "command": [], "cwd": "c"},
        {"schema": RESTART_SCHEMA, "command": ["x", 1], "cwd": "c"},
        {"schema": RESTART_SCHEMA, "command": ["x"], "cwd": ""},
        {"schema": RESTART_SCHEMA, "command": ["x"], "cwd": "c", "log_file": 3},
    ],
)
def test_a_missing_or_malformed_block_is_no_command(block: object) -> None:
    assert RestartCommand.from_connection({"restart": block}) is None


def test_a_token_on_the_command_line_is_never_shown() -> None:
    command = RestartCommand(
        ("mp3-cleaner.exe", "automation", "api", "--token", "s3cret", "--token=s3cret"), "c", None
    )

    assert redacted(command.command) == [
        "mp3-cleaner.exe",
        "automation",
        "api",
        "--token",
        "<token>",
        "--token=<token>",
    ]
    assert "s3cret" not in command.display()


def test_the_hint_names_the_published_host_and_port() -> None:
    assert "--host ::1 --port 9000" in manual_start_hint({"host": "::1", "port": 9000})
    assert "--host 127.0.0.1 --port 8765" in manual_start_hint(None)


def test_a_fake_server_is_started_detached_with_its_token_folder_and_log(
    tmp_path: Path, started: list[int]
) -> None:
    command = _command(tmp_path, seconds=20, code=0)
    log = Path(str(command.log_file))
    log.write_text("earlier lines\n", encoding="utf-8")

    result = start_detached(command, token="token-0820", early_exit_seconds=0.5)
    if result.process_id is not None:
        started.append(result.process_id)

    assert result.started, result.reason
    marker = _wait_for(tmp_path / "marker.txt")
    assert marker == f"token-0820|{command.cwd}"
    deadline = time.monotonic() + 30
    while "fake server listening" not in log.read_text(encoding="utf-8"):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    text = log.read_text(encoding="utf-8")
    assert text.startswith("earlier lines\n"), "the log is appended to, never truncated"
    assert "restarted by the BeatNeat desktop at" in text


def test_the_fixture_ends_every_process_the_started_server_runs(
    tmp_path: Path, started: _Started
) -> None:
    """The fixture's own check: a launcher and the fake server it runs are both gone after
    ``end``. Before, only the launcher's id was ended and the server ran on. The processes
    checked are the started one and those that reported themselves (the process table is never
    read)."""

    served = _command(tmp_path, seconds=120, code=0, log=False)
    command = RestartCommand(
        (sys.executable, "-c", _LAUNCHER, _FAKE_SERVER, *served.command[3:]),
        served.cwd,
        None,
        served.token_environment,
    )
    result = start_detached(command, token="t", early_exit_seconds=0.5)
    assert result.started and result.process_id is not None, result.reason
    started.append(result.process_id)
    _wait_for(tmp_path / "marker.txt")
    reported = [process_id for process_id, _created_at in started.reported()]
    tree = list(dict.fromkeys([result.process_id, *reported]))
    assert len(tree) >= 2, "the launcher and the fake server it runs both reported themselves"

    started.end()

    deadline = time.monotonic() + 30
    while any(_running(pid) for pid in tree):
        assert time.monotonic() < deadline, [pid for pid in tree if _running(pid)]
        time.sleep(0.1)


def test_a_server_that_exits_at_once_is_a_failure(tmp_path: Path, started: list[int]) -> None:
    command = _command(tmp_path, seconds=0, code=3)

    result = start_detached(command, token="t", early_exit_seconds=20)
    if result.process_id is not None:
        started.append(result.process_id)

    assert not result.started
    assert "exited at once (code 3)" in result.reason
    assert str(command.log_file) in result.reason


def test_a_missing_program_or_folder_is_a_failure(tmp_path: Path) -> None:
    gone = RestartCommand((str(tmp_path / "missing.exe"),), str(tmp_path), None)
    assert "no longer exists" in start_detached(gone, token=None).reason
    no_folder = RestartCommand((sys.executable,), str(tmp_path / "gone"), None)
    assert "no longer exists" in start_detached(no_folder, token=None).reason


def test_a_start_that_raises_is_a_failure(tmp_path: Path) -> None:
    def refuse(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("access denied")

    result = start_detached(
        _command(tmp_path, seconds=0, code=0, log=False), token="t", popen=refuse
    )

    assert not result.started
    assert "could not be started (PermissionError" in result.reason


def test_a_failure_is_kept_for_the_next_start_once(tmp_path: Path) -> None:
    assert take_failure(tmp_path) is None
    record_failure(tmp_path, reason="it exited at once (code 3).", command="mp3-cleaner api")

    failure = take_failure(tmp_path)

    assert failure is not None
    assert failure["reason"] == "it exited at once (code 3)."
    assert failure["command"] == "mp3-cleaner api"
    assert failure["failed_at"]
    assert take_failure(tmp_path) is None
    assert not (tmp_path / server_restart.FAILURE_FILE_NAME).exists()


# -- the setting -------------------------------------------------------------------------------


def test_the_setting_its_default_and_its_place(tmp_path: Path) -> None:
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    assert UserSettings().restart_drained_server_on_close == "restart"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"restart_drained_server_on_close": "always"})
    assert set(V08XO_MACHINE_LOCAL_FIELDS) == {"restart_drained_server_on_close"}
    assert "restart_drained_server_on_close" in settings_profile._MACHINE_LOCAL_FIELDS
    details = SETTING_DETAILS["restart_drained_server_on_close"]
    assert [option.value for option in details.options] == ["restart", "leave"]
    assert any(row.field == "restart_drained_server_on_close" for row in SETTINGS_REFERENCE)
    assert (
        placement("restart_drained_server_on_close").group
        == placement("desktop_takeover_wait_minutes").group
    )
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        updated = service.update_settings({"restart_drained_server_on_close": "leave"})
        read = service.invoke("settings.get")
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    assert updated["restart_drained_server_on_close"] == "leave"
    assert "restart_drained_server_on_close" in json.dumps(read)
    assert "`restart_drained_server_on_close`" in catalog["settings.get"]["summary"]


def test_profiles_never_carry_it(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(restart_drained_server_on_close="leave"), target)
    document = json.loads(target.read_text(encoding="utf-8"))

    assert document["schema"] == PROFILE_SCHEMA
    assert "restart_drained_server_on_close" not in document["settings"]
    assert "restart_drained_server_on_close" in document["preserved_on_import"]
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.restart_drained_server_on_close == "restart"
    # A profile of 0.8.17 to 0.8.19 recorded the machine-local list without it.
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - {"restart_drained_server_on_close", "genre_restore_mirror_roots"}
        - settings_profile.V0833B_MACHINE_LOCAL_FIELDS
        - settings_profile.V0835D_MACHINE_LOCAL_FIELDS
        - settings_profile.V0837_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
        - settings_profile.V0839_MACHINE_LOCAL_FIELDS
        - settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        - settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        - settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(restart_drained_server_on_close="leave")
    )
    assert kept.settings.restart_drained_server_on_close == "leave"


# -- 0.8.65 review: the fixture ends only the processes it identified --------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="the fixture's Windows handles")
def test_the_fixture_ends_reported_processes_without_walking_parent_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fakes only, with ids no process can have: the reported server and the started launcher
    are each ended through the handle their start time was checked under, and a reported id now
    held by another process (another start time) is left."""

    import tests.unit.automation.test_v08xo_server_restart as restart_tests

    launcher, server, reused = 4_000_000_000, 4_000_000_004, 4_000_000_008
    started_at = {launcher: 1_000, server: 1_100, reused: 9_999}
    report = tmp_path / "marker.txt.who"
    report.write_text(f"{server} 1100\n{reused} 1200\n", encoding="utf-8")
    opened: list[int] = []
    held: set[int] = set()
    ended: list[int] = []
    identity_reads: list[tuple[int, bool]] = []

    def open_process(_access: int, _inherit: bool, pid: int) -> int:
        opened.append(pid)
        held.add(pid)
        return pid

    def created(pid: int) -> int | None:
        identity_reads.append((pid, pid in held))
        return started_at.get(pid)

    monkeypatch.setattr(restart_tests, "_created", created)
    monkeypatch.setattr(restart_tests, "_running", lambda _pid: True)
    kernel = restart_tests._KERNEL
    monkeypatch.setattr(kernel, "OpenProcess", open_process)
    monkeypatch.setattr(kernel, "TerminateProcess", lambda handle, _code: ended.append(handle) or 1)
    monkeypatch.setattr(kernel, "CloseHandle", held.remove)
    processes = restart_tests._Started(report)
    processes.append(launcher)
    identity_reads.clear()  # exclude the initial identity capture for the launcher

    processes.end()

    assert sorted(ended) == sorted([server, launcher])
    assert reused not in ended  # its start time is not the reported one
    assert opened.count(server) == 1 and opened.count(launcher) == 1
    assert sorted(identity_reads) == sorted([(launcher, True), (server, True), (reused, True)])
    assert not held


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("report_lines", ["", "4000004 1100\n4000008 1200\n"])
def test_the_fixture_signals_only_the_processes_it_identified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report_lines: str
) -> None:
    """Fakes only, with ids no process can have: the started process and the reported server
    get a signal each, a reported id now held by another process (another start time) gets
    none, and no process group is ever signalled, with a report or without one (before, a
    started process that reported nothing had its whole group ended)."""

    import tests.unit.automation.test_v08xo_server_restart as restart_tests

    launcher, server, reused = 4_000_000, 4_000_004, 4_000_008
    started_at = {launcher: 1_000, server: 1_100, reused: 9_999}
    report = tmp_path / "marker.txt.who"
    report.write_text(report_lines, encoding="utf-8")
    killed: list[int] = []
    groups: list[int] = []
    monkeypatch.setattr(os, "kill", lambda pid, _signal: killed.append(pid))
    monkeypatch.setattr(os, "killpg", lambda group, _signal: groups.append(group))
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(restart_tests, "_created", lambda pid: started_at.get(pid))
    monkeypatch.setattr(restart_tests, "_running", lambda _pid: True)
    processes = restart_tests._Started(report)
    processes.append(launcher)

    processes.end()

    assert groups == []
    assert sorted(killed) == sorted([launcher, server] if report_lines else [launcher])


@pytest.mark.parametrize("launcher", [False, True], ids=["server", "launcher"])
def test_a_fake_server_left_behind_ends_by_itself(tmp_path: Path, launcher: bool) -> None:
    """A fake server, or a launcher, that nobody ends (it never reported, so the fixture leaves
    it): it ends by itself at its life limit, here a short one, with the limit's own exit code
    rather than the server's (0, after its sleep). The launcher's server here has no limit and
    sleeps 5 s, so only the launcher's own limit gives that code."""

    import subprocess

    marker = tmp_path / "marker.txt"
    if launcher:
        arguments = [_life_limited(_LAUNCHER_BODY, 1.0), _FAKE_SERVER_BODY, str(marker), "5", "0"]
    else:
        arguments = [_life_limited(_FAKE_SERVER_BODY, 1.0), str(marker), "60", "0"]

    completed = subprocess.run(
        [sys.executable, "-c", *arguments], capture_output=True, timeout=120, check=False
    )

    assert completed.returncode == _LIFE_LIMIT_EXIT, completed.stderr
    # What reported itself has ended too (the launcher's server after its 5 s sleep).
    reported = _Started(tmp_path / f"marker.txt{_REPORT_SUFFIX}").reported()
    deadline = time.monotonic() + 30
    while any(_created(pid) == created and _running(pid) for pid, created in reported):
        assert time.monotonic() < deadline, reported
        time.sleep(0.1)
