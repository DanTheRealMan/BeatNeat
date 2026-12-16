"""The setup's command line, the bridge into an installed version, and the real system layer's
safe parts (no registry, no package manager, no ``claude``, no process is ever ended)."""

from __future__ import annotations

import io
import json
import os
import shlex
import socket
import sys
from collections.abc import Iterator
from http.client import BadStatusLine
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError
from platformdirs.macos import MacOS
from tests.installer_fixtures import FakeMachine, make_environment

from beatneat import platform_paths
from beatneat.application import update_bootstrap
from beatneat.application.upgrade_reservation import (
    API_SERVER_KIND,
    UpdatePendingError,
    UpgradeReservationStore,
)
from beatneat.config import AppPaths
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import WriterLease
from beatneat.installer import bridge, cli
from beatneat.installer.environment import (
    CommandResult,
    find_uv,
    posix_locations,
    real_locations,
    run_command,
    sandbox_environment,
    sandbox_locations,
    spawn_process,
)
from beatneat.installer.steps import health
from beatneat.installer.system import (
    ProcessCheckError,
    RealSystemActions,
    ShortcutSpec,
    _freedesktop_trash,
    _move_to_trash,
    list_processes,
)
from beatneat.installer.validation import Validator
from beatneat.process_alive import process_is_running

# The command line --------------------------------------------------------------------------------


def _main(sandbox: Path, *arguments: str) -> int:
    return cli.main(["--sandbox", str(sandbox), "--plain", "--no-clear", *arguments])


def test_validation_waits_for_a_valid_loopback_health_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = iter(
        (BadStatusLine("synthetic incomplete response"), io.BytesIO(b'{"status": "alive"}'))
    )

    def probe(_url: str, *, timeout: float) -> io.BytesIO:
        reply = next(replies)
        if isinstance(reply, BadStatusLine):
            raise reply
        return reply

    monkeypatch.setattr("beatneat.installer.steps.open_server", probe)
    url = "http://127.0.0.1:40000"
    assert health(url) is None
    assert health(url) == {"status": "alive"}


@pytest.mark.parametrize("command", [["doctor"], ["database-backup", "--output", "backup.sqlite3"]])
def test_installer_can_read_the_database_during_an_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    store = UpgradeReservationStore(tmp_path)
    reservation = store.publish("test server", kind=API_SERVER_KIND)
    verified: list[bool] = []
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        update_bootstrap, "check_published_installation", lambda: verified.append(True)
    )

    assert update_bootstrap.prepare_launch(command) == (True, None)
    with pytest.raises(UpdatePendingError):
        update_bootstrap.prepare_launch(["database-restore"])
    assert verified == [True]
    assert store.current() == reservation


def test_validation_reaps_its_child_while_the_drain_client_waits(tmp_path: Path) -> None:
    reaped = Event()
    reservation_id = (
        UpgradeReservationStore(tmp_path)
        .publish(f"{socket.gethostname()}:1827:validation", kind=API_SERVER_KIND)
        .identifier
    )
    cleared: list[dict[str, object]] = []

    def drain(*args: str, **kwargs: Any) -> CommandResult:
        assert reaped.wait(timeout=2), "the drain client waits on the unreaped child"
        return CommandResult(
            args, 0, json.dumps({"writer": {"restart_reservation": reservation_id}})
        )

    def wait(timeout: float) -> int:
        reaped.set()
        return 0

    def clear(command: str, payload: dict[str, object], *, timeout: float) -> None:
        assert command == "clear-validation-restart"
        cleared.append(payload)

    validator = object.__new__(Validator)
    validator.ctx = SimpleNamespace(
        env=SimpleNamespace(locations=SimpleNamespace(database_path=tmp_path / "inventory.sqlite3"))
    )
    validator.app = SimpleNamespace(cli=drain, bridge=clear)
    process = SimpleNamespace(pid=1826, poll=lambda: None, wait=wait)
    assert validator._stop_server(process, "http://127.0.0.1:40000", {"pid": 1827})
    assert cleared == [{"reservation_id": reservation_id, "process_id": 1827}]


