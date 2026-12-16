"""An account-private local request/reply channel, independent of Qt and HTTP.

Never unpickle a peer's message. Bound the request and reply, check the process at
both ends *before* sending anything and give each channel only one listener. A
one-way claim (no handler) serializes starts across login sessions.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from typing import Any, Self

from beatneat.process_alive import process_started_at

TIMEOUT = 3.0
_LIMIT = 8192


@dataclass(frozen=True, slots=True)
class Peer:
    pid: int
    birth: int
    account: str
    image: str


type Handler = Callable[[Peer, bytes], bytes]


def _checked(data: bytes) -> bytes:
    if not data or len(data) > _LIMIT:
        raise ValueError("Invalid local message size.")
    return data


def _name(name: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]{1,64}", name):
        raise ValueError("Invalid local channel name.")
    return sha256(f"{this_process().account}:{name}".encode()).hexdigest()[:40]


def require_peer(peer: Peer) -> None:
    own = this_process()
    if (
        peer.pid < 1
        or peer.birth < 1
        or peer.account != own.account
        or peer.image != own.image
        or not peer.image
    ):
        raise PermissionError("The other program could not be verified.")


def this_process() -> Peer:
    return _own(os.getpid())


@cache
def _own(pid: int) -> Peer:
    return _process(pid)


def birth_of(pid: int) -> int | None:
    if sys.platform == "darwin":
        # proc_bsdinfo ends with the process start time (seconds, microseconds).
        from struct import unpack_from

        info = ctypes.create_string_buffer(136)
        proc = ctypes.CDLL("/usr/lib/libproc.dylib")
        if proc.proc_pidinfo(pid, 3, 0, info, len(info)) != len(info):
            return None
        seconds, micros = unpack_from("=QQ", info.raw, 120)
        return int(seconds * 1_000_000 + micros)
    return process_started_at(pid)


def _process(pid: int) -> Peer:
    birth = birth_of(pid)
    if not birth:
        raise PermissionError("Cannot verify when the other program started.")
    account, image = _identity(pid)
    if birth_of(pid) != birth or not account or not image:
        raise PermissionError("The other program changed.")
    return Peer(pid, birth, account, image)


if sys.platform == "win32":
    import _winapi
    from ctypes import wintypes as w

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _security = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel.OpenProcess.restype = w.HANDLE
    _kernel.CreateNamedPipeW.restype = w.HANDLE
    _kernel.LocalFree.argtypes = (w.HANDLE,)
    _kernel.LocalFree.restype = w.HANDLE
    _kernel.CreateEventW.restype = w.HANDLE

    class _Attributes(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("descriptor", w.LPVOID), ("inherit", w.BOOL)]

    def _check(result: object) -> None:
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())

    def _identity(pid: int) -> tuple[str, str]:
        process = w.HANDLE(_kernel.OpenProcess(0x1000, False, w.DWORD(pid)))
        _check(process)
        try:
            image = ctypes.create_unicode_buffer(32768)
            length = w.DWORD(len(image))
            _check(_kernel.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(length)))
            token = w.HANDLE()
            _check(_security.OpenProcessToken(process, 8, ctypes.byref(token)))
            try:
                size = w.DWORD()
                _security.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
                user = ctypes.create_string_buffer(size.value)
                _check(_security.GetTokenInformation(token, 1, user, size, ctypes.byref(size)))
                sid = w.LPWSTR()
                _check(
                    _security.ConvertSidToStringSidW(w.LPVOID.from_buffer(user), ctypes.byref(sid))
                )
                try:
                    account = str(sid.value)
                finally:
                    _kernel.LocalFree(ctypes.cast(sid, w.LPVOID))
            finally:
                _kernel.CloseHandle(token)
        finally:
            _kernel.CloseHandle(process)
        folder, program = os.path.split(os.path.normcase(image.value))
        # Windowed and console partners ship side by side.
        family = {"pythonw.exe": "python.exe", "beatneat desktop.exe": "beatneat.exe"}
        return account, os.path.join(folder, family.get(program, program))

    def _pipe(name: str) -> str:
        return rf"\\.\pipe\BeatNeat-{name}"

    def _listen(name: str) -> int:
        descriptor = w.LPVOID()
        rule = f"D:P(A;;GA;;;{this_process().account})"
        _check(
            _security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                rule,
                1,
                ctypes.byref(descriptor),
                None,
            )
        )
        try:
            attributes = _Attributes(ctypes.sizeof(_Attributes), descriptor, False)
            handle = _kernel.CreateNamedPipeW(
                _pipe(name),
                _winapi.PIPE_ACCESS_DUPLEX
                | _winapi.FILE_FLAG_OVERLAPPED
                | _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE,
                _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | 8,  # reject remote
                1,
                _LIMIT,
                _LIMIT,
                0,
                ctypes.byref(attributes),
            )
            if handle in (None, ctypes.c_void_p(-1).value):
                raise ctypes.WinError(ctypes.get_last_error())
            return int(handle)
        finally:
            _kernel.LocalFree(descriptor)

    def _other(handle: int, *, client: bool) -> Peer:
        query = (
            _kernel.GetNamedPipeClientProcessId if client else _kernel.GetNamedPipeServerProcessId
        )
        pid = w.DWORD()
        _check(query(w.HANDLE(handle), ctypes.byref(pid)))
        peer = _process(pid.value)
        require_peer(peer)
        return peer

    def _finish(operation: Any, *, closing: int | None = None) -> None:
        events = [operation.event]
        if closing is not None:
            events.append(closing)
        result = _winapi.WaitForMultipleObjects(
            events, False, int(TIMEOUT * 1000) if closing is None else 0xFFFFFFFF
        )
        if result != _winapi.WAIT_OBJECT_0:
            operation.cancel()
            with contextlib.suppress(OSError):
                operation.GetOverlappedResult(True)
            raise TimeoutError("The local program did not answer in time.")
        _, error = operation.GetOverlappedResult(True)
        if error:
            raise OSError("The local message was incomplete.")

    def _read(handle: int) -> bytes:
        operation, _ = _winapi.ReadFile(handle, _LIMIT, overlapped=True)
        _finish(operation)
        return _checked(operation.getbuffer() or b"")

    def _write(handle: int, data: bytes) -> None:
        operation, _ = _winapi.WriteFile(handle, _checked(data), overlapped=True)
        _finish(operation)

    def _exchange(
        name: str, data: bytes, before_send: Callable[[Peer], None] | None
    ) -> tuple[Peer, bytes]:
        pipe = _pipe(name)
        _winapi.WaitNamedPipe(pipe, int(TIMEOUT * 1000))
        # SECURITY_SQOS_PRESENT + SECURITY_IDENTIFICATION: no server impersonation.
        handle = _winapi.CreateFile(
            pipe,
            _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
            0,
            _winapi.NULL,
            _winapi.OPEN_EXISTING,
            _winapi.FILE_FLAG_OVERLAPPED | 0x110000,
            _winapi.NULL,
        )
        try:
            _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
            peer = _other(handle, client=False)
            if before_send is not None:
                before_send(peer)
            _write(handle, data)
            return peer, _read(handle)
        finally:
            _winapi.CloseHandle(handle)

    class _Listener:
        def __init__(self, name: str) -> None:
            self.handle = _listen(name)
            self.closing = _kernel.CreateEventW(None, True, False, None)
            if not self.closing:
                _winapi.CloseHandle(self.handle)
                raise OSError("Could not start the local channel.")

        def serve_one(self, handler: Handler) -> None:
            try:
                connected = _winapi.ConnectNamedPipe(self.handle, overlapped=True)
                _finish(connected, closing=self.closing)
                peer = _other(self.handle, client=True)
                _write(self.handle, handler(peer, _read(self.handle)))
                # DisconnectNamedPipe discards unread data. Wait for the client's close,
                # with a deadline even when the client disappears mid-exchange.
                with contextlib.suppress(OSError, ValueError):
                    _read(self.handle)
            finally:
                _kernel.DisconnectNamedPipe(w.HANDLE(self.handle))

        def interrupt(self) -> None:
            _kernel.SetEvent(w.HANDLE(self.closing))

        def close(self) -> None:
            _winapi.CloseHandle(self.handle)
            _winapi.CloseHandle(self.closing)
else:
    import fcntl
    import socket
    import stat
    import struct
    import time
    from pathlib import Path

    def _identity(pid: int) -> tuple[str, str]:
        if sys.platform == "darwin":
            image = ctypes.create_string_buffer(4096)
            proc = ctypes.CDLL("/usr/lib/libproc.dylib")
            if proc.proc_pidpath(pid, image, len(image)) <= 0:
                raise PermissionError("Unknown local program.")
            return str(os.geteuid()), os.fsdecode(image.value)
        process = Path("/proc") / str(pid)
        return str(process.stat().st_uid), os.readlink(process / "exe")

    def _other_socket(sock: socket.socket) -> Peer:
        if sys.platform == "darwin":
            uid, gid = ctypes.c_uint(), ctypes.c_uint()
            libc = ctypes.CDLL(None)
            if libc.getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
                raise PermissionError("Unknown local account.")
            user = uid.value
            pid = sock.getsockopt(0, 2)  # SOL_LOCAL, LOCAL_PEERPID
        else:
            pid, user, _ = struct.unpack(
                "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
        if user != os.geteuid():
            raise PermissionError("The other program belongs to another account.")
        peer = _process(pid)
        require_peer(peer)
        return peer

    def _directory(name: str, *, create: bool) -> Path:
        # Keep the Unix socket address short. Never follow a planted directory link.
        shared_root = "/tmp"  # nosec B108
        root = Path(shared_root) / f"beatneat-{os.geteuid()}-{name}"
        if create:
            root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        if info.st_uid != os.geteuid() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
            raise PermissionError("The status folder is not private.")
        return root

    def _read_socket(sock: socket.socket) -> bytes:
        data = bytearray()
        deadline = time.monotonic() + TIMEOUT
        while len(data) <= _LIMIT:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock.settimeout(remaining)
            chunk = sock.recv(_LIMIT + 1 - len(data))
            if not chunk:
                break
            data.extend(chunk)
        return _checked(bytes(data))

    def _exchange(
        name: str, data: bytes, before_send: Callable[[Peer], None] | None
    ) -> tuple[Peer, bytes]:
        address = _directory(name, create=False) / "status"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(TIMEOUT)
            try:
                sock.connect(str(address))
            except ConnectionRefusedError as error:
                # A socket survives a crash. Its listener's lock does not.
                with _claim(address.parent):
                    raise FileNotFoundError from error
            peer = _other_socket(sock)
            if before_send is not None:
                before_send(peer)
            sock.sendall(data)
            sock.shutdown(socket.SHUT_WR)
            return peer, _read_socket(sock)

    @contextlib.contextmanager
    def _claim(root: Path) -> Any:
        descriptor = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(descriptor)

    class _Listener:
        def __init__(self, name: str) -> None:
            root = _directory(name, create=True)
            self._stack = contextlib.ExitStack()
            self.address = root / "status"
            with self._stack as preparing:
                preparing.enter_context(_claim(root))
                try:
                    existing = self.address.lstat()
                except FileNotFoundError:
                    pass
                else:
                    if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.geteuid():
                        raise PermissionError("The local address has changed.")
                    self.address.unlink()
                self.sock = preparing.enter_context(socket.socket(socket.AF_UNIX))
                self.sock.bind(str(self.address))
                self.bound = self.address.lstat()
                self.sock.listen(4)
                self.sock.settimeout(1)
                self._stack = preparing.pop_all()

        def serve_one(self, handler: Handler) -> None:
            connection, _ = self.sock.accept()
            with connection:
                peer = _other_socket(connection)
                response = handler(peer, _read_socket(connection))
                connection.settimeout(TIMEOUT)
                connection.sendall(_checked(response))

        def interrupt(self) -> None:
            with contextlib.suppress(OSError):
                self.sock.shutdown(socket.SHUT_RDWR)

        def close(self) -> None:
            try:
                with contextlib.suppress(OSError):
                    if os.path.samestat(self.address.lstat(), self.bound):
                        self.address.unlink()
            finally:
                self._stack.close()


def exchange(
    name: str, data: bytes, *, before_send: Callable[[Peer], None] | None = None
) -> tuple[Peer, bytes]:
    """Run an optional handoff only after verifying this connection's peer."""
    identity, payload = _name(name), _checked(data)
    try:
        return _exchange(identity, payload, before_send)
    except ValueError as error:
        raise OSError("Invalid local response.") from error


class Channel:
    """Exclusive for the lifetime of the context. A handler never runs on the UI thread."""

    def __init__(self, name: str, handler: Handler | None = None) -> None:
        self._name = _name(name)
        self._handler = handler
        self._closing = threading.Event()
        self._close_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        self._listener = _Listener(self._name)
        if self._handler is not None:
            self._thread = threading.Thread(
                target=self._serve, args=(self._handler,), name="status-local", daemon=True
            )
            self._thread.start()
        return self

    def _serve(self, handler: Handler) -> None:
        try:
            while not self._closing.is_set():
                try:
                    self._listener.serve_one(handler)
                except (OSError, ValueError):
                    continue  # a denied, closed or stalled peer has no effect on the next one
        finally:
            with self._close_lock:
                self._closing.set()
                self._listener.close()

    def __exit__(self, *_exc: object) -> None:
        with self._close_lock:
            if self._closing.is_set():
                return
            self._closing.set()
            if self._thread is None:
                self._listener.close()
            else:
                self._listener.interrupt()
        if self._thread is not None:
            self._thread.join(timeout=TIMEOUT + 0.2)
