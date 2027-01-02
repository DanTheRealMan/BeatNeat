"""Qt application bootstrap.

0.7.80: the desktop takes the database writer lease (``ui/desktop_writer.py``) before its startup
recovery and runs that recovery only while it holds the lease; when another live process (an
automation API or MCP server, another desktop) holds it, the window starts read-only and says so.

0.8.64: the start-up window is shown before this module loads (``ui/startup_launch.py``) and
``launch_app`` takes it over. The window is built in parts with the start-up window painting and
answering between them (``ui/window_build.py``), and it is shown once its first reads have
arrived. Cancel stops the start at its next safe point; :func:`_start_desktop` then releases the
writer lease, the database and the window's threads.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any, cast

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from beatneat import APP_NAME, __version__
from beatneat.application import interpreter_lock as shared_fine_timer
from beatneat.application import transaction_recovery
from beatneat.application.crash_reporting import CrashReportStore, SessionRecoveryNotice
from beatneat.application.gui_yield import desktop_quiet_for
from beatneat.application.library_statistics import (
    LibraryStatisticsMonitor,
    LibraryStatisticsService,
)
from beatneat.application.library_version import NewerLibraryError
from beatneat.application.parallel_work import in_multiprocessing_child
from beatneat.application.recovery_capacity import walk_recovery_folders_in_child_process
from beatneat.application.recovery_ledger import (
    CLOSE_WAIT_SECONDS as RECOVERY_FIGURES_CLOSE_SECONDS,
)
from beatneat.application.recovery_ledger import (
    stop_using_recovery_ledger,
    use_recovery_ledger,
)
from beatneat.application.recovery_memo import RECOVERY_MEMO_FILE_NAME
from beatneat.application.review_index_maintenance import ReviewIndexMaintenance
from beatneat.application.startup_admission import (
    StartupAdmission,
    StartupCancelled,
    StartupRestartRequired,
)
from beatneat.application.startup_progress import (
    StartupEvent,
    StartupSpan,
    StartupStep,
    observe_startup,
    startup_checkpoint,
    startup_step,
)
from beatneat.application.startup_restore import (
    StartupRestoreOutcome,
    apply_pending_restore_at_startup,
)
from beatneat.application.startup_timings import save_screen_hint
from beatneat.application.transaction_recovery import (
    recover_interrupted_jobs,
)
from beatneat.application.update_schedule import STATE_FILE_NAME as UPDATE_STATE_FILE_NAME
from beatneat.application.upgrade_reservation import desktop_update_pending
from beatneat.automation.server_restart import EARLY_EXIT_SECONDS
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.interrupted_upgrade import InterruptedUpgradeError
from beatneat.db.settings_repository import (
    CommittedScreenChoices,
    UserSettingsRepository,
    committed_screen_choices,
)
from beatneat.db.ui_state_repository import FirstStartRepository
from beatneat.db.unread_settings import UnreadSettings
from beatneat.db.writer_lease import (
    MigrationRefusedError,
    WriterLease,
    WriterLeaseUnavailableError,
)
from beatneat.installation_guard import (
    InstallationChangedError,
    check_current_installation,
    check_published_installation,
)
from beatneat.installer.native_backup import launch_backup
from beatneat.logging import configure_logging, diagnostic_event, diagnostic_log_files
from beatneat.process_alive import end_process_now
from beatneat.providers.credential_entries import copy_earlier_entries
from beatneat.ui import messages_pages as notices
from beatneat.ui import thread_lifetime
from beatneat.ui.action_icons import deferred_tints, tint_deferred
from beatneat.ui.appearance import install_window_appearance, keyed_window_stylesheet
from beatneat.ui.desktop_end import end_window_writing, role_kept
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter, read_only_notice
from beatneat.ui.desktop_writer import unclosed_changes_message as unclosed_changes_message
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.gui_thread_priority import (
    collections_in_the_event_loop,
    freeze_start_up_objects,
    track_gui_activity,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.notices import show_notice
from beatneat.ui.startup_launch import (
    configure_windows_app_identity as configure_windows_app_identity,
)
from beatneat.ui.startup_launch import load_application_icon as load_application_icon
from beatneat.ui.startup_launch import read_startup_view, take_early_start
from beatneat.ui.startup_screen import StartupPresenter, StartupView
from beatneat.ui.unread_settings_notice import new_notice
from beatneat.ui.window_build import WINDOW_PARTS, observe_window_build, window_part

# 0.8.64: how long (s) a start waits for the window's first reads before it shows the window
# anyway (they go on in the window).
FIRST_READS_LIMIT_SECONDS = 20.0
# 0.9.7: how long (s) the closed desktop waits for the start of the server it drained (its
# start plus the check that it did not exit at once, ``server_restart.EARLY_EXIT_SECONDS``).
SERVER_RESTART_WAIT_SECONDS = EARLY_EXIT_SECONDS + 5.0


def load_user_settings(session_factory: SessionFactory) -> UserSettings:
    """Load validated operational settings before configuring the desktop shell."""
    with session_factory() as session:
        return UserSettingsRepository(session).load()


_RECOVERY_PARTS = transaction_recovery.MEDIA_RECOVERY_PARTS + 2


def run_startup_recovery(
    session_factory: SessionFactory,
    paths: AppPaths,
    progress: StartupSpan | None = None,
    *,
    warn_unclosed: Callable[[tuple[str, ...]], None] | None = None,
    warn_checks: Callable[[tuple[str, ...]], None] | None = None,
    warn_left: Callable[[tuple[str, ...]], None] | None = None,
    warn_folders: Callable[[tuple[str, ...]], None] | None = None,
    report: Callable[[str], None] | None = None,
) -> int:
    """The desktop's startup recovery, run only while it holds the writer lease (0.7.80).

    Return the count of interrupted scan jobs and research runs released. The same media
    sequence runs for every writer, including a desktop that takes over after opening.
    Cancel stops it between two parts (StartupCancelled), never inside one.
    """

    completed = 0
    current = ""
    failed_checks: list[str] = []
    first_failure: Exception | None = None

    def part(what: str) -> None:
        nonlocal completed, current
        startup_checkpoint()
        current = what
        if report is not None:
            report(f"Checking {what}.")
        if progress is not None:
            progress.progress(completed, _RECOVERY_PARTS, f"Checking {what}.")
        completed += 1

    def frame_trim_error(error: Exception) -> None:
        failed_checks.append("interrupted frame repairs")
        diagnostic_event("frame_trim_recovery_failed", error=type(error).__name__)

    # A failed family must not strand unrelated work. Closing, cancellation and loss
    # of write access still stop the worker at the boundary before its next check.
    recovered_jobs = 0
    part("interrupted scans and research")
    try:
        recovered_jobs = recover_interrupted_jobs(session_factory)
    except (StartupCancelled, WriterLeaseUnavailableError, InstallationChangedError):
        raise
    except Exception as error:
        first_failure = error
        failed_checks.extend(getattr(error, "recovery_steps", ()) or (current,))
    current = "interrupted changes"
    try:
        summary = transaction_recovery.recover_media_transactions(
            session_factory,
            memo_path=paths.cache_dir / RECOVERY_MEMO_FILE_NAME,
            before_part=part,
            on_frame_trim_error=frame_trim_error,
        )
    except (StartupCancelled, WriterLeaseUnavailableError, InstallationChangedError):
        raise
    except Exception as error:
        first_failure = first_failure or error
        failed_checks.extend(getattr(error, "recovery_steps", ()) or (current,))
    else:
        if summary.file_failures and warn_unclosed is not None:
            warn_unclosed(tuple(dict.fromkeys(failure.name for failure in summary.file_failures)))
        if summary.album_files_left and warn_left is not None:
            warn_left(summary.album_files_left)
        if summary.hidden_folders_left and warn_folders is not None:
            warn_folders(summary.hidden_folders_left)
    # 0.8.59: a saved choice a release retired is saved as its replacement once, with an
    # Activity row; every reader already sees the replacement, so a refusal changes nothing.
    part("settings from older versions")
    try:
        from beatneat.application.settings_conversions import convert_retired_settings

        convert_retired_settings(session_factory)
    except Exception as error:  # recovery must never keep the desktop from opening
        failed_checks.append(current)
        diagnostic_event("settings_conversion_failed", error=type(error).__name__)
    current = "interrupted playlist file changes"
    try:
        from beatneat.db.playlist_additions import Additions

        if Additions(session_factory).pending():
            from beatneat.automation.playlist_add_operations import recover_additions
            from beatneat.automation.service import AutomationService

            service = AutomationService(
                paths=paths, engine=session_factory.kw["bind"], session_factory=session_factory
            )
            recover_additions(service)
    except Exception as error:
        failed_checks.append(current)
        diagnostic_event("playlist_additions_recovery_failed", error=type(error).__name__)
    if progress is not None:
        progress.progress(_RECOVERY_PARTS, _RECOVERY_PARTS, "")
    if failed_checks and warn_checks is not None:
        warn_checks(tuple(dict.fromkeys(failed_checks)))
    if first_failure is not None:
        raise first_failure
    return int(recovered_jobs or 0)


def start_library_statistics(
    session_factory: SessionFactory, writer: Any, *, safe_mode: bool
) -> LibraryStatisticsMonitor | None:
    """The desktop's library statistics snapshots (0.8.4 part C, application/library_statistics).

    The first look of each day, after a completed scan and after a burst of applied changes, on
    a daemon thread; a snapshot is taken only while this desktop holds the writer lease and
    accepts writes (never by a read-only window), and none in Safe Mode.
    """

    if safe_mode:
        return None
    service = LibraryStatisticsService(
        session_factory,
        retention=lambda: load_user_settings(session_factory).library_statistics_retention,
    )
    monitor = LibraryStatisticsMonitor(
        service,
        can_write=lambda: getattr(writer, "state", None) == "ready",
        report=lambda message: diagnostic_event("library_statistics_not_taken", reason=message),
        label="library statistics",
    )
    monitor.start()
    return monitor


def start_overnight_measure(window: Any, writer: Any, *, safe_mode: bool) -> Any | None:
    """0.8.64: the overnight measurement of mood, tempo and key while this desktop holds the
    writer (``automation/overnight_measure_operations``): once a minute, on a daemon thread, it
    Continues or starts the runs at the window's start and pauses them at its end. Not in Safe
    Mode; never while the window is read-only or closing (closing stops it first, so a run the
    closing window pauses is continued by the server that takes the writer back)."""

    if safe_mode:
        return None
    factory = getattr(window, "_create_ui_automation_service", None)
    if not callable(factory):
        return None
    from beatneat.automation.overnight_measure_operations import (
        OvernightMeasureMonitor,
        tick,
    )

    held: dict[str, Any] = {}

    def service() -> Any:
        # One service for the window's life: its runs' owner is this writer's identity.
        if "service" not in held:
            created = factory()
            created.operation_runs.background = True
            held["service"] = created
        return held["service"]

    def paused() -> bool:
        state = window.__dict__ if hasattr(window, "__dict__") else {}
        return (
            getattr(writer, "state", None) != "ready"
            or bool(state.get("_components_shut_down", False))
            or bool(state.get("_overnight_measure_stopped", False))
        )

    monitor = OvernightMeasureMonitor(
        tick=lambda: tick(service(), transport="desktop"),
        paused=paused,
        first_delay_seconds=60.0,
        report=lambda message: diagnostic_event("overnight_measure", message=message),
    )
    monitor.start()
    with suppress(AttributeError, TypeError):
        window.__dict__["_overnight_measure_monitor"] = monitor
    return monitor


def start_playlist_tag_catch_up(window: Any, writer: Any, *, safe_mode: bool) -> Any | None:
    """0.9.7: the background read of the BPM, key and mood tags no scan has read yet, while
    this desktop holds the writer (``automation/playlist_tag_catch_up``): every few minutes, on
    a daemon thread, it starts or continues the read when songs wait for it. Not in Safe Mode;
    never while the window is read-only or closing (closing stops it first, so a read the
    closing window pauses is continued by the program that writes next)."""

    if safe_mode:
        return None
    factory = getattr(window, "_create_ui_automation_service", None)
    if not callable(factory):
        return None
    from beatneat.automation.playlist_tag_catch_up import start_monitor

    held: dict[str, Any] = {}
    # Set on the GUI thread while the window writes media or scans: the background read waits
    # between its chunks (``automation/plex_playlist_tag_reads``).
    window_busy = threading.Event()

    def poll_busy() -> None:
        # Only while the read runs here: otherwise there is nothing to tell it.
        created = held.get("service")
        writing = getattr(window, "_cover_facts_writes_running", None)
        job_thread = getattr(window, "job_thread", None)
        try:
            busy = (
                created is not None
                and created.operation_runs.live_run_count() > 0
                and (
                    bool(callable(writing) and writing())
                    or bool(
                        callable(job_thread)
                        and any(job_thread(key) is not None for key in ("scan", "fingerprint"))
                    )
                )
            )
        except Exception:  # a window shutting down: nothing to wait for
            busy = False
        if busy:
            window_busy.set()
        else:
            window_busy.clear()

    if isinstance(window, QObject):
        timer = QTimer(window)
        timer.setInterval(1000)
        timer.timeout.connect(poll_busy)
        timer.start()
        held["timer"] = timer

    def service() -> Any:
        # One service for the window's life: its runs' owner is this writer's identity.
        if "service" not in held:
            created = factory()
            created.operation_runs.background = True
            created.desktop_writes_running = window_busy.is_set
            held["service"] = created
        return held["service"]

    def paused() -> bool:
        state = window.__dict__ if hasattr(window, "__dict__") else {}
        return (
            getattr(writer, "state", None) != "ready"
            or bool(state.get("_components_shut_down", False))
            or bool(state.get("_playlist_tag_catch_up_stopped", False))
        )

    monitor = start_monitor(
        service,
        transport="desktop",
        paused=paused,
        report=lambda message: diagnostic_event("playlist_tag_catch_up", message=message),
    )
    with suppress(AttributeError, TypeError):
        window.__dict__["_playlist_tag_catch_up_monitor"] = monitor
    return monitor


def start_sound_new_songs(window: Any, writer: Any, *, safe_mode: bool) -> Any | None:
    """0.9.11: the chosen recipe of the Sound workshop on songs that are new in the Library, while
    this desktop holds the writer (``automation/sound_new_songs``). Not in Safe Mode; never while
    the window is read-only or closing (closing stops it first, so a run the closing window
    pauses is continued by the program that writes next)."""

    from beatneat.automation.sound_new_songs import start_monitor

    return _start_look(window, writer, "sound_new_songs", start_monitor, safe_mode=safe_mode)


def start_playlist_copies(window: Any, writer: Any, *, safe_mode: bool) -> Any | None:
    """0.9.12: the nightly renewal of playlist copies in other programs, while this desktop holds
    the writer (``automation/playlist_nightly_operations``), under the same rules."""

    from beatneat.automation.playlist_nightly_operations import start_monitor

    return _start_look(window, writer, "playlist_copies", start_monitor, safe_mode=safe_mode)


def _start_look(
    window: Any, writer: Any, name: str, start_monitor: Callable[..., Any], *, safe_mode: bool
) -> Any | None:
    """A look on a thread of its own, kept on the window as ``_{name}_monitor``."""

    factory = getattr(window, "_create_ui_automation_service", None)
    if safe_mode or not callable(factory):
        return None
    held: dict[str, Any] = {}

    def service() -> Any:
        # One service for the window's life: its runs' owner is this writer's identity.
        if "service" not in held:
            held["service"] = factory()
            held["service"].operation_runs.background = True
        return held["service"]

    def paused() -> bool:
        state = getattr(window, "__dict__", {})
        return getattr(writer, "state", None) != "ready" or any(
            state.get(flag) for flag in ("_components_shut_down", f"_{name}_stopped")
        )

    monitor = start_monitor(
        service,
        transport="desktop",
        paused=paused,
        report=lambda message: diagnostic_event(name, message=message),
    )
    with suppress(AttributeError, TypeError):
        window.__dict__[f"_{name}_monitor"] = monitor
    return monitor


def start_navidrome_scans(session_factory: Any, *, safe_mode: bool) -> Any | None:
    """0.8.67: Navidrome's scans after writes, while this desktop writes. Nothing runs while
    Navidrome is off; a window that only reads leaves the scans to the program that writes."""

    if safe_mode:
        return None
    from beatneat.automation.media_server_operations import MediaServerOperations

    navidrome = MediaServerOperations.for_session(session_factory).navidrome
    if navidrome is not None:
        navidrome.start()
    return navidrome


def follow_restored_songs(window: Any, *, safe_mode: bool) -> Any | None:
    """0.9.10: restored songs that still wait for their stars and plays in Plex
    (``automation/restored_songs_plex``), while this desktop writes."""

    factory = getattr(window, "_create_ui_automation_service", None)
    if safe_mode or not callable(factory):
        return None
    return factory()._restored_songs().start()


def create_desktop_writer(engine: Any, *, recover: Callable[[], int]) -> DesktopWriter:
    """The desktop's writer lease (0.7.80); its heartbeat never takes the lease, only renews it."""

    lease = WriterLease(engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
    return DesktopWriter(lease, recover=recover, defer_start=True)


@contextmanager
def refused_writes_reported(report: Callable[[str], None]) -> Iterator[None]:
    """Show a refused write that reaches an exception hook instead of a crash report (0.7.80).

    A read-only desktop's change is refused by the writer lease's guard. Where the code path has
    no handler of its own (a slot on the GUI thread, a plain thread) the refusal reaches
    ``sys.excepthook`` / ``threading.excepthook``, which recorded it as a crash. Every other
    exception still reaches the hooks installed before (the crash report store's).
    """

    previous_hook = sys.excepthook
    previous_thread_hook = threading.excepthook

    def system_hook(
        exception_type: type[BaseException],
        exception: BaseException,
        trace: TracebackType | None,
    ) -> None:
        if isinstance(exception, WriterLeaseUnavailableError):
            report(str(exception))
            return
        previous_hook(exception_type, exception, trace)

    def thread_hook(arguments: threading.ExceptHookArgs) -> None:
        if isinstance(arguments.exc_value, WriterLeaseUnavailableError):
            report(str(arguments.exc_value))
            return
        previous_thread_hook(arguments)

    sys.excepthook = system_hook
    threading.excepthook = thread_hook
    try:
        yield
    finally:
        sys.excepthook = previous_hook
        threading.excepthook = previous_thread_hook


def _print_refusal(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _sentence(text: str) -> str:
    """A startup log line as a notice's sentence: capitalized, ending with a period."""

    text = text.strip()
    if not text:
        return text
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _nothing() -> None:
    return None


MIGRATION_REFUSED_TITLE = "BeatNeat can't open the database yet"


def show_migration_refused(refused: MigrationRefusedError) -> int:
    """Say why the desktop did not start: an older process still writes the database (0.8.37).

    The schema upgrade this version needs was refused (``db/engine``) while that process holds
    the writer lease; the dialog names it and what to do. Exit code 1; nothing was changed.
    """

    diagnostic_event(
        "desktop_migration_refused",
        holder_kind=refused.holder.kind,
        holder_process=refused.holder.process_id,
        stored=refused.stored,
        head=refused.head,
    )
    _print_refusal(str(refused))

    application = QApplication.instance() or QApplication(sys.argv)
    show_notice("critical", None, MIGRATION_REFUSED_TITLE, str(refused))
    del application
    return 1


def is_first_install(paths: AppPaths) -> bool:
    """True before the application database exists: nothing was set up on this profile."""

    return not paths.database_path.exists()


def guide_waits(session_factory: SessionFactory) -> bool:
    """Whether the first start's guide opens now (0.8.67).

    It waits in a new library until it was finished or closed once: also after a crash, and after
    the installer made the database (the window alone couldn't tell that it was new)."""

    try:
        with session_factory() as session:
            return FirstStartRepository(session).waiting()
    except (WriterLeaseUnavailableError, SQLAlchemyError):
        return False


def build_main_window(
    application: QApplication,
    user_settings: UserSettings,
    make_window: Callable[[], MainWindow],
) -> MainWindow:
    """Build the main window, then apply the application style sheet once.

    0.8.x (faster start-up): with the style sheet applied first, Qt polished the widgets under
    it again each time a part already built was placed into its parent (a scroll area's
    content, a splitter, the workspace stack, the window): about 25 of the 30 seconds the
    window took to build on a busy machine. Applied once the window is built, and before it is
    shown, each widget is polished once. The window looks the same (screenshots taken before
    and after the change match pixel for pixel). A page built later, when it is first opened,
    is built under the style sheet in use then, so it has the current theme and text size.
    """

    # 0.8.35 (part QA): the style that keys each widget for the theme and Text size in use comes
    # first, and the window keeps one keyed sheet for its whole life (ui/theme_restyle.py): a
    # switch then restyles it a turn at a time instead of holding it for seconds.
    install_window_appearance(application, user_settings.theme, user_settings.font_size)
    # 0.8.37 (part UX): the icons are tinted once, under the style sheet (action_icons).
    with deferred_tints() as icons:
        window = make_window()
    # 0.8.64: one part of the build the start-up window shows (the sheet is applied in one go:
    # applied before the build instead, it doubled the build and left as long a pause in one of
    # its parts). The sheet's text is made first, so the start-up window paints after it.
    sheet = keyed_window_stylesheet(user_settings.theme, user_settings.font_size)
    window_part(window, "the theme")
    application.setStyleSheet(sheet)
    tint_deferred(icons)
    return window


# 0.8.33: how long (s) a thread waits for the interpreter lock before it asks the thread running
# Python to hand it over, and the timer resolution that wait gets. The GUI thread takes the lock
# again after each call into Qt. On Windows the wait is a condition-variable wait rounded to the
# system timer tick (about 15.6 ms), so with Python's 5 ms default the GUI thread waited a tick
# after each call into Qt while a background thread ran Python: 150 rows built beside two busy
# threads took 72 s instead of 27 ms. A 1 ms interval with a 1 ms timer resolution for this process
# (``request_fine_timer``) took 7 s, and a long Python loop on the GUI thread kept its speed (an
# interval under 1 ms made the hand-over immediate: 0.6 s for the rows, but a long loop on the GUI
# thread then took 39 s instead of 0.5 s, the threads handing the lock back and forth).
GUI_SWITCH_INTERVAL_SECONDS = 0.001
FINE_TIMER_MS = shared_fine_timer.FINE_TIMER_MS


def request_fine_timer(
    *,
    platform: str = sys.platform,
    winmm: Any | None = None,
    keep_when_hidden: Callable[[], bool] | None = None,
) -> Callable[[], None]:
    """Ask Windows for a ``FINE_TIMER_MS`` timer resolution for this process (0.8.33).

    Windows 10 2004 and later keep the resolution per process; the returned callable gives it back
    (``timeEndPeriod``). Elsewhere, or when the request fails, nothing is asked and the callable
    does nothing.

    0.8.36 (part RC): the application's one request (``application/interpreter_lock``), which
    also asks Windows 11 to keep the resolution while the window is hidden (minimized or covered
    by another window): without that, a hidden desktop lost its 1 ms timer and its background
    work handed the interpreter lock over once a 15.6 ms tick again.
    """

    return shared_fine_timer.request_fine_timer(
        platform=platform, winmm=winmm, keep_when_hidden=keep_when_hidden
    )


def finish_background_threads(window: object) -> int:
    """After the event loop: every background thread of ``window`` ends or is set aside before
    the window goes; returns how many still run (0.8.37, part UX).

    A closed window was deleted when ``launch_app`` let go of it, without the deferred delete
    that runs ``MainWindow._release_background_threads`` (``thread_lifetime.DestructionGuard``):
    a read still running (the Review queue's, minutes on a large library) was a child thread
    of the window, and deleting it aborted the process ("QThread: Destroyed while thread is
    still running", exit code 0xC0000409; Git Bash showed 127). Now the reads are asked to stop
    and waited for a bounded time; one still running is detached from the window.
    """

    release = getattr(window, "_release_background_threads", None)
    if callable(release):
        release()
    return thread_lifetime.running_detached_threads()


def end_desktop_process(exit_code: int) -> int:
    """``exit_code``, or the process ends now with it while a detached read still runs (0.8.37).

    At the interpreter's exit PySide deletes every Qt object Python owns, a running thread's
    too, which aborts the process. The logs are flushed and the process ends without the
    interpreter's teardown, as daemon threads are left behind.

    0.9.11: what still runs here only reads, or it is a change that did not end in time. Then the
    writer's role was kept (``ui/desktop_end``) and must end with the process.
    """

    running = thread_lifetime.running_detached_threads()
    if not running and not role_kept():
        return exit_code
    diagnostic_event("desktop_exit_with_reads_running", threads=running, exit_code=exit_code)
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        with suppress(Exception):
            if stream is not None:
                stream.flush()
    _end_process_now(exit_code)
    return exit_code  # not reached


def _end_process_now(exit_code: int) -> None:
    """End this process at once with ``exit_code``, without any teardown."""

    end_process_now(exit_code)


@dataclass(frozen=True, slots=True)
class _PreparedDesktop:
    engine: Engine
    session_factory: SessionFactory
    settings: UserSettings
    writer: DesktopWriter
    writer_held: bool
    first_install: bool
    restore: StartupRestoreOutcome
    recovery_notice: SessionRecoveryNotice
    # 0.8.65 (ASF3, H1): the files whose interrupted change this start could not close.
    unclosed_changes: tuple[str, ...] = ()
    # 0.9.12: saved settings this version could not read.
    unread_settings: UnreadSettings | None = None


def _startup_view(paths: AppPaths) -> StartupView:
    """The start-up window's choices from the copy beside the database, the last start's
    timings and the steps this start will skip (0.8.64, T1015c: small files only; the database
    is not opened before the restore and the compaction, and its saved settings reconcile the
    choices once it is open: :func:`_reconcile_screen_choices`)."""

    return read_startup_view(paths.data_dir, paths.database_path, paths.cache_dir)


def _reconcile_screen_choices(
    presenter: StartupPresenter, data_dir: Path, session_factory: SessionFactory
) -> UnreadSettings | None:
    """Once the database is open (after the restore and the compaction): the saved settings
    decide the start-up window from now on, and the copy beside the database follows them when
    it differs (0.8.64, T1015c; on the start's worker thread).

    Restoring a database may rewind the sequence. Reconcile only while the active database
    still agrees under the hint lock. Read again so a racing commit also updates this window.
    """

    committed = _committed_screen_choices(session_factory)
    if committed is None:
        return None
    _write_screen_choices(data_dir, committed, force=True)
    again = _committed_screen_choices(session_factory)
    if again is not None and again != committed:
        _write_screen_choices(data_dir, again, force=False)
        committed = again
    presenter.use_saved_choices(committed.startup_screen, committed.theme, committed.font_size)
    return committed.unread


def _committed_screen_choices(session_factory: SessionFactory) -> CommittedScreenChoices | None:
    try:
        with session_factory() as session:
            return committed_screen_choices(session)
    except Exception:  # the window keeps the copy's choices; the start goes on
        return None


def _write_screen_choices(data_dir: Path, choices: CommittedScreenChoices, *, force: bool) -> None:
    with suppress(Exception):  # a copy for the next start: never stops this one
        save_screen_hint(
            data_dir,
            choices.startup_screen,
            choices.theme,
            choices.font_size,
            stamp=choices.stamp,
            sequence=choices.sequence,
            is_current=lambda: choices.is_current(data_dir),
            force=force,
        )


def _prepare_desktop(
    paths: AppPaths,
    crash_store: CrashReportStore,
    check_update: Callable[[], None],
    *,
    safe_mode: bool,
    database_opened: Callable[[SessionFactory], UnreadSettings | None] | None = None,
) -> _PreparedDesktop:
    """Perform pre-window I/O in order, with no Qt widget work.

    0.8.64: Cancel stops it at the next step (``StartupCancelled``); what it opened (the writer
    lease, the database) is released before the exception leaves. ``database_opened`` receives
    the session factory once the settings are loaded (T1015c: the start-up window reconciles).
    """
    with startup_step(StartupStep.FOLDERS):
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        paths.cache_dir.mkdir(parents=True, exist_ok=True)
        paths.log_dir.mkdir(parents=True, exist_ok=True)
        recovery_notice = crash_store.begin_session(safe_mode=safe_mode)
        crash_store.install_exception_hooks(safe_mode=safe_mode)

    # Scheduled replacement must run before this process opens its engine.
    check_update()
    restore = apply_pending_restore_at_startup(paths.database_path, paths.data_dir)
    check_update()
    startup_checkpoint()
    engine = create_database(paths.database_path)
    writer: DesktopWriter | None = None
    unclosed_changes: tuple[str, ...] = ()

    def warn_unclosed(names: tuple[str, ...]) -> None:
        nonlocal unclosed_changes
        unclosed_changes = names

    try:
        with startup_step(StartupStep.SETTINGS):
            session_factory = create_session_factory(engine)
            from beatneat.ui.list_layout_store import configure_layout_store, layout_store

            configure_layout_store(session_factory, paths.data_dir)
            settings = load_user_settings(session_factory)
            unread = None if database_opened is None else database_opened(session_factory)
            if safe_mode:
                settings = settings.model_copy(
                    update={
                        "automatic_fingerprinting": False,
                        "full_auto_processing_enabled": False,
                        "online_lookup_enabled": False,
                        "acoustid_enabled": False,
                        "musicbrainz_enabled": False,
                        "embed_artwork": False,
                    }
                )
            log_path = paths.log_dir / "beatneat.jsonl" if settings.diagnostics_enabled else None
            if settings.diagnostics_file_kib == 1024:
                configure_logging(log_path=log_path)
            else:
                configure_logging(log_path=log_path, max_bytes=settings.diagnostics_file_kib * 1024)
            layout_store(session_factory).load(session_factory)
            diagnostic_event(
                "desktop_started", version=__version__, safe_mode=safe_mode, platform=sys.platform
            )

        # Only the initial writer can report or offer a data move. A later takeover
        # must never arm the next launch on behalf of a read-only start.
        check_move = False
        # DesktopWriter keeps its existing lease, recovery and late-takeover rules.
        with startup_step(StartupStep.LEASE) as access:

            def recover() -> int:
                if isinstance(writer, DesktopWriter):
                    # No reference to the startup presenter from this worker. Its results
                    # belong to the current acquisition, including a later takeover.
                    released = run_startup_recovery(
                        session_factory,
                        paths,
                        warn_unclosed=writer.warn_unclosed,
                        warn_checks=writer.warn_checks,
                        warn_left=writer.warn_left,
                        warn_folders=writer.warn_folders,
                        report=writer.report_recovery,
                    )
                    if check_move and writer.recovery_runs == 1:
                        # Activity needs the recovery worker's write access. Normal
                        # writes remain blocked until this callback returns.
                        from beatneat.application.data_move_start import desktop_ready

                        desktop_ready(
                            paths.data_dir,
                            session_factory,
                            first_install=first_install,
                            restored=restore.status != "none"
                            or (
                                restore.compaction is not None
                                and restore.compaction.status != "none"
                            ),
                        )
                    return released
                # 0.8.64: write access ends when the lease is taken; the recovery is its own step
                # (it ran inside "Check write access" before, which then took its time too).
                access.end("Opening with write access.")
                with startup_step(StartupStep.RECOVERY) as recovering:
                    return run_startup_recovery(
                        session_factory,
                        paths,
                        recovering,
                        warn_unclosed=warn_unclosed,
                    )

            writer = create_desktop_writer(engine, recover=recover)
            writer_held = writer.start()
            access.end("Opening with write access." if writer_held else "Opening read-only.")
            diagnostic_event("desktop_writer_lease", held=writer_held)
        if not writer_held:
            with startup_step(StartupStep.RECOVERY) as recovery:
                recovery.skip("The writer handles interrupted work.")
        elif isinstance(writer, DesktopWriter):
            with startup_step(StartupStep.RECOVERY) as recovery:
                recovery.skip("The window will check interrupted work before accepting changes.")
        # A restore can have replaced the library since startup. Only its own marker counts.
        first_install = writer_held and not safe_mode and guide_waits(session_factory)

        check_move = (
            isinstance(writer, DesktopWriter)
            and writer_held
            and not safe_mode
            and not recovery_notice.recovery_recommended
        )
        return _PreparedDesktop(
            engine,
            session_factory,
            settings,
            writer,
            writer_held,
            first_install,
            restore,
            recovery_notice,
            unclosed_changes,
            unread,
        )
    except BaseException:
        if writer is not None:
            writer.stop()
        dispose = getattr(engine, "dispose", None)
        if callable(dispose):
            dispose()
        raise


class _WindowBuild:
    """The start-up window's view of the main window's build (0.8.64, ``ui/window_build``).

    Each part shows on the start-up window, which then paints and answers once (Cancel stops the
    build there). The window being built is kept so a stopped build can release its threads.
    """

    def __init__(self, presenter: StartupPresenter, span: StartupSpan) -> None:
        self.window: object | None = None
        self._presenter = presenter
        self._span = span

    def __call__(self, window: object, part: str) -> None:
        self.window = window
        if not self._presenter.answering:
            return
        built = WINDOW_PARTS.index(part) if part in WINDOW_PARTS else len(WINDOW_PARTS) - 1
        self._span.progress(built, len(WINDOW_PARTS), f"Building {part}.")
        if part == "the theme":
            # The window is built: its first event-loop turn starts its reads, which must come
            # after the theme as before. Only paint here; Cancel is answered just after.
            self._presenter.repaint()
            startup_checkpoint()
        else:
            self._presenter.pump()


def _release_stopped_window(window: object) -> None:
    """A window whose build stopped part-way (0.8.64): its threads end or are set aside, then it
    is deleted at once with everything it holds. A part built before Cancel may have queued
    work for the window's first turns; deleted, nothing of it runs on a half-built window."""

    release = getattr(window, "release_after_stopped_build", None)
    if callable(release):
        release()
    else:
        finish_background_threads(window)
    if isinstance(window, QObject) and shiboken6.isValid(window):
        shiboken6.delete(window)


def _build_desktop_window(
    app: QApplication,
    application_icon: QIcon,
    paths: AppPaths,
    prepared: _PreparedDesktop,
    *,
    safe_mode: bool,
    build: _WindowBuild | None = None,
) -> MainWindow:
    """Build the main window (not shown yet: 0.8.64 shows it once its first reads arrived)."""
    try:
        with observe_window_build(build):
            window = build_main_window(
                app,
                prepared.settings,
                lambda: MainWindow(
                    prepared.session_factory,
                    user_settings=prepared.settings,
                    # 0.8.64: the settings as read from the database (Safe Mode turns some
                    # off for this session only and saves nothing).
                    settings_base=None if safe_mode else prepared.settings,
                    diagnostics_log_path=paths.log_dir / "beatneat.jsonl",
                    cache_dir=paths.cache_dir,
                    show_disk_alerts=True,
                    update_state_path=paths.data_dir / UPDATE_STATE_FILE_NAME,
                    sqlite_folder=paths.database_path.parent,
                    defer_startup_work=True,
                ),
            )
    except BaseException:
        if build is not None and build.window is not None:
            _release_stopped_window(build.window)
        raise
    try:
        window.setWindowIcon(application_icon)
        if safe_mode:
            set_safe_mode = getattr(window, "set_safe_mode", None)
            if callable(set_safe_mode):
                set_safe_mode(True)
        attach_writer = getattr(window, "attach_database_writer", None)
        if callable(attach_writer):
            attach_writer(prepared.writer)
    except BaseException:
        finish_background_threads(window)
        raise
    return window


def _wait_for_first_reads(
    presenter: StartupPresenter, window: MainWindow, reading: StartupSpan
) -> None:
    """Hold the window back until its first reads have arrived (0.8.64), bounded.

    The reads (``MainWindow.first_data_reads``: the Library's first page, Home's library
    summary) run in the background as before; the start-up window shows them. Without the
    start-up window ("never") the window opens at once and fills in as before.
    """

    reads = getattr(window, "first_data_reads", None)
    if not callable(reads) or not presenter.answering:
        reading.skip("Read after the window opens.")
        return
    arrived = presenter.wait_for_first_reads(
        reads, reading, limit_seconds=FIRST_READS_LIMIT_SECONDS
    )
    if not arrived:
        reading.end("The window opened first; these reads go on in it.")


def _release_stopped_start(window: MainWindow | None, prepared: _PreparedDesktop | None) -> None:
    """After Cancel: the window's threads, then the writer lease, then the database (0.8.64)."""

    if window is not None:
        finish_background_threads(window)
    if prepared is not None:
        prepared.writer.stop()
        dispose = getattr(prepared.engine, "dispose", None)
        if callable(dispose):
            dispose()


def _show_newer_library() -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox

    from beatneat.ui import review_messages as words

    guide = (
        "https://github.com/DanTheRealMan/beatneat/blob/master/docs/beatneat-upgrade.md#going-back"
    )
    dialog = show_notice(
        "box",
        QMessageBox.Icon.Warning,
        APP_NAME,
        words.DIALOG_NEWER_LIBRARY(),
        QMessageBox.StandardButton.Close,
    )
    back = dialog.addButton(words.DIALOG_GOING_BACK(), QMessageBox.ButtonRole.ActionRole)
    dialog.exec()
    if dialog.clickedButton() is back and not QDesktopServices.openUrl(QUrl(guide)):
        show_notice("information", None, words.DIALOG_GOING_BACK(), guide)


def _show_startup_error(step: StartupStep, explanation: str) -> None:

    show_notice("critical", None, APP_NAME, f"Startup stopped.\n{step.value}\n{explanation}")


def _startup_log_path(paths: AppPaths, crash_store: CrashReportStore) -> Path | None:
    for path in (*diagnostic_log_files(paths.log_dir), crash_store.report_path):
        if path.is_file() and not path.is_symlink():
            return path
    return None


def _startup_installation_is_current(check: Callable[[], None]) -> bool:
    try:
        check()
    except InstallationChangedError:
        return False
    return True


def launch_app(*, paths: AppPaths | None = None, safe_mode: bool = False) -> int:
    """Paint the desktop's startup progress while one worker prepares its library.

    0.8.64: a desktop launched as a program already shows its start-up window
    (``ui/startup_launch.begin_desktop_start``): it is taken over here with its application.
    """
    if in_multiprocessing_child():
        return 0
    early = take_early_start() if paths is None else None
    if early is None:
        configure_windows_app_identity()
    sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)
    restore_timer = request_fine_timer()
    walk_recovery_folders_in_child_process(True)
    copy_earlier_entries(not safe_mode)
    try:
        paths = AppPaths.from_platform() if paths is None else paths
        if early is not None:
            app = early.application
            application_icon = early.icon
        else:
            existing_app = QApplication.instance()
            app = (
                QApplication(sys.argv) if existing_app is None else cast(QApplication, existing_app)
            )
            app.setApplicationName(APP_NAME)
            app.setApplicationVersion(__version__)
            application_icon = load_application_icon()
            app.setWindowIcon(application_icon)
            register_bundled_fonts()
        admission = StartupAdmission(
            partial(desktop_update_pending, paths.data_dir),
            partial(_startup_installation_is_current, check_current_installation),
            partial(_startup_installation_is_current, check_published_installation),
        )
        with collections_in_the_event_loop(app):
            if early is None:
                return _start_desktop(
                    app, application_icon, paths, safe_mode=safe_mode, admission=admission
                )
            return _start_desktop(
                app,
                application_icon,
                paths,
                safe_mode=safe_mode,
                admission=admission,
                presenter=early.presenter,
            )
    finally:
        restore_timer()
        walk_recovery_folders_in_child_process(False)


def _start_desktop(
    app: QApplication,
    icon: QIcon,
    paths: AppPaths,
    *,
    safe_mode: bool,
    admission: StartupAdmission | None = None,
    presenter: StartupPresenter | None = None,
) -> int:
    first_presenter = presenter
    while True:
        crash_store = CrashReportStore(paths.log_dir)
        if first_presenter is not None:
            presenter, first_presenter = first_presenter, None
        else:
            presenter = StartupPresenter(icon)
            # The installation was checked and the program loaded when the process started.
            for step in (StartupStep.INSTALLATION, StartupStep.PROGRAM):
                presenter.report(
                    StartupEvent(step, "done", 0.0, detail="Done when BeatNeat started.")
                )
        prepared: _PreparedDesktop | None = None
        window: MainWindow | None = None
        try:
            prepared = presenter.run(
                partial(
                    _prepare_desktop,
                    paths,
                    crash_store,
                    safe_mode=safe_mode,
                    database_opened=partial(_reconcile_screen_choices, presenter, paths.data_dir),
                ),
                lambda: _startup_view(paths),
                admission=admission,
            )
            with observe_startup(presenter.report, cancel=presenter.cancel_event):
                with startup_step(StartupStep.WINDOW) as building:
                    presenter.show_main_window_step()
                    # Load the service here so a Tools worker cannot compile it during a scroll.
                    import beatneat.automation.service  # noqa: F401

                    window = _build_desktop_window(
                        app,
                        icon,
                        paths,
                        prepared,
                        safe_mode=safe_mode,
                        build=_WindowBuild(presenter, building),
                    )
                    building.progress(len(WINDOW_PARTS), len(WINDOW_PARTS), "")
                with startup_step(StartupStep.FIRST_DATA) as reading:
                    _wait_for_first_reads(presenter, window, reading)
            window.show()
        except StartupCancelled:
            # 0.8.64: nothing the start opened stays behind: the window's threads, the writer
            # lease and the database are released (a restore or an upgrade had finished first).
            _release_stopped_start(window, prepared)
            presenter.handoff()
            diagnostic_event("desktop_startup_cancelled")
            crash_store.complete_session()
            crash_store.restore_exception_hooks()
            return 0
        except Exception as error:
            if window is not None:
                finish_background_threads(window)
            if prepared is not None:
                prepared.writer.stop()
                prepared.engine.dispose()
            retry = _handle_startup_failure(
                presenter, crash_store, paths, error, safe_mode=safe_mode
            )
            presenter.handoff()
            if retry:
                continue
            return 1
        else:
            presenter.handoff()
            threading.Thread(
                target=_remember_start,
                args=(presenter.view, presenter.events),
                name="startup-timings",
                daemon=True,
            ).start()
            return _run_desktop(app, window, prepared, crash_store, paths, safe_mode=safe_mode)


def _remember_start(view: StartupView | None, events: tuple[StartupEvent, ...]) -> None:
    """After a successful start: its step times (0.8.64: the start-up window's choices were
    reconciled with the saved settings when the database opened)."""

    if view is not None and view.timings is not None:
        view.timings.save(events)


def _handle_startup_failure(
    presenter: StartupPresenter,
    crash_store: CrashReportStore,
    paths: AppPaths,
    error: Exception,
    *,
    safe_mode: bool,
) -> bool:
    step = presenter.failed_step or StartupStep.FOLDERS
    restart_required = isinstance(error, StartupRestartRequired)
    if restart_required:
        explanation = "BeatNeat was updated. Close this window and start BeatNeat again."
    elif isinstance(error, NewerLibraryError):
        explanation = str(error)
    elif isinstance(error, MigrationRefusedError):
        explanation = (
            "Another BeatNeat process is using an older database. "
            "Close that process and retry. Read-only mode also needs an up-to-date database."
        )
    else:
        explanation = (
            str(error)
            if isinstance(error, InterruptedUpgradeError)
            else "Check the log for details and retry when the problem has been resolved."
        )
        if step == StartupStep.MIGRATIONS and not isinstance(error, InterruptedUpgradeError):
            backup = launch_backup(paths.database_path)
            if backup is not None:
                explanation = notices.UPGRADE_COPY(path=str(backup))
        with suppress(OSError):
            crash_store.record_exception(
                type(error), error.__traceback__, thread_name="desktop startup", safe_mode=safe_mode
            )
    diagnostic_event("desktop_startup_failed", step=step.value, error_type=type(error).__name__)
    crash_store.complete_session()
    crash_store.restore_exception_hooks()
    if isinstance(error, NewerLibraryError):
        _print_refusal(explanation)
        presenter.handoff()
        _show_newer_library()
        return False
    if presenter.view is None or presenter.view.mode == "never":
        if isinstance(error, MigrationRefusedError):
            show_migration_refused(error)
        else:
            _show_startup_error(step, explanation)
        return False
    return presenter.failure(
        explanation,
        can_retry=not restart_required,
        log_path=_startup_log_path(paths, crash_store),
    )


def _start_review_index_check(
    window: MainWindow,
    paths: AppPaths,
    writer: DesktopWriter,
    session_factory: SessionFactory,
    startup_health_notice: Callable[[str, str], None],
    show_startup_notice: Any,
) -> ReviewIndexMaintenance:
    """Start the read after the GUI event loop begins and show its outcome on that thread."""

    class ReviewResult(QObject):
        checked = Signal(object, object)

    review_result = ReviewResult(window)

    review_check = ReviewIndexMaintenance(
        session_factory,
        paths.database_path,
        paths.cache_dir,
        ready=window.review_queue_controller.first_load_settled.is_set,
        may_write=lambda: writer.state == "ready",
        report=review_result.checked.emit,
        foreground_quiet=desktop_quiet_for,
    )

    def finish_review_check(repaired: tuple[str, ...], error: str | None) -> None:
        if error is not None:
            startup_health_notice(
                "Review evidence needs attention",
                "BeatNeat could not check Review's evidence. It will try again in the background.",
            )
        elif repaired:
            window.review_queue_controller.reload_review_queue_in_background()
            if callable(show_startup_notice):
                show_startup_notice(
                    "Review evidence repaired",
                    "BeatNeat refreshed Review after repairing its evidence.",
                    warning=False,
                )

    review_result.checked.connect(finish_review_check, Qt.ConnectionType.QueuedConnection)
    QTimer.singleShot(0, review_check.start)
    return review_check


def _say_unread_settings(
    unread: UnreadSettings | None, cache_dir: Path, show_startup_notice: Any
) -> None:
    """Name the saved settings this version could not read, each once (0.9.12)."""

    if unread is None or not callable(show_startup_notice):
        return
    diagnostic_event("saved_settings_unread", settings=list(unread.names))
    message = new_notice(unread, cache_dir)
    if message is not None:
        show_startup_notice(notices.SAVED_CHOICES(), message, warning=True)


def _run_desktop(
    app: QApplication,
    window: MainWindow,
    prepared: _PreparedDesktop,
    crash_store: CrashReportStore,
    paths: AppPaths,
    *,
    safe_mode: bool,
) -> int:
    writer: Any = prepared.writer  # an embedder's own writer may have a plain stop()
    writer_held = prepared.writer_held
    ready_at_start = writer_held and getattr(writer, "state", "ready") == "ready"
    session_factory = prepared.session_factory
    first_install = prepared.first_install
    if not safe_mode:
        # 0.9.7: the recovery folder's figures are kept in the database, so the next start (or
        # the automation server) answers from them instead of waiting for a whole count. Without
        # it the figures live in this process only, as before.
        try:
            use_recovery_ledger(session_factory, by="window")
        except Exception as error:
            diagnostic_event("recovery_figures_not_kept", error=type(error).__name__)
    recovery_notice = prepared.recovery_notice
    restore = prepared.restore
    restore_receipt = restore.receipt
    restore_error = restore.status == "failed"
    restore_postponed_for = restore.holder if restore.status == "postponed" else None
    compaction = restore.compaction
    statistics: LibraryStatisticsMonitor | None = None
    overnight: Any | None = None
    playlist_tags: Any | None = None
    new_songs: Any | None = None
    inbox: Any | None = None
    copies: Any | None = None
    navidrome: Any | None = None
    restored_songs: Any | None = None
    review_check: ReviewIndexMaintenance | None = None
    stop_tracking: Callable[[], None] = _nothing
    try:
        show_startup_notice = getattr(window, "show_startup_notice", None)
        # 0.8.61: the database's own state is a need Home lists in Configuration and health, so
        # Library and Review leave it out (a window without the hook shows it as before).
        show_health_notice = getattr(window, "show_startup_health_notice", None)

        def startup_health_notice(title: str, message: str) -> None:
            if callable(show_health_notice):
                show_health_notice(title, message)
            elif callable(show_startup_notice):
                show_startup_notice(title, message, warning=True)

        _say_unread_settings(prepared.unread_settings, paths.cache_dir, show_startup_notice)
        if restore_error:
            startup_health_notice(
                "Database restore needs attention",
                "Scheduled database restore failed validation; the current database was "
                "retained. Open Settings for recovery controls.",
            )
        elif restore_postponed_for is not None:
            startup_health_notice(
                "Database restore postponed",
                f"{restore_postponed_for} holds the database writer lease, so the scheduled "
                "restore was not applied: replacing the database under a process that "
                "writes it would lose that process's work. The restore stays scheduled and "
                "is applied at the next start while no other BeatNeat process writes "
                "(Settings can cancel it).",
            )
        elif restore_receipt is not None:
            if callable(show_startup_notice):
                show_startup_notice(
                    "Database restored",
                    "The database was restored from a verified backup. A rescue copy of the "
                    "prior state was retained.",
                    warning=False,
                )
        elif compaction is not None and compaction.status != "none":
            titles = {
                "applied": "Database made smaller",
                "postponed": "Making the database smaller postponed",
                "failed": "Making the database smaller needs attention",
            }
            title = titles[compaction.status]
            message = _sentence(compaction.message() or "")
            if compaction.status != "applied":
                startup_health_notice(title, message)
            elif callable(show_startup_notice):
                show_startup_notice(title, message, warning=False)
        elif recovery_notice.recovery_recommended:
            show_recovery = getattr(window, "show_startup_recovery_notice", None)
            if callable(show_recovery):
                show_recovery(recovery_notice)
        elif ready_at_start and writer.recovered_jobs:
            resume_jobs = getattr(window, "resume_recovered_jobs", None)
            if callable(resume_jobs):
                resume_jobs(writer.recovered_jobs)
        elif ready_at_start:
            # 0.7.74: inspected after the window is shown; its notice opens if anything needs
            # attention (application/recovery_attention reads the journals and the files).
            # 0.7.80: not while read-only: the holder's transactions in flight would be listed.
            inspect_recovery = getattr(window, "inspect_transaction_recovery_in_background", None)
            if callable(inspect_recovery):
                inspect_recovery()
        if prepared.unclosed_changes:
            startup_health_notice(
                "An interrupted change could not be closed",
                unclosed_changes_message(prepared.unclosed_changes),
            )
        # 0.7.80: the window's notice offers "Take over writing…" when the holder can be drained.
        show_read_only_notice = getattr(window, "show_read_only_notice", None)
        if not writer_held and callable(show_read_only_notice):
            show_read_only_notice()
        elif not writer_held and callable(show_startup_notice):
            title, message = read_only_notice(writer.holder, getattr(writer, "holder_record", None))
            show_startup_notice(title, message, warning=True)
        # 0.8.4 (part D): the first-run setup on a first install, else the offer to resume a
        # stopped tour (ui/guidance.py).
        start_guidance = getattr(window, "start_guidance", None)
        if callable(start_guidance):
            start_guidance(first_install=first_install and writer_held and not safe_mode)
        report_refusal = getattr(window, "report_database_write_refused", None)
        # 0.8.4 part C: the library statistics snapshots, while this desktop writes.
        statistics = start_library_statistics(session_factory, writer, safe_mode=safe_mode)
        # 0.8.64: the overnight measurement of mood, tempo and key, while this desktop writes.
        overnight = start_overnight_measure(window, writer, safe_mode=safe_mode)
        # 0.9.7: the background read of BPM, key and mood tags no scan has read yet.
        playlist_tags = start_playlist_tag_catch_up(window, writer, safe_mode=safe_mode)
        # 0.9.11: the chosen recipe of the Sound workshop on new songs.
        new_songs = start_sound_new_songs(window, writer, safe_mode=safe_mode)
        # 0.9.12: the playlist copies in other programs that are renewed every night.
        copies = start_playlist_copies(window, writer, safe_mode=safe_mode)
        from beatneat.automation.inbox_operations import start_monitor as start_inbox

        inbox = _start_look(window, writer, "inbox", start_inbox, safe_mode=safe_mode)
        navidrome = start_navidrome_scans(session_factory, safe_mode=safe_mode)
        restored_songs = follow_restored_songs(window, safe_mode=safe_mode)
        if isinstance(window, QObject):
            review_check = _start_review_index_check(
                window, paths, writer, session_factory, startup_health_notice, show_startup_notice
            )
        # 0.8.33 (part RA): the start-up's objects are never walked by a garbage collection.
        freeze_start_up_objects()
        # 0.8.34 (part SB): background workers pause while the GUI thread is busy.
        stop_tracking = track_gui_activity(app)
        with refused_writes_reported(
            report_refusal if callable(report_refusal) else _print_refusal
        ):
            if isinstance(writer, DesktopWriter):
                writer.start_pending_recovery()
            from beatneat.ui.desktop_pages import watch_pages
            from beatneat.ui.session_end import watch_session

            with watch_session(app, window), watch_pages(window):
                exit_code = app.exec()
    finally:
        if review_check is not None:
            review_check.stop(wait=False)
        stop_tracking()
        if statistics is not None:
            statistics.stop()
        if overnight is not None:
            overnight.stop()
        if playlist_tags is not None:
            playlist_tags.stop()
        if new_songs is not None:
            new_songs.stop()
        if inbox is not None:
            inbox.stop()
        if copies is not None:
            copies.stop()
        if navidrome is not None:
            navidrome.stop()
        if restored_songs is not None:
            restored_songs.stop()
        # The close retry is queued by MainWindow and only awaited after the event loop.
        try:
            layout_retry = getattr(window, "_layout_close_retry", None)
            if layout_retry is not None:
                layout_retry.result(timeout=0.5)
        except TimeoutError:
            diagnostic_event("list_layout_close_retry_timed_out")
        except Exception as error:
            diagnostic_event("list_layout_close_retry_failed", error=type(error).__name__)
        finish_background_threads(window)
        # 0.9.7: what is waiting of the recovery figures is stored before the database closes.
        stop_using_recovery_ledger(RECOVERY_FIGURES_CLOSE_SECONDS)
        dispose = getattr(prepared.engine, "dispose", None)
        if isinstance(writer, DesktopWriter):
            end_window_writing(window, writer, after_release=dispose)
        else:
            writer.stop()
            if callable(dispose):
                dispose()
        # 0.9.7: the server the closing window started again (on a background thread, so the
        # window closed at once) is waited for after the lease went, so a failed start is
        # recorded for the next start.
        wait_for_restart = getattr(window, "wait_for_server_restart", None)
        if callable(wait_for_restart) and not wait_for_restart(SERVER_RESTART_WAIT_SECONDS):
            diagnostic_event("server_restart_wait_timed_out")
        crash_store.restore_exception_hooks()

    diagnostic_event("desktop_closed", exit_code=exit_code)
    crash_store.complete_session()
    return exit_code
