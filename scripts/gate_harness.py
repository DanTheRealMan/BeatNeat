"""Timing gate: how long the desktop's window cannot answer, on a large synthetic sandbox.

A developer tool (never imported by the application), first written for the quiet 300k timing
gate of 0.8.60 on the second PC and kept here (0.8.61) with its guards. One process builds the
main window as ``scripts/measure_startup.py`` does (offscreen, the sandbox's own database and
folders, no update checks, no disk alerts) and measures it with

* a **GUI heartbeat**: a 5 ms precise timer on the GUI thread; a gap is the time between two
  beats (the window could not paint or answer for that long). The frame target is 33 ms;
* a **GIL tick**: a thread that sleeps 2 ms in a loop; its lateness is how long it waited for
  the interpreter lock (or the CPU);
* a **watchdog** that samples every thread's stack while the heartbeat is more than 100 ms late,
  and, with ``--profile``, a **sampler** that records the GUI thread's own frames whenever it
  has not beaten for 12 ms (where its busy time goes) and what the other threads run;
* with ``--cprofile``, the GUI thread's calls from the first paint to the end of the start-up
  section (a ``.pstats`` file and a text table; the profiler slows that thread's Python code);
* counters of every **deferred layout update** (``ui/deferred_layout.deferred_layout_timer``)
  by owner, of **LayoutRequest** events by receiver, and of widgets polished by class (a
  widget is polished once when it is first shown: the widgets a page builds);
* the process CPU, for the idle checks (a fit loop is activity in each of the last three 0.5 s
  buckets of an idle window).

Sections (``--sections``, comma-separated; the default runs all in this order): ``startup``
(always; with ``--wait-idle`` also how long the start-up work keeps the process busy),
``home_widths`` (Home at 1366x768 and 1920x1080, while the start-up work runs unless
``--wait-idle``), ``configuration_card`` (Home's Configuration and health card across its
switch width), ``screens`` (PNGs of Home and its card at ``--screen-widths``), ``library_first``
(Library's first open and first resize), ``settings_groups`` (each group opened cold and warm,
and the Network privacy toggle), ``tool_windows``, ``resize_sweeps`` (Home, Library and Settings
width and height sweeps with an idle check after each), ``library`` (scroll and reopen),
``review`` (first open and scroll) and a final idle check.

**Safety.** Offscreen only. An audit hook refuses non-loopback sockets, child processes (except
``fpcalc``/``ffprobe``/``ffmpeg -version``) and writes or databases outside the sandbox, the run
folder and TEMP; platformdirs and LOCALAPPDATA point into the run folder, so nothing reaches the
user's application folders. Synthetic sandboxes only (``scripts/seed_scale_sandbox.py``).
``--fresh-state`` forgets the interface state the sandbox kept from earlier runs (the ``ui-*``
rows of its settings table: the Library view, column widths, Home's folds) before the window is
built, so every run starts the same way.

``--src DIR`` measures another head's code (its ``src`` folder, for example an export of a
release) with this checkout's environment, so two heads compare side by side on one sandbox.
The process always asks for a 1 ms timer resolution (a 5 ms heartbeat needs it on Windows
11). ``--desktop-runtime`` also tunes the interpreter as the desktop application does
(``ui/app.launch_app``): the 1 ms switch interval, the start-up's objects frozen out of the
garbage collections, and background loops that pause while the GUI thread is busy
(``ui/gui_thread_priority.track_gui_activity``). The gate itself runs without them, so its
figures under load are the harsher ones.

Usage::

    .venv\\Scripts\\python.exe -I scripts\\gate_harness.py --root C:\\...\\mp3-cleaner-uat-x
        --out C:\\...\\gate --label head-run1 [--sections startup,home_widths] [--wait-idle]
        [--fresh-state] [--profile] [--cprofile] [--src C:\\...\\base\\src]
        [--desktop-runtime] [--stack-dump-seconds 60]

It writes ``<label>.json`` (and the PNGs) in ``--out`` and prints a one-line summary.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROCESS_START = time.perf_counter()
FRAME_MS = 33.0
SCREEN_WIDTHS = (1366, 1600, 1920, 2560)
ALL_SECTIONS = (
    "startup",
    "home_widths",
    "configuration_card",
    "screens",
    "library_first",
    "settings_groups",
    "tool_windows",
    "resize_sweeps",
    "library",
    "review",
)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


class Guards:
    """The audit hook: no network, no child processes, no writes outside the allowed folders."""

    def __init__(self, allowed: list[Path]) -> None:
        self.allowed = [_norm(str(p)) for p in allowed]
        self.refused: list[str] = []
        self.allowed_probes: list[str] = []

    def inside(self, path: str) -> bool:
        p = _norm(path)
        return any(p == a or p.startswith(a + os.sep) for a in self.allowed)

    def hook(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "socket.connect":
            address = args[1]
            host = address[0] if isinstance(address, tuple) and address else str(address)
            if host not in ("127.0.0.1", "::1", "localhost"):
                self.refused.append(f"socket {host}")
                raise OSError("Network refused in the timing gate.")
        elif event in ("subprocess.Popen", "os.system", "os.startfile", "os.spawn", "os.exec"):
            detail = args[1] if len(args) > 1 and args[1] else (args[0] if args else "")
            if isinstance(detail, (list, tuple)):
                words = [str(w) for w in detail]
            else:
                words = str(detail).split()
            probe = os.path.basename(words[0]).casefold() if words else ""
            if (
                event == "subprocess.Popen"
                and len(words) == 2
                and words[1] in ("-version", "--version")
                and probe in ("fpcalc.exe", "ffprobe.exe", "ffmpeg.exe", "fpcalc", "ffprobe")
            ):
                self.allowed_probes.append(probe)
                return
            self.refused.append(f"process {str(detail)[:200]}")
            raise OSError("Child processes refused in the timing gate.")
        elif event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            mode = args[1] if len(args) > 1 and isinstance(args[1], str) else ""
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            writes = any(c in mode for c in "wax+") or (flags & (os.O_WRONLY | os.O_RDWR))
            path = os.fsdecode(args[0])
            compiled = path.endswith((".pyc", ".pyc.tmp")) or "__pycache__" in path
            if writes and not self.inside(path) and not compiled:
                self.refused.append(f"write {path}")
                raise OSError("Writes outside the sandbox refused in the timing gate.")
        elif event == "sqlite3.connect" and args:
            target = args[0]
            name = os.fsdecode(target) if isinstance(target, (str, bytes, os.PathLike)) else ""
            outside = name and name != ":memory:" and not name.startswith("file:")
            if outside and not self.inside(name):
                self.refused.append(f"sqlite {name}")
                raise OSError("Databases outside the sandbox refused in the timing gate.")


def redirect_platform_folders(base: Path) -> None:
    """LOCALAPPDATA, APPDATA and platformdirs point into ``base`` (never the user's folders)."""

    local, roaming, common = base / "localappdata", base / "roaming", base / "programdata"
    for folder in (local, roaming, common):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ["APPDATA"] = str(roaming)
    # 0.8.64: platformdirs' own overrides as well, so a child process started from here stays in
    # ``base`` too (on Windows platformdirs asks the shell, not LOCALAPPDATA or APPDATA).
    for name, folder in (
        ("LOCAL_APPDATA", local),
        ("APPDATA", roaming),
        ("COMMON_APPDATA", common),
        ("PERSONAL", base / "documents"),
    ):
        os.environ[f"WIN_PD_OVERRIDE_{name}"] = str(folder)
    if sys.platform != "win32":
        return
    import platformdirs.windows as platform_windows

    folders = {
        "CSIDL_LOCAL_APPDATA": str(local),
        "CSIDL_APPDATA": str(roaming),
        "CSIDL_COMMON_APPDATA": str(common),
    }

    def sandbox_folder(csidl_name: str) -> str:
        if csidl_name in folders:
            return folders[csidl_name]
        raise RuntimeError(f"refused by the timing gate: platform folder {csidl_name}")

    platform_windows.get_win_folder = sandbox_folder  # type: ignore[assignment]


def forget_interface_state(database: Path) -> int:
    """``--fresh-state``: delete the sandbox's remembered interface state (``ui-*`` rows)."""

    connection = sqlite3.connect(database)
    try:
        with connection:
            cursor = connection.execute("DELETE FROM app_settings WHERE key LIKE 'ui-%'")
        return cursor.rowcount
    finally:
        connection.close()


def fine_timer() -> Callable[[], None]:
    """A 1 ms timer resolution for this process, so the 5 ms heartbeat beats every 5 ms.

    Windows 11 keeps the resolution per process (and ignores it for a process without a visible
    window unless it asks to keep it), and without it a 5 ms timer fires every 15.6 ms (the
    default tick); the gate's own PC had a fine timer. Returns the undo."""

    if sys.platform != "win32":
        return lambda: None
    import ctypes
    from ctypes import wintypes

    class Throttling(ctypes.Structure):
        _fields_ = [
            ("Version", wintypes.ULONG),
            ("ControlMask", wintypes.ULONG),
            ("StateMask", wintypes.ULONG),
        ]

    # An offscreen process has no visible window, and Windows 11 then ignores its timer
    # resolution unless it asks to keep it (ProcessPowerThrottling, IGNORE_TIMER_RESOLUTION).
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetProcessInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    state = Throttling(1, 0x4, 0)
    kernel32.SetProcessInformation(
        kernel32.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state)
    )
    winmm = ctypes.WinDLL("winmm")
    if winmm.timeBeginPeriod(1) != 0:
        return lambda: None

    def restore() -> None:
        winmm.timeEndPeriod(1)

    return restore


