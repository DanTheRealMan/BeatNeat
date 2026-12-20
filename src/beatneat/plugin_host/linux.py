"""The Linux layer, applied by the plugin-host child to itself before any thread starts.

In order, through ctypes and the standard library (no dependency):

1. ``no_new_privs``, so nothing the child runs can gain privileges;
2. resource limits: ``RLIMIT_DATA`` (the memory cap plus the host's own overhead; WebAssembly's
   address-space reservations are not counted), ``RLIMIT_CPU`` (the app raises the soft limit
   before each call), no core files, and a lower priority;
3. Landlock, by ABI: read-only access beneath the program's folders and the system libraries,
   nothing else (file rights from ABI 1, refer from 2, truncate from 3, TCP bind and connect
   refused from 4, device ioctls from 5, abstract Unix sockets and signals scoped from 6). The
   app asks for the ABI its promise needs (:data:`FULL_LANDLOCK_ABI`, 3: before it Landlock does
   not control truncation) and the child refuses to start below the ABI it was asked for;
4. a seccomp filter that is an **allow-list** (:data:`ALLOWED_CALLS`, reviewed call by call):
   only what Python and wasmtime need to run a component on file descriptors they already hold
   passes. Everything else is refused with ``EPERM``: sockets, new programs and processes,
   ``ptrace``, the keyring, mounts, namespaces, ``io_uring``, ``bpf``, and every call that
   changes a file or its metadata (writes by path, truncation by path, ``chmod``, ``chown``,
   times, extended attributes, links, renames), which Landlock alone does not fully control.
   Some allowed calls are checked further: ``openat`` and ``open`` only without a flag that
   writes, creates, truncates or appends; ``clone`` only for threads (``clone3`` answers
   ``ENOSYS`` so threads fall back to ``clone``); ``kill`` and ``tgkill`` only this process;
   ``prlimit64`` only to read a limit; ``prctl`` only to name a thread or a mapping or read the
   seccomp mode. Calls of another architecture (and x32) kill the process.

:func:`seccomp_program` and :func:`landlock_rights` are pure, so they are tested on every
system; :func:`confine` runs only on Linux (the Linux CI shards run it for real).
"""

from __future__ import annotations

import ctypes
import errno
import importlib
import os
import struct
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

# -- Landlock ---------------------------------------------------------------------------------

LANDLOCK_CREATE_RULESET: Final = 444
LANDLOCK_ADD_RULE: Final = 445
LANDLOCK_RESTRICT_SELF: Final = 446
LANDLOCK_CREATE_RULESET_VERSION: Final = 1
LANDLOCK_RULE_PATH_BENEATH: Final = 1

FS_EXECUTE: Final = 1 << 0
FS_WRITE_FILE: Final = 1 << 1
FS_READ_FILE: Final = 1 << 2
FS_READ_DIR: Final = 1 << 3
FS_REFER: Final = 1 << 13
FS_TRUNCATE: Final = 1 << 14
FS_IOCTL_DEV: Final = 1 << 15
NET_BIND_TCP: Final = 1 << 0
NET_CONNECT_TCP: Final = 1 << 1
SCOPE_ABSTRACT_UNIX_SOCKET: Final = 1 << 0
SCOPE_SIGNAL: Final = 1 << 1
# The Landlock ABI the full promise (read-only, nothing else) needs: ABI 3 adds truncation.
FULL_LANDLOCK_ABI: Final = 3

# The POSIX-only calls, through ``Any`` (the type checker reads this tree as Windows).
_POSIX: Any = os
_O_PATH: Final[int] = getattr(os, "O_PATH", 0)
_O_CLOEXEC: Final[int] = getattr(os, "O_CLOEXEC", 0)
READ_DIRECTORY: Final = FS_READ_FILE | FS_READ_DIR | FS_EXECUTE
READ_FILE: Final = FS_READ_FILE | FS_EXECUTE


