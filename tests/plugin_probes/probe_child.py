"""TEST ONLY: a stand-in for the plugin-host child that tries what an escaped plugin would try.

The app starts it exactly as it starts ``plugin_host/child.py``, inside the same sandbox, and it
confines itself with the child's own ``confine``. Instead of running WebAssembly it answers each
``run_batch`` by trying the action its options name and reporting whether the operating system
refused it, as a finding: reading a file outside the allow-list, listing a folder, opening a
socket, starting a process, reaching the parent process, allocating past the memory cap. Others
misbehave on purpose: ``spin`` and ``hang`` never answer, ``crash`` aborts. It never ships.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:  # Windows: beside it in the runtime folder
    import child
    import wire
except ImportError:  # elsewhere: the source tree
    sys.path.insert(0, str(HERE.parents[1] / "src" / "beatneat" / "plugin_host"))
    import child
    import wire


def _write(writer, document):
    wire.write(writer, wire.RESULT, json.dumps(document).encode("utf-8"))


def _blocked(action):
    try:
        action()
    except (OSError, MemoryError) as exc:
        return {"blocked": True, "error": type(exc).__name__}
    return {"blocked": False, "error": None}


def _read_file(options):
    with open(options["path"], "rb") as handle:
        handle.read(1)


def _list_dir(options):
    os.listdir(options["path"])


def _write_file(options):
    with open(options["path"], "wb") as handle:
        handle.write(b"escaped")


def _socket(options):
    import socket

    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        connection.settimeout(3)
        connection.connect(("127.0.0.1", int(options["port"])))
    finally:
        connection.close()


def _spawn(options):
    import subprocess

    subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=10)


def _parent(options):
    parent = int(options["pid"])
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, parent)  # query limited information
        if not handle:
            raise PermissionError(ctypes.get_last_error(), "OpenProcess refused")
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    else:
        os.kill(parent, 0)  # signal 0 only checks that it may be signalled


def _memory(options):
    chunks = []
    for _ in range(int(options["megabytes"]) // 16):
        chunks.append(bytearray(16 * 1024 * 1024))
    del chunks


ACTIONS = {
    "read_file": _read_file,
    "list_dir": _list_dir,
    "write_file": _write_file,
    "socket": _socket,
    "spawn": _spawn,
    "parent": _parent,
    "memory": _memory,
}


def _run_batch(frame, writer):
    options = frame.get("options", {})
    name = options.get("probe")
    if name == "spin":
        while True:
            pass
    if name == "hang":
        time.sleep(3600)
    if name == "crash":
        os.abort()
    if name == "environment":
        findings = [
            {
                "probe": name,
                "names": sorted(os.environ),
                "rayon": os.environ.get("RAYON_NUM_THREADS"),
            }
        ]
    else:
        findings = [{"probe": name, **_blocked(lambda: ACTIONS[name](options))}]
    _write(writer, {"type": "results", "findings": findings})


def main():
    reader = os.fdopen(0, "rb", buffering=0)
    writer = os.fdopen(1, "wb", buffering=0)
    sys.stdout = None
    limits = {wire.CONTROL: wire.MAX_CONTROL_BYTES, wire.COMPONENT: 64 << 20, wire.FRAME: 1 << 20}
    message = wire.read(reader, limits)
    hello = wire.control(message[1], wire.FROM_APP_OPERATIONS)
    layers = child.confine(dict(hello.get("confine", {})))
    wire.write_control(writer, {"op": "confined", "layers": layers})
    while True:
        message = wire.read(reader, limits)
        if message is None:
            return 0
        kind, payload = message
        if kind == wire.COMPONENT:
            continue
        document = wire.control(payload, wire.FROM_APP_OPERATIONS)
        operation = document["op"]
        if operation == "close":
            return 0
        if operation == "open":
            wire.write_control(writer, {"op": "opened"})
        elif operation == "start":
            wire.write_control(writer, {"op": "started"})
        elif operation == "call":
            _kind, frame_bytes = wire.read(reader, limits)
            frame = json.loads(frame_bytes)
            if frame["type"] == "initialize":
                _write(writer, {"type": "ready", "api": "1.0"})
            elif frame["type"] == "run_batch":
                _run_batch(frame, writer)
            elif frame["type"] == "shutdown":
                _write(writer, {"type": "ok"})
            else:
                _write(writer, {"type": "results"})


if __name__ == "__main__":
    raise SystemExit(main())
