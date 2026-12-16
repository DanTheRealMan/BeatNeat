"""Measure the desktop's start-up on a synthetic UAT sandbox (0.8.x, faster start-up).

Each run is a fresh Python process (so the imports are timed as a real start pays them) that
opens the sandbox's database the way ``ui/app.launch_app`` does, builds the main window, shows
it and waits for its first paint, then reports:

* **process start → interpreter ready**, the **imports** (PySide6 and the window's modules), the
  database and settings, the application (``QApplication``, the bundled fonts);
* the **MainWindow construction**, the **style sheet** (applied once the window is built, as
  ``ui/app.build_main_window`` does; code from before 0.8.x applies it with the application, and
  the construction then includes its cost), the **show** and the **first paint**, and the total
  from process start to the first paint (the window visible);
* each **page builder's** time while the window is built (Home, Library, Review, Duplicates,
  Tools, Activity, Research, Analytics, Settings, Help, the shell, the Help side panel, …); a
  page built on first open shows ``0`` here and its time under the first opens;
* with ``--open-pages``, the **first open** of every workspace and of Help (the full guide) after
  the first paint: from the click until the page is built and painted.

* with ``--open-help SECTION``, **Help's full guide opened on SECTION** after the first paint
  (0.8.x, part U): the call, its first paint, when the view is complete (every piece of the
  guide that falls in the view built), when the whole guide is built, the pieces that appeared
  in the view after the first paint (0 when it opens looking complete), how often the scroll
  range changed, and the longest the window was busy after the first paint (the longest
  freeze: the largest gap between a 5 ms timer's firings).

``--fresh-state`` (0.8.61) deletes the sandbox's remembered interface state before each run; the
platform folders (LOCALAPPDATA, APPDATA, platformdirs) point into the sandbox.

``--stylesheet both`` (the default) runs every repeat with and without the application style
sheet, so the cost of polishing under it shows; ``on`` or ``off`` runs one. ``--repeat N`` runs
each variant N times and reports each figure's fastest and slowest run.

Safety: the window is built on Qt's ``offscreen`` platform only, so nothing ever appears on the
screen; the sandbox must be a completed ``seed-uat`` root (named ``mp3-cleaner-uat-…``,
validated by ``application/uat_seed.load_synthetic_uat``), and the window gets no update-check
state, no SQLite folder and no disk alerts, so nothing reaches the network, the keyring or the
production database. The writer lease is not taken (it costs 0.2-0.4 s after ``desktop_started``
in the desktop application).

Usage: ``.venv/Scripts/python.exe scripts/measure_startup.py --root
%TEMP%\\startup\\mp3-cleaner-uat-startup [--repeat 3]
[--stylesheet both|on|off] [--open-pages] [--open-help overview] [--json report.json]``.
"""

from __future__ import annotations

import time

_INTERPRETER_READY = time.time()

import argparse  # noqa: E402  (timed from the first line)
import itertools  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from collections.abc import Callable, Iterator, Sequence  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

PAGE_BUILDERS: tuple[tuple[str, str, str], ...] = (
    # (label, module, "Class.method" or "Class" for its __init__)
    ("Top bar", "beatneat.ui.design_system", "TopBar"),
    ("Home", "beatneat.ui.home_workspace", "HomeWorkspace"),
    ("Library", "beatneat.ui.library_page", "LibraryPage.build_page"),
    ("Review", "beatneat.ui.review_page", "ReviewPage.build_page"),
    ("Duplicates", "beatneat.ui.look_alikes_controller", "LookAlikesController.build_page"),
    ("Tools", "beatneat.ui.tools_wiring", "ToolsWiring.build_page"),
    ("Activity", "beatneat.ui.main_window", "MainWindow.build_activity_page"),
    ("Research", "beatneat.ui.design_system", "ResearchWorkspace"),
    ("Analytics", "beatneat.ui.analytics_workspace", "AnalyticsWorkspace"),
    ("Settings", "beatneat.ui.main_window", "MainWindow.build_settings_page"),
    ("Settings info buttons", "beatneat.ui.settings_workspace", "SettingsWorkspace.build_info"),
    ("Help (full guide)", "beatneat.ui.documentation_workspace", "DocumentationWorkspace"),
    ("Help sections", "beatneat.ui.documentation_workspace", "DocumentationWorkspace.build"),
    ("Shell wiring", "beatneat.ui.shell_wiring", "ShellWiring"),
    ("Help panel and tour", "beatneat.ui.guidance", "GuidanceController"),
    ("Assistant panel", "beatneat.ui.assistant_panel", "AssistantPanel"),
    ("Activity strip", "beatneat.ui.job_surface_controller", "JobSurfaceController.build"),
    ("Action icons", "beatneat.ui.main_window", "decorate_action_buttons"),
    ("Control tooltips", "beatneat.ui.navigation_controller", "NavigationController.help"),
    ("Track menus", "beatneat.ui.track_menu_controller", "TrackMenuController.install"),
    ("Row heights", "beatneat.ui.settings_form", "SettingsForm.apply_display_scale"),
)