def landlock_rights(abi: int) -> tuple[int, int, int]:
    """What a ruleset of ``abi`` handles: (file rights, network rights, scopes)."""

    if abi < 1:
        return 0, 0, 0
    fs = (1 << 13) - 1
    if abi >= 2:
        fs |= FS_REFER
    if abi >= 3:
        fs |= FS_TRUNCATE
    if abi >= 5:
        fs |= FS_IOCTL_DEV
    net = NET_BIND_TCP | NET_CONNECT_TCP if abi >= 4 else 0
    scoped = SCOPE_ABSTRACT_UNIX_SOCKET | SCOPE_SIGNAL if abi >= 6 else 0
    return fs, net, scoped


def ruleset_attr(abi: int) -> bytes:
    """``struct landlock_ruleset_attr`` at the size ``abi`` reads."""

    fs, net, scoped = landlock_rights(abi)
    if abi >= 6:
        return struct.pack("=QQQ", fs, net, scoped)
    if abi >= 4:
        return struct.pack("=QQ", fs, net)
    return struct.pack("=Q", fs)


# -- seccomp ----------------------------------------------------------------------------------

AUDIT_ARCH_X86_64: Final = 0xC000003E
AUDIT_ARCH_AARCH64: Final = 0xC00000B7
X32_SYSCALL_BIT: Final = 0x40000000
CLONE_THREAD: Final = 0x00010000
SECCOMP_RET_KILL_PROCESS: Final = 0x80000000
SECCOMP_RET_ERRNO: Final = 0x00050000
SECCOMP_RET_ALLOW: Final = 0x7FFF0000
PR_SET_NO_NEW_PRIVS: Final = 38
PR_SET_SECCOMP: Final = 22
PR_GET_SECCOMP: Final = 21
SECCOMP_MODE_FILTER: Final = 2

_LD_W_ABS: Final = 0x20
_JEQ_K: Final = 0x15
_JSET_K: Final = 0x45
_RET_K: Final = 0x06
_NR: Final = 0
_ARCH: Final = 4
_ARGS: Final = 16

