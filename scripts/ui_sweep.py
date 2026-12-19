"""UI sweep: drive the desktop's read-only functions in-process and record what goes wrong.

A developer tool (never imported by the application). It starts the desktop inside this
process, on a sandbox only, and a sweep thread posts one step at a time to the GUI thread:
every workspace, its tabs and subviews, search and filter boxes (including no-match queries),
column sorting, row selection and rapid re-selection, scrolling long tables end to end, hover
cards, the Why this proposal panel, context and More menus (opened and closed without choosing
anything), read-only dialogs (opened, checked and cancelled), keyboard navigation and read-only
tools. Per step it records:

* the action, its synchronous time on the GUI thread and every GUI stall that follows (a 10 ms
  heartbeat QTimer; a watchdog samples the GUI thread's stack while the heartbeat is late by
  more than ``--stall-ms``, default 100 ms);
* whether the expected result appeared within the step's time limit (a page shown, a model's
  row count, a label's text, a dialog or menu that opened);
* every error: ``sys.excepthook`` and ``threading.excepthook``, Qt warnings and criticals
  (``qInstallMessageHandler``), any dialog that opens unexpectedly (its text is captured, then it
  is closed without choosing a button), error-level events of the app's log, and every refusal
  of the safety guards below.

**Safety.** The sweep never chooses an action that writes songs, deletes tracks or writes Plex:
the steps come from a whitelist of safe actions per page, and everything else a page offers is
listed under "not tested" in the summary. Behind the whitelist, guards refuse and record:

* file writes, moves, deletions and the recycle bin outside the sandbox and the run folder;
* Plex commands, HTTP methods other than GET/HEAD, Plex refresh URLs, and connections to the
  production API server (127.0.0.1:8765); in the synthetic sandbox every non-loopback
  connection;
* "Take over writing", opening URLs or folders outside the process, playback, keyring writes,
  and external programs that would write files.

Environments (never the live database, the running API server or the user's open desktop):

* ``--env prod-copy --sandbox DIR``: a copy of a production database at
  ``DIR\\localappdata\\DanTheRealMan\\MP3 Cleaner\\v0\\inventory.sqlite3``. The sweep starts a
  helper process that holds the copy's writer lease (kind ``automation API server``), so the
  desktop starts read-only as production does; the application folders, TEMP and TMP point into
  the sandbox. Steps marked as database writes never run here.
* ``--env uat --root DIR``: a synthetic sandbox made by ``beatneat seed-uat``. With
  ``--db-writes`` the database-only steps run too (a Settings save, Approve without Apply, Keep
  as is, Keep unresolved, field locks, the theme switch); song writes and deletions never run.

Window and splitter drags (0.8.36): ``--pages drags`` (never part of a full sweep) drags the
window's borders and each shown splitter on every page and times each step until the window is
painted (``drags.jsonl`` and a table in the summary); ``--hidden-windows`` runs on the Windows
platform with real fonts, never shown on screen; ``--drag-sizes`` and ``--drag-pages`` narrow it.

``--fresh-state`` (0.8.61) deletes the sandbox database's remembered interface state (its ``ui-*``
settings rows) first, so a run never opens Library in the view an earlier run left.

Output (``--out RUN``): ``steps.jsonl``, ``stalls.jsonl``, ``errors.jsonl``, ``inventory.json``
(every control of every page, with the not-tested classification) and ``summary.md``.
``--summarize RUN`` writes the summary again from a run folder.

Usage::

    .venv\\Scripts\\python.exe -I scripts\\ui_sweep.py --env uat --root C:\\...\\mp3-cleaner-uat-x
        --out C:\\...\\sweep\\uat-1 [--db-writes] [--pages home,review] [--quick] [--visible]
    .venv\\Scripts\\python.exe -I scripts\\ui_sweep.py --env prod-copy --sandbox C:\\...\\t0834
        --out C:\\...\\sweep\\prod-1 [--quick]
    .venv\\Scripts\\python.exe -I scripts\\ui_sweep.py --env prod-copy --sandbox C:\\...\\t0836
        --out C:\\...\\sweep\\drags-1 --pages drags --hidden-windows [--drag-sizes 1920x1080]
"""

from __future__ import annotations

import argparse
import builtins
import collections
import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PROCESS_STARTED = time.perf_counter()
APP_AUTHOR = "DanTheRealMan"
APP_NAME = "MP3 Cleaner"
PRODUCTION_API_PORT = 8765
NO_MATCH_QUERY = "zqxj-no-match-0834"
SWEEP_VERSION = 1


# --------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--env", choices=("prod-copy", "uat"))
    parser.add_argument("--sandbox", type=Path, help="prod-copy: the sandbox folder")
    parser.add_argument("--root", type=Path, help="uat: the seed-uat root")
    parser.add_argument("--out", type=Path, help="the run folder")
    parser.add_argument("--pages", default="", help="comma-separated pages (default: all)")
    parser.add_argument(
        "--only", default="", help="run only the steps whose function matches this regex"
    )
    parser.add_argument("--quick", action="store_true", help="fewer rows, pages and repeats")
    parser.add_argument("--db-writes", action="store_true", help="uat: database-only steps")
    parser.add_argument(
        "--writes",
        action="store_true",
        help="uat: also the file writes (each checked on disk and in the database, then undone)",
    )
    parser.add_argument("--visible", action="store_true", help="show the window on screen")
    parser.add_argument(
        "--hidden-windows",
        action="store_true",
        help="the Windows platform with real fonts, never shown on screen (0.8.36)",
    )
    parser.add_argument("--drag-sizes", default="", help="drags: window sizes (1366x768,...)")
    parser.add_argument("--drag-pages", default="", help="drags: pages (default: every page)")
    parser.add_argument("--drag-profile", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--inventory-only", action="store_true", help="open pages, list controls")
    parser.add_argument("--captures", action="store_true", help="save a PNG of each page")
    parser.add_argument(
        "--heavy",
        action="store_true",
        help="prod-copy: also run what reads the whole library (Compare copies, full audits)",
    )
    parser.add_argument("--settle", type=float, default=None, help="seconds before the steps")
    parser.add_argument(
        "--fresh-state",
        action="store_true",
        help="forget the interface state the sandbox kept from earlier runs (0.8.61)",
    )
    parser.add_argument("--stall-ms", type=float, default=100.0)
    parser.add_argument("--step-timeout", type=float, default=None, help="override every limit")
    parser.add_argument("--summarize", type=Path, help="write summary.md again for a run")
    parser.add_argument("--hold-lease", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.summarize or args.hold_lease:
        return args
    if args.env is None or args.out is None:
        parser.error("--env and --out are required")
    if args.env == "prod-copy" and args.sandbox is None:
        parser.error("--env prod-copy needs --sandbox")
    if args.env == "uat" and args.root is None:
        parser.error("--env uat needs --root")
    if args.env == "prod-copy" and (args.db_writes or args.writes):
        parser.error("--db-writes and --writes run only in the synthetic sandbox (--env uat)")
    if args.writes:
        args.db_writes = True
    return args


# --------------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------------


class Output:
    """The run folder's JSON-lines files (thread-safe)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, name: str, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock, _REAL_OPEN(self.folder / name, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


_REAL_OPEN = builtins.open


# --------------------------------------------------------------------------------------------
# State shared by the recorder, the error capture and the steps
# --------------------------------------------------------------------------------------------


@dataclass
class Current:
    step_id: int = 0
    label: str = "start-up"
    page: str = "start-up"


class Recorder:
    """Errors and stalls, attributed to the step running when they happened."""

    def __init__(self, output: Output, stall_ms: float) -> None:
        self.output = output
        self.stall_s = stall_ms / 1000.0
        self.current = Current()
        self._lock = threading.Lock()
        self.errors: list[dict[str, Any]] = []
        self.stalls: list[dict[str, Any]] = []
        self.last_beat = time.perf_counter()
        self.heartbeat_installed = threading.Event()
        # 0.8.35: the watchdog's state, so a step waits for a stall that is still running (or
        # that ended but is not recorded yet) before it writes its line (part SB found steps'
        # max_stall_ms missing the stalls of their settle).
        self.in_stall = False
        self.stall_started = 0.0
        self.watchdog_tick = 0

    def wait_quiet(self, limit: float = 30.0) -> float:
        """Wait until no stall is running and the watchdog has looked twice since; return the
        milliseconds of a stall still running when ``limit`` ran out (0 when quiet)."""

        deadline = time.perf_counter() + limit
        while time.perf_counter() < deadline:
            tick = self.watchdog_tick
            if not self.in_stall:
                # Two more watchdog passes: a stall that just ended is recorded by then.
                while self.watchdog_tick < tick + 2 and time.perf_counter() < deadline:
                    time.sleep(0.01)
                if not self.in_stall:
                    return 0.0
            time.sleep(0.02)
        return (time.perf_counter() - self.stall_started) * 1000 if self.in_stall else 0.0

    def error(self, kind: str, message: str, **details: Any) -> None:
        record = {
            "at": _now(),
            "step": self.current.step_id,
            "page": self.current.page,
            "label": self.current.label,
            "kind": kind,
            "message": message[:4000],
            **details,
        }
        with self._lock:
            self.errors.append(record)
        self.output.write("errors.jsonl", record)

    def stall(self, record: dict[str, Any]) -> None:
        with self._lock:
            self.stalls.append(record)
        self.output.write("stalls.jsonl", record)

    def errors_for(self, step_id: int) -> list[dict[str, Any]]:
        with self._lock:
            return [e for e in self.errors if e["step"] == step_id]

    def stalls_for(self, step_id: int) -> list[dict[str, Any]]:
        with self._lock:
            return [s for s in self.stalls if s["step"] == step_id]


RECORDER: Recorder | None = None


def _record_error(kind: str, message: str, **details: Any) -> None:
    if RECORDER is not None:
        RECORDER.error(kind, message, **details)


# --------------------------------------------------------------------------------------------
# The sandbox (environment and paths, before anything of the application is imported)
# --------------------------------------------------------------------------------------------


@dataclass
class Sandbox:
    env: str
    root: Path
    database: Path
    allowed_write_roots: list[str] = field(default_factory=list)
    log_path: Path | None = None
    paths: Any = None  # beatneat.config.AppPaths


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _inside(path: str | os.PathLike[str], roots: Iterable[str]) -> bool:
    candidate = _norm(path)
    return any(
        candidate == root or candidate.startswith(root.rstrip("\\/") + os.sep) for root in roots
    )


def _real_local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))


def _redirect_platform_folders(base: Path) -> None:
    """Point LOCALAPPDATA, APPDATA, TEMP and TMP, and platformdirs, into ``base``."""

    local = base / "localappdata"
    roaming = base / "roaming"
    programdata = base / "programdata"
    temp = base / "temp"
    for folder in (local, roaming, programdata, temp):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ["APPDATA"] = str(roaming)
    os.environ["TEMP"] = os.environ["TMP"] = str(temp)
    # 0.8.64: platformdirs' own overrides as well, so the lease holder and any other child
    # process stays in ``base`` too (on Windows platformdirs asks the shell, not LOCALAPPDATA).
    for name, folder in (
        ("LOCAL_APPDATA", local),
        ("APPDATA", roaming),
        ("COMMON_APPDATA", programdata),
        ("PERSONAL", base / "documents"),
    ):
        os.environ[f"WIN_PD_OVERRIDE_{name}"] = str(folder)
    import tempfile

    tempfile.tempdir = None
    import platformdirs.windows as platform_windows

    folders = {
        "CSIDL_LOCAL_APPDATA": str(local),
        "CSIDL_APPDATA": str(roaming),
        "CSIDL_COMMON_APPDATA": str(programdata),
    }

    def sandbox_folder(csidl_name: str) -> str:
        if csidl_name in folders:
            return folders[csidl_name]
        raise RuntimeError(f"refused by the UI sweep: platform folder {csidl_name}")

    platform_windows.get_win_folder = sandbox_folder  # type: ignore[assignment]


def _prepare_sandbox(args: argparse.Namespace) -> Sandbox:
    real_database = _norm(
        _real_local_appdata() / APP_AUTHOR / APP_NAME / "v0" / "inventory.sqlite3"
    )
    real_app_folder = _norm(_real_local_appdata() / APP_AUTHOR)
    out = _norm(args.out)
    if args.env == "prod-copy":
        root = Path(args.sandbox).absolute()
        if _inside(root, [real_app_folder]):
            raise SystemExit("refused: the sandbox is inside the real application folder")
        _redirect_platform_folders(root)
        from beatneat.config import AppPaths

        paths = AppPaths.from_platform()
        for folder in (paths.data_dir, paths.cache_dir, paths.log_dir, paths.database_path):
            if not _inside(folder, [_norm(root)]):
                raise SystemExit(f"refused: {folder} is outside the sandbox")
        database = paths.database_path
    else:
        root = Path(args.root).absolute()
        if not root.name.startswith("mp3-cleaner-uat-"):
            raise SystemExit("refused: a synthetic sandbox root starts with mp3-cleaner-uat-")
        _redirect_platform_folders(root / "sweep-profile")
        from beatneat.application.uat_seed import load_synthetic_uat

        paths = load_synthetic_uat(root)
        database = paths.database_path
    if _norm(database) == real_database or not database.is_file():
        raise SystemExit(f"refused: {database} is not a sandbox database")
    if getattr(args, "fresh_state", False):
        forget_interface_state(database)
    sandbox = Sandbox(env=args.env, root=root, database=database, paths=paths)
    sandbox.allowed_write_roots = [_norm(root), out, _norm(sys.prefix)]
    src = Path(__file__).resolve().parents[1] / "src"
    sandbox.allowed_write_roots.append(_norm(src))
    sandbox.log_path = paths.log_dir / "beatneat.jsonl"
    return sandbox


def forget_interface_state(database: Path) -> int:
    """``--fresh-state`` (0.8.61): delete the sandbox database's remembered interface state
    (its ``ui-*`` settings rows: the Library view, column widths, Home's folds, the tour), so
    every run starts from the same window; returns how many rows were deleted."""

    import sqlite3

    connection = sqlite3.connect(database)
    try:
        with connection:
            cursor = connection.execute("DELETE FROM app_settings WHERE key LIKE 'ui-%'")
        return cursor.rowcount
    finally:
        connection.close()


# The only place a write run may act (0.8.35): the synthetic sandboxes' parent folder.
WRITE_SANDBOX_PARENT = Path(r"C:\Temp\mp3-cleaner-test-temp")


def _scale_module() -> Any:
    """``scripts/seed_scale_sandbox.py`` (its path guard), loaded beside this script."""

    import importlib.util

    path = Path(__file__).resolve().with_name("seed_scale_sandbox.py")
    spec = importlib.util.spec_from_file_location("seed_scale_sandbox", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("seed_scale_sandbox", module)
    spec.loader.exec_module(module)
    return module


def check_write_sandbox(sandbox: Sandbox, parent: Path = WRITE_SANDBOX_PARENT) -> dict[str, Any]:
    """Refuse a write run unless the sandbox, its recovery folder and every path its database
    stores are inside the sandbox root, which is inside ``parent`` (0.8.35).

    Returns what was checked (written to ``steps.jsonl``); raises ``SystemExit`` otherwise.
    """

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.settings_repository import UserSettingsRepository

    root = _norm(sandbox.root)
    if not _inside(root, [_norm(parent)]) or root == _norm(parent):
        raise SystemExit(f"refused: a write run's sandbox must be inside {parent}")
    engine = create_database(sandbox.database)
    try:
        with create_session_factory(engine)() as session:
            settings = UserSettingsRepository(session).load()
    finally:
        engine.dispose()
    recovery = settings.backup_directory
    if not recovery or not _inside(recovery, [root]):
        raise SystemExit(f"refused: the recovery folder {recovery!r} is not inside the sandbox")
    guard = _scale_module().scan_sandbox_paths(sandbox.database, sandbox.root)
    if guard["outside"]:
        raise SystemExit(
            "refused: the sandbox database stores paths outside the sandbox: "
            + json.dumps(guard["outside"][:5])
        )
    return {
        "root": str(sandbox.root),
        "recovery_folder": recovery,
        "paths_checked": guard["paths_checked"],
        "columns_checked": len(guard["columns"]),
    }


def enable_offline_providers(sandbox: Sandbox) -> dict[str, Any]:
    """A write run's sandbox turns its online providers on (0.8.35): every provider is an
    offline double here (``install_offline_doubles``), and Identify, Process to approval and
    Research start only with the providers switched on. The AcoustID credential reference is a
    name the doubles never look up."""

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.settings_repository import UserSettingsRepository

    engine = create_database(sandbox.database)
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            repository = UserSettingsRepository(session)
            settings = repository.load()
            changes = {
                "online_lookup_enabled": True,
                "acoustid_enabled": True,
                "musicbrainz_enabled": True,
                "acoustid_credential_ref": settings.acoustid_credential_ref
                or "keyring:ui-sweep-offline-double",
            }
            repository.save(type(settings).model_validate({**settings.model_dump(), **changes}))
    finally:
        engine.dispose()
    return changes


# --------------------------------------------------------------------------------------------
# The writer-lease helper (prod-copy): another process holds the copy's lease
# --------------------------------------------------------------------------------------------


def _hold_lease(database: Path) -> int:
    """Hold ``database``'s writer lease until stdin closes (the sweep ended or died)."""

    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease

    engine = create_database(database)
    lease = WriterLease(engine, kind="automation API server")
    held = lease.start()
    print(f"lease held={held} holder={lease.holder} other={lease.other_holder}", flush=True)
    stop = threading.Event()

    def watch_stdin() -> None:
        with contextlib.suppress(Exception):
            sys.stdin.read()
        stop.set()

    threading.Thread(target=watch_stdin, name="lease-stdin", daemon=True).start()
    try:
        while not stop.wait(5):
            if not lease.held:
                lease.acquire()
    finally:
        lease.stop()
        engine.dispose()
    return 0


def _start_lease_holder(sandbox: Sandbox, output: Output) -> subprocess.Popen[str]:
    process = subprocess.Popen(
        [sys.executable, "-I", os.path.abspath(__file__), "--hold-lease", str(sandbox.database)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert process.stdout is not None
    started = time.monotonic()
    line = ""
    while time.monotonic() - started < 300:
        line = process.stdout.readline()
        if not line:
            break
        if line.startswith("lease held="):
            break
    output.write("steps.jsonl", {"event": "lease_holder", "at": _now(), "line": line.strip()})
    if not line.startswith("lease held=True"):
        process.kill()
        raise SystemExit(f"refused: the lease helper did not take the lease ({line.strip()!r})")
    return process


# --------------------------------------------------------------------------------------------
# Safety guards (installed before the application starts)
# --------------------------------------------------------------------------------------------


class Refused(PermissionError):
    pass


_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_PLEX_WRITE_PATH = re.compile(
    r"/refresh|/scrobble|/unscrobble|/:/rate|/:/timeline|/butler|/unmatch"
)
_WRITING_PROGRAMS = {"ffmpeg", "lame", "flac", "metaflac", "mp3gain", "sox", "opusenc", "oggenc"}


class Guards:
    """Refuse and record anything that could change the library, Plex or production."""

    def __init__(self, sandbox: Sandbox, writes: bool = False) -> None:
        self.sandbox = sandbox
        self.writes = writes
        self.roots = list(sandbox.allowed_write_roots)
        # The synthetic sandbox's songs and its backup folder: never written, even there (a
        # write run, 0.8.35, writes them: the sandbox's songs and its own recovery folder).
        self.denied = (
            [_norm(sandbox.root / "media"), _norm(sandbox.root / "backups")]
            if sandbox.env == "uat" and not writes
            else []
        )
        self.refusals = 0

    def refuse(self, what: str, detail: str) -> Refused:
        self.refusals += 1
        stack = "".join(traceback.format_stack(limit=14)[:-2])
        _record_error("guard_refused", f"{what}: {detail}", stack=stack[-3000:])
        return Refused(f"refused by the UI sweep: {what} ({detail})")

    def check_path(self, what: str, path: Any) -> None:
        if isinstance(path, int):
            return
        try:
            target = os.fspath(path)
        except TypeError:
            return
        if isinstance(target, bytes):
            target = target.decode(errors="replace")
        if not _inside(target, self.roots) or _inside(target, self.denied):
            raise self.refuse(what, target)

    def install(self) -> None:
        self._install_files()
        self._install_network()
        self._install_processes()

    # -- files -------------------------------------------------------------------------------

    def _install_files(self) -> None:
        guards = self
        real_open = builtins.open

        def guarded_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            if isinstance(mode, str) and any(flag in mode for flag in "wax+"):
                guards.check_path("file write", file)
            return real_open(file, mode, *args, **kwargs)

        builtins.open = guarded_open
        io.open = guarded_open  # type: ignore[assignment]
        real_os_open = os.open

        def guarded_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            if flags & _WRITE_FLAGS:
                guards.check_path("file write (os.open)", path)
            return real_os_open(path, flags, *args, **kwargs)

        os.open = guarded_os_open  # type: ignore[assignment]

        def wrap_one(module: Any, name: str, what: str) -> None:
            real = getattr(module, name)

            def guarded(path: Any, *args: Any, **kwargs: Any) -> Any:
                guards.check_path(what, path)
                return real(path, *args, **kwargs)

            setattr(module, name, guarded)

        def wrap_two(module: Any, name: str, what: str) -> None:
            real = getattr(module, name)

            def guarded(source: Any, target: Any, *args: Any, **kwargs: Any) -> Any:
                guards.check_path(what + " (source)", source)
                guards.check_path(what + " (target)", target)
                return real(source, target, *args, **kwargs)

            setattr(module, name, guarded)

        for name in ("remove", "unlink", "rmdir", "mkdir", "makedirs", "utime", "truncate"):
            wrap_one(os, name, f"os.{name}")
        for name in ("rename", "replace", "link", "symlink"):
            wrap_two(os, name, f"os.{name}")
        wrap_one(shutil, "rmtree", "shutil.rmtree")
        for name in ("move", "copy", "copy2", "copyfile", "copytree"):
            wrap_two(shutil, name, f"shutil.{name}")

        def refused_recycle(path: Any, *_args: Any, **_kwargs: Any) -> None:
            raise guards.refuse("recycle bin", str(path))

        with contextlib.suppress(ImportError):
            import send2trash

            send2trash.send2trash = refused_recycle
        for module_name in (
            "beatneat.application.backup_retention",
            "beatneat.application.duplicate_recycle",
            "beatneat.application.folder_art",
        ):
            with contextlib.suppress(ImportError):
                module = __import__(module_name, fromlist=["send2trash"])
                if hasattr(module, "send2trash"):
                    module.send2trash = refused_recycle
        if self.writes:
            self._route_removals_to_recovery()

    def _route_removals_to_recovery(self) -> None:
        """A write run's removals go to the sandbox's own recovery folder, never the Windows
        Recycle Bin: the sandbox's files count as network files, so removals take the managed
        recovery branch production's network library takes (0.8.35)."""

        sandbox_root = [_norm(self.sandbox.root)]
        from beatneat.application import duplicate_recycle

        real = duplicate_recycle.is_network_path

        def sandbox_counts_as_network(path: Any) -> bool:
            return _inside(os.fspath(path), sandbox_root) or bool(real(path))

        # Every module that binds the function at import (the others import it when called).
        for module_name in (
            "beatneat.application.duplicate_recycle",
            "beatneat.application.backup_retention",
            "beatneat.application.folder_art",
            "beatneat.automation.service",
            "beatneat.ui.free_recovery_space",
            "beatneat.ui.look_alikes_controller",
        ):
            with contextlib.suppress(ImportError):
                module = __import__(module_name, fromlist=["is_network_path"])
                if hasattr(module, "is_network_path"):
                    module.is_network_path = sandbox_counts_as_network

    # -- network -----------------------------------------------------------------------------

    def _install_network(self) -> None:
        guards = self
        offline = self.sandbox.env == "uat"
        real_connect = socket.socket.connect

        def guarded_connect(sock: socket.socket, address: Any) -> Any:
            if isinstance(address, tuple) and len(address) >= 2:
                host, port = str(address[0]), int(address[1])
                if port == PRODUCTION_API_PORT:
                    raise guards.refuse("connection to the production API server", f"{host}:{port}")
                if offline and host not in ("127.0.0.1", "::1", "localhost"):
                    raise guards.refuse("network connection (synthetic sandbox)", f"{host}:{port}")
            return real_connect(sock, address)

        socket.socket.connect = guarded_connect  # type: ignore[method-assign]
        import http.client

        real_request = http.client.HTTPConnection.request

        def guarded_request(
            connection: http.client.HTTPConnection, method: str, url: str, *args: Any, **kw: Any
        ) -> Any:
            target = f"{connection.host}:{connection.port}{url}"
            if method.upper() not in ("GET", "HEAD"):
                raise guards.refuse(f"HTTP {method}", target[:300])
            if _PLEX_WRITE_PATH.search(url.split("?", 1)[0]):
                raise guards.refuse("Plex refresh or state change", target[:300])
            return real_request(connection, method, url, *args, **kw)

        http.client.HTTPConnection.request = guarded_request  # type: ignore[method-assign]
        with contextlib.suppress(ImportError):
            from beatneat.application import plex_integration

            def refused_command(_client: Any, method: str, path: str, *_a: Any, **_k: Any) -> None:
                raise guards.refuse("Plex command", f"{method} {path[:200]}")

            plex_integration.PlexClient._command = refused_command  # type: ignore[method-assign]
        with contextlib.suppress(ImportError):
            import keyring

            def refused_keyring(*_args: Any, **_kwargs: Any) -> None:
                raise guards.refuse("keyring write", "credential store")

            keyring.set_password = refused_keyring
            keyring.delete_password = refused_keyring
            from beatneat.providers.credential_entries import copy_earlier_entries

            copy_earlier_entries(False)  # a key of an earlier version is read, not copied

    # -- processes, URLs, playback, take-over ------------------------------------------------

    def _install_processes(self) -> None:
        guards = self
        real_popen_init = subprocess.Popen.__init__

        def guarded_popen_init(popen: Any, args: Any, *rest: Any, **kwargs: Any) -> None:
            parts = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args or [])
            program = Path(os.fspath(parts[0]) if parts else "").stem.lower() if parts else ""
            if program in _WRITING_PROGRAMS:
                tail = [os.fspath(p) if not isinstance(p, str) else p for p in parts[1:]]
                outputs = [p for p in tail[-2:] if p not in ("-", "pipe:", "pipe:1", "NUL")]
                writes = any(Path(p).suffix for p in outputs if not p.startswith("-"))
                if writes and not all(_inside(p, guards.roots) for p in outputs if Path(p).suffix):
                    raise guards.refuse("external program writing a file", " ".join(tail)[:300])
            _record_error("subprocess", f"{program}: {' '.join(map(str, parts[1:4]))[:200]}")
            real_popen_init(popen, args, *rest, **kwargs)

        subprocess.Popen.__init__ = guarded_popen_init  # type: ignore[method-assign]

    def install_qt(self) -> None:
        """The guards that need PySide6 and the application's UI modules."""

        guards = self
        from PySide6.QtGui import QDesktopServices

        def refused_open_url(url: Any) -> bool:
            _record_error("external_open_refused", str(url.toString())[:300])
            return True

        QDesktopServices.openUrl = staticmethod(refused_open_url)  # type: ignore[assignment]
        from beatneat.ui import main_window, writer_lease_controller

        def refused_take_over(*_args: Any, **_kwargs: Any) -> None:
            guards.refuse("Take over writing", "the sweep never takes the writer lease")

        writer_lease_controller.WriterLeaseController.take_over_writing = refused_take_over  # type: ignore[method-assign]
        main_window.MainWindow.take_over_writing = refused_take_over  # type: ignore[method-assign]
        with contextlib.suppress(ImportError):
            from PySide6.QtMultimedia import QMediaPlayer

            def refused_play(*_args: Any, **_kwargs: Any) -> None:
                _record_error("playback_refused", "QMediaPlayer.play")

            QMediaPlayer.play = refused_play  # type: ignore[method-assign]


# --------------------------------------------------------------------------------------------
# Offline provider doubles (synthetic sandbox): Identify, Research, Deep research, covers
# --------------------------------------------------------------------------------------------

# What the offline transport answers each provider: a valid empty result, so a research or a
# cover search runs its real code and ends with "no match" (0.8.35).
_OFFLINE_ANSWERS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("acoustid", {"status": "ok", "results": []}),
    ("musicbrainz", {"recordings": [], "releases": [], "release-groups": [], "count": 0}),
    ("wikidata", {"results": {"bindings": []}}),
    ("itunes", {"resultCount": 0, "results": []}),
    ("apple", {"resultCount": 0, "results": []}),
    ("deezer", {"data": [], "total": 0}),
    ("discogs", {"results": [], "pagination": {"items": 0, "page": 1, "pages": 1}}),
)


class OfflineIdentity:
    """AcoustID and MusicBrainz doubles that answer from the sandbox database: a fingerprint's
    recording is its track's own tags, tidied (title case, no "(radio edit)"), on its album."""

    def __init__(self, database: Path) -> None:
        self.database = database
        self.recordings: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def _track(self, fingerprint: str) -> dict[str, Any] | None:
        import hashlib
        import sqlite3

        digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
        connection = sqlite3.connect(f"file:{self.database}?mode=ro", uri=True, timeout=30)
        try:
            row = connection.execute(
                "SELECT i.title, i.artist, i.album, i.album_artist, i.date, i.duration_seconds "
                "FROM inventory_records i JOIN fingerprints f ON f.id = i.current_fingerprint_id "
                "WHERE f.fingerprint_digest = ? ORDER BY i.id LIMIT 1",
                (digest,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        title, artist, album, album_artist, date, duration = row
        tidy = (title or "Untitled").replace(" (radio edit)", "")
        return {
            "title": tidy.title() if tidy == tidy.lower() else tidy,
            "artist": (artist or "Unknown Artist").title(),
            "album": album or f"{tidy.title()} (Single)",
            "album_artist": album_artist or (artist or "Unknown Artist").title(),
            "date": (date or "2001")[:4],
            "duration_ms": int((duration or 200) * 1000),
        }

    def lookup(self, *, fingerprint: str, duration_seconds: float, is_cancelled: Any = None) -> Any:
        import uuid

        from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch

        track = self._track(fingerprint)
        if track is None:
            return AcoustIdLookup(
                matches=(), retrieved_at=datetime.now().astimezone(), from_cache=False
            )
        recording = str(uuid.uuid5(uuid.NAMESPACE_URL, "recording:" + fingerprint[:200]))
        with self._lock:
            self.recordings[recording] = track
        return AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id=str(
                        uuid.uuid5(uuid.NAMESPACE_URL, "acoustid:" + fingerprint[:200])
                    ),
                    score=0.96,
                    recording_ids=(recording,),
                ),
            ),
            retrieved_at=datetime.now().astimezone(),
            from_cache=False,
        )

    def recording(self, recording_id: str, *, is_cancelled: Any = None) -> Any:
        import uuid

        from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

        with self._lock:
            track = self.recordings.get(recording_id)
        if track is None:
            raise LookupError("the offline double knows no such recording")
        release = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"release:{track['album_artist']}:{track['album']}")
        )
        group = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"group:{track['album_artist']}:{track['album']}")
        )
        return MusicBrainzRecording(
            recording_id=recording_id,
            title=track["title"],
            artist_credit=track["artist"],
            duration_ms=track["duration_ms"],
            releases=(
                MusicBrainzRelease(
                    release_id=release,
                    title=track["album"],
                    date=track["date"],
                    country="US",
                    status="Official",
                    release_group_id=group,
                    release_group_title=track["album"],
                    release_group_first_release_date=track["date"],
                    secondary_types=(),
                    primary_type="Album",
                ),
            ),
            retrieved_at=datetime.now().astimezone(),
            from_cache=False,
        )


