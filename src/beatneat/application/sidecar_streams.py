"""Protect named data that the reviewed sidecar backups do not contain."""

from __future__ import annotations

import ctypes
import os
import struct
from collections.abc import Callable
from ctypes import wintypes
from functools import cache
from pathlib import Path
from typing import Any, cast

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import _open_stable_source_handle

# FILE_STREAM_INFO has a variable-length, byte-counted UTF-16 name after these fields.
_HEADER = struct.Struct("<IIqq")
_NO_STREAM_API = frozenset({1, 50, 87})  # invalid function, not supported, invalid parameter
_MAX_LIST = 1024 * 1024


def require_safe_streams(path: Path, *, descriptor: int | None = None) -> None:
    """Check before intent and again on the actual handle used for disposal."""
    if os.name != "nt":
        return
    import msvcrt

    opened = _open_stable_source_handle(path) if descriptor is None else descriptor
    try:
        get_handle = cast(Callable[[int], int], vars(msvcrt)["get_osfhandle"])
        if _has_extra_data(get_handle(opened)):
            raise CompanionFileError(
                f"{path.name} holds extra data from another program. "
                "Save a complete copy and check the file before trying again."
            )
    except OSError as error:
        raise CompanionFileError(
            f"Could not check {path.name} for extra data from another program. "
            "Check the file and the drive before trying again."
        ) from error
    finally:
        if descriptor is None:
            os.close(opened)


def _has_extra_data(handle: int) -> bool:
    try:
        entries = _stream_list(handle)
    except OSError as error:
        # A share may implement neither query. If it advertises named streams,
        # even an unsupported list operation is not proof the file has none.
        try:
            supported = _supports_streams(handle)
        except OSError as volume_error:
            if (
                getattr(error, "winerror", None) in _NO_STREAM_API
                and getattr(volume_error, "winerror", None) in _NO_STREAM_API
            ):
                return False
            raise
        if not supported:
            return False
        raise
    return _contains_user_data(entries)


def _contains_user_data(entries: bytes) -> bool:
    offset = 0
    while len(entries) - offset >= _HEADER.size:
        step, length, size, _ = _HEADER.unpack_from(entries, offset)
        start = offset + _HEADER.size
        end = start + length
        if not length or length % 2 or end > len(entries) or size < 0:
            break
        if step and (offset + step < end or step % 8):
            break
        try:
            name = entries[start:end].decode("utf-16-le")
        except UnicodeDecodeError as error:
            raise OSError("Unreadable stream name.") from error
        if not name.startswith(":") or "\0" in name:
            break
        if size and name.lower() not in {"::$data", ":zone.identifier:$data"}:
            return True
        if not step:
            return False
        offset += step
    raise OSError("Incomplete file stream list.")


@cache
def _kernel() -> Any:
    return cast(Callable[..., Any], vars(ctypes)["WinDLL"])("kernel32", use_last_error=True)


def _last_error() -> OSError:
    code = cast(Callable[[], int], vars(ctypes)["get_last_error"])()
    return cast(Callable[[int], OSError], vars(ctypes)["WinError"])(code)


def _stream_list(handle: int) -> bytes:
    query = _kernel().GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    query.restype = wintypes.BOOL
    size = 4096
    while size <= _MAX_LIST:
        buffer = ctypes.create_string_buffer(size)
        if query(handle, 7, buffer, size):  # FileStreamInfo
            return buffer.raw
        error = _last_error()
        if getattr(error, "winerror", None) not in (122, 234):  # insufficient buffer, more data
            raise error
        size *= 2
    raise OSError("File stream list exceeds the verification limit.")


def _supports_streams(handle: int) -> bool:
    query = _kernel().GetVolumeInformationByHandleW
    query.argtypes = (
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.LPDWORD,
        wintypes.LPDWORD,
        wintypes.LPDWORD,
        wintypes.LPWSTR,
        wintypes.DWORD,
    )
    query.restype = wintypes.BOOL
    flags = wintypes.DWORD()
    if not query(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise _last_error()
    return bool(flags.value & 0x00040000)  # FILE_NAMED_STREAMS
