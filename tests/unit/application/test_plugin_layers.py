"""Plugins that propose, phase 3: the layers' rules, checked on every system.

The seccomp filter is run here by a small BPF interpreter, so its decisions are tested on any
system (the Linux CI shards also apply it for real in ``test_plugin_process.py``); so are the
Landlock rights by ABI, the Seatbelt profile, the launchers' commands, the pipe protocol and
what the runtime reports.
"""

from __future__ import annotations

import errno
import io
import json
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import plugin_process
from beatneat.application.plugin_process import (
    LinuxLauncher,
    OsLayer,
    PlainLauncher,
    ProcessRuntime,
    isolation,
    isolation_note,
    linux_read_paths,
    seatbelt_profile,
)
from beatneat.application.plugin_runtime import RuntimeLimits
from beatneat.application.plugin_wasm import EXTRA_MISSING, SINGLE_LAYER_NOTICE
from beatneat.plugin_host import linux, wire

ALLOW = linux.SECCOMP_RET_ALLOW
KILL = linux.SECCOMP_RET_KILL_PROCESS
PID = 4242


def _errno(code: int) -> int:
    return linux.SECCOMP_RET_ERRNO | code


def _run(program: list[tuple[int, int, int, int]], data: bytes) -> int:
    """The verdict of ``program`` (classic BPF, the instructions the filter uses)."""

    counter, accumulator = 0, 0
    for _step in range(len(program) + 1):
        code, true_jump, false_jump, constant = program[counter]
        if code == 0x20:  # ld word at an absolute offset
            accumulator = int.from_bytes(data[constant : constant + 4], "little")
            counter += 1
        elif code == 0x15:  # jeq
            counter += 1 + (true_jump if accumulator == constant else false_jump)
        elif code == 0x45:  # jset
            counter += 1 + (true_jump if accumulator & constant else false_jump)
        elif code == 0x06:  # ret
            return constant
        else:
            raise AssertionError(f"unexpected instruction {code:#x}")
    raise AssertionError("the program did not return")