# The calls the filter allows, by name: (x86_64 number, aarch64 number), ``None`` where the
# architecture has no such call. Reviewed for CPython 3.12 and wasmtime running a component on
# descriptors the process already holds; nothing here creates, changes or removes a file.
ALLOWED_CALLS: Final[dict[str, tuple[int | None, int | None]]] = {
    # reading and writing descriptors already open (the two pipes, the program's files)
    "read": (0, 63),
    "write": (1, 64),
    "readv": (19, 65),
    "writev": (20, 66),
    "pread64": (17, 67),
    "preadv": (295, 69),
    "preadv2": (327, 286),
    "lseek": (8, 62),
    "close": (3, 57),
    "close_range": (436, 436),
    "fcntl": (72, 25),
    "dup": (32, 23),
    "dup2": (33, None),
    "dup3": (292, 24),
    "ioctl": (16, 29),
    "fadvise64": (221, 223),
    # looking at files (Landlock decides what may be opened at all)
    "fstat": (5, 80),
    "stat": (4, None),
    "lstat": (6, None),
    "newfstatat": (262, 79),
    "statx": (332, 291),
    "statfs": (137, 43),
    "fstatfs": (138, 44),
    "access": (21, None),
    "faccessat": (269, 48),
    "faccessat2": (439, 439),
    "readlink": (89, None),
    "readlinkat": (267, 78),
    "getdents64": (217, 61),
    "getcwd": (79, 17),
    # memory, compiled code and its images
    "mmap": (9, 222),
    "munmap": (11, 215),
    "mprotect": (10, 226),
    "mremap": (25, 216),
    "madvise": (28, 233),
    "mincore": (27, 232),
    "brk": (12, 214),
    "membarrier": (324, 283),
    "memfd_create": (319, 279),
    "ftruncate": (77, 46),
    # threads, waiting and time
    "futex": (202, 98),
    "futex_waitv": (449, 449),
    "set_robust_list": (273, 99),
    "get_robust_list": (274, 100),
    "rseq": (334, 293),
    "set_tid_address": (218, 96),
    "gettid": (186, 178),
    "sched_yield": (24, 124),
    "sched_getaffinity": (204, 123),
    "nanosleep": (35, 101),
    "clock_nanosleep": (230, 115),
    "clock_gettime": (228, 113),
    "clock_getres": (229, 114),
    "gettimeofday": (96, 169),
    "exit": (60, 93),
    "exit_group": (231, 94),
    "restart_syscall": (219, 128),
    # an event loop on its own descriptors (wasmtime's WASI implementation)
    "epoll_create1": (291, 20),
    "epoll_ctl": (233, 21),
    "epoll_wait": (232, None),
    "epoll_pwait": (281, 22),
    "epoll_pwait2": (441, 441),
    "eventfd2": (290, 19),
    "pipe2": (293, 59),
    "poll": (7, None),
    "ppoll": (271, 73),
    # signals within the process
    "rt_sigaction": (13, 134),
    "rt_sigprocmask": (14, 135),
    "rt_sigreturn": (15, 139),
    "sigaltstack": (131, 132),
    # what the process may learn about itself
    "getpid": (39, 172),
    "getppid": (110, 173),
    "getuid": (102, 174),
    "geteuid": (107, 175),
    "getgid": (104, 176),
    "getegid": (108, 177),
    "getrlimit": (97, 163),
    "getrusage": (98, 165),
    "getpriority": (140, 141),
    "getcpu": (309, 168),
    "getrandom": (318, 278),
    "uname": (63, 160),
    "sysinfo": (99, 179),
    "times": (100, 153),
    "arch_prctl": (158, None),
}
# The calls checked further (their arguments), not in ALLOWED_CALLS.
_OPENAT: Final = (257, 56)
_OPEN: Final = (2, None)
_CLONE: Final = (56, 220)
_CLONE3: Final = (435, 435)
_KILL: Final = (62, 129)
_TGKILL: Final = (234, 131)
# prlimit64 reads a limit when its new limit (the third argument) is NULL; it may not set one.
_PRLIMIT64: Final = (302, 261)
_PRCTL: Final = (157, 167)
# prctl options a thread may use: PR_SET_NAME, PR_GET_NAME, PR_GET_SECCOMP, PR_SET_VMA.
PRCTL_OPTIONS: Final = (15, 16, 21, 0x53564D41)
# An open that writes, creates, truncates, appends or makes a temporary file is refused:
# O_WRONLY, O_RDWR, O_CREAT, O_TRUNC, O_APPEND and __O_TMPFILE (the same on both machines).
OPEN_WRITE_FLAGS: Final = 0o1 | 0o2 | 0o100 | 0o1000 | 0o2000 | 0o20000000
# Calls an escape would want, for the record and the tests: every one is outside the allow-list
# (x86_64, aarch64).
REFUSED_CALLS: Final[dict[str, tuple[int | None, int | None]]] = {
    "socket": (41, 198),
    "socketpair": (53, 199),
    "connect": (42, 203),
    "execve": (59, 221),
    "execveat": (322, 281),
    "fork": (57, None),
    "vfork": (58, None),
    "ptrace": (101, 117),
    "process_vm_readv": (310, 270),
    "process_vm_writev": (311, 271),
    "tkill": (200, 130),
    "rt_sigqueueinfo": (129, 138),
    "rt_tgsigqueueinfo": (297, 240),
    "pidfd_send_signal": (424, 424),
    "pidfd_open": (434, 434),
    "pidfd_getfd": (438, 438),
    "bpf": (321, 280),
    "add_key": (248, 217),
    "request_key": (249, 218),
    "keyctl": (250, 219),
    "mount": (165, 40),
    "umount2": (166, 39),
    "pivot_root": (155, 41),
    "chroot": (161, 51),
    "move_mount": (429, 429),
    "open_tree": (428, 428),
    "fsopen": (430, 430),
    "fsmount": (432, 432),
    "mount_setattr": (442, 442),
    "unshare": (272, 97),
    "setns": (308, 268),
    "io_uring_setup": (425, 425),
    "io_uring_enter": (426, 426),
    "perf_event_open": (298, 241),
    "userfaultfd": (323, 282),
    "setrlimit": (160, 164),
    "open_by_handle_at": (304, 265),
    "openat2": (437, 437),
    "creat": (85, None),
    "truncate": (76, 45),
    "chmod": (90, None),
    "fchmod": (91, 52),
    "fchmodat": (268, 53),
    "fchmodat2": (452, 452),
    "chown": (92, None),
    "fchown": (93, 55),
    "lchown": (94, None),
    "fchownat": (260, 54),
    "utime": (132, None),
    "utimes": (235, None),
    "utimensat": (280, 88),
    "futimesat": (261, None),
    "setxattr": (188, 5),
    "lsetxattr": (189, 6),
    "fsetxattr": (190, 7),
    "removexattr": (197, 14),
    "fremovexattr": (199, 16),
    "rename": (82, None),
    "renameat": (264, None),
    "renameat2": (316, 276),
    "link": (86, None),
    "linkat": (265, 37),
    "symlink": (88, None),
    "symlinkat": (266, 36),
    "unlink": (87, None),
    "unlinkat": (263, 35),
    "mkdir": (83, None),
    "mkdirat": (258, 34),
    "rmdir": (84, None),
    "mknod": (133, None),
    "mknodat": (259, 33),
    "fallocate": (285, 47),
    "pwrite64": (18, 68),
    "sendfile": (40, 71),
    "copy_file_range": (326, 285),
    "splice": (275, 76),
    "kexec_load": (246, 104),
    "init_module": (175, 105),
    "finit_module": (313, 273),
    "delete_module": (176, 106),
    "seccomp": (317, 277),
    "landlock_create_ruleset": (444, 444),
    "pkey_mprotect": (329, 288),
    "sched_setaffinity": (203, 122),
    "sched_setscheduler": (144, 119),
    "setpriority": (141, 140),
    "wait4": (61, 260),
    "waitid": (247, 95),
}
ARCHES: Final = {"x86_64": (AUDIT_ARCH_X86_64, 0), "aarch64": (AUDIT_ARCH_AARCH64, 1)}

