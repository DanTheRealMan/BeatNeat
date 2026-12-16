"""Restart the automation API server a desktop drained when that desktop closes (0.8.20).

Take over writing (``ui/writer_takeover.py``) asks the automation API server on this computer to
drain and exit, so that the desktop can take the database writer lease. The server exits by
design, and until 0.8.20 nothing started it again: once the desktop closed, every background
job (automation, operation runs, Plex health and sync from the API side)
stayed stopped until someone restarted the server by hand.

* **The server describes itself.** ``describe_process`` is what ``automation api`` publishes in
  its connection file (``automation-api.json``, user-only) under ``restart``: the interpreter and
  the exact arguments it got (``sys.orig_argv``), its working folder, the file its output goes to
  when it was started with its output redirected to a log, and the names (never the values) of
  the token variables it read from its environment.
* **The desktop restarts it.** ``RestartCommand.from_connection`` reads that block back (the
  desktop reads the connection file when it checks the server, before the drain);
  ``start_detached`` starts the same command, from the same folder, with its output appended to
  the same log (a line says who restarted it and when; the log is never truncated), detached so
  that it outlives the desktop, and the full-access token the desktop drained it with in
  ``BEATNEAT_API_TOKEN`` (never on the command line, never written anywhere), so its clients
  keep their token. The program is started through ``real_executable`` (never through a link).
  The new server starts read-only and takes the lease, with its own startup recovery, within
  about 20 s of the desktop releasing it.
* **A failed restart is not silent.** ``record_failure`` writes ``server-restart-failed.json``
  beside the database; the next desktop start shows it as a banner (``take_failure``) and removes
  it. A server that published no ``restart`` block (an older version) has no known command line:
  ``manual_start_hint`` says how to start it again, and the closing desktop shows that.

Settings: ``restart_drained_server_on_close`` (machine-local): ``restart`` (default) or ``leave``.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess  # nosec B404
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from beatneat.environment_names import environment_value, legacy_name
from beatneat.filesystem.executables import real_executable

RESTART_SCHEMA: Final = "mp3-cleaner-server-restart-v1"
FAILURE_FILE_NAME: Final = "server-restart-failed.json"
TOKEN_VARIABLES: Final = ("BEATNEAT_API_TOKEN", "BEATNEAT_API_PLAYBACK_TOKEN")
_TOKEN_NAMES: Final = frozenset((*TOKEN_VARIABLES, *map(legacy_name, TOKEN_VARIABLES)))
# How long the closing desktop watches the restarted server for an exit at once (a port already
# in use, a missing interpreter): a failure it sees is recorded for the next start.
EARLY_EXIT_SECONDS: Final = 2.0
_SECRET_OPTIONS: Final = frozenset({"--token"})
_DETACHED_PROCESS: Final = 0x00000008
_CREATE_NEW_PROCESS_GROUP: Final = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB: Final = 0x01000000
_FILE_TYPE_DISK: Final = 0x0001


def _output_file(stream: object) -> str | None:
    """The file ``stream`` writes to when the process was started with it redirected to one."""

    fileno = getattr(stream, "fileno", None)
    if not callable(fileno):
        return None
    try:
        descriptor = int(fileno())
    except (OSError, ValueError):
        return None
    if os.name == "nt":
        return _windows_file_name(descriptor)
    try:
        target = os.readlink(f"/proc/self/fd/{descriptor}")
    except OSError:
        return None
    return target if target.startswith("/") and os.path.isfile(target) else None


def _windows_file_name(descriptor: int) -> str | None:  # pragma: no cover - Windows only
    import ctypes
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(descriptor)  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        return None
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
    if kernel32.GetFileType(handle) != _FILE_TYPE_DISK:
        return None
    buffer = ctypes.create_unicode_buffer(32_768)
    length = kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
    if not 0 < length < len(buffer):
        return None
    name = str(buffer.value)
    if name.startswith("\\\\?\\UNC\\"):
        return "\\\\" + name[8:]
    return name[4:] if name.startswith("\\\\?\\") else name


def describe_process(
    *,
    executable: str | None = None,
    arguments: Sequence[str] | None = None,
    cwd: str | None = None,
    log_file: str | Callable[[], str | None] | None = None,
    environment: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """How this server process was started, for its connection file's ``restart`` block."""

    env = os.environ if environment is None else environment
    command = [
        executable or sys.executable,
        *(list(arguments) if arguments is not None else list(sys.orig_argv[1:])),
    ]
    log = log_file() if callable(log_file) else log_file
    if log_file is None and arguments is None:
        log = _output_file(sys.stderr) or _output_file(sys.stdout)
    return {
        "schema": RESTART_SCHEMA,
        "command": command,
        "cwd": cwd or os.getcwd(),
        "log_file": log,
        "token_environment": [
            name
            for name in TOKEN_VARIABLES
            if (environment_value(name, environment=env) or "").strip()
        ],
    }