def test_validation_can_clear_only_its_exact_reservation_with_the_writer_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    engine = create_database(paths.database_path)
    store = UpgradeReservationStore(paths.data_dir)
    monkeypatch.setattr(bridge, "_paths", lambda: paths)
    reservation = store.publish(f"{socket.gethostname()}:1827:validation", kind=API_SERVER_KIND)
    process = {"reservation_id": reservation.identifier, "process_id": 1827}
    try:
        with pytest.raises(ValueError, match="does not match"):
            bridge._clear_validation_restart({**process, "process_id": 1928})
        assert store.current() == reservation

        lease = WriterLease(engine, kind="synthetic existing writer")
        assert lease.acquire()
        try:
            with pytest.raises(ValueError, match="writer lease"):
                bridge._clear_validation_restart(process)
        finally:
            lease.release()
        assert store.current() == reservation

        assert bridge._clear_validation_restart(process) == {"cleared": True}
        assert not store.pending()
    finally:
        engine.dispose()


def test_status_and_every_command_refuse_without_an_installation(
    sandbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(sandbox, "status") == 2
    assert _main(sandbox, "status", "--json") == 2
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["installed"] is False
    for command in (
        ["--yes", "uninstall"],
        ["--yes", "repair"],
        ["--yes", "rollback"],
        ["--yes", "update"],
    ):
        assert _main(sandbox, *command) == 2
    assert "not installed" in capsys.readouterr().out


def test_a_root_outside_the_sandbox_is_refused(
    sandbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(sandbox, "--root", str(tmp_path / "elsewhere"), "status") == 2
    assert "outside the sandbox" in capsys.readouterr().out


def test_bad_answers_are_refused_before_anything_changes(
    sandbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"credentials": {"acoustid": "x"}}), encoding="utf-8")

    assert _main(sandbox, "--answers", str(answers), "install") == 2
    assert "never read from an answers file" in capsys.readouterr().out
    assert not (sandbox / "home" / "AppData" / "Local" / "Programs").exists() or not any(
        (sandbox / "home" / "AppData" / "Local" / "Programs").iterdir()
    )


