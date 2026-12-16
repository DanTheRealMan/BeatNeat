"""Give one Windows FFmpeg three independent, read-only positions in a verified file.

Windows Popen can pass a handle list, but FFmpeg's fd: requires *C runtime descriptors*.
The child gets a five-entry CRT startup table as well as a matching kernel handle list.
Its only inputs are descriptors 0, 3 and 4. No library path goes on its command line.
An older or incompatible decoder can still use the ordinary single-input runner.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess  # nosec B404 - only list2cmdline for CreateProcessW
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from typing import BinaryIO

from beatneat.application.plugin_sandbox_windows import (
    _ProcessInformation,
    _StartupInfoEx,
    api,
)
from beatneat.audio.lossless_codec import CompletedRun, collect_streaming


@contextmanager
def reopened(descriptor: int) -> Iterator[int]:
    """ReOpenFile gives a distinct file pointer. DuplicateHandle would share its position."""
    import msvcrt

    kernel = api().kernel32
    reopen = kernel.ReOpenFile
    reopen.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
    reopen.restype = wintypes.HANDLE
    handle = reopen(msvcrt.get_osfhandle(descriptor), 0x80000000, 7, 0)  # read only, share all
    api().check(handle != ctypes.c_void_p(-1).value, "ReOpenFile")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        yield fd
    finally:
        os.close(fd)


def _pipe(parent: ExitStack, child: ExitStack) -> tuple[BinaryIO, int]:
    read, write = os.pipe()
    child.callback(os.close, write)
    try:
        stream = os.fdopen(read, "rb")
    except BaseException:
        os.close(read)
        raise
    parent.callback(stream.close)
    return stream, write


def _launch(command: Sequence[str], descriptors: tuple[int, ...]) -> int:
    """Create a hidden process, restricting inheritance to its five private descriptors."""
    import msvcrt

    calls = api()
    kernel = calls.kernel32
    with ExitStack() as startup:
        size = ctypes.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        calls.check(
            kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)),
            "InitializeProcThreadAttributeList",
        )
        startup.callback(kernel.DeleteProcThreadAttributeList, attributes)
        # Only the short-lived duplicates can be inherited. The source and its verified
        # read positions stay private in the parent, even when CreateProcess fails.
        handles = (wintypes.HANDLE * 5)()
        for index, fd in enumerate(descriptors):
            duplicate = os.dup(fd)
            startup.callback(os.close, duplicate)
            handles[index] = msvcrt.get_osfhandle(duplicate)
            os.set_inheritable(duplicate, True)
        calls.check(
            kernel.UpdateProcThreadAttribute(
                attributes, 0, 0x20002, ctypes.byref(handles), ctypes.sizeof(handles), None, None
            ),
            "PROC_THREAD_ATTRIBUTE_HANDLE_LIST",
        )
        # CRT count, then one flag byte per descriptor (open, plus pipe for stdout
        # and stderr), then the unaligned intptr_t handles.
        width = "Q" if ctypes.sizeof(wintypes.HANDLE) == 8 else "I"
        table = struct.pack("=I5B5" + width, 5, 1, 9, 9, 1, 1, *handles)
        buffer = ctypes.create_string_buffer(table)
        startup_info = _StartupInfoEx()
        startup_info.lpAttributeList = ctypes.addressof(attributes)
        info = startup_info.StartupInfo
        info.cb = ctypes.sizeof(startup_info)
        info.dwFlags = 0x100  # STARTF_USESTDHANDLES
        info.hStdInput, info.hStdOutput, info.hStdError = handles[:3]
        info.cbReserved2 = len(table)
        info.lpReserved2 = ctypes.addressof(buffer)
        process = _ProcessInformation()
        args = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        calls.check(
            kernel.CreateProcessW(
                command[0],
                args,
                None,
                None,
                True,
                0x08000000 | 0x00080000,  # CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT
                None,
                None,
                ctypes.byref(startup_info),
                ctypes.byref(process),
            ),
            "CreateProcessW",
        )
        kernel.CloseHandle(process.hThread)
        return int(process.hProcess)


def run_three_inputs(
    command: Sequence[str],
    descriptors: tuple[int, int, int],
    *,
    timeout: float,
    on_stdout: Callable[[bytes], None],
    is_cancelled: Callable[[], bool],
) -> CompletedRun:
    """Run the fixed three-window command with ordinary bounded streaming and cancellation."""
    calls = api()
    kernel = calls.kernel32
    with ExitStack() as parent:
        with ExitStack() as child:
            stdout, out = _pipe(parent, child)
            stderr, err = _pipe(parent, child)
            first, second, third = descriptors
            process = _launch(command, (first, out, err, second, third))
            parent.callback(kernel.CloseHandle, process)

        def wait() -> int:
            calls.check(kernel.WaitForSingleObject(process, 0xFFFFFFFF) == 0, "WaitForSingleObject")
            result = wintypes.DWORD()
            calls.check(
                kernel.GetExitCodeProcess(process, ctypes.byref(result)), "GetExitCodeProcess"
            )
            return result.value

        def kill() -> None:
            kernel.TerminateProcess(process, 1)

        try:
            return collect_streaming(
                stdout=stdout,
                stderr_pipe=stderr,
                wait=wait,
                kill=kill,
                timeout=timeout,
                on_stdout=on_stdout,
                is_cancelled=is_cancelled,
            )
        finally:
            if kernel.WaitForSingleObject(process, 0) != 0:
                kill()
                wait()
