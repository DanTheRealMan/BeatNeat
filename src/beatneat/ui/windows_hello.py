"""Windows Hello verification for the desktop's browser Apply prompt.

Use the Win32 UserConsentVerifier interop with the app's own HWND. Only the OS's Verified
result is accepted. This module can be imported on other platforms, where it refuses.

The interfaces are from Microsoft's userconsentverifierinterop.h, asyncinfo.h, and
windows.security.credentials.ui.h in the Windows SDK.
"""

from __future__ import annotations

import ctypes as ct
import sys
import time
from typing import Any, Final
from uuid import UUID

_VERIFIER_CLASS: Final = "Windows.Security.Credentials.UI.UserConsentVerifier"
_INTEROP_IID: Final = UUID("39e050c3-4e74-441a-8dc0-b81104df949c")
_OPERATION_IID: Final = UUID("fd596ffd-2318-558f-9dbe-d21df43764a5")
_ASYNC_INFO_IID: Final = UUID("00000036-0000-0000-c000-000000000046")
_WINDOWS_11: Final = 22000
_LOAD_LIBRARY_SEARCH_SYSTEM32: Final = 0x0800
_RO_INIT_MULTITHREADED: Final = 1
# COM vtable slots, including the inherited IUnknown and IInspectable methods.
_QUERY_INTERFACE: Final = 0
_RELEASE: Final = 2
_REQUEST_VERIFICATION: Final = 6
_ASYNC_STATUS: Final = 7
_GET_RESULTS: Final = 8
_CANCEL: Final = 9
_CLOSE: Final = 10
_STARTED: Final = 0
_COMPLETED: Final = 1
_VERIFIED: Final = 0


def supported() -> bool:
    """The HWND-based verifier requires the Windows 11 API."""
    return sys.platform == "win32" and sys.getwindowsversion().build >= _WINDOWS_11


def verify(window_handle: int, message: str) -> bool:
    """Ask Windows to verify the signed-in user, called on a desktop worker thread."""
    if not supported() or window_handle <= 0:
        return False
    try:
        return _verify(window_handle, message) == _VERIFIED
    except (AttributeError, KeyError, OSError):
        return False


def _check(result: int) -> None:
    if result < 0:
        raise OSError("Windows Hello verification is unavailable.")


def _guid(value: UUID) -> Any:
    return (ct.c_ubyte * 16).from_buffer_copy(value.bytes_le)


def _method(pointer: ct.c_void_p, slot: int, result: Any, *arguments: Any) -> Any:
    if not pointer:
        raise OSError("Windows Hello did not return an interface.")
    table = ct.cast(pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return vars(ct)["WINFUNCTYPE"](result, ct.c_void_p, *arguments)(table[slot])


def _hstring(combase: Any, value: str) -> ct.c_void_p:
    handle = ct.c_void_p()
    _check(
        combase.WindowsCreateString(
            ct.c_wchar_p(value),
            ct.c_uint32(len(value.encode("utf-16-le")) // 2),
            ct.byref(handle),
        )
    )
    return handle


def _verify(window_handle: int, message: str) -> int | None:
    combase = vars(ct)["WinDLL"]("combase.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
    handle = ct.c_void_p
    verifier, operation = handle(), handle()
    class_name, prompt = handle(), handle()
    _check(combase.RoInitialize(_RO_INIT_MULTITHREADED))
    try:
        class_name = _hstring(combase, _VERIFIER_CLASS)
        prompt = _hstring(combase, message)
        _check(
            combase.RoGetActivationFactory(
                class_name, ct.byref(_guid(_INTEROP_IID)), ct.byref(verifier)
            )
        )
        request = _method(
            verifier, _REQUEST_VERIFICATION, ct.c_long, handle, handle, handle, handle
        )
        _check(
            request(
                verifier,
                handle(window_handle),
                prompt,
                ct.byref(_guid(_OPERATION_IID)),
                ct.byref(operation),
            )
        )
        return _read_result(operation)
    finally:
        for pointer in (operation, verifier):
            if pointer:
                _method(pointer, _RELEASE, ct.c_ulong)(pointer)
        for string in (prompt, class_name):
            if string:
                combase.WindowsDeleteString(string)
        combase.RoUninitialize()


def _read_result(operation: ct.c_void_p) -> int | None:
    info = ct.c_void_p()
    query = _method(operation, _QUERY_INTERFACE, ct.c_long, ct.c_void_p, ct.c_void_p)
    _check(query(operation, ct.byref(_guid(_ASYNC_INFO_IID)), ct.byref(info)))
    try:
        read_status = _method(info, _ASYNC_STATUS, ct.c_long, ct.POINTER(ct.c_int))
        status = ct.c_int()
        until = time.monotonic() + 120
        while True:
            _check(read_status(info, ct.byref(status)))
            if status.value != _STARTED:
                break
            if time.monotonic() >= until:
                _method(info, _CANCEL, ct.c_long)(info)
                return None
            time.sleep(0.05)
        if status.value != _COMPLETED:
            return None
        result = ct.c_int()
        get_result = _method(operation, _GET_RESULTS, ct.c_long, ct.POINTER(ct.c_int))
        _check(get_result(operation, ct.byref(result)))
        return result.value
    finally:
        if info:
            _method(info, _CLOSE, ct.c_long)(info)
            _method(info, _RELEASE, ct.c_ulong)(info)
