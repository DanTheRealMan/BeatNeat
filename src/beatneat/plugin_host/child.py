"""The plugin-host child process: one plugin's engine, inside the operating system's sandbox.

The app starts this file (``application/plugin_process``) with two pipes as its standard input
and output and nothing else: no other handles, a clean environment. Then:

1. it reads ``hello`` (where wasmtime is, and what to confine) and confines itself: on Linux
   ``plugin_host/linux.confine`` (no thread exists yet); on Windows the AppContainer and the
   job are already around it, and on macOS the Seatbelt profile, so it only checks them;
2. it answers ``confined`` with what holds, which the app checks before going on;
3. it serves: ``open`` (the component's bytes follow), ``start`` (a fresh instance), ``call``
   (a frame follows; the plugin's ``host(frame)`` requests go to the app and its answers come
   back) and ``close``. Each ``open``, ``start`` and ``call`` names the seconds left of the
   batch's deadline, and the engine spends no more.

Every control message is read against its operation's schema (``plugin_host/wire``); anything
else ends the child. A failure is reported as ``failed`` with its kind; the app gives its own
words for it. Standard library and wasmtime only, so it imports nothing else from
``beatneat``.
"""

from __future__ import annotations

import ctypes
import importlib
import os
import sys
import threading
from pathlib import Path
from typing import IO, Any, Final

_HERE = Path(__file__).resolve().parent
if __package__:
    from beatneat.plugin_host import engine, wire
else:  # run as a file inside the sandbox
    sys.path.insert(0, str(_HERE))
    import engine  # type: ignore[no-redef,import-not-found]
    import wire  # type: ignore[no-redef,import-not-found]

FROM_APP: Final = {
    wire.CONTROL: wire.MAX_CONTROL_BYTES,
    wire.COMPONENT: 64 * 1024 * 1024,
    wire.FRAME: engine.MAX_FRAME_BYTES,
    wire.ANSWER: 7 * 1024 * 1024,
}
_REFUSED_OVERSIZED: Final = '{"type":"refused","reason":"A frame is larger than 1 MiB."}'


class Stopped(Exception):
    """The app closed the pipe or broke the protocol: the child exits."""


def windows_layers() -> dict[str, Any]:
    """What holds around this process on Windows: an AppContainer token and a job."""

    kernel32: Any = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32: Any = ctypes.WinDLL("advapi32", use_last_error=True)
    token = ctypes.c_void_p()
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    if not advapi32.OpenProcessToken(
        ctypes.c_void_p(kernel32.GetCurrentProcess()), 0x0008, ctypes.byref(token)
    ):
        return {"platform": "win32", "appcontainer": False, "job": False}
    is_app_container = ctypes.c_uint32(0)
    returned = ctypes.c_uint32(0)
    # TokenIsAppContainer = 29
    advapi32.GetTokenInformation(
        token, 29, ctypes.byref(is_app_container), 4, ctypes.byref(returned)
    )
    kernel32.CloseHandle(token)
    in_job = ctypes.c_int(0)
    kernel32.IsProcessInJob(
        ctypes.c_void_p(kernel32.GetCurrentProcess()), None, ctypes.byref(in_job)
    )
    return {
        "platform": "win32",
        "appcontainer": bool(is_app_container.value),
        "job": bool(in_job.value),
    }


def macos_layers() -> dict[str, Any]:
    """Whether the Seatbelt profile holds around this process on macOS."""

    try:
        system: Any = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        sandboxed = int(system.sandbox_check(os.getpid(), None, 0)) == 1
    except (OSError, AttributeError):
        sandboxed = False
    return {"platform": "darwin", "seatbelt": sandboxed}


def confine(config: dict[str, Any]) -> dict[str, Any]:
    """Confine this process as ``config`` asks; what holds."""

    if threading.active_count() != 1:
        raise RuntimeError("The plugin host started a thread before it was confined.")
    platform: str = str(sys.platform)
    if platform == "win32":
        return windows_layers()
    if platform == "darwin":
        layers = macos_layers()
        nice = int(config.get("nice", 0))
        if nice:
            posix: Any = os
            posix.nice(nice)
        layers["nice"] = nice
        return layers
    if config.get("platform") == "linux":
        linux = importlib.import_module(f"{__package__}.linux" if __package__ else "linux")
        confined: dict[str, Any] = linux.confine(config)
        return confined
    return {"platform": sys.platform}