def redacted(command: Sequence[str]) -> list[str]:
    """The command with the value of any ``--token`` option hidden."""

    shown: list[str] = []
    hide_next = False
    for argument in command:
        if hide_next:
            shown.append("<token>")
            hide_next = False
            continue
        name, separator, _value = argument.partition("=")
        if name in _SECRET_OPTIONS:
            if separator:
                shown.append(f"{name}=<token>")
            else:
                shown.append(argument)
                hide_next = True
            continue
        shown.append(argument)
    return shown


def _quoted(argument: str) -> str:
    return f'"{argument}"' if not argument or any(c in argument for c in ' \t"') else argument


@dataclass(frozen=True, slots=True)
class RestartCommand:
    """A drained server's recorded command line (see the module)."""

    command: tuple[str, ...]
    cwd: str
    log_file: str | None
    token_environment: tuple[str, ...] = ()

    @classmethod
    def from_connection(cls, document: Mapping[str, Any] | None) -> RestartCommand | None:
        """The ``restart`` block of a connection file; ``None`` when absent or malformed."""

        block = document.get("restart") if isinstance(document, Mapping) else None
        if not isinstance(block, Mapping) or block.get("schema") != RESTART_SCHEMA:
            return None
        command = block.get("command")
        cwd = block.get("cwd")
        log_file = block.get("log_file")
        tokens = block.get("token_environment", [])
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(item, str) and item for item in command[:1])
            or not all(isinstance(item, str) for item in command)
            or not isinstance(cwd, str)
            or not cwd
            or (log_file is not None and not isinstance(log_file, str))
            or not isinstance(tokens, list)
        ):
            return None
        return cls(
            tuple(command),
            cwd,
            log_file or None,
            tuple(name for name in tokens if isinstance(name, str) and name in _TOKEN_NAMES),
        )

    def display(self) -> str:
        """The command as one line, its token hidden (for banners and the diagnostic log)."""

        return " ".join(_quoted(argument) for argument in redacted(self.command))


def manual_start_hint(document: Mapping[str, Any] | None) -> str:
    """How to start the server again by hand when its command line is not known."""

    host = "127.0.0.1"
    port = 8765
    if isinstance(document, Mapping):
        if isinstance(document.get("host"), str) and document["host"]:
            host = str(document["host"])
        if isinstance(document.get("port"), int) and not isinstance(document["port"], bool):
            port = int(document["port"])
    return (
        f"beatneat automation api --host {host} --port {port}, from the folder BeatNeat "
        "is installed in, the way it was started before (with the same API token, so its "
        "clients keep working)"
    )


@dataclass(frozen=True, slots=True)
class RestartResult:
    """How a restart went: started (with its process id) or why not."""

    started: bool
    process_id: int | None = None
    reason: str = ""