class GilTick(threading.Thread):
    def __init__(self, interval: float = 0.002) -> None:
        super().__init__(name="gil-tick", daemon=True)
        self.interval = interval
        self.events: list[tuple[float, float]] = []  # (time, lateness ms) when over 2 ms
        self.ticks = 0
        self.running = True

    def run(self) -> None:
        while self.running:
            started = time.perf_counter()
            time.sleep(self.interval)
            late = (time.perf_counter() - started - self.interval) * 1000.0
            self.ticks += 1
            if late > 2.0:
                self.events.append((started, late))

    def worst(self, since: float, until: float) -> float:
        lates = [late for at, late in self.events if since <= at <= until]
        return round(max(lates), 2) if lates else 0.0


_QT_ONLY = "(outside beatneat: Qt layout, paint or style)"


class StackSnapshots:
    """Every thread's stack, read in one step by ``faulthandler`` (C code that never lets go
    of the interpreter lock), as ``{thread ident: ["file:function:line", ...]}``, innermost
    first.

    Walking ``sys._current_frames()`` from Python can let the lock go between two frames while
    the other thread returns from them, and on Python 3.12 that read freed memory and crashed
    the process (a 300k start-up, twice); a snapshot taken in C is consistent."""

    def __init__(self, folder: Path, name: str) -> None:
        self._file = (folder / f"{name}.tmp").open("w+", encoding="utf-8", errors="replace")

    def take(self, limit: int = 60) -> dict[int, list[str]]:
        import faulthandler

        handle = self._file
        handle.seek(0)
        handle.truncate()
        faulthandler.dump_traceback(handle, all_threads=True)
        handle.flush()
        handle.seek(0)
        stacks: dict[int, list[str]] = {}
        current: list[str] | None = None
        for line in handle.read().splitlines():
            if line.startswith(("Thread 0x", "Current thread 0x")):
                ident = int(line.split("0x", 1)[1].split()[0], 16)
                current = stacks.setdefault(ident, [])
            elif current is not None and line.startswith("  File ") and len(current) < limit:
                path, _sep, rest = line[len('  File "') :].partition('", line ')
                number, _sep, function = rest.partition(" in ")
                name = path.replace("\\", "/")
                if "/beatneat/" in name:
                    name = "beatneat/" + name.split("/beatneat/", 1)[1]
                else:
                    name = "/".join(name.rsplit("/", 2)[-2:])
                current.append(f"{name}:{function}:{number}")
        return stacks

    def close(self) -> None:
        self._file.close()


