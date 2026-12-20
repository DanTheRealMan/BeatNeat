"""Set the shell's application identity on an installer-owned Windows shortcut."""

from __future__ import annotations

import ctypes
from pathlib import Path
from typing import Any, Final
from uuid import UUID

WINDOWS_APP_USER_MODEL_ID: Final = "DanTheRealMan.MP3Cleaner"
_GUID = ctypes.c_ubyte * 16
_SHELL_LINK = _GUID.from_buffer_copy(UUID("00021401-0000-0000-C000-000000000046").bytes_le)
_PERSIST_FILE = _GUID.from_buffer_copy(UUID("0000010b-0000-0000-C000-000000000046").bytes_le)
_PROPERTY_STORE = _GUID.from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)


class _PropertyKey(ctypes.Structure):
    _fields_ = [("format_id", _GUID), ("property_id", ctypes.c_uint32)]


class _StringVariant(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 3),
        ("value", ctypes.c_wchar_p),
        ("padding", ctypes.c_void_p),
    ]


_APP_ID = _PropertyKey(
    _GUID.from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le),
    5,
)


def _check(result: int) -> None:
    if result < 0:
        raise OSError(f"Cannot update the Windows shortcut identity (0x{result & 0xFFFFFFFF:08x}).")


def _method(pointer: ctypes.c_void_p, slot: int, result: Any, *arguments: Any) -> Any:
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[slot])


def set_shortcut_app_id(path: Path) -> None:
    """Load and save the Shell Link through IPersistFile and IPropertyStore."""
    ole = ctypes.WinDLL("ole32")
    initialized = int(ole.CoInitializeEx(None, 2))
    persist = ctypes.c_void_p()
    properties = ctypes.c_void_p()
    try:
        if initialized != -2147417850:  # RPC_E_CHANGED_MODE: this thread already has COM.
            _check(initialized)
        _check(
            ole.CoCreateInstance(
                ctypes.byref(_SHELL_LINK),
                None,
                1,
                ctypes.byref(_PERSIST_FILE),
                ctypes.byref(persist),
            )
        )
        # IPersistFile::Load follows IUnknown's three methods, GetClassID and IsDirty.
        _check(
            _method(persist, 5, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_uint32)(
                persist, str(path), 2
            )
        )
        _check(
            _method(persist, 0, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(
                persist, ctypes.byref(_PROPERTY_STORE), ctypes.byref(properties)
            )
        )
        value = _StringVariant(type=31, value=WINDOWS_APP_USER_MODEL_ID)  # VT_LPWSTR
        _check(
            _method(properties, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(
                properties, ctypes.byref(_APP_ID), ctypes.byref(value)
            )
        )
        _check(_method(properties, 7, ctypes.c_long)(properties))
        _check(
            _method(persist, 6, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int)(
                persist, str(path), 1
            )
        )
    finally:
        for pointer in (properties, persist):
            if pointer:
                _method(pointer, 2, ctypes.c_ulong)(pointer)
        if initialized >= 0:
            ole.CoUninitialize()
