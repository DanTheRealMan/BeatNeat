"""Windows' own wall around the trial: its programs run with low rights.

A program with low rights may write only where a folder says so. The trial's data folder is marked
that way (``mark_folder``); everything else of the person, such as the real BeatNeat's folders, the
music, the Start menu, autostart and the registry, is not. Windows refuses such a write itself, so
this holds even for code that goes past every rule in ``isolation.py``.

No administrator rights are needed: a person may always start a program with fewer rights.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

LOW: Final = 0x1000
MEDIUM: Final = 0x2000
_LOW_SID: Final = "S-1-16-4096"
_TOKEN_USER: Final = 1
_TOKEN_INTEGRITY_LEVEL: Final = 25
_NEW_ENVIRONMENT: Final = 0x00000400  # CREATE_UNICODE_ENVIRONMENT
_NO_WINDOW: Final = 0x08000000


class _SidAndAttributes(ctypes.Structure):
    _fields_ = (("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32))


class _StartupInfo(ctypes.Structure):
    _fields_ = (
        ("cb", ctypes.c_uint32),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_uint32),
        ("dwY", ctypes.c_uint32),
        ("dwXSize", ctypes.c_uint32),
        ("dwYSize", ctypes.c_uint32),
        ("dwXCountChars", ctypes.c_uint32),
        ("dwYCountChars", ctypes.c_uint32),
        ("dwFillAttribute", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("wShowWindow", ctypes.c_uint16),
        ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    )


class _ProcessInformation(ctypes.Structure):
    _fields_ = (
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_uint32),
        ("dwThreadId", ctypes.c_uint32),
    )


def _libraries() -> tuple[Any, Any]:
    return (
        ctypes.WinDLL("kernel32", use_last_error=True),
        ctypes.WinDLL("advapi32", use_last_error=True),
    )


def _failed(what: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(0, f"{what}: {ctypes.FormatError(code).strip()}", None, code)


def _own_token_fact(kind: int) -> Any:
    """One fact about this process's own rights, as the bytes Windows gives."""

    kernel, security = _libraries()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    token = ctypes.c_void_p()
    if not security.OpenProcessToken(
        ctypes.c_void_p(kernel.GetCurrentProcess()), 0x0008, _at(token)
    ):
        raise _failed("The rights of this program can't be read")
    try:
        size = ctypes.c_uint32()
        security.GetTokenInformation(token, kind, None, 0, _at(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, kind, buffer, size, _at(size)):
            raise _failed("The rights of this program can't be read")
        return buffer
    finally:
        kernel.CloseHandle(token)


def rights_level() -> int:
    """This process's level: 0x1000 low, 0x2000 as usual, 0x3000 administrator."""

    if sys.platform != "win32":
        return MEDIUM
    _kernel, security = _libraries()
    buffer = _own_token_fact(_TOKEN_INTEGRITY_LEVEL)
    security.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    security.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_uint32)
    sid = ctypes.c_void_p(_SidAndAttributes.from_buffer(buffer).Sid)
    last = security.GetSidSubAuthorityCount(sid)[0] - 1
    return int(security.GetSidSubAuthority(sid, last)[0])


def _own_account() -> str:
    kernel, security = _libraries()
    buffer = _own_token_fact(_TOKEN_USER)
    text = ctypes.c_wchar_p()
    sid = ctypes.c_void_p(_SidAndAttributes.from_buffer(buffer).Sid)
    if not security.ConvertSidToStringSidW(sid, _at(text)) or not text.value:
        raise _failed("The account of this program can't be read")
    account = text.value
    kernel.LocalFree(text)
    return account


def mark_folder(folder: Path) -> None:
    """Let programs with low rights write in ``folder`` and everything made in it later.

    The mark may only be set by someone with full control, which the owner of a folder may give
    himself: some folders (``C:\\Temp`` among them) grant less by default."""

    if sys.platform != "win32":
        return
    for arguments in (
        ["/grant", f"*{_own_account()}:(OI)(CI)F"],
        # What is there already, then the folder with everything made in it later.
        ["/setintegritylevel", "low", "/T"],
        ["/setintegritylevel", "(OI)(CI)low"],
    ):
        done = subprocess.run(
            ["icacls", str(folder), *arguments, "/Q"],
            capture_output=True,
            text=True,
            creationflags=_NO_WINDOW,
            check=False,
        )
        if done.returncode != 0:
            raise OSError(f"Windows did not mark {folder}: {done.stdout.strip()[-300:]}")


def start(
    command: Sequence[str],
    *,
    environment: Mapping[str, str],
    folder: Path,
) -> tuple[int, int]:
    """Start ``command`` with low rights, without a console. Returns (process handle, id)."""

    kernel, security = _libraries()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    own, token, sid = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    # Duplicate, query, change defaults, assign to a new process.
    if not security.OpenProcessToken(
        ctypes.c_void_p(kernel.GetCurrentProcess()), 0x0002 | 0x0008 | 0x0080 | 0x0001, _at(own)
    ):
        raise _failed("The rights of this program can't be read")
    try:
        if not security.DuplicateTokenEx(own, 0x02000000, None, 2, 1, _at(token)):
            raise _failed("Low rights can't be prepared")
        if not security.ConvertStringSidToSidW(ctypes.c_wchar_p(_LOW_SID), _at(sid)):
            raise _failed("Low rights can't be prepared")
        label = _SidAndAttributes(sid.value, 0x00000020)
        size = ctypes.sizeof(label) + security.GetLengthSid(sid)
        if not security.SetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, _at(label), size):
            raise _failed("Low rights can't be set")
        startup = _StartupInfo(cb=ctypes.sizeof(_StartupInfo))
        block = "".join(
            f"{name}={value}\0"
            for name, value in sorted(environment.items(), key=lambda item: item[0].upper())
        )
        started = _ProcessInformation()
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(list(command)))
        if not security.CreateProcessAsUserW(
            token,
            ctypes.c_wchar_p(command[0]),
            line,
            None,
            None,
            False,
            _NEW_ENVIRONMENT | _NO_WINDOW,
            ctypes.create_unicode_buffer(block + "\0"),
            ctypes.c_wchar_p(str(folder)),
            _at(startup),
            _at(started),
        ):
            raise _failed("The trial can't be started with low rights")
        kernel.CloseHandle(ctypes.c_void_p(started.hThread))
        return int(started.hProcess), int(started.dwProcessId)
    finally:
        kernel.CloseHandle(own)
        if token:
            kernel.CloseHandle(token)
        if sid:
            kernel.LocalFree(sid)


def wait(handle: int, seconds: float | None = None) -> int | None:
    """The exit code once the program ended, None when it still runs after ``seconds``."""

    kernel, _security = _libraries()
    limit = 0xFFFFFFFF if seconds is None else int(seconds * 1000)
    if kernel.WaitForSingleObject(ctypes.c_void_p(handle), ctypes.c_uint32(limit)) != 0:
        return None
    code = ctypes.c_uint32()
    kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    kernel.CloseHandle(ctypes.c_void_p(handle))
    return code.value


def _at(value: Any) -> Any:
    return ctypes.byref(value)


def write_past_the_guards(path: Path) -> bool:
    """Whether Windows itself lets this process create ``path`` (it is deleted again at once).

    Used on a probe folder of the kit, to prove that Windows refuses. Never on a real folder."""

    kernel = ctypes.CDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = ctypes.c_void_p
    create.argtypes = (
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    )
    # Create new; delete when closed.
    handle = create(str(path), 0x40000000 | 0x00010000, 0, None, 1, 0x04000000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return False
    kernel.CloseHandle(ctypes.c_void_p(handle))
    return True
