"""Wait for a server restart before loading the desktop's application modules."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext, suppress
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING, cast

from beatneat import APP_NAME, platform_paths
from beatneat.application.upgrade_reservation import (
    API_SERVER_KIND,
    MCP_SERVER_KIND,
    UpdatePendingError,
    UpgradeReservationStore,
)
from beatneat.installation_guard import (
    INSTALLATION_CHANGED_MESSAGE,
    InstallationChangedError,
    check_installation_admission,
    check_published_installation,
)
from beatneat.platform_paths import platform_data_dir

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


# 0.8.64: how long the last finished wait for an update took (seconds), for the start-up window.
_last_wait_seconds: float | None = None


def bootstrap_wait_seconds() -> float | None:
    """How long this launch waited for an update before the program loaded; None when it did
    not wait (or the wait did not finish)."""

    return _last_wait_seconds


def _options(arguments: Sequence[str]) -> list[str]:
    options = list(arguments)
    while options and options[0] == "--safe-mode":
        options.pop(0)
    return options


def _independent(options: list[str]) -> bool:
    return bool(options) and (
        options[0]
        in {"--version", "launch-uat", "seed-uat", "smb-probe-worker", "recovery-walk-worker"}
        or any(flag in options for flag in ("--help", "-h"))
    )


@contextmanager
def _hold_reader(options: list[str], *, safe_mode: bool = False) -> Iterator[None]:
    from beatneat.application.folder_startup import (
        _inform_desktop,
        ask_at_clean_start,
        read_only_launch,
    )
    from beatneat.data_folders import DataFolderStartupError, library_reader

    with ExitStack() as lifetime:
        try:
            old, new = platform_paths.platform_data_families()
            if not options:
                # Keep the application alive until all windows have closed.
                _application = ask_at_clean_start(old.data_dir, new.data_dir)
                if _application is None and not safe_mode:
                    from beatneat.application import data_move_start

                    item = data_move_start.pending(old.data_dir, new.data_dir)
                    if item:
                        _application = data_move_start.ask(item)
            lifetime.enter_context(
                library_reader(old.data_dir, new.data_dir, create=not read_only_launch(options))
            )
        except DataFolderStartupError as exc:
            if not options:
                _inform_desktop(str(exc), error=True)
            raise
        yield


def reader_for_launch(arguments: Sequence[str]) -> AbstractContextManager[None]:
    """Hold before choosing a folder until all application resources have closed."""
    options = _options(arguments)
    return (
        nullcontext()
        if _independent(options)
        else _hold_reader(options, safe_mode="--safe-mode" in arguments)
    )


def prepare_launch(arguments: Sequence[str]) -> tuple[bool, QApplication | None]:
    """Keep a launch during a paused, partial update out of the main package.

    ``(False, None)`` only when the person closed the wait for the update (0.8.64: a clean exit,
    code 0); an installation that changed meanwhile raises ``InstallationChangedError`` (a
    failed start, code 1).
    """
    options = _options(arguments)
    if _independent(options) or options[:2] == ["automation", "drain"]:
        return True, None
    from beatneat.application.folder_startup import prepare_folder, read_only_launch

    proceed, application = prepare_folder(options)
    if not proceed:
        return False, application
    proceed, application = _wait_if_pending(options, application)
    if proceed and not read_only_launch(options) and platform_paths.has_admitted_paths():
        from beatneat.application.plays_location import import_legacy_plays

        import_legacy_plays(platform_paths.AppPaths.from_platform())
    return proceed, application


def _wait_if_pending(
    options: list[str], application: QApplication | None
) -> tuple[bool, QApplication | None]:
    data_dir = platform_data_dir()
    store = UpgradeReservationStore(data_dir)
    if not store.pending():
        return True, application
    if not options:
        application = wait_for_update(data_dir)
        return application is not None, application
    if options == ["doctor"] or options[0] == "database-backup":
        # Setup checks its staged package and takes a rollback backup with read-only source access.
        check_published_installation()
        return True, None
    if options[:2] in (["automation", "api"], ["automation", "mcp"]):
        # The replacement may proceed only from a coherent install. Its writer
        # handoff will also verify the exact role and the captured reservation.
        kind = API_SERVER_KIND if options[1] == "api" else MCP_SERVER_KIND
        check_replacement_startup(store, kind=kind)
        return True, None
    raise UpdatePendingError()


def start_desktop_sqlite_prewarm(arguments: Sequence[str]) -> Thread | None:
    """Start optional temp-only validation for an already admitted desktop."""
    if any(argument != "--safe-mode" for argument in arguments):
        return None
    from beatneat.process_role import in_multiprocessing_child

    if in_multiprocessing_child():
        return None
    worker = Thread(
        target=_prewarm_desktop_sqlite,
        args=(platform_data_dir(),),
        name="desktop-sqlite-self-test",
        daemon=True,
    )
    worker.start()
    return worker


def _prewarm_desktop_sqlite(data_dir: Path) -> None:
    # This worker only reads the bootstrap and tries an unstaged library on its own temporary
    # database. Desktop admission still gates opening the user's real database.
    with suppress(InstallationChangedError, OSError):
        check_installation_admission()
        if not UpgradeReservationStore(data_dir).pending():
            from beatneat.db.sqlite_library import prewarm_unstaged

            prewarm_unstaged(data_dir)


def check_replacement_startup(store: UpgradeReservationStore, *, kind: str | None = None) -> None:
    """Verify the installation before the replacement touches the database."""
    if not store.pending():
        return
    reservation = store.current()
    if reservation is None or (kind is not None and kind != reservation.kind):
        raise UpdatePendingError()
    check_published_installation()
    if store.current() != reservation:
        raise UpdatePendingError()


def wait_for_update(data_dir: Path) -> QApplication | None:
    """Show the bootstrap wait with no settings, database or main-window imports.

    0.8.58: never in a worker process (a spawned child that started this module's program
    again): no child process opens a window or needs Qt's GUI.

    0.8.64: None when the person closed the wait, at once: the background check of the package
    is left to end on its own (it starts no check once the wait is closed, and what a check
    under way finds is ignored). ``InstallationChangedError`` (after saying so) when the
    installation changed meanwhile.
    """
    global _last_wait_seconds
    from beatneat.process_role import in_multiprocessing_child

    if in_multiprocessing_child():
        return None
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    from beatneat.ui.notices import show_notice

    application = cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)
    waiting = "Waiting for the update to finish"
    dialog = QProgressDialog("", "Close", 0, 0)
    dialog.setWindowTitle(APP_NAME)
    dialog.setAccessibleName(waiting)
    dialog.setMinimumDuration(0)
    started = time.monotonic()
    elapsed = -1
    stopping = Event()
    finished = Event()
    restart = Event()
    store = UpgradeReservationStore(data_dir)

    def wait() -> None:
        interval = 2.0
        while not stopping.is_set():
            if store.pending():
                if stopping.wait(interval):
                    return
                interval = min(interval * 2, 10.0)
                continue
            if stopping.is_set():
                return
            try:
                check_published_installation()
            except InstallationChangedError:
                restart.set()
            # The verification can outlast a new server's reservation. Only
            # free the early launcher if the marker is still clear afterwards.
            if not store.pending():
                finished.set()
                return

    def observe() -> None:
        nonlocal elapsed
        if finished.is_set():
            dialog.accept()
            return
        seconds = int(time.monotonic() - started)
        if seconds != elapsed:
            elapsed = seconds
            minutes, remainder = divmod(elapsed, 60)
            duration = f"{minutes} min {remainder} s" if minutes else f"{remainder} s"
            dialog.setLabelText(
                f"{waiting}\n"
                "The background server is restarting. BeatNeat will open when it is ready.\n"
                f"{duration} elapsed"
            )

    timer = QTimer(dialog)
    timer.timeout.connect(observe)
    observe()
    timer.start(100)
    _last_wait_seconds = None
    Thread(target=wait, name="mp3-cleaner-update-wait", daemon=True).start()
    try:
        accepted = dialog.exec() == QProgressDialog.DialogCode.Accepted
    finally:
        stopping.set()
        timer.stop()
    if not accepted:
        return None
    if restart.is_set():
        show_notice("warning", dialog, "Restart BeatNeat", INSTALLATION_CHANGED_MESSAGE)
        raise InstallationChangedError()
    _last_wait_seconds = time.monotonic() - started
    return application