Instruction = tuple[int, int, int, int]


def _errno(code: int) -> int:
    return SECCOMP_RET_ERRNO | (code & 0xFFFF)


def _numbers(table: Mapping[str, tuple[int | None, int | None]], machine: str) -> dict[str, int]:
    index = ARCHES[machine][1]
    found = {name: numbers[index] for name, numbers in table.items()}
    return {name: number for name, number in found.items() if number is not None}


def allowed_calls(machine: str) -> dict[str, int]:
    """The calls the filter allows outright on ``machine`` (``x86_64`` or ``aarch64``)."""

    return _numbers(ALLOWED_CALLS, machine)


def refused_calls(machine: str) -> dict[str, int]:
    """Calls an escape would want that the filter refuses on ``machine``, by number."""

    return _numbers(REFUSED_CALLS, machine)


def _self_only(number: int, pid: int) -> list[Instruction]:
    """``number`` passes only when its first argument (all 64 bits) is ``pid``."""

    return [
        (_JEQ_K, 0, 6, number),
        (_LD_W_ABS, 0, 0, _ARGS),
        (_JEQ_K, 0, 3, pid & 0xFFFFFFFF),
        (_LD_W_ABS, 0, 0, _ARGS + 4),
        (_JEQ_K, 0, 1, 0),
        (_RET_K, 0, 0, SECCOMP_RET_ALLOW),
        (_RET_K, 0, 0, _errno(errno.EPERM)),
    ]


def _read_only_open(number: int, flags_argument: int) -> list[Instruction]:
    """``number`` passes only without :data:`OPEN_WRITE_FLAGS` in its flags argument."""

    offset = _ARGS + 8 * flags_argument
    return [
        (_JEQ_K, 0, 4, number),
        (_LD_W_ABS, 0, 0, offset),
        (_JSET_K, 0, 1, OPEN_WRITE_FLAGS),
        (_RET_K, 0, 0, _errno(errno.EPERM)),
        (_RET_K, 0, 0, SECCOMP_RET_ALLOW),
    ]


