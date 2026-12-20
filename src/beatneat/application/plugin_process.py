"""The plugin runtime: a plugin-host child process inside the operating system's sandbox.

The app's process keeps the broker, the journal and the database; the plugin's engine
(``plugin_host/engine``) runs in a child process (``plugin_host/child.py``) that talks to it over
two pipes (``plugin_host/wire``), so a plugin that escapes WebAssembly still meets a second wall,
and a child that crashes or hangs costs one batch, never the run:

* **Windows** (``application/plugin_sandbox_windows``): an AppContainer with no capabilities
  (no network, no loopback, no file outside the program), one profile per plugin, a job (one
  process, the memory cap, a CPU rate cap, a lower priority, killed with the job), a clean
  environment and the two pipes as its only handles. Plugins always run inside both layers there.
* **Linux** (:class:`LinuxLauncher`): ``no_new_privs``, Landlock (read-only on the program and
  the system libraries), a seccomp allow-list and resource limits, applied by the child to itself
  before any thread starts; a ``systemd-run --user`` scope for memory and CPU when it works,
  and bubblewrap when user namespaces are allowed. A kernel whose Landlock does not control
  truncation (ABI 1 and 2) gives a weaker layer, reported as such (``landlock-partial+seccomp``).
* **macOS** (:class:`MacLauncher`): a deny-by-default Seatbelt profile (``sandbox-exec``) and a
  watchdog for memory; the child lowers its own priority. A watchdog that cannot read the
  child's memory stops it (it never runs unwatched).

**One deadline.** Each batch's :class:`~beatneat.application.plugin_runtime.Deadline` covers
starting the child, its confinement, compiling and starting the component and every call; the
child is told the seconds left at each step, and this side waits for no longer (plus a short
grace). A **watchdog** thread here stops the child on its own at the deadline and the grace,
whatever this side is doing then (writing to the child, answering one of its requests), so no
exchange outlives its batch.

**The pipe.** What the child sends is read on a thread, one bounded message at a time, and held
to the exchange this side has open: one control answer to a control message; during a call,
requests (each must wait for its answer), the result or a failure. Anything else (a message
nobody asked for, a second request before the answer, more than :data:`MAX_QUEUED_MESSAGES`
messages or :data:`MAX_QUEUED_BYTES` waiting) is a protocol failure: the reader stops the child
at once. Every control message is checked against its operation's schema.

A child that does not answer in time is stopped and the batch fails as a timeout; one that dies
fails it as a crash (or as memory when the system's limit stopped it); a failure the child
reports is given in the app's own words, never the child's. After a timeout or a memory failure
the child is stopped and the next batch starts a fresh one.

Where the operating system gives no layer, Linux and macOS run the child without it (WebAssembly
alone, with a notice); Windows never does. ``require_os_layer`` in a reviewed entry refuses
WebAssembly alone, and a weaker Linux layer, for that plugin. What this system offers is a
*candidate*; :meth:`ProcessRuntime.availability` says ``verified`` only once a child here has
reported that confinement and the launcher accepted the report.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import importlib.util
import os
import queue
import shutil
import subprocess  # nosec B404 # the plugin host is our own child.py, by absolute path, no shell
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, Protocol

from beatneat.application.plugin_runtime import (
    Deadline,
    HostServices,
    PluginRuntimeUnavailable,
    PluginSession,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
)
from beatneat.application.plugin_wasm import (
    EXTRA_MISSING,
    OS_LAYER_REQUIRED,
    SINGLE_LAYER_NOTICE,
    SINGLE_LAYER_PLATFORMS,
    WINDOWS_NEEDS_BOTH,
    FrameSession,
    read_component,
)
from beatneat.plugin_host import engine, wire
from beatneat.plugin_host.engine import EngineFailure

PLUGIN_HOST_DIR: Final = Path(engine.__file__).resolve().parent
CHILD_SCRIPT: Final = PLUGIN_HOST_DIR / "child.py"
# The child's own needs on top of the plugin's memory: Python, wasmtime, compiled code, tables.
HOST_OVERHEAD_MB: Final = 512
GRACE_SECONDS: Final = 5.0
CLOSE_SECONDS: Final = 2.0
CHILD_NICE: Final = 10
# What may wait here, read from the child and not yet taken: a few messages, a few frames.
MAX_QUEUED_MESSAGES: Final = 4
MAX_QUEUED_BYTES: Final = 2 * engine.MAX_FRAME_BYTES + wire.MAX_CONTROL_BYTES

FROZEN_BUILD: Final = (
    "This build of BeatNeat cannot start the plugin host process yet, so no plugin starts."
)
UNCONFINED: Final = (
    "The operating system's sandbox could not be set up for the plugin, so it never ran."
)
CRASHED: Final = "The plugin's host process stopped unexpectedly."
BROKE_PROTOCOL: Final = "The plugin's host process broke the pipe protocol and was stopped."
UNRESPONSIVE: Final = "The plugin's host process stopped answering and was stopped."
HOST_NOT_STARTED: Final = "The plugin's host process could not be started."
MEMORY_UNWATCHED: Final = (
    "The plugin's memory could not be watched on this computer, so it was stopped."
)
PARTIAL_LANDLOCK: Final = (
    "This Linux kernel's Landlock does not control truncating files (it needs ABI 3, Linux "
    "6.2), so plugins run inside Landlock without that control and seccomp, a weaker layer."
)

FROM_CHILD: Final = {
    wire.CONTROL: wire.MAX_CONTROL_BYTES,
    wire.REQUEST: engine.MAX_FRAME_BYTES,
    wire.RESULT: engine.MAX_FRAME_BYTES,
}


# -- what a launcher gives -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OsLayer:
    """The operating system's layer here: its name (``None`` when there is none) and why;
    ``full`` is False for a weaker layer that keeps less than the promise."""

    name: str | None
    description: str
    detail: Mapping[str, Any] = field(default_factory=dict)
    reason: str = ""
    full: bool = True


class ChildProcess(Protocol):
    """One started plugin-host child: its pipes and its life."""

    pid: int
    reader: IO[bytes]
    writer: IO[bytes]

    def kill(self) -> None: ...

    def wait(self, timeout: float) -> int | None: ...

    def memory_exhausted(self) -> bool: ...

    def release(self) -> None: ...


class Launcher(Protocol):
    """Starts plugin-host children inside one operating system's layer."""

    def os_layer(self) -> OsLayer: ...

    def launch(
        self, limits: RuntimeLimits, script: Path, *, plugin_id: str | None = None
    ) -> tuple[ChildProcess, dict[str, Any]]: ...

    def verify(self, layers: Mapping[str, Any]) -> bool: ...

    def before_call(self, child: ChildProcess, seconds: float) -> None: ...