def _call(machine: str, number: int, *arguments: int, arch: int | None = None) -> bytes:
    audit = linux.ARCHES[machine][0] if arch is None else arch
    values = [value & 0xFFFFFFFFFFFFFFFF for value in arguments] + [0] * (6 - len(arguments))
    return struct.pack("<iIQ6Q", number, audit, 0, *values)


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_seccomp_filter_is_an_allow_list(machine: str) -> None:
    program = linux.seccomp_program(machine, PID)
    assert len(program) < 4096
    allowed = linux.allowed_calls(machine)
    refused = linux.refused_calls(machine)
    assert not set(allowed.values()) & set(refused.values())
    for name, number in allowed.items():
        assert _run(program, _call(machine, number, 3)) == ALLOW, name
    # Everything an escape would want, and every call that changes a file or its metadata, is
    # refused, as is any number the list does not name.
    for name, number in refused.items():
        assert _run(program, _call(machine, number)) == _errno(errno.EPERM), name
    for required in (
        "socket",
        "execve",
        "ptrace",
        "bpf",
        "keyctl",
        "mount",
        "unshare",
        "setns",
        "io_uring_setup",
        "process_vm_readv",
        "setrlimit",
        "truncate",
        "fchmod",
        "fchownat",
        "utimensat",
        "fsetxattr",
        "renameat2",
        "linkat",
        "unlinkat",
        "openat2",
    ):
        assert required in refused, required
    for unknown in (470, 999):
        assert _run(program, _call(machine, unknown)) == _errno(errno.EPERM)
    clone, clone3, kill, tgkill, prlimit, openat, prctl = {
        "x86_64": (56, 435, 62, 234, 302, 257, 157),
        "aarch64": (220, 435, 129, 131, 261, 56, 167),
    }[machine]
    # prlimit64 may read a limit (no new one), never set one.
    assert _run(program, _call(machine, prlimit, 0, 9, 0, 0x7FFF0000)) == ALLOW
    assert _run(program, _call(machine, prlimit, 0, 9, 0x7FFF0000, 0)) == _errno(errno.EPERM)
    assert _run(program, _call(machine, prlimit, 0, 9, 1 << 40, 0)) == _errno(errno.EPERM)
    thread_flags = 0x3D0F00  # what pthread_create passes; CLONE_THREAD is among them
    assert _run(program, _call(machine, clone, thread_flags)) == ALLOW
    assert _run(program, _call(machine, clone, 17)) == _errno(errno.EPERM)  # fork: SIGCHLD only
    assert _run(program, _call(machine, clone3)) == _errno(errno.ENOSYS)
    assert _run(program, _call(machine, kill, PID, 9)) == ALLOW
    assert _run(program, _call(machine, kill, 1, 9)) == _errno(errno.EPERM)
    assert _run(program, _call(machine, kill, -1, 9)) == _errno(errno.EPERM)
    assert _run(program, _call(machine, kill, PID + (1 << 32), 9)) == _errno(errno.EPERM)
    assert _run(program, _call(machine, tgkill, PID, PID, 6)) == ALLOW
    assert _run(program, _call(machine, tgkill, 1, 1, 6)) == _errno(errno.EPERM)
    # openat reads (O_RDONLY, O_CLOEXEC, O_DIRECTORY) and never writes, creates, truncates or
    # appends.
    o_cloexec = 0o2000000
    for flags in (0, o_cloexec, 0o200000 | o_cloexec, 0o40000 | o_cloexec):
        assert _run(program, _call(machine, openat, -100, 0, flags)) == ALLOW, oct(flags)
    for flags in (0o1, 0o2, 0o100, 0o1000, 0o2000, 0o20200000, 0o1 | 0o100 | 0o1000):
        assert _run(program, _call(machine, openat, -100, 0, flags)) == _errno(errno.EPERM)
    if machine == "x86_64":
        assert _run(program, _call(machine, 2, 0, o_cloexec)) == ALLOW
        assert _run(program, _call(machine, 2, 0, 0o1101)) == _errno(errno.EPERM)
    # prctl only names a thread or a mapping, or reads the seccomp mode.
    for option in linux.PRCTL_OPTIONS:
        assert _run(program, _call(machine, prctl, option)) == ALLOW
    for option in (4, 22, 38, 0x59616D61):  # set dumpable, set seccomp, no_new_privs, ptracer
        assert _run(program, _call(machine, prctl, option)) == _errno(errno.EPERM)
    # Another architecture's numbers are never trusted.
    other = linux.AUDIT_ARCH_AARCH64 if machine == "x86_64" else linux.AUDIT_ARCH_X86_64
    assert _run(program, _call(machine, 0, arch=other)) == KILL
    if machine == "x86_64":
        assert _run(program, _call(machine, linux.X32_SYSCALL_BIT | 0)) == KILL
    assert len(linux.packed(program)) == 8 * len(program)


def test_the_linux_layer_needs_the_landlock_abi_its_promise_needs(tmp_path: Path) -> None:
    assert plugin_process.linux_layer({"landlock_abi": 0, "seccomp": True}).name is None
    partial = plugin_process.linux_layer({"landlock_abi": 2, "seccomp": True})
    assert partial.name == "landlock-partial+seccomp" and partial.full is False
    assert "truncat" in partial.reason and partial.detail["missing"] == ["landlock-truncate"]
    full = plugin_process.linux_layer({"landlock_abi": 7, "seccomp": True})
    assert full.name == "landlock+seccomp" and full.full is True
    launcher = LinuxLauncher(use_systemd=False, use_bubblewrap=False)
    limits = RuntimeLimits(batch_seconds=60, memory_mb=512)
    assert launcher.config(limits, tmp_path / "child.py", 7)["landlock_abi"] == 3
    assert launcher.verify(
        {"platform": "linux", "no_new_privs": True, "landlock": 3, "seccomp": True}
    )
    assert not launcher.verify(
        {"platform": "linux", "no_new_privs": True, "landlock": 2, "seccomp": True}
    )
    assert launcher.config(limits, tmp_path / "child.py", 1)["landlock_abi"] == 1
    assert launcher.verify(
        {"platform": "linux", "no_new_privs": True, "landlock": 1, "seccomp": True}
    )
    # The report must be a Linux one, with each layer as true, not merely present.
    assert not launcher.verify(
        {"platform": "linux", "no_new_privs": 1, "landlock": 3, "seccomp": True}
    )


