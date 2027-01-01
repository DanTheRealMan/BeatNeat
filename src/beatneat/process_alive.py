"""Whether a process on this computer is still running, without signalling it (0.8.65).

``os.kill(pid, 0)`` is the POSIX existence check, but on Windows signal 0 is ``CTRL_C_EVENT``:
CPython then calls ``GenerateConsoleCtrlEvent``, which sends Ctrl+C to every process on the
console when the desktop was started from a terminal, and fails when it was started from the
Start menu (so a live process looks gone). On Windows the check therefore opens the process and
reads its exit code, and never calls ``os.kill``.
"""

from __future__ import annotations

import functools
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The largest id a process can have: a DWORD on Windows; POSIX's pid_t is narrower still.
_LARGEST_PROCESS_ID = 0xFFFF_FFFF
# An access right a process can be opened with even when it runs as another user.
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# OpenProcess's error when no process has the id (any more).
_ERROR_INVALID_PARAMETER = 87
# GetExitCodeProcess's code for a process that has not ended.
_STILL_ACTIVE = 259
# NtQuerySystemInformation's list of every process, and its answer when the buffer is too short.
_PROCESS_LIST = 5
_LIST_IS_LONGER = 0xC000_0004
# /proc/<id>/stat's states of a process that has ended: a zombie nobody has collected yet, and
# a dead one.
_ENDED_STATES = frozenset({"Z", "X"})


def end_process_now(exit_code: int) -> None:
    """End this process at once with ``exit_code``, without any teardown."""

    if sys.platform == "win32":
        # ``os._exit`` ends a Windows process through ExitProcess, which still runs the Qt
        # libraries' own teardown beside the thread it stops (an access violation, 0xC0000005,
        # when tried); TerminateProcess ends it at once, as ``_exit`` does elsewhere.
        import ctypes
        from ctypes import wintypes

        kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
        current = kernel32.GetCurrentProcess
        current.argtypes = []
        current.restype = wintypes.HANDLE  # the pseudo-handle -1, pointer-sized
        terminate = kernel32.TerminateProcess
        terminate.argtypes = [wintypes.HANDLE, wintypes.UINT]
        terminate.restype = wintypes.BOOL
        terminate(current(), exit_code)
    os._exit(exit_code)


def process_is_running(pid: int) -> bool:
    """Whether process ``pid`` on this computer is still running.

    When that cannot be determined (access refused, an unexpected error) the process is assumed
    to run, so a live process is never treated as gone; an id no process can have is not
    running. No signal is sent on any platform.
    """

    if pid <= 0 or pid > _LARGEST_PROCESS_ID:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        return _windows_process_is_running(pid)
    try:
        os.kill(pid, 0)  # POSIX only: signal 0 checks existence without signalling
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        return True  # it exists, under another user
    except OSError:
        return True
    # An ended process nobody has collected yet (a zombie) still answers signal 0; it is gone.
    return _proc_state(pid) not in _ENDED_STATES


def process_started_at(pid: int) -> int | None:
    """When process ``pid`` started, as an opaque number to compare with an earlier reading of
    the same process (Windows: its creation time; Linux: its start in clock ticks since boot;
    macOS: microseconds since 1970), or None when it can't be read (gone, or the system doesn't
    say). Two readings that differ mean the id now belongs to another process.

    0.9.1: a system program tells it too, though this program may not open it. After a power cut
    an old id often belongs to one, and the old program must not look as if it still ran."""

    if pid <= 0 or pid > _LARGEST_PROCESS_ID:
        return None
    if os.name == "nt":
        try:
            processes = _windows_processes()
        except (AttributeError, KeyError, OSError, ValueError):
            return None
        if handle := processes.open(pid):
            try:
                return processes.created(handle)
            finally:
                processes.close(handle)
        if processes.last_error() == _ERROR_INVALID_PARAMETER:
            return None  # no process has the id
        return processes.created_unopened(pid)
    if sys.platform == "darwin":
        return _macos_started_at(pid)
    fields = _proc_fields(pid)
    # Field 22 of /proc/<pid>/stat; the fields here start at field 3 (the state).
    if fields is None or len(fields) < 20 or not fields[19].isdigit():
        return None
    return int(fields[19])


def program_still_runs(
    identity: str, pid: int, process_exists: Callable[[int], bool] = process_is_running
) -> bool:
    """0.9.9: whether the program that called itself ``identity`` still runs as process ``pid``.

    An identity can end with ``.p`` and its start (:func:`process_started_at`), as the owner of a
    run and the holder of the writer lease do. A process that started at another time only has the
    old one's number. When either start is unknown, the number alone decides."""

    if not process_exists(pid):
        return False
    birth = identity.rpartition(".p")[2]
    started = process_started_at(pid) if birth.isdecimal() else None
    return started is None or str(started) == birth