# The builders' real names, tried in order (a builder renamed by the lazy pages keeps its row).
_ALIASES: dict[str, tuple[str, ...]] = {
    "LookAlikesController.build_page": ("build_duplicates_page",),
    "ToolsWiring.build_page": ("build_tools_page",),
    "MainWindow.build_activity_page": ("_build_activity_page", "build_activity_page"),
    "MainWindow.build_settings_page": ("_build_settings_page", "build_settings_page"),
    "SettingsWorkspace.build_info": ("_install_info_buttons", "_install_group_info"),
    "DocumentationWorkspace.build": ("_build_piece",),
    "JobSurfaceController.build": ("build_job_surface",),
    "NavigationController.help": ("install_control_help",),
}

# The workspaces opened by ``--open-pages``, in rail order, then Help's full guide.
OPEN_ORDER: tuple[str, ...] = (
    "LIBRARY",
    "REVIEW",
    "DUPLICATES",
    "TOOLS",
    "ACTIVITY",
    "ANALYTICS",
    "SETTINGS",
    "DOCUMENTATION",
    "HOME",
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="a completed seed-uat root")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--stylesheet", choices=("both", "on", "off"), default="both")
    parser.add_argument("--open-pages", action="store_true", help="time each page's first open")
    parser.add_argument(
        "--open-help", metavar="SECTION", help="time Help's full guide opened on SECTION"
    )
    parser.add_argument(
        "--help-wait", type=float, default=40.0, help="seconds to follow the guide's build"
    )
    parser.add_argument("--size", default="", help="the window's size, WIDTHxHEIGHT")
    parser.add_argument("--json", type=Path, help="also write the report as JSON")
    parser.add_argument(
        "--fresh-state",
        action="store_true",
        help="forget the sandbox's remembered interface state before each run (0.8.61)",
    )
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-stylesheet", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return _child(
            args.root,
            stylesheet=not args.no_stylesheet,
            open_pages=args.open_pages,
            open_help=args.open_help,
            help_wait=args.help_wait,
            size=args.size,
        )
    variants = {"both": (True, False), "on": (True,), "off": (False,)}[args.stylesheet]
    runs: dict[str, list[dict[str, Any]]] = {}
    for _repeat in range(max(1, args.repeat)):
        for stylesheet in variants:
            if args.fresh_state:
                _forget_interface_state(args.root)
            name = "with style sheet" if stylesheet else "without style sheet"
            runs.setdefault(name, []).append(
                _spawn(
                    args.root,
                    stylesheet=stylesheet,
                    open_pages=args.open_pages,
                    open_help=args.open_help,
                    help_wait=args.help_wait,
                    size=args.size,
                )
            )
    report = {"root": str(args.root), "cpu_count": os.cpu_count(), "runs": runs}
    if args.json is not None:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    _print_report(runs)
    return 0


def _forget_interface_state(root: Path) -> int:
    """``--fresh-state`` (0.8.61): delete the sandbox database's ``ui-*`` settings rows (the
    Library view, column widths, Home's folds), so every run builds the same window."""

    import sqlite3

    from beatneat.application.uat_seed import load_synthetic_uat

    connection = sqlite3.connect(load_synthetic_uat(root).database_path)
    try:
        with connection:
            cursor = connection.execute("DELETE FROM app_settings WHERE key LIKE 'ui-%'")
        return cursor.rowcount
    finally:
        connection.close()