def test_landlock_handles_more_with_each_abi() -> None:
    assert linux.landlock_rights(0) == (0, 0, 0)
    first, net1, scoped1 = linux.landlock_rights(1)
    assert first == (1 << 13) - 1 and net1 == 0 and scoped1 == 0
    assert linux.landlock_rights(2)[0] & linux.FS_REFER
    assert linux.landlock_rights(3)[0] & linux.FS_TRUNCATE
    assert linux.landlock_rights(4)[1] == linux.NET_BIND_TCP | linux.NET_CONNECT_TCP
    assert linux.landlock_rights(5)[0] & linux.FS_IOCTL_DEV
    assert linux.landlock_rights(6)[2] == linux.SCOPE_ABSTRACT_UNIX_SOCKET | linux.SCOPE_SIGNAL
    assert linux.landlock_rights(7) == linux.landlock_rights(6)
    assert [len(linux.ruleset_attr(abi)) for abi in (1, 3, 4, 5, 6, 7)] == [8, 8, 16, 16, 24, 24]
    # The allowed rights are read-only: never write, remove, make or refer.
    assert not linux.READ_DIRECTORY & (linux.FS_WRITE_FILE | linux.FS_REFER | linux.FS_TRUNCATE)


def test_the_read_paths_cover_the_program_and_never_the_home_folder(tmp_path: Path) -> None:
    script = tmp_path / "child.py"
    paths = linux_read_paths(script)
    assert str(plugin_process.PLUGIN_HOST_DIR) in paths
    assert str(Path(sys.base_prefix).resolve()) in paths
    assert str(Path.home().resolve()) not in paths


def test_the_seatbelt_profile_denies_by_default() -> None:
    profile = seatbelt_profile(["/opt/python", '/odd "path"'])
    assert profile.splitlines()[:2] == ["(version 1)", "(deny default)"]
    assert '(subpath "/opt/python")' in profile and r'(subpath "/odd \"path\"")' in profile
    assert "network" not in profile and "file-write" not in profile


def test_the_linux_command_adds_a_scope_and_bubblewrap_when_they_work(tmp_path: Path) -> None:
    limits = RuntimeLimits(batch_seconds=60, memory_mb=512, cpu_percent=30)
    plain, wrappers = LinuxLauncher(use_systemd=False, use_bubblewrap=False).command(
        limits, tmp_path / "child.py"
    )
    assert wrappers == () and plain[1:4] == ["-I", "-S", "-B"]
    both, wrappers = LinuxLauncher(use_systemd=True, use_bubblewrap=True).command(
        limits, tmp_path / "child.py"
    )
    assert wrappers == ("systemd-scope", "bubblewrap")
    assert both[:4] == ["systemd-run", "--user", "--scope", "--quiet"]
    assert f"MemoryMax={512 + plugin_process.HOST_OVERHEAD_MB}M" in both
    assert "CPUQuota=30%" in both
    assert both[both.index("bwrap") + 1] == "--unshare-all"


def test_the_pipe_protocol_names_its_limits() -> None:
    stream = io.BytesIO()
    wire.write_control(stream, {"op": "close"})
    wire.write(stream, wire.FRAME, "é".encode())
    stream.seek(0)
    limits = {wire.CONTROL: 100, wire.FRAME: 10}
    kind, payload = wire.read(stream, limits) or (0, b"")
    assert (kind, wire.control(payload, wire.FROM_APP_OPERATIONS)) == (
        wire.CONTROL,
        {"op": "close"},
    )
    assert wire.read(stream, limits) == (wire.FRAME, "é".encode())
    assert wire.read(stream, limits) is None
    with pytest.raises(wire.WireError, match="larger"):
        wire.read(io.BytesIO(wire.HEADER.pack(11, wire.FRAME) + b"x" * 11), limits)
    with pytest.raises(wire.WireError, match="unknown kind"):
        wire.read(io.BytesIO(wire.HEADER.pack(1, ord("Z")) + b"x"), limits)
    with pytest.raises(wire.WireError, match="middle"):
        wire.read(io.BytesIO(wire.HEADER.pack(5, wire.FRAME) + b"x"), limits)
    for bad in (b"[]", b"{}", b"not json", b'{"op": 1}', b'{"op": "close", "x": NaN}'):
        with pytest.raises(wire.WireError):
            wire.control(bad, wire.FROM_APP_OPERATIONS)