def _macos_started_at(pid: int) -> int | None:
    """The start the macOS kernel keeps for every account's programs (``sysctl``). Not for
    checking who a program belongs to: ``local_peer`` reads only this account's."""

    import ctypes
    from struct import unpack_from

    entry = ctypes.create_string_buffer(1024)
    size = ctypes.c_size_t(len(entry))
    name = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN, KERN_PROC, KERN_PROC_PID
    if ctypes.CDLL(None).sysctl(name, 4, entry, ctypes.byref(size), None, 0) or size.value < 16:
        return None  # an id nobody has gives an empty answer
    # kinfo_proc begins with the process start time (a timeval).
    seconds, micros = unpack_from("=qi", entry.raw, 0)
    return int(seconds * 1_000_000 + micros) or None


def _proc_fields(pid: int) -> list[str] | None:
    """The fields of ``/proc/<pid>/stat`` after the command name, or None where they can't be
    read (no /proc, as on macOS, or the process just went)."""

    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # The command name is in parentheses and may hold spaces or parentheses itself.
    return text.rsplit(")", 1)[-1].split()


def _proc_state(pid: int) -> str | None:
    """The state letter in ``/proc/<pid>/stat``, or None where it can't be read: then the answer
    stands as signal 0 gave it."""

    fields = _proc_fields(pid)
    return fields[0] if fields else None


def _windows_process_is_running(pid: int) -> bool:
    try:
        processes = _windows_processes()
    except (AttributeError, KeyError, OSError, ValueError):
        return True  # Windows cannot be asked: assume it runs
    handle = processes.open(pid)
    if not handle:
        # No such process; any other refusal (access denied) means one exists.
        return processes.last_error() != _ERROR_INVALID_PARAMETER
    try:
        code = processes.exit_code(handle)
    finally:
        processes.close(handle)
    return code is None or code == _STILL_ACTIVE


class _WindowsProcesses:
    """The kernel32 calls the check needs, with their own argument types (Windows only)."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._dword = wintypes.DWORD
        self._get_last_error: Any = vars(ctypes)["get_last_error"]
        # A private instance, so these argument types never change ctypes.windll.kernel32's.
        kernel32: Any = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        filetime = ctypes.POINTER(wintypes.FILETIME)
        kernel32.GetProcessTimes.argtypes = (
            wintypes.HANDLE,
            filetime,
            filetime,
            filetime,
            filetime,
        )
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        self._filetime = wintypes.FILETIME
        self._kernel32 = kernel32

        class Entry(ctypes.Structure):
            """The start of SYSTEM_PROCESS_INFORMATION, up to the process id."""

            _fields_ = (
                ("next_entry", wintypes.ULONG),
                ("threads", wintypes.ULONG),
                ("private_working_set", ctypes.c_int64),
                ("hard_faults", wintypes.ULONG),
                ("most_threads", wintypes.ULONG),
                ("cycles", ctypes.c_uint64),
                ("created", ctypes.c_int64),
                ("user_time", ctypes.c_int64),
                ("kernel_time", ctypes.c_int64),
                ("name_length", wintypes.USHORT),
                ("name_capacity", wintypes.USHORT),
                ("name", ctypes.c_void_p),
                ("priority", wintypes.LONG),
                ("process_id", ctypes.c_size_t),
            )

        self._entry = Entry
        query: Any = vars(ctypes)["WinDLL"]("ntdll").NtQuerySystemInformation
        query.argtypes = (
            wintypes.ULONG,
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        )
        query.restype = wintypes.ULONG
        self._query = query

    def open(self, pid: int) -> int | None:
        handle = self._kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        return int(handle) if handle else None

    def last_error(self) -> int:
        return int(self._get_last_error())

    def exit_code(self, handle: int) -> int | None:
        """The process's exit code, or None when Windows cannot say."""

        code = self._dword()
        if not self._kernel32.GetExitCodeProcess(handle, self._ctypes.byref(code)):
            return None
        return int(code.value)

    def created(self, handle: int) -> int | None:
        """The process's creation time (FILETIME ticks), or None when Windows cannot say."""

        times = [self._filetime() for _ in range(4)]
        if not self._kernel32.GetProcessTimes(
            handle, *(self._ctypes.byref(item) for item in times)
        ):
            return None
        return (int(times[0].dwHighDateTime) << 32) | int(times[0].dwLowDateTime)

    def created_unopened(self, pid: int) -> int | None:
        """The creation time of a process this program may not open, from the system's own list
        (the same number), or None when the list can't be read or doesn't hold it."""

        ctypes = self._ctypes
        size, needed = 1 << 20, self._dword()
        for _ in range(6):  # the list can grow between two calls
            buffer = ctypes.create_string_buffer(size)
            status = self._query(_PROCESS_LIST, buffer, size, ctypes.byref(needed))
            if status != _LIST_IS_LONGER:
                break
            size = max(size * 2, int(needed.value) + (1 << 16))
        if status:
            return None
        offset = 0
        while offset + ctypes.sizeof(self._entry) <= size:
            entry = self._entry.from_buffer(buffer, offset)
            if entry.process_id == pid:
                return int(entry.created) or None
            if not entry.next_entry:
                break
            offset += entry.next_entry
        return None

    def close(self, handle: int) -> None:
        self._kernel32.CloseHandle(handle)


@functools.cache
def _windows_processes() -> _WindowsProcesses:
    return _WindowsProcesses()
