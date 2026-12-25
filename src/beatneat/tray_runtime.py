"""The windowless status entry and short local commands. No database, CLI or desktop bootstrap."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import socket
import sys
import time
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from typing import Final

from beatneat import __version__
from beatneat.application.library_version import NEWER_LIBRARY_MESSAGE, recent_refusal
from beatneat.application.local_peer import Channel, Peer, birth_of, exchange
from beatneat.application.service_control import (
    Command,
    Instance,
    ServiceControl,
    StartWaitsError,
    View,
)
from beatneat.automation.status_channel import Client
from beatneat.installation_guard import InstallationGuard
from beatneat.process_alive import process_is_running

COMMANDS: Final = {
    "tray": "show BeatNeat status at sign-in or now",
    "status": "show the local server and its current work",
    "start": "start the local server without a command window",
    "stop": "stop the local server safely",
    "restart": "stop safely and start the same local server once it has exited",
}


def installation_id(guard: InstallationGuard) -> str:
    """Match the captured launch generation without publishing a path."""
    launch = guard.worker_snapshot()
    if launch.root is not None:
        identity = (os.path.normcase(launch.root), launch.initializer, launch.publication)
    elif launch.executable is not None:
        # The two frozen entrypoints have different images in the same folder.
        identity = (os.path.normcase(launch.executable.parent), None, None)
    else:
        raise ValueError("Unknown installation.")
    return sha256(repr((identity, __version__)).encode()).hexdigest()


def program_command(
    action: str, port: int, *, executable: Path, frozen: bool, windows: bool
) -> tuple[str, ...]:
    """Only fixed partner executables, subcommands and a numeric port."""
    if action not in {"server", "desktop", "review", "backups"} or not 0 < port <= 65535:
        raise ValueError("Unknown program or port.")
    windowed = action in {"desktop", "backups"}
    if frozen:
        name = "BeatNeat Desktop.exe" if windowed else "beatneat.exe"
        program = executable.with_name(name)
    elif windows:
        program = executable.with_name("pythonw.exe" if windowed else "python.exe")
    else:
        program = executable
    if not program.is_absolute() or not program.is_file() or (windows and program.is_symlink()):
        raise OSError("This installation is incomplete. Repair it with BeatNeat setup.")
    args = () if frozen else ("-P", "-m", "beatneat")
    if action == "server":
        return (
            str(program),
            *args,
            "automation",
            "api",
            "--port",
            str(port),
            "--status-origin",
            "menu",
        )
    if action == "review":
        return (str(program), *args, "automation", "review-browser", "open")
    if action == "backups":
        return (str(program), *args, "--open-page", "backups")
    return (str(program), *args)


class LocalProgram(Client):
    """Program actions run on an explicit request, always off the UI thread."""

    def __init__(self, installation: str, port: int, guard: InstallationGuard) -> None:
        super().__init__(installation, port)
        self._guard = guard
        self.lock_name = f"start-{port}"

    def open(self, action: str) -> None:
        from beatneat.automation.server_restart import RestartCommand, start_detached
        from beatneat.installer.sign_in_settings import check_status_launch

        self._guard.check_entrypoint(force=True)
        command = program_command(
            action,
            self.port,
            executable=Path(sys.executable),
            frozen=bool(getattr(sys, "frozen", False)),
            windows=sys.platform == "win32",
        )
        check_status_launch()
        if action == "backups" and sys.platform == "win32":
            from beatneat.desktop_pages import forward_from_tray

            if forward_from_tray(self._guard):
                return
            self._guard.check_entrypoint(force=True)
            check_status_launch()
        result = start_detached(
            RestartCommand(command, str(Path.home()), None), token=None, early_exit_seconds=0
        )
        if not result.started:
            raise OSError("The program could not start. Open BeatNeat setup to repair it.")

    def exited(self, instance: Instance) -> bool:
        birth = birth_of(instance.pid)
        if birth is not None and birth != instance.birth:
            return True
        # Windows retains the creation time while another process holds a
        # handle, even after exit. An inconclusive liveness check counts as live.
        return not process_is_running(instance.pid)

    def port_free(self) -> bool:
        # Never send a request to an unverified listener or use its reply as authority.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if sys.platform == "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", self.port))
            except OSError:
                return False
        return True

    def launch(self) -> None:
        with Channel(self.lock_name):
            if self.read() is not None or not self.port_free():
                raise OSError("The server address is already in use.")
            from beatneat.installer.native_backup import OPEN_DESKTOP, upgrade_waits

            if upgrade_waits():
                raise StartWaitsError(OPEN_DESKTOP)
            self._guard.check_entrypoint(force=True)
            self.open("server")
            # Serialize competing starts only until the new process claims its local
            # endpoint. Recovery may take longer, and is reported through that endpoint.
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if self.read() is not None:
                    return
                time.sleep(0.2)
            raise TimeoutError("The server has not yet confirmed its start.")


def control_for(port: int, guard: InstallationGuard) -> ServiceControl:
    return _control(LocalProgram(installation_id(guard), port, guard))


def _control(program: LocalProgram) -> ServiceControl:
    return ServiceControl(program, newer_library=lambda: recent_refusal(program.port) is not None)


def _session(platform: str = sys.platform) -> str:
    if platform == "win32":
        session = ctypes.c_ulong()
        if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
            raise OSError("Cannot identify the sign-in session.")
        return str(session.value)
    name = (
        os.environ.get("XDG_SESSION_ID")
        or os.environ.get("WAYLAND_DISPLAY")
        or os.environ.get("DISPLAY", "")
    )
    return sha256(name.encode()).hexdigest()[:16]


def run_icon(guard: InstallationGuard, *, port: int, start_server: bool) -> int:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon

    from beatneat.application.local_mirror import Adapter, Mirror, user_store
    from beatneat.ui.tray import PowerMessages, Presenter

    class Activation(QObject):
        show = Signal()
        refresh = Signal()

    app = QApplication(["BeatNeat status"])
    app.setApplicationName("BeatNeat status")
    has_host = QSystemTrayIcon.isSystemTrayAvailable()
    app.setQuitOnLastWindowClosed(not has_host)
    program = LocalProgram(installation_id(guard), port, guard)
    presenter = Presenter(
        _control(program),
        tray=QSystemTrayIcon() if has_host else None,
        open_program=program.open,
        quit_app=app.quit,
        mirror=Mirror(user_store(), Adapter()),
    )
    activation = Activation()
    activation.show.connect(presenter.show_status)
    activation.refresh.connect(presenter.refresh)

    def show(_peer: Peer, message: bytes) -> bytes:
        if message != b"show":
            raise ValueError("Unknown status action.")
        activation.show.emit()
        return b"shown"

    name = f"icon-{_session()}"
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(Channel(name, show))
        except OSError:
            _, answer = exchange(name, b"show")
            return 0 if answer == b"shown" else 1
        # A busy or unavailable callback endpoint leaves the bounded fallback timer intact.
        with contextlib.suppress(OSError):
            stack.enter_context(program.listening(activation.refresh.emit))
        if sys.platform == "win32" and app.platformName() == "windows":
            watcher = PowerMessages(presenter.refresh, presenter.repaint_icon)
            app.installNativeEventFilter(watcher)
            stack.callback(app.removeNativeEventFilter, watcher)
        app.aboutToQuit.connect(presenter.close)
        presenter.start(start_server=start_server)
        try:
            return int(app.exec())
        finally:
            presenter.finish()


def _port(value: str) -> int:
    port = int(value)
    if not 0 < port <= 65535:
        raise argparse.ArgumentTypeError("Use a port from 1 to 65535.")
    return port


def add_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name, help_text in COMMANDS.items():
        parser = commands.add_parser(
            name, help=help_text, description=help_text, allow_abbrev=False
        )
        parser.add_argument("--port", type=_port, default=8765)
        if name == "tray":
            parser.add_argument("--start-server", action="store_true", help="start it if stopped")
        else:
            parser.add_argument("--json", action="store_true")
        if name in {"stop", "restart"}:
            parser.add_argument("--pause", action="store_true", help="pause jobs at a safe point")


def _report(view: View, port: int, *, structured: bool) -> None:
    document: dict[str, object] = {"port": port, "state": view.state}
    if view.newer_library:
        document["message"] = NEWER_LIBRARY_MESSAGE
    observed = view.observation
    if observed is not None:
        document.update(
            version=observed.instance.version,
            origin=observed.instance.origin,
            **observed.status.public(),
        )
    if structured:
        print(json.dumps(document, sort_keys=True))
    else:
        label = {
            "occupied": "another program has this address",
            "down": "stopped unexpectedly",
            "unreachable": "cannot reach the server",
            "attention": "check interrupted work in BeatNeat",
            "update": "an update is waiting",
        }.get(view.state, view.state)
        print(f"BeatNeat background server on port {port} is {label}.")
        if view.newer_library:
            print(NEWER_LIBRARY_MESSAGE)
        if observed is not None:
            status = observed.status
            work = status.work
            if status.starting:
                print(status.starting)
            if work.job:
                print(
                    work.job,
                    f"{work.done:,} of {work.total:,}"
                    if work.total and work.done is not None
                    else "",
                )
            if status.writer == "window":
                print("The window makes the changes.")


def run(arguments: Sequence[str], guard: InstallationGuard) -> int:
    parser = argparse.ArgumentParser(prog="beatneat")
    add_commands(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(arguments)
    try:
        if args.command == "tray":
            return run_icon(guard, port=args.port, start_server=args.start_server)
        control = control_for(args.port, guard)
        view = control.refresh()
        if args.command != "status":
            command: Command = args.command
            if getattr(args, "pause", False):
                command = "pause_stop" if args.command == "stop" else "pause_restart"
            view = control.perform(command, view)
            if args.command == "restart":
                # Closing the local channel and the process exiting are distinct.
                # Wait for proof of exit without sending the action a second time.
                grace = time.monotonic() + 60
                while (view.observation is not None and view.observation.status.stopping) or (
                    view.state == "unreachable" and time.monotonic() < grace
                ):
                    if view.observation is not None:
                        grace = time.monotonic() + 60
                    time.sleep(1)
                    view = control.refresh()
        _report(view, args.port, structured=args.json)
        return 1 if view.state in {"unreachable", "occupied", "down"} else 0
    except StartWaitsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError):
        print("Check the server in BeatNeat status. No second request was sent.", file=sys.stderr)
        return 1