_SKIPPED_THREADS = ("gil-tick", "gate-watchdog", "gate-sampler")


class Watchdog(threading.Thread):
    """Samples every thread's stack while the GUI heartbeat is late by more than ``limit_s``."""

    def __init__(self, last: list[float], snapshots: StackSnapshots, limit_s: float = 0.1) -> None:
        super().__init__(name="gate-watchdog", daemon=True)
        self.last = last
        self.snapshots = snapshots
        self.limit_s = limit_s
        self.running = True
        self.stalls: list[dict[str, Any]] = []
        self.label = ""

    def run(self) -> None:
        gui = threading.main_thread().ident
        current: dict[str, Any] | None = None
        while self.running:
            time.sleep(0.02)
            lag = time.perf_counter() - self.last[0]
            if lag > self.limit_s:
                if current is None:
                    current = {
                        "label": self.label,
                        "start": self.last[0],
                        "samples": 0,
                        "gui": Counter(),
                        "others": Counter(),
                    }
                stacks = self.snapshots.take()
                names = {t.ident: t.name for t in threading.enumerate()}
                current["samples"] += 1
                if gui in stacks:
                    own = [f for f in stacks[gui] if f.startswith("beatneat/")]
                    current["gui"][" <- ".join(own[:6]) or _QT_ONLY] += 1
                for ident, top in stacks.items():
                    name = names.get(ident, str(ident))
                    if ident == gui or name in _SKIPPED_THREADS:
                        continue
                    own = [f for f in top[:12] if f.startswith("beatneat/")]
                    current["others"][f"{name}: " + " <- ".join((own or top[:12])[:4])] += 1
            elif current is not None:
                current["ms"] = round((time.perf_counter() - current["start"]) * 1000.0, 1)
                current["gui"] = current["gui"].most_common(4)
                current["others"] = current["others"].most_common(4)
                self.stalls.append(current)
                current = None


class Sampler(threading.Thread):
    """``--profile``: where the GUI thread's busy time goes, and what the other threads run.

    Every ``interval`` it looks at the heartbeat: when the GUI thread has not beaten for 12 ms
    it is busy, and its innermost application frame (or "Qt") and the outermost application
    frames that led there are counted under the current section's label. The other threads'
    innermost application frames are counted at every sample."""

    def __init__(
        self, last: list[float], snapshots: StackSnapshots, interval: float = 0.004
    ) -> None:
        super().__init__(name="gate-sampler", daemon=True)
        self.last = last
        self.snapshots = snapshots
        self.interval = interval
        self.running = True
        self.label = "start-up"
        self.gui_inner: dict[str, Counter[str]] = {}
        self.gui_outer: dict[str, Counter[str]] = {}
        self.others: dict[str, Counter[str]] = {}
        self.busy_samples: Counter[str] = Counter()
        self.samples: Counter[str] = Counter()

    def run(self) -> None:
        gui = threading.main_thread().ident
        while self.running:
            time.sleep(self.interval)
            label = self.label
            stacks = self.snapshots.take(80)
            self.samples[label] += 1
            if time.perf_counter() - self.last[0] > 0.012 and gui in stacks:
                self.busy_samples[label] += 1
                own = [f for f in stacks[gui] if f.startswith("beatneat/")]
                inner = own[0] if own else _QT_ONLY
                outer = " <- ".join(own[-3:][::-1]) if own else _QT_ONLY
                self.gui_inner.setdefault(label, Counter())[inner] += 1
                self.gui_outer.setdefault(label, Counter())[outer] += 1
            names = {t.ident: t.name for t in threading.enumerate()}
            for ident, top in stacks.items():
                name = names.get(ident, "")
                if ident == gui or name in _SKIPPED_THREADS:
                    continue
                own = [f for f in top[:40] if f.startswith("beatneat/")]
                if not own:
                    continue  # waiting in the standard library (pool feeders, idle lanes)
                key = f"{own[0]} <- {own[-1]}" if len(own) > 1 else own[0]
                self.others.setdefault(label, Counter())[key] += 1

    def report(self, top: int = 25) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for label in self.samples:
            out[label] = {
                "samples": self.samples[label],
                "gui_busy_samples": self.busy_samples[label],
                "gui_busy_share": round(self.busy_samples[label] / max(1, self.samples[label]), 3),
                "gui_inner": self.gui_inner.get(label, Counter()).most_common(top),
                "gui_outer": self.gui_outer.get(label, Counter()).most_common(top),
                "others": self.others.get(label, Counter()).most_common(top),
            }
        return out


def write_profile(profiler: Any, stem: Path) -> dict[str, Any]:
    """``--cprofile``: the GUI thread's calls (``.pstats`` and a text table of the application's
    functions by their own time and by their total time, with their call counts)."""

    import io
    import pstats

    profiler.dump_stats(str(stem.with_suffix(".pstats")))
    text = io.StringIO()
    stats = pstats.Stats(profiler, stream=text)
    stats.sort_stats("tottime").print_stats("beatneat", 60)
    stats.sort_stats("cumulative").print_stats("beatneat", 80)
    stem.with_suffix(".txt").write_text(text.getvalue(), encoding="utf-8")
    calls: Counter[str] = Counter()
    for (filename, _line, name), entry in stats.stats.items():  # type: ignore[attr-defined]
        if "beatneat" in filename:
            calls[f"{Path(filename).stem}.{name}"] += entry[1]
    return {"file": str(stem.with_suffix(".pstats")), "most_called": calls.most_common(40)}


