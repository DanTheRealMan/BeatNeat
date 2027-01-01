"""The desktop's first moments: the start-up window before the program loads (0.8.64).

The start-up window appeared only when the start was mostly done: ``ui/app.py`` imports the
main window and about 900 modules, 7 to 15 seconds, and the checklist was shown after them. Now
``beatneat/__main__.py`` calls :func:`begin_desktop_start` first. It needs only PySide6, the
start-up screen and the theme tokens (a test keeps it that way): it creates the
``QApplication``, reads the ``startup_screen`` setting, the theme and the Text size from the copy
beside the database (``startup-screen.json``: the database is not opened, nor SQLite loaded,
before the restore and the compaction), and shows the window at once ("always") or half a
second after the launch ("slow", the default and the choice without that copy; "never" shows
nothing). The start reconciles the copy with the saved settings once the database is open
(``ui/app._prepare_desktop``). Then :meth:`EarlyStart.load_program` loads
the program in groups on the GUI thread; an import hook lets the window paint and answer
between two modules (each takes milliseconds; at most about 0.4 s), and Cancel stops the start
there. ``ui/app.launch_app`` then takes the window over (:func:`take_early_start`).
"""

from __future__ import annotations

import importlib
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import cast

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from beatneat import APP_NAME, __version__
from beatneat.application.interpreter_lock import answer_while_working
from beatneat.application.startup_progress import (
    StartupEvent,
    StartupStep,
    observe_startup,
    startup_step,
)
from beatneat.application.startup_timings import StartupTimings, load_screen_hint
from beatneat.platform_paths import (
    platform_cache_dir,
    platform_data_dir,
    platform_database_path,
)
from beatneat.process_role import in_multiprocessing_child
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.startup_screen import StartupPresenter, StartupView, startup_view_from

_WINDOWS_APP_USER_MODEL_ID = "DanTheRealMan.MP3Cleaner"

# The program, loaded in this order; each group is one count on the start-up window.
PROGRAM_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("the command line", ("beatneat.cli",)),
    (
        "settings and the database",
        (
            "beatneat.config",
            "beatneat.db.engine",
            "beatneat.db.settings_repository",
            "beatneat.db.writer_lease",
        ),
    ),
    (
        "the recovery of interrupted work",
        (
            "beatneat.application.transaction_recovery",
            "beatneat.application.artwork_recovery",
            "beatneat.application.artwork_projection",
            "beatneat.application.file_recovery",
            "beatneat.application.file_projection",
            "beatneat.application.bulk_file_recovery",
            "beatneat.application.lossless_conversion",
        ),
    ),
    ("the window and its pages", ("beatneat.ui.main_window",)),
    ("the start-up", ("beatneat.ui.app",)),
    ("the automation service", ("beatneat.automation.service",)),
)
# The window paints and answers at most this often while the program loads (seconds).
_PUMP_INTERVAL = 0.016


def configure_windows_app_identity(
    *,
    platform: str = sys.platform,
    setter: Callable[[str], int] | None = None,
) -> None:
    """Give the Windows shell a stable identity for the branded taskbar icon."""

    if platform != "win32":
        return
    if setter is None:
        import ctypes

        win_dll = vars(ctypes)["WinDLL"]
        shell32 = win_dll("shell32", use_last_error=True)
        native_setter = shell32.SetCurrentProcessExplicitAppUserModelID
        native_setter.argtypes = [ctypes.c_wchar_p]
        native_setter.restype = ctypes.c_long
        setter = cast(Callable[[str], int], native_setter)
    result = setter(_WINDOWS_APP_USER_MODEL_ID)
    if result != 0:
        raise OSError(f"Windows rejected the BeatNeat application identity ({result}).")


def load_application_icon() -> QIcon:
    """Load the packaged brand icon or fail before showing an unbranded shell.

    Windows and Linux taskbars get the drawing made for their size. A Mac's Dock asks for
    larger pictures than the icon file holds, so it gets the scalable drawing.
    """
    name = "beatneat-icon.svg" if sys.platform == "darwin" else "beatneat.ico"
    icon_path = Path(__file__).resolve().parents[1] / "assets" / name
    icon = QIcon(str(icon_path))
    if icon.isNull():
        raise RuntimeError("The packaged BeatNeat application icon could not be loaded.")
    return icon