class OfflineFingerprints:
    """A fingerprint per file content (no fpcalc process)."""

    @staticmethod
    def availability() -> Any:
        from beatneat.audio.fingerprint import FingerprintAvailability

        return FingerprintAvailability(True, "ui-sweep-offline", "UI sweep offline fingerprints")

    def fingerprint(self, path: Path) -> Any:
        import hashlib

        from beatneat.audio.fingerprint import FingerprintResult

        with _REAL_OPEN(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        return FingerprintResult("AQAD" + (digest * 12)[:760], 240.0)


def install_offline_doubles(sandbox: Sandbox) -> None:
    """The synthetic sandbox's providers: every HTTP request answered offline with a valid
    empty result, identification and fingerprints from the doubles above (0.8.35)."""

    from urllib.parse import urlsplit

    from beatneat.application import provider_runtime
    from beatneat.application.identification_service import IdentificationService
    from beatneat.providers import http

    def offline_send(_transport: Any, request: Any) -> Any:
        host = (urlsplit(str(request.url)).hostname or "").casefold()
        _record_error("provider_double", f"{getattr(request, 'method', 'GET')} {host}")
        for key, answer in _OFFLINE_ANSWERS:
            if key in host:
                return http.HttpResponse(
                    status=200,
                    headers={"content-type": "application/json"},
                    body=json.dumps(answer).encode(),
                    final_url=str(request.url),
                )
        return http.HttpResponse(status=404, headers={}, body=b"", final_url=str(request.url))

    http.UrllibTransport.send = offline_send  # type: ignore[method-assign]
    identity = OfflineIdentity(sandbox.database)

    def offline_identification(session_factory: Any, _settings: Any, **_options: Any) -> Any:
        return IdentificationService(
            session_factory=session_factory,
            acoustid=identity,
            musicbrainz=identity,
            now=lambda: datetime.now().astimezone(),
        )

    provider_runtime.create_identification_service = offline_identification  # type: ignore[assignment]
    from beatneat.ui import main_window

    main_window.create_identification_service = offline_identification  # type: ignore[assignment]
    main_window._chromaprint_adapter = lambda _executable: OfflineFingerprints()  # type: ignore[assignment]
    with contextlib.suppress(ImportError, AttributeError):
        from beatneat.automation import service as automation_service

        automation_service.create_identification_service = offline_identification  # type: ignore[assignment]


# --------------------------------------------------------------------------------------------
# Error capture
# --------------------------------------------------------------------------------------------


def _install_exception_hooks() -> None:
    previous_sys = sys.excepthook
    previous_thread = threading.excepthook

    def sys_hook(kind: type[BaseException], value: BaseException, trace: Any) -> None:
        text = "".join(traceback.format_exception(kind, value, trace))
        _record_error("exception", f"{kind.__name__}: {value}", traceback=text[-6000:])
        previous_sys(kind, value, trace)

    def thread_hook(arguments: threading.ExceptHookArgs) -> None:
        text = "".join(
            traceback.format_exception(
                arguments.exc_type, arguments.exc_value, arguments.exc_traceback
            )
        )
        name = arguments.thread.name if arguments.thread is not None else "?"
        _record_error(
            "thread_exception",
            f"{arguments.exc_type.__name__}: {arguments.exc_value} (thread {name})",
            traceback=text[-6000:],
        )
        previous_thread(arguments)

    sys.excepthook = sys_hook
    threading.excepthook = thread_hook


# Messages of Qt's offscreen platform and font set-up, not of the application.
_QT_NOISE = (
    "Cannot find font directory",
    "This plugin does not support",
    "QFont::fromString",
)
# Error records that are information, not problems.
INFO_KINDS = ("subprocess", "qt_noise", "external_open_refused", "provider_double", "accepted")


def _never_shown_on_screen() -> None:
    """``--hidden-windows`` (0.8.36): every window gets ``WA_DontShowOnScreen`` before Qt shows
    it, so the Windows platform (real fonts, the native style) runs without a window on the
    desktop (part QA's set-up of 0.8.35)."""

    from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
    from PySide6.QtWidgets import QWidget

    app = QCoreApplication.instance()

    class Hide(QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:
            if (
                event.type() == QEvent.Type.Show
                and isinstance(watched, QWidget)
                and watched.isWindow()
            ):
                watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            return False

    hide = Hide(app)
    app.installEventFilter(hide)
    app._ui_sweep_hide = hide  # type: ignore[attr-defined]
    original_show = QWidget.show

    def show(self: Any) -> None:
        if self.isWindow():
            self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        original_show(self)

    QWidget.show = show  # type: ignore[method-assign]


def _install_qt_message_handler() -> None:
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    levels = {
        QtMsgType.QtWarningMsg: "qt_warning",
        QtMsgType.QtCriticalMsg: "qt_critical",
        QtMsgType.QtFatalMsg: "qt_fatal",
    }
    previous: list[Any] = [None]

    def handler(mode: Any, context: Any, message: str) -> None:
        kind = levels.get(mode)
        if kind is not None:
            if any(noise in message for noise in _QT_NOISE):
                kind = "qt_noise"
            # The Python code that made Qt complain (the handler runs in that thread).
            frames = [
                f"{frame.filename.replace(chr(92), '/').rsplit('/', 2)[-1]}:{frame.name}:"
                f"{frame.lineno}"
                for frame in traceback.extract_stack(limit=12)[:-1]
            ]
            _record_error(
                kind, message, category=getattr(context, "category", None), stack=frames[-8:]
            )
        if previous[0] is not None:
            previous[0](mode, context, message)

    previous[0] = qInstallMessageHandler(handler)


def _tail_log(log_path: Path, stop: threading.Event) -> None:
    """Record the error-level events of the app's diagnostic log while the sweep runs."""

    position = log_path.stat().st_size if log_path.is_file() else 0
    while not stop.wait(0.5):
        if not log_path.is_file():
            continue
        size = log_path.stat().st_size
        if size < position:
            position = 0
        if size == position:
            continue
        with _REAL_OPEN(log_path, "r", encoding="utf-8", errors="replace") as handle:
            handle.seek(position)
            chunk = handle.read()
            position = handle.tell()
        for line in chunk.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            level = str(event.get("level", "")).lower()
            if level in ("error", "critical", "exception", "fatal"):
                _record_error("log_" + level, str(event.get("event", ""))[:500], log=event)
            elif event.get("event") == "workflow_activity" and event.get("event_type") == "FAILED":
                # 0.8.35: a job that failed (Activity shows it) is an error of the step.
                _record_error("workflow_failed", str(event.get("message", ""))[:500], log=event)


# --------------------------------------------------------------------------------------------
# Stall recorder: a 10 ms heartbeat on the GUI thread and a watchdog thread
# --------------------------------------------------------------------------------------------


def _short_stack(frame: Any, limit: int = 45) -> list[str]:
    parts: list[str] = []
    while frame is not None and len(parts) < limit:
        code = frame.f_code
        name = code.co_filename.replace("\\", "/")
        if "/beatneat/" in name:
            name = "beatneat/" + name.split("/beatneat/", 1)[1]
        elif "/" in name:
            name = "/".join(name.rsplit("/", 2)[-2:])
        parts.append(f"{name}:{code.co_name}:{frame.f_lineno}")
        frame = frame.f_back
    return parts


def _install_heartbeat(recorder: Recorder) -> None:
    from PySide6.QtCore import QCoreApplication, QTimer

    app = QCoreApplication.instance()
    timer = QTimer(app)
    timer.setInterval(10)

    def beat() -> None:
        recorder.last_beat = time.perf_counter()

    timer.timeout.connect(beat)
    timer.start()
    app._ui_sweep_heartbeat = timer  # type: ignore[attr-defined]
    recorder.last_beat = time.perf_counter()
    recorder.heartbeat_installed.set()


def _watchdog(recorder: Recorder) -> None:
    from PySide6.QtCore import QCoreApplication, QTimer

    while QCoreApplication.instance() is None:
        time.sleep(0.05)
    QTimer.singleShot(0, QCoreApplication.instance(), lambda: _install_heartbeat(recorder))
    recorder.heartbeat_installed.wait()
    gui_ident = threading.main_thread().ident
    me = threading.get_ident()
    in_stall = False
    started = 0.0
    wall = ""
    step = Current()
    gui: collections.Counter[str] = collections.Counter()
    leaf: collections.Counter[str] = collections.Counter()
    others: collections.Counter[str] = collections.Counter()
    samples = 0
    while True:
        time.sleep(0.02)
        recorder.watchdog_tick += 1
        lag = time.perf_counter() - recorder.last_beat
        if lag > recorder.stall_s:
            if not in_stall:
                in_stall = True
                started = recorder.last_beat
                recorder.stall_started = started
                recorder.in_stall = True
                wall = _now()
                step = Current(
                    recorder.current.step_id, recorder.current.label, recorder.current.page
                )
                gui.clear()
                leaf.clear()
                others.clear()
                samples = 0
            frames = sys._current_frames()
            names = {t.ident: t.name for t in threading.enumerate()}
            samples += 1
            frame = frames.get(gui_ident) if gui_ident is not None else None
            if frame is not None:
                stack = _short_stack(frame)
                gui[" <- ".join(stack[:18])] += 1
                own = [s for s in stack if s.startswith("beatneat/")]
                leaf[stack[0] + " | " + (own[0] if own else "-")] += 1
                if samples == 250:  # 5 s into one stall: say where it is now (a hang shows)
                    recorder.output.write(
                        "stalls.jsonl",
                        {
                            "event": "stall_in_progress",
                            "at": _now(),
                            "step": step.step_id,
                            "label": step.label,
                            "gui_stack": stack[:30],
                        },
                    )
            for ident, other in frames.items():
                if ident in (gui_ident, me):
                    continue
                top = _short_stack(other, 6)
                if top and not top[0].startswith(("threading.py:wait", "threading.py:_wait")):
                    others[f"{names.get(ident, ident)}: " + " <- ".join(top[:4])] += 1
        elif in_stall:
            in_stall = False
            recorder.in_stall = False
            recorder.stall(
                {
                    "event": "stall",
                    "at": wall,
                    "step": step.step_id,
                    "page": step.page,
                    "label": step.label,
                    "duration_ms": round((recorder.last_beat - started) * 1000),
                    "samples": samples,
                    "gui_leaf": leaf.most_common(6),
                    "gui_stacks": gui.most_common(4),
                    "other_threads": others.most_common(6),
                }
            )


# --------------------------------------------------------------------------------------------
# Steps
# --------------------------------------------------------------------------------------------

Check = Callable[["Context"], Any]


class StepFailed(Exception):
    """Raised by a check: the step failed for good (no point waiting)."""


class Fail(str):
    """A check's "not (yet)" that says why (a falsy string)."""

    def __bool__(self) -> bool:
        return False


@dataclass
class Step:
    """One action on the GUI thread and the result it should produce."""

    page: str
    function: str
    action: Callable[[Context], Any] | None
    # Returns True (or a non-empty detail string) once the expected result shows; False or a
    # ``Fail("why")`` while it does not.
    expect: Check | None = None
    timeout: float = 10.0
    settle: float = 0.4
    # A dialog or menu the action opens: matched, captured and closed by the sentinel.
    expect_dialog: Callable[[Any], bool] | None = None
    expect_menu: bool = False
    # Keep the matched dialog open while ``expect`` is checked (closed after the step).
    keep_open: bool = False
    db_write: bool = False
    # Generated steps of a page (a factory runs on the GUI thread when the step is reached).
    expand: Callable[[Context], list[Step]] | None = None
    skip_quick: bool = False
    # Several GUI actions with a pause after each (rapid re-selection, scrolling).
    sequence: list[tuple[Callable[[Context], Any], float]] | None = None
    # Housekeeping (the control list, a capture): not counted as a function.
    inventory: bool = False
    # 0.8.35 (write runs, --writes): the dialogs the step confirms (each is matched, recorded
    # and its confirming button pressed; any other dialog is still closed unchosen), whether it
    # writes files, and whether its check reads only the disk and the database (it then runs
    # on the sweep thread, so its reads are not counted as GUI time).
    accept: tuple[Accept, ...] = ()
    file_write: bool = False
    off_gui: bool = False


@dataclass(frozen=True)
class Accept:
    """A dialog a write step confirms: ``match`` finds it, ``button`` (an object name or the
    start of a button's text) is pressed; empty means its confirming button (Yes, OK, the
    write confirmation's own). ``choose`` (a file dialog) is the path to choose."""

    match: Callable[[Any], bool]
    button: str = ""
    choose: str = ""


@dataclass
class StepResult:
    ok: bool | None
    detail: str = ""


class Context:
    """What a step's action and check see: the window, the run options, helpers."""

    def __init__(self, args: argparse.Namespace, sandbox: Sandbox, output: Output) -> None:
        self.args = args
        self.sandbox = sandbox
        self.output = output
        self.window: Any = None
        self.quick = bool(args.quick)
        self.db_writes = bool(args.db_writes) and sandbox.env == "uat"
        self.memo: dict[str, Any] = {}
        self.dialogs: list[dict[str, Any]] = []
        self.expect_dialog: Callable[[Any], bool] | None = None
        self.expect_menu = False
        self.matched_dialog: dict[str, Any] | None = None
        self.matched_menu: dict[str, Any] | None = None
        self.keep_dialog_open = False
        self.open_dialog: Any = None
        self.writes = bool(getattr(args, "writes", False)) and sandbox.env == "uat"
        self.accept_rules: tuple[Accept, ...] = ()
        self.accepted: list[dict[str, Any]] = []
        # The controls a step used (object names, texts, tabs, menu actions chosen).
        self.touched: set[str] = set()


class GuiCaller:
    """Run callables on the GUI thread from the sweep thread."""

    def __init__(self) -> None:
        from PySide6.QtCore import QCoreApplication

        self.app = QCoreApplication.instance()

    def call(self, fn: Callable[[], Any], timeout: float = 300.0) -> tuple[Any, float, float, Any]:
        """Return (result, queue_ms, sync_ms, error)."""

        from PySide6.QtCore import QTimer

        done = threading.Event()
        box: dict[str, Any] = {}
        posted = time.perf_counter()

        def run() -> None:
            box["started"] = time.perf_counter()
            try:
                box["result"] = fn()
            except Exception as exc:
                box["error"] = exc
                box["trace"] = traceback.format_exc()
            box["ended"] = time.perf_counter()
            done.set()

        QTimer.singleShot(0, self.app, run)
        if not done.wait(timeout):
            return None, (time.perf_counter() - posted) * 1000, -1.0, TimeoutError("GUI busy")
        queue_ms = (box["started"] - posted) * 1000
        sync_ms = (box["ended"] - box["started"]) * 1000
        error = box.get("error")
        if error is not None:
            error = (error, box.get("trace", ""))
        return box.get("result"), queue_ms, sync_ms, error


# --------------------------------------------------------------------------------------------
# Dialog sentinel: unexpected dialogs are captured and closed without choosing a button
# --------------------------------------------------------------------------------------------


def _widget_texts(widget: Any, limit: int = 12) -> list[str]:
    from PySide6.QtWidgets import QLabel

    texts: list[str] = []
    for label in widget.findChildren(QLabel):
        text = label.text().strip()
        if text and label.isVisible():
            texts.append(re.sub(r"<[^>]+>", "", text)[:300])
        if len(texts) >= limit:
            break
    return texts


def _describe_dialog(dialog: Any) -> dict[str, Any]:
    from PySide6.QtWidgets import QAbstractButton, QMessageBox

    record: dict[str, Any] = {
        "class": type(dialog).__name__,
        "object": dialog.objectName(),
        "title": dialog.windowTitle(),
        "buttons": [
            b.text() for b in dialog.findChildren(QAbstractButton) if b.isVisible() and b.text()
        ][:12],
    }
    if isinstance(dialog, QMessageBox):
        record["text"] = re.sub(r"<[^>]+>", "", dialog.text())[:1500]
        record["informative"] = re.sub(r"<[^>]+>", "", dialog.informativeText())[:1500]
    else:
        record["labels"] = _widget_texts(dialog)
    return record


def _describe_menu(menu: Any) -> dict[str, Any]:
    actions = []
    for action in menu.actions():
        if action.isSeparator():
            continue
        actions.append(
            {
                "text": action.text().replace("&", ""),
                "enabled": action.isEnabled(),
                "submenu": bool(action.menu()),
            }
        )
    return {"class": type(menu).__name__, "object": menu.objectName(), "actions": actions}


def _install_sentinel(context: Context) -> None:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QMenu

    # The dialogs and menus handled while they stay shown (a dialog shown again is new).
    seen: dict[int, tuple[Any, float]] = {}

    def sweep() -> None:
        window = context.window
        for key, (widget, _since) in list(seen.items()):
            if not shiboken6.isValid(widget) or not widget.isVisible():
                del seen[key]
        for widget in QApplication.topLevelWidgets():
            if widget is window or not widget.isVisible():
                continue
            if isinstance(widget, QMenu):
                if id(widget) in seen:
                    if time.monotonic() - seen[id(widget)][1] > 3:
                        _record_error(
                            "unexpected_menu", widget.title() or "menu", menu=_describe_menu(widget)
                        )
                        widget.close()
                    continue
                seen[id(widget)] = (widget, time.monotonic())
                if context.expect_menu and context.matched_menu is None:
                    context.matched_menu = _describe_menu(widget)
                    widget.close()
                continue
            if not isinstance(widget, QDialog):
                continue
            if widget is context.open_dialog:
                continue
            if id(widget) in seen:
                # A dialog that did not close: close it again.
                QDialog.done(widget, 0)
                continue
            seen[id(widget)] = (widget, time.monotonic())
            record = _describe_dialog(widget)
            rule = next((r for r in context.accept_rules if _safe_match(r.match, widget)), None)
            if rule is not None:
                # A write step's confirmation: recorded, then confirmed (after this timer tick,
                # outside the sentinel's own loop over the windows).
                record["accepted_with"] = rule.button or rule.choose or "(confirming button)"
                context.accepted.append(record)
                _record_error("accepted", record.get("title") or record["class"], dialog=record)
                QTimer.singleShot(0, lambda w=widget, r=rule: _confirm_dialog(w, r))
                continue
            expected = context.expect_dialog
            if (
                expected is not None
                and context.matched_dialog is None
                and _safe_match(expected, widget)
            ):
                context.matched_dialog = record
                if context.keep_dialog_open:
                    context.open_dialog = widget
                    continue
            else:
                _record_error(
                    "unexpected_dialog", record.get("title") or record["class"], dialog=record
                )
            QDialog.done(widget, 0)

    timer = QTimer(QCoreApplication.instance())
    timer.setInterval(150)
    timer.timeout.connect(sweep)
    timer.start()
    QCoreApplication.instance()._ui_sweep_sentinel = timer  # type: ignore[attr-defined]


def _confirm_dialog(dialog: Any, rule: Accept) -> None:
    """Press a write confirmation's button (or choose a file dialog's path), as a user would."""

    import shiboken6
    from PySide6.QtWidgets import (
        QAbstractButton,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QMessageBox,
    )

    if not shiboken6.isValid(dialog) or not dialog.isVisible():
        return
    if rule.choose and isinstance(dialog, QFileDialog):
        dialog.selectFile(rule.choose)
        dialog.accept()
        return
    buttons = [b for b in dialog.findChildren(QAbstractButton) if b.isVisible()]
    chosen = None
    if rule.button:
        wanted = rule.button.casefold()
        chosen = next(
            (
                b
                for b in buttons
                if b.objectName() == rule.button
                or b.text().replace("&", "").casefold().startswith(wanted)
            ),
            None,
        )
    if chosen is None:
        chosen = next((b for b in buttons if b.objectName() == "confirmWriteButton"), None)
    if chosen is None and isinstance(dialog, QMessageBox):
        for role in (QMessageBox.ButtonRole.YesRole, QMessageBox.ButtonRole.AcceptRole):
            chosen = next((b for b in dialog.buttons() if dialog.buttonRole(b) == role), None)
            if chosen is not None:
                break
    if chosen is None:
        for box in dialog.findChildren(QDialogButtonBox):
            chosen = next(
                (
                    b
                    for b in box.buttons()
                    if box.buttonRole(b)
                    in (QDialogButtonBox.ButtonRole.AcceptRole, QDialogButtonBox.ButtonRole.YesRole)
                ),
                None,
            )
            if chosen is not None:
                break
    if chosen is not None and chosen.isEnabled():
        chosen.click()
    elif chosen is not None:
        _record_error(
            "confirm_disabled", f"{chosen.text()!r} is disabled in {dialog.windowTitle()!r}"
        )
        QDialog.done(dialog, 0)
    else:
        QDialog.accept(dialog)


def _safe_match(predicate: Callable[[Any], bool], widget: Any) -> bool:
    try:
        return bool(predicate(widget))
    except Exception:
        return False


# --------------------------------------------------------------------------------------------
# Inventory: every control of a page, with where it lives on the window
# --------------------------------------------------------------------------------------------


def _attribute_paths(window: Any) -> dict[int, str]:
    """Map id(widget) to the attribute path that reaches it from the window (best effort)."""

    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QWidget

    found: dict[int, str] = {}
    queue: collections.deque[tuple[Any, str, int]] = collections.deque([(window, "window", 0)])
    visited: set[int] = set()
    while queue:
        obj, path, depth = queue.popleft()
        if id(obj) in visited:
            continue
        visited.add(id(obj))
        try:
            items = list(vars(obj).items())
        except TypeError:
            continue
        for name, value in items:
            if name.startswith("__"):
                continue
            if isinstance(value, QWidget):
                found.setdefault(id(value), f"{path}.{name}")
            module = type(value).__module__ or ""
            if (
                depth < 3
                and module.startswith("beatneat")
                and (isinstance(value, QObject) or hasattr(value, "__dict__"))
            ):
                queue.append((value, f"{path}.{name}", depth + 1))
    return found


def _control_record(widget: Any, paths: dict[int, str]) -> dict[str, Any] | None:
    from PySide6.QtWidgets import (
        QAbstractButton,
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QLineEdit,
        QPushButton,
        QRadioButton,
        QSpinBox,
        QTabBar,
        QTabWidget,
        QToolButton,
    )

    base: dict[str, Any] = {
        "class": type(widget).__name__,
        "object": widget.objectName(),
        "attr": paths.get(id(widget), ""),
        "visible": widget.isVisible(),
        "enabled": widget.isEnabled(),
        "accessible": widget.accessibleName(),
        "tooltip": widget.toolTip()[:160],
        "write_action": bool(widget.property("writeAction")),
    }
    if isinstance(widget, (QCheckBox, QRadioButton)):
        base.update(kind="toggle", text=widget.text(), checked=widget.isChecked())
    elif isinstance(widget, (QPushButton, QToolButton)):
        menu = widget.menu()
        base.update(
            kind="button",
            text=widget.text().replace("&", ""),
            menu=[a.text().replace("&", "") for a in menu.actions() if not a.isSeparator()]
            if menu is not None
            else None,
            checkable=widget.isCheckable(),
        )
    elif isinstance(widget, QAbstractButton):
        base.update(kind="button", text=widget.text())
    elif isinstance(widget, QLineEdit):
        base.update(
            kind="line_edit", placeholder=widget.placeholderText(), read_only=widget.isReadOnly()
        )
    elif isinstance(widget, QComboBox):
        base.update(
            kind="combo",
            items=[widget.itemText(i) for i in range(min(widget.count(), 40))],
            current=widget.currentText(),
        )
    elif isinstance(widget, QSpinBox):
        base.update(kind="spin", value=widget.value())
    elif isinstance(widget, QTabWidget):
        base.update(kind="tabs", tabs=[widget.tabText(i) for i in range(widget.count())])
    elif isinstance(widget, QTabBar):
        base.update(kind="tab_bar", tabs=[widget.tabText(i) for i in range(widget.count())])
    elif isinstance(widget, QAbstractItemView):
        model = widget.model()
        base.update(
            kind="view",
            model=type(model).__name__ if model is not None else None,
            rows=_rows(model),
            columns=_columns(model),
            context_menu=int(widget.contextMenuPolicy().value)
            if hasattr(widget.contextMenuPolicy(), "value")
            else int(widget.contextMenuPolicy()),
        )
    else:
        return None
    return base


def _inventory_page(page: Any, paths: dict[int, str]) -> list[dict[str, Any]]:
    from PySide6.QtWidgets import QWidget

    records: list[dict[str, Any]] = []
    for widget in page.findChildren(QWidget):
        record = _control_record(widget, paths)
        if record is not None:
            records.append(record)
    return records


# --------------------------------------------------------------------------------------------
# Helpers the page steps use (all run on the GUI thread)
# --------------------------------------------------------------------------------------------


def _workspace(name: str) -> int:
    from beatneat.ui.navigation_map import Workspace

    return int(Workspace[name])


def _rows(model: Any) -> int:
    from PySide6.QtCore import QModelIndex

    return int(model.rowCount(QModelIndex())) if model is not None else 0


def _columns(model: Any) -> int:
    from PySide6.QtCore import QAbstractListModel, QModelIndex

    if model is None:
        return 0
    if isinstance(model, QAbstractListModel):
        return 1
    return int(model.columnCount(QModelIndex()))


def page_widget(context: Context, name: str) -> Any:
    return context.window.workspace_stack.widget(_workspace(name))


def visible_views(root: Any, min_rows: int = 0) -> list[Any]:
    from PySide6.QtWidgets import QAbstractItemView

    views = []
    for view in root.findChildren(QAbstractItemView):
        model = view.model()
        if view.isVisible() and model is not None and _rows(model) >= min_rows:
            views.append(view)
    return views


def go(name: str) -> Callable[[Context], Any]:
    def action(context: Context) -> None:
        context.window.navigation_controller.go_to_workspace(_workspace(name))

    return action


def shown(name: str) -> Check:
    def check(context: Context) -> Any:
        stack = context.window.workspace_stack
        return stack.currentIndex() == _workspace(name) and stack.currentWidget().isVisible()

    return check


def _flush_pending_events() -> None:
    from PySide6.QtCore import QCoreApplication

    QCoreApplication.processEvents()


# --------------------------------------------------------------------------------------------
# The sweep (runs on its own thread; every action goes to the GUI thread)
# --------------------------------------------------------------------------------------------


class Sweep:
    def __init__(self, args: argparse.Namespace, sandbox: Sandbox, output: Output) -> None:
        self.args = args
        self.sandbox = sandbox
        self.output = output
        self.context = Context(args, sandbox, output)
        self.gui: GuiCaller | None = None
        self.step_id = 0
        self.inventory: dict[str, Any] = {}
        self.done = threading.Event()
        self._only = re.compile(args.only, re.IGNORECASE) if args.only else None

    # -- plumbing ------------------------------------------------------------------------------

    def _find_window(self) -> Any:
        from PySide6.QtWidgets import QApplication

        for widget in QApplication.topLevelWidgets():
            if hasattr(widget, "navigation_controller") and widget.isVisible():
                return widget
        return None

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            _record_error("sweep_failed", traceback.format_exc()[-4000:])
        finally:
            self.done.set()
            self._quit()

    def _run(self) -> None:
        from PySide6.QtCore import QCoreApplication

        while QCoreApplication.instance() is None:
            time.sleep(0.1)
        self.gui = GuiCaller()
        window = None
        deadline = time.monotonic() + 600
        while window is None and time.monotonic() < deadline:
            window, _q, _s, _e = self.gui.call(self._find_window)
            if window is None:
                time.sleep(1)
        if window is None:
            raise RuntimeError("the main window did not appear")
        self.context.window = window
        self.output.write(
            "steps.jsonl",
            {
                "event": "window_found",
                "at": _now(),
                "since_process_start_s": round(time.perf_counter() - PROCESS_STARTED, 2),
            },
        )
        self.gui.call(lambda: self._prepare_window(window))
        settle = self.args.settle
        if settle is None:
            settle = 20.0 if self.sandbox.env == "uat" else 90.0
        RECORDER.current = Current(0, "start-up (window shown, settling)", "start-up")  # type: ignore[union-attr]
        time.sleep(settle)
        read_only = self.gui.call(lambda: _desktop_read_only(window))[0]
        self.output.write(
            "steps.jsonl", {"event": "writer_state", "at": _now(), "read_only": read_only}
        )
        if self.sandbox.env == "prod-copy" and read_only is not True:
            raise RuntimeError("refused: the production-size copy's desktop is not read-only")
        steps = build_steps(self.context)
        self._run_steps(steps)
        self.gui.call(self._final_inventory)
        RECORDER.current = Current(10**6, "after the sweep", "end")  # type: ignore[union-attr]
        time.sleep(1.0)

    def _prepare_window(self, window: Any) -> None:
        _install_sentinel(self.context)
        if not self.args.visible or self.args.hidden_windows:
            window.resize(1600, 1000)

    def _run_steps(self, steps: list[Step]) -> None:
        queue = collections.deque(steps)
        while queue:
            step = queue.popleft()
            if step.db_write and not self.context.db_writes:
                self._record_skip(step, "database write (runs only with --db-writes in uat)")
                continue
            if step.file_write and not self.context.writes:
                self._record_skip(step, "file write (runs only with --writes in uat)")
                continue
            if step.skip_quick and self.context.quick:
                continue
            if (
                self._only is not None
                and step.expand is None
                and not step.inventory
                and step.function != "open the page"
                and not self._only.search(step.function)
            ):
                continue
            if step.expand is not None:
                assert self.gui is not None
                generated, _q, _s, error = self.gui.call(
                    lambda step=step: step.expand(self.context)
                )
                if error is not None:
                    self.step_id += 1
                    RECORDER.current = Current(self.step_id, step.function, step.page)  # type: ignore[union-attr]
                    _record_error("step_error", f"{error[0]!r}", traceback=error[1][-4000:])
                    self._write_step(
                        step, StepResult(False, f"could not list the steps: {error[0]!r}"), 0, 0, 0
                    )
                    continue
                queue.extendleft(reversed(list(generated or [])))
                continue
            self._run_step(step)

    def _record_skip(self, step: Step, reason: str) -> None:
        self.output.write(
            "steps.jsonl",
            {"event": "skipped", "page": step.page, "function": step.function, "reason": reason},
        )

    def _run_step(self, step: Step) -> None:
        assert self.gui is not None and RECORDER is not None
        self.step_id += 1
        RECORDER.current = Current(self.step_id, step.function, step.page)
        context = self.context
        context.expect_dialog = step.expect_dialog
        context.expect_menu = step.expect_menu
        context.keep_dialog_open = step.keep_open
        context.matched_dialog = None
        context.matched_menu = None
        context.accept_rules = step.accept
        context.accepted = []
        started = time.perf_counter()
        # 0.8.35: the process's CPU time over the step (every thread; not child processes).
        cpu_started = time.process_time()
        result = StepResult(None)
        sync_ms = queue_ms = 0.0
        actions: list[tuple[Callable[[Context], Any], float]] = []
        if step.action is not None:
            actions.append((step.action, 0.0))
        actions.extend(step.sequence or [])
        for number, (action, pause) in enumerate(actions):
            wait = 30.0 if step.keep_open else 300.0
            _r, queued, took, error = self.gui.call(lambda action=action: action(context), wait)
            queue_ms = max(queue_ms, queued)
            sync_ms = max(sync_ms, took)
            if isinstance(error, TimeoutError):
                if not step.keep_open:
                    result = StepResult(False, f"the GUI thread did not run action {number + 1}")
                    break
            elif error is not None:
                _record_error("step_error", f"{error[0]!r}", traceback=error[1][-4000:])
                result = StepResult(False, f"action raised {error[0]!r}")
                break
            if pause:
                time.sleep(pause)
        limit = self.args.step_timeout if self.args.step_timeout is not None else step.timeout
        if result.ok is None:
            result = self._wait_expected(step, limit)
        time.sleep(step.settle)
        # Close what the step left open (a menu, a dialog kept for checking, a tooltip).
        self.gui.call(self._close_leftovers)
        total_ms = (time.perf_counter() - started) * 1000
        # 0.8.35: the stalls of the step's settle are recorded before its line is written.
        running_ms = RECORDER.wait_quiet()
        cpu_ms = (time.process_time() - cpu_started) * 1000
        self._write_step(step, result, queue_ms, sync_ms, total_ms, running_ms, cpu_ms)
        context.expect_dialog = None
        context.expect_menu = False
        context.accept_rules = ()

    def _wait_expected(self, step: Step, limit: float) -> StepResult:
        assert self.gui is not None
        context = self.context
        if step.expect is None and step.expect_dialog is None and not step.expect_menu:
            return StepResult(None, "no expected result defined")
        deadline = time.perf_counter() + limit
        detail = ""
        last_note = time.perf_counter()
        while True:
            opened = ""
            dialog_ok = step.expect_dialog is None or context.matched_dialog is not None
            menu_ok = not step.expect_menu or context.matched_menu is not None
            if context.matched_dialog is not None:
                opened = f"dialog {context.matched_dialog.get('title')!r}"
            if context.matched_menu is not None:
                opened = f"menu with {len(context.matched_menu['actions'])} actions"
            if dialog_ok and menu_ok:
                if step.expect is None:
                    return StepResult(True, opened)
                if step.off_gui:
                    # 0.8.35: a check of the disk and the database runs on this thread.
                    try:
                        value, error = step.expect(context), None
                    except Exception as exc:
                        value, error = None, (exc, traceback.format_exc())
                else:
                    value, _q, _s, error = self.gui.call(lambda: step.expect(context))
                if error is not None:
                    detail = f"check raised {error[0]!r}"
                    if not isinstance(error[0], (LookupError, RuntimeError)):
                        # A fault of the check itself (not "the control is not there yet").
                        return StepResult(False, detail)
                elif value:
                    text = value if isinstance(value, str) else ""
                    return StepResult(True, "; ".join(t for t in (opened, text) if t))
                elif isinstance(value, str):
                    detail = str(value)
            if time.perf_counter() >= deadline:
                if not dialog_ok:
                    detail = detail or "the dialog did not open"
                elif not menu_ok:
                    detail = detail or "the menu did not open"
                return StepResult(
                    False, f"not within {limit:.0f} s" + (f": {detail}" if detail else "")
                )
            if time.perf_counter() - last_note >= 15:
                last_note = time.perf_counter()
                self.output.write(
                    "steps.jsonl",
                    {"event": "waiting", "at": _now(), "id": self.step_id, "detail": detail[:300]},
                )
            time.sleep(0.05)

    def _close_leftovers(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog, QMenu, QToolTip

        for widget in QApplication.topLevelWidgets():
            if widget is self.context.window or not widget.isVisible():
                continue
            if isinstance(widget, QMenu):
                widget.close()
            elif isinstance(widget, QDialog) and widget is self.context.open_dialog:
                QDialog.done(widget, 0)
        self.context.open_dialog = None
        self.context.keep_dialog_open = False
        QToolTip.hideText()

    def _write_step(
        self,
        step: Step,
        result: StepResult,
        queue_ms: float,
        sync_ms: float,
        total_ms: float,
        running_ms: float = 0.0,
        cpu_ms: float = 0.0,
    ) -> None:
        assert RECORDER is not None
        stalls = RECORDER.stalls_for(self.step_id)
        errors = RECORDER.errors_for(self.step_id)
        if running_ms:
            # A stall that outlasted the wait: counted as it stood (stalls.jsonl has its end).
            stalls = [*stalls, {"duration_ms": round(running_ms)}]
        record = {
            "event": "step",
            "id": self.step_id,
            "at": _now(),
            "page": step.page,
            "function": step.function,
            "ok": result.ok,
            "detail": str(result.detail)[:600],
            "queue_ms": round(queue_ms),
            "sync_ms": round(sync_ms),
            "total_ms": round(total_ms),
            "stalls": len(stalls),
            "max_stall_ms": max((s["duration_ms"] for s in stalls), default=0),
            "stall_ms_total": sum(s["duration_ms"] for s in stalls),
            "errors": len([e for e in errors if e["kind"] not in INFO_KINDS]),
            "stall_running_ms": round(running_ms),
            # CPU time of the whole process over the step's wall time: about the cores it used
            # (1.0 is one core busy throughout; a long step near 1.0 is a serial bottleneck).
            "cpu_ms": round(cpu_ms),
            "cores": round(cpu_ms / total_ms, 2) if total_ms > 0 else 0.0,
            "db_write": step.db_write,
            "file_write": step.file_write,
            "housekeeping": step.inventory,
            "menu_or_dialog": bool(step.expect_menu or step.expect_dialog),
        }
        if self.context.matched_dialog is not None:
            record["dialog"] = self.context.matched_dialog
        if self.context.matched_menu is not None:
            record["menu"] = self.context.matched_menu
        if self.context.accepted:
            record["confirmed"] = list(self.context.accepted)
            # The time a confirmation stayed open is not GUI work (as with a menu or dialog).
            record["menu_or_dialog"] = True
        self.output.write("steps.jsonl", record)
        if self.step_id % 20 == 0:
            self._write_touched()

    def _write_touched(self) -> None:
        with _REAL_OPEN(self.output.folder / "touched.json", "w", encoding="utf-8") as handle:
            json.dump(sorted(self.context.touched), handle, indent=1, ensure_ascii=False)

    def _final_inventory(self) -> None:
        self._write_touched()
        self.output.write("steps.jsonl", {"event": "sweep_done", "at": _now()})

    def _quit(self) -> None:
        if self.gui is None:
            return
        window = self.context.window

        def quit_app() -> None:
            from PySide6.QtWidgets import QApplication

            if window is not None:
                window.close()
            QApplication.instance().quit()

        with contextlib.suppress(Exception):
            self.gui.call(quit_app, timeout=60)


def _desktop_read_only(window: Any) -> bool | None:
    controller = getattr(window, "writer_lease_controller", None)
    writer = getattr(controller, "_database_writer", None)
    lease = getattr(writer, "_lease", None)
    if lease is None:
        return None
    return not bool(getattr(lease, "held", False))


# --------------------------------------------------------------------------------------------
# Pages: the whitelist of safe steps
# --------------------------------------------------------------------------------------------


def _qt() -> Any:
    """The Qt names the steps use (imported lazily, on the GUI thread)."""

    from PySide6 import QtCore, QtTest, QtWidgets

    return QtCore, QtWidgets, QtTest.QTest


def _touch(context: Context, widget: Any, note: str = "") -> None:
    key = widget.objectName() or widget.text() if hasattr(widget, "text") else widget.objectName()
    context.touched.add(str(key))
    if note:
        context.touched.add(note)


def named(name: str, root: Callable[[Context], Any] | None = None) -> Callable[[Context], Any]:
    """The first visible control named ``name`` below ``root`` (default: the window)."""

    def get(context: Context) -> Any:
        _core, widgets, _test = _qt()
        base = root(context) if root is not None else context.window
        candidates = base.findChildren(widgets.QWidget, name)
        for widget in candidates:
            if widget.isVisible():
                return widget
        if candidates:
            raise LookupError(f"{name} is not visible")
        raise LookupError(f"no control named {name}")

    return get


def named_either(
    names: tuple[str, ...], root: Callable[[Context], Any] | None = None
) -> Callable[[Context], Any]:
    """The first visible control of ``names``, in that order (0.8.59: Home's Library quality
    shows a check's button while it needs you and its chip once it is all good)."""

    def get(context: Context) -> Any:
        for name in names:
            try:
                return named(name, root)(context)
            except LookupError:
                continue
        raise LookupError(f"none of {', '.join(names)} is visible")

    return get


def attr(path: str) -> Callable[[Context], Any]:
    """A window attribute path such as ``review_page.review_table``."""

    def get(context: Context) -> Any:
        value = context.window
        for part in path.split("."):
            value = getattr(value, part)
        return value

    return get


def on_page(name: str) -> Callable[[Context], Any]:
    return lambda context: page_widget(context, name)


def visible(getter: Callable[[Context], Any]) -> Check:
    def check(context: Context) -> Any:
        try:
            return bool(getter(context).isVisible())
        except (LookupError, AttributeError):
            return False

    return check


def all_of(*checks: Check) -> Check:
    def check(context: Context) -> Any:
        details = []
        for item in checks:
            value = item(context)
            if not value:
                return value if isinstance(value, str) else False
            if isinstance(value, str):
                details.append(value)
        return "; ".join(details) or True

    return check


def model_rows(view: Callable[[Context], Any], minimum: int = 1) -> Check:
    def check(context: Context) -> Any:
        rows = _rows(view(context).model())
        return f"{rows} rows" if rows >= minimum else Fail(f"{rows} rows")

    return check


def visible_rows(view: Any, limit: int = 20000) -> int:
    model = view.model()
    rows = _rows(model)
    if not hasattr(view, "isRowHidden") or rows > limit:
        return rows
    return sum(1 for row in range(rows) if not view.isRowHidden(row))


def click(
    page: str,
    function: str,
    getter: Callable[[Context], Any],
    expect: Check | None = None,
    **options: Any,
) -> Step:
    def action(context: Context) -> None:
        widget = getter(context)
        if not widget.isEnabled():
            raise RuntimeError(f"{widget.objectName() or widget.text()} is disabled")
        _touch(context, widget)
        widget.click()

    return Step(page, function, action, expect=expect, **options)


def popup_menu(page: str, function: str, getter: Callable[[Context], Any], **options: Any) -> Step:
    """Open a button's menu (non-blocking popup), let the sentinel list and close it."""

    def action(context: Context) -> None:
        _core, _widgets, _test = _qt()
        widget = getter(context)
        if not widget.isEnabled():
            raise RuntimeError(f"{widget.objectName() or widget.text()} is disabled")
        _touch(context, widget)
        menu = widget.menu() if hasattr(widget, "menu") else None
        if menu is None:
            # A button that builds its menu when pressed (the app's own path).
            widget.click()
            return
        menu.popup(widget.mapToGlobal(widget.rect().bottomLeft()))

    options.setdefault("timeout", 8)
    return Step(page, function, action, expect_menu=True, **options)


def dialog_step(
    page: str,
    function: str,
    action: Callable[[Context], Any],
    match: Callable[[Any], bool],
    expect: Check | None = None,
    **options: Any,
) -> Step:
    """An action that opens a read-only dialog: matched, captured, then closed (cancel)."""

    options.setdefault("timeout", 15)
    return Step(page, function, action, expect=expect, expect_dialog=match, **options)


def dialog_named(*names: str) -> Callable[[Any], bool]:
    def match(dialog: Any) -> bool:
        return type(dialog).__name__ in names or dialog.objectName() in names

    return match


def type_text(getter: Callable[[Context], Any], text: str) -> Callable[[Context], Any]:
    def action(context: Context) -> None:
        _core, _widgets, test = _qt()
        edit = getter(context)
        _touch(context, edit)
        edit.setFocus()
        edit.selectAll()
        if text:
            test.keyClicks(edit, text)
        else:
            edit.clear()

    return action


def search_steps(
    page: str,
    label: str,
    edit: Callable[[Context], Any],
    view: Callable[[Context], Any] | None,
    *,
    sample: Callable[[Context], str] | None = None,
    empty_ok: Check | None = None,
    timeout: float = 15,
    count: Callable[[Context], int] | None = None,
) -> list[Step]:
    """Type a matching query, a no-match query, then clear; check the list each time."""

    memo_key = f"{page}:{label}:rows"
    if count is None and view is not None:
        count = lambda c: visible_rows(view(c))  # noqa: E731

    def remember(context: Context) -> None:
        if count is not None:
            context.memo[memo_key] = count(context)

    def query(context: Context) -> str:
        if sample is not None:
            with contextlib.suppress(Exception):
                text = sample(context).strip()
                if text:
                    return text[:6]
        return "a"

    def type_match(context: Context) -> None:
        remember(context)
        context.memo[memo_key + ":query"] = query(context)
        type_text(edit, context.memo[memo_key + ":query"])(context)

    def matched(context: Context) -> Any:
        if count is None:
            return True
        rows = count(context)
        before = context.memo.get(memo_key, 0)
        return (
            f"{rows} of {before} rows"
            if (rows >= 1 or before == 0)
            else Fail(f"0 of {before} rows")
        )

    def no_match(context: Context) -> Any:
        if count is None:
            return True
        rows = count(context)
        if rows == 0:
            return "0 rows"
        if empty_ok is not None and empty_ok(context):
            return "empty state shown"
        return Fail(f"still {rows} rows")

    def cleared(context: Context) -> Any:
        if count is None:
            return True
        rows = count(context)
        before = context.memo.get(memo_key, 0)
        return f"{rows} rows again" if rows >= before else Fail(f"{rows} of {before} rows")

    return [
        Step(page, f"{label}: type a matching query", type_match, expect=matched, timeout=timeout),
        Step(
            page,
            f"{label}: type a no-match query",
            type_text(edit, NO_MATCH_QUERY),
            expect=no_match,
            timeout=timeout,
        ),
        Step(
            page, f"{label}: clear the query", type_text(edit, ""), expect=cleared, timeout=timeout
        ),
    ]


def combo_steps(
    page: str,
    label: str,
    combo: Callable[[Context], Any],
    expect: Check | None = None,
    limit: int = 12,
) -> Step:
    """Choose every item of a filter combo box in turn, then the first again."""

    def expand(context: Context) -> list[Step]:
        widget = combo(context)
        count = min(widget.count(), limit if not context.quick else 3)
        original = widget.currentIndex()
        steps = []
        for index in [*range(count), original]:
            text = widget.itemText(index)

            def action(c: Context, index: int = index) -> None:
                box = combo(c)
                _touch(c, box)
                box.setCurrentIndex(index)

            def chosen(c: Context, index: int = index) -> Any:
                if combo(c).currentIndex() != index:
                    return False
                return expect(c) if expect is not None else True

            steps.append(Step(page, f"{label}: choose {text!r}", action, expect=chosen, timeout=20))
        return steps

    return Step(page, f"{label}: list the choices", None, expand=expand)


def tab_steps(
    page: str,
    label: str,
    tabs: Callable[[Context], Any],
    ready: Callable[[Context, int], Any] | None = None,
    timeout: float = 30,
) -> Step:
    """Open every tab of a QTabWidget or QTabBar, then the first again."""

    def expand(context: Context) -> list[Step]:
        widget = tabs(context)
        steps = []
        for index in [*range(widget.count()), 0]:
            text = widget.tabText(index).replace("&&", "&")

            def action(c: Context, index: int = index) -> None:
                tab_widget = tabs(c)
                _touch(c, tab_widget, f"tab:{tab_widget.tabText(index)}")
                tab_widget.setCurrentIndex(index)

            def shown_tab(c: Context, index: int = index) -> Any:
                tab_widget = tabs(c)
                if tab_widget.currentIndex() != index:
                    return False
                current = getattr(tab_widget, "currentWidget", lambda: None)()
                if current is not None and not current.isVisible():
                    return False
                return ready(c, index) if ready is not None else True

            steps.append(
                Step(page, f"{label}: open {text!r}", action, expect=shown_tab, timeout=timeout)
            )
        return steps

    return Step(page, f"{label}: list the tabs", None, expand=expand)


def _row_point(view: Any, row: int) -> Any:
    """A point on ``row`` in a visible cell away from the left edge (where a check box may be)."""

    model = view.model()
    column = view.modelColumn() if hasattr(view, "modelColumn") else 0
    view.scrollTo(model.index(row, column))
    if hasattr(view, "horizontalHeader"):
        header = view.horizontalHeader()
        candidate = header.logicalIndexAt(max(1, view.viewport().width() // 3))
        if candidate >= 0:
            column = candidate
    index = model.index(row, column)
    view.scrollTo(index, view.ScrollHint.EnsureVisible)
    return view.visualRect(index).center()


def _pages_more(view: Any) -> bool:
    """Whether the list loads more rows on demand (a paged model with more to fetch)."""

    from PySide6.QtCore import QModelIndex

    model = view.model()
    return model is not None and bool(model.canFetchMore(QModelIndex()))


def _selected_rows(view: Any) -> list[int]:
    """The selected rows (whole-row selection), or the current row of a cell-selecting view."""

    _core, widgets, _test = _qt()
    if view.selectionBehavior() != widgets.QAbstractItemView.SelectionBehavior.SelectRows:
        current = view.currentIndex()
        return [current.row()] if current.isValid() else []
    return sorted({index.row() for index in view.selectionModel().selectedIndexes()})


def _selected_count(view: Any) -> int:
    """How many rows are selected (from the selection ranges: cheap for every row selected)."""

    rows: set[tuple[int, int]] = set()
    for selection_range in view.selectionModel().selection():
        rows.add((selection_range.top(), selection_range.bottom()))
    return sum(bottom - top + 1 for top, bottom in rows)


def view_steps(
    page: str,
    label: str,
    view: Callable[[Context], Any],
    *,
    rows: int = 4,
    rapid: int = 8,
    sort: bool = True,
    scroll: bool = True,
    keys: bool = True,
    context_menu: bool = True,
    selected_ok: Callable[[Context, int], Any] | None = None,
    select_timeout: float = 20,
    select_settle: float = 0.6,
) -> Step:
    """Sort by each column, select rows one by one and rapidly, scroll end to end, use the
    arrow keys and open the context menu of a row (closed without choosing)."""

    def expand(context: Context) -> list[Step]:
        core, widgets, test = _qt()
        table = view(context)
        model = table.model()
        total = _rows(model)
        steps: list[Step] = []
        if not table.isVisible():
            return [
                Step(
                    page,
                    f"{label}: the list is not visible",
                    None,
                    expect=lambda c: False,
                    timeout=0,
                )
            ]
        if total == 0:
            return [Step(page, f"{label}: the list is empty (nothing to select)", None)]
        header = table.horizontalHeader() if hasattr(table, "horizontalHeader") else None
        if sort and header is not None and header.sectionsClickable():
            columns = [
                col
                for col in range(_columns(model))
                if not table.isColumnHidden(col) and header.sectionSize(col) >= 24
            ]
            if context.quick:
                columns = columns[:3]
            for column in columns:
                title = str(model.headerData(column, core.Qt.Orientation.Horizontal) or column)
                for order in ("ascending", "descending"):

                    def sort_action(c: Context, column: int = column) -> None:
                        t = view(c)
                        t.scrollTo(t.model().index(0, column))
                        h = t.horizontalHeader()
                        x = h.sectionViewportPosition(column) + h.sectionSize(column) // 2
                        test.mouseClick(
                            h.viewport(),
                            core.Qt.MouseButton.LeftButton,
                            core.Qt.KeyboardModifier.NoModifier,
                            core.QPoint(x, h.height() // 2),
                        )

                    def sorted_ok(c: Context, column: int = column) -> Any:
                        h = view(c).horizontalHeader()
                        if h.isSortIndicatorShown():
                            if h.sortIndicatorSection() == column:
                                return True
                            return Fail(f"sort indicator on column {h.sortIndicatorSection()}")
                        return "no sort indicator"

                    steps.append(
                        Step(
                            page,
                            f"{label}: sort by {title!r} ({order})",
                            sort_action,
                            expect=sorted_ok,
                            timeout=20,
                            skip_quick=order == "descending",
                        )
                    )
        count = min(rows, total)
        for row in range(count):

            def select(c: Context, row: int = row) -> None:
                t = view(c)
                point = _row_point(t, row)
                hit = t.indexAt(point)
                c.memo["click"] = (
                    f"clicked ({point.x()},{point.y()}) in a {t.viewport().width()}x"
                    f"{t.viewport().height()} viewport: row {hit.row()}, column {hit.column()}"
                )
                test.mouseClick(
                    t.viewport(),
                    core.Qt.MouseButton.LeftButton,
                    core.Qt.KeyboardModifier.NoModifier,
                    point,
                )

            def selected(c: Context, row: int = row) -> Any:
                rows_now = _selected_rows(view(c))
                if rows_now != [row]:
                    return Fail(f"selected {rows_now[:5]}; {c.memo.get('click', '')}")
                return selected_ok(c, row) if selected_ok is not None else True

            steps.append(
                Step(
                    page,
                    f"{label}: select row {row + 1}",
                    select,
                    expect=selected,
                    timeout=select_timeout,
                    settle=select_settle,
                )
            )
        if rapid and total > 2:
            last = min(total - 1, count + rapid - 1)
            sequence = []
            for row in range(min(count, total - 1), last + 1):

                def quick(c: Context, row: int = row) -> None:
                    t = view(c)
                    test.mouseClick(
                        t.viewport(),
                        core.Qt.MouseButton.LeftButton,
                        core.Qt.KeyboardModifier.NoModifier,
                        _row_point(t, row),
                    )

                sequence.append((quick, 0.07))

            def latest(c: Context, last: int = last) -> Any:
                rows_now = _selected_rows(view(c))
                if rows_now != [last]:
                    return Fail(f"selected {rows_now[:5]}")
                return selected_ok(c, last) if selected_ok is not None else True

            steps.append(
                Step(
                    page,
                    f"{label}: rapid re-selection ({len(sequence)} rows, 70 ms apart)",
                    None,
                    expect=latest,
                    timeout=select_timeout + 10,
                    settle=1.0,
                    sequence=sequence,
                )
            )
        if keys:
            for key_name, key in (
                ("Down", "Key_Down"),
                ("Up", "Key_Up"),
                ("End", "Key_End"),
                ("Home", "Key_Home"),
            ):

                def press(c: Context, key: str = key) -> None:
                    t = view(c)
                    t.setFocus()
                    c.memo[f"{label}:before"] = t.currentIndex().row()
                    # A table's Home and End move within the row; Ctrl moves to the first or
                    # last row (a list moves rows either way).
                    modifier = (
                        core.Qt.KeyboardModifier.ControlModifier
                        if key in ("Key_Home", "Key_End") and hasattr(t, "horizontalHeader")
                        else core.Qt.KeyboardModifier.NoModifier
                    )
                    test.keyClick(t, getattr(core.Qt.Key, key), modifier)

                def moved(c: Context, key: str = key) -> Any:
                    t = view(c)
                    row = t.currentIndex().row()
                    before = c.memo.get(f"{label}:before", -1)
                    total = _rows(t.model())
                    if key == "Key_Home":
                        wanted = 0
                    elif key == "Key_End":
                        wanted = total - 1
                    elif key == "Key_Down":
                        wanted = min(before + 1, total - 1)
                    else:
                        wanted = max(before - 1, 0)
                    if row == wanted:
                        return True
                    # A grid of tiles: icon mode, or a list that wraps (Albums' grid, 0.8.35).
                    grid = getattr(t, "viewMode", None) is not None and (
                        t.viewMode() == widgets.QListView.ViewMode.IconMode or t.isWrapping()
                    )
                    if grid and key in ("Key_Down", "Key_Up"):
                        # A grid moves a whole row of tiles.
                        moved_on = row > before if key == "Key_Down" else row < before
                        if moved_on or (key == "Key_Up" and before == 0 and row == 0):
                            return f"grid: tile {before + 1} to {row + 1}"
                    if key == "Key_End" and row >= 0 and _pages_more(t):
                        # A paged list: End reaches the last loaded row, then more load.
                        return f"paged list: row {row + 1} of {total} loaded rows"
                    return Fail(f"current row {row + 1} of {total}, expected {wanted + 1}")

                steps.append(
                    Step(
                        page,
                        f"{label}: press {key_name}",
                        press,
                        expect=moved,
                        timeout=select_timeout,
                    )
                )
        if scroll and hasattr(table, "verticalScrollBar"):
            jumps = 8 if context.quick else 40

            sequence = []
            for step_number in range(1, jumps + 1):

                def jump(c: Context, step_number: int = step_number, jumps: int = jumps) -> None:
                    bar = view(c).verticalScrollBar()
                    bar.setValue(bar.maximum() * step_number // jumps)

                sequence.append((jump, 0.03))

            def at_bottom(c: Context) -> Any:
                t = view(c)
                bar = t.verticalScrollBar()
                if bar.value() == bar.maximum():
                    return True
                if _pages_more(t) or bar.value() >= bar.maximum() * 0.9:
                    # A paged list grows while it is scrolled (more rows load at the end).
                    return f"paged list: {_rows(t.model())} rows loaded so far"
                return Fail(f"scroll position {bar.value()} of {bar.maximum()}")

            steps.append(
                Step(
                    page,
                    f"{label}: scroll to the end ({jumps} jumps)",
                    None,
                    expect=at_bottom,
                    timeout=20,
                    sequence=sequence,
                )
            )

            def top(c: Context) -> None:
                view(c).verticalScrollBar().setValue(0)

            steps.append(
                Step(
                    page,
                    f"{label}: back to the top",
                    top,
                    expect=lambda c: view(c).verticalScrollBar().value() == 0,
                )
            )
        if (
            context_menu
            and table.contextMenuPolicy() == core.Qt.ContextMenuPolicy.CustomContextMenu
        ):

            def menu(c: Context) -> None:
                t = view(c)
                point = _row_point(t, 0)
                test.mouseClick(
                    t.viewport(),
                    core.Qt.MouseButton.LeftButton,
                    core.Qt.KeyboardModifier.NoModifier,
                    point,
                )
                t.customContextMenuRequested.emit(point)

            steps.append(
                Step(
                    page, f"{label}: open a row's context menu", menu, expect_menu=True, timeout=10
                )
            )
        return steps

    return Step(page, f"{label}: list the steps", None, expand=expand)


def inventory_step(page: str, root: Callable[[Context], Any], label: str = "") -> Step:
    def action(context: Context) -> str:
        paths = context.memo.get("attribute_paths")
        if paths is None:
            paths = context.memo["attribute_paths"] = _attribute_paths(context.window)
        records = _inventory_page(root(context), paths)
        inventory = context.memo.setdefault("inventory", {})
        inventory.setdefault(page, {})[label or "page"] = records
        with _REAL_OPEN(context.output.folder / "inventory.json", "w", encoding="utf-8") as handle:
            json.dump(inventory, handle, indent=1, ensure_ascii=False, default=str)
        return f"{len(records)} controls"

    return Step(
        page,
        f"list the controls ({label or 'page'})",
        action,
        expect=lambda c: True,
        settle=0.05,
        inventory=True,
    )


def capture_step(page: str, label: str) -> Step:
    def action(context: Context) -> str:
        target = context.output.folder / "captures" / f"{page.lower()}-{label}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        context.window.grab().save(str(target))
        return str(target)

    return Step(
        page, f"capture ({label})", action, expect=lambda c: True, settle=0.05, inventory=True
    )


def activate_step(page: str) -> Step:
    """Make the window the active one (a window shortcut needs it; a closed popup or dialog
    hands the activation back later)."""

    def activate(context: Context) -> None:
        context.window.activateWindow()
        context.window.raise_()

    def active(context: Context) -> Any:
        _core, widgets, _test = _qt()
        return widgets.QApplication.activeWindow() is context.window

    return Step(
        page,
        "activate the window (for the shortcuts)",
        activate,
        expect=active,
        timeout=10,
    )


def open_page(name: str, ready: Check | None = None, timeout: float = 120) -> Step:
    check = all_of(shown(name), ready) if ready is not None else shown(name)
    return Step(name.title(), "open the page", go(name), expect=check, timeout=timeout, settle=1.5)


# -- Shell ------------------------------------------------------------------------------------


def _open_help_from_top_bar(context: Context) -> None:
    if context.window.help_panel.isVisible():
        context.window.help_panel.close_panel()
    button = context.window.top_bar.help_button
    context.touched.add(button.objectName() or "Help")
    button.click()


def _help_results(context: Context) -> int:
    results = context.window.help_panel.search_results
    return results.count() if results.isVisible() else 0


def shell_steps(context: Context) -> list[Step]:
    page = "Shell"
    steps: list[Step] = [inventory_step(page, attr("top_bar"), "top bar")]
    order = [
        "HOME",
        "LIBRARY",
        "REVIEW",
        "DUPLICATES",
        "TOOLS",
        "ACTIVITY",
        "ANALYTICS",
        "SETTINGS",
        # 0.8.61: the menu's last item, below Settings (Ctrl+9).
        "DOCUMENTATION",
    ]

    def key_workspace(number: int, name: str) -> Step:
        def press(c: Context) -> None:
            core, _widgets, test = _qt()
            c.window.activateWindow()
            c.window.navigation.setFocus()
            test.keyClick(
                c.window.navigation,
                getattr(core.Qt.Key, f"Key_{number}"),
                core.Qt.KeyboardModifier.ControlModifier,
            )

        return Step(
            page,
            f"Ctrl+{number} opens {name.title()}",
            press,
            expect=shown(name),
            timeout=60,
            settle=1.0,
        )

    # Ctrl+2 onwards, then Ctrl+1 (Home) from another page.
    steps.append(activate_step(page))
    numbered = list(enumerate(order, start=1))
    sequence = [*numbered[1 : 3 if context.quick else len(order)], numbered[0]]
    for number, name in sequence:
        steps.append(key_workspace(number, name))

    def back(c: Context) -> None:
        c.window.navigation_controller.navigate_workspace_back()

    def forward(c: Context) -> None:
        c.window.navigation_controller.navigate_workspace_forward()

    last = sequence[-1][1]
    before = sequence[-2][1]

    def alt_key(key: str) -> Callable[[Context], Any]:
        def press(c: Context) -> None:
            core, _widgets, test = _qt()
            c.window.activateWindow()
            test.keyClick(
                c.window.workspace_stack.currentWidget(),
                getattr(core.Qt.Key, key),
                core.Qt.KeyboardModifier.AltModifier,
            )

        return press

    steps.append(
        Step(
            page,
            "Alt+Left (back)",
            alt_key("Key_Left"),
            expect=shown(before),
            timeout=60,
            settle=1.0,
        )
    )
    steps.append(
        Step(
            page,
            "Alt+Right (forward)",
            alt_key("Key_Right"),
            expect=shown(last),
            timeout=60,
            settle=1.0,
        )
    )
    steps.append(
        Step(page, "Back (workspace history)", back, expect=shown(before), timeout=60, settle=1.0)
    )
    steps.append(
        Step(
            page, "Forward (workspace history)", forward, expect=shown(last), timeout=60, settle=1.0
        )
    )

    def mouse_back(c: Context) -> None:
        core, widgets, _test = _qt()
        target = c.window
        event = widgets.QApplication.sendEvent
        from PySide6.QtGui import QMouseEvent

        pos = core.QPointF(20, 20)
        for kind in (core.QEvent.Type.MouseButtonPress,):
            event(
                target,
                QMouseEvent(
                    kind,
                    pos,
                    target.mapToGlobal(pos),
                    core.Qt.MouseButton.BackButton,
                    core.Qt.MouseButton.BackButton
                    if kind == core.QEvent.Type.MouseButtonPress
                    else core.Qt.MouseButton.NoButton,
                    core.Qt.KeyboardModifier.NoModifier,
                ),
            )

    steps.append(
        Step(page, "mouse Back button", mouse_back, expect=shown(before), timeout=60, settle=1.0)
    )
    steps.append(
        click(
            page,
            "collapse the workspace menu",
            attr("navigation_collapse_button"),
            expect=lambda c: c.window.navigation_panel.width() < 120,
            timeout=5,
        )
    )
    steps.append(
        click(
            page,
            "expand the workspace menu",
            attr("navigation_collapse_button"),
            expect=lambda c: c.window.navigation_panel.width() >= 120,
            timeout=5,
        )
    )
    # Help: the side panel, its search, About, the state badges legend, the setup guide.
    steps.append(
        Step(
            page,
            "open Help (top bar)",
            _open_help_from_top_bar,
            expect=lambda c: c.window.help_panel.isVisible(),
            timeout=10,
        )
    )
    steps.append(inventory_step(page, attr("help_panel"), "help panel"))
    steps.extend(
        search_steps(
            page,
            "Help search",
            named("helpSearchEdit"),
            None,
            sample=lambda c: "review",
            count=_help_results,
        )
    )
    steps.append(
        dialog_step(
            page,
            "About (Help)",
            lambda c: (c.touched.add("helpAboutButton"), c.window.help_panel.show_about()),
            dialog_named("AboutDialog"),
        )
    )
    steps.append(
        Step(
            page,
            "the state badges legend",
            lambda c: (
                c.touched.add("helpLegendLink"),
                c.window.navigation_controller.show_legend(),
            ),
            expect=lambda c: c.window.help_panel.isVisible() and bool(c.window.help_panel.topic_id),
            timeout=10,
        )
    )
    steps.append(
        click(
            page,
            "close Help",
            named("helpCloseButton"),
            expect=lambda c: not c.window.help_panel.isVisible(),
            timeout=10,
        )
    )
    steps.append(
        dialog_step(
            page,
            "the setup guide (opened and cancelled)",
            lambda c: c.window.navigation_controller.show_setup_checklist(),
            dialog_named("FirstRunDialog"),
        )
    )
    steps.append(
        click(
            page,
            "open the Assistant panel",
            attr("top_bar.assistant_button"),
            expect=lambda c: c.window.assistant_panel.isVisible(),
            timeout=10,
        )
    )
    steps.append(inventory_step(page, attr("assistant_panel"), "assistant panel"))
    steps.append(
        click(
            page,
            "close the Assistant panel",
            attr("top_bar.assistant_button"),
            expect=lambda c: not c.window.assistant_panel.isVisible(),
            timeout=10,
        )
    )

    def theme(name: str) -> Callable[[Context], Any]:
        def action(c: Context) -> None:
            box = c.window.top_bar.theme_switch
            c.touched.add("topBarThemeSwitch")
            c.memo.setdefault("theme:original", box.currentIndex())
            box.setCurrentIndex(box.findData(name))

        return action

    steps.append(
        Step(
            page,
            "theme switch: Daylight",
            theme("light"),
            db_write=True,
            expect=lambda c: c.window._user_settings.theme == "light",
            timeout=10,
        )
    )
    steps.append(
        Step(
            page,
            "theme switch: Midnight",
            theme("midnight"),
            db_write=True,
            expect=lambda c: c.window._user_settings.theme == "midnight",
            timeout=10,
        )
    )
    steps.append(
        Step(
            page,
            "theme switch: back to the saved theme",
            lambda c: c.window.top_bar.theme_switch.setCurrentIndex(
                c.memo.get("theme:original", 0)
            ),
            db_write=True,
            expect=lambda c: True,
            timeout=10,
        )
    )
    return steps


# -- Home -------------------------------------------------------------------------------------


def home_steps(context: Context) -> list[Step]:
    page = "Home"
    home = on_page("HOME")
    steps = [
        # 0.8.61: the next step card shows only for an empty library since 0.8.59; Home is
        # ready once its first read has arrived.
        open_page("HOME", lambda c: c.window.home_workspace.overview is not None),
        inventory_step(page, home),
        click(
            page,
            "Table (library health as a table)",
            named("homeHealthTableButton", home),
            expect=lambda c: True,
        ),
        click(
            page,
            "Table again (back to the chart)",
            named("homeHealthTableButton", home),
            expect=lambda c: True,
        ),
        click(
            page,
            "All activity",
            named("homeAllHistoryButton", home),
            expect=shown("ACTIVITY"),
            timeout=90,
        ),
        open_page("HOME"),
        click(
            page,
            "Open Analytics",
            named("homeOpenAnalyticsButton", home),
            expect=shown("ANALYTICS"),
            timeout=90,
        ),
        open_page("HOME"),
        click(
            page,
            "Open Albums",
            named_either(("homeOpenAlbumsButton", "homeAlbumCoversChip"), home),
            expect=all_of(
                shown("LIBRARY"), lambda c: c.window.library_workspace.library_view == "albums"
            ),
            timeout=90,
        ),
        click(
            page,
            "back to Tracks",
            named("libraryTracksViewButton"),
            expect=lambda c: c.window.library_workspace.library_view == "tracks",
            timeout=30,
        ),
        open_page("HOME"),
    ]
    if context.args.captures:
        steps.append(capture_step(page, "home"))
    return steps


# -- Library ----------------------------------------------------------------------------------


def _cell_by_header(
    view: Callable[[Context], Any],
    headers: tuple[str, ...] = ("title", "artist", "album", "file", "filename", "track"),
) -> Callable[[Context], str]:
    """The first row's value under the first header named in ``headers`` (a search sample)."""

    def sample(context: Context) -> str:
        core, _w, _t = _qt()
        model = view(context).model()
        names = {
            str(model.headerData(col, core.Qt.Orientation.Horizontal) or "").strip().casefold(): col
            for col in range(_columns(model))
        }
        for header in headers:
            for name, col in names.items():
                if name == header or name.startswith(header):
                    value = model.index(0, col).data(core.Qt.ItemDataRole.DisplayRole)
                    text = str(value or "").strip()
                    if text:
                        return text.split()[0] if len(text.split()[0]) >= 3 else text
        return ""

    return sample


def library_steps(context: Context) -> list[Step]:
    page = "Library"
    lib = on_page("LIBRARY")
    table = attr("library_page.inventory_table")
    steps: list[Step] = [
        open_page("LIBRARY", model_rows(table)),
        inventory_step(page, lib, "tracks"),
        popup_menu(
            page,
            "folder menu (opened and closed)",
            lambda c: c.window.library_workspace.folder_button,
        ),
        click(page, "count: scanned", named("libraryCountScanned", lib), expect=shown("LIBRARY")),
        click(
            page,
            "count: fingerprinted",
            named("libraryCountFingerprinted", lib),
            expect=shown("LIBRARY"),
        ),
        click(
            page, "count: identified", named("libraryCountIdentified", lib), expect=shown("LIBRARY")
        ),
        click(
            page,
            "count: to review (opens Review)",
            named("libraryCountToReview", lib),
            expect=shown("REVIEW"),
            timeout=120,
        ),
        open_page("LIBRARY"),
        click(
            page,
            "Clear filters",
            named("clearInventoryFiltersButton", lib),
            expect=model_rows(table),
        ),
    ]
    steps += search_steps(
        page,
        "Library filter",
        attr("library_page.inventory_search_box"),
        table,
        sample=_cell_by_header(table),
        timeout=30,
    )
    steps.append(combo_steps(page, "state filter", attr("library_page.inventory_pipeline_filter")))
    steps.append(combo_steps(page, "format filter", attr("library_page.inventory_format_filter")))
    steps.append(
        click(
            page,
            "Clear filters",
            named("clearInventoryFiltersButton", lib),
            expect=model_rows(table),
        )
    )
    steps.append(
        click(
            page,
            "Details (show the track details)",
            named("libraryDetailsToggle", lib),
            expect=lambda c: c.window.library_workspace.track_details.isVisible(),
        )
    )

    def details_follow(c: Context, row: int) -> Any:
        details = c.window.library_workspace.track_details
        return (not details.isVisible()) or bool(_widget_texts(details, 4))

    steps.append(view_steps(page, "tracks table", table, selected_ok=details_follow))
    steps.append(
        click(
            page,
            "Details (hide)",
            named("libraryDetailsToggle", lib),
            expect=lambda c: not c.window.library_workspace.track_details.isVisible(),
        )
    )
    steps.append(
        popup_menu(
            page,
            "selection More menu (opened and closed)",
            named("librarySelectionActionsMoreButton", lib),
        )
    )

    # Select every row runs as the last step of the sweep (it read the whole library in before
    # 0.8.34; it reads the filter's rows on a worker now).
    steps.append(
        Step(
            page,
            "select a track waiting in Review (for Show in Review)",
            _select_review_track,
            # 0.8.34: the filtered rows arrive from a worker; their first row is then selected.
            expect=lambda c: (
                not getattr(c.window.inventory_model, "reloading", False)
                and _selected_count(c.window.library_page.inventory_table) == 1
                and c.window.library_page.show_in_review_button.isEnabled()
            ),
            timeout=30,
        )
    )
    steps.append(
        click(
            page,
            "Show in Review",
            attr("library_page.show_in_review_button"),
            expect=shown("REVIEW"),
            timeout=120,
        )
    )
    steps.append(open_page("LIBRARY"))
    # The Albums view.
    steps.append(
        click(
            page,
            "Albums view",
            named("libraryAlbumsViewButton", lib),
            expect=lambda c: (
                c.window.library_workspace.library_view == "albums"
                and c.window.albums_view.isVisible()
            ),
            timeout=120,
            settle=3,
        )
    )
    steps.append(inventory_step(page, lib, "albums"))
    steps.append(Step(page, "Albums: the album list fills", None, expand=_albums_steps))
    steps.append(
        dialog_step(
            page,
            "Read cover facts window (opened, coverage read, closed)",
            lambda c: c.window.open_cover_facts_dialog(),
            dialog_named("CoverFactsDialog"),
            keep_open=True,
            expect=lambda c: (
                "Reading how many" not in " ".join(_widget_texts(c.open_dialog or c.window, 20))
            ),
            timeout=60,
        )
    )
    steps.append(
        click(
            page,
            "Tracks view",
            named("libraryTracksViewButton", lib),
            expect=lambda c: c.window.library_workspace.library_view == "tracks",
            timeout=60,
        )
    )
    if context.args.captures:
        steps.append(capture_step(page, "tracks"))
    return steps


def _select_review_track(context: Context) -> None:
    """Filter the tracks to those waiting in Review and select the first."""

    box = context.window.library_page.inventory_pipeline_filter
    index = box.findText("Waiting in Review")
    if index >= 0:
        box.setCurrentIndex(index)
    context.window.library_page.inventory_table.selectRow(0)


def _albums_steps(context: Context) -> list[Step]:
    page = "Library"
    albums = attr("albums_view")

    def current(c: Context) -> Any:
        return c.window.albums_view.current_view()

    def chip(name: str) -> Step:
        return click(
            page,
            f"Albums: chip {name.split('_', 1)[1]}",
            named(name, albums),
            expect=lambda c: named(name, albums)(c).isChecked(),
            timeout=60,
            settle=1.0,
        )

    steps: list[Step] = [
        chip("albumsChip_needs_attention"),
        chip("albumsChip_no_cover"),
        chip("albumsChip_some_missing"),
        chip("albumsChip_all"),
        Step(
            page,
            "Albums: the album list fills (All)",
            None,
            expect=model_rows(current),
            timeout=120,
        ),
    ]
    steps += search_steps(
        page,
        "Albums search",
        attr("albums_view.search_box"),
        current,
        sample=lambda c: "a",
        timeout=30,
    )
    steps.append(combo_steps(page, "Albums sort", attr("albums_view.sort_combo")))
    steps.append(
        click(
            page,
            "Albums: sort direction",
            attr("albums_view.direction_button"),
            expect=lambda c: True,
        )
    )
    steps.append(
        click(
            page,
            "Albums: sort direction back",
            attr("albums_view.direction_button"),
            expect=lambda c: True,
        )
    )
    steps.append(combo_steps(page, "Albums one-track albums", attr("albums_view.one_track_combo")))
    steps.append(
        popup_menu(page, "Albums: more filters menu", attr("albums_view.more_filters_button"))
    )
    steps.append(
        click(page, "Albums: Details", attr("albums_view.details_toggle"), expect=lambda c: True)
    )
    steps.append(view_steps(page, "album grid", current, rows=3, rapid=6, sort=False))
    steps.append(
        click(
            page,
            "Albums: List layout",
            attr("albums_view.list_button"),
            expect=lambda c: c.window.albums_view.layout_choice == "list",
            timeout=30,
        )
    )
    steps.append(
        view_steps(
            page, "album list", current, rows=2, rapid=4, sort=True, scroll=not context.quick
        )
    )
    steps.append(
        click(
            page,
            "Albums: Grid layout",
            attr("albums_view.grid_button"),
            expect=lambda c: c.window.albums_view.layout_choice == "grid",
            timeout=30,
        )
    )
    steps.append(Step(page, "Albums: album More menu", None, expand=_album_more_menu))
    steps.append(
        popup_menu(
            page, "Albums: selection More menu", named("albumsSelectionActionsMoreButton", albums)
        )
    )

    def show_tracks(c: Context) -> None:
        if not _exists(c, "albumsShowTracksButton", visible_only=True):
            # Show tracks needs a selected album.
            c.window.albums_view.current_view().setCurrentIndex(
                c.window.albums_view.current_view().model().index(0, 0)
            )
            c.window.albums_view.current_view().selectionModel().select(
                c.window.albums_view.current_view().model().index(0, 0),
                _qt()[0].QItemSelectionModel.SelectionFlag.ClearAndSelect,
            )
        c.touched.add("albumsShowTracksButton")
        named("albumsShowTracksButton", albums)(c).click()

    steps.append(
        Step(
            page,
            "Albums: Show tracks (of the selected album)",
            show_tracks,
            expect=lambda c: c.window.library_workspace.library_view == "tracks",
            timeout=60,
            settle=1.5,
        )
    )
    steps.append(
        click(
            page,
            "Albums view again",
            named("libraryAlbumsViewButton"),
            expect=lambda c: c.window.library_workspace.library_view == "albums",
            timeout=60,
        )
    )
    steps.append(
        click(
            page,
            "Albums: Details (hide)",
            attr("albums_view.details_toggle"),
            expect=lambda c: True,
        )
    )
    return steps


def _album_more_menu(context: Context) -> list[Step]:
    if not _exists(context, "albumDetailsMoreButton", visible_only=True):
        return [Step("Library", "Albums: album More menu not shown (no album details)", None)]
    return [popup_menu("Library", "Albums: album More menu", named("albumDetailsMoreButton"))]


# -- Review -----------------------------------------------------------------------------------


def _review_detail_for(context: Context, row: int) -> Any:
    """The details show the selected row's proposal: Review's selection state holds the row's
    file and the candidate box is filled."""

    window = context.window
    combo = window.review_page.review_candidate_combo
    try:
        item = window.review_queue_controller.review_item_at_row(row)
    except (IndexError, LookupError):
        return Fail(f"no queue item at row {row + 1}")
    shown_path = window.review_selection.review_path
    if shown_path is None:
        return Fail("no proposal shown yet")
    if os.path.normcase(str(shown_path)) != os.path.normcase(str(item.path)):
        return Fail(f"the details show another file ({Path(str(shown_path)).name})")
    if combo.count() == 0:
        return Fail("the candidate box is empty")
    wanted = getattr(item, "top_candidate_id", None)
    if wanted is not None and combo.findData(wanted) < 0:
        return "the row's top candidate is not among the current candidates"
    return True


def review_steps(context: Context) -> list[Step]:
    page = "Review"
    rev = on_page("REVIEW")
    steps: list[Step] = [
        open_page("REVIEW", _review_loaded, timeout=300),
        inventory_step(page, rev, "queue"),
        Step(page, "queue rows", None, expand=_review_row_steps),
    ]
    steps += _review_shared_steps(context)
    return steps


def _review_loaded(context: Context) -> Any:
    """The queue arrived: rows, or an empty queue once nothing loads any more."""

    rows = _rows(context.window.review_page.review_table.model())
    if rows:
        return f"{rows} rows"
    label = getattr(context.window.review_page, "review_filter_count", None)
    text = label.text() if label is not None else ""
    runner = getattr(context.window.review_queue_controller, "_review_queue_runner", None)
    if bool(getattr(runner, "busy", False)) or text.startswith("Loading"):
        return Fail(f"loading ({text})")
    return "the queue is empty"


def _review_row_steps(context: Context) -> list[Step]:
    """The steps that need proposals: selection, hover card, Why, evidence, keys."""

    page = "Review"
    table = attr("review_page.review_table")
    if _rows(context.window.review_page.review_table.model()) == 0:
        return [
            Step(
                page,
                "the queue is empty: selection, hover card, Why, evidence and keys not tested",
                None,
            )
        ]
    steps: list[Step] = []
    steps.append(
        view_steps(
            page,
            "queue",
            table,
            rows=4,
            rapid=8,
            context_menu=True,
            selected_ok=_review_detail_for,
            select_timeout=60,
            select_settle=1.0,
        )
    )

    def hover(c: Context) -> None:
        core, widgets, _test = _qt()
        from PySide6.QtGui import QMouseEvent

        t = c.window.review_page.review_table
        point = core.QPointF(_row_point(t, 0))
        widgets.QApplication.sendEvent(
            t.viewport(),
            QMouseEvent(
                core.QEvent.Type.MouseMove,
                point,
                t.viewport().mapToGlobal(point),
                core.Qt.MouseButton.NoButton,
                core.Qt.MouseButton.NoButton,
                core.Qt.KeyboardModifier.NoModifier,
            ),
        )

    steps.append(
        Step(
            page,
            "hover card (rest on row 1)",
            hover,
            expect=lambda c: c.window.review_page.review_hover.card_visible,
            timeout=10,
        )
    )
    steps.append(
        inventory_step(page, lambda c: c.window.review_page.review_hover.card, "hover card")
    )

    def hide_hover(c: Context) -> None:
        c.window.review_page.review_hover.hide_card()

    steps.append(
        Step(
            page,
            "hover card closes",
            hide_hover,
            expect=lambda c: not c.window.review_page.review_hover.card_visible,
            timeout=5,
        )
    )
    # The Why this proposal panel.
    steps.append(
        Step(
            page,
            "select row 1 (for the Why panel)",
            lambda c: c.window.review_page.review_table.selectRow(0),
            expect=lambda c: _review_detail_for(c, 0),
            timeout=60,
        )
    )
    steps.append(
        Step(
            page,
            "Why this proposal: filled",
            None,
            expect=lambda c: c.window.review_page.review_why_panel.copy_button.isEnabled(),
            timeout=30,
        )
    )
    steps.append(Step(page, "Why: sections", None, expand=_why_section_steps))
    if not context.args.visible:
        steps.append(
            click(
                page,
                "Why: Copy as text (offscreen clipboard)",
                named("reviewWhyCopyButton"),
                expect=lambda c: bool(_qt()[1].QApplication.clipboard().text()),
            )
        )
    steps.append(
        click(
            page,
            "Open the full evidence",
            named("reviewSeeEvidenceButton"),
            expect=visible(named("closeReviewEvidenceButton")),
            timeout=30,
        )
    )
    steps.append(inventory_step(page, on_page("REVIEW"), "evidence"))
    steps.append(
        view_steps(
            page,
            "evidence table",
            attr("review_page.evidence_table"),
            rows=2,
            rapid=0,
            scroll=False,
            keys=False,
            context_menu=False,
        )
    )
    steps.append(Step(page, "candidate choice", None, expand=_candidate_steps))
    steps.append(
        click(
            page,
            "close the evidence",
            named("closeReviewEvidenceButton"),
            expect=lambda c: not c.window.review_workspace.close_evidence_button.isVisible(),
            timeout=15,
        )
    )
    # Keys that only move the selection or toggle the evidence.
    steps.append(activate_step(page))
    for key, label, check in (
        ("Key_J", "J (next proposal)", lambda c: True),
        ("Key_K", "K (previous proposal)", lambda c: True),
        ("Key_S", "S (skip to the next that needs a decision)", lambda c: True),
        (
            "Key_E",
            "E (open the evidence)",
            lambda c: c.window.review_workspace.close_evidence_button.isVisible(),
        ),
        (
            "Key_E",
            "E (close the evidence)",
            lambda c: not c.window.review_workspace.close_evidence_button.isVisible(),
        ),
    ):

        def press(c: Context, key: str = key) -> None:
            core, _widgets, test = _qt()
            t = c.window.review_page.review_table
            c.memo["review:row"] = t.currentIndex().row()
            c.window.activateWindow()
            t.setFocus()
            test.keyClick(t, getattr(core.Qt.Key, key))

        def moved(c: Context, key: str = key, check: Check = check) -> Any:
            row = c.window.review_page.review_table.currentIndex().row()
            before = c.memo.get("review:row", -1)
            total = _rows(c.window.review_page.review_table.model())
            wanted = None
            if key == "Key_J" and total > 1:
                wanted = min(before + 1, total - 1)
            if key == "Key_K" and total > 1:
                wanted = max(before - 1, 0)
            if wanted is None:
                return check(c)
            if row == wanted:
                return True
            return Fail(f"current row {row + 1}, expected {wanted + 1} (was {before + 1})")

        steps.append(Step(page, f"key {label}", press, expect=moved, timeout=30, settle=0.8))
    return steps


def _review_shared_steps(context: Context) -> list[Step]:
    """The Review steps that work with or without proposals."""

    page = "Review"
    rev = on_page("REVIEW")
    table = attr("review_page.review_table")
    steps: list[Step] = []
    # Filter chips, search, tabs.
    for chip in (
        "reviewChip_decide",
        "reviewChip_approved",
        "reviewChip_applied",
        "reviewChip_all",
    ):
        steps.append(
            click(
                page,
                f"filter chip {chip.split('_', 1)[1]}",
                named(chip, rev),
                expect=lambda c, chip=chip: named(chip, rev)(c).isChecked(),
                timeout=60,
                settle=1.0,
            )
        )
    steps += search_steps(
        page,
        "Review filter",
        attr("review_page.review_search_box"),
        table,
        sample=_cell_by_header(table),
        timeout=60,
    )
    steps.append(
        click(page, "Hide Steps", named("toggleReviewStepsButton", rev), expect=lambda c: True)
    )
    steps.append(
        click(page, "Show Steps", named("toggleReviewStepsButton", rev), expect=lambda c: True)
    )
    steps.append(
        click(
            page, "Hide Review Queue", named("toggleReviewQueueButton", rev), expect=lambda c: True
        )
    )
    steps.append(
        click(
            page, "Show Review Queue", named("toggleReviewQueueButton", rev), expect=lambda c: True
        )
    )
    steps.append(
        click(
            page,
            "Evidence (inspector) on",
            named("toggleReviewInspectorButton", rev),
            expect=lambda c: True,
        )
    )
    steps.append(
        click(
            page,
            "Evidence (inspector) off",
            named("toggleReviewInspectorButton", rev),
            expect=lambda c: True,
        )
    )
    steps.append(
        popup_menu(page, "More menu (opened and closed)", named("reviewGroupToolsButton", rev))
    )
    steps.append(
        popup_menu(page, "Approve menu (opened and closed)", named("approveMenuButton", rev))
    )
    steps.append(Step(page, "Record Decision menu", None, expand=_record_decision_menu))
    steps.append(
        click(
            page, "Skip for now", named("reviewSkipButton", rev), expect=lambda c: True, timeout=30
        )
    )
    steps.append(tab_steps(page, "queue tabs", attr("review_page.review_queue_tabs")))
    steps.append(Step(page, "Decisions tab", None, expand=_decisions_steps))
    steps.append(Step(page, "Damaged Sources tab", None, expand=_damaged_steps))
    steps.append(
        Step(
            page,
            "back to Proposals",
            lambda c: c.window.review_page.review_queue_tabs.setCurrentIndex(0),
            expect=lambda c: True,
        )
    )
    steps.append(Step(page, "pipeline stages", None, expand=_pipeline_steps))
    # Revisits: the queue arrives again on every visit.
    for number in (1, 2):
        steps.append(open_page("LIBRARY"))
        steps.append(
            Step(
                page,
                f"revisit Review ({number})",
                go("REVIEW"),
                expect=all_of(shown("REVIEW"), _review_loaded),
                timeout=300,
                settle=3,
            )
        )
    # Database-only decisions (synthetic sandbox only).
    steps += _review_db_steps()
    if context.args.captures:
        steps.append(capture_step(page, "review"))
    return steps


def _why_section_steps(context: Context) -> list[Step]:
    steps = []
    for name, title in (
        ("reviewWhyStepsToggle", "how it was decided"),
        ("reviewWhyEvidenceToggle", "evidence used"),
        ("reviewWhyRulesToggle", "rules checked"),
    ):
        if not _exists(context, name, visible_only=True):
            steps.append(Step("Review", f"Why: {title} not shown for this proposal", None))
            continue
        for verb in ("open", "close"):
            steps.append(
                click("Review", f"Why: {verb} {title}", named(name), expect=lambda c: True)
            )
    return steps


def _candidate_steps(context: Context) -> list[Step]:
    combo = context.window.review_page.review_candidate_combo
    if combo.count() < 2 or not combo.isEnabled():
        return [
            Step(
                "Review", f"candidate choice: {combo.count()} candidate(s), nothing to switch", None
            )
        ]
    steps = []
    for index in (1, 0):

        def choose(c: Context, index: int = index) -> None:
            c.window.review_page.review_candidate_combo.setCurrentIndex(index)

        steps.append(
            Step(
                "Review",
                f"candidate choice: show candidate {index + 1}",
                choose,
                expect=lambda c, index=index: (
                    c.window.review_page.review_candidate_combo.currentIndex() == index
                ),
                timeout=30,
            )
        )
    return steps


def _record_decision_menu(context: Context) -> list[Step]:
    button = context.window.review_page.reviewer_decision_panel.record_button
    if not button.isVisible() or not button.isEnabled():
        return [Step("Review", "Record Decision menu: not available for this row", None)]
    return [
        popup_menu(
            "Review",
            "Record Decision menu (opened and closed)",
            lambda c: c.window.review_page.reviewer_decision_panel.record_button,
        )
    ]


def _decisions_steps(context: Context) -> list[Step]:
    page = "Review"

    def open_tab(c: Context) -> None:
        tabs = c.window.review_page.review_queue_tabs
        for index in range(tabs.count()):
            if tabs.tabText(index).startswith("Decisions"):
                tabs.setCurrentIndex(index)

    steps = [
        Step(
            page,
            "Decisions: open",
            open_tab,
            expect=lambda c: c.window.review_page.reviewer_decisions_view.isVisible(),
            timeout=30,
        ),
        combo_steps(page, "Decisions kind", attr("review_page.reviewer_decisions_view.kind_combo")),
        combo_steps(
            page, "Decisions status", attr("review_page.reviewer_decisions_view.status_combo")
        ),
        Step(page, "Decisions: Refresh", None, expand=_decisions_refresh),
        view_steps(
            page,
            "decisions table",
            attr("review_page.reviewer_decisions_view.table"),
            rows=2,
            rapid=0,
            context_menu=True,
        ),
    ]
    return steps


def _decisions_refresh(context: Context) -> list[Step]:
    button = context.window.review_page.reviewer_decisions_view.refresh_button
    if not button.isEnabled():
        return [Step("Review", "Decisions: Refresh is disabled (a read runs)", None)]
    return [
        click(
            "Review",
            "Decisions: Refresh",
            attr("review_page.reviewer_decisions_view.refresh_button"),
            expect=lambda c: (
                c.window.review_page.reviewer_decisions_view.refresh_button.isEnabled()
            ),
            timeout=120,
        )
    ]


def _damaged_steps(context: Context) -> list[Step]:
    page = "Review"

    def open_tab(c: Context) -> None:
        tabs = c.window.review_page.review_queue_tabs
        for index in range(tabs.count()):
            if tabs.tabText(index).startswith("Damaged"):
                tabs.setCurrentIndex(index)

    return [
        Step(
            page,
            "Damaged Sources: open",
            open_tab,
            expect=lambda c: c.window.review_page.damaged_sources_panel.isVisible(),
            timeout=30,
        ),
        view_steps(
            page,
            "damaged sources table",
            attr("review_page.damaged_sources_panel.table"),
            rows=2,
            rapid=0,
        ),
    ]


def _pipeline_steps(context: Context) -> list[Step]:
    steps = []
    for stage in (1, 4, 5, 6):

        def action(c: Context, stage: int = stage) -> None:
            c.touched.add(f"pipelineStage{stage}")
            c.window.library_page.handle_pipeline_stage(stage)

        target = "LIBRARY" if stage < 4 else "REVIEW"
        steps.append(
            Step(
                "Review",
                f"pipeline stage {stage}",
                action,
                expect=shown(target),
                timeout=120,
                settle=1.0,
            )
        )
    steps.append(open_page("REVIEW"))
    return steps


def _first_review_state(context: Context, wanted: str) -> Any:
    """The first queue row's review state (after a decision on it)."""

    try:
        item = context.window.review_queue_controller.review_item_at_row(0)
    except (IndexError, LookupError):
        return Fail("no queue row")
    state = str(item.review_state)
    return True if state == wanted else Fail(f"state {state}")


def _kept(context: Context) -> Any:
    """Keep as is: the proposal leaves the queue or shows as rejected (kept as is)."""

    if _rows(context.window.review_page.review_table.model()) == 0:
        return "the queue is empty"
    return _first_review_state(context, "rejected") or Fail("still waiting")


def _review_db_steps() -> list[Step]:
    """Database-only decisions on the first proposal (synthetic sandbox; Keep as is cannot be
    undone from the window, so use a fresh seed-uat root for each --db-writes run)."""

    page = "Review"
    steps = []

    def select_first(c: Context) -> None:
        named("reviewChip_all")(c).click()
        c.window.review_page.review_queue_tabs.setCurrentIndex(0)
        c.window.review_page.review_table.selectRow(0)

    steps.append(
        Step(
            page,
            "select row 1 (decisions)",
            select_first,
            expect=lambda c: _review_detail_for(c, 0),
            timeout=60,
            db_write=True,
        )
    )
    steps.append(
        click(
            page,
            "field lock: Keep current title",
            named("lockTitleFieldCheckBox"),
            expect=lambda c: named("lockTitleFieldCheckBox")(c).isChecked(),
            db_write=True,
        )
    )
    steps.append(
        click(
            page,
            "field lock: unlock the title",
            named("lockTitleFieldCheckBox"),
            expect=lambda c: not named("lockTitleFieldCheckBox")(c).isChecked(),
            db_write=True,
        )
    )
    steps.append(
        click(
            page,
            "Approve (writes nothing to the file)",
            named("approveProposalButton"),
            expect=lambda c: _first_review_state(c, "approved"),
            timeout=30,
            settle=2.0,
            db_write=True,
        )
    )
    steps.append(
        Step(
            page,
            "U (undo the decision)",
            lambda c: c.window.review_keyboard.trigger("undo_decision"),
            expect=lambda c: _first_review_state(c, "required"),
            timeout=30,
            settle=2.0,
            db_write=True,
        )
    )
    steps.append(
        click(
            page,
            "Keep as is (records the decision, writes nothing)",
            named("rejectProposalButton"),
            expect=lambda c: _kept(c),
            timeout=30,
            settle=2.0,
            db_write=True,
        )
    )
    return steps


# -- Duplicates -------------------------------------------------------------------------------


def duplicates_steps(context: Context) -> list[Step]:
    page = "Duplicates"
    dup = on_page("DUPLICATES")
    steps: list[Step] = [
        open_page("DUPLICATES", timeout=180),
        inventory_step(page, dup, "copies"),
        popup_menu(page, "More menu (opened and closed)", named("duplicatesMoreButton", dup)),
    ]
    compare = context.sandbox.env == "uat" or context.args.heavy
    if compare:

        def compared(c: Context) -> Any:
            if _exists(c, "duplicatesCancelCompareButton", visible_only=True):
                return Fail("still comparing")
            return True

        steps.append(
            click(
                page,
                "Compare copies (read-only)",
                named("duplicatesCompareButton", dup),
                expect=compared,
                timeout=1800 if context.args.heavy else 180,
                settle=2,
            )
        )
        steps.append(inventory_step(page, dup, "compared"))
        steps.append(
            Step(
                page,
                "copies list",
                None,
                expand=lambda c: _visible_list_steps(c, page, "duplicateGroupsList"),
            )
        )
    steps.append(
        Step(
            page,
            "Fingerprint look-alikes",
            lambda c: _choose_menu_action(c, "duplicatesMoreButton", "Fingerprint look-alikes"),
            expect=visible(named("duplicatesLookAlikesBackButton")),
            timeout=300,
            settle=3,
        )
    )
    steps.append(inventory_step(page, dup, "look-alikes"))
    steps.append(
        Step(
            page,
            "look-alike groups",
            None,
            expand=lambda c: _visible_list_steps(c, page, "duplicateGroupsTable"),
        )
    )
    steps.append(
        Step(
            page,
            "look-alike members",
            None,
            expand=lambda c: _visible_list_steps(c, page, "duplicateMemberTable", rows=2),
        )
    )
    steps.append(
        Step(
            page,
            "exact duplicate groups",
            None,
            expand=lambda c: _visible_list_steps(c, page, "exactDuplicateGroupsTable", rows=2),
        )
    )
    steps.append(
        click(
            page,
            "Back to copies",
            named("duplicatesLookAlikesBackButton", dup),
            expect=lambda c: not _exists(c, "duplicatesLookAlikesBackButton", visible_only=True),
            timeout=30,
        )
    )
    # 0.8.37 (part RD2): the duplicate-copies tool opens the five-step page in Tools; Back
    # returns to Duplicates.
    steps.append(
        Step(
            page,
            "Duplicate copies tool (its five-step page)",
            lambda c: _choose_menu_action(c, "duplicatesMoreButton", "Duplicate copies tool"),
            expect=visible(named("toolRunBackButton")),
            timeout=60,
        )
    )
    steps.append(
        click(
            page,
            "Back to Duplicates",
            named("toolRunBackButton"),
            expect=shown("DUPLICATES"),
            timeout=30,
        )
    )
    if context.args.captures:
        steps.append(capture_step(page, "duplicates"))
    return steps


def _exists(context: Context, name: str, visible_only: bool = False) -> bool:
    _core, widgets, _test = _qt()
    found = context.window.findChildren(widgets.QWidget, name)
    return any(w.isVisible() for w in found) if visible_only else bool(found)


def _choose_menu_action(context: Context, button_name: str, starts_with: str) -> None:
    """Trigger one read-only action of a page's More menu (by its label)."""

    button = named(button_name)(context)
    menu = button.menu()
    for action in menu.actions():
        if action.text().replace("&", "").startswith(starts_with):
            context.touched.add(f"menu:{action.text()}")
            action.trigger()
            return
    raise LookupError(f"no {starts_with!r} in {button_name}")


def _visible_list_steps(context: Context, page: str, name: str, rows: int = 3) -> list[Step]:
    if not _exists(context, name, visible_only=True):
        return [Step(page, f"{name}: not shown", None)]
    return [view_steps(page, name, named(name), rows=rows, rapid=4)]


# -- Tools ------------------------------------------------------------------------------------

# Plex synchronization (plex_sync, plex_folder_sync) is left out: its Open compares and then asks
# to confirm a Plex write. Final frames (final_frames) is left out: its Open starts the repair of
# the Library's selection (a song write after its confirmation).
TOOL_IDS = (
    "plex_artists",
    "album_duplicates",
    "folder_art",
    "artist_names",
    "release_ids",
    "credits",
    "comment_frames",
    "genres",
    "cover_only",
    "cover_facts",
    "integrity",
    "lossless",
    "content_mismatch",
)
# Tools whose audit reads every file of the library (minutes to hours on a large library): on the
# production-size copy their audit is started only with --heavy and stopped after a minute.
HEAVY_AUDITS = (
    "integrity",
    "final_frames",
    "cover_facts",
    "content_mismatch",
    "lossless",
    "folder_art",
)


def tools_steps(context: Context) -> list[Step]:
    page = "Tools"
    tools = on_page("TOOLS")
    steps: list[Step] = [
        open_page("TOOLS", visible(named("toolsCatalogToggle")), timeout=120),
        # 0.8.61: the catalog of tools is folded under the check-up; open it.
        Step(
            page,
            "open the catalog of tools",
            _open_tools_catalog,
            expect=visible(named("toolOpen_artist_names")),
            timeout=60,
        ),
        inventory_step(page, tools, "catalog"),
    ]
    chosen = TOOL_IDS[3:6] if context.quick else TOOL_IDS
    for tool in chosen:
        steps.append(
            Step(
                page,
                f"tool {tool}: back to the tools list",
                _tools_catalog,
                expect=lambda c: (
                    shown("TOOLS")(c) and not _exists(c, "toolRunBackButton", visible_only=True)
                ),
                timeout=60,
                inventory=True,
            )
        )
        steps.append(
            Step(page, f"tool {tool}", None, expand=lambda c, tool=tool: _tool_steps(c, tool))
        )
    steps.append(
        click(
            page,
            "Open Duplicates",
            named("toolsDuplicatesButton", tools),
            expect=shown("DUPLICATES"),
            timeout=180,
        )
    )
    steps.append(open_page("TOOLS"))
    return steps


def _tools_catalog(context: Context) -> None:
    """Show the Tools catalog (a tool's window may have opened another page)."""

    if context.window.help_panel.isVisible():
        context.window.help_panel.close_panel()
    if not shown("TOOLS")(context):
        context.window.navigation_controller.go_to_workspace(_workspace("TOOLS"))
    if _exists(context, "toolRunBackButton", visible_only=True):
        named("toolRunBackButton")(context).click()
    _open_tools_catalog(context)


def _open_tools_catalog(context: Context) -> None:
    """Unfold the Tools catalog (0.8.61: folded under the check-up since 0.8.58)."""

    if _exists(context, "toolsCatalogToggle", visible_only=True):
        toggle = named("toolsCatalogToggle")(context)
        if toggle.isCheckable() and not toggle.isChecked():
            _touch(context, toggle)
            toggle.setChecked(True)


def _tool_steps(context: Context, tool: str) -> list[Step]:
    page = "Tools"
    button_name = f"toolOpen_{tool}"
    if not _exists(context, button_name, visible_only=True):
        return [
            Step(page, f"tool {tool}: no visible Open button (Plex not set up, or hidden)", None)
        ]
    from beatneat.ui.tools_workspace import ADAPTERS

    if tool == "integrity":
        # 0.8.35: its Open shows Library and audits the Library's selection (no window).
        return [
            click(
                page,
                f"tool {tool}: Open (shows Library, audits the selection)",
                named(button_name),
                expect=shown("LIBRARY"),
                timeout=60,
            )
        ]
    if tool not in ADAPTERS:
        # A tool without the five-step page opens its own window: opened, checked, closed.
        return [
            dialog_step(
                page,
                f"tool {tool}: Open (its window, opened and closed)",
                lambda c: named(button_name)(c).click(),
                lambda dialog: True,
                timeout=60,
            )
        ]
    steps = [
        click(
            page,
            f"tool {tool}: Open",
            named(button_name),
            expect=visible(named("toolRunBackButton")),
            timeout=60,
        ),
        inventory_step(page, on_page("TOOLS"), f"tool {tool}"),
    ]
    heavy = tool in HEAVY_AUDITS and context.sandbox.env == "prod-copy" and not context.args.heavy
    if not heavy:
        steps.append(
            Step(
                page,
                f"tool {tool}: Audit (read-only)",
                None,
                expand=lambda c: _audit_steps(c, tool),
            )
        )
    else:
        steps.append(
            Step(page, f"tool {tool}: Audit not started (reads every file; --heavy)", None)
        )
    steps.append(
        click(
            page,
            f"tool {tool}: More about this tool",
            named("toolRunHelpButton"),
            expect=lambda c: c.window.help_panel.isVisible() or shown("DOCUMENTATION")(c),
            timeout=30,
        )
    )
    steps.append(
        Step(
            page,
            f"tool {tool}: back to the tool",
            lambda c: _back_to_tools_page(c),
            expect=shown("TOOLS"),
            timeout=30,
        )
    )

    def full_tool(c: Context) -> list[Step]:
        if not _exists(c, "toolRunFullToolButton", visible_only=True):
            return [Step(page, f"tool {tool}: no full tool window for this tool", None)]
        return [
            dialog_step(
                page,
                f"tool {tool}: Open the full tool (opened and closed)",
                lambda c2: named("toolRunFullToolButton")(c2).click(),
                lambda d: True,
                timeout=60,
            )
        ]

    steps.append(Step(page, f"tool {tool}: the full tool", None, expand=full_tool))
    steps.append(
        click(
            page,
            f"tool {tool}: Back to Tools",
            named("toolRunBackButton"),
            expect=visible(named("toolOpen_artist_names")),
            timeout=30,
        )
    )
    return steps


def _back_to_tools_page(context: Context) -> None:
    if context.window.help_panel.isVisible():
        context.window.help_panel.close_panel()
    if not shown("TOOLS")(context):
        context.window.navigation_controller.go_to_workspace(_workspace("TOOLS"))


def _previewed(context: Context) -> Any:
    run_page = named("toolRunPage")(context)
    if run_page.busy:
        return Fail("the preview still runs")
    if getattr(run_page, "_preview", None) is None:
        raise StepFailed(f"no preview: {run_page.message_label.text()[:200]}")
    return run_page.message_label.text()[:160] or "previewed"


def _audit_steps(context: Context, tool: str) -> list[Step]:
    page = "Tools"
    audit = named("toolRunAuditButton")
    try:
        enabled = audit(context).isEnabled()
    except LookupError:
        return [Step(page, f"tool {tool}: no Audit button", None)]
    if not enabled:
        return [Step(page, f"tool {tool}: Audit is disabled here", None)]
    limit = 60 if context.sandbox.env == "prod-copy" else 180

    def finished(c: Context) -> Any:
        run_page = named("toolRunPage")(c)
        if run_page.busy:
            return Fail("the audit still runs")
        if getattr(run_page, "_audited_at", None) is None:
            message = run_page.message_label.text() or run_page.note_label.text()
            raise StepFailed(f"the audit ended without results: {message[:200]}")
        return f"{len(run_page._rows)} rows: {run_page.headline_label.text()[:120]}"

    steps = [
        click(
            page,
            f"tool {tool}: Audit (read-only)",
            audit,
            expect=finished,
            timeout=limit,
            settle=1.0,
        )
    ]

    def stop_if_running(c: Context) -> None:
        if _exists(c, "toolRunCancelButton", visible_only=True):
            named("toolRunCancelButton")(c).click()

    steps.append(
        Step(
            page,
            f"tool {tool}: stop the audit if it still runs",
            stop_if_running,
            expect=lambda c: True,
            timeout=30,
        )
    )
    steps.append(
        Step(
            page,
            f"tool {tool}: results",
            None,
            expand=lambda c: _visible_list_steps(c, page, "toolRunTable", rows=2),
        )
    )

    def preview_ready(c: Context) -> Any:
        return (
            _exists(c, "toolRunPreviewButton", True)
            and named("toolRunPreviewButton")(c).isEnabled()
        )

    steps.append(
        Step(
            page,
            f"tool {tool}: Preview (plans, writes nothing)",
            None,
            expand=lambda c: (
                [
                    click(
                        page,
                        f"tool {tool}: Preview",
                        named("toolRunPreviewButton"),
                        expect=_previewed,
                        timeout=60,
                        settle=2.0,
                    )
                ]
                if preview_ready(c)
                else [Step(page, f"tool {tool}: Preview not available (no rows chosen)", None)]
            ),
        )
    )
    return steps


# -- Activity ---------------------------------------------------------------------------------


def activity_steps(context: Context) -> list[Step]:
    page = "Activity"
    act = on_page("ACTIVITY")
    steps: list[Step] = [
        open_page("ACTIVITY", timeout=180),
        inventory_step(page, act, "rows"),
    ]
    for chip in ("file_changes", "decisions", "duplicates", "plex", "tools", "scans", "everything"):
        name = f"activityChip_{chip}"
        steps.append(
            click(
                page,
                f"filter chip {chip}",
                named(name, act),
                expect=lambda c, name=name: named(name, act)(c).isChecked(),
                timeout=60,
                settle=1.0,
            )
        )
    steps += search_steps(
        page,
        "Activity search",
        attr("activity_workspace.search"),
        None,
        timeout=30,
        count=_activity_row_count,
        sample=lambda c: "a",
    )
    steps.append(Step(page, "expand the first row", None, expand=_activity_expand))
    steps.append(Step(page, "Show more", None, expand=_activity_more))
    steps.append(
        click(
            page,
            "All journal entries",
            named("activityAllJournalButton", act),
            expect=visible(named("activityBackButton")),
            timeout=120,
            settle=2,
        )
    )
    steps.append(inventory_step(page, act, "journal"))
    steps.append(
        tab_steps(page, "journal tabs", attr("history_controller.history_tabs"), timeout=120)
    )
    steps.append(Step(page, "journal tables", None, expand=_journal_tables))
    steps.append(
        click(
            page,
            "journal: Refresh",
            named("refreshReviewHistoryButton", act),
            expect=lambda c: True,
            timeout=120,
        )
    )
    steps.append(Step(page, "journal paging", None, expand=_journal_paging))
    steps.append(
        click(
            page,
            "Back to Activity",
            named("activityBackButton", act),
            expect=lambda c: not _exists(c, "activityBackButton", visible_only=True),
            timeout=60,
        )
    )
    if context.args.captures:
        steps.append(capture_step(page, "activity"))
    return steps


def _activity_row_count(context: Context) -> int:
    _core, widgets, _test = _qt()
    return sum(
        1
        for b in page_widget(context, "ACTIVITY").findChildren(
            widgets.QAbstractButton, "activityExpandButton"
        )
        if b.isVisible()
    )


def _activity_expand(context: Context) -> list[Step]:
    page = "Activity"
    _core, widgets, _test = _qt()
    buttons = [
        b
        for b in page_widget(context, "ACTIVITY").findChildren(
            widgets.QAbstractButton, "activityExpandButton"
        )
        if b.isVisible() and b.isEnabled()
    ]
    if not buttons:
        return [Step(page, "expand a row: no rows", None)]
    steps = []
    for label in ("expand the first row", "collapse the first row"):

        def action(c: Context) -> None:
            found = [
                b
                for b in page_widget(c, "ACTIVITY").findChildren(
                    widgets.QAbstractButton, "activityExpandButton"
                )
                if b.isVisible() and b.isEnabled()
            ]
            c.touched.add("activityExpandButton")
            if not found:
                raise LookupError("the rows were rebuilt; no row to expand")
            found[0].click()

        steps.append(Step(page, label, action, expect=lambda c: True, timeout=30, settle=1.0))
    return steps


def _activity_more(context: Context) -> list[Step]:
    """Show more until every row is shown (or five times), then scroll the rows end to end."""

    if not _exists(context, "activityShowMoreButton", visible_only=True):
        return [Step("Activity", "Show more: not shown (fewer rows)", None)]
    steps = []
    for number in range(1, 3 if context.quick else 6):

        def more(c: Context) -> None:
            if _exists(c, "activityShowMoreButton", visible_only=True):
                c.touched.add("activityShowMoreButton")
                named("activityShowMoreButton")(c).click()

        def grown(c: Context, number: int = number) -> Any:
            rows = _activity_row_count(c)
            return f"{rows} rows shown"

        steps.append(
            Step("Activity", f"Show more ({number})", more, expect=grown, timeout=120, settle=2)
        )
    steps.append(Step("Activity", "scroll the rows end to end", None, expand=_activity_scroll))
    return steps


def _activity_scroll(context: Context) -> list[Step]:
    _core, widgets, _test = _qt()
    areas = [
        a
        for a in page_widget(context, "ACTIVITY").findChildren(widgets.QScrollArea)
        if a.isVisible() and a.verticalScrollBar().maximum() > 0
    ]
    if not areas:
        return [Step("Activity", "scroll the rows: nothing to scroll", None)]
    name = areas[0].objectName()

    def area(c: Context) -> Any:
        found = [
            a
            for a in page_widget(c, "ACTIVITY").findChildren(widgets.QScrollArea)
            if a.isVisible() and (not name or a.objectName() == name)
        ]
        return max(found, key=lambda a: a.verticalScrollBar().maximum())

    sequence = []
    for number in range(1, 21):

        def jump(c: Context, number: int = number) -> None:
            bar = area(c).verticalScrollBar()
            bar.setValue(bar.maximum() * number // 20)

        sequence.append((jump, 0.05))
    return [
        Step(
            "Activity",
            "scroll the rows end to end (20 jumps)",
            None,
            expect=lambda c: (
                area(c).verticalScrollBar().value() == area(c).verticalScrollBar().maximum()
            ),
            timeout=30,
            sequence=sequence,
        ),
        Step(
            "Activity",
            "rows back to the top",
            lambda c: area(c).verticalScrollBar().setValue(0),
            expect=lambda c: area(c).verticalScrollBar().value() == 0,
        ),
    ]


def _journal_tables(context: Context) -> list[Step]:
    page = "Activity"
    tabs = context.window.history_controller.history_tabs
    steps = []
    for index in range(tabs.count()):
        title = tabs.tabText(index)

        def open_tab(c: Context, index: int = index) -> None:
            c.window.history_controller.history_tabs.setCurrentIndex(index)

        def current_view(c: Context) -> Any:
            _core, widgets, _test = _qt()
            widget = c.window.history_controller.history_tabs.currentWidget()
            views = [v for v in widget.findChildren(widgets.QTableView) if v.isVisible()]
            if not views:
                raise LookupError("no table")
            return max(views, key=lambda v: _rows(v.model()))

        steps.append(
            Step(
                page,
                f"journal: open {title!r}",
                open_tab,
                expect=lambda c, index=index: (
                    c.window.history_controller.history_tabs.currentIndex() == index
                ),
                timeout=60,
            )
        )
        steps.append(
            view_steps(
                page,
                f"journal {title}",
                current_view,
                rows=2,
                rapid=4,
                scroll=not context.quick,
                context_menu=False,
            )
        )
        if context.quick and index >= 2:
            break
    return steps


def _journal_paging(context: Context) -> list[Step]:
    page = "Activity"
    nxt = context.window.history_controller.next_history_page_button
    if not nxt.isVisible() or not nxt.isEnabled():
        return [Step(page, "journal paging: one page only", None)]
    return [
        click(
            page,
            "journal: Next page",
            attr("history_controller.next_history_page_button"),
            expect=lambda c: True,
            timeout=120,
        ),
        click(
            page,
            "journal: Previous page",
            attr("history_controller.previous_history_page_button"),
            expect=lambda c: True,
            timeout=120,
        ),
    ]


# -- Research ---------------------------------------------------------------------------------


def research_steps(context: Context) -> list[Step]:
    page = "Research"
    res = on_page("RESEARCH")
    steps: list[Step] = [
        open_page("RESEARCH"),
        inventory_step(page, res),
        view_steps(page, "results", attr("research_workspace.results_table"), rows=2, rapid=4),
    ]

    def choose_tracks(c: Context) -> None:
        _core, widgets, _test = _qt()
        for button in page_widget(c, "RESEARCH").findChildren(widgets.QPushButton):
            if button.isVisible() and button.text() == "Choose Tracks in Library":
                c.touched.add("Choose Tracks in Library")
                button.click()
                return
        raise LookupError("no Choose Tracks in Library")

    steps.append(
        Step(page, "Choose Tracks in Library", choose_tracks, expect=shown("LIBRARY"), timeout=60)
    )
    steps.append(open_page("RESEARCH"))
    return steps


# -- Analytics --------------------------------------------------------------------------------


def _analytics_ready(context: Context, _index: int = 0) -> Any:
    workspace = context.window.analytics_workspace
    if workspace.reading:
        return False
    if _exists(context, "analyticsRetryButton", visible_only=True):
        return Fail("error shown (Try again)")
    return f"status: {workspace.status_label.text()[:80]}"


def analytics_steps(context: Context) -> list[Step]:
    page = "Analytics"
    ana = on_page("ANALYTICS")

    ready_no_error = _analytics_ready

    steps: list[Step] = [
        open_page("ANALYTICS", ready_no_error, timeout=300),
        inventory_step(page, ana, "overview"),
        tab_steps(page, "tabs", named("analyticsTabBar", ana), ready=ready_no_error, timeout=300),
    ]
    for name, label in (
        ("analyticsFoldersButton", "Folders filter"),
        ("analyticsGenresButton", "Genres filter"),
        ("analyticsYearsButton", "Years filter"),
    ):
        steps.append(popup_menu(page, f"{label} menu (opened and closed)", named(name, ana)))
    steps.append(
        popup_menu(page, "Export menu (opened and closed)", named("analyticsExportButton", ana))
    )
    steps.append(Step(page, "chart Table switches", None, expand=_chart_table_steps))

    def export(kind: str) -> Callable[[Context], Any]:
        def action(c: Context) -> None:
            target = (
                c.output.folder / f"analytics-{c.window.analytics_workspace.current_tab()}.{kind}"
            )
            method = getattr(c.window.analytics_workspace, f"export_tab_{kind}")
            c.memo[f"export:{kind}"] = method(target)

        return action

    steps.append(
        Step(
            page,
            "export this tab as CSV (to the run folder)",
            export("csv"),
            expect=lambda c: (
                bool(c.memo.get("export:csv")) and Path(c.memo["export:csv"]).is_file()
            ),
            timeout=30,
        )
    )
    steps.append(
        Step(
            page,
            "export this tab's charts as PNG (to the run folder)",
            export("png"),
            expect=lambda c: (
                bool(c.memo.get("export:png")) and Path(c.memo["export:png"]).is_file()
            ),
            timeout=60,
        )
    )
    steps.append(Step(page, "See tracks (drill-down)", None, expand=_drill_steps))
    if context.args.captures:
        steps.append(capture_step(page, "analytics"))
    return steps


def _chart_table_steps(context: Context) -> list[Step]:
    page = "Analytics"
    _core, widgets, _test = _qt()
    buttons = [
        b
        for b in page_widget(context, "ANALYTICS").findChildren(
            widgets.QAbstractButton, "chartTableButton"
        )
        if b.isVisible()
    ]
    steps = []
    for number in range(min(len(buttons), 2 if context.quick else 6)):

        def toggle(c: Context, number: int = number) -> None:
            found = [
                b
                for b in page_widget(c, "ANALYTICS").findChildren(
                    widgets.QAbstractButton, "chartTableButton"
                )
                if b.isVisible()
            ]
            c.touched.add("chartTableButton")
            found[number].click()

        steps.append(Step(page, f"chart {number + 1}: Table", toggle, expect=lambda c: True))
        steps.append(Step(page, f"chart {number + 1}: chart again", toggle, expect=lambda c: True))
    return steps or [Step(page, "chart Table switches: none shown", None)]


def _drill_steps(context: Context) -> list[Step]:
    page = "Analytics"
    _core, widgets, _test = _qt()
    buttons = [
        b
        for b in page_widget(context, "ANALYTICS").findChildren(
            widgets.QAbstractButton, "chartDrillButton"
        )
        if b.isVisible() and b.isEnabled()
    ]
    if not buttons:
        return [Step(page, "See tracks: no drill-down shown", None)]
    text = buttons[0].text()

    def drill(c: Context) -> None:
        found = [
            b
            for b in page_widget(c, "ANALYTICS").findChildren(
                widgets.QAbstractButton, "chartDrillButton"
            )
            if b.isVisible() and b.isEnabled()
        ]
        c.touched.add(f"chartDrillButton|{found[0].text()}")
        found[0].click()

    return [
        Step(
            page,
            f"drill-down {text!r}",
            drill,
            expect=lambda c: not shown("ANALYTICS")(c),
            timeout=120,
            settle=2,
        ),
        open_page("ANALYTICS"),
    ]


# -- Settings ---------------------------------------------------------------------------------


def settings_steps(context: Context) -> list[Step]:
    page = "Settings"
    st = on_page("SETTINGS")
    steps: list[Step] = [
        open_page(
            "SETTINGS", lambda c: c.window.settings_workspace.group_index.count() > 0, timeout=120
        ),
        inventory_step(page, st, "settings"),
    ]

    def results_or_status(c: Context) -> Any:
        workspace = c.window.settings_workspace
        return workspace.search_results.isVisible() and workspace.search_results.count() > 0

    for query, label in (
        ("backup", "matching query 'backup'"),
        ("too long", "phrase 'too long'"),
        (NO_MATCH_QUERY, "no-match query"),
    ):

        def no_results(c: Context) -> Any:
            workspace = c.window.settings_workspace
            return workspace.search_results.count() == 0 and bool(workspace.search_status.text())

        steps.append(
            Step(
                page,
                f"search: {label}",
                type_text(attr("settings_workspace.search_box"), query),
                expect=no_results if query == NO_MATCH_QUERY else results_or_status,
                timeout=15,
            )
        )

    def open_first(c: Context) -> None:
        type_text(attr("settings_workspace.search_box"), "backup")(c)
        results = c.window.settings_workspace.search_results
        if results.currentItem() is None:
            results.setCurrentRow(0)
        c.window.settings_workspace._open_current_search_result()

    steps.append(
        Step(
            page,
            "search: open the first result",
            open_first,
            expect=lambda c: c.window.settings_workspace.search_status.text().startswith("Opened"),
            timeout=15,
        )
    )
    steps.append(
        Step(
            page,
            "search: clear",
            type_text(attr("settings_workspace.search_box"), ""),
            expect=lambda c: not c.window.settings_workspace.search_results.isVisible(),
            timeout=10,
        )
    )
    steps.append(Step(page, "sections", None, expand=_settings_sections))
    steps.append(Step(page, "information buttons", None, expand=_settings_info_buttons))
    steps.append(
        click(
            page,
            "Always show advanced: on",
            attr("settings_workspace.show_advanced_box"),
            expect=lambda c: c.window.settings_workspace.show_advanced_box.isChecked(),
            db_write=True,
        )
    )
    steps.append(
        click(
            page,
            "Always show advanced: off",
            attr("settings_workspace.show_advanced_box"),
            expect=lambda c: not c.window.settings_workspace.show_advanced_box.isChecked(),
            db_write=True,
        )
    )
    steps += _settings_save_steps()
    if context.args.captures:
        steps.append(capture_step(page, "settings"))
    return steps


def _settings_sections(context: Context) -> list[Step]:
    page = "Settings"
    index = context.window.settings_workspace.group_index
    steps = []
    for row in range(index.count()):
        title = index.item(row).text()

        def choose(c: Context, row: int = row) -> None:
            c.window.settings_workspace.group_index.setCurrentRow(row)

        def opened(c: Context, row: int = row) -> Any:
            workspace = c.window.settings_workspace
            return (
                workspace.group_index.currentRow() == row
                and workspace._groups[row].scroll.isVisible()
            )

        steps.append(
            Step(page, f"section {title!r}", choose, expect=opened, timeout=30, settle=0.6)
        )

        def advanced(c: Context, row: int = row) -> None:
            toggle = _advanced_toggle(c, row)
            if toggle is None:
                return  # no panel of this group has advanced rows
            c.touched.add(toggle.objectName())
            toggle.click()

        def advanced_open(c: Context, row: int = row) -> bool:
            toggle = _advanced_toggle(c, row)
            return toggle is None or toggle.isChecked()

        def advanced_closed(c: Context, row: int = row) -> bool:
            toggle = _advanced_toggle(c, row)
            return toggle is None or not toggle.isChecked()

        steps.append(
            Step(
                page,
                f"section {title!r}: Advanced open",
                advanced,
                expect=advanced_open,
                timeout=15,
            )
        )
        steps.append(
            Step(
                page,
                f"section {title!r}: Advanced close",
                advanced,
                expect=advanced_closed,
                timeout=15,
            )
        )
        if row == 0:
            steps.append(
                Step(
                    page,
                    f"section {title!r}: scroll to the end",
                    None,
                    expand=lambda c, row=row: _settings_scroll(c, row),
                )
            )
    return steps


def _advanced_toggle(context: Context, row: int) -> Any:
    """The Advanced toggle of group ``row``'s first panel that has one (0.8.60 moved Advanced
    from the group into each panel); None when no panel of the group has advanced rows."""

    group = context.window.settings_workspace._groups[row]
    toggle = getattr(group, "toggle", None)  # before 0.8.60: one toggle per group
    if toggle is not None:
        return toggle
    for card in getattr(group, "sections", {}).values():
        if getattr(card, "toggle", None) is not None:
            return card.toggle
    return None


def _settings_scroll(context: Context, row: int) -> list[Step]:
    page = "Settings"
    sequence = []
    for number in range(1, 11):

        def jump(c: Context, number: int = number) -> None:
            bar = c.window.settings_workspace._groups[row].scroll.verticalScrollBar()
            bar.setValue(bar.maximum() * number // 10)

        sequence.append((jump, 0.03))
    return [
        Step(
            page,
            "scroll the first section to the end",
            None,
            expect=lambda c: True,
            sequence=sequence,
        )
    ]


def _settings_info_buttons(context: Context) -> list[Step]:
    page = "Settings"
    _core, widgets, _test = _qt()
    buttons = [
        b
        for b in page_widget(context, "SETTINGS").findChildren(widgets.QAbstractButton)
        if b.objectName().endswith("InfoButton") and b.isVisible()
    ]
    steps = []

    def details_shown(c: Context) -> Any:
        panel = c.window.help_panel
        if panel.isVisible() and panel.page_kind == "setting":
            return "shown in Help"
        return Fail(f"Help {'open' if panel.isVisible() else 'closed'}, page {panel.page_kind}")

    for button in buttons[: 3 if context.quick else 8]:
        name = button.objectName()
        steps.append(
            click(
                page,
                f"information: {name.removesuffix('InfoButton')}",
                named(name),
                expect=details_shown,
                timeout=15,
            )
        )
    if steps:
        steps.append(
            Step(
                page,
                "close the information (Help)",
                lambda c: c.window.help_panel.close_panel(),
                expect=lambda c: not c.window.help_panel.isVisible(),
            )
        )
    return steps or [Step(page, "information buttons: none visible", None)]


def _settings_save_steps() -> list[Step]:
    """Synthetic sandbox only: change one harmless setting, Save, then put it back and Save."""

    page = "Settings"

    def flip(c: Context) -> None:
        box = c.window.settings_controls.default_recursive_setting
        c.memo["settings:recursive"] = box.isChecked()
        c.window.settings_workspace.group_index.setCurrentRow(0)
        box.click()

    def dirty(c: Context) -> Any:
        return c.window.settings_form.has_unsaved_settings()

    def save(c: Context) -> None:
        c.window.settings_workspace.save_button.click()

    def saved(c: Context) -> Any:
        return not c.window.settings_form.has_unsaved_settings()

    def restore(c: Context) -> None:
        box = c.window.settings_controls.default_recursive_setting
        if box.isChecked() != c.memo.get("settings:recursive", True):
            box.click()

    return [
        Step(page, "change 'Include subfolders' (unsaved)", flip, expect=dirty, db_write=True),
        Step(page, "Save", save, expect=saved, timeout=30, settle=1.5, db_write=True),
        Step(page, "put 'Include subfolders' back", restore, expect=dirty, db_write=True),
        Step(page, "Save again", save, expect=saved, timeout=30, settle=1.5, db_write=True),
        Step(page, "change it, then Discard", flip, expect=dirty, db_write=True),
        Step(
            page,
            "Discard",
            lambda c: c.window.settings_workspace.discard_button.click(),
            expect=saved,
            timeout=15,
            db_write=True,
        ),
    ]


# -- Help: the full guide ---------------------------------------------------------------------


def documentation_steps(context: Context) -> list[Step]:
    page = "Help"
    steps: list[Step] = [
        Step(
            page,
            "open the full guide",
            lambda c: c.window.navigation_controller.show_documentation("overview"),
            expect=shown("DOCUMENTATION"),
            timeout=60,
            settle=2,
        ),
        inventory_step(page, on_page("DOCUMENTATION"), "full guide"),
        Step(page, "guide sections", None, expand=_guide_sections),
    ]

    def follow_link(c: Context) -> None:
        link = named("documentationWorkspaceLink", on_page("DOCUMENTATION"))(c)
        c.touched.add("documentationWorkspaceLink")
        link.click()

    steps.append(
        Step(
            page,
            "a guide link to a workspace",
            follow_link,
            expect=lambda c: not shown("DOCUMENTATION")(c),
            timeout=60,
        )
    )

    def settings_link(c: Context) -> None:
        c.window.navigation_controller.show_documentation("overview")
        link = named("documentationSettingsLink", on_page("DOCUMENTATION"))(c)
        c.touched.add("documentationSettingsLink")
        link.click()

    steps.append(
        Step(page, "a guide link to a setting", settings_link, expect=shown("SETTINGS"), timeout=60)
    )
    return steps


def _guide_sections(context: Context) -> list[Step]:
    from PySide6.QtCore import Qt

    from beatneat.ui.documentation_workspace import SECTION_ORDER

    page = "Help"
    stride = max(1, len(SECTION_ORDER) // 8) if context.quick else 1
    steps = []
    for address in SECTION_ORDER[::stride]:

        def choose(c: Context, destination: str = address) -> None:
            c.window.documentation_workspace.open_section(destination)

        def selected(c: Context, destination: str = address) -> bool:
            item = c.window.documentation_workspace.contents.currentItem()
            return item is not None and item.data(0, Qt.ItemDataRole.UserRole) == destination

        steps.append(
            Step(
                page,
                f"guide section {address!r}",
                choose,
                expect=selected,
                timeout=30,
                settle=0.25,
            )
        )
    return steps


# -- Writes (0.8.35, --writes: the synthetic sandbox only) -----------------------------------
#
# Each write scenario: choose the files (and remember what the write should make of them), take
# their SHA-256 and the journals' high-water marks, run the write the way a user does (its
# confirmation is pressed by the sentinel), check the result on disk and in the database, then
# Undo it the way a user does and check that every file's bytes are back (SHA-256).

WRITE_JOURNALS: dict[str, str] = {
    "file": "file_transaction_events",
    "bulk": "bulk_file_transaction_events",
    "artwork": "artwork_transaction_events",
    "rename": "filename_rename_events",
    "recovery": "duplicate_recovery_events",
    "repair": "audio_repair_events",
    "lossless": "lossless_conversion_events",
    "decisions": "review_decisions",
    "reviewer": "reviewer_decisions",
    "inventory": "inventory_records",
    "runs": "identification_runs",
    "operations": "operation_runs",
    "scans": "scan_jobs",
}
_TERMINAL = ("COMMITTED", "RECOVERED_COMMITTED")
_ANY_DIALOG = (Accept(lambda _dialog: True),)


def _ro(context: Context) -> Any:
    import sqlite3

    return sqlite3.connect(f"file:{context.sandbox.database}?mode=ro", uri=True, timeout=60)


def _columns_of(connection: Any, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]


def journal_marks(context: Context) -> dict[str, int]:
    """Each journal's highest sequence (or rowid) now."""

    marks: dict[str, int] = {}
    with contextlib.closing(_ro(context)) as connection:
        for key, table in WRITE_JOURNALS.items():
            key_column = "sequence" if "sequence" in _columns_of(connection, table) else "rowid"
            marks[key] = int(
                connection.execute(
                    f'SELECT COALESCE(MAX({key_column}), 0) FROM "{table}"'
                ).fetchone()[0]
            )
    return marks


def journal_since(context: Context, key: str, mark: int) -> list[dict[str, Any]]:
    """The rows a journal gained after ``mark`` (operation, event, kind and state columns)."""

    table = WRITE_JOURNALS[key]
    with contextlib.closing(_ro(context)) as connection:
        columns = _columns_of(connection, table)
        key_column = "sequence" if "sequence" in columns else "rowid"
        wanted = [
            name
            for name in (
                "operation_id",
                "event_type",
                "transaction_kind",
                "decision",
                "kind",
                "status",
                "path",
                "source_path",
                "final_disposition",
            )
            if name in columns
        ]
        selected = ", ".join([key_column, *wanted])
        rows = connection.execute(
            f'SELECT {selected} FROM "{table}" WHERE {key_column} > ? ORDER BY {key_column}',
            (mark,),
        ).fetchall()
    return [dict(zip([key_column, *wanted], row, strict=True)) for row in rows]


def _committed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("event_type") in _TERMINAL]


def file_sha256(path: str | Path) -> str | None:
    import hashlib

    try:
        with _REAL_OPEN(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def _record_rows(context: Context, paths: Iterable[str]) -> dict[str, tuple[Any, ...]]:
    """path -> (id, path, title, artist, album, status) for the inventory rows of ``paths``."""

    found: dict[str, tuple[Any, ...]] = {}
    with contextlib.closing(_ro(context)) as connection:
        for path in paths:
            row = connection.execute(
                "SELECT id, path, title, artist, album, status FROM inventory_records WHERE "
                "normalized_path = ?",
                (os.path.normcase(os.path.abspath(path)),),
            ).fetchone()
            if row is not None:
                found[path] = tuple(row)
    return found


def _rows_by_id(context: Context, ids: Iterable[int]) -> dict[int, tuple[Any, ...]]:
    with contextlib.closing(_ro(context)) as connection:
        return {
            int(row[0]): tuple(row)
            for row in (
                connection.execute(
                    "SELECT id, path, title, artist, album, status FROM inventory_records "
                    "WHERE id = ?",
                    (record_id,),
                ).fetchone()
                for record_id in ids
            )
            if row is not None
        }


def _file_title(path: str) -> str | None:
    import mutagen

    try:
        tags = mutagen.File(path, easy=True)
    except Exception:
        return None
    if tags is None or not tags.get("title"):
        return None
    return str(tags["title"][0])


def _writes_idle(context: Context) -> Any:
    """No write, job or confirmation is running (the step's write has ended)."""

    window = context.window
    for name in ("_file_preflight_thread", "_file_mutation_thread"):
        if getattr(window, name, None) is not None:
            return Fail(f"{name.strip('_').replace('_', ' ')} still runs")
    if window._has_active_job():
        return Fail("a job still runs")
    return True


@dataclass(frozen=True)
class UndoPath:
    """How a user undoes a write: open the place (a page), wait until its Undo is ready (built
    in the background, enabled), press it."""

    label: str
    open: Callable[[Context], Any]
    ready: Check
    press: Callable[[Context], Any]


def _enabled_named(name: str) -> Check:
    def ready(context: Context) -> Any:
        for widget in context.window.findChildren(_qt()[1].QPushButton, name):
            if widget.isVisible() and widget.isEnabled():
                return True
        return Fail(f"no enabled {name} shown yet")

    return ready


def _press_named(name: str) -> Callable[[Context], Any]:
    def press(context: Context) -> None:
        for widget in context.window.findChildren(_qt()[1].QPushButton, name):
            if widget.isVisible() and widget.isEnabled():
                _touch(context, widget)
                widget.click()
                return
        raise LookupError(f"no enabled {name}")

    return press


def _attribute(path: str) -> Callable[[Context], Any]:
    def get(context: Context) -> Any:
        value: Any = context.window
        for part in path.split("."):
            value = getattr(value, part)
        return value

    return get


def _attribute_ready(path: str) -> Check:
    def ready(context: Context) -> Any:
        widget = _attribute(path)(context)
        return True if widget.isEnabled() else Fail(f"disabled: {widget.toolTip()[:160]}")

    return ready


def _attribute_press(path: str) -> Callable[[Context], Any]:
    def press(context: Context) -> None:
        widget = _attribute(path)(context)
        _touch(context, widget)
        widget.click()

    return press


HOME_UNDO = UndoPath(
    "Undo from Home", go("HOME"), _enabled_named("homeUndoButton"), _press_named("homeUndoButton")
)
ACTIVITY_UNDO = UndoPath(
    "Undo from an Activity row",
    go("ACTIVITY"),
    _enabled_named("activityUndoButton"),
    _press_named("activityUndoButton"),
)


def activity_undo_for(words: tuple[str, ...], label: str) -> UndoPath:
    """The Undo of the Activity row whose title holds one of ``words`` (case-insensitive);
    the check lists the rows that do offer an Undo while none matches."""

    def matching(context: Context) -> list[Any]:
        found = []
        for widget in context.window.findChildren(_qt()[1].QPushButton, "activityUndoButton"):
            name = widget.accessibleName().casefold()
            if widget.isVisible() and widget.isEnabled() and any(w in name for w in words):
                found.append(widget)
        return found

    def ready(context: Context) -> Any:
        if matching(context):
            return True
        names = [
            w.accessibleName()[:60]
            for w in context.window.findChildren(_qt()[1].QPushButton, "activityUndoButton")
            if w.isVisible()
        ]
        return Fail(f"no Activity row about {words} offers Undo; rows with Undo: {names[:4]}")

    def press(context: Context) -> None:
        widgets = matching(context)
        if not widgets:
            raise LookupError("no matching Activity Undo")
        _touch(context, widgets[0])
        widgets[0].click()

    return UndoPath(label, go("ACTIVITY"), ready, press)


def button_undo(label: str, path: str, page: str | None = None) -> UndoPath:
    """An Undo button reached by its window attribute (on ``page``, opened first)."""

    return UndoPath(
        label,
        go(page) if page else (lambda _context: None),
        _attribute_ready(path),
        _attribute_press(path),
    )


@dataclass
class WriteScenario:
    """One write and its Undo (see the section comment)."""

    page: str
    title: str
    # GUI thread: choose the files and return {path: what the write should make of it}.
    choose: Callable[[Context], dict[str, Any]]
    act: Callable[[Context], Any]
    # Off the GUI thread: (context, key) -> True/detail or Fail; key's memo has the state.
    verify: Callable[[Context, str], Any]
    undo: UndoPath | None = None
    accept: tuple[Accept, ...] = _ANY_DIALOG
    timeout: float = 600
    # How the Undo is checked: every chosen file's bytes back at its first path.
    restore_bytes: bool = True
    # Extra files whose bytes the Undo must also restore (GUI thread, after choose).
    also: Callable[[Context], list[str]] | None = None
    # A step before the write (Approve, for an Apply of approved proposals) and its result.
    prepare: Callable[[Context], Any] | None = None
    prepared: Check | None = None
    prepare_label: str = "prepare"


def _confirmed_then_idle(context: Context) -> Any:
    """The write's confirmation was pressed (it can open seconds after the click, once the
    write's preflight ends; the step's accept rules stay on until then) and the write ended."""

    if not context.accepted:
        return Fail("waiting for the write's confirmation")
    return _writes_idle(context)


def _refuse(why: str) -> None:
    raise RuntimeError(why)


def scenario_steps(scenario: WriteScenario) -> list[Step]:
    page, title = scenario.page, scenario.title
    key = f"write:{title}"

    def chosen(c: Context) -> Any:
        # The chooser runs in the check, so one waiting for a background read (a filter) is
        # asked again (it raises LookupError until the rows are there).
        if not c.memo.get(key, {}).get("wanted"):
            c.memo[key] = {"wanted": scenario.choose(c)}
            if scenario.also is not None:
                c.memo[key]["also"] = scenario.also(c)
        wanted = c.memo[key]["wanted"]
        return f"{len(wanted)} files" if wanted else Fail("nothing to write was found")

    def before(c: Context) -> Any:
        state = c.memo.get(key, {})
        if not state.get("wanted"):
            raise StepFailed("nothing was chosen; the scenario stops")
        paths = [*state["wanted"], *state.get("also", [])]
        state["before"] = {path: file_sha256(path) for path in paths}
        state["records"] = _record_rows(c, paths)
        state["marks"] = journal_marks(c)
        missing = [p for p, digest in state["before"].items() if digest is None]
        if missing:
            raise StepFailed(f"{len(missing)} chosen files do not exist: {missing[:2]}")
        return f"{len(paths)} files hashed; journal marks taken"

    def write(c: Context) -> None:
        if key not in c.memo or "before" not in c.memo[key]:
            raise RuntimeError("the files were not chosen")
        scenario.act(c)

    def checked(c: Context) -> Any:
        value = scenario.verify(c, key)
        if value:
            c.memo[key]["written"] = True
        return value

    steps = [
        Step(page, f"{title}: choose the files", None, expect=chosen, timeout=120, file_write=True),
    ]
    if scenario.prepare is not None:
        steps.append(
            Step(
                page,
                f"{title}: {scenario.prepare_label}",
                lambda c: (
                    scenario.prepare(c)  # type: ignore[misc]
                    if c.memo.get(key, {}).get("wanted")
                    else _refuse("nothing was chosen; the scenario stops")
                ),
                expect=scenario.prepared,
                accept=_ANY_DIALOG,
                timeout=120,
                settle=0.5,
                file_write=True,
            )
        )
    steps += [
        Step(
            page,
            f"{title}: before (SHA-256, journal marks)",
            None,
            expect=before,
            off_gui=True,
            timeout=60,
            settle=0.05,
            file_write=True,
        ),
        Step(
            page,
            title,
            write,
            expect=_confirmed_then_idle,
            accept=scenario.accept,
            timeout=scenario.timeout,
            settle=1.0,
            file_write=True,
        ),
        Step(
            page,
            f"{title}: the status line after the write",
            None,
            expect=lambda c: c.window.status_label.text()[:240] or "(empty)",
            timeout=5,
            settle=0.05,
            inventory=True,
            file_write=True,
        ),
        Step(
            page,
            f"{title}: check the files and the database",
            None,
            expect=checked,
            off_gui=True,
            timeout=180,
            settle=0.05,
            file_write=True,
        ),
    ]
    if scenario.undo is None:
        return steps

    def undo_marks(c: Context) -> Any:
        if not c.memo.get(key, {}).get("written"):
            raise StepFailed("the write was not verified; nothing to undo")
        c.memo[key]["undo_marks"] = journal_marks(c)
        return "journal marks taken"

    undo_path = scenario.undo

    def undo_open(c: Context) -> None:
        if not c.memo.get(key, {}).get("written"):
            raise RuntimeError("the write was not verified; nothing to undo")
        undo_path.open(c)

    def undo(c: Context) -> None:
        if not c.memo.get(key, {}).get("written"):
            raise RuntimeError("the write was not verified; its Undo is not pressed")
        undo_path.press(c)
        c.memo[key]["undo_pressed"] = True

    def restored(c: Context) -> Any:
        state = c.memo[key]
        if not state.get("undo_pressed"):
            raise StepFailed("the Undo was not pressed")
        before_digests = state["before"]
        if not scenario.restore_bytes:
            return "no bytes to restore"
        differing = [path for path, digest in before_digests.items() if file_sha256(path) != digest]
        if differing:
            return Fail(
                f"{len(differing)} of {len(before_digests)} files differ from before: "
                f"{[Path(p).name for p in differing[:3]]}"
            )
        undo_rows = []
        for journal in ("file", "bulk", "artwork", "rename", "recovery", "repair", "lossless"):
            undo_rows += journal_since(c, journal, state["undo_marks"][journal])
        return (
            f"{len(before_digests)} files byte-identical to before (SHA-256); "
            f"{len(undo_rows)} journal rows written by the Undo"
        )

    label = undo_path.label
    steps += [
        Step(
            page,
            f"{title}: {label}: open (its Undo ready)",
            undo_open,
            expect=undo_path.ready,
            timeout=120,
            settle=0.3,
            file_write=True,
        ),
        Step(
            page,
            f"{title}: {label} (marks)",
            None,
            expect=undo_marks,
            off_gui=True,
            timeout=60,
            settle=0.05,
            file_write=True,
        ),
        Step(
            page,
            f"{title}: {label}",
            undo,
            expect=_confirmed_then_idle,
            accept=_ANY_DIALOG,
            timeout=scenario.timeout,
            settle=1.0,
            file_write=True,
        ),
        Step(
            page,
            f"{title}: {label} restored the bytes (SHA-256)",
            None,
            expect=restored,
            off_gui=True,
            timeout=180,
            settle=0.05,
            file_write=True,
        ),
    ]
    return steps


# -- the checks the scenarios share


def changed_and_committed(
    journals: tuple[str, ...] = ("file", "bulk"),
    *,
    titles: bool = True,
    minimum: int | None = None,
) -> Callable[[Context, str], Any]:
    """Files rewritten in place: a committed event in ``journals``, every chosen file's bytes
    changed (at least ``minimum`` of them), its title tag and its inventory row now the
    proposed title (``titles``)."""

    def verify(c: Context, key: str) -> Any:
        state = c.memo[key]
        rows: list[dict[str, Any]] = []
        for journal in journals:
            rows += journal_since(c, journal, state["marks"][journal])
        committed = _committed(rows) or [r for r in rows if "event_type" not in r]
        if not committed:
            return Fail(f"no committed write yet ({len(rows)} journal rows)")
        wanted: dict[str, Any] = state["wanted"]
        changed = [p for p in wanted if file_sha256(p) != state["before"][p]]
        need = len(wanted) if minimum is None else minimum
        if len(changed) < need:
            return Fail(f"{len(changed)} of {len(wanted)} files changed")
        detail = f"{len(committed)} committed events; {len(changed)} of {len(wanted)} files changed"
        if titles:
            records = _record_rows(c, wanted)
            wrong = []
            for path, proposed in wanted.items():
                if not proposed or path not in changed:
                    continue
                tag = _file_title(path)
                row_title = records.get(path, (None, None, None))[2]
                if (tag or "").casefold() != str(proposed).casefold() or (
                    row_title or ""
                ).casefold() != str(proposed).casefold():
                    wrong.append((Path(path).name, tag, row_title, proposed))
            if wrong:
                raise StepFailed(f"written values differ from the proposal: {wrong[:2]}")
            detail += "; the file tags and the inventory rows hold the proposed titles"
        return detail

    return verify


def renamed(journals: tuple[str, ...] = ("rename", "file")) -> Callable[[Context, str], Any]:
    """Files renamed (bytes kept): a committed event, the old path gone, the row's new path
    holding the same bytes."""

    def verify(c: Context, key: str) -> Any:
        state = c.memo[key]
        rows: list[dict[str, Any]] = []
        for journal in journals:
            rows += journal_since(c, journal, state["marks"][journal])
        if not (_committed(rows) or rows):
            return Fail("no rename recorded yet")
        records = state["records"]
        now = _rows_by_id(c, [records[p][0] for p in state["wanted"] if p in records])
        moved = []
        for path in state["wanted"]:
            record = records.get(path)
            if record is None:
                raise StepFailed(f"no inventory row for {Path(path).name}")
            new_path = now.get(record[0], (None, path))[1]
            if os.path.normcase(new_path) == os.path.normcase(path):
                return Fail(f"{Path(path).name} not renamed yet")
            if os.path.exists(path) and os.path.normcase(path) != os.path.normcase(new_path):
                raise StepFailed(f"the old path still exists: {Path(path).name}")
            if file_sha256(new_path) != state["before"][path]:
                raise StepFailed(f"the renamed file's bytes changed: {Path(new_path).name}")
            moved.append(Path(new_path).name)
        return f"{len(moved)} renamed, bytes kept (for example {moved[0]!r})"

    return verify


def _recovery_rows(context: Context, mark: int) -> list[dict[str, Any]]:
    with contextlib.closing(_ro(context)) as connection:
        rows = connection.execute(
            "SELECT event_type, payload_document FROM duplicate_recovery_events WHERE sequence > ? "
            "AND event_type = 'COMPLETED'",
            (mark,),
        ).fetchall()
    return [{"event_type": row[0], "payload_document": row[1]} for row in rows]


def moved_to_recovery() -> Callable[[Context, str], Any]:
    """Files removed into the sandbox's recovery folder: gone from their path, a recovery
    journal row, the same bytes in the recovery folder, the inventory row no longer current."""

    def verify(c: Context, key: str) -> Any:
        state = c.memo[key]
        rows = journal_since(c, "recovery", state["marks"]["recovery"])
        rows += journal_since(c, "file", state["marks"]["file"])
        if not rows:
            return Fail("no removal recorded yet")
        still = [p for p in state["wanted"] if os.path.exists(p)]
        if still:
            removed = [
                str(
                    json.loads(str(row.get("payload_document") or "{}"))
                    .get("details", {})
                    .get("path")
                )
                for row in _recovery_rows(c, state["marks"]["recovery"])
            ]
            pressed = [Path(p).name for p in c.memo.get("writes:recycle_selected", [])]
            return Fail(
                f"{len(still)} files still at their path: chosen {[Path(p).name for p in still]}; "
                f"selected when pressed {pressed}; removed {[Path(p).name for p in removed]}"
            )
        recovery = Path(c.sandbox.root) / "backups"
        wanted_digests = {state["before"][p] for p in state["wanted"]}
        found = set()
        for folder, _dirs, names in os.walk(recovery):
            for name in names:
                digest = file_sha256(os.path.join(folder, name))
                if digest in wanted_digests:
                    found.add(digest)
        if found != wanted_digests:
            raise StepFailed(
                f"{len(wanted_digests - found)} removed files are not in the recovery folder"
            )
        current = _record_rows(c, state["wanted"])
        live = [p for p, row in current.items() if row[5] not in ("unavailable",)]
        detail = (
            f"{len(state['wanted'])} files moved into the sandbox's recovery folder (same bytes); "
            f"{len(rows)} journal rows"
        )
        if live:
            detail += f"; {len(live)} inventory rows still current"
        return detail

    return verify


# -- the scenarios


def _review_items(
    context: Context, wanted: int, skip: set[str], state: str = "required", contains: str = ""
) -> list[tuple[int, Any]]:
    """Up to ``wanted`` queue rows waiting with changes (row, item), not in ``skip``."""

    window = context.window
    found = []
    for row in range(min(_rows(window.review_page.review_table.model()), 20_000)):
        try:
            item = window.review_queue_controller.review_item_at_row(row)
        except (IndexError, LookupError):
            continue
        if (
            str(item.review_state) == state
            and item.effective_change_state == "metadata_changes"
            and item.path not in skip
            and str(item.path).lower().endswith(".mp3")
            and contains.casefold() in str(item.path).casefold()
        ):
            found.append((row, item))
            if len(found) >= wanted:
                break
    return found


def _select_review_rows(context: Context, rows: list[int]) -> None:
    core, _widgets, _test = _qt()
    table = context.window.review_page.review_table
    model = table.model()
    selection = table.selectionModel()
    table.clearSelection()
    flags = (
        core.QItemSelectionModel.SelectionFlag.Select | core.QItemSelectionModel.SelectionFlag.Rows
    )
    if rows:
        # The current row without touching the selection (the view's own setCurrentIndex
        # clears a multi-row selection).
        selection.setCurrentIndex(
            model.index(rows[0], 0), core.QItemSelectionModel.SelectionFlag.NoUpdate
        )
    for row in rows:
        selection.select(model.index(row, 0), flags)


def _used(context: Context) -> set[str]:
    return context.memo.setdefault("writes:used", set())


def _select_chosen(context: Context, key: str) -> None:
    """Show Review and select the scenario's chosen rows again (after a visit elsewhere)."""

    if not shown("REVIEW")(context):
        go("REVIEW")(context)
    wanted = set(context.memo[key]["wanted"])
    rows = []
    for row in range(min(_rows(context.window.review_page.review_table.model()), 2000)):
        try:
            item = context.window.review_queue_controller.review_item_at_row(row)
        except (IndexError, LookupError):
            continue
        if str(item.path) in wanted:
            rows.append(row)
    _select_review_rows(context, rows)


def naming_steps(choose_template: bool) -> list[Step]:
    """Settings, naming: a template (Rename needs one; the sandbox keeps current paths), or
    back to keeping the current names; saved and checked in the database."""

    page = "Settings"
    memo = "settings:path_update_mode"

    def choose(c: Context) -> None:
        go("SETTINGS")(c)
        combo = c.window.settings_controls.naming_preset_setting
        _show_setting(c, combo)
        if choose_template:
            c.memo[memo] = {"original": combo.currentIndex()}
            target = next(
                index for index in range(combo.count()) if combo.itemData(index) != "keep_current"
            )
            c.memo[memo]["wanted"] = "standardized"
        else:
            target = c.memo.get(memo, {}).get("original", combo.findData("keep_current"))
            c.memo[memo]["wanted"] = "keep_current"
        _touch(c, combo)
        combo.setCurrentIndex(target)
        combo.activated.emit(target)
        _save_settings(c)

    label = "a naming template (for Rename)" if choose_template else "naming put back"
    return [
        Step(
            page,
            f"Settings: {label}, Save",
            choose,
            expect=_settings_saved,
            accept=_ANY_DIALOG,
            timeout=60,
            settle=1.0,
            db_write=True,
        ),
        Step(
            page,
            f"Settings: {label}: saved in the database",
            None,
            expect=_saved_as("path_update_mode", memo, "wanted"),
            off_gui=True,
            timeout=30,
            settle=0.05,
            db_write=True,
        ),
    ]


def _approved_and_applicable(context: Context) -> Any:
    """The selected proposal is approved and its Apply action is enabled."""

    page = context.window.review_page
    rows = _selected_rows(page.review_table)
    if not rows:
        return Fail("no row selected")
    item = context.window.review_queue_controller.review_item_at_row(rows[0])
    if str(item.review_state) != "approved":
        return Fail(f"state {item.review_state}")
    if not page.apply_selected_review_action.isEnabled():
        return Fail("Apply the selected changes is disabled")
    return "approved; Apply the selected changes enabled"


def _apply_bar_ready(context: Context) -> Any:
    """The Apply bar shows the approved proposals and its Apply is enabled."""

    workspace = context.window.review_workspace
    bar = workspace.findChild(_qt()[1].QPushButton, "reviewApplyApprovedButton")
    if bar is None or not bar.isVisible() or not bar.isEnabled():
        return Fail("the Apply bar is not shown yet")
    return "the Apply bar shows"


def _approved_paths(context: Context) -> list[str]:
    """Every proposal already approved (the Apply bar applies them too)."""

    with contextlib.closing(_ro(context)) as connection:
        rows = connection.execute(
            "SELECT path FROM inventory_records WHERE review_state = 'approved' AND status = 'ok'"
        ).fetchall()
    chosen = context.memo.get("writes:used", set())
    return [str(row[0]) for row in rows if str(row[0]) not in chosen and os.path.exists(row[0])]


def _choose_review(
    wanted: int, state: str = "required", contains: str = ""
) -> Callable[[Context], dict[str, Any]]:
    def choose(c: Context) -> dict[str, Any]:
        if not shown("REVIEW")(c):
            go("REVIEW")(c)
        items = _review_items(c, wanted, _used(c), state, contains)
        _select_review_rows(c, [row for row, _item in items])
        chosen = {str(item.path): item.proposed_title for _row, item in items}
        _used(c).update(chosen)
        return chosen

    return choose


def _library_filter_choose(query: str, count: int = 1) -> Callable[[Context], dict[str, Any]]:
    """Library tracks filtered by ``query`` (the filter reads in the background): select the
    first ``count`` rows not used yet."""

    def choose(c: Context) -> dict[str, Any]:
        if not shown("LIBRARY")(c):
            go("LIBRARY")(c)
        page = c.window.library_page
        inventory = c.window.inventory_model
        if page.inventory_search_box.text() != query:
            c.memo["writes:filter_reloads"] = inventory.shown_reloads
            page.inventory_search_box.setText(query)
            raise LookupError("the filter is reading")  # the step's check retries
        model = page.inventory_table.model()
        # The filter waits for typing to pause, then reads; its rows are shown when the model
        # counts one more shown reload (then the Library selects the first match).
        if inventory.reloading or inventory.shown_reloads <= c.memo.get(
            "writes:filter_reloads", -1
        ):
            raise LookupError("the filter is reading")
        paths = []
        rows = []
        for row in range(min(_rows(model), 200)):
            try:
                path = c.window.inventory_model.record_at(row).path
            except (IndexError, LookupError, AttributeError):
                continue
            if str(path) in _used(c) or not os.path.exists(str(path)):
                continue
            paths.append(str(path))
            rows.append(row)
            if len(paths) >= count:
                break
        table = page.inventory_table
        selected = [str(p) for p in c.window.library_actions_controller.selected_inventory_paths()]
        if selected and sorted(selected) == sorted(paths):
            # The files the app itself will act on (recorded only once its selection holds them,
            # as a reload of the filter's rows can land after a row is selected).
            _used(c).update(selected)
            return {path: None for path in selected}
        table.clearSelection()
        for row in rows:
            table.selectRow(row)
        raise LookupError("the selection is being applied")

    return choose


def _settings_now(context: Context) -> Any:
    """The saved settings, read from the sandbox database on the sweep thread."""

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.settings_repository import UserSettingsRepository

    factory = context.memo.get("writes:settings_factory")
    if factory is None:
        factory = create_session_factory(create_database(context.sandbox.database))
        context.memo["writes:settings_factory"] = factory
    with factory() as session:
        return UserSettingsRepository(session).load()


def _saved_as(field_name: str, memo: str, which: str) -> Check:
    def check(c: Context) -> Any:
        wanted = c.memo[memo][which]
        value = getattr(_settings_now(c), field_name)
        if str(value) != str(wanted):
            return Fail(f"{field_name} is {value!r}, not {wanted!r}")
        return f"{field_name} saved as {value!r}"

    return check


def _settings_saved(context: Context) -> Any:
    return not context.window.settings_form.has_unsaved_settings()


def _save_settings(context: Context) -> None:
    button = context.window.settings_workspace.save_button
    if button.isEnabled():
        button.click()


def settings_value_steps(context: Context) -> list[Step]:
    """Settings values (database writes): the starting profile, Text size and Row height, each
    chosen, saved, checked in the database, then put back and saved."""

    page = "Settings"
    steps: list[Step] = [
        open_page("SETTINGS", lambda c: c.window.settings_workspace.group_index.count() > 0)
    ]
    choices = (
        ("starting profile", "settings_workspace.profile_combo", "settings_starting_profile"),
        ("Text size", "settings_controls.font_size_setting", "font_size"),
        ("Row height", "settings_controls.row_height_setting", "table_row_height_mode"),
    )
    for label, path, field_name in choices:
        memo = f"settings:{field_name}"

        def choose(c: Context, path: str = path, memo: str = memo) -> None:
            combo = _attribute(path)(c)
            c.memo[memo] = {"original": combo.currentIndex(), "original_data": combo.currentData()}
            target = (combo.currentIndex() + 1) % combo.count()
            c.memo[memo]["chosen_data"] = combo.itemData(target)
            _show_setting(c, combo)
            _touch(c, combo)
            combo.setCurrentIndex(target)
            combo.activated.emit(target)

        def put_back(c: Context, path: str = path, memo: str = memo) -> None:
            combo = _attribute(path)(c)
            original = c.memo[memo]["original"]
            _show_setting(c, combo)
            combo.setCurrentIndex(original)
            combo.activated.emit(original)

        steps += [
            Step(
                page,
                f"{label}: choose another",
                choose,
                expect=lambda c: True,
                accept=_ANY_DIALOG,
                db_write=True,
            ),
            Step(
                page,
                f"{label}: Save",
                _save_settings,
                expect=_settings_saved,
                accept=_ANY_DIALOG,
                timeout=60,
                settle=1.5,
                db_write=True,
            ),
            Step(
                page,
                f"{label}: saved in the database",
                None,
                expect=_saved_as(field_name, memo, "chosen_data"),
                off_gui=True,
                timeout=30,
                settle=0.05,
                db_write=True,
            ),
            Step(
                page,
                f"{label}: put it back",
                put_back,
                expect=lambda c: True,
                accept=_ANY_DIALOG,
                db_write=True,
            ),
            Step(
                page,
                f"{label}: Save again",
                _save_settings,
                expect=_settings_saved,
                accept=_ANY_DIALOG,
                timeout=60,
                settle=1.5,
                db_write=True,
            ),
            Step(
                page,
                f"{label}: back in the database",
                None,
                expect=_saved_as(field_name, memo, "original_data"),
                off_gui=True,
                timeout=30,
                settle=0.05,
                db_write=True,
            ),
        ]
    return steps


def _show_setting(context: Context, widget: Any) -> None:
    """Open the Settings group that holds ``widget`` (and its Advanced part), as a user would."""

    workspace = context.window.settings_workspace
    for row, group in enumerate(workspace._groups):
        if group.scroll.isAncestorOf(widget):
            workspace.group_index.setCurrentRow(row)
            if not widget.isVisible() and not group.toggle.isChecked():
                group.toggle.click()
            return


def _new_songs(context: Context) -> Any:
    """Three new invented songs of 4 s in a new folder of the sandbox (for Add folder)."""

    module = _scale_module()
    folder = Path(context.sandbox.root) / "media" / f"added-{datetime.now():%H%M%S}"
    folder.mkdir(parents=True)
    paths = []
    for number in range(1, 4):
        tags = {
            "title": f"Added Song {number}",
            "artist": "The Sweep Testers",
            "album_artist": "The Sweep Testers",
            "album": "Added Today",
            "track_number": number,
            "track_total": 3,
            "date": "2026",
            "genre": "Indie",
        }
        path = folder / f"{number:02d} - Added Song {number}.mp3"
        with open(path, "xb") as handle:
            handle.write(module._id3_bytes(tags, None) + module._mpeg_audio(155))
        paths.append(str(path))
    context.memo["writes:added"] = {"folder": str(folder), "paths": paths}
    return f"3 new files in {folder.name}"


def _scan(context: Context) -> None:
    context.memo["writes:scan_marks"] = journal_marks(context)
    named("scanButton", on_page("LIBRARY"))(context).click()


def _scanned(context: Context) -> Any:
    marks = context.memo["writes:scan_marks"]
    jobs = journal_since(context, "scans", marks["scans"])
    if not jobs:
        return Fail("no scan job recorded yet")
    last = jobs[-1]
    if str(last.get("status", "")).lower() in ("running", "queued", "pending", "started"):
        return Fail(f"the scan is {last.get('status')}")
    added = journal_since(context, "inventory", marks["inventory"])
    return f"scan {last.get('status')}; {len(added)} new inventory rows"


def _folder_listed(context: Context) -> Any:
    """The new folder is a library folder, or inside one (then the next scan reads it)."""

    folder = Path(context.memo["writes:added"]["folder"])
    for root in context.window.scan_controller.roots_from_model():
        listed = Path(str(getattr(root, "path", root)))
        if os.path.normcase(str(folder)) == os.path.normcase(str(listed)):
            return "the folder is a library folder"
        if os.path.normcase(str(folder)).startswith(os.path.normcase(str(listed)) + os.sep):
            return f"the folder is inside the library folder {listed.name}"
    return Fail("the folder is not listed yet")


def _songs_read(context: Context) -> Any:
    records = _record_rows(context, context.memo["writes:added"]["paths"])
    if len(records) < 3:
        return Fail(f"{len(records)} of 3 new songs in the inventory")
    titles = sorted(str(row[2]) for row in records.values())
    return f"3 new songs read: {titles}"


def _add_folder(context: Context) -> None:
    folder = context.memo["writes:added"]["folder"]
    context.accept_rules = (
        Accept(lambda dialog: type(dialog).__name__ == "QFileDialog", choose=folder),
    )
    context.window.library_workspace.add_button.click()


def scan_steps(context: Context) -> list[Step]:
    """Scan now over the whole library, and Add folder (a new folder, then Scan now): reads of
    every file and database writes, at the sandbox's scale."""

    page = "Library"
    return [
        open_page("LIBRARY"),
        Step(
            page,
            "Scan now (the whole library)",
            _scan,
            expect=_writes_idle,
            timeout=3600,
            settle=2,
            db_write=True,
        ),
        Step(
            page,
            "Scan now: the scan job ended",
            None,
            expect=_scanned,
            off_gui=True,
            timeout=3600,
            settle=0.05,
            db_write=True,
        ),
        Step(
            page,
            "Add folder: three new songs in a new folder",
            None,
            expect=_new_songs,
            off_gui=True,
            timeout=30,
            settle=0.05,
            file_write=True,
        ),
        Step(
            page,
            "Add folder (its file dialog chooses the new folder)",
            _add_folder,
            expect=lambda c: True,
            timeout=30,
            file_write=True,
        ),
        Step(
            page,
            "Add folder: the folder is listed",
            None,
            expect=_folder_listed,
            timeout=30,
            settle=0.05,
            file_write=True,
        ),
        Step(
            page,
            "Scan now (reads the new folder)",
            _scan,
            expect=_writes_idle,
            timeout=3600,
            settle=2,
            file_write=True,
        ),
        Step(
            page,
            "Scan now: the new songs are in the inventory",
            None,
            expect=_songs_read,
            off_gui=True,
            timeout=600,
            settle=0.05,
            file_write=True,
        ),
    ]


def process_steps(context: Context) -> list[Step]:
    """Process to approval on three tracks ready to identify (the offline doubles answer):
    identification runs are recorded and the files' bytes stay as they were."""

    page = "Library"
    memo = "writes:process"

    def choose(c: Context) -> Any:
        if c.memo.get(memo, {}).get("paths"):
            return f"{len(c.memo[memo]['paths'])} tracks selected"
        if not shown("LIBRARY")(c):
            go("LIBRARY")(c)
        page_widget = c.window.library_page
        box = page_widget.inventory_pipeline_filter
        index = box.findText("Ready to identify")
        if box.currentIndex() != index:
            page_widget.inventory_search_box.setText("")
            box.setCurrentIndex(index)
            raise LookupError("the filter is reading")
        if getattr(c.window.inventory_model, "reloading", False):
            raise LookupError("the filter is reading")
        table = page_widget.inventory_table
        rows = list(range(min(3, _rows(table.model()))))
        if not rows:
            return Fail("no track is ready to identify")
        paths = [str(c.window.inventory_model.record_at(row).path) for row in rows]
        core, _widgets, _test = _qt()
        table.clearSelection()
        flags = (
            core.QItemSelectionModel.SelectionFlag.Select
            | core.QItemSelectionModel.SelectionFlag.Rows
        )
        for row in rows:
            table.selectionModel().select(table.model().index(row, 0), flags)
        c.memo[memo] = {"paths": paths}
        return f"{len(paths)} tracks selected"

    def before(c: Context) -> Any:
        state = c.memo[memo]
        state["before"] = {path: file_sha256(path) for path in state["paths"]}
        state["records"] = _record_rows(c, state["paths"])
        state["marks"] = journal_marks(c)
        return "hashed; journal marks taken"

    def process(c: Context) -> None:
        if memo not in c.memo or "marks" not in c.memo[memo]:
            raise RuntimeError("the tracks were not chosen")
        button = (
            named("processLibraryButton")(c)
            if _exists(c, "processLibraryButton", True)
            else (c.window.library_workspace.process_all_button)
        )
        if not button.isEnabled():
            raise RuntimeError(f"Process to approval is disabled: {button.toolTip()[:160]}")
        _touch(c, button)
        button.click()

    def processed(c: Context) -> Any:
        state = c.memo[memo]
        ids = {row[0] for row in state["records"].values()}
        runs = [row for row in journal_since(c, "runs", state["marks"]["runs"])]
        with contextlib.closing(_ro(c)) as connection:
            mine = [
                row
                for row in connection.execute(
                    "SELECT inventory_record_id, final_disposition FROM identification_runs "
                    "WHERE rowid > (SELECT COALESCE(MAX(rowid), 0) FROM identification_runs) - ?",
                    (len(runs) + 1,),
                ).fetchall()
                if row[0] in ids
            ]
        if not mine:
            return Fail(f"no identification run for the chosen tracks yet ({len(runs)} new runs)")
        changed = [p for p, digest in state["before"].items() if file_sha256(p) != digest]
        if changed:
            raise StepFailed(f"Process to approval changed {len(changed)} files")
        dispositions = sorted({str(row[1]) for row in mine})
        return (
            f"{len(mine)} identification runs for the chosen tracks ({', '.join(dispositions)}); "
            "the files' bytes are unchanged"
        )

    return [
        Step(
            page,
            "Process to approval: three tracks ready to identify",
            None,
            expect=choose,
            timeout=120,
            db_write=True,
        ),
        Step(
            page,
            "Process to approval: before (SHA-256, journal marks)",
            None,
            expect=before,
            off_gui=True,
            timeout=60,
            settle=0.05,
            db_write=True,
        ),
        Step(
            page,
            "Process to approval (offline doubles)",
            process,
            expect=_writes_idle,
            accept=_ANY_DIALOG,
            timeout=900,
            settle=2,
            db_write=True,
        ),
        Step(
            page,
            "Process to approval: runs recorded, files unchanged",
            None,
            expect=processed,
            off_gui=True,
            timeout=600,
            settle=0.05,
            db_write=True,
        ),
    ]


def _press_recycle(context: Context) -> None:
    """Library's Move to the Recycle Bin, noting which files the app holds selected right
    then (for the check's message)."""

    context.memo["writes:recycle_selected"] = [
        str(p) for p in context.window.library_actions_controller.selected_inventory_paths()
    ]
    _attribute_press("library_workspace.delete_button")(context)


def write_steps(context: Context) -> list[Step]:
    """Every file write the desktop offers that the synthetic sandbox can exercise."""

    if not context.writes:
        return [
            Step("Writes", "file writes: not run (needs --writes in the synthetic sandbox)", None)
        ]
    review = "Review"
    scenarios = [
        WriteScenario(
            review,
            "Approve and apply now (one proposal), Undo from Home",
            _choose_review(1),
            lambda c: c.window.review_page.approve_and_apply_now_action.trigger(),
            changed_and_committed(),
            undo=HOME_UNDO,
        ),
        WriteScenario(
            review,
            "Apply the selected changes (More menu), Undo from an Activity row",
            _choose_review(1),
            lambda c: c.window.review_page.apply_selected_review_action.trigger(),
            changed_and_committed(),
            undo=ACTIVITY_UNDO,
            prepare=lambda c: c.window.review_page.approve_button.click(),
            prepared=_approved_and_applicable,
            prepare_label="Approve (then the selected changes can be applied)",
        ),
        WriteScenario(
            review,
            "Approve three, then the Apply bar (every approved proposal), Undo the bulk write",
            _choose_review(3),
            _press_named("reviewApplyApprovedButton"),
            changed_and_committed(("file", "bulk")),
            undo=button_undo(
                "Undo the bulk write (Activity's journals)",
                "history_controller.undo_bulk_file_transaction_button",
                "ACTIVITY",
            ),
            prepare=lambda c: c.window.review_page.approve_button.click(),
            prepared=_apply_bar_ready,
            prepare_label="Approve the three (the Apply bar shows)",
            also=_approved_paths,
        ),
        WriteScenario(
            review,
            "Rename only (More menu), Undo the rename",
            _choose_review(1, contains="\\track"),
            lambda c: c.window.review_page.rename_selected_review_action.trigger(),
            renamed(),
            undo=button_undo(
                "Undo the rename (Activity's journals)",
                "history_controller.undo_filename_transaction_button",
                "ACTIVITY",
            ),
            prepare=lambda c: _select_chosen(c, "write:Rename only (More menu), Undo the rename"),
            prepared=lambda c: (
                c.window.review_page.rename_selected_review_action.isEnabled()
                or Fail("Rename only is disabled")
            ),
            prepare_label="the row selected again (Rename only enabled)",
        ),
        WriteScenario(
            "Library",
            "Move to the Recycle Bin (a copy, to the sandbox's recovery folder), restore it",
            _library_filter_choose("_Incoming"),
            _press_recycle,
            moved_to_recovery(),
            undo=activity_undo_for(
                ("recycle", "removal", "removed", "moved"), "Undo from its Activity row"
            ),
        ),
    ]
    steps: list[Step] = [open_page("REVIEW", _review_loaded, timeout=600)]
    for scenario in scenarios:
        if scenario.title.startswith("Rename only"):
            steps += naming_steps(True)
            steps += scenario_steps(scenario)
            steps += naming_steps(False)
            continue
        steps += scenario_steps(scenario)
    steps += scan_steps(context)
    steps += process_steps(context)
    steps += settings_value_steps(context)
    return steps


# -- The order of the sweep -------------------------------------------------------------------

PAGE_BUILDERS: dict[str, Callable[[Context], list[Step]]] = {
    "home": home_steps,
    "library": library_steps,
    "review": review_steps,
    "duplicates": duplicates_steps,
    "tools": tools_steps,
    "activity": activity_steps,
    "research": research_steps,
    "analytics": analytics_steps,
    "settings": settings_steps,
    "help": documentation_steps,
    "shell": shell_steps,
}


def select_all_steps(context: Context) -> list[Step]:
    """Library: Select all (the header check box). The sweep clears the selection 3 s into the
    load and checks that it stays cleared when the load ends; the load's length is the step's
    time. Last in the sweep: before 0.8.34 it paged every row in on the GUI thread (minutes on
    a production library); since, the filter's rows are read on a worker (T-01, T-02)."""

    page = "Library"
    lib = on_page("LIBRARY")

    def reload_first_page(c: Context) -> None:
        box = c.window.library_page.inventory_pipeline_filter
        box.setCurrentIndex(1)
        box.setCurrentIndex(0)

    def start(c: Context) -> None:
        c.memo["select_all:started"] = time.monotonic()
        box = c.window.library_page.inventory_header.checkbox
        if box.isChecked():
            box.click()
        c.touched.add("selectAllRowsCheckBox")
        box.click()

    def loading(c: Context) -> Any:
        if getattr(c.window, "_inventory_select_all_pending", False):
            return "loading"
        return "loaded at once (one page)"

    def clear(c: Context) -> None:
        c.touched.add("librarySelectionClear")
        named("librarySelectionClear", lib)(c).click()

    def cleared_and_held(c: Context) -> Any:
        table = c.window.library_page.inventory_table
        if getattr(c.window, "_inventory_select_all_pending", False):
            return Fail(f"still loading: {_rows(table.model())} rows so far")
        took = time.monotonic() - c.memo.get("select_all:started", time.monotonic())
        selected = _selected_count(table)
        if selected <= 1:
            return f"the selection stayed cleared; the load took {took:.0f} s"
        raise StepFailed(
            f"Clear did not hold: {selected} of {_rows(table.model())} rows selected again when "
            f"the load ended after {took:.0f} s"
        )

    limit = 1800 if context.sandbox.env == "prod-copy" else 120
    return [
        open_page("LIBRARY"),
        click(
            page, "Clear filters", named("clearInventoryFiltersButton", lib), expect=lambda c: True
        ),
        Step(page, "reload the first page of tracks", reload_first_page, expect=lambda c: True),
        Step(
            page, "select every row (header check box)", start, expect=loading, timeout=5, settle=3
        ),
        Step(
            page,
            "Clear while every row loads; the selection stays cleared",
            clear,
            expect=cleared_and_held,
            timeout=limit,
            settle=1,
        ),
    ]


# -- Window and splitter drags (0.8.36, part RB) ----------------------------------------------
#
# The 0.8.35 drag measurements as a scenario of the sweep
# (``--pages drags``; not part of a full sweep): each step of a drag moves the right border, the
# bottom border or the corner ``DRAG_STEP_PX`` (``DRAG_STEPS`` one way and as many back, 2 s at
# 60 Hz) and is timed until its events are delivered and the whole window is painted (by Qt in
# that turn, else by ``grab``); then each splitter the page shows (``setSizes``), maximise,
# restore, half the screen and the rail's collapse. After each drag the event loop runs
# ``DRAG_AFTER_SECONDS`` for work a handler left to the end of the drag (its longest turn is
# kept). Every page is opened once first, so no drag pays a first open. Run with
# ``--hidden-windows`` for the Windows platform with real fonts (never shown on screen);
# ``--drag-sizes`` and ``--drag-pages`` narrow it; ``--drag-profile`` adds each drag's
# costliest Python functions and events. Writes ``drags.jsonl`` (one line per drag) and a table
# in ``summary.md``. Targets: under 33 ms a step, never over 100 ms.

DRAG_STEP_PX = 8
DRAG_STEPS = 60  # each way
SPLITTER_DRAG_STEPS = 30  # each way
DRAG_AFTER_SECONDS = 0.6
DRAG_PAGES = (
    "home",
    "library_tracks",
    "library_albums",
    "review",
    "review_evidence",
    "duplicates",
    "tools",
    "activity",
    "analytics",
    "settings",
    "help",
)


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return ordered[min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))]


def _paint_counter(window: Any) -> Any:
    """An event filter on the window counting its paint events (one per painted frame)."""

    core, _widgets, _test = _qt()

    class PaintCounter(core.QObject):  # type: ignore[misc, name-defined]
        count = 0

        def eventFilter(self, _watched: Any, event: Any) -> bool:
            if event.type() == core.QEvent.Type.Paint:
                self.count += 1
            return False

    counter = PaintCounter(window)
    window.installEventFilter(counter)
    return counter


def _drag_profile(steps: list[Callable[[], Any]], run: Callable[[], dict[str, Any]]) -> Any:
    import cProfile
    import pstats

    core, _widgets, _test = _qt()
    counts: collections.Counter[str] = collections.Counter()

    class Kinds(core.QObject):  # type: ignore[misc, name-defined]
        def eventFilter(self, watched: Any, event: Any) -> bool:
            counts[f"{event.type().name} {type(watched).__name__}"] += 1
            return False

    kinds = Kinds()
    app = core.QCoreApplication.instance()
    app.installEventFilter(kinds)
    profile = cProfile.Profile()
    profile.enable()
    try:
        result = run()
    finally:
        profile.disable()
        app.removeEventFilter(kinds)
    stats = pstats.Stats(profile)
    rows = sorted(stats.stats.items(), key=lambda item: -item[1][3])[:12]  # type: ignore[attr-defined]
    result["top_python"] = [
        f"{Path(func[0]).name}:{func[1]}:{func[2]} {value[3] * 1000:.0f}ms" for func, value in rows
    ]
    result["top_events"] = [f"{key} {count}" for key, count in counts.most_common(12)]
    return result


def drag_frames(
    window: Any, steps: list[Callable[[], Any]], counter: Any, profile: bool = False
) -> dict[str, Any]:
    """Each step's frame time (its events delivered and the window painted), in ms."""

    def run() -> dict[str, Any]:
        core, _widgets, _test = _qt()
        app = core.QCoreApplication
        frames: list[float] = []
        layouts: list[float] = []
        for step in steps:
            before = counter.count
            started = time.perf_counter()
            step()
            app.processEvents()
            laid = time.perf_counter()
            if counter.count == before:
                window.grab()  # the frame's paint, where Qt left it to a later turn
            frames.append((time.perf_counter() - started) * 1000)
            layouts.append((laid - started) * 1000)
        longest_after = 0.0
        end = time.perf_counter() + DRAG_AFTER_SECONDS
        while time.perf_counter() < end:
            turn = time.perf_counter()
            app.processEvents()
            longest_after = max(longest_after, (time.perf_counter() - turn) * 1000)
            time.sleep(0.005)
        return {
            "steps": len(frames),
            "p50": round(_percentile(frames, 0.5), 1),
            "p95": round(_percentile(frames, 0.95), 1),
            "max": round(max(frames, default=0.0), 1),
            "layout_p50": round(_percentile(layouts, 0.5), 1),
            "over_33": sum(1 for value in frames if value > 33),
            "over_100": sum(1 for value in frames if value > 100),
            "after_longest_turn": round(longest_after, 1),
        }

    return _drag_profile(steps, run) if profile else run()


def border_steps(window: Any, edge: str) -> list[Callable[[], Any]]:
    """A drag of the right border, the bottom border or the corner: out and back."""

    state = {"w": window.width(), "h": window.height()}
    deltas = [
        (
            sign * DRAG_STEP_PX if edge in ("right", "corner") else 0,
            sign * DRAG_STEP_PX if edge in ("bottom", "corner") else 0,
        )
        for sign in (-1, 1)
        for _ in range(DRAG_STEPS)
    ]

    def make(dx: int, dy: int) -> Callable[[], Any]:
        def step() -> None:
            state["w"] += dx
            state["h"] += dy
            window.resize(state["w"], state["h"])

        return step

    return [make(dx, dy) for dx, dy in deltas]


def splitter_steps(splitter: Any) -> list[Callable[[], Any]] | None:
    """A drag of the splitter's first handle: towards the first pane and back."""

    sizes = list(splitter.sizes())
    if len(sizes) < 2 or sizes[0] <= 0 or sizes[1] <= 0:
        return None
    room = min(sizes[0], sizes[1]) - 40
    step_px = (
        DRAG_STEP_PX
        if room >= DRAG_STEP_PX * SPLITTER_DRAG_STEPS
        else max(0, room // SPLITTER_DRAG_STEPS)
    )
    if step_px <= 0:
        return None
    state = {"sizes": sizes}

    def make(delta: int) -> Callable[[], Any]:
        def step() -> None:
            current = list(state["sizes"])
            current[0] += delta
            current[1] -= delta
            state["sizes"] = current
            splitter.setSizes(current)

        return step

    return [make(-step_px) for _ in range(SPLITTER_DRAG_STEPS)] + [
        make(step_px) for _ in range(SPLITTER_DRAG_STEPS)
    ]


def _open_for_drag(context: Context, name: str) -> None:
    core, widgets, _test = _qt()
    from beatneat.ui.navigation_map import Workspace

    window = context.window
    if name == "help":
        window.navigation_controller.show_documentation("overview")
        return
    if name in ("library_tracks", "library_albums"):
        window.navigation_controller.go_to_workspace(Workspace.LIBRARY)
        core.QCoreApplication.processEvents()
        button = window.findChild(
            widgets.QAbstractButton,
            "libraryTracksViewButton" if name == "library_tracks" else "libraryAlbumsViewButton",
        )
        if button is not None:
            button.click()
        return
    if name in ("review", "review_evidence"):
        window.navigation_controller.go_to_workspace(Workspace.REVIEW)
        core.QCoreApplication.processEvents()
        table = window.findChild(widgets.QTableView, "reviewQueueTable")
        if table is not None and table.model() is not None and table.model().rowCount() > 0:
            table.selectRow(0)
        window.review_workspace.set_evidence_visible(name == "review_evidence")
        return
    window.navigation_controller.go_to_workspace(Workspace[name.upper()])


def _record_drag(context: Context, base: dict[str, Any], result: dict[str, Any]) -> None:
    context.output.write("drags.jsonl", {**base, **result})


def _measure_drags(size: tuple[int, int], page: str) -> Callable[[Context], str]:
    def run(context: Context) -> str:
        core, widgets, _test = _qt()
        window = context.window
        counter = context.memo.get("drags:painted")
        if counter is None:
            counter = context.memo["drags:painted"] = _paint_counter(window)
        profile = bool(getattr(context.args, "drag_profile", False))
        base = {"size": f"{size[0]}x{size[1]}", "page": page}
        worst = 0.0
        for edge in ("right", "bottom", "corner"):
            window.resize(*size)
            core.QCoreApplication.processEvents()
            result = drag_frames(window, border_steps(window, edge), counter, profile)
            _record_drag(context, {**base, "kind": "border", "name": edge}, result)
            worst = max(worst, result["max"])
        window.resize(*size)
        core.QCoreApplication.processEvents()
        root = window.workspace_stack.currentWidget()
        for splitter in root.findChildren(widgets.QSplitter) if root is not None else []:
            if not splitter.isVisible():
                continue
            steps = splitter_steps(splitter)
            if steps is None:
                continue
            original = splitter.sizes()
            result = drag_frames(window, steps, counter, profile)
            splitter.setSizes(original)
            name = splitter.objectName() or "?"
            _record_drag(context, {**base, "kind": "splitter", "name": name}, result)
            worst = max(worst, result["max"])
        return f"worst step {worst:.0f} ms"

    return run


def _window_operations(size: tuple[int, int], page: str) -> Callable[[Context], str]:
    def run(context: Context) -> str:
        core, _widgets, _test = _qt()
        window = context.window
        counter = context.memo["drags:painted"]
        screen = window.screen().availableGeometry()
        base = {"size": f"{size[0]}x{size[1]}", "page": page}
        window.resize(*size)
        core.QCoreApplication.processEvents()
        operations: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("maximise", lambda: window.resize(screen.width(), screen.height())),
            ("restore", lambda: window.resize(*size)),
            ("snap half", lambda: window.resize(screen.width() // 2, screen.height())),
            ("restore after snap", lambda: window.resize(*size)),
        )
        for name, operation in operations:
            result = drag_frames(window, [operation], counter)
            _record_drag(context, {**base, "kind": "window", "name": name}, result)
        button = getattr(window, "navigation_collapse_button", None)
        if button is not None:
            for name in ("rail collapse", "rail expand"):
                result = drag_frames(window, [button.click], counter)
                _record_drag(context, {**base, "kind": "rail", "name": name}, result)
        return f"screen {screen.width()}x{screen.height()}"

    return run


def _drag_sizes(context: Context) -> list[tuple[int, int]]:
    text = getattr(context.args, "drag_sizes", "") or "1366x768,1920x1080"
    sizes = []
    for item in text.split(","):
        width, height = item.lower().split("x")
        sizes.append((int(width), int(height)))
    return sizes


# 0.8.61: short names for several drag pages ("library" was not one, and was dropped silently).
DRAG_PAGE_ALIASES = {
    "library": ("library_tracks", "library_albums"),
    "review_all": ("review", "review_evidence"),
}


def drag_pages(wanted: str) -> list[str]:
    """The drag pages ``--drag-pages`` names, in order (every page when empty); an unknown
    name stops the run instead of being dropped."""

    if not wanted.strip():
        return list(DRAG_PAGES)
    pages: list[str] = []
    for name in (part.strip() for part in wanted.split(",") if part.strip()):
        found = DRAG_PAGE_ALIASES.get(name, (name,))
        unknown = [page for page in found if page not in DRAG_PAGES]
        if unknown:
            raise SystemExit(
                f"unknown drag page {name!r}; choose from {', '.join(DRAG_PAGES)} "
                f"or {', '.join(DRAG_PAGE_ALIASES)}"
            )
        pages.extend(page for page in found if page not in pages)
    return pages


def drag_steps(context: Context) -> list[Step]:
    """Window border and splitter drags on every page (``--pages drags``)."""

    pages = drag_pages(getattr(context.args, "drag_pages", ""))
    steps: list[Step] = []
    for page in pages:  # every page read once first: no drag pays a first open
        steps.append(
            Step(
                "Drags",
                f"open {page} once",
                lambda c, page=page: _open_for_drag(c, page),
                expect=lambda c: True,
                timeout=120,
                settle=5.0,
                inventory=True,
            )
        )
    for size in _drag_sizes(context):
        for page in pages:
            steps.append(
                Step(
                    "Drags",
                    f"open {page}",
                    lambda c, page=page: _open_for_drag(c, page),
                    expect=lambda c: True,
                    timeout=120,
                    settle=2.0,
                    inventory=True,
                )
            )
            steps.append(
                Step(
                    "Drags",
                    f"{size[0]}x{size[1]} {page}: borders and splitters",
                    _measure_drags(size, page),
                    expect=lambda c: True,
                    timeout=600,
                    settle=0.5,
                )
            )
            if page in ("home", "review_evidence", "help"):
                steps.append(
                    Step(
                        "Drags",
                        f"{size[0]}x{size[1]} {page}: maximise, restore, half, rail",
                        _window_operations(size, page),
                        expect=lambda c: True,
                        timeout=300,
                        settle=0.5,
                    )
                )
    return steps


# Pages that run only when asked for (``--pages``), never in a full sweep.
OPTIONAL_PAGE_BUILDERS: dict[str, Callable[[Context], list[Step]]] = {"drags": drag_steps}


def build_steps(context: Context) -> list[Step]:
    selected = [p.strip().lower() for p in context.args.pages.split(",") if p.strip()]
    steps: list[Step] = []
    if context.args.inventory_only:
        for name in (
            "HOME",
            "LIBRARY",
            "REVIEW",
            "DUPLICATES",
            "TOOLS",
            "ACTIVITY",
            "RESEARCH",
            "ANALYTICS",
            "SETTINGS",
            "DOCUMENTATION",
        ):
            if selected and name.lower() not in selected:
                continue
            steps.append(open_page(name))
            steps.append(inventory_step(name.title(), on_page(name)))
        return steps
    for name, builder in PAGE_BUILDERS.items():
        if selected and name not in selected:
            continue
        steps.append(Step(name.title(), "build the page's steps", None, expand=builder))
    for name, builder in OPTIONAL_PAGE_BUILDERS.items():
        if name in selected:
            steps.append(Step(name.title(), "build the page's steps", None, expand=builder))
    if context.writes and (not selected or "writes" in selected):
        steps.append(Step("Writes", "build the write steps", None, expand=write_steps))
    if not selected or "library" in selected:
        steps.append(Step("Library", "select all (last)", None, expand=select_all_steps))
    return steps


# --------------------------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records = []
    with _REAL_OPEN(path, encoding="utf-8") as handle:
        for line in handle:
            with contextlib.suppress(json.JSONDecodeError):
                records.append(json.loads(line))
    return records


_WRITE_LABEL = re.compile(
    r"\b(apply|approve|rename|remove|recycle|undo|repair|delete|embed|write|restore|take over|"
    r"free|smaller|deduplicate|sync|synchroni[sz]e|convert|move|fix|merge|split|keep|revoke|"
    r"reconcile|settle|record|reset|save|discard|scan|fingerprint|identify|research|start|run|"
    r"continue|pause|stop|import|add|choose|use|follow|carry|consolidat|regroup|replace|retag|"
    r"update|verify|check|retry|try again|read|play|browse|export|set up|recheck|analy[sz]e|"
    r"compare|refresh|reload|cancel|load)",
    re.IGNORECASE,
)


def _control_key(record: dict[str, Any]) -> str:
    return str(record.get("object") or record.get("text") or "")


def not_tested(folder: Path) -> dict[str, list[dict[str, Any]]]:
    """The buttons, switches and menu actions a run saw but never used, by page."""

    inventory_path = folder / "inventory.json"
    touched_path = folder / "touched.json"
    if not inventory_path.is_file():
        return {}
    with _REAL_OPEN(inventory_path, encoding="utf-8") as handle:
        inventory = json.load(handle)
    touched: set[str] = set()
    if touched_path.is_file():
        with _REAL_OPEN(touched_path, encoding="utf-8") as handle:
            touched = set(json.load(handle))
    result: dict[str, list[dict[str, Any]]] = {}
    for page, snapshots in inventory.items():
        if isinstance(snapshots, list):
            snapshots = {"page": snapshots}
        seen: dict[str, dict[str, Any]] = {}
        for records in snapshots.values():
            for record in records:
                if record.get("kind") not in ("button", "toggle", "combo"):
                    continue
                key = _control_key(record)
                text = str(record.get("text") or "")
                if (
                    not key
                    or key.startswith("qt_")
                    or key in ("ScrollLeftButton", "ScrollRightButton")
                ):
                    continue
                if key in touched or (text and (text in touched or f"{key}|{text}" in touched)):
                    continue
                if key.endswith("InfoButton") or key == "documentationLinkButton":
                    continue
                label = text or record.get("accessible") or key
                writes = bool(record.get("write_action")) or bool(
                    _WRITE_LABEL.search(f"{label} {key}")
                )
                setting = page.upper() == "SETTINGS" and record.get("kind") in ("combo", "toggle")
                entry = seen.setdefault(
                    key + "|" + text,
                    {
                        "control": key,
                        "label": label,
                        "kind": record.get("kind"),
                        "reason": (
                            "a setting (changing it and saving writes the database)"
                            if setting
                            else "writes or starts work (by its label)"
                            if writes
                            else "not in the whitelist"
                        ),
                        "menu": record.get("menu"),
                    },
                )
                entry["enabled"] = entry.get("enabled", False) or bool(record.get("enabled"))
                entry["visible"] = entry.get("visible", False) or bool(record.get("visible"))
        shown_entries = [e for e in seen.values() if e.get("visible")]
        result[page] = sorted(shown_entries, key=lambda e: (e["reason"], e["control"]))
    return result


def reconcile_step_stalls(
    steps: list[dict[str, Any]], stalls: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each step with its stalls taken from ``stalls.jsonl`` (0.8.35).

    The step line's own figures are what was recorded when it was written; a stall the watchdog
    recorded later (it ended during the step's settle, or after the line) is still the step's
    (the watchdog attributes a stall to the step running when it began). Returns new records
    with ``stalls``, ``max_stall_ms`` and ``stall_ms_total`` from the larger of the two.
    """

    by_step: dict[int, list[int]] = collections.defaultdict(list)
    for stall in stalls:
        if stall.get("event", "stall") == "stall":
            by_step[int(stall.get("step", -1))].append(int(stall.get("duration_ms", 0)))
    result = []
    for step in steps:
        durations = by_step.get(int(step.get("id", -1)), [])
        record = dict(step)
        record["max_stall_ms"] = max(int(step.get("max_stall_ms", 0)), max(durations, default=0))
        record["stalls"] = max(int(step.get("stalls", 0)), len(durations))
        record["stall_ms_total"] = max(int(step.get("stall_ms_total", 0)), sum(durations))
        result.append(record)
    return result


def gui_ms(step: dict[str, Any]) -> int:
    """A step's cost on the GUI thread: its synchronous time (not for a menu or dialog, whose
    synchronous time includes the time it stayed open) or its longest stall, whichever is
    larger."""

    sync = 0 if step.get("menu_or_dialog") else int(step.get("sync_ms", 0))
    return max(sync, int(step.get("max_stall_ms", 0)))


def write_functions_csv(folder: Path, steps: list[dict[str, Any]]) -> Path:
    """``functions.csv``: every function with its GUI-thread time and longest stall."""

    import csv

    target = Path(folder) / "functions.csv"
    with _REAL_OPEN(target, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "id",
                "page",
                "function",
                "result",
                "sync_ms",
                "longest_stall_ms",
                "stalls",
                "stall_ms_total",
                "gui_ms",
                "total_ms",
                "cpu_ms",
                "cores",
                "writes",
                "detail",
            ]
        )
        for step in steps:
            ok = step.get("ok")
            writer.writerow(
                [
                    step.get("id"),
                    step.get("page"),
                    step.get("function"),
                    "passed" if ok is True else "failed" if ok is False else "no check",
                    "(open)" if step.get("menu_or_dialog") else step.get("sync_ms", 0),
                    step.get("max_stall_ms", 0),
                    step.get("stalls", 0),
                    step.get("stall_ms_total", 0),
                    gui_ms(step),
                    step.get("total_ms", 0),
                    step.get("cpu_ms", ""),
                    step.get("cores", ""),
                    "file" if step.get("file_write") else "db" if step.get("db_write") else "",
                    str(step.get("detail", ""))[:300],
                ]
            )
    return target


def serial_bottlenecks(
    steps: list[dict[str, Any]], *, minimum_ms: int = 2000, low: float = 0.6, high: float = 1.3
) -> list[dict[str, Any]]:
    """Long steps that kept about one core busy (0.8.35): their wall time is at least
    ``minimum_ms`` and the process's CPU time over it is between ``low`` and ``high`` cores, so
    the work ran on one thread at a time (a candidate for chunking or a process pool). A step
    near 0 cores was waiting (a dialog, the disk, a timer), not computing."""

    found = [
        step
        for step in steps
        if "cores" in step
        and int(step.get("total_ms", 0)) >= minimum_ms
        and low <= float(step.get("cores", 0.0)) <= high
    ]
    return sorted(found, key=lambda step: -int(step.get("total_ms", 0)))


def drag_summary(folder: Path) -> list[str]:
    """The drags' table (``drags.jsonl``, ``--pages drags``), or nothing."""

    drags = _read_jsonl(folder / "drags.jsonl")
    if not drags:
        return []
    lines = [
        "## Window and splitter drags (ms per step: p50 / p95 / max)",
        "",
        "Targets: under 33 ms a step, never over 100 ms. 'after' is the longest event-loop turn "
        "in the 0.6 s after the drag.",
        "",
        "| Size | Page | Drag | p50 | p95 | max | over 33 | over 100 | after |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for drag in drags:
        lines.append(
            f"| {drag['size']} | {drag['page']} | {drag['kind']} {drag['name']} | "
            f"{drag['p50']} | {drag['p95']} | {drag['max']} | {drag['over_33']} | "
            f"{drag['over_100']} | {drag['after_longest_turn']} |"
        )
    lines.append("")
    return lines


def write_summary(folder: Path) -> None:
    folder = Path(folder)
    events = _read_jsonl(folder / "steps.jsonl")
    errors = _read_jsonl(folder / "errors.jsonl")
    stalls = [s for s in _read_jsonl(folder / "stalls.jsonl") if s.get("event", "stall") == "stall"]
    all_steps = reconcile_step_stalls([e for e in events if e.get("event") == "step"], stalls)
    steps = [e for e in all_steps if not e.get("housekeeping")]
    skipped = [e for e in events if e.get("event") == "skipped"]
    write_functions_csv(folder, steps)
    started = next((e for e in events if e.get("event") == "started"), {})
    exited = next((e for e in events if e.get("event") == "exited"), {})
    lines = [f"# UI sweep {folder.name}", ""]
    lines.append(
        f"- environment: {started.get('env')}; database: `{started.get('database')}`; "
        f"started {started.get('at')}; ended {exited.get('at', '(running or killed)')}"
    )
    passed = sum(1 for s in steps if s["ok"] is True)
    failed = sum(1 for s in steps if s["ok"] is False)
    unchecked = sum(1 for s in steps if s["ok"] is None)
    real_errors = [e for e in errors if e["kind"] not in INFO_KINDS]
    refusals = [e for e in errors if e["kind"] == "guard_refused"]
    lines.append(
        f"- functions: {len(steps)} ({passed} passed, {failed} failed, {unchecked} without a "
        f"check); skipped {len(skipped)} (database writes outside --db-writes)"
    )
    lines.append(
        f"- errors: {len(real_errors)} (of which {len(refusals)} safety-guard refusals); stalls "
        f"over the threshold: {len(stalls)} (total {sum(s['duration_ms'] for s in stalls)} ms, "
        f"longest {max((s['duration_ms'] for s in stalls), default=0)} ms)"
    )
    lines.append(
        "- menu and dialog steps: their synchronous time includes the time the menu or dialog "
        "stayed open until the sweep closed it; look at their stalls instead."
    )
    lines.append("")
    window = next((e for e in events if e.get("event") == "window_found"), {})
    startup = [s for s in stalls if s.get("step") == 0]
    lines.append(
        f"- start-up: the window answered {window.get('since_process_start_s', '?')} s after the "
        f"process started; {len(startup)} stalls while it settled (total "
        f"{sum(s['duration_ms'] for s in startup)} ms, longest "
        f"{max((s['duration_ms'] for s in startup), default=0)} ms)"
    )
    lines.append("")
    lines.append("## Per page")
    lines.append("")
    lines.append("| Page | Functions | Passed | Failed | No check | Errors | Stalls | Longest ms |")
    lines.append("|---|---|---|---|---|---|---|---|")
    pages: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for step in steps:
        pages[step["page"]].append(step)
    for page, items in pages.items():
        page_stalls = [s for s in stalls if s.get("page") == page]
        page_errors = [e for e in real_errors if e.get("page") == page]
        lines.append(
            f"| {page} | {len(items)} | {sum(1 for s in items if s['ok'] is True)} | "
            f"{sum(1 for s in items if s['ok'] is False)} | "
            f"{sum(1 for s in items if s['ok'] is None)} | {len(page_errors)} | "
            f"{len(page_stalls)} | {max((s['duration_ms'] for s in page_stalls), default=0)} |"
        )
    lines.append("")
    lines.extend(drag_summary(folder))
    lines.append("## Failed functions")
    lines.append("")
    for step in steps:
        if step["ok"] is False:
            lines.append(f"- #{step['id']} {step['page']}: {step['function']} - {step['detail']}")
    lines.append("")
    lines.append("## Slowest functions (synchronous time on the GUI thread, longest stall)")
    lines.append("")
    lines.append("| # | Page | Function | sync ms | longest stall ms | stalls | total ms |")
    lines.append("|---|---|---|---|---|---|---|")

    weight = gui_ms
    over = [s for s in steps if weight(s) > 100]
    lines.insert(
        lines.index("## Per page"),
        f"- GUI-thread time over 100 ms: {len(over)} of {len(steps)} functions (every function's "
        "synchronous time and longest stall: `functions.csv`; stalls taken from `stalls.jsonl`)\n",
    )

    for step in sorted(steps, key=lambda s: -weight(s))[:30]:
        if weight(step) < 50:
            break
        sync = "(open)" if step.get("menu_or_dialog") else step["sync_ms"]
        lines.append(
            f"| {step['id']} | {step['page']} | {step['function']} | {sync} | "
            f"{step['max_stall_ms']} | {step['stalls']} | {step['total_ms']} |"
        )
    lines.append("")
    serial = serial_bottlenecks(steps)
    if serial:
        lines.append("## Serial bottlenecks (long steps that kept about one core busy)")
        lines.append("")
        lines.append(
            "The process's CPU time (every thread, not child processes) over the step's wall "
            "time; 1.0 is one core busy throughout."
        )
        lines.append("")
        lines.append("| # | Page | Function | total ms | CPU ms | cores |")
        lines.append("|---|---|---|---|---|---|")
        for step in serial[:30]:
            lines.append(
                f"| {step['id']} | {step['page']} | {step['function']} | {step['total_ms']} | "
                f"{step.get('cpu_ms', '')} | {step.get('cores', '')} |"
            )
        lines.append("")
    lines.append("## Longest stalls (GUI-thread stack)")
    lines.append("")
    for stall in sorted(stalls, key=lambda s: -s["duration_ms"])[:20]:
        leaf = stall["gui_leaf"][0][0] if stall.get("gui_leaf") else ""
        if not leaf or leaf.startswith("beatneat/ui/app.py:launch_app"):
            # The GUI thread sat in the Qt event loop without a Python frame of its own.
            leaf = "inside Qt (layout, painting, style sheet, or waiting for the GIL)"
        other = stall["other_threads"][0][0][:160] if stall.get("other_threads") else "-"
        lines.append(
            f"- {stall['duration_ms']} ms, step #{stall['step']} {stall['page']}: "
            f"{stall['label']}; `{leaf[:220]}`; busiest other thread: `{other}`"
        )
    lines.append("")
    lines.append("## Errors (grouped)")
    lines.append("")
    grouped: collections.Counter[tuple[str, str]] = collections.Counter()
    first_step: dict[tuple[str, str], str] = {}
    for error in real_errors:
        key = (error["kind"], error["message"][:160])
        grouped[key] += 1
        first_step.setdefault(key, f"#{error['step']} {error['page']}: {error['label']}")
    for (kind, message), count in grouped.most_common():
        lines.append(f"- {kind} x{count} (first at {first_step[(kind, message)]}): {message}")
    lines.append("")
    if skipped:
        lines.append("## Skipped")
        lines.append("")
        for item in skipped:
            lines.append(f"- {item['page']}: {item['function']} - {item['reason']}")
        lines.append("")
    untested = not_tested(folder)
    if untested:
        lines.append("## Seen but not used (not tested)")
        lines.append("")
        lines.append(
            "Controls listed on a page that no step used. Menus were opened and closed; their "
            "actions were never chosen (listed with each menu step in steps.jsonl)."
        )
        lines.append("")
        for page, entries in untested.items():
            if not entries:
                continue
            lines.append(f"### {page.title()}")
            lines.append("")
            for entry in entries:
                state = "" if entry.get("enabled") else " (disabled)"
                lines.append(
                    f"- {entry['label']} (`{entry['control']}`, {entry['kind']}){state}: "
                    f"{entry['reason']}"
                )
            lines.append("")
    with _REAL_OPEN(folder / "summary.md", "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    global RECORDER
    args = _parse_args(argv)
    if args.hold_lease:
        return _hold_lease(args.hold_lease)
    if args.summarize:
        write_summary(args.summarize)
        return 0
    if not args.visible and not args.hidden_windows:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    output = Output(args.out.absolute())
    RECORDER = Recorder(output, args.stall_ms)
    sandbox = _prepare_sandbox(args)
    output.write(
        "steps.jsonl",
        {
            "event": "started",
            "at": _now(),
            "pid": os.getpid(),
            "cpu_count": os.cpu_count(),
            "env": sandbox.env,
            "database": str(sandbox.database),
            "version": SWEEP_VERSION,
            "argv": argv,
        },
    )
    if args.writes:
        # 0.8.35: a write run acts only on a synthetic sandbox that stores no path outside it.
        checked = check_write_sandbox(sandbox)
        output.write("steps.jsonl", {"event": "write_sandbox_checked", "at": _now(), **checked})
        output.write(
            "steps.jsonl",
            {"event": "offline_providers_on", "at": _now(), **enable_offline_providers(sandbox)},
        )
    lease_holder = _start_lease_holder(sandbox, output) if sandbox.env == "prod-copy" else None
    guards = Guards(sandbox, writes=bool(args.writes))
    guards.install()
    if sandbox.env == "uat":
        install_offline_doubles(sandbox)
    _install_exception_hooks()
    # Import Qt on the main thread before any helper thread touches it (a concurrent first
    # import of the PySide6 modules fails to load their DLLs).
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401

    stop = threading.Event()
    if sandbox.log_path is not None:
        threading.Thread(
            target=_tail_log, args=(sandbox.log_path, stop), name="sweep-log", daemon=True
        ).start()
    threading.Thread(target=_watchdog, args=(RECORDER,), name="sweep-watchdog", daemon=True).start()
    sweep = Sweep(args, sandbox, output)
    threading.Thread(target=sweep.run, name="sweep-steps", daemon=True).start()
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication

    # Qt's own file dialogs (a native one could not be closed by the sentinel).
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    QApplication.instance() or QApplication([sys.argv[0]])
    if args.hidden_windows:
        _never_shown_on_screen()
    _install_qt_message_handler()
    guards.install_qt()
    from beatneat.ui.app import launch_app

    sys.argv = [sys.argv[0]]
    code = 1
    try:
        code = launch_app(paths=sandbox.paths)
    finally:
        stop.set()
        if lease_holder is not None:
            with contextlib.suppress(Exception):
                assert lease_holder.stdin is not None
                lease_holder.stdin.close()
            with contextlib.suppress(Exception):
                lease_holder.wait(30)
            if lease_holder.poll() is None:
                lease_holder.kill()
        output.write(
            "steps.jsonl",
            {"event": "exited", "at": _now(), "code": code, "refusals": guards.refusals},
        )
        with contextlib.suppress(Exception):
            write_summary(output.folder)
    # 0.8.37 (part UX): a read still running when the window closed ends with the process, as
    # the desktop's own exit does (deleting its running thread at the interpreter's exit aborted
    # the process: exit code 127 in Git Bash).
    try:
        from beatneat.ui.app import end_desktop_process
    except ImportError:  # an older build measured with this script
        return int(code or 0)
    return end_desktop_process(int(code or 0))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