def _platform() -> str:
    """This system's platform, as a plain string (the type checker reads the tree as Windows)."""

    return str(sys.platform)


def wasmtime_paths() -> list[str]:
    """Where the child imports wasmtime from (without importing it here)."""

    spec = importlib.util.find_spec("wasmtime")
    if spec is None or not spec.submodule_search_locations:
        return []
    return [str(Path(next(iter(spec.submodule_search_locations))).resolve().parent)]


def wasmtime_version() -> str | None:
    try:
        return importlib.metadata.version("wasmtime")
    except importlib.metadata.PackageNotFoundError:
        return None


# wasmtime compiles a component on a pool of threads, one per processor unless told otherwise,
# and each thread's working memory counts against the plugin host's memory cap: on a computer of
# 32 processors a Python component (about 19 MB) did not compile within a 768 MiB cap, and with
# four threads it compiles in about 1.6 s within it. Every child gets this many.
COMPILE_THREADS: Final = 4
CHILD_FIXED_ENVIRONMENT: Final = {"RAYON_NUM_THREADS": str(COMPILE_THREADS)}


def clean_environment(*keep: str) -> dict[str, str]:
    """A child's environment: only the named variables that are set, and the fixed ones."""

    environment = {name: os.environ[name] for name in keep if os.environ.get(name)}
    environment.update(CHILD_FIXED_ENVIRONMENT)
    return environment


# -- a POSIX child ---------------------------------------------------------------------------


class PopenChild:
    """A child started with ``subprocess`` (Linux, macOS and the unconfined host)."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        if process.stdout is None or process.stdin is None:
            raise RuntimeError("The plugin host has no pipes.")
        self._process = process
        self.pid = process.pid
        self.reader: IO[bytes] = process.stdout
        self.writer: IO[bytes] = process.stdin
        self.memory_stop = False
        # The memory watchdog could not read the child's memory and stopped it (macOS).
        self.unwatched = False

    def kill(self) -> None:
        if self._process.poll() is None:
            self._process.kill()

    def wait(self, timeout: float) -> int | None:
        try:
            return self._process.wait(timeout=max(0.0, timeout))
        except subprocess.TimeoutExpired:
            return None

    def memory_exhausted(self) -> bool:
        return self.memory_stop

    def release(self) -> None:
        for stream in (self._process.stdin, self._process.stdout):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()


def _popen(command: Sequence[str], environment: Mapping[str, str]) -> subprocess.Popen[bytes]:
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        options["start_new_session"] = True
    return subprocess.Popen(  # nosec B603 # fixed argument list, no shell
        list(command),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=dict(environment),
        close_fds=True,
        cwd=str(PLUGIN_HOST_DIR),
        **options,
    )


def _python_command(script: Path) -> list[str]:
    return [sys.executable, "-I", "-S", "-B", str(script)]


class PlainLauncher:
    """The child without an operating system's layer (WebAssembly alone)."""

    def os_layer(self) -> OsLayer:
        return OsLayer(None, "no operating system sandbox", reason=SINGLE_LAYER_NOTICE)

    def launch(
        self, limits: RuntimeLimits, script: Path, *, plugin_id: str | None = None
    ) -> tuple[ChildProcess, dict[str, Any]]:
        environment = clean_environment("SYSTEMROOT")
        return PopenChild(_popen(_python_command(script), environment)), {"platform": "plain"}

    def verify(self, layers: Mapping[str, Any]) -> bool:
        return True

    def before_call(self, child: ChildProcess, seconds: float) -> None:
        return None


# -- Linux -----------------------------------------------------------------------------------

_LINUX_SYSTEM_PATHS: Final = (
    "/lib",
    "/lib64",
    "/usr/lib",
    "/usr/lib64",
    "/usr/local/lib",
    "/etc/ld.so.cache",
    "/etc/localtime",
    "/dev/null",
    "/dev/urandom",
)


def _linux_probe() -> dict[str, Any]:
    from beatneat.plugin_host import linux

    return {"landlock_abi": linux.landlock_abi(), "seccomp": linux.seccomp_available()}


def _full_landlock_abi() -> int:
    from beatneat.plugin_host import linux

    return int(linux.FULL_LANDLOCK_ABI)


