"""Transient storage errors: a network volume that is momentarily unreachable (0.7.93).

Example: during a NAS outage a tranche job's rest marked dozens of items failed or
``source_recovery_required``; every file was fine minutes later and a retry tranche had to be
built by hand. The errors were Windows network errors
(``OSError: [WinError 1231] The network location cannot be reached``), the recovery location
that could not be inspected (an ``OSError`` from ``os.scandir`` inside the capacity walk), a
reviewed transaction source "no longer available" and a source "not safely readable".

:func:`is_transient_error` tells such an error from a real one: the Windows network error codes
(53, 51, 54, 55, 58, 59, 64, 67, 121, 1167, 1222, 1231, 1232, 1236, 2250, and 21 "device not
ready"), the POSIX network ``errno`` values (``ENETUNREACH``, ``EHOSTUNREACH``, ``ENETDOWN``,
``ETIMEDOUT``, ``ECONNRESET``, ``ECONNABORTED``, ``ESTALE``, ``EHOSTDOWN``, ``ENOTCONN``), an
error that says so itself (``transient = True``), or its message ("The network location cannot
be reached", "path temporarily unavailable" ...), anywhere in its cause chain.
:func:`is_transient_message` reads a stored error text the same way (a run item's ``error``).

A missing file (``FileNotFoundError``) is not transient by itself: a mapped drive that lost its
share answers "path not found", so the caller asks the volume (``application/volume_reachability``)
before it calls a file gone. Pure; no I/O.
"""

from __future__ import annotations

import errno
import re
from typing import Final

# Windows system error codes of an unreachable network location or device.
TRANSIENT_WINERRORS: Final = frozenset(
    {
        21,  # ERROR_NOT_READY: the device is not ready
        51,  # ERROR_REM_NOT_LIST: the remote computer is not available
        53,  # ERROR_BAD_NETPATH: the network path was not found
        54,  # ERROR_NETWORK_BUSY
        55,  # ERROR_DEV_NOT_EXIST: the network resource is no longer available
        58,  # ERROR_BAD_NET_RESP
        59,  # ERROR_UNEXP_NET_ERR: an unexpected network error occurred
        64,  # ERROR_NETNAME_DELETED: the network name is no longer available
        67,  # ERROR_BAD_NET_NAME: the network name cannot be found
        121,  # ERROR_SEM_TIMEOUT: the semaphore timeout period has expired
        1167,  # ERROR_DEVICE_NOT_CONNECTED
        1222,  # ERROR_NO_NETWORK
        1231,  # ERROR_NETWORK_UNREACHABLE: the network location cannot be reached
        1232,  # ERROR_HOST_UNREACHABLE
        1236,  # ERROR_CONNECTION_ABORTED
        2250,  # ERROR_NOT_CONNECTED: this network connection does not exist
    }
)
TRANSIENT_ERRNOS: Final = frozenset(
    code
    for code in (
        getattr(errno, name, None)
        for name in (
            "ENETUNREACH",
            "EHOSTUNREACH",
            "ENETDOWN",
            "ENETRESET",
            "ETIMEDOUT",
            "ECONNRESET",
            "ECONNABORTED",
            "ESTALE",
            "EHOSTDOWN",
            "ENOTCONN",
            "EREMOTEIO",
        )
    )
    if isinstance(code, int)
)
_MESSAGES: Final = re.compile(
    r"network location cannot be reached|network name is no longer available|"
    r"network path was not found|network name cannot be found|specified network name|"
    r"unexpected network error|semaphore timeout|network is unreachable|host is unreachable|"
    r"no route to host|connection (?:was )?(?:reset|aborted)|stale (?:file|nfs) handle|"
    r"(?:path|resource|location|volume|share) (?:is )?temporarily unavailable|"
    r"device is not ready|network connection does not exist|remote computer is not available|"
    r"network resource is no longer available|transport endpoint is not connected",
    re.IGNORECASE,
)
_WINERROR_TEXT: Final = re.compile(r"\[?WinError\s+(\d+)\]?", re.IGNORECASE)
_ERRNO_TEXT: Final = re.compile(r"\[Errno\s+(\d+)\]", re.IGNORECASE)
_MAXIMUM_CHAIN: Final = 8


def _transient_os_error(error: OSError) -> bool:
    winerror = getattr(error, "winerror", None)
    if isinstance(winerror, int) and winerror in TRANSIENT_WINERRORS:
        return True
    code = getattr(error, "errno", None)
    return isinstance(code, int) and code in TRANSIENT_ERRNOS and not isinstance(winerror, int)


def is_transient_message(message: object) -> bool:
    """A stored error text that names a transient storage error (see the module)."""

    text = str(message or "")
    if not text:
        return False
    if _MESSAGES.search(text):
        return True
    for match in _WINERROR_TEXT.finditer(text):
        if int(match.group(1)) in TRANSIENT_WINERRORS:
            return True
    return any(int(match.group(1)) in TRANSIENT_ERRNOS for match in _ERRNO_TEXT.finditer(text))


def is_transient_error(error: BaseException | None) -> bool:
    """Whether ``error`` (or an error in its cause chain) is a transient storage error."""

    seen: set[int] = set()
    current = error
    for _depth in range(_MAXIMUM_CHAIN):
        if current is None or id(current) in seen:
            return False
        seen.add(id(current))
        if getattr(current, "transient", False) is True:
            return True
        if isinstance(current, OSError) and _transient_os_error(current):
            return True
        if is_transient_message(current):
            return True
        current = current.__cause__ or current.__context__
    return False


__all__ = [
    "TRANSIENT_ERRNOS",
    "TRANSIENT_WINERRORS",
    "is_transient_error",
    "is_transient_message",
]