def _redirect_platform_folders(base: Path) -> None:
    """LOCALAPPDATA, APPDATA and platformdirs point into ``base`` (0.8.61): nothing the window
    reads or writes through the platform folders reaches the user's own application folders."""

    local, roaming, common = base / "localappdata", base / "roaming", base / "programdata"
    for folder in (local, roaming, common):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ["APPDATA"] = str(roaming)
    # 0.8.64: platformdirs' own overrides as well, so the child processes it starts stay in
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
        raise RuntimeError(f"refused by measure_startup: platform folder {csidl_name}")

    platform_windows.get_win_folder = sandbox_folder  # type: ignore[assignment]


def _spawn(
    root: Path,
    *,
    stylesheet: bool,
    open_pages: bool,
    open_help: str | None = None,
    help_wait: float = 40.0,
    size: str = "",
) -> dict[str, Any]:
    command = [sys.executable, str(Path(__file__).resolve()), "--child", "--root", str(root)]
    if not stylesheet:
        command.append("--no-stylesheet")
    if open_pages:
        command.append("--open-pages")
    if open_help:
        command.extend(["--open-help", open_help, "--help-wait", str(help_wait)])
    if size:
        command.extend(["--size", size])
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    started = time.time()
    completed = subprocess.run(
        command, capture_output=True, text=True, env=environment, timeout=900, check=False
    )
    if completed.returncode != 0:
        raise SystemExit(f"measurement run failed ({completed.returncode}):\n{completed.stderr}")
    line = next(text for text in reversed(completed.stdout.splitlines()) if text.startswith("{"))
    result: dict[str, Any] = json.loads(line)
    marks: dict[str, float] = result.pop("marks")
    result["process_start_to_interpreter"] = marks["interpreter"] - started
    result["process_start_to_first_paint"] = marks["first_paint"] - started
    return result