def seccomp_program(machine: str, pid: int) -> list[Instruction]:
    """The allow-list filter for ``machine``, letting ``pid`` signal only itself."""

    arch, index = ARCHES[machine]
    program: list[Instruction] = [
        (_LD_W_ABS, 0, 0, _ARCH),
        (_JEQ_K, 1, 0, arch),
        (_RET_K, 0, 0, SECCOMP_RET_KILL_PROCESS),
        (_LD_W_ABS, 0, 0, _NR),
    ]
    if machine == "x86_64":
        # The x32 numbers alias the 64-bit ones; refuse them all.
        program += [(_JSET_K, 0, 1, X32_SYSCALL_BIT), (_RET_K, 0, 0, SECCOMP_RET_KILL_PROCESS)]
    for number in sorted(allowed_calls(machine).values()):
        program += [(_JEQ_K, 0, 1, number), (_RET_K, 0, 0, SECCOMP_RET_ALLOW)]

    program += [(_JEQ_K, 0, 1, _CLONE3[index]), (_RET_K, 0, 0, _errno(errno.ENOSYS))]
    # clone: threads only (CLONE_THREAD in the flags, the first argument).
    program += [
        (_JEQ_K, 0, 4, _CLONE[index]),
        (_LD_W_ABS, 0, 0, _ARGS),
        (_JSET_K, 0, 1, CLONE_THREAD),
        (_RET_K, 0, 0, SECCOMP_RET_ALLOW),
        (_RET_K, 0, 0, _errno(errno.EPERM)),
    ]
    # kill and tgkill: only this process.
    for call in (_KILL, _TGKILL):
        program += _self_only(call[index], pid)
    program += [
        (_JEQ_K, 0, 6, _PRLIMIT64[index]),
        (_LD_W_ABS, 0, 0, _ARGS + 16),
        (_JEQ_K, 0, 3, 0),
        (_LD_W_ABS, 0, 0, _ARGS + 20),
        (_JEQ_K, 0, 1, 0),
        (_RET_K, 0, 0, SECCOMP_RET_ALLOW),
        (_RET_K, 0, 0, _errno(errno.EPERM)),
    ]
    # openat (flags: the third argument) and open (the second): read-only opens only.
    program += _read_only_open(_OPENAT[index], 2)
    if _OPEN[index] is not None:
        program += _read_only_open(int(_OPEN[index] or 0), 1)
    # prctl: only the options a thread uses to name itself or a mapping, or to read seccomp.
    prctl = _PRCTL[index]
    options = PRCTL_OPTIONS
    program += [
        (_JEQ_K, 0, 2 + 2 * len(options), prctl),
        (_LD_W_ABS, 0, 0, _ARGS),
        *[
            instruction
            for option in options
            for instruction in ((_JEQ_K, 0, 1, option), (_RET_K, 0, 0, SECCOMP_RET_ALLOW))
        ],
        (_RET_K, 0, 0, _errno(errno.EPERM)),
    ]

    program.append((_RET_K, 0, 0, _errno(errno.EPERM)))
    return program


def packed(program: Sequence[Instruction]) -> bytes:
    """The program as ``struct sock_filter`` entries."""

    return b"".join(struct.pack("=HBBI", *instruction) for instruction in program)


# -- applying them ----------------------------------------------------------------------------


class ConfinementError(RuntimeError):
    """A layer the app asked for could not be applied; the child stops."""


def _libc() -> Any:
    return ctypes.CDLL(None, use_errno=True)


def _syscall(libc: Any, number: int, *arguments: Any) -> int:
    libc.syscall.restype = ctypes.c_long
    return int(libc.syscall(ctypes.c_long(number), *arguments))


def landlock_abi(libc: Any | None = None) -> int:
    """The kernel's Landlock ABI version, or 0 without Landlock."""

    try:
        libc = libc or _libc()
        version = _syscall(
            libc,
            LANDLOCK_CREATE_RULESET,
            None,
            ctypes.c_size_t(0),
            ctypes.c_uint32(LANDLOCK_CREATE_RULESET_VERSION),
        )
    except (OSError, AttributeError):
        return 0
    return max(0, version)


def seccomp_available(libc: Any | None = None) -> bool:
    try:
        libc = libc or _libc()
        return int(libc.prctl(PR_GET_SECCOMP, 0, 0, 0, 0)) == 0
    except (OSError, AttributeError):
        return False


