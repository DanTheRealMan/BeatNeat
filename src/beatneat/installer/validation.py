"""The validation checklist after an install, an update or a repair.

Checks, each pass, fail, warn or skip, with a fix hint when it fails:

=============  ===========================================================================
version        ``beatneat --version`` of the active version is the expected one
launchers      ``current.txt`` names it, and ``bin/launcher.py cli --version`` answers
doctor         ``beatneat doctor`` (read-only database health)
database       the database opens (or is created) and is at the newest schema
settings       the app's settings hold the recorded tool paths and the recovery folder
qt             the Qt platform plugin loads (the desktop was chosen)
tool:fpcalc    ``fpcalc -version`` from the recorded real path
tool:ffmpeg    ``ffmpeg -version`` (and ffprobe beside it) from the recorded real path
speech         the speech add-on imports, and its model is cached when it was fetched
server         an automation server starts on a free port, answers ``/health``, and stops
shortcuts      each shortcut and the sign-in entry start the launcher, which exists
path           ``beatneat`` is on the user's PATH
command        the installed Windows command starts in a fresh command prompt
=============  ===========================================================================

The independent checks run in parallel (a thread pool: each is a separate program's wait);
the database checks run in order beside them (doctor, then the migration check, then the
settings, then the server, which needs the migrated database).
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from subprocess import TimeoutExpired  # nosec B404 - exception class only
from typing import Any, Final

from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.data_folders import ensure_folder_location, verify_file_location
from beatneat.installer.app import (
    FIRST_START_NOTE,
    FIRST_START_SECONDS,
    AppVersion,
    BridgeError,
    version_of,
)
from beatneat.installer.data_safety import prepare_database_folder
from beatneat.installer.environment import InjectedFault, ProcessHandle
from beatneat.installer.logs import utc_stamp
from beatneat.installer.steps import (
    SERVER_CONNECTION_FILE,
    DatabaseMigrate,
    health,
    launcher_files,
    read_connection,
)
from beatneat.installer.system import ShortcutSpec
from beatneat.installer.terminal import Status
from beatneat.installer.tools import TOOLS_BY_NAME, is_winget_link, probe_version
from beatneat.installer.transaction import Context

RESERVED_PORT: Final = 8765
_PUBLISHED_FILES: Final = (
    SERVER_CONNECTION_FILE,
    "automation-api-token.txt",
    "automation-api-playback-token.txt",
)


@dataclass(frozen=True, slots=True)
class CheckResult:
    id: str
    title: str
    status: Status
    detail: str = ""
    hint: str = ""

    def to_json(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


@dataclass(slots=True)
class ValidationPlan:
    version_id: str
    version: str
    desktop: bool = True
    speech: bool = False
    speech_model: str = "large-v3"
    speech_model_expected: bool = False
    tools: dict[str, str] = field(default_factory=dict)
    shortcuts: list[dict[str, Any]] = field(default_factory=list)
    path_entry: str | None = None
    recovery_folder: str | None = None
    server: bool = True

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ValidationPlan:
        known = set(cls.__dataclass_fields__)
        return cls(**{key: value for key, value in data.items() if key in known})


def failed(results: Sequence[CheckResult]) -> list[CheckResult]:
    return [result for result in results if result.status == "fail"]


def _windows_cmd() -> Path:
    """The system command prompt. Neither PATH nor the calling folder can supply it."""
    if os.name != "nt":  # A simulated Windows installation on another platform.
        return Path("C:/Windows/System32/cmd.exe")
    import ctypes

    folder = ctypes.create_unicode_buffer(32768)
    length = ctypes.WinDLL("kernel32").GetSystemDirectoryW(folder, len(folder))
    if not 0 < length < len(folder):
        raise OSError("Windows could not locate the system command prompt.")
    return Path(folder.value) / "cmd.exe"


def free_port() -> int:
    """A free loopback port, never the production server's 8765."""

    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        if port != RESERVED_PORT:
            return port
    raise RuntimeError("no free loopback port")