def _child(
    root: Path,
    *,
    stylesheet: bool,
    open_pages: bool,
    open_help: str | None = None,
    help_wait: float = 40.0,
    size: str = "",
) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if os.environ["QT_QPA_PLATFORM"] != "offscreen":
        raise SystemExit("measure_startup builds windows on the offscreen platform only")
    _redirect_platform_folders(root / "measure-startup-profile")
    marks: dict[str, float] = {"interpreter": _INTERPRETER_READY}
    phases: dict[str, float] = {}
    started = time.perf_counter()
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtWidgets import QApplication

    from beatneat import APP_NAME, __version__
    from beatneat.application.uat_seed import load_synthetic_uat
    from beatneat.ui import app as desktop_app
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    phases["imports"] = time.perf_counter() - started
    builders = _BuilderTimer()
    builders.install()

    mark = time.perf_counter()
    paths = load_synthetic_uat(root)
    from beatneat.db.engine import create_database, create_session_factory

    engine = create_database(paths.database_path)
    session_factory = create_session_factory(engine)
    user_settings = desktop_app.load_user_settings(session_factory)
    phases["database_and_settings"] = time.perf_counter() - mark

    mark = time.perf_counter()
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication(sys.argv[:1])
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)
    application.setWindowIcon(desktop_app.load_application_icon())
    desktop_app.register_bundled_fonts()
    # 0.8.61: the style sheet's builder moved to ui/appearance.py (ui/app.py kept no alias).
    stylesheet_of = getattr(desktop_app, "appearance_stylesheet", None)
    if stylesheet_of is None:
        from beatneat.ui.appearance import appearance_stylesheet as stylesheet_of
    style_sheet = stylesheet_of(user_settings.theme, user_settings.font_size)
    # As launch_app does: before 0.8.x (faster start-up) the style sheet was applied before the
    # window was built; since then ui/app.build_main_window applies it once the window is built.
    applies_after = hasattr(desktop_app, "build_main_window")
    if stylesheet and not applies_after:
        application.setStyleSheet(style_sheet)
    phases["application"] = time.perf_counter() - mark

    mark = time.perf_counter()
    window = MainWindow(
        session_factory,
        user_settings=user_settings,
        diagnostics_log_path=paths.log_dir / "beatneat.jsonl",
        cache_dir=paths.cache_dir,
        show_disk_alerts=False,
        update_state_path=None,
        sqlite_folder=None,
        defer_startup_work=True,
    )
    phases["main_window_construction"] = time.perf_counter() - mark
    if stylesheet and applies_after:
        mark = time.perf_counter()
        application.setStyleSheet(style_sheet)
        phases["style_sheet_after_construction"] = time.perf_counter() - mark
    painter = _PaintWatcher(window, QEvent, QObject)
    if size:
        width, _x, height = size.partition("x")
        window.resize(int(width), int(height))
    mark = time.perf_counter()
    window.show()
    phases["show"] = time.perf_counter() - mark
    mark = time.perf_counter()
    painter.wait(application)
    phases["first_paint"] = time.perf_counter() - mark
    marks["first_paint"] = time.time()

    first_opens: dict[str, float] = {}
    if open_pages:
        for name in OPEN_ORDER:
            workspace = Workspace[name]
            builders.phase = name.lower()
            painter.reset()
            mark = time.perf_counter()
            if workspace is Workspace.DOCUMENTATION:
                window.show_documentation("overview")
            else:
                window.navigation.setCurrentRow(int(workspace))
            painter.wait(application)
            first_opens[name.lower()] = time.perf_counter() - mark
    help_build: dict[str, Any] = {}
    if open_help:
        help_build = _measure_help(window, application, painter, open_help, help_wait)
    QTimer.singleShot(0, window.close)
    application.processEvents()
    window.close()
    window.deleteLater()
    application.processEvents()
    engine.dispose()
    print(
        json.dumps(
            {
                "marks": marks,
                "phases": phases,
                "builders": builders.by_phase.get("construction", {}),
                "builders_on_open": {
                    phase: totals
                    for phase, totals in builders.by_phase.items()
                    if phase != "construction"
                },
                "first_opens": first_opens,
                "help_build": help_build,
            }
        )
    )
    return 0


def _guide_pieces(page: Any) -> list[tuple[tuple[int, int], int, int] | None]:
    """Every piece of the guide in reading order (a section's frame, then its blocks): its key
    and its top and bottom in the guide's content, or None while it is not built. Reads the
    page's build state (``_sections``), so it measures code from before 0.8.x part U too."""

    from PySide6.QtCore import QPoint

    content = page._content
    pieces: list[tuple[tuple[int, int], int, int] | None] = []
    for index, build in enumerate(page._sections):
        panel = build.panel
        blocks = list(build.blocks) or [None] * len(build.pieces)
        if panel is None:
            pieces.extend([None] * (1 + len(blocks)))
            continue
        top = panel.mapTo(content, QPoint(0, 0)).y()
        first_block = next((widget for widget in blocks if widget is not None), None)
        frame_bottom = (
            first_block.mapTo(content, QPoint(0, 0)).y()
            if first_block is not None
            else top + panel.height()
        )
        pieces.append(((index, -1), top, frame_bottom))
        for position, widget in enumerate(blocks):
            if widget is None:
                pieces.append(None)
                continue
            y = widget.mapTo(content, QPoint(0, 0)).y()
            pieces.append(((index, position), y, y + widget.height()))
    return pieces


