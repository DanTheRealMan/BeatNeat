"""Forward only a request to show database backups to this desktop session."""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from hashlib import sha256
from threading import Lock
from typing import Any

from beatneat import tray_runtime
from beatneat.application import local_peer
from beatneat.application.local_peer import Channel, Peer, exchange
from beatneat.installation_guard import InstallationChangedError, InstallationGuard


class _Requests:
    """Coalesce requests during startup. Only the GUI thread can navigate."""

    def __init__(self, guard: InstallationGuard, backups: bool) -> None:
        self.guard = guard
        self.pending = backups
        self.lock = Lock()
        self.notify: Callable[[], None] | None = None
        self.closed = False

    def request(self, _peer: Peer, message: bytes) -> bytes:
        if message != b"backups":
            raise ValueError("Unknown desktop page.")
        try:
            self.guard.check_entrypoint(force=True)
        except InstallationChangedError as error:
            raise ValueError("The installation changed.") from error
        with self.lock:
            if self.closed:
                raise ValueError("The window is closing.")
            if self.notify is None:
                self.pending = True
            else:
                self.notify()
        return b"queued"


_current: ContextVar[_Requests | None] = ContextVar("desktop_pages", default=None)


def listening() -> bool:
    return _current.get() is not None


def _name(guard: InstallationGuard) -> str:
    identity = f"{tray_runtime._session()}:{tray_runtime.installation_id(guard)}"
    return "desktop-" + sha256(identity.encode()).hexdigest()[:40]


def _windows_libraries() -> tuple[Any, Any]:
    if sys.platform != "win32":
        raise OSError("Windows foreground permission is unavailable.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    return kernel, ctypes.WinDLL("user32", use_last_error=True)


def _allow_foreground(peer: Peer) -> None:
    """Pass the tray click to the verified pipe owner before it receives the request."""
    from ctypes import wintypes as w

    local_peer.require_peer(peer)
    if not 0 < peer.pid < 0xFFFFFFFF:
        raise PermissionError("Invalid desktop process.")
    kernel, user = _windows_libraries()
    pid = w.DWORD(peer.pid)
    # Keep the process object alive across the birth check and the PID-based call.
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise PermissionError("Cannot verify the desktop process.")
    try:
        own, other = w.DWORD(), w.DWORD()
        if (
            not kernel.ProcessIdToSessionId(w.DWORD(os.getpid()), ctypes.byref(own))
            or not kernel.ProcessIdToSessionId(pid, ctypes.byref(other))
            or own.value != other.value
            or local_peer.birth_of(peer.pid) != peer.birth
        ):
            raise PermissionError("The desktop process changed.")
        # Windows may still keep the foreground if the person has switched away.
        user.AllowSetForegroundWindow(pid)
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def forward_from_tray(guard: InstallationGuard) -> bool:
    """Only an absent desktop calls for launching a new window."""
    name = _name(guard)

    def handoff(peer: Peer) -> None:
        guard.check_entrypoint(force=True)
        _allow_foreground(peer)

    try:
        _, answer = exchange(name, b"backups", before_send=handoff)
    except FileNotFoundError:
        return False
    if answer != b"queued":
        raise OSError("The desktop could not open backups.")
    return True


@contextmanager
def listen(guard: InstallationGuard, *, backups: bool) -> Iterator[bool]:
    """Claim the account-private channel before startup. Only page launches forward."""
    guard.check_entrypoint(force=True)
    pages = _Requests(guard, backups)
    with ExitStack() as lifetime:
        name = ""
        try:
            name = _name(guard)
            lifetime.enter_context(Channel(name, pages.request))
        except (OSError, ValueError) as error:
            if not backups:
                # Ordinary launches still work without an identity or when another
                # window owns the channel (including additional read-only windows).
                yield True
                return
            if not name or isinstance(error, ValueError):
                raise OSError("Cannot verify the desktop session.") from error
            _, answer = exchange(name, b"backups")
            if answer != b"queued":
                raise OSError("The desktop could not open backups.") from None
            yield False
            return
        token = _current.set(pages)
        try:
            yield True
        finally:
            _current.reset(token)


@contextmanager
def receive(notify: Callable[[], None]) -> Iterator[None]:
    """Attach the window's queued signal for just the lifetime of its event loop."""
    pages = _current.get()
    if pages is None:
        yield
        return
    with pages.lock:
        pages.notify = notify
        if pages.pending:
            notify()
    try:
        yield
    finally:
        with pages.lock:
            pages.closed = True
            pages.notify = None