def test_an_unconfirmed_install_without_a_terminal_changes_nothing(
    sandbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.installer_fixtures import make_minimal_source

    source = make_minimal_source(tmp_path / "source", "0.8.36")

    assert _main(sandbox, "install", "--source", str(source)) == 2
    output = capsys.readouterr().out
    assert "Run with --yes" in output
    root = sandbox / (
        "home/AppData/Local/Programs/beatneat-app"
        if sys.platform == "win32"
        else "home/.local/share/beatneat-app"
    )
    assert not root.exists()


def test_the_parser_knows_every_operation() -> None:
    parser = cli.build_parser()
    for command in ("install", "update", "uninstall", "repair", "rollback", "status", "start"):
        assert command in parser.format_help()
    args = parser.parse_args(["update", "--source", "git:C:/repo#v1", "--update-tools"])
    assert args.source == "git:C:/repo#v1" and args.update_tools
    assert cli._size("80x24") == (80, 24) and cli._size("x") is None


# The bridge -------------------------------------------------------------------------------------


class _MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.entries.pop((service, username), None) is None:
            raise PasswordDeleteError("missing")


@pytest.fixture
def memory_keyring() -> Iterator[_MemoryKeyring]:
    previous = keyring.get_keyring()
    backend = _MemoryKeyring()
    keyring.set_keyring(backend)
    try:
        yield backend
    finally:
        keyring.set_keyring(previous)


@pytest.fixture
def bridge_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppPaths:
    paths = AppPaths.from_base(tmp_path / "appdata")
    monkeypatch.setattr(bridge, "_paths", lambda: paths)
    monkeypatch.setattr(
        bridge, "_data_families", lambda: (tmp_path / "old" / "v0", tmp_path / "new" / "v0")
    )
    return paths


def _call(
    command: str,
    payload: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> dict[str, Any]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    code = bridge.main([command])
    line = [
        entry for entry in capsys.readouterr().out.splitlines() if entry.startswith(bridge.MARKER)
    ][-1]
    answer: dict[str, Any] = json.loads(line[len(bridge.MARKER) :])
    assert (code == 0) == answer["ok"]
    return answer


def test_the_bridge_reports_creates_and_migrates_the_database(
    bridge_paths: AppPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status = _call("status", {}, monkeypatch, capsys)
    assert status["database_exists"] is False and status["live_holder"] is None

    checked = _call("db-check", {}, monkeypatch, capsys)

    assert checked["created"] and checked["at_head"]
    assert checked["revision"] == checked["heads"][0]
    assert bridge_paths.database_path.is_file()


def test_the_bridge_saves_settings_and_folders_and_reports_what_was_there(
    bridge_paths: AppPaths,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    music = tmp_path / "music"
    music.mkdir()
    applied = _call(
        "apply-settings",
        {
            "changes": {
                "fingerprint_executable": str(tmp_path / "fpcalc.exe"),
                "online_lookup_enabled": False,
            },
            "add_roots": [str(music)],
        },
        monkeypatch,
        capsys,
    )

    assert applied["previous"]["fingerprint_executable"] == "fpcalc"
    assert applied["changed"] == ["fingerprint_executable"]
    assert applied["added_roots"] == [str(music.absolute())]
    read = _call("settings-get", {"keys": ["fingerprint_executable"]}, monkeypatch, capsys)
    assert read["values"] == {"fingerprint_executable": str(tmp_path / "fpcalc.exe")}
    assert str(music.absolute()) in read["roots"]
    undone = _call(
        "apply-settings",
        {"changes": applied["previous"], "remove_roots": applied["added_roots"]},
        monkeypatch,
        capsys,
    )
    assert undone["removed_roots"] == [str(music.absolute())]


def test_the_bridge_stores_credentials_through_the_keyring_and_never_prints_them(
    memory_keyring: _MemoryKeyring,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reference = "keyring:mp3-cleaner/acoustid"
    secret = "BRIDGE-SECRET-123456"

    stored = _call(
        "store-credential", {"reference": reference, "secret": secret}, monkeypatch, capsys
    )
    assert stored == {"ok": True, "stored": True, "existed": False, "reference": reference}
    assert memory_keyring.entries[("mp3-cleaner", "acoustid")] == secret
    assert _call("credential-exists", {"reference": reference}, monkeypatch, capsys)["exists"]
    assert _call("delete-credential", {"reference": reference}, monkeypatch, capsys)["deleted"]
    assert not _call("credential-exists", {"reference": reference}, monkeypatch, capsys)["exists"]
    refused = _call(
        "store-credential", {"reference": "not-a-reference", "secret": secret}, monkeypatch, capsys
    )
    assert not refused["ok"] and secret not in json.dumps(refused)


def test_the_bridge_refuses_unknown_commands_and_reports_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bridge.main(["teleport"]) == 2
    monkeypatch.setattr(sys, "stdin", io.StringIO("[1]"))
    assert bridge.main(["status"]) == 1
    assert "JSON object" in capsys.readouterr().out


# The real system layer's safe parts ---------------------------------------------------------------


def test_real_text_shortcuts_and_the_user_bin_launcher(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine, platform="linux")
    actions = RealSystemActions(env)
    spec = ShortcutSpec(
        str(sandbox / "home" / "apps" / "mp3-cleaner.desktop"),
        "/usr/bin/python3",
        ("launcher.py", "desktop"),
    )

    actions.create_shortcut(spec)
    assert actions.read_shortcut(Path(spec.path)) == spec
    bin_dir = sandbox / "root" / "bin"
    assert actions.add_to_path(bin_dir) and not actions.add_to_path(bin_dir)
    assert actions.path_contains(bin_dir)
    assert actions.remove_from_path(bin_dir) and not actions.remove_from_path(bin_dir)


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".cmd"), ("linux", ""), ("darwin", "")])
def test_guided_console_only_uses_the_new_command(
    sandbox: Path, machine: FakeMachine, platform: str, suffix: str
) -> None:
    from tests.installer_fixtures import make_session

    from beatneat.installer.layout import Manifest
    from beatneat.installer.steps import launcher_files
    from beatneat.installer.transaction import Context

    session = make_session(make_environment(sandbox, machine, platform=platform))
    ctx = Context(
        env=session.env,
        layout=session.layout,
        system=session.system,
        log=session.log,
        manifest=Manifest(root=str(session.layout.root), python=str(session.env.python)),
    )
    files = launcher_files(ctx, session.env.python)
    assert f"mp3-cleaner{suffix}" not in files
    assert f"beatneat{suffix}" in files


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_posix_setup_launcher_preserves_the_base_python_path(
    sandbox: Path, machine: FakeMachine, platform: str
) -> None:
    from tests.installer_fixtures import make_session

    from beatneat.installer.layout import Manifest
    from beatneat.installer.steps import launcher_files
    from beatneat.installer.transaction import Context

    session = make_session(make_environment(sandbox, machine, platform=platform))
    python = sandbox / "Python's install" / "bin" / "python3"
    ctx = Context(
        env=session.env,
        layout=session.layout,
        system=session.system,
        log=session.log,
        manifest=Manifest(root=str(session.layout.root), python=str(python)),
    )

    command = launcher_files(ctx, python)["beatneat-setup"].splitlines()[-1]
    assert shlex.split(command) == [
        "exec",
        str(python),
        "-I",
        "-B",
        "$DIR/launcher.py",
        "setup",
        "$@",
    ]


def test_reading_a_windows_shortcut_goes_through_powershell(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    link = sandbox / "MP3 Cleaner.lnk"
    link.write_bytes(b"lnk")
    answer = json.dumps(
        {
            "target": "C:\\Python\\pythonw.exe",
            "arguments": '"C:\\root dir\\launcher.py" desktop',
            "dir": "C:\\",
            "icon": "",
            "desc": "d",
        }
    )
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 0, answer, "")

    spec = RealSystemActions(env).read_shortcut(link)

    assert spec is not None and spec.arguments == ("C:\\root dir\\launcher.py", "desktop")
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 1, "", "no")
    assert RealSystemActions(env).read_shortcut(link) is None
    with pytest.raises(OSError):
        RealSystemActions(env).create_shortcut(ShortcutSpec(str(sandbox / "x.lnk"), "t"))


def test_process_lists_parse_windows_and_posix_answers(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    rows = [
        {
            "ProcessId": 7,
            "ParentProcessId": 1,
            "ExecutablePath": "C:\\root\\versions\\x\\python.exe",
            "CommandLine": "python -m beatneat",
        }
    ]
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 0, json.dumps(rows), "")

    processes = list_processes(env)
    assert processes[0].pid == 7 and processes[0].parent == 1
    assert RealSystemActions(env).processes_under([Path("C:\\root\\versions")])[0].pid == 7
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 0, "[]", "")
    assert list_processes(env) == []
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 0, "not json", "")
    with pytest.raises(ProcessCheckError, match="Sign out"):
        list_processes(env)