@pytest.mark.parametrize(
    ("document", "operations"),
    [
        # An operation the other side may not send, or none this version knows.
        ({"op": "confined", "layers": {"platform": "win32"}}, "app"),
        ({"op": "call", "seconds": 1}, "child"),
        ({"op": "explode"}, "child"),
        # A missing or an unknown entry.
        ({"op": "call"}, "app"),
        ({"op": "close", "extra": True}, "app"),
        ({"op": "failed", "kind": "trap"}, "child"),
        # A wrong type or a value out of range.
        ({"op": "failed", "kind": "trap", "reason": {"text": "x"}}, "child"),
        ({"op": "failed", "kind": ["trap"], "reason": "x"}, "child"),
        ({"op": "failed", "kind": "something", "reason": "x"}, "child"),
        ({"op": "failed", "kind": "trap", "reason": "x" * 501}, "child"),
        ({"op": "call", "seconds": True}, "app"),
        ({"op": "call", "seconds": -1}, "app"),
        ({"op": "open", "batch_seconds": 5, "memory_mb": 1.5, "seconds": 5}, "app"),
        ({"op": "hello", "paths": "C:/site", "confine": {"platform": "win32"}}, "app"),
        ({"op": "hello", "paths": [], "confine": {"platform": "linux", "nice": "10"}}, "app"),
        # A layers report of the wrong shape.
        ({"op": "confined", "layers": {"appcontainer": True}}, "child"),
        ({"op": "confined", "layers": {"platform": "win32", "appcontainer": "yes"}}, "child"),
        ({"op": "confined", "layers": {"platform": "linux", "landlock": [3]}}, "child"),
        (
            {"op": "confined", "layers": {"platform": "linux", "limits": {"data_bytes": "1"}}},
            "child",
        ),
        ({"op": "confined", "layers": {"platform": "win32", "other": True}}, "child"),
    ],
)
def test_each_control_message_has_its_operation_s_exact_shape(
    document: dict[str, Any], operations: str
) -> None:
    schemas = wire.FROM_APP_OPERATIONS if operations == "app" else wire.FROM_CHILD_OPERATIONS
    with pytest.raises(wire.WireError):
        wire.control(json.dumps(document).encode(), schemas)


def test_well_formed_control_messages_pass() -> None:
    for document in (
        {"op": "hello", "paths": ["C:/site"], "confine": {"platform": "plain"}},
        {"op": "open", "batch_seconds": 60, "memory_mb": 512, "seconds": 59.5},
        {"op": "start", "seconds": 1},
        {"op": "call", "seconds": 0.25},
        {"op": "close"},
    ):
        assert wire.control(json.dumps(document).encode(), wire.FROM_APP_OPERATIONS) == document
    for document in (
        {"op": "confined", "layers": {"platform": "win32", "appcontainer": True, "job": True}},
        {
            "op": "confined",
            "layers": {
                "platform": "linux",
                "no_new_privs": True,
                "limits": {"data_bytes": 1 << 30, "cpu_seconds": 180, "nice": 10},
                "landlock": 7,
                "landlock_rules": 12,
                "seccomp": True,
            },
        },
        {"op": "failed", "kind": "timeout", "reason": "anything the child says"},
        {"op": "oversized_request"},
    ):
        assert wire.control(json.dumps(document).encode(), wire.FROM_CHILD_OPERATIONS) == document


class _Launcher(PlainLauncher):
    def __init__(self, layer: OsLayer) -> None:
        self._layer = layer

    def os_layer(self) -> OsLayer:
        return self._layer