def start_detached(
    command: RestartCommand,
    *,
    token: str | None,
    playback_token: str | None = None,
    environment: Mapping[str, str] | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    early_exit_seconds: float = EARLY_EXIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RestartResult:
    """Start ``command`` detached (see the module); never raises."""

    program = real_executable(command.command[0])
    arguments = [program, *command.command[1:]]
    child_environment = dict(os.environ if environment is None else environment)
    for name, value in zip(TOKEN_VARIABLES, (token, playback_token), strict=True):
        previous = legacy_name(name)
        recorded = command.token_environment
        if not value or (
            name == TOKEN_VARIABLES[1] and name not in recorded and previous not in recorded
        ):
            continue
        # Match the server that was actually drained, including a pre-rename
        # connection file. A stale alias must never shadow the selected scope.
        child_environment.pop(name, None)
        child_environment.pop(previous, None)
        child_environment[previous if previous in recorded and name not in recorded else name] = (
            value
        )
    if not os.path.isfile(program):
        return RestartResult(False, reason=f"its program {program} no longer exists.")
    if not os.path.isdir(command.cwd):
        return RestartResult(False, reason=f"its folder {command.cwd} no longer exists.")
    log = None
    try:
        if command.log_file:
            log = open(command.log_file, "ab")  # noqa: SIM115 - handed to the child
            log.write(
                f"\n--- restarted by the BeatNeat desktop at {now().isoformat()} after "
                "Take over writing ---\n".encode()
            )
            log.flush()
        options: dict[str, Any] = {
            "cwd": command.cwd,
            "env": child_environment,
            "stdin": subprocess.DEVNULL,
            "stdout": log if log is not None else subprocess.DEVNULL,
            "stderr": subprocess.STDOUT if log is not None else subprocess.DEVNULL,
            "close_fds": True,
        }
        process: Any
        if os.name == "nt":
            flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
            try:
                process = popen(
                    arguments, creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB, **options
                )
            except OSError:
                # A job that does not allow breakaway: start it in the job (it still outlives
                # this window unless the job kills its processes when it closes).
                process = popen(arguments, creationflags=flags, **options)
        else:
            process = popen(arguments, start_new_session=True, **options)
    except OSError as exc:
        return RestartResult(
            False, reason=f"it could not be started ({type(exc).__name__}: {exc})."
        )
    finally:
        if log is not None:
            log.close()
    deadline = clock() + max(0.0, early_exit_seconds)
    while clock() < deadline:
        code = process.poll()
        if code is not None:
            where = f"; its log is {command.log_file}" if command.log_file else ""
            return RestartResult(
                False, process_id=process.pid, reason=f"it exited at once (code {code}){where}."
            )
        sleep(0.1)
    return RestartResult(True, process_id=process.pid)


def failure_file(data_dir: Path) -> Path:
    return data_dir / FAILURE_FILE_NAME


def record_failure(
    data_dir: Path,
    *,
    reason: str,
    command: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Remember a failed restart for the next desktop start (best effort)."""

    document = {
        "schema": RESTART_SCHEMA,
        "failed_at": now().isoformat(),
        "reason": reason,
        "command": command,
    }
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        failure_file(data_dir).write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    except OSError:
        return


def take_failure(data_dir: Path) -> dict[str, str] | None:
    """The failed restart the last desktop recorded, removed once read (``None``: none)."""

    path = failure_file(data_dir)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    with contextlib.suppress(OSError):
        path.unlink()
    if not isinstance(document, dict) or document.get("schema") != RESTART_SCHEMA:
        return None
    return {key: str(document.get(key) or "") for key in ("failed_at", "reason", "command")}


__all__ = [
    "EARLY_EXIT_SECONDS",
    "FAILURE_FILE_NAME",
    "RESTART_SCHEMA",
    "RestartCommand",
    "RestartResult",
    "describe_process",
    "failure_file",
    "manual_start_hint",
    "record_failure",
    "redacted",
    "start_detached",
    "take_failure",
]