def _view_state(page: Any) -> tuple[bool, set[tuple[int, int]], int, int]:
    """(whether the view is complete, the built pieces in the view, built pieces, all pieces).

    A missing piece will be placed before the next built piece in reading order (after the last
    one at the end); the view is incomplete while such a place lies inside it below its topmost
    piece (a piece placed above the topmost piece in view leaves the view where it was), or
    while the built pieces end inside it with the guide unfinished."""

    scroll = page.content_scroll
    top = scroll.verticalScrollBar().value()
    bottom = top + scroll.viewport().height()
    pieces = _guide_pieces(page)
    shown = {piece[0] for piece in pieces if piece and piece[2] > top and piece[1] < bottom}
    built_pieces = [piece for piece in pieces if piece is not None]
    topmost = next((piece[1] for piece in built_pieces if piece[1] >= top), None)
    complete = bool(built_pieces)
    following: int | None = None  # the top of the next built piece, walking backwards
    last_bottom = max((piece[2] for piece in built_pieces), default=0)
    for piece in reversed(pieces):
        if piece is not None:
            following = piece[1]
            continue
        place = last_bottom if following is None else following
        if top < place < bottom and (topmost is None or place > topmost):
            complete = False
            break
    built = len(built_pieces)
    return complete, shown, built, len(pieces)


def _measure_help(
    window: Any, application: Any, painter: Any, section: str, wait: float
) -> dict[str, Any]:
    """Open Help's full guide on ``section`` and follow its build (see ``--open-help``)."""

    from PySide6.QtCore import QTimer

    page = window.documentation_workspace
    bar = page.content_scroll.verticalScrollBar()
    # The longest the event loop was busy: the largest gap between a 5 ms timer's firings.
    beats = [time.perf_counter()]
    heartbeat = QTimer()
    heartbeat.setInterval(5)
    heartbeat.timeout.connect(lambda: beats.append(time.perf_counter()))
    painter.reset()
    started = time.perf_counter()
    window.show_documentation(section)
    call = time.perf_counter() - started
    painter.wait(application)
    first_paint = time.perf_counter() - started
    beats.append(time.perf_counter())
    heartbeat.start()
    complete, initial, built_at_paint, total = _view_state(page)
    view_complete = first_paint if complete else None
    maxima = [bar.maximum()]
    appeared: set[tuple[int, int]] = set()
    whole: float | None = None
    idle_since: float | None = None
    deadline = started + wait
    built = built_at_paint
    while time.perf_counter() < deadline:
        application.processEvents()
        now = time.perf_counter() - started
        complete, shown, built, total = _view_state(page)
        appeared |= shown - initial
        if bar.maximum() != maxima[-1]:
            maxima.append(bar.maximum())
        if view_complete is None and complete:
            view_complete = now
        if built == total:
            whole = now
            break
        # The guide stopped building (built as it is read: nothing near the view is missing).
        if view_complete is not None and not page._filler.isActive():
            idle_since = now if idle_since is None else idle_since
            if now - idle_since > 1.0:
                break
        else:
            idle_since = None
    heartbeat.stop()
    gaps = [later - earlier for earlier, later in itertools.pairwise(beats[1:])]
    return {
        "section": section,
        "call": call,
        "first_paint": first_paint,
        "view_complete": view_complete,
        "complete": whole,
        "pieces": total,
        "built_at_first_paint": built_at_paint,
        "built_at_end": built,
        "pieces_appearing_in_view_after_first_paint": len(appeared),
        "scroll_range_changes": len(maxima) - 1,
        "scroll_range_first_last": [maxima[0], maxima[-1]],
        "longest_stall_after_first_paint": max(gaps, default=0.0),
    }


class _PaintWatcher:
    """Waits until the window has painted once after a change (``reset``)."""

    def __init__(self, window: Any, event_type: Any, qobject: Any) -> None:
        self._window = window
        self._painted = False
        paint = event_type.Type.Paint
        watcher = self

        class _Filter(qobject):  # type: ignore[misc, valid-type]
            def eventFilter(self, watched: Any, event: Any) -> bool:
                if (
                    event.type() == paint
                    and hasattr(watched, "window")
                    and watched.window() is window
                ):
                    watcher._painted = True
                return False

        self._filter = _Filter()

    def reset(self) -> None:
        self._painted = False

    def wait(self, application: Any, timeout: float = 600.0) -> None:
        application.installEventFilter(self._filter)
        try:
            deadline = time.perf_counter() + timeout
            while not self._painted and time.perf_counter() < deadline:
                application.processEvents()
            # The rest of the frame: every widget the same backing-store sync paints.
            application.processEvents()
        finally:
            application.removeEventFilter(self._filter)