class Child:
    """The serving loop on the two pipes."""

    def __init__(self, reader: IO[bytes], writer: IO[bytes]) -> None:
        self._reader = reader
        self._writer = writer
        self._engine: Any = None

    def _read(self) -> tuple[int, bytes]:
        try:
            message = wire.read(self._reader, FROM_APP)
        except wire.WireError as exc:
            raise Stopped from exc
        if message is None:
            raise Stopped
        return message

    def _failed(self, kind: str, reason: str) -> None:
        wire.write_control(self._writer, {"op": "failed", "kind": kind, "reason": reason})

    def _host(self, frame: str) -> str:
        """The plugin's ``host(frame)``: the app answers."""

        data = frame.encode("utf-8", "surrogatepass")
        if len(data) > engine.MAX_FRAME_BYTES:
            wire.write_control(self._writer, {"op": "oversized_request"})
            return _REFUSED_OVERSIZED
        wire.write(self._writer, wire.REQUEST, data)
        kind, payload = self._read()
        if kind != wire.ANSWER:
            raise Stopped
        return wire.text(payload)

    def hello(self, wasmtime_paths: list[str]) -> None:
        for path in wasmtime_paths:
            if path not in sys.path:
                sys.path.append(path)

    def control(self) -> dict[str, Any]:
        """The next message: a control message of an operation the app may send, in its
        operation's exact shape. Anything else stops the child."""

        kind, payload = self._read()
        if kind != wire.CONTROL:
            raise Stopped
        try:
            return wire.control(payload, wire.FROM_APP_OPERATIONS)
        except wire.WireError as exc:
            raise Stopped from exc

    def serve(self) -> None:
        wasmtime = engine.load_wasmtime()
        while True:
            document = self.control()
            operation = document["op"]
            if operation == "close":
                return
            if operation == "open":
                self._open(wasmtime, document)
            elif operation == "start":
                self._start(float(document["seconds"]))
            elif operation == "call":
                self._call(document)
            else:
                raise Stopped

    def _open(self, wasmtime: Any, document: dict[str, Any]) -> None:
        kind, component = self._read()
        if kind != wire.COMPONENT:
            raise Stopped
        if wasmtime is None:
            self._failed("start", engine.NOT_STARTED)
            return
        try:
            self._engine = engine.Engine(
                wasmtime,
                component,
                batch_seconds=float(document["batch_seconds"]),
                memory_mb=int(document["memory_mb"]),
                host=self._host,
                seconds=float(document["seconds"]),
            )
        except engine.EngineFailure as failure:
            self._failed(failure.kind, failure.reason)
            return
        wire.write_control(self._writer, {"op": "opened"})

    def _start(self, seconds: float) -> None:
        if self._engine is None:
            self._failed("start", engine.NOT_STARTED)
            return
        try:
            self._engine.start(seconds)
        except engine.EngineFailure as failure:
            self._failed(failure.kind, failure.reason)
            return
        wire.write_control(self._writer, {"op": "started"})

    def _call(self, document: dict[str, Any]) -> None:
        kind, payload = self._read()
        if kind != wire.FRAME:
            raise Stopped
        if self._engine is None:
            self._failed("start", engine.NOT_STARTED)
            return
        try:
            answer = self._engine.call(wire.text(payload), float(document["seconds"]))
        except engine.EngineFailure as failure:
            self._failed(failure.kind, failure.reason)
            return
        except MemoryError:
            self._engine.broken = True
            self._failed("memory", engine.memory_reason(self._engine.memory_mb))
            return
        data = answer.encode("utf-8", "surrogatepass")
        if len(data) > engine.MAX_FRAME_BYTES:
            self._engine.broken = True
            self._failed("protocol", engine.OVERSIZED)
            return
        wire.write(self._writer, wire.RESULT, data)


def main() -> int:
    reader = os.fdopen(0, "rb", buffering=0)
    writer = os.fdopen(1, "wb", buffering=0)
    # Nothing else may write to the pipe.
    sys.stdout = None
    child = Child(reader, writer)
    try:
        document = child.control()
        if document["op"] != "hello":
            return 2
        child.hello([str(path) for path in document["paths"]])
        try:
            layers = confine(dict(document["confine"]))
        except Exception as exc:
            wire.write_control(writer, {"op": "unconfined", "reason": type(exc).__name__})
            return 3
        wire.write_control(writer, {"op": "confined", "layers": layers})
        child.serve()
    except Stopped:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