def gap_stats(gaps: list[float]) -> dict[str, Any]:
    if not gaps:
        return {"beats": 0, "max_ms": 0.0, "p95_ms": 0.0, "over_33": 0, "over_50": 0}
    ordered = sorted(gaps)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return {
        "beats": len(gaps),
        "max_ms": round(ordered[-1], 2),
        "p95_ms": round(p95, 2),
        "median_ms": round(statistics.median(ordered), 2),
        "over_33": sum(1 for g in gaps if g > FRAME_MS),
        "over_50": sum(1 for g in gaps if g > 50.0),
        "sum_over_33_ms": round(sum(g for g in gaps if g > FRAME_MS), 1),
    }


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, required=True, help="a seeded sandbox root")
    parser.add_argument("--out", type=Path, required=True, help="the run folder")
    parser.add_argument("--label", required=True, help="the report's name")
    parser.add_argument("--sections", default="all", help="comma-separated sections")
    parser.add_argument("--wait-idle", action="store_true", help="wait for the start-up work")
    parser.add_argument("--fresh-state", action="store_true", help="forget the interface state")
    parser.add_argument("--profile", action="store_true", help="sample the GUI thread's time")
    parser.add_argument("--src", type=Path, default=None, help="another head's src folder")
    parser.add_argument(
        "--desktop-runtime",
        action="store_true",
        help="tune the interpreter as the desktop application does",
    )
    parser.add_argument(
        "--cprofile", action="store_true", help="profile the GUI thread's calls during start-up"
    )
    parser.add_argument(
        "--screen-widths", default=",".join(str(w) for w in SCREEN_WIDTHS), help="screens"
    )
    parser.add_argument("--screen-height", type=int, default=1000)
    parser.add_argument(
        "--slow-events",
        type=float,
        default=0.0,
        help="record every event the GUI thread took longer than this many ms to deliver",
    )
    parser.add_argument(
        "--stack-dump-seconds",
        type=float,
        default=0.0,
        help="write every thread's stack to <label>-stacks.txt this often (a hung run)",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse(argv)
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise SystemExit("offscreen only: set QT_QPA_PLATFORM=offscreen")
    if args.src is not None:
        if not (args.src / "beatneat" / "__init__.py").is_file():
            raise SystemExit(f"--src {args.src} has no beatneat package")
        sys.path.insert(0, str(args.src.absolute()))
    args.out.mkdir(parents=True, exist_ok=True)
    temp = Path(os.environ.get("TEMP", str(args.out)))
    redirect_platform_folders(args.out / "platform")
    guards = Guards([args.root, args.out, temp])
    report: dict[str, Any] = {
        "label": args.label,
        "frame_target_ms": FRAME_MS,
        "sections": {},
        "options": {
            "wait_idle": args.wait_idle,
            "fresh_state": args.fresh_state,
            "profile": args.profile,
            "src": None if args.src is None else str(args.src),
            "desktop_runtime": args.desktop_runtime,
        },
    }
    from beatneat.application.uat_seed import load_synthetic_uat

    paths = load_synthetic_uat(args.root)
    if args.fresh_state:
        report["forgotten_interface_rows"] = forget_interface_state(paths.database_path)
    sys.addaudithook(guards.hook)

    stack_file = None
    if args.stack_dump_seconds > 0:
        import faulthandler

        stack_file = (args.out / f"{args.label}-stacks.txt").open("w", encoding="utf-8")
        faulthandler.dump_traceback_later(args.stack_dump_seconds, repeat=True, file=stack_file)
    gil = GilTick()
    gil.start()
    deferred_fires: Counter[str] = Counter()
    try:
        import beatneat.ui.deferred_layout as deferred

        original = deferred.deferred_layout_timer

        def counting(owner: Any, update: Callable[[], None]) -> Any:
            name = type(owner).__name__

            def wrapped() -> None:
                deferred_fires[name] += 1
                update()

            return original(owner, wrapped)

        deferred.deferred_layout_timer = counting  # type: ignore[assignment]
        report["deferred_layout"] = True
    except ImportError:
        report["deferred_layout"] = False

    started = time.perf_counter()
    from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
    from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

    from beatneat import APP_NAME, __version__
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui import app as desktop_app
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    imports_s = time.perf_counter() - started
    import beatneat

    report["code"] = {"version": __version__, "package": str(Path(beatneat.__file__).parent)}
    restore_timer = fine_timer()
    if args.desktop_runtime:
        sys.setswitchinterval(getattr(desktop_app, "GUI_SWITCH_INTERVAL_SECONDS", 0.001))
    engine = create_database(paths.database_path)
    sessions = create_session_factory(engine)
    settings = desktop_app.load_user_settings(sessions)
    watchdog_label = ["start-up"]
    slow_events: list[dict[str, Any]] = []
    if args.slow_events > 0 and QApplication.instance() is None:
        threshold_s = args.slow_events / 1000.0
        depth = [0]
        nested: list[list[tuple[float, str]]] = []

        class TimedApplication(QApplication):
            """``--slow-events``: each event's delivery time, with the slowest events it sent."""

            def notify(self, receiver: Any, event: Any) -> bool:
                depth[0] += 1
                nested.append([])
                started = time.perf_counter()
                try:
                    return bool(super().notify(receiver, event))
                finally:
                    took = time.perf_counter() - started
                    inner = nested.pop()
                    depth[0] -= 1
                    if took >= threshold_s:
                        try:
                            name = f"{type(receiver).__name__}:{receiver.objectName()}"
                            owner = receiver.parent()
                            if owner is not None and not receiver.objectName():
                                # A timer or a task runner: whose it is.
                                name += f" of {type(owner).__name__}:{owner.objectName()}"
                        except RuntimeError:
                            name = type(receiver).__name__
                        what = f"{name} {event.type().name}"
                        if nested:
                            nested[-1].append((took, what))
                        if depth[0] == 0:
                            slow_events.append(
                                {
                                    "at": round(started - PROCESS_START, 3),
                                    "ms": round(took * 1000.0, 1),
                                    "event": what,
                                    "label": watchdog_label[0],
                                    "inside": [
                                        f"{round(ms * 1000.0, 1)} {text}"
                                        for ms, text in sorted(inner, reverse=True)[:5]
                                    ],
                                }
                            )

        application = TimedApplication(sys.argv[:1])
    else:
        application = QApplication.instance() or QApplication(sys.argv[:1])
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)

    # -- the heartbeat and the event counters ---------------------------------------------------
    beats: list[tuple[float, float]] = []  # (time, gap ms)
    last = [time.perf_counter()]
    heartbeat = QTimer(application)
    heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
    heartbeat.setInterval(5)

    def beat() -> None:
        now = time.perf_counter()
        beats.append((now, (now - last[0]) * 1000.0))
        last[0] = now

    heartbeat.timeout.connect(beat)
    events: Counter[str] = Counter()
    layout_receivers: Counter[str] = Counter()
    polished: Counter[str] = Counter()
    layout_request = QEvent.Type.LayoutRequest
    resize_event = QEvent.Type.Resize
    polish_event = QEvent.Type.Polish

    class _Counter(QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:
            kind = event.type()
            if kind == layout_request:
                events["layout_request"] += 1
                layout_receivers[type(watched).__name__] += 1
            elif kind == resize_event:
                events["resize"] += 1
            elif kind == polish_event:
                polished[type(watched).__name__] += 1
            return False

    counter = _Counter()
    application.installEventFilter(counter)

    def pump(seconds: float) -> None:
        loop = QEventLoop()
        QTimer.singleShot(max(0, int(seconds * 1000)), loop.quit)
        loop.exec()

    def window_stats(since: float, until: float) -> dict[str, Any]:
        stats = gap_stats([gap for at, gap in beats if since < at <= until])
        stats["gil_worst_ms"] = gil.worst(since, until)
        return stats

    sampler: Sampler | None = None

    def label(text: str) -> None:
        watchdog_label[0] = text
        watchdog.label = text
        if sampler is not None:
            sampler.label = text

    def act(name: str, fn: Callable[[], Any], settle: float = 1.5) -> dict[str, Any]:
        watchdog.label = name
        watchdog_label[0] = name
        last[0] = time.perf_counter()
        fires_before = sum(deferred_fires.values())
        requests_before = events["layout_request"]
        since = time.perf_counter()
        error = None
        try:
            fn()
        except Exception as exc:  # recorded, never hidden
            error = f"{type(exc).__name__}: {exc}"
        sync_ms = (time.perf_counter() - since) * 1000.0
        pump(settle)
        stats = window_stats(since, time.perf_counter())
        stats["sync_ms"] = round(sync_ms, 2)
        stats["worst_ms"] = round(max(stats["max_ms"], sync_ms), 2)
        stats["deferred_fires"] = sum(deferred_fires.values()) - fires_before
        stats["layout_requests"] = events["layout_request"] - requests_before
        if error:
            stats["error"] = error
        return stats

    def idle(seconds: float = 5.0, bucket: float = 0.5, lead: float = 0.5) -> dict[str, Any]:
        pump(lead)  # let a last deferred pass run
        fires_before = sum(deferred_fires.values())
        events_before = dict(events)
        cpu0, wall0 = time.process_time(), time.perf_counter()
        last[0] = wall0
        buckets: list[tuple[int, int]] = []
        for _ in range(max(1, round(seconds / bucket))):
            f0, l0 = sum(deferred_fires.values()), events["layout_request"]
            pump(bucket)
            buckets.append((sum(deferred_fires.values()) - f0, events["layout_request"] - l0))
        cpu1, wall1 = time.process_time(), time.perf_counter()
        stats = window_stats(wall0, wall1)
        stats["cpu_percent"] = round((cpu1 - cpu0) / (wall1 - wall0) * 100.0, 2)
        stats["deferred_fires"] = sum(deferred_fires.values()) - fires_before
        stats["layout_requests"] = events["layout_request"] - events_before.get("layout_request", 0)
        stats["resizes"] = events["resize"] - events_before.get("resize", 0)
        active = [bool(f or n) for f, n in buckets]
        stats["active_buckets"] = sum(active)
        stats["buckets"] = len(active)
        # A loop keeps going: activity in each of the last three buckets (settling stops).
        stats["fit_loop"] = len(active) >= 3 and all(active[-3:])
        return stats

    # -- start-up -------------------------------------------------------------------------------
    construction = time.perf_counter()
    if hasattr(desktop_app, "register_bundled_fonts"):
        desktop_app.register_bundled_fonts()

    def build() -> Any:
        return MainWindow(
            sessions,
            user_settings=settings,
            diagnostics_log_path=paths.log_dir / "beatneat.jsonl",
            cache_dir=paths.cache_dir,
            show_disk_alerts=False,
            update_state_path=None,
            sqlite_folder=None,
            defer_startup_work=True,
        )

    window = desktop_app.build_main_window(application, settings, build)
    construction_s = time.perf_counter() - construction
    window.resize(1366, 768)
    painted = [False]

    class _Paint(QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:
            if event.type() == QEvent.Type.Paint and getattr(watched, "window", None):
                try:
                    if watched.window() is window:
                        painted[0] = True
                except RuntimeError:
                    pass
            return False

    paint = _Paint()
    application.installEventFilter(paint)
    profiler: Any = None
    if args.cprofile:
        import cProfile

        profiler = cProfile.Profile()
        profiler.enable()
    show = time.perf_counter()
    window.show()
    while not painted[0] and time.perf_counter() - show < 120:
        application.processEvents()
    application.processEvents()
    application.removeEventFilter(paint)
    first_paint_s = time.perf_counter() - show
    first_paint_at = time.perf_counter()
    stop_tracking: Callable[[], None] = lambda: None  # noqa: E731
    if args.desktop_runtime:
        import beatneat.ui.gui_thread_priority as priority

        freeze = getattr(priority, "freeze_start_up_objects", None)
        if freeze is not None:
            freeze()
        track = getattr(priority, "track_gui_activity", None)
        if track is not None:
            stop_tracking = track(application)
    widgets_at_show = len(window.findChildren(QWidget))
    heartbeat.start()
    last[0] = time.perf_counter()
    watchdog = Watchdog(last, StackSnapshots(args.out, f"{args.label}-watchdog"))
    watchdog.label = "start-up settle"
    watchdog.start()
    if args.profile:
        sampler = Sampler(last, StackSnapshots(args.out, f"{args.label}-sampler"))
        sampler.label = "start-up settle"
        sampler.start()
    settle_since = time.perf_counter()
    fires_at_show = sum(deferred_fires.values())
    pump(8.0)  # the deferred start-up work (Home's read) runs after the first frame
    startup: dict[str, Any] = {
        "process_to_first_paint_s": round(first_paint_at - PROCESS_START, 3),
        "imports_s": round(imports_s, 3),
        "construction_s": round(construction_s, 3),
        "first_paint_s": round(first_paint_s, 3),
        "widgets_at_show": widgets_at_show,
        "widget_budget": 9250,
        "after_show_8s": window_stats(settle_since, time.perf_counter()),
        "widgets_after_settle": len(window.findChildren(QWidget)),
    }
    report["sections"]["startup"] = startup
    if args.wait_idle:
        # Busy until Home's first read has been drawn and the process stays quiet for 3 s: the
        # reads that run in worker processes leave this process quiet while they work, so a
        # quiet process alone is not the end of the start-up work (0.8.61).
        home_view = getattr(window, "home_workspace", None)
        waited = time.perf_counter()
        quiet_seconds = 0
        home_read_at: float | None = None
        while time.perf_counter() - waited < 240 and quiet_seconds < 3:
            c0 = time.process_time()
            pump(1.0)
            read = home_view is None or getattr(home_view, "overview", None) is not None
            if read and home_read_at is None:
                home_read_at = time.perf_counter()
            quiet = (time.process_time() - c0) < 0.15
            quiet_seconds = quiet_seconds + 1 if quiet and read else 0
        if home_read_at is not None:
            startup["home_read_after_first_paint_s"] = round(home_read_at - first_paint_at, 1)
        startup["busy_after_settle_s"] = round(time.perf_counter() - waited - 3.0, 1)
        startup["busy_after_first_paint_s"] = round(time.perf_counter() - first_paint_at - 3.0, 1)
        startup["busy_window"] = window_stats(settle_since, time.perf_counter())
    if profiler is not None:
        profiler.disable()
        startup["cprofile"] = write_profile(profiler, args.out / f"{args.label}-startup")
    startup["deferred_fires_until_now"] = sum(deferred_fires.values()) - fires_at_show
    startup["deferred_fires_by_owner"] = dict(deferred_fires.most_common())
    home = getattr(window, "home_workspace", None)
    if home is not None:
        # Whether Home's first read has arrived and been drawn by the end of the section.
        rows = getattr(home, "change_rows", None)
        startup["home_read"] = getattr(home, "overview", None) is not None
        startup["home_activity_rows"] = len(rows()) if callable(rows) else None
    startup["layout_requests_by_receiver"] = dict(layout_receivers.most_common(25))
    startup["polished_by_class"] = dict(polished.most_common(25))

    def page(workspace: Any) -> None:
        window.navigation.setCurrentRow(int(workspace))

    wanted = set(ALL_SECTIONS) if args.sections == "all" else set(args.sections.split(","))

    def run(name: str, body: Callable[[], dict[str, Any]]) -> None:
        if name not in wanted:
            return
        label(name)
        fires_before = Counter(deferred_fires)
        try:
            result = body()
        except Exception:
            result = {"error": traceback.format_exc(limit=6)}
        result["deferred_fires_by_owner"] = dict((deferred_fires - fires_before).most_common())
        report["sections"][name] = result

    # -- Home at 1366 and 1920 ------------------------------------------------------------------
    def home_widths() -> dict[str, Any]:
        out: dict[str, Any] = {"open": act("open Home", lambda: page(Workspace.HOME), 2.0)}
        for w, h in ((1366, 768), (1920, 1080), (1366, 768), (1920, 1080)):
            key = f"{w}x{h}"
            out.setdefault(key, []).append(
                act(f"Home {key}", lambda w=w, h=h: window.resize(w, h), 2.0)
            )
            out.setdefault(f"idle {key}", []).append(idle(3.0))
        return out

    run("home_widths", home_widths)

    def configuration_card_widget() -> Any:
        from beatneat.ui.home_configuration_panel import ConfigurationPanel

        page(Workspace.HOME)
        pump(1.0)
        cards = window.findChildren(ConfigurationPanel)
        if not cards:
            return None
        card = cards[0]
        deadline = time.perf_counter() + 60
        while not getattr(card, "_facts", ()) and time.perf_counter() < deadline:
            pump(0.5)
        return card

    # -- the Configuration card sweep -----------------------------------------------------------
    def configuration_card() -> dict[str, Any]:
        card = configuration_card_widget()
        if card is None:
            return {"skipped": "no ConfigurationPanel"}
        coarse: list[dict[str, Any]] = []
        switch_widths: dict[int, int] = {}

        def probe(w: int, h: int, name: str) -> dict[str, Any]:
            stats = act(f"{name} {w}x{h}", lambda w=w, h=h: window.resize(w, h), 0.35)
            after = idle(1.5, bucket=0.5, lead=0.0)
            return {
                "w": w,
                "h": h,
                "card_w": card.width(),
                "narrow": bool(getattr(card, "_narrow", False)),
                "worst_ms": stats["worst_ms"],
                "gil_ms": max(stats["gil_worst_ms"], after["gil_worst_ms"]),
                "idle_fires": after["deferred_fires"],
                "idle_layout_requests": after["layout_requests"],
                "idle_loop": after["fit_loop"],
            }

        for h in (600, 700, 768, 860, 960, 1080):
            previous = None
            for w in range(1400, 1701, 20):
                entry = probe(w, h, "card")
                coarse.append(entry)
                if previous is not None and previous != entry["narrow"] and h not in switch_widths:
                    switch_widths[h] = w
                previous = entry["narrow"]
        fine: list[dict[str, Any]] = []
        for h in (600, 768, 960, 1080):
            for w in range(1560, 1611, 1):
                fine.append(probe(w, h, "card fine"))
        for h in (600, 768, 960, 1080):  # back down across the switch: no stuck state
            for w in range(1610, 1559, -2):
                fine.append(probe(w, h, "card down"))
        every = coarse + fine
        return {
            "threshold": getattr(card, "_wide_minimum", None),
            "switch_window_widths": switch_widths,
            "steps": len(every),
            "worst_ms": max(e["worst_ms"] for e in every),
            "gil_worst_ms": max(e["gil_ms"] for e in every),
            "steps_over_33": sum(1 for e in every if e["worst_ms"] > FRAME_MS),
            "idle_fire_steps": sum(1 for e in every if e["idle_fires"]),
            "idle_loop_steps": sum(1 for e in every if e["idle_loop"]),
            "card_width_range": [min(e["card_w"] for e in every), max(e["card_w"] for e in every)],
            "wide_steps": sum(1 for e in every if not e["narrow"]),
            "idle_layout_steps": sum(1 for e in every if e["idle_layout_requests"]),
            "rows": every,
        }

    run("configuration_card", configuration_card)
    window.resize(1366, 768)
    pump(1.0)

    # -- screenshots of Home and its Configuration card -----------------------------------------
    def screens() -> dict[str, Any]:
        card = configuration_card_widget()
        out: dict[str, Any] = {}
        for width in (int(w) for w in args.screen_widths.split(",") if w):
            window.resize(width, args.screen_height)
            pump(2.0)
            idle(1.0)
            name = f"{args.label}-home-{width}"
            window.grab().save(str(args.out / f"{name}.png"))
            entry: dict[str, Any] = {"window": [window.width(), window.height()]}
            if card is not None:
                card.grab().save(str(args.out / f"{name}-card.png"))
                entry.update(
                    card_width=card.width(),
                    card_height=card.height(),
                    narrow=bool(getattr(card, "_narrow", False)),
                    compact=bool(getattr(card, "_compact", False)),
                    wide_minimum=getattr(card, "_wide_minimum", None),
                    clipped=card.minimumSizeHint().width() > card.width(),
                )
            out[str(width)] = entry
        window.resize(1366, 768)
        pump(1.0)
        return out

    run("screens", screens)

    # -- Library's first open and first resize --------------------------------------------------
    def library_first() -> dict[str, Any]:
        out: dict[str, Any] = {"open": act("Library first open", lambda: page(Workspace.LIBRARY))}
        out["first_resize"] = act("Library 1100", lambda: window.resize(1100, 860), 1.0)
        out["second_resize"] = act("Library 1500", lambda: window.resize(1500, 860), 1.0)
        out["idle"] = idle(3.0)
        window.resize(1366, 768)
        page(Workspace.HOME)
        pump(1.0)
        return out

    run("library_first", library_first)

    # -- Settings groups and Network privacy ----------------------------------------------------
    def settings_groups() -> dict[str, Any]:
        out: dict[str, Any] = {"open": act("open Settings", lambda: page(Workspace.SETTINGS), 3.0)}
        workspace = window.settings_workspace
        index = workspace.group_index
        names = [index.item(i).text() for i in range(index.count())]
        for rnd in ("cold", "warm"):
            rows = []
            for i, name in enumerate(names):
                stats = act(f"group {name}", lambda i=i: index.setCurrentRow(i), 1.0)
                rows.append(
                    {
                        "group": name,
                        **{k: stats[k] for k in ("sync_ms", "worst_ms", "gil_worst_ms", "over_33")},
                        "layout_requests": stats["layout_requests"],
                    }
                )
            out[rnd] = rows
        find = getattr(workspace, "find_control", None)
        target = find("onlineLookupCheckBox") if find is not None else None
        if target is None:
            out["network_privacy"] = {"skipped": "no onlineLookupCheckBox"}
        else:
            act(
                "open Network privacy",
                lambda: workspace.open_setting("providers", "onlineLookupCheckBox"),
                1.5,
            )
            initial = target.isChecked()
            toggles = []
            for n in range(6):
                stats = act(f"toggle {n}", target.click, 1.5)
                toggles.append(
                    {
                        k: stats[k]
                        for k in (
                            "sync_ms",
                            "worst_ms",
                            "gil_worst_ms",
                            "over_33",
                            "deferred_fires",
                        )
                    }
                )
            out["network_privacy"] = {
                "initial": initial,
                "final": target.isChecked(),
                "toggles": toggles,
            }
        out["idle"] = idle(5.0)
        return out

    run("settings_groups", settings_groups)

    # -- tool windows: every Tools entry opened (cold) and again (warm); nothing is started -----
    def tool_windows() -> dict[str, Any]:
        from PySide6.QtWidgets import QDialog

        from beatneat.ui.tool_catalog import TOOL_GROUPS

        keys = []
        for group in TOOL_GROUPS:
            for entry in getattr(group, "entries", None) or getattr(group, "tools", ()):
                keys.append(entry.key)
        closed: list[str] = []

        def close_dialogs() -> None:
            modal = QApplication.activeModalWidget()
            if modal is not None:
                closed.append(type(modal).__name__)
                modal.close()
            for widget in QApplication.topLevelWidgets():
                if isinstance(widget, QDialog) and widget.isVisible() and widget is not modal:
                    closed.append(type(widget).__name__)
                    widget.reject()

        closer = QTimer(application)
        closer.setInterval(300)
        closer.timeout.connect(close_dialogs)
        closer.start()
        out: dict[str, Any] = {"open": act("open Tools", lambda: page(Workspace.TOOLS), 3.0)}
        try:
            for rnd in ("cold", "warm"):
                rows = []
                for key in keys:
                    before = len(closed)
                    stats = act(
                        f"tool {key}", lambda key=key: window.tools_wiring.open_tool(key), 1.2
                    )
                    row = {
                        "tool": key,
                        "sync_ms": stats["sync_ms"],
                        "worst_ms": stats["worst_ms"],
                        "gil_worst_ms": stats["gil_worst_ms"],
                        "over_33": stats["over_33"],
                        "dialogs_closed": closed[before:],
                    }
                    if "error" in stats:
                        row["error"] = stats["error"]
                    rows.append(row)
                    page(Workspace.TOOLS)
                    pump(0.2)
                out[rnd] = rows
        finally:
            closer.stop()
            close_dialogs()
        out["idle"] = idle(5.0)
        return out

    run("tool_windows", tool_windows)
    page(Workspace.HOME)
    pump(1.0)

    # -- resize sweeps with idle checks ---------------------------------------------------------
    def resize_sweeps() -> dict[str, Any]:
        out: dict[str, Any] = {}
        pages = (
            ("home", Workspace.HOME),
            ("library", Workspace.LIBRARY),
            ("settings", Workspace.SETTINGS),
        )
        for name, workspace in pages:
            opened = act(f"open {name}", lambda workspace=workspace: page(workspace), 3.0)
            steps = []
            requests = 0
            for w in list(range(1100, 1941, 40)) + list(range(1940, 1099, -60)):
                stats = act(f"{name} {w}", lambda w=w: window.resize(w, 860), 0.2)
                steps.append(stats["worst_ms"])
                requests += stats["layout_requests"]
            heights = []
            for h in range(640, 1081, 40):
                stats = act(f"{name} h{h}", lambda h=h: window.resize(1366, h), 0.2)
                heights.append(stats["worst_ms"])
            out[name] = {
                "open_worst_ms": opened["worst_ms"],
                "width_steps": len(steps),
                "width_worst_ms": round(max(steps), 2),
                "width_mean_ms": round(statistics.mean(steps), 2),
                "width_over_33": sum(1 for s in steps if s > FRAME_MS),
                "width_layout_requests": requests,
                "height_steps": len(heights),
                "height_worst_ms": round(max(heights), 2),
                "height_over_33": sum(1 for s in heights if s > FRAME_MS),
                "idle_after": idle(5.0),
            }
            window.resize(1366, 768)
            pump(0.5)
        return out

    run("resize_sweeps", resize_sweeps)

    # -- Library and Review ---------------------------------------------------------------------
    def scroll_view(view: Any, name: str, steps: int = 60) -> dict[str, Any]:
        bar = view.verticalScrollBar()
        results = []
        for n in range(steps):
            stats = act(
                f"{name} page {n}", lambda: bar.setValue(bar.value() + bar.pageStep()), 0.05
            )
            results.append(stats["worst_ms"])
        top = act(f"{name} top", lambda: bar.setValue(0), 0.5)
        end = act(f"{name} end", lambda: bar.setValue(bar.maximum()), 1.0)
        return {
            "view": type(view).__name__,
            "pages": steps,
            "worst_ms": round(max(results), 2),
            "p95_ms": round(sorted(results)[int(len(results) * 0.95) - 1], 2),
            "mean_ms": round(statistics.mean(results), 2),
            "over_33": sum(1 for r in results if r > FRAME_MS),
            "jump_top_ms": top["worst_ms"],
            "jump_end_ms": end["worst_ms"],
            "maximum": bar.maximum(),
        }

    def biggest_view(widget: Any) -> Any:
        views = [
            v
            for v in widget.findChildren(QAbstractScrollArea)
            if v.isVisible() and v.verticalScrollBar().maximum() > 0
        ]
        return max(views, key=lambda v: v.verticalScrollBar().maximum(), default=None)

    def library() -> dict[str, Any]:
        out: dict[str, Any] = {
            "first_open": act("open Library", lambda: page(Workspace.LIBRARY), 8)
        }
        holder = getattr(window, "library_workspace", None) or getattr(window, "library_page", None)
        view = biggest_view(holder) if holder is not None else None
        out["scroll"] = scroll_view(view, "library") if view is not None else {"skipped": "none"}
        out["reopen"] = act(
            "Library again", lambda: (page(Workspace.HOME), page(Workspace.LIBRARY)), 3.0
        )
        return out

    run("library", library)

    def review() -> dict[str, Any]:
        out: dict[str, Any] = {"first_open": act("open Review", lambda: page(Workspace.REVIEW), 8)}
        holder = getattr(window, "review_workspace", None) or window
        view = biggest_view(holder)
        out["scroll"] = scroll_view(view, "review") if view is not None else {"skipped": "none"}
        return out

    run("review", review)

    label("final idle")
    report["sections"]["final_idle"] = idle(10.0)
    report["deferred_fires_by_owner"] = dict(deferred_fires.most_common())
    report["layout_requests_by_receiver"] = dict(layout_receivers.most_common(30))
    report["gil"] = {
        "ticks": gil.ticks,
        "late_over_2ms": len(gil.events),
        "worst_ms": round(max((late for _, late in gil.events), default=0.0), 2),
        "over_33": sum(1 for _, late in gil.events if late > FRAME_MS),
    }
    watchdog.running = False
    if sampler is not None:
        sampler.running = False
        report["profile"] = sampler.report()
    report["stalls_over_100ms"] = sorted(watchdog.stalls, key=lambda st: -st.get("ms", 0))[:40]
    if args.slow_events > 0:
        report["slow_events"] = sorted(slow_events, key=lambda e: -e["ms"])[:200]
        by_kind: Counter[str] = Counter()
        for entry in slow_events:
            by_kind[entry["event"]] += entry["ms"]
        report["slow_events_by_kind_ms"] = [(k, round(v, 1)) for k, v in by_kind.most_common(40)]
    report["guards_refused"] = guards.refused
    report["guards_allowed_version_probes"] = guards.allowed_probes
    report["heartbeat_overall"] = gap_stats([gap for _, gap in beats])
    report["total_s"] = round(time.perf_counter() - PROCESS_START, 1)
    gil.running = False
    heartbeat.stop()
    (args.out / f"{args.label}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    window.close()
    application.processEvents()
    stop_tracking()
    engine.dispose()
    restore_timer()
    if stack_file is not None:
        import faulthandler

        faulthandler.cancel_dump_traceback_later()
        stack_file.close()
    summary = {k: report[k] for k in ("label", "gil", "heartbeat_overall", "total_s")}
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