def launch_moment(*, platform: str = sys.platform) -> float:
    """``time.monotonic()`` at this process's creation (the launch), or now when unknown.

    "Only when startup is slow" counts its half second from here, so the interpreter's own start
    and the first imports count too.
    """

    now_monotonic = time.monotonic()
    created = _process_created(platform)
    if created is None:
        return now_monotonic
    age = time.time() - created
    if not 0 <= age < 3600:
        return now_monotonic
    return now_monotonic - age


def _process_created(platform: str) -> float | None:
    """This process's creation time (seconds since the epoch), or None."""

    try:
        if platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
            current = kernel32.GetCurrentProcess
            current.argtypes = []
            current.restype = wintypes.HANDLE
            times = kernel32.GetProcessTimes
            times.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
            times.restype = wintypes.BOOL
            stamps = [wintypes.FILETIME() for _ in range(4)]
            if not times(current(), *(ctypes.byref(stamp) for stamp in stamps)):
                return None
            ticks = (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
            return ticks / 10_000_000 - 11_644_473_600  # 100 ns since 1601 -> Unix seconds
        if platform.startswith("linux"):
            import os

            fields = Path("/proc/self/stat").read_text(encoding="ascii").rsplit(")", 1)[1].split()
            ticks_since_boot = int(fields[19])
            uptime = float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
            clock_ticks = float(vars(os)["sysconf"]("SC_CLK_TCK"))  # Unix only
            return time.time() - uptime + ticks_since_boot / clock_ticks
    except (OSError, ValueError, IndexError, AttributeError, KeyError):
        return None
    return None


def starts_the_desktop(arguments: Sequence[str]) -> bool:
    """These command-line arguments open the desktop window (none, or only ``--safe-mode``)."""

    return all(argument == "--safe-mode" for argument in arguments)


def read_startup_view(data_dir: Path, database_path: Path, cache_dir: Path) -> StartupView:
    """The start-up window's choices (from the copy beside the database: without it, the
    defaults), the last start's timings and the steps this start will skip.

    0.8.64 (T1015c): only small files are read, and the database's size; the database is not
    opened, nor SQLite loaded, before the restore and the compaction (a test keeps it that way).
    The choices are not the saved settings themselves (``confirmed`` False): the start reconciles
    them once the database is open.
    """

    from beatneat.application.startup_forecast import steps_not_needed
    from beatneat.application.upgrade_reservation import UpgradeReservationStore

    try:
        reserved = UpgradeReservationStore(data_dir).pending()
    except OSError:
        reserved = True
    hint = load_screen_hint(data_dir)
    return startup_view_from(
        hint,
        StartupTimings.load(database_path, cache_dir),
        # The steps this start will skip show "Not needed" at once (application/startup_forecast).
        not_needed=steps_not_needed(data_dir, update_reserved=reserved),
        confirmed=False,
        # T1015d: without a copy (gone, or not readable now) the defaults keep what an earlier
        # read found.
        choices_known=hint is not None,
    )


class _ImportPump(MetaPathFinder):
    """Lets the start-up window paint and answer between two modules an import loads.

    It finds nothing: each module's import asks it first (it is first on ``sys.meta_path``), it
    runs ``pump`` at most every ``interval`` seconds on the thread that created it, and the
    import goes on with the next finder. ``pump`` raises ``StartupCancelled`` once Cancel was
    chosen, which stops the import (Python takes the modules it left part-way back out).
    """

    def __init__(self, pump: Callable[[], None], *, interval: float = _PUMP_INTERVAL) -> None:
        self._pump = pump
        self._interval = interval
        self._thread = threading.get_ident()
        self._last = time.monotonic()
        self._pumping = False
        self.modules = 0

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        if threading.get_ident() != self._thread or self._pumping:
            return None
        self.modules += 1
        now = time.monotonic()
        if now - self._last >= self._interval:
            self._pumping = True
            try:
                self._pump()
            finally:
                self._pumping = False
                self._last = time.monotonic()
        return None


@dataclass(slots=True)
class EarlyStart:
    """The start-up window shown before the program loaded, handed to ``ui/app.launch_app``."""

    application: QApplication
    icon: QIcon
    presenter: StartupPresenter
    safe_mode: bool
    launched_at: float
    installation_seconds: float
    restore_timer: Callable[[], None]
    loaded_modules: int = 0

    def load_program(self) -> None:
        """Load the program in groups on the GUI thread while the window paints and answers.

        Raises ``StartupCancelled`` when Cancel was chosen (nothing was opened or changed yet).
        """

        presenter = self.presenter
        total = len(PROGRAM_GROUPS)
        with (
            observe_startup(presenter.report, cancel=presenter.cancel_event),
            startup_step(StartupStep.PROGRAM) as loading,
        ):
            pump = _ImportPump(presenter.pump) if presenter.answering else None
            if pump is not None:
                sys.meta_path.insert(0, pump)
            try:
                for index, (label, modules) in enumerate(PROGRAM_GROUPS):
                    loading.progress(index, total, f"Loading {label}.")
                    for name in modules:
                        importlib.import_module(name)
                    if pump is not None:
                        presenter.pump()
                loading.progress(total, total, "")
            finally:
                if pump is not None:
                    sys.meta_path.remove(pump)
                    self.loaded_modules = pump.modules

    def close(self) -> None:
        """Take the window down when the start ended before the desktop took it over."""

        global _EARLY
        if _EARLY is self:
            _EARLY = None
        self.presenter.handoff()
        restore, self.restore_timer = self.restore_timer, _nothing
        restore()


def _nothing() -> None:
    return None


_EARLY: EarlyStart | None = None


def begin_desktop_start(
    arguments: Sequence[str],
    *,
    installation_seconds: float = 0.0,
    update_wait_seconds: float | None = None,
) -> EarlyStart | None:
    """Show the start-up window for a desktop launch before the program loads.

    None for any other command, in a multiprocessing worker (which never opens a window) and
    when Qt cannot start (the program then starts as before and says why).
    ``update_wait_seconds``: how long the launch waited for an update before this (its row shows
    "Done" with that time).
    """

    global _EARLY
    if not starts_the_desktop(arguments) or in_multiprocessing_child():
        return None
    launched_at = launch_moment()
    configure_windows_app_identity()
    # The 1 ms interpreter-lock hand-over and timer resolution the desktop runs with (0.8.33), from
    # the first moment: the start-up window's own threads hand over within a millisecond.
    restore_timer = answer_while_working()
    application = cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(__version__)
    icon = load_application_icon()
    application.setWindowIcon(icon)
    register_bundled_fonts()
    data_dir = platform_data_dir()
    presenter = StartupPresenter(icon, launched_at=launched_at)
    presenter.report(StartupEvent(StartupStep.INSTALLATION, "done", installation_seconds))
    if update_wait_seconds is not None:
        presenter.carry_update_wait(update_wait_seconds)
    # 0.8.64 (T1015c): the copy of the choices beside the database decides now (one small local
    # file; without it, the defaults): "always" shows at once, "never" stays hidden. The program
    # loads meanwhile. The timings and the steps this start will skip follow from a thread (the
    # database's size is not looked at on this thread); nothing opens the database before the
    # restore and the compaction, and the start reconciles these choices once it is open.
    hint = load_screen_hint(data_dir)
    presenter.preferences_ready(
        startup_view_from(hint, None, confirmed=False, choices_known=hint is not None)
    )
    presenter.read_view_in_background(
        partial(read_startup_view, data_dir, platform_database_path(), platform_cache_dir())
    )
    early = EarlyStart(
        application,
        icon,
        presenter,
        safe_mode="--safe-mode" in arguments,
        launched_at=launched_at,
        installation_seconds=installation_seconds,
        restore_timer=restore_timer,
    )
    _EARLY = early
    return early


def take_early_start() -> EarlyStart | None:
    """The start-up window :func:`begin_desktop_start` showed, once (``ui/app.launch_app``)."""

    global _EARLY
    early, _EARLY = _EARLY, None
    return early


__all__ = [
    "PROGRAM_GROUPS",
    "EarlyStart",
    "begin_desktop_start",
    "configure_windows_app_identity",
    "launch_moment",
    "load_application_icon",
    "read_startup_view",
    "starts_the_desktop",
    "take_early_start",
]