class _BuilderTimer:
    """Wraps each page builder with a timer (nested builders count in both)."""

    def __init__(self) -> None:
        self.phase = "construction"
        self.by_phase: dict[str, dict[str, float]] = {}

    def install(self) -> None:
        import importlib

        for label, module_name, target in PAGE_BUILDERS:
            module = importlib.import_module(module_name)
            if "." not in target:
                owner: Any = getattr(module, target, None)
                if owner is None:
                    continue
                if isinstance(owner, type):
                    original = owner.__init__
                    owner.__init__ = self._wrapped(label, original)
                else:
                    setattr(module, target, self._wrapped(label, owner))
                continue
            class_name, method = target.split(".", 1)
            owner = getattr(module, class_name, None)
            if owner is None:
                continue
            for name in (method, *_ALIASES.get(target, ())):
                original = owner.__dict__.get(name)
                if callable(original):
                    setattr(owner, name, self._wrapped(label, original))
                    break

    def _wrapped(self, label: str, original: Callable[..., Any]) -> Callable[..., Any]:
        timer = self

        def timed(*args: Any, **kwargs: Any) -> Any:
            with timer._timing(label):
                return original(*args, **kwargs)

        timed.__wrapped__ = original  # type: ignore[attr-defined]
        timed.__name__ = getattr(original, "__name__", label)
        return timed

    @contextmanager
    def _timing(self, label: str) -> Iterator[None]:
        mark = time.perf_counter()
        totals = self.by_phase.setdefault(self.phase, {})
        try:
            yield
        finally:
            totals[label] = totals.get(label, 0.0) + time.perf_counter() - mark


def _print_report(runs: dict[str, list[dict[str, Any]]]) -> None:
    def spread(values: list[float]) -> str:
        if len(values) == 1:
            return f"{values[0]:7.2f} s"
        middle = statistics.median(values)
        return f"{min(values):7.2f} s (slowest {max(values):.2f}, median {middle:.2f})"

    for name, results in runs.items():
        print(f"== {name} ({len(results)} run{'s' if len(results) != 1 else ''})")
        rows: list[tuple[str, list[float]]] = [
            ("process start -> interpreter", [r["process_start_to_interpreter"] for r in results]),
        ]
        for phase in results[0]["phases"]:
            rows.append((phase.replace("_", " "), [r["phases"].get(phase, 0.0) for r in results]))
        rows.append(
            ("process start -> first paint", [r["process_start_to_first_paint"] for r in results])
        )
        for label, values in rows:
            print(f"  {label:<34} {spread(values)}")
        print("  page builders while the window is built:")
        labels = [label for label, _module, _target in PAGE_BUILDERS]
        for label in labels:
            values = [r["builders"].get(label, 0.0) for r in results]
            print(f"    {label:<32} {spread(values)}")
        if results[0]["first_opens"]:
            print("  first open after the first paint:")
            for page in results[0]["first_opens"]:
                values = [r["first_opens"][page] for r in results]
                built = results[0]["builders_on_open"].get(page, {})
                detail = ", ".join(f"{label} {seconds:.2f} s" for label, seconds in built.items())
                print(
                    f"    {page:<32} {spread(values)}" + (f"  (built: {detail})" if detail else "")
                )
        if results[0].get("help_build"):
            print(f"  Help's full guide opened on {results[0]['help_build']['section']}:")
            for key in (
                "call",
                "first_paint",
                "view_complete",
                "complete",
                "longest_stall_after_first_paint",
            ):
                values = [r["help_build"][key] for r in results]
                shown = (
                    spread([float(v) for v in values])
                    if all(v is not None for v in values)
                    else ", ".join("never" if v is None else f"{v:.2f} s" for v in values)
                )
                print(f"    {key.replace('_', ' '):<32} {shown}")
            for key in (
                "pieces",
                "built_at_first_paint",
                "built_at_end",
                "pieces_appearing_in_view_after_first_paint",
                "scroll_range_changes",
                "scroll_range_first_last",
            ):
                values = [r["help_build"][key] for r in results]
                print(f"    {key.replace('_', ' '):<32} {values}")


if __name__ == "__main__":
    raise SystemExit(main())