def _apply_landlock(libc: Any, abi: int, read_paths: Iterable[str]) -> int:
    attr = ruleset_attr(abi)
    buffer = ctypes.create_string_buffer(attr, len(attr))
    ruleset = _syscall(
        libc, LANDLOCK_CREATE_RULESET, buffer, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0)
    )
    if ruleset < 0:
        raise ConfinementError("Landlock refused the ruleset.")
    rules = 0
    try:
        fs, _net, _scoped = landlock_rights(abi)
        for path in read_paths:
            try:
                descriptor = os.open(path, _O_PATH | _O_CLOEXEC)
            except OSError:
                continue
            try:
                allowed = (READ_DIRECTORY if os.path.isdir(path) else READ_FILE) & fs
                rule = ctypes.create_string_buffer(struct.pack("=Qi", allowed, descriptor), 12)
                if (
                    _syscall(
                        libc,
                        LANDLOCK_ADD_RULE,
                        ctypes.c_int(ruleset),
                        ctypes.c_int(LANDLOCK_RULE_PATH_BENEATH),
                        rule,
                        ctypes.c_uint32(0),
                    )
                    != 0
                ):
                    raise ConfinementError("Landlock refused a rule.")
                rules += 1
            finally:
                os.close(descriptor)
        if _syscall(libc, LANDLOCK_RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0)) != 0:
            raise ConfinementError("Landlock could not restrict the plugin host.")
    finally:
        os.close(ruleset)
    return rules


class _SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def _apply_seccomp(libc: Any, program: Sequence[Instruction]) -> None:
    filters = (_SockFilter * len(program))(*(_SockFilter(*item) for item in program))
    fprog = _SockFprog(len(program), filters)
    if int(libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(fprog), 0, 0)) != 0:
        raise ConfinementError("The seccomp filter could not be installed.")


def _set_limits(memory_bytes: int, cpu_seconds: int, nice: int) -> dict[str, Any]:
    resource: Any = importlib.import_module("resource")

    applied: dict[str, Any] = {}
    if memory_bytes > 0:
        resource.setrlimit(resource.RLIMIT_DATA, (memory_bytes, memory_bytes))
        applied["data_bytes"] = memory_bytes
    if cpu_seconds > 0:
        _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
        soft = cpu_seconds if hard == resource.RLIM_INFINITY else min(cpu_seconds, hard)
        resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
        applied["cpu_seconds"] = soft
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if nice:
        _POSIX.nice(nice)
        applied["nice"] = nice
    return applied


def confine(config: Mapping[str, Any]) -> dict[str, Any]:
    """Apply what ``config`` asks for to this process; what holds, for the app to check. Below
    the Landlock ABI ``config`` requires (``landlock_abi``) the child refuses to start."""

    libc = _libc()
    layers: dict[str, Any] = {"platform": "linux"}
    if int(libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) != 0:
        raise ConfinementError("no_new_privs could not be set.")
    layers["no_new_privs"] = True
    layers["limits"] = _set_limits(
        int(config.get("memory_bytes", 0)),
        int(config.get("cpu_seconds", 0)),
        int(config.get("nice", 0)),
    )
    if config.get("landlock"):
        abi = landlock_abi(libc)
        if abi < max(1, int(config.get("landlock_abi", 1))):
            raise ConfinementError("Landlock is not available at the ABI asked for.")
        layers["landlock_rules"] = _apply_landlock(libc, abi, config.get("read_paths", ()))
        layers["landlock"] = abi
    if config.get("seccomp"):
        machine = _POSIX.uname().machine
        if machine not in ARCHES:
            raise ConfinementError("The seccomp filter does not know this processor.")
        _apply_seccomp(libc, seccomp_program(machine, os.getpid()))
        layers["seccomp"] = True
    return layers


__all__ = [
    "ALLOWED_CALLS",
    "ARCHES",
    "FULL_LANDLOCK_ABI",
    "OPEN_WRITE_FLAGS",
    "PRCTL_OPTIONS",
    "REFUSED_CALLS",
    "ConfinementError",
    "allowed_calls",
    "confine",
    "landlock_abi",
    "landlock_rights",
    "packed",
    "refused_calls",
    "ruleset_attr",
    "seccomp_available",
    "seccomp_program",
]
