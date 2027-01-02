"""`python -m beatneat` entry point."""

import multiprocessing
import sys
import time
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path

from beatneat import __version__
from beatneat.environment_names import startup_allowed
from beatneat.installation_guard import (
    InstallationChangedError,
    InstallationGuard,
    installed_code_protected,
    monitor_installation,
)
from beatneat.platform_paths import DataFolderStartupError


def main(argv: Sequence[str] | None = None, *, early_window: bool | None = None) -> int:
    """Bind this process to its launch package before importing the command line.

    0.8.64: a desktop launch shows its start-up window before the program loads
    (``ui/startup_launch``). ``early_window`` defaults to a launch from this process's own
    command line (``argv`` None); a caller that passes its own arguments (tests, another
    program) gets the command line as before.
    """
    frozen = bool(getattr(sys, "frozen", False))
    if frozen and list(sys.argv[1:] if argv is None else argv) == ["--native-uninstall-check"]:
        # Distinguish a safety refusal from a damaged bundle that cannot even start Python.
        print("uninstall-check-started", flush=True)
    arguments = sys.argv[1:] if argv is None else argv
    backups = tuple(arguments) == ("--open-page", "backups")
    if not startup_allowed(desktop=backups or all(option == "--safe-mode" for option in arguments)):
        return 1
    package = None if frozen else Path(__file__).parent
    executable = Path(sys.executable) if frozen else None
    try:
        capture_started = time.perf_counter()
        guard = InstallationGuard.capture(package, version=__version__, executable=executable)
        installation_seconds = time.perf_counter() - capture_started
        # Before the desktop/import watcher, SQLite prewarm, library reader and settings.
        # A server launched here re-enters the ordinary guarded automation api path.
        if not backups and any(arg.partition("=")[0] == "--open-page" for arg in arguments):
            print("Use --open-page backups on its own.", file=sys.stderr)
            return 2
        if frozen and arguments and arguments[0] == "--native-status-sign-in":
            with installed_code_protected(guard):
                from beatneat.installer import native_status

                return native_status.run(arguments[1:])
        if arguments and arguments[0] in {"tray", "status", "start", "stop", "restart"}:
            with installed_code_protected(guard):
                from beatneat.tray_runtime import run

                return run(arguments, guard)
        with (
            installed_code_protected(guard),
            monitor_installation(scan=True),
            ExitStack() as lifetime,
        ):
            # An existing desktop can take the request even while it is starting.
            # A second process needs no reader, SQLite prewarm or native backup.
            if backups or (argv is None and all(arg == "--safe-mode" for arg in arguments)):
                from beatneat.desktop_pages import listen

                try:
                    if not lifetime.enter_context(listen(guard, backups=backups)):
                        return 0
                except OSError:
                    print("BeatNeat could not reach the open window.", file=sys.stderr)
                    return 1
                if backups:
                    arguments = ()

            from beatneat.application.startup_progress import StartupCancelled
            from beatneat.application.update_bootstrap import (
                bootstrap_wait_seconds,
                prepare_launch,
                reader_for_launch,
                start_desktop_sqlite_prewarm,
            )
            from beatneat.application.upgrade_reservation import UpdatePendingError

            try:
                # Keep the QApplication alive if the bootstrap displayed its wait.
                lifetime.enter_context(reader_for_launch(arguments))
                proceed, application = prepare_launch(arguments)
                if not proceed:
                    # 0.8.64: the person closed the wait for an update (a clean exit).
                    return 0
                if sys.platform == "win32" and (
                    frozen or all(arg == "--safe-mode" for arg in arguments)
                ):
                    from beatneat.installer.native_backup import prepare_native_launch

                    result = prepare_native_launch(arguments)
                    if result is not None:
                        return result
                # 0.8.64: started first, so SQLite's self-test runs while the program loads; the
                # database's first open, after the restore and compaction, then finds it done.
                worker = start_desktop_sqlite_prewarm(arguments) if application is None else None
                early = None
                cancelled = False
                try:
                    if (argv is None if early_window is None else early_window) and all(
                        argument == "--safe-mode" for argument in arguments
                    ):
                        from beatneat.ui.startup_launch import begin_desktop_start

                        # 0.8.64: an update waited for before this keeps its row and time.
                        early = begin_desktop_start(
                            arguments,
                            installation_seconds=installation_seconds,
                            update_wait_seconds=(
                                bootstrap_wait_seconds() if application is not None else None
                            ),
                        )
                    if early is not None:
                        # The program loads with the start-up window painting and answering.
                        early.load_program()
                    from beatneat.cli import main as run_cli

                    return run_cli(() if backups else argv)
                except StartupCancelled:
                    # Cancel before the desktop took the window over: nothing was opened yet.
                    cancelled = True
                    return 0
                finally:
                    if early is not None:
                        early.close()
                    # 0.8.64 (T1015c): Cancel does not wait for the optional self-test (a daemon
                    # thread on its own temporary database; the process ends without it).
                    if worker is not None and not cancelled:
                        worker.join()
            except (UpdatePendingError, DataFolderStartupError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        # Ctrl+C may arrive while importing the server, before its signal handler exists.
        if tuple(arguments[:2]) == ("automation", "mcp"):
            return 0
        raise
    except InstallationChangedError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    # 0.8.35 (part QD): in the frozen Windows build a spawned worker process starts this
    # executable again; freeze_support runs the worker there instead of the command line (it
    # does nothing everywhere else).
    multiprocessing.freeze_support()
    raise SystemExit(main())
