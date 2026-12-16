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
# /proc/<id>/stat's states of a process that has ended: a zombie nobody has collected yet, and
# a dead one.
_ENDED_STATES = frozenset({"Z", "X"})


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
    the same process (Windows: its creation time; Linux: its start in clock ticks since boot),
    or None when it can't be read (gone, no access, or no /proc). Two readings that differ mean
    the id now belongs to another process."""

    if pid <= 0 or pid > _LARGEST_PROCESS_ID:
        return None
    if os.name == "nt":
        try:
            processes = _windows_processes()
        except (AttributeError, KeyError, OSError, ValueError):
            return None
        handle = processes.open(pid)
        if not handle:
            return None
        try:
            return processes.created(handle)
        finally:
            processes.close(handle)
    fields = _proc_fields(pid)
    # Field 22 of /proc/<pid>/stat; the fields here start at field 3 (the state).
    if fields is None or len(fields) < 20 or not fields[19].isdigit():
        return None
    return int(fields[19])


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

    def close(self, handle: int) -> None:
        self._kernel32.CloseHandle(handle)


@functools.cache
def _windows_processes() -> _WindowsProcesses:
    return _WindowsProcesses()