class Validator:
    def __init__(self, ctx: Context, plan: ValidationPlan) -> None:
        self.ctx = ctx
        self.plan = plan
        self.app = AppVersion(ctx.env, ctx.layout, plan.version_id, ctx.log)

    # Independent checks ------------------------------------------------------------------------

    def version(self) -> CheckResult:
        found = version_of(self.app.cli("--version", timeout=FIRST_START_SECONDS))
        if found == self.plan.version:
            return CheckResult("version", "Version", "pass", f"BeatNeat {found}")
        return CheckResult(
            "version",
            "Version",
            "fail",
            f"found {found or 'nothing'}, expected {self.plan.version}",
            "Run 'beatneat-setup repair'.",
        )

    def launchers(self) -> CheckResult:
        layout = self.ctx.layout
        pointer = layout.read_pointer()
        if pointer is None or pointer.active != self.plan.version_id:
            return CheckResult(
                "launchers",
                "Launchers",
                "fail",
                "current.txt does not name the installed version",
                "Run 'beatneat-setup repair'.",
            )
        launcher = layout.bin / "launcher.py"
        result = self.ctx.env.run(
            [self.ctx.env.python, launcher, "cli", "--version"], timeout=FIRST_START_SECONDS
        )
        found = version_of(result)
        if found != self.plan.version:
            return CheckResult(
                "launchers",
                "Launchers",
                "fail",
                f"the launcher answered {found or result.summary()}",
                "Run 'beatneat-setup repair'.",
            )
        files = launcher_files(self.ctx, self.ctx.env.python)
        missing: list[str] = []
        for name in files:
            if name == "launcher.py":
                continue
            path = layout.bin / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != files[name].encode():
                missing.append(name)
        if missing:
            return CheckResult(
                "launchers",
                "Launchers",
                "fail",
                "missing or changed: " + ", ".join(missing),
                "Run 'beatneat-setup repair'.",
            )
        return CheckResult("launchers", "Launchers", "pass", f"current.txt: {pointer.active}")

    def qt(self) -> CheckResult:
        if not self.plan.desktop:
            return CheckResult(
                "qt", "Desktop (Qt platform plugin)", "skip", "the desktop was not chosen"
            )
        try:
            self.ctx.report("Validation", f"Desktop (Qt platform plugin): {FIRST_START_NOTE}", 0.0)
            result = self.app.bridge("qt-check", {"debug": True}, timeout=FIRST_START_SECONDS)
        except BridgeError as exc:
            return CheckResult(
                "qt",
                "Desktop (Qt platform plugin)",
                "fail",
                str(exc),
                "Run 'beatneat-setup repair'; on Linux install your desktop's Qt/xcb "
                "libraries (for example libxcb-cursor0).",
            )
        detail = f"platform plugin '{result.get('platform')}' loads"
        elapsed = float(result.get("elapsed") or 0)
        if elapsed >= 5:
            detail += f" (its first start took {elapsed:.0f} s)"
        if result.get("note"):
            detail += f" ({result['note']})"
        return CheckResult("qt", "Desktop (Qt platform plugin)", "pass", detail)

    def tool(self, name: str) -> CheckResult:
        spec = TOOLS_BY_NAME[name]
        title = spec.title
        path = self.plan.tools.get(name)
        if not path:
            return CheckResult(
                f"tool:{name}",
                title,
                "skip",
                "not chosen: the features it enables stay off until it is set in Settings",
            )
        env = self.ctx.env
        if env.windows and (
            os.path.normcase(os.path.realpath(path)) != os.path.normcase(path)
            or is_winget_link(path, env)
        ):
            return CheckResult(
                f"tool:{name}",
                title,
                "fail",
                f"{path} is a link, not the program itself",
                "Run 'beatneat-setup repair' to record its real path.",
            )
        version, problem = probe_version(path, spec, env)
        if problem:
            return CheckResult(
                f"tool:{name}", title, "fail", problem, "Run 'beatneat-setup repair'."
            )
        for companion in spec.companions:
            exe = f"{companion}.exe" if env.windows else companion
            if not Path(path).with_name(exe).is_file():
                return CheckResult(
                    f"tool:{name}",
                    title,
                    "fail",
                    f"{exe} is not beside {Path(path).name}",
                    "Install a complete ffmpeg build (with ffprobe).",
                )
        return CheckResult(f"tool:{name}", title, "pass", f"{version} at {path}")

    def speech(self) -> CheckResult:
        if not self.plan.speech:
            return CheckResult("speech", "Speech add-on", "skip", "not chosen")
        try:
            result = self.app.bridge(
                "speech-check", {"model": self.plan.speech_model}, timeout=FIRST_START_SECONDS
            )
        except BridgeError as exc:
            return CheckResult(
                "speech", "Speech add-on", "fail", str(exc), "Run 'beatneat-setup repair'."
            )
        modules = ", ".join(f"{k} {v}" for k, v in dict(result.get("modules", {})).items())
        if self.plan.speech_model_expected and not result.get("model_cached"):
            return CheckResult(
                "speech",
                "Speech add-on",
                "fail",
                f"the {self.plan.speech_model} model is not in the cache",
                "Run 'beatneat-setup repair' to fetch it again.",
            )
        status: Status = "pass" if result.get("model_cached") else "warn"
        note = "model cached" if result.get("model_cached") else "the model downloads at first use"
        return CheckResult("speech", "Speech add-on", status, f"{modules}; {note}")

    def shortcuts(self) -> CheckResult:
        if not self.plan.shortcuts:
            return CheckResult("shortcuts", "Shortcuts and sign-in start", "skip", "none chosen")
        problems: list[str] = []
        for item in self.plan.shortcuts:
            spec = ShortcutSpec.from_json(item)
            found = self.ctx.system.read_shortcut(Path(spec.path))
            if found is None:
                problems.append(f"{Path(spec.path).name} is missing")
                continue
            if not Path(found.target).is_file():
                problems.append(f"{Path(spec.path).name} starts a missing program")
                continue
            scripts = [arg for arg in found.arguments if arg.endswith("launcher.py")]
            if scripts and not Path(scripts[0]).is_file():
                problems.append(f"{Path(spec.path).name} starts a missing launcher")
        if problems:
            return CheckResult(
                "shortcuts",
                "Shortcuts and sign-in start",
                "fail",
                "; ".join(problems),
                "Run 'beatneat-setup repair'.",
            )
        return CheckResult(
            "shortcuts",
            "Shortcuts and sign-in start",
            "pass",
            f"{len(self.plan.shortcuts)} point at the launcher",
        )

    def path(self) -> CheckResult:
        if not self.plan.path_entry:
            return CheckResult("path", "Command line on PATH", "skip", "not chosen")
        if self.ctx.system.path_contains(Path(self.plan.path_entry)):
            return CheckResult(
                "path",
                "Command line on PATH",
                "pass",
                "the program folder is on PATH"
                if self.ctx.env.windows
                else "open a new terminal to use 'beatneat'",
            )
        return CheckResult(
            "path",
            "Command line on PATH",
            "fail",
            "the bin folder is not on PATH",
            "Run 'beatneat-setup repair'.",
        )

    def windows_command(self) -> CheckResult:
        """Check the exact command last, using Windows' default code page in a new cmd."""
        title = "beatneat --version"
        env, layout = self.ctx.env, self.ctx.layout
        folder = env.guard(layout.bin)
        files = launcher_files(self.ctx, env.python)
        if (
            folder.is_symlink()
            or folder.is_junction()
            or any(
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_nlink != 1
                or path.read_bytes() != files[path.name].encode()
                for path in (folder / "beatneat.cmd", folder / "launcher.py")
            )
        ):
            return CheckResult("command", title, "fail", "The setup command files changed.")
        # Non-interactive env.run uses CREATE_NO_WINDOW. All cmd tokens are constants.
        result = env.run(
            [_windows_cmd(), "/d", "/v:off", "/c", r".\beatneat.cmd", "--version"],
            cwd=folder,
            timeout=FIRST_START_SECONDS,
        )
        if result.ok and version_of(result) == self.plan.version:
            return CheckResult("command", title, "pass", f"BeatNeat {self.plan.version}")
        if result.ok:
            return CheckResult("command", title, "fail", "The command reported the wrong version.")
        message = "The typed command did not start."
        if not files["beatneat.cmd"].isascii():
            message += (
                " Windows may not have read the special characters in Python's folder name."
                " Install Python 3.12 in a folder with only English letters and numbers."
            )
        message += r" From the unpacked BeatNeat source folder, run .\install.cmd repair."
        if self.ctx.journal and self.ctx.journal.operation == "install" and self.plan.desktop:
            return CheckResult("command", title, "warn", "The BeatNeat window works. " + message)
        return CheckResult("command", title, "fail", message)

    # The database and the server, in order --------------------------------------------------------

    def doctor(self) -> CheckResult:
        result = self.app.cli("doctor", timeout=3600)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if result.ok:
            return CheckResult("doctor", "Health check (doctor)", "pass", "; ".join(lines[1:]))
        return CheckResult(
            "doctor",
            "Health check (doctor)",
            "fail",
            "; ".join(lines[1:]) or result.summary(),
            "Restore a database backup (Settings > Updates and diagnostics > Diagnostics and "
            "maintenance) or ask for help.",
        )

    def database(self) -> CheckResult:
        try:
            locations = self.ctx.env.locations
            DatabaseMigrate.check_folder(self.app, locations.database_path)
            prepare_database_folder(locations)
            result = self.app.bridge("db-check", timeout=7200)
        except BridgeError as exc:
            return CheckResult(
                "database", "Database", "fail", str(exc), "Run 'beatneat-setup repair'."
            )
        if not result.get("at_head"):
            return CheckResult(
                "database",
                "Database",
                "fail",
                f"at {result.get('revision')}, not the newest schema",
                "Run 'beatneat-setup repair'.",
            )
        created = "created; " if result.get("created") else ""
        return CheckResult(
            "database", "Database", "pass", f"{created}schema {result.get('revision')}"
        )

    def settings(self) -> CheckResult:
        expected = {
            TOOLS_BY_NAME[name].setting: path for name, path in self.plan.tools.items() if path
        }
        if self.plan.recovery_folder:
            expected["backup_directory"] = self.plan.recovery_folder
        if not expected:
            return CheckResult("settings", "Settings", "skip", "nothing to record")
        try:
            result = self.app.bridge("settings-get", {"keys": sorted(expected)}, timeout=600)
        except BridgeError as exc:
            return CheckResult(
                "settings", "Settings", "fail", str(exc), "Run 'beatneat-setup repair'."
            )
        values = dict(result.get("values", {}))
        wrong = [
            key
            for key, value in expected.items()
            if os.path.normcase(str(values.get(key) or "")) != os.path.normcase(value)
        ]
        if wrong:
            return CheckResult(
                "settings",
                "Settings",
                "fail",
                "not recorded: " + ", ".join(wrong),
                "Run 'beatneat-setup repair'.",
            )
        words = {
            "backup_directory": "the recovery folder",
            "ffmpeg_executable": "ffmpeg",
            "fingerprint_executable": "fpcalc",
        }
        recorded = ", ".join(words.get(key, key) for key in sorted(expected))
        return CheckResult("settings", "Settings", "pass", f"recorded: {recorded}")

    def server(self) -> CheckResult:
        if not self.plan.server:
            return CheckResult("server", "Background server", "skip", "not checked")
        connection = read_connection(self.ctx)
        running = str(connection.get("url", "")) if connection else ""
        if running and (answer := health(running)) is not None:
            return CheckResult(
                "server",
                "Background server",
                "pass" if answer.get("application_version") == self.plan.version else "warn",
                f"your server is running and answers /health "
                f"(version {answer.get('application_version')}); not started again",
            )
        return self._start_and_stop_server()

    def _start_and_stop_server(self) -> CheckResult:
        env = self.ctx.env
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        folder = env.locations.token_directory
        ensure_folder_location(folder)
        snapshot = {name: _read_bytes(folder / name) for name in _PUBLISHED_FILES}
        log_path = (
            self.ctx.layout.logs / f"validation-server-{utc_stamp()}.log"
            if self.ctx.layout.logs.is_dir()
            else None
        )
        process = env.spawn(
            [self.app.python, "-m", self.app.module, "automation", "api", "--port", str(port)],
            cwd=env.locations.home if env.locations.home.is_dir() else None,
            log_path=log_path,
            app_venv=self.app.venv,
        )
        answer: dict[str, Any] | None = None
        try:
            for _ in range(240):
                if process.poll() is not None:
                    break
                answer = health(url, 2.0)
                if answer is not None:
                    break
                env.sleep(0.5)
        finally:
            stopped = self._stop_server(process, url, answer)
            for name, content in snapshot.items():
                _restore_bytes(folder / name, content)
        if answer is None:
            return CheckResult(
                "server",
                "Background server",
                "fail",
                f"it did not answer /health on port {port}"
                + (f" (log: {log_path})" if log_path else ""),
                "Run 'beatneat-setup repair'; the server's log says why.",
            )
        reservations = UpgradeReservationStore(env.locations.database_path.parent)
        if reservations.pending():
            return CheckResult(
                "server",
                "Background server",
                "fail",
                "A restart reservation remains after validation.",
                "Finish restarting the background server, then run setup again.",
            )
        version = answer.get("application_version")
        if version != self.plan.version:
            return CheckResult(
                "server", "Background server", "fail", f"it reports version {version}", ""
            )
        detail = f"started on port {port}, answered /health, " + (
            "stopped" if stopped else "had to be ended"
        )
        return CheckResult("server", "Background server", "pass", detail)

    def _stop_server(
        self, process: ProcessHandle, url: str, health_answer: dict[str, Any] | None
    ) -> bool:
        if process.poll() is not None:
            return True
        # On POSIX an exited child still has a PID until this parent reaps it.
        # The drain client checks PID liveness, so wait for the child concurrently.
        with ThreadPoolExecutor(max_workers=1) as shutdown:
            drain = shutdown.submit(
                self.app.cli,
                "automation",
                "drain",
                "--url",
                url,
                "--wait",
                "60",
                "--json",
                timeout=120,
                log_output=False,
            )
            try:
                if process.wait(timeout=60) != 0:
                    return False
            except TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except TimeoutExpired:
                    process.kill()
                    process.wait(timeout=15)
                return False
            drained = drain.result()
        store = UpgradeReservationStore(self.ctx.env.locations.database_path.parent)
        if not drained.ok or not store.pending():
            return drained.ok
        # A Windows virtual environment can launch Python through a redirector.
        # The server's reported PID identifies the actual database writer.
        server_pid = (health_answer or {}).get("pid")
        try:
            writer = json.loads(drained.stdout)["writer"]
            reservation_id = writer["restart_reservation"]
            self.app.bridge(
                "clear-validation-restart",
                {"reservation_id": reservation_id, "process_id": server_pid},
                timeout=60,
            )
        except (BridgeError, KeyError, TypeError, ValueError):
            return False
        return True