@pytest.mark.skipif(sys.platform != "win32", reason="Exercises Windows PowerShell")
@pytest.mark.parametrize("listing", ["empty", "missing", "self"])
def test_cim_query_must_see_its_own_process(
    sandbox: Path, machine: FakeMachine, listing: str
) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    # Run the shipped PowerShell expression against a synthetic CIM source only.
    row = "[pscustomobject]@{ProcessId=$PID; ExecutablePath='test'; CommandLine='test'}"
    answer = {"empty": "", "missing": row.replace("$PID", "0"), "self": row}[listing]

    def simulated_cim(argv, **kwargs):
        assert "Get-CimInstance Win32_Process" in argv[-1]
        script = "function Get-CimInstance { " + answer + " }; " + argv[-1]
        return run_command([*argv[:-1], script], timeout=15)

    env.runner = simulated_cim
    if listing == "self":
        assert list_processes(env)[0].pid > 0
    else:
        with pytest.raises(ProcessCheckError, match="Sign out"):
            list_processes(env)


@pytest.mark.parametrize("broken", ["exit", "empty", "incomplete", "error"])
def test_ps_failure_is_unknown_even_with_partial_output(
    sandbox: Path, machine: FakeMachine, broken: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_environment(sandbox, machine, platform="darwin")
    is_dir = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda path: path != Path("/proc") and is_dir(path))
    good = "1 0 launchd\n"

    def probe(argv, **kwargs):
        assert argv[0] == "ps"
        if broken == "error":
            raise OSError("unavailable")
        output = {"exit": good, "empty": "", "incomplete": good + "bad row"}[broken]
        return CommandResult(tuple(argv), int(broken == "exit"), output, "")

    env.runner = probe
    with pytest.raises(ProcessCheckError, match="Sign out"):
        list_processes(env)
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 0, good, "")
    assert list_processes(env)[0].pid == 1