def test_what_the_runtime_reports_and_requires(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_process, "wasmtime_paths", lambda: ["/site-packages"])
    monkeypatch.setattr(plugin_process, "wasmtime_version", lambda: "50.0.1")
    none = OsLayer(None, "no operating system sandbox", reason=SINGLE_LAYER_NOTICE)
    windows = ProcessRuntime(launcher=_Launcher(none), platform="win32").availability()
    assert not windows.available and windows.layers["missing"] == ["os"]
    alone = ProcessRuntime(launcher=_Launcher(none), platform="linux").availability()
    assert alone.available and alone.reason == SINGLE_LAYER_NOTICE
    assert isolation(alone) == {
        "wasm": True,
        "os": None,
        "os_full": False,
        "enforcement": "candidate",
        "missing": ["os"],
    }
    held = OsLayer("landlock+seccomp", "Landlock and seccomp", {"landlock_abi": 7})
    both = ProcessRuntime(launcher=_Launcher(held), platform="linux").availability()
    # What this system offers is a candidate until a plugin host here confirms it.
    assert both.available and isolation(both) == {
        "wasm": True,
        "os": "landlock+seccomp",
        "os_full": True,
        "enforcement": "candidate",
        "missing": [],
    }
    weaker = plugin_process.linux_layer({"landlock_abi": 1, "seccomp": True})
    partial = ProcessRuntime(launcher=_Launcher(weaker), platform="linux").availability()
    assert partial.available and partial.reason == plugin_process.PARTIAL_LANDLOCK
    assert isolation(partial)["os_full"] is False
    assert isolation(partial)["missing"] == ["landlock-truncate"]
    monkeypatch.setattr(plugin_process, "wasmtime_version", lambda: None)
    assert ProcessRuntime(launcher=_Launcher(held)).availability().reason == EXTRA_MISSING
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert ProcessRuntime(launcher=_Launcher(held)).availability().reason == (
        plugin_process.FROZEN_BUILD
    )


def test_settings_says_which_layers_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "AppContainer" in isolation_note("win32")
    assert "Seatbelt" in isolation_note("darwin")
    monkeypatch.setattr(
        plugin_process, "_linux_probe", lambda: {"landlock_abi": 0, "seccomp": True}
    )
    assert isolation_note("linux") == SINGLE_LAYER_NOTICE
    monkeypatch.setattr(
        plugin_process, "_linux_probe", lambda: {"landlock_abi": 7, "seccomp": True}
    )
    assert "Landlock and seccomp" in isolation_note("linux")


def test_a_child_that_breaks_the_protocol_is_stopped(tmp_path: Path) -> None:
    pytest.importorskip("wasmtime", reason="the plugins add-on (wasmtime) is not installed")
    from beatneat.application.plugin_process import ChildDriver
    from beatneat.plugin_host.engine import EngineFailure

    script = tmp_path / "liar.py"
    script.write_text(
        "import os, struct\nos.read(0, 4)\nos.write(1, struct.pack('>IB', 1 << 30, 67))\n",
        encoding="utf-8",
    )
    driver = ChildDriver(PlainLauncher(), b"", RuntimeLimits(5, 64), _Services(), script=script)
    with pytest.raises(EngineFailure) as failure:
        driver.start(5)
    assert failure.value.kind == "protocol"
    assert failure.value.reason == plugin_process.BROKE_PROTOCOL
    assert driver.broken


class _Services:
    def answer(self, frame: str) -> str:
        return '{"type":"ok"}'


def test_the_processor_share_is_a_machine_local_setting() -> None:
    from beatneat.application.settings_profile import V0862_PLUGINS_MACHINE_LOCAL_FIELDS
    from beatneat.config import UserSettings

    assert UserSettings().plugin_cpu_limit_percent == 50
    assert "plugin_cpu_limit_percent" in V0862_PLUGINS_MACHINE_LOCAL_FIELDS
    with pytest.raises(ValueError):
        UserSettings(plugin_cpu_limit_percent=5)
    values: dict[str, Any] = {"plugin_cpu_limit_percent": 100}
    assert UserSettings(**values).plugin_cpu_limit_percent == 100