_PROBES: dict[str, bool] = {}


def _command_works(name: str, command: Sequence[str]) -> bool:
    """Whether ``command`` runs here (once per process; a few seconds at most)."""

    if name not in _PROBES:
        works = False
        if shutil.which(command[0]):
            try:
                completed = subprocess.run(  # nosec B603 # fixed argument list, no shell
                    list(command),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                    env=clean_environment("PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"),
                )
                works = completed.returncode == 0
            except (OSError, subprocess.SubprocessError):
                works = False
        _PROBES[name] = works
    return _PROBES[name]


def systemd_scope_works() -> bool:
    return _command_works(
        "systemd-run",
        ["systemd-run", "--user", "--scope", "--quiet", "--collect", "-p", "MemoryMax=64M", "true"],
    )


def bubblewrap_works() -> bool:
    return _command_works(
        "bwrap",
        ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/", "true"],
    )


def linux_read_paths(script: Path) -> list[str]:
    """What the confined child may read: the program's folders and the system libraries."""

    paths = {
        str(Path(sys.base_prefix).resolve()),
        str(Path(sys.prefix).resolve()),
        str(Path(sys.executable).resolve().parent),
        str(script.resolve().parent),
        str(PLUGIN_HOST_DIR),
        *wasmtime_paths(),
        *(path for path in _LINUX_SYSTEM_PATHS if os.path.exists(path)),
    }
    return sorted(paths)


def linux_layer(probe: Mapping[str, Any]) -> OsLayer:
    """The Linux layer the kernel's Landlock ABI and seccomp give (``probe``)."""

    abi = int(probe.get("landlock_abi") or 0)
    if abi < 1 or not probe.get("seccomp"):
        return OsLayer(
            None,
            "no operating system sandbox",
            dict(probe),
            "This Linux kernel gives no Landlock or seccomp, so plugins run in WebAssembly alone.",
        )
    if abi < _full_landlock_abi():
        return OsLayer(
            "landlock-partial+seccomp",
            "Landlock without control of truncation, and seccomp",
            {**probe, "missing": ["landlock-truncate"]},
            PARTIAL_LANDLOCK,
            full=False,
        )
    return OsLayer("landlock+seccomp", "Landlock and seccomp", dict(probe))