def test_moving_to_the_trash_keeps_the_files(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "inventory.sqlite3").write_bytes(b"db")
    _move_to_trash(folder, tmp_path / ".Trash")
    assert (tmp_path / ".Trash" / "data" / "inventory.sqlite3").read_bytes() == b"db"
    second = tmp_path / "data"
    second.mkdir()
    _freedesktop_trash(second, tmp_path / "share")
    info = list((tmp_path / "share" / "Trash" / "info").glob("*.trashinfo"))
    assert len(info) == 1 and "Path=" in info[0].read_text(encoding="utf-8")


# The environment's other paths ----------------------------------------------------------------


def test_real_and_posix_locations_follow_the_platform_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    linux = posix_locations(
        platform="linux",
        home=tmp_path,
        temp=tmp_path,
        environ={"XDG_DATA_HOME": str(tmp_path / "data")},
    )
    assert linux.app_data_dir == tmp_path / "data" / "BeatNeat" / "v0"
    assert linux.default_install_root == tmp_path / "data" / "beatneat-app"
    mac = posix_locations(platform="darwin", home=tmp_path, temp=tmp_path)
    assert "Application Support" in str(mac.app_data_dir) and mac.launch_agents is not None
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("beatneat.installer.environment._windows_known_folder", lambda _name: None)
    here = real_locations(environ={"TEMP": str(tmp_path)})
    assert here.app_data_dir.name == "v0"
    assert here.default_install_root.name == "beatneat-app"


def test_the_new_program_default_keeps_an_existing_guided_install_at_its_legacy_root(
    tmp_path: Path,
) -> None:
    from beatneat.installer.layout import InstallLayout, default_guided_root

    preferred = tmp_path / "beatneat-app"
    previous = tmp_path / "mp3-cleaner"
    assert default_guided_root(preferred) == preferred
    previous.mkdir()
    InstallLayout(previous).marker.touch()
    assert default_guided_root(preferred) == previous


def test_macos_sandbox_and_the_installed_app_use_the_same_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = tmp_path / "sandbox"
    locations = sandbox_locations(sandbox, "darwin")
    outside_overrides = {
        key: str(tmp_path / "outside" / key)
        for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
    }
    environment = sandbox_environment(sandbox, locations, outside_overrides)
    monkeypatch.setattr(platform_paths, "PlatformDirs", MacOS)
    for key in (*outside_overrides, "HOME", "USERPROFILE"):
        if key in environment:
            monkeypatch.setenv(key, environment[key])
        else:
            monkeypatch.delenv(key, raising=False)

    paths = AppPaths.from_platform()
    assert paths.database_path == locations.database_path
    assert paths.data_dir.parent.parent == locations.home / "Library" / "Application Support"
    assert paths.cache_dir.parent.parent == locations.home / "Library" / "Caches"
    assert paths.log_dir.parent.parent == locations.home / "Library" / "Logs"
    assert not outside_overrides.keys() & environment.keys()