def _read_bytes(path: Path) -> bytes | None:
    verify_file_location(path)
    try:
        return path.read_bytes()
    except OSError:
        return None


def _restore_bytes(path: Path, content: bytes | None) -> None:
    """Put a published server file back as it was (the check's server overwrote it)."""

    verify_file_location(path)
    try:
        if content is None:
            path.unlink(missing_ok=True)
        elif _read_bytes(path) != content:
            path.write_bytes(content)
    except OSError:
        pass


def _guarded(
    ctx: Context, check_id: str, title: str, check: Callable[[], CheckResult]
) -> CheckResult:
    try:
        ctx.env.fault(f"validate:{check_id}")
        return check()
    except InjectedFault as exc:
        return CheckResult(check_id, title, "fail", str(exc), "An injected test failure.")
    except Exception as exc:
        return CheckResult(check_id, title, "fail", f"{type(exc).__name__}: {exc}", "")


def run_validation(
    ctx: Context, plan: ValidationPlan, *, parallel: bool = True
) -> list[CheckResult]:
    """Every check of ``plan``, in the checklist's order."""

    validator = Validator(ctx, plan)
    independent: list[tuple[str, str, Callable[[], CheckResult]]] = [
        ("version", "Version", validator.version),
        ("launchers", "Launchers", validator.launchers),
        ("qt", "Desktop (Qt platform plugin)", validator.qt),
        *(
            (f"tool:{name}", TOOLS_BY_NAME[name].title, _bind_tool(validator, name))
            for name in TOOLS_BY_NAME
        ),
        ("speech", "Speech add-on", validator.speech),
        ("shortcuts", "Shortcuts and sign-in start", validator.shortcuts),
        ("path", "Command line on PATH", validator.path),
    ]
    ordered: list[tuple[str, str, Callable[[], CheckResult]]] = [
        ("doctor", "Health check (doctor)", validator.doctor),
        ("database", "Database", validator.database),
        ("settings", "Settings", validator.settings),
        ("server", "Background server", validator.server),
    ]

    def run_ordered() -> list[CheckResult]:
        results: list[CheckResult] = []
        for check_id, title, check in ordered:
            ctx.report("Validation", title, 0.0)
            result = _guarded(ctx, check_id, title, check)
            results.append(result)
            if check_id == "database" and result.status == "fail":
                results.extend(
                    CheckResult(i, t, "skip", "the database check failed")
                    for i, t, _ in ordered[2:]
                )
                break
        return results

    if not parallel:
        first = [_guarded(ctx, i, t, c) for i, t, c in independent]
        second = run_ordered()
    else:
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="setup-check") as pool:
            database = pool.submit(run_ordered)
            futures = [pool.submit(_guarded, ctx, i, t, c) for i, t, c in independent]
            first = [future.result() for future in futures]
            second = database.result()
    by_id = {result.id: result for result in (*first, *second)}
    order = ["version", "launchers", "doctor", "database", "settings", "qt"]
    order += [f"tool:{name}" for name in TOOLS_BY_NAME]
    order += ["speech", "server", "shortcuts", "mcp", "path"]
    results = [by_id[check_id] for check_id in order if check_id in by_id]
    if ctx.env.windows and not failed(results):
        ctx.report("Validation", "beatneat --version", 0.0)
        results.append(_guarded(ctx, "command", "beatneat --version", validator.windows_command))
    for result in results:
        ctx.log.info(f"check {result.id}: {result.status} {result.detail}")
    return results


def _bind_tool(validator: Validator, name: str) -> Callable[[], CheckResult]:
    return lambda: validator.tool(name)


def results_to_json(results: Sequence[CheckResult]) -> str:
    return json.dumps([result.to_json() for result in results], indent=2)


__all__ = [
    "RESERVED_PORT",
    "CheckResult",
    "ValidationPlan",
    "Validator",
    "failed",
    "free_port",
    "results_to_json",
    "run_validation",
]