class LinuxLauncher:
    """The Linux layer: Landlock, seccomp and limits in the child; a cgroup or bubblewrap here."""

    def __init__(
        self,
        *,
        use_systemd: bool | None = None,
        use_bubblewrap: bool | None = None,
    ) -> None:
        self._use_systemd = use_systemd
        self._use_bubblewrap = use_bubblewrap
        self.wrappers: tuple[str, ...] = ()
        # The Landlock ABI the last launch asked the child for (its report must reach it).
        self.required_abi = 0

    def os_layer(self) -> OsLayer:
        if _platform() != "linux":
            return OsLayer(None, "", reason="Not Linux.")
        return linux_layer(_linux_probe())

    def command(self, limits: RuntimeLimits, script: Path) -> tuple[list[str], tuple[str, ...]]:
        memory = limits.memory_mb + HOST_OVERHEAD_MB
        command: list[str] = []
        wrappers: list[str] = []
        systemd = self._use_systemd if self._use_systemd is not None else systemd_scope_works()
        if systemd:
            command += [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "--collect",
                "-p",
                f"MemoryMax={memory}M",
                "-p",
                f"CPUQuota={limits.cpu_percent}%",
                "--",
            ]
            wrappers.append("systemd-scope")
        wrap = self._use_bubblewrap if self._use_bubblewrap is not None else bubblewrap_works()
        if wrap:
            command += [
                "bwrap",
                "--unshare-all",
                "--die-with-parent",
                "--new-session",
                "--ro-bind",
                "/",
                "/",
                "--dev",
                "/dev",
                "--proc",
                "/proc",
                "--tmpfs",
                "/tmp",  # nosec B108 # an empty private tmpfs in bubblewrap's own namespace
                "--",
            ]
            wrappers.append("bubblewrap")
        return command + _python_command(script), tuple(wrappers)

    def config(self, limits: RuntimeLimits, script: Path, abi: int) -> dict[str, Any]:
        """What the child is asked to apply to itself."""

        self.required_abi = min(max(1, abi), _full_landlock_abi())
        return {
            "platform": "linux",
            "landlock": True,
            "landlock_abi": self.required_abi,
            "seccomp": True,
            "read_paths": linux_read_paths(script),
            "memory_bytes": (limits.memory_mb + HOST_OVERHEAD_MB) * 1024 * 1024,
            # The app raises the soft limit before each call (seccomp keeps the child from it).
            "cpu_seconds": int(limits.batch_seconds + GRACE_SECONDS) + 1,
            "nice": CHILD_NICE,
        }

    def launch(
        self, limits: RuntimeLimits, script: Path, *, plugin_id: str | None = None
    ) -> tuple[ChildProcess, dict[str, Any]]:
        config = self.config(limits, script, int(_linux_probe()["landlock_abi"]))
        command, self.wrappers = self.command(limits, script)
        environment = clean_environment("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
        environment["PATH"] = "/usr/bin:/bin"
        child = PopenChild(_popen(command, environment))
        return child, config

    def verify(self, layers: Mapping[str, Any]) -> bool:
        return (
            layers.get("platform") == "linux"
            and layers.get("no_new_privs") is True
            and int(layers.get("landlock") or 0) >= max(1, self.required_abi)
            and layers.get("seccomp") is True
        )

    def before_call(self, child: ChildProcess, seconds: float) -> None:
        """Give the child CPU time for one more call (its soft ``RLIMIT_CPU``)."""

        if "bubblewrap" in self.wrappers:
            return  # the child's pid is in its own namespace; the deadline still holds
        resource: Any = importlib.import_module("resource")
        try:
            with open(f"/proc/{child.pid}/stat", encoding="ascii") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            ticks = int(fields[11]) + int(fields[12])
            posix: Any = os
            used = ticks / posix.sysconf("SC_CLK_TCK")
            _soft, hard = resource.prlimit(child.pid, resource.RLIMIT_CPU)
            soft = int(used + seconds + GRACE_SECONDS) + 1
            if hard != resource.RLIM_INFINITY:
                soft = min(soft, hard)
            resource.prlimit(child.pid, resource.RLIMIT_CPU, (soft, hard))
        except (OSError, ValueError, IndexError):
            return


# -- macOS -----------------------------------------------------------------------------------


def seatbelt_profile(read_paths: Sequence[str]) -> str:
    """The deny-by-default Seatbelt profile the child runs under."""

    def quoted(path: str) -> str:
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    subpaths = " ".join(f"(subpath {quoted(path)})" for path in read_paths)
    return "\n".join(
        [
            "(version 1)",
            "(deny default)",
            f"(allow file-read* {subpaths})",
            '(allow file-read* (literal "/dev/null") (literal "/dev/urandom"))',
            "(allow file-read-metadata)",
            '(allow process-exec (literal "/usr/bin/sandbox-exec"))',
            f"(allow process-exec {subpaths})",
            "(allow sysctl-read)",
            "(allow signal (target self))",
            '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))',
        ]
    )


def macos_read_paths(script: Path) -> list[str]:
    paths = {
        str(Path(sys.base_prefix).resolve()),
        str(Path(sys.prefix).resolve()),
        str(Path(sys.executable).resolve().parent),
        str(script.resolve().parent),
        str(PLUGIN_HOST_DIR),
        *wasmtime_paths(),
        "/usr/lib",
        "/System/Library",
        "/private/var/db/dyld",
        "/Library/Apple/System/Library",
    }
    return sorted(paths)


class MemoryWatchdog(threading.Thread):
    """Kills the child when its memory passes the cap (macOS has no memory rlimit that holds),
    and when its memory cannot be read at all: the child never runs unwatched."""

    def __init__(
        self,
        child: PopenChild,
        limit_bytes: int,
        footprint: Callable[[int], int | None] | None = None,
        *,
        interval: float = 0.25,
    ) -> None:
        super().__init__(name="plugin-host-memory", daemon=True)
        self._child = child
        self._limit = limit_bytes
        self._footprint = footprint or macos_footprint
        self._interval = interval
        self._stop = threading.Event()

    def check(self) -> bool:
        """One sample: whether the child may go on (it is killed otherwise)."""

        if self._child.wait(0) is not None:
            return False  # the child ended; nothing to watch
        used = self._footprint(self._child.pid)
        if used is None:
            self._child.unwatched = True
            self._child.kill()
            return False
        if used > self._limit:
            self._child.memory_stop = True
            self._child.kill()
            return False
        return True

    def run(self) -> None:
        if not self.check():
            return
        while not self._stop.wait(self._interval):
            if not self.check():
                return

    def stop(self) -> None:
        self._stop.set()


def macos_footprint(pid: int) -> int | None:
    """The child's physical footprint (``proc_pid_rusage``), or ``None`` when unreadable."""

    import ctypes

    class _RusageInfoV2(ctypes.Structure):
        _fields_ = [
            ("ri_uuid", ctypes.c_uint8 * 16),
            *[
                (name, ctypes.c_uint64)
                for name in (
                    "ri_user_time",
                    "ri_system_time",
                    "ri_pkg_idle_wkups",
                    "ri_interrupt_wkups",
                    "ri_pageins",
                    "ri_wired_size",
                    "ri_resident_size",
                    "ri_phys_footprint",
                )
            ],
            ("_rest", ctypes.c_uint64 * 32),
        ]

    try:
        libproc: Any = ctypes.CDLL("/usr/lib/libproc.dylib")
    except OSError:
        return None
    info = _RusageInfoV2()
    if int(libproc.proc_pid_rusage(pid, 2, ctypes.byref(info))) != 0:
        return None
    return int(info.ri_phys_footprint)


class MacLauncher:
    """The macOS layer: a Seatbelt profile around the child and a memory watchdog."""

    def os_layer(self) -> OsLayer:
        if _platform() != "darwin":
            return OsLayer(None, "", reason="Not macOS.")
        return OsLayer("seatbelt", "the macOS Seatbelt sandbox", {"profile": "deny-default"})

    def launch(
        self, limits: RuntimeLimits, script: Path, *, plugin_id: str | None = None
    ) -> tuple[ChildProcess, dict[str, Any]]:
        profile = seatbelt_profile(macos_read_paths(script))
        command = ["/usr/bin/sandbox-exec", "-p", profile, *_python_command(script)]
        child = PopenChild(_popen(command, dict(CHILD_FIXED_ENVIRONMENT)))
        watchdog = MemoryWatchdog(child, (limits.memory_mb + HOST_OVERHEAD_MB) * 1024 * 1024)
        watchdog.start()
        return child, {"platform": "darwin", "nice": CHILD_NICE}

    def verify(self, layers: Mapping[str, Any]) -> bool:
        return layers.get("platform") == "darwin" and layers.get("seatbelt") is True

    def before_call(self, child: ChildProcess, seconds: float) -> None:
        return None


def default_launcher(platform: str, host_dir: Path | None) -> Launcher:
    if platform == "win32":
        from beatneat.application.plugin_sandbox_windows import WindowsLauncher

        return WindowsLauncher(host_dir)
    if platform == "linux":
        return LinuxLauncher()
    if platform == "darwin":
        return MacLauncher()
    return PlainLauncher()


def default_host_dir() -> Path:
    from beatneat.config import AppPaths

    return AppPaths.from_platform().data_dir / "plugins" / "host"


# -- the driver ------------------------------------------------------------------------------


class _Deadline(Exception):
    pass


# The exchange this side has open with the child, which the reader holds the child to.
_IDLE: Final = "idle"
_CONTROL: Final = "control"
_CALL: Final = "call"
_ANSWER: Final = "answer"


class ChildDriver:
    """Runs one plugin's engine in a plugin-host child (a :class:`SessionDriver`)."""

    def __init__(
        self,
        launcher: Launcher,
        component: bytes,
        limits: RuntimeLimits,
        services: HostServices,
        *,
        script: Path = CHILD_SCRIPT,
        verify: bool = True,
        grace_seconds: float = GRACE_SECONDS,
        plugin_id: str | None = None,
        on_verified: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        self._grace = grace_seconds
        self._launcher = launcher
        self._component = component
        self._limits = limits
        self._services = services
        self._script = script
        self._verify = verify
        self._plugin_id = plugin_id
        self._on_verified = on_verified
        self._child: ChildProcess | None = None
        self._messages: queue.Queue[tuple[str, Any]] = queue.Queue(MAX_QUEUED_MESSAGES + 2)
        self._reader: threading.Thread | None = None
        self._lock = threading.Lock()
        self._state = _IDLE
        self._queued = 0
        self._queued_bytes = 0
        self._watchdog: threading.Timer | None = None
        self._expired = False
        self._violated = False
        self.broken = True
        self.layers: dict[str, Any] = {}

    # -- the reader and the watchdog --------------------------------------------------------

    def _accept(self, kind: int, payload: bytes) -> bool:
        """Whether the child may send this now (the reader holds the lock)."""

        if self._state == _CONTROL:
            if kind != wire.CONTROL:
                return False
            self._state = _IDLE
            return True
        if self._state == _CALL:
            if kind == wire.REQUEST:
                self._state = _ANSWER
                return True
            if kind == wire.RESULT:
                self._state = _IDLE
                return True
            if kind == wire.CONTROL:
                try:
                    operation = wire.control(payload, wire.FROM_CHILD_OPERATIONS)["op"]
                except wire.WireError:
                    return False
                if operation == "failed":
                    self._state = _IDLE
                    return True
                return bool(operation == "oversized_request")
        return False  # idle, or a request still waits for its answer: nothing may arrive

    def _read_loop(self, child: ChildProcess, messages: queue.Queue[tuple[str, Any]]) -> None:
        while True:
            try:
                message = wire.read(child.reader, FROM_CHILD)
            except (wire.WireError, OSError, ValueError):
                with self._lock:
                    self._violated = self._violated or child is self._child
                child.kill()
                self._post(messages, ("violation", None))
                return
            if message is None:
                self._post(messages, ("eof", None))
                return
            kind, payload = message
            with self._lock:
                if child is not self._child:
                    return
                accepted = self._accept(kind, payload)
                if accepted:
                    self._queued += 1
                    self._queued_bytes += len(payload)
                flooded = (
                    self._queued > MAX_QUEUED_MESSAGES or self._queued_bytes > MAX_QUEUED_BYTES
                )
                if not accepted or flooded:
                    self._violated = True
            if not accepted or flooded:
                child.kill()
                self._post(messages, ("violation", None))
                return
            self._post(messages, ("message", message))

    @staticmethod
    def _post(messages: queue.Queue[tuple[str, Any]], item: tuple[str, Any]) -> None:
        with contextlib.suppress(queue.Full):
            messages.put_nowait(item)

    def _arm(self, end: float) -> None:
        """The watchdog stops the child at ``end`` (monotonic: the batch's deadline), whatever
        this side is doing. The grace after it is only for the child's termination to be seen;
        nothing the child sends after ``end`` is accepted (:meth:`_in_time`)."""

        self._disarm()
        child = self._child
        if child is None:
            return
        timer = threading.Timer(max(0.0, end - time.monotonic()), self._expire, args=(child,))
        timer.daemon = True
        timer.name = "plugin-host-watchdog"
        self._watchdog = timer
        timer.start()

    def _disarm(self) -> None:
        timer, self._watchdog = self._watchdog, None
        if timer is not None:
            timer.cancel()

    def _expire(self, child: ChildProcess) -> None:
        with self._lock:
            if child is not self._child:
                return
            self._expired = True
        child.kill()

    # -- the child's life -------------------------------------------------------------------

    def _spawn(self, end: float) -> None:
        # The launcher only starts the prepared child (ProcessRuntime.prepare made its profile
        # and runtime folder before the batch's clock started), so the launch is short; a launch
        # that still ends past the deadline fails the batch as a timeout.
        try:
            child, config = self._launcher.launch(
                self._limits, self._script, plugin_id=self._plugin_id
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise EngineFailure("start", HOST_NOT_STARTED) from exc
        with self._lock:
            self._child = child
            self._state = _IDLE
            self._queued = self._queued_bytes = 0
            self._expired = self._violated = False
        self._messages = queue.Queue(MAX_QUEUED_MESSAGES + 2)
        self._reader = threading.Thread(
            target=self._read_loop,
            args=(child, self._messages),
            daemon=True,
            name="plugin-host-reader",
        )
        self._reader.start()
        self._arm(end)
        self._in_time(end)
        self._exchange(_CONTROL, {"op": "hello", "paths": wasmtime_paths(), "confine": config})
        document = self._reply(end, {"confined", "unconfined"})
        if document["op"] != "confined":
            self._stop()
            raise EngineFailure("start", UNCONFINED)
        self.layers = dict(document["layers"])
        if self._verify and not self._launcher.verify(self.layers):
            self._stop()
            raise EngineFailure("start", UNCONFINED)
        if self._verify and self._on_verified is not None:
            self._on_verified(self.layers)
        self._exchange(
            _CONTROL,
            {
                "op": "open",
                "batch_seconds": self._limits.batch_seconds,
                "memory_mb": self._limits.memory_mb,
                "seconds": max(0.0, end - time.monotonic()),
            },
        )
        self._send(wire.COMPONENT, self._component)
        document = self._reply(end, {"opened", "failed"})
        if document["op"] == "failed":
            failure = self._failure(document)
            self._stop()
            raise failure

    def _stop(self, until: float | None = None) -> None:
        """Stop the child: kill it, then wait for it and its reader only until ``until`` (one
        cutoff for the whole termination; the grace from now when none is given)."""

        self._disarm()
        cutoff = time.monotonic() + self._grace if until is None else until
        with self._lock:
            child, self._child = self._child, None
            self._state = _IDLE
        self.broken = True
        if child is None:
            return
        child.kill()
        child.wait(max(0.0, cutoff - time.monotonic()))
        child.release()
        if self._reader is not None:
            self._reader.join(timeout=max(0.0, cutoff - time.monotonic()))
            self._reader = None

    def _in_time(self, end: float) -> None:
        """What arrives after the deadline is never accepted: the child is stopped and the step
        fails as a timeout."""

        if time.monotonic() > end:
            self._stop()
            raise EngineFailure("timeout", engine.timeout_reason(self._limits.batch_seconds))

    # -- messages ---------------------------------------------------------------------------

    def _send(self, kind: int, payload: bytes) -> None:
        child = self._child
        if child is None:
            raise EngineFailure("crash", CRASHED)
        try:
            wire.write(child.writer, kind, payload)
        except (OSError, ValueError) as exc:
            raise self._ended() from exc

    def _exchange(self, state: str, document: Mapping[str, Any]) -> None:
        """Open an exchange (what the child may answer) and send its control message."""

        with self._lock:
            self._state = state
        self._send(wire.CONTROL, wire.json_bytes(document))

    def _next(self, end: float) -> tuple[int, bytes]:
        """The child's next message by ``end``; a timeout, a death or a broken protocol
        otherwise (the child is stopped)."""

        remaining = end - time.monotonic()
        try:
            if remaining <= 0:
                raise _Deadline
            try:
                what, value = self._messages.get(timeout=remaining)
            except queue.Empty as exc:
                raise _Deadline from exc
        except _Deadline as exc:
            child = self._child
            if child is not None and child.wait(0) is not None:
                raise self._ended() from exc  # it died just as the deadline passed
            self._stop()
            raise EngineFailure(
                "timeout", engine.timeout_reason(self._limits.batch_seconds)
            ) from exc
        if what == "message":
            kind, payload = value
            with self._lock:
                self._queued -= 1
                self._queued_bytes -= len(payload)
            return int(kind), bytes(payload)
        raise self._ended()

    def _reply(self, end: float, operations: set[str]) -> dict[str, Any]:
        """The control answer that closes the open exchange, one of ``operations``, by the
        deadline ``end`` (waiting into the grace only to see the child end)."""

        kind, payload = self._next(end + self._grace)
        self._in_time(end)
        try:
            if kind != wire.CONTROL:
                raise wire.WireError("Not a control message.")
            document = wire.control(payload, wire.FROM_CHILD_OPERATIONS)
            if document["op"] not in operations:
                raise wire.WireError("Not the answer this exchange expects.")
        except wire.WireError as exc:
            self._stop()
            raise EngineFailure("protocol", BROKE_PROTOCOL) from exc
        return document

    def _ended(self) -> EngineFailure:
        """Why the child is gone (it is stopped now): the watchdog, the protocol, the
        system's memory limit, an unwatched memory, or a crash."""

        child = self._child
        memory = unwatched = False
        if child is not None:
            child.wait(CLOSE_SECONDS)
            memory = child.memory_exhausted()
            unwatched = bool(getattr(child, "unwatched", False))
        with self._lock:
            expired, violated = self._expired, self._violated
        self._stop()
        if expired:
            return EngineFailure("timeout", engine.timeout_reason(self._limits.batch_seconds))
        if violated:
            return EngineFailure("protocol", BROKE_PROTOCOL)
        if memory:
            return EngineFailure("memory", engine.memory_reason(self._limits.memory_mb))
        if unwatched:
            return EngineFailure("crash", MEMORY_UNWATCHED)
        return EngineFailure("crash", CRASHED)

    def _failure(self, document: Mapping[str, Any]) -> EngineFailure:
        """The child's ``failed``, in the app's own words."""

        kind = str(document["kind"])
        known = engine.known_reasons(self._limits.batch_seconds, self._limits.memory_mb)
        reason = document["reason"]
        if reason not in known:
            reason = {
                "timeout": engine.timeout_reason(self._limits.batch_seconds),
                "memory": engine.memory_reason(self._limits.memory_mb),
                "start": engine.NOT_STARTED,
                "protocol": engine.OVERSIZED,
            }.get(kind, engine.TRAPPED)
        return EngineFailure(kind, str(reason))

    def _reported(self, document: Mapping[str, Any]) -> EngineFailure:
        """A failure the child reported: after a timeout or a memory failure the child goes,
        and the next batch starts a fresh one."""

        failure = self._failure(document)
        self.broken = True
        if failure.kind in ("timeout", "memory"):
            self._stop()
        return failure

    # -- the session driver -----------------------------------------------------------------

    def start(self, seconds: float | None = None) -> None:
        end = time.monotonic() + (self._limits.batch_seconds if seconds is None else seconds)
        try:
            if self._child is None:
                self._spawn(end)
            self._arm(end)
            self._exchange(_CONTROL, {"op": "start", "seconds": max(0.0, end - time.monotonic())})
            document = self._reply(end, {"started", "failed"})
        finally:
            self._disarm()
        if document["op"] == "failed":
            raise self._reported(document)
        self.broken = False

    def call(self, frame: str, seconds: float | None = None) -> str:
        limit = self._limits.batch_seconds if seconds is None else seconds
        end = time.monotonic() + limit
        child = self._child
        if child is None or self.broken:
            raise EngineFailure("start", engine.NOT_STARTED)
        self._launcher.before_call(child, limit)
        self._arm(end)
        try:
            self._exchange(_CALL, {"op": "call", "seconds": max(0.0, limit)})
            self._send(wire.FRAME, frame.encode("utf-8"))
            while True:
                kind, payload = self._next(end + self._grace)
                # The result, a request or a report: each only by the deadline.
                self._in_time(end)
                if kind == wire.RESULT:
                    return self._text(payload)
                if kind == wire.REQUEST:
                    answer = self._services.answer(self._text(payload))
                    self._in_time(end)  # an answer that took until the deadline is not sent
                    with self._lock:
                        self._state = _CALL
                    self._send(wire.ANSWER, answer.encode("utf-8"))
                    continue
                document = wire.control(payload, wire.FROM_CHILD_OPERATIONS)
                if document["op"] == "failed":
                    raise self._reported(document)
                note = getattr(self._services, "refuse_oversized", None)
                if callable(note):
                    note()
        except wire.WireError as exc:
            self._stop()
            raise EngineFailure("protocol", BROKE_PROTOCOL) from exc
        finally:
            self._disarm()

    def _text(self, payload: bytes) -> str:
        try:
            return wire.text(payload)
        except wire.WireError as exc:
            self._stop()
            raise EngineFailure("protocol", BROKE_PROTOCOL) from exc

    def close(self) -> None:
        """Ask the child to close, then stop it: the whole cleanup within one cutoff."""

        until = time.monotonic() + min(CLOSE_SECONDS, self._grace)
        child = self._child
        if child is not None:
            with self._lock:
                self._state = _IDLE
            with contextlib.suppress(OSError, ValueError):
                wire.write(child.writer, wire.CONTROL, wire.json_bytes({"op": "close"}))
            child.wait(max(0.0, until - time.monotonic()))
        self._stop(until)


# -- the runtime -----------------------------------------------------------------------------


class ProcessRuntime:
    """The plugin runtime: WebAssembly in a plugin-host child inside the system's sandbox."""

    def __init__(
        self,
        *,
        launcher: Launcher | None = None,
        platform: str | None = None,
        allow_single_layer: bool | None = None,
        host_dir: Path | None = None,
        script: Path = CHILD_SCRIPT,
        grace_seconds: float = GRACE_SECONDS,
    ) -> None:
        self._grace = grace_seconds
        self._platform = platform or sys.platform
        self._launcher = launcher
        self._host_dir = host_dir
        self._allow_single_layer = allow_single_layer
        self._script = script
        self._verified: dict[str, Any] | None = None
        self._verified_lock = threading.Lock()

    @property
    def launcher(self) -> Launcher:
        if self._launcher is None:
            self._launcher = default_launcher(self._platform, self._host_dir)
        return self._launcher

    def _single_layer_allowed(self) -> bool:
        if self._allow_single_layer is not None:
            return self._allow_single_layer
        return self._platform in SINGLE_LAYER_PLATFORMS

    def os_layer(self) -> OsLayer:
        return self.launcher.os_layer()

    def _record_verified(self, name: str | None) -> Callable[[Mapping[str, Any]], None]:
        def record(layers: Mapping[str, Any]) -> None:
            with self._verified_lock:
                self._verified = {"os": name, "layers": dict(layers)}

        return record

    def availability(self) -> RuntimeAvailability:
        if getattr(sys, "frozen", False):
            return RuntimeAvailability(
                False, FROZEN_BUILD, {"wasm": False, "os": None, "missing": ["process"]}
            )
        version = wasmtime_version() if wasmtime_paths() else None
        if version is None:
            return RuntimeAvailability(
                False, EXTRA_MISSING, {"wasm": False, "os": None, "missing": ["wasm", "os"]}
            )
        layer = self.os_layer()
        with self._verified_lock:
            verified = dict(self._verified) if self._verified else None
        missing: list[str] = [] if layer.name else ["os"]
        missing += [str(item) for item in layer.detail.get("missing", [])]
        layers: dict[str, Any] = {
            "wasm": True,
            "wasmtime": version,
            "process": True,
            "os": layer.name,
            "os_full": bool(layer.name) and layer.full,
            "os_detail": dict(layer.detail),
            "missing": missing,
            # The layer this system offers is a candidate until a child here confirmed it.
            "enforcement": (
                "verified"
                if verified is not None and layer.name and verified.get("os") == layer.name
                else "candidate"
            ),
        }
        if layer.name:
            reason = f"Plugins run in WebAssembly inside {layer.description}."
            if not layer.full and layer.reason:
                reason = layer.reason
            return RuntimeAvailability(True, reason, layers)
        if self._single_layer_allowed():
            return RuntimeAvailability(True, layer.reason or SINGLE_LAYER_NOTICE, layers)
        return RuntimeAvailability(False, layer.reason or WINDOWS_NEEDS_BOTH, layers)

    def prepare(self, plugin: RuntimePlugin) -> None:
        """This computer's one-time setup for ``plugin`` (on Windows its AppContainer profile
        and the runtime folder), done before a batch's clock starts."""

        prepare = getattr(self.launcher, "prepare", None)
        if callable(prepare) and self.os_layer().name:
            try:
                prepare(plugin_id=plugin.id)
            except OSError as exc:
                raise PluginRuntimeUnavailable(UNCONFINED) from exc

    def forget_all(self) -> None:
        """The plugin sandbox was removed: the launcher makes every profile and the runtime
        folder again at the next start."""

        forget_all = getattr(self.launcher, "forget_all", None)
        if callable(forget_all):
            forget_all()

    def forget(self, plugin_id: str) -> bool:
        """``plugin_id`` was removed: its own sandbox profile goes too (Windows: its
        AppContainer profile). Whether one was removed; never raises."""

        forget = getattr(self.launcher, "forget", None)
        if not callable(forget):
            return False
        try:
            return bool(forget(plugin_id))
        except OSError:
            return False

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> PluginSession:
        availability = self.availability()
        if not availability.available:
            raise PluginRuntimeUnavailable(availability.reason)
        layer_name = availability.layers.get("os")
        if plugin.require_os_layer and not availability.layers.get("os_full"):
            raise PluginRuntimeUnavailable(OS_LAYER_REQUIRED)
        if deadline is None:
            self.prepare(plugin)
        component = read_component(plugin)
        launcher = self.launcher if layer_name else PlainLauncher()
        driver = ChildDriver(
            launcher,
            component,
            limits,
            services,
            script=self._script,
            grace_seconds=self._grace,
            plugin_id=plugin.id,
            on_verified=self._record_verified(layer_name) if layer_name else None,
        )
        return FrameSession(driver, plugin, limits, services=services, deadline=deadline)


def isolation_note(platform: str | None = None) -> str:
    """What Settings says about the layers around a plugin here (no file or database is read:
    Linux asks the kernel with two system calls)."""

    platform = platform or sys.platform
    if platform == "win32":
        return (
            "Each plugin runs in WebAssembly inside a Windows AppContainer of its own and a job; "
            "a plugin whose sandbox cannot be confirmed never starts."
        )
    if platform == "darwin":
        return (
            "Each plugin runs in WebAssembly inside the macOS Seatbelt sandbox, with its memory "
            "watched; a plugin whose sandbox cannot be confirmed never starts."
        )
    if platform == "linux":
        layer = linux_layer(_linux_probe())
        if layer.name and layer.full:
            return "Each plugin runs in WebAssembly inside Landlock and seccomp."
        if layer.name:
            return (
                "Each plugin runs in WebAssembly inside Landlock and seccomp; this kernel's "
                "Landlock does not control truncating files, so the second layer is weaker."
            )
    return SINGLE_LAYER_NOTICE


def isolation(availability: RuntimeAvailability) -> dict[str, Any]:
    """The isolation this computer gives plugins, for ``system.capabilities``: the layer it
    offers (``os``, a candidate) and whether a child here confirmed it (``enforcement``)."""

    layers = availability.layers
    return {
        "wasm": bool(layers.get("wasm")),
        "os": layers.get("os"),
        "os_full": bool(layers.get("os_full")),
        "enforcement": layers.get("enforcement", "candidate"),
        "missing": list(layers.get("missing", [])),
    }


__all__ = [
    "CHILD_FIXED_ENVIRONMENT",
    "CHILD_SCRIPT",
    "COMPILE_THREADS",
    "CRASHED",
    "FROZEN_BUILD",
    "HOST_NOT_STARTED",
    "HOST_OVERHEAD_MB",
    "MAX_QUEUED_BYTES",
    "MAX_QUEUED_MESSAGES",
    "MEMORY_UNWATCHED",
    "PARTIAL_LANDLOCK",
    "UNCONFINED",
    "ChildDriver",
    "ChildProcess",
    "Launcher",
    "LinuxLauncher",
    "MacLauncher",
    "MemoryWatchdog",
    "OsLayer",
    "PlainLauncher",
    "PopenChild",
    "ProcessRuntime",
    "default_launcher",
    "isolation",
    "isolation_note",
    "linux_layer",
    "linux_read_paths",
    "macos_footprint",
    "seatbelt_profile",
]