def test_programs_are_started_and_waited_for(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    process = spawn_process([sys.executable, "-c", "print('started')"], log_path=log)
    assert process.wait(timeout=60) == 0
    assert "started" in log.read_text(encoding="utf-8")
    assert run_command([sys.executable, "-c", "pass"], interactive=True).returncode == 0


def test_find_uv_prefers_the_named_copy(tmp_path: Path) -> None:
    named = tmp_path / ("uv.exe" if os.name == "nt" else "uv")
    named.write_bytes(b"")
    assert find_uv(str(named), {"PATH": ""}, tmp_path) == Path(os.path.realpath(named))


def test_a_timeout_ends_the_whole_process_tree_and_keeps_the_partial_output() -> None:
    import time

    # A parent that starts a child holding the same output pipe, like a venv's python.exe
    # launcher and the interpreter it starts.
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "print('child', child.pid, flush=True)\n"
        "time.sleep(120)\n"
    )
    started = time.monotonic()
    result = run_command([sys.executable, "-c", code], timeout=3)
    elapsed = time.monotonic() - started

    assert result.returncode == 124 and "timed out after 3 s" in result.stderr
    assert elapsed < 40
    # A container's PID 1 may leave an exited child visible as a zombie. Signal 0
    # alone cannot distinguish it from a child still executing.
    child = int(result.stdout.split()[1])
    for _ in range(50):
        if not process_is_running(child):
            break
        time.sleep(0.2)
    assert not process_is_running(child)


def test_running_bridge_can_poll_and_stop_its_worker(tmp_path: Path) -> None:
    marker = tmp_path / "running.txt"
    observed = []

    def keep_running() -> bool:
        # The child creates the file before it writes its process number: an empty read is
        # that moment (seen once on a loaded computer), so keep polling until it is there.
        text = marker.read_text(encoding="utf-8") if marker.is_file() else ""
        if text:
            observed.append(int(text))
            return False
        return True

    code = (
        "from pathlib import Path\nimport os, sys, time\n"
        "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(120)\n"
    )
    result = run_command(
        [sys.executable, "-c", code, str(marker)], timeout=20, keep_running=keep_running
    )

    assert result.returncode == 130
    assert len(observed) == 1 and not process_is_running(observed[0])


def test_the_bridge_reports_its_phases_with_timestamps(
    bridge_paths: AppPaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import time

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"sent_at": time.time()})))
    assert bridge.main(["status"]) == 0
    captured = capsys.readouterr()
    phases = [line for line in captured.err.splitlines() if line.startswith(bridge.PHASE)]
    assert phases and "status started" in phases[0] and "after it was asked" in phases[0]
    answer = json.loads(captured.out.strip().splitlines()[-1][len(bridge.MARKER) :])
    assert answer["started_after"] >= 0 and "sent_at" not in answer


def test_a_bridge_call_that_does_not_answer_names_the_last_step(
    sandbox: Path, machine: FakeMachine
) -> None:
    from beatneat.installer.app import AppVersion, BridgeError
    from beatneat.installer.layout import InstallLayout

    env = make_environment(sandbox, machine)
    stderr = (
        f"{bridge.PHASE}0.05 qt-check started\n"
        f"{bridge.PHASE}0.31 PySide6 imported; loading the platform plugin\n"
        "python.exe: timed out after 600 s"
    )
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 124, "", stderr)
    app = AppVersion(env, InstallLayout(sandbox / "root"), "0.8.36-x")

    with pytest.raises(BridgeError) as raised:
        app.bridge("qt-check")
    assert "timed out after 600 s" in str(raised.value)
    assert "last step: 0.31 PySide6 imported; loading the platform plugin" in str(raised.value)


def test_the_qt_check_waits_for_a_first_start_and_says_how_long_it_took(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.installer_fixtures import make_session

    from beatneat.installer.app import FIRST_START_SECONDS, AppVersion
    from beatneat.installer.layout import Manifest
    from beatneat.installer.transaction import Context
    from beatneat.installer.validation import ValidationPlan, Validator

    seen: dict[str, Any] = {}

    def slow_first_start(
        self: AppVersion, command: str, payload: Any = None, **kwargs: Any
    ) -> dict[str, Any]:
        seen["timeout"] = kwargs.get("timeout")
        return {"ok": True, "platform": "windows", "note": "", "elapsed": 47.3}

    monkeypatch.setattr(AppVersion, "bridge", slow_first_start)
    session = make_session(make_environment(sandbox, machine))
    ctx = Context(
        env=session.env,
        layout=session.layout,
        system=session.system,
        log=session.log,
        manifest=Manifest(root=str(session.layout.root), python=""),
    )
    result = Validator(ctx, ValidationPlan("0.8.36-x", "0.8.36")).qt()

    assert seen["timeout"] == FIRST_START_SECONDS >= 600
    assert result.status == "pass" and "first start took 47 s" in result.detail


# A cleaned environment for the installed version (Git Bash, other Qt installations) ----------

WINDOWS_SHELL_ENVIRONMENT = {
    "Path": ";".join(
        [
            r"C:\Program Files\Git\mingw64\bin",
            "/usr/bin",
            r"C:\Program Files\Git\usr\bin",
            r"C:\msys64\ucrt64\bin",
            r"C:\Qt\6.5.0\msvc2019_64\bin",
            r"C:\WINDOWS\system32",
            r"C:\Program Files\Git\cmd",
        ]
    ),
    "QT_PLUGIN_PATH": r"C:\Qt\6.5.0\msvc2019_64\plugins",
    "QT_QPA_PLATFORM": "offscreen",
    "QML2_IMPORT_PATH": r"C:\Qt\qml",
    "QT_SCALE_FACTOR": "1.5",
    "MSYSTEM": "MINGW64",
    "USERPROFILE": r"C:\Users\someone",
}


def test_an_installed_version_runs_without_foreign_qt_settings_or_mingw_folders() -> None:
    from beatneat.installer.environment import app_environment

    venv = Path(r"C:\Programs\mp3-cleaner\versions\0.8.36-x\.venv")
    env = app_environment(WINDOWS_SHELL_ENVIRONMENT, venv, platform="win32")

    assert not [key for key in env if key.upper().startswith(("QT_", "QML"))]
    entries = env["Path"].split(";")
    assert entries[:3] == [
        str(venv / "Lib" / "site-packages" / "PySide6"),
        str(venv / "Lib" / "site-packages" / "shiboken6"),
        str(venv / "Scripts"),
    ]
    assert entries[3:] == [
        r"C:\Qt\6.5.0\msvc2019_64\bin",
        r"C:\WINDOWS\system32",
        r"C:\Program Files\Git\cmd",
    ]
    assert env["MSYSTEM"] == "MINGW64" and env["USERPROFILE"] == r"C:\Users\someone"
    posix = app_environment(
        {"PATH": "/usr/bin:/bin", "QT_QPA_PLATFORM": "xcb"}, Path("/v/.venv"), platform="linux"
    )
    assert posix["PATH"].split(":")[0] == str(Path("/v/.venv") / "bin")
    assert "QT_QPA_PLATFORM" not in posix


@pytest.mark.parametrize(
    ("sandboxed", "requested_platform", "keep_offscreen"),
    (
        (True, "offscreen", True),
        (False, "offscreen", False),
        (True, "windows", False),
        (True, "Offscreen", False),
        (True, "offscreen:fontengine=freetype", False),
    ),
)
def test_every_call_into_an_installed_version_uses_the_cleaned_environment(
    sandbox: Path,
    machine: FakeMachine,
    sandboxed: bool,
    requested_platform: str,
    keep_offscreen: bool,
) -> None:
    from beatneat.installer.app import AppVersion
    from beatneat.installer.layout import InstallLayout

    env = make_environment(sandbox, machine)
    if not sandboxed:
        env.sandbox = None
    env.base_environ = {**WINDOWS_SHELL_ENVIRONMENT, "QT_QPA_PLATFORM": requested_platform}
    seen: list[dict[str, str]] = []

    def recording(argv: Any, **kwargs: Any) -> CommandResult:
        seen.append(dict(kwargs["env"]))
        return CommandResult(
            tuple(argv), 0, f'{bridge.MARKER}{{"ok": true}}\nMP3 Cleaner 0.8.36', ""
        )

    env.runner = recording
    app = AppVersion(env, InstallLayout(sandbox / "root"), "0.8.36-x")
    app.bridge("qt-check", {"debug": True})
    app.cli("--version")

    assert len(seen) == 2
    expected = {"QT_QPA_PLATFORM": "offscreen"} if keep_offscreen else {}
    for child in seen:
        qt = {key: value for key, value in child.items() if key.upper().startswith(("QT_", "QML"))}
        assert qt == expected
        path = child.get("Path") or child.get("PATH") or ""
        if env.windows:
            assert path.split(";")[0].endswith("PySide6") and "mingw64" not in path.lower()


def test_the_launcher_starts_the_app_without_another_qt_or_mingw(tmp_path: Path) -> None:
    from beatneat.installer import launcher

    python = (
        tmp_path
        / "versions"
        / "0.8.36-x"
        / ".venv"
        / ("Scripts" if os.name == "nt" else "bin")
        / "python"
    )
    env = launcher.app_environment([str(python), "-m", "beatneat"], dict(WINDOWS_SHELL_ENVIRONMENT))

    assert "QT_PLUGIN_PATH" not in env and "QML2_IMPORT_PATH" not in env
    assert env["QT_SCALE_FACTOR"] == "1.5"  # a display setting the user chose is kept
    if os.name == "nt":
        entries = env["Path"].split(";")
        assert entries[0].endswith("PySide6") and entries[2] == str(python.parent)
        assert not [e for e in entries if "mingw64" in e.lower() or e.startswith("/")]


def test_a_stuck_process_tree_is_summarised_by_where_its_dlls_came_from() -> None:
    from beatneat.installer.environment import summarize_modules

    summary = summarize_modules(
        [
            r"C:\Windows\System32\kernel32.dll",
            r"C:\v\.venv\Lib\site-packages\PySide6\Qt6Core.dll",
            r"C:\v\.venv\Lib\site-packages\PySide6\Qt6Gui.dll",
            r"C:\Program Files\Git\mingw64\bin\zlib1.dll",
            "",
        ],
        r"C:\Windows",
    )

    assert summary.startswith("DLLs loaded from: ")
    assert r"C:\v\.venv\Lib\site-packages\PySide6 (2)" in summary
    assert r"C:\Program Files\Git\mingw64\bin (1)" in summary
    assert "System32" not in summary
    assert summarize_modules([r"C:\Windows\System32\a.dll"], r"C:\Windows") == ""


def test_a_stuck_qt_check_reports_qts_last_message_and_the_dll_folders(
    sandbox: Path, machine: FakeMachine
) -> None:
    from beatneat.installer.app import AppVersion, BridgeError
    from beatneat.installer.layout import InstallLayout

    env = make_environment(sandbox, machine)
    stderr = (
        f"{bridge.PHASE}0.10 PySide6 imported; creating QGuiApplication (the platform plugin)\n"
        "qt.qpa.plugin: looking at qoffscreen.dll\n"
        "python.exe: timed out after 600 s\n"
        r"DLLs loaded from: C:\v\PySide6 (25); C:\Program Files\Git\mingw64\bin (1)"
    )
    env.runner = lambda argv, **kwargs: CommandResult(tuple(argv), 124, "", stderr)

    with pytest.raises(BridgeError) as raised:
        AppVersion(env, InstallLayout(sandbox / "root"), "0.8.36-x").bridge("qt-check")
    message = str(raised.value)
    assert "Qt's last message: qt.qpa.plugin: looking at qoffscreen.dll" in message
    assert r"C:\Program Files\Git\mingw64\bin (1)" in message
