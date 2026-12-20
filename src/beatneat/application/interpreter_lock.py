"""The interpreter lock's hand-over in a process that answers while it works (0.8.33, 0.8.35).

How long (s) a thread waits for the interpreter lock before it asks the thread running Python to
hand it over, and the timer resolution that wait gets. On Windows the wait is a
condition-variable wait rounded to the system timer tick (about 15.6 ms), so with Python's 5 ms
default a thread that only wants to answer (the desktop's GUI thread after each call into Qt, the
automation server's event loop for each request) waits a tick per hand-over while another thread
runs Python. 0.8.33 measured it in the desktop: 150 rows built beside two busy threads took 72 s
instead of 27 ms; a 1 ms interval with a 1 ms timer resolution for the process took 7 s, and a
long Python loop kept its speed (an interval under 1 ms made the hand-over immediate but slowed a
long Python loop 80-fold, so it is not used).

0.8.35 (part QD): the automation servers do the same (``automation api`` and ``automation
mcp``): an operation running Python on a request thread (a whole-library audit) held a
``/health`` request for 60-75 ms in the median and up to 0.5 s. Windows 11 also ignores a timer
resolution request of a process without a visible window (a server, a minimized or covered
window) unless the process asks to keep it (``PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION``):
measured in a server without that, the request changed nothing (a 78 ms median); with it the
median fell to 6 ms.

0.8.65: the same processes leave what their start made out of the garbage collector's later walks
(:func:`freeze_start_up_objects`). A full collection holds the lock while it walks every object:
on a server it took 60-87 ms, nearly all of it the modules, and one fell into the first request.
"""

from __future__ import annotations

import gc
import sys
from collections.abc import Callable
from typing import Any, Final

SWITCH_INTERVAL_SECONDS: Final = 0.001
FINE_TIMER_MS: Final = 1
# SetProcessInformation's ProcessPowerThrottling class and its "keep my timer resolution" flag.
_PROCESS_POWER_THROTTLING: Final = 4
_PROCESS_POWER_THROTTLING_CURRENT_VERSION: Final = 1
_IGNORE_TIMER_RESOLUTION: Final = 0x4


def keep_timer_resolution_when_hidden(*, kernel32: Any | None = None) -> bool:
    """Ask Windows 11 to honour this process's timer resolution while it has no visible window
    (0.8.35); False when the request is refused or not available (older Windows)."""

    try:
        import ctypes
        from ctypes import wintypes

        class ThrottlingState(ctypes.Structure):
            _fields_ = [
                ("Version", wintypes.ULONG),
                ("ControlMask", wintypes.ULONG),
                ("StateMask", wintypes.ULONG),
            ]

        library = kernel32 if kernel32 is not None else vars(ctypes)["WinDLL"]("kernel32")
        library.GetCurrentProcess.restype = wintypes.HANDLE
        library.SetProcessInformation.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        library.SetProcessInformation.restype = wintypes.BOOL
        # In the control mask, not the state mask: the resolution is never throttled.
        state = ThrottlingState(
            _PROCESS_POWER_THROTTLING_CURRENT_VERSION, _IGNORE_TIMER_RESOLUTION, 0
        )
        return bool(
            library.SetProcessInformation(
                library.GetCurrentProcess(),
                _PROCESS_POWER_THROTTLING,
                ctypes.byref(state),
                ctypes.sizeof(state),
            )
        )
    except (OSError, AttributeError, ValueError, TypeError, LookupError):
        # LookupError (0.8.36): no ``WinDLL`` off Windows (a test double's winmm on Linux).
        return False


def request_fine_timer(
    *,
    platform: str = sys.platform,
    winmm: Any | None = None,
    keep_when_hidden: Callable[[], bool] | None = None,
) -> Callable[[], None]:
    """Ask Windows for a ``FINE_TIMER_MS`` timer resolution for this process (0.8.33), kept
    while the process has no visible window (0.8.35).

    Windows 10 2004 and later keep the resolution per process; the returned callable gives it back
    (``timeEndPeriod``). Elsewhere, or when the request fails, nothing is asked and the callable
    does nothing.
    """

    if platform != "win32":
        return lambda: None
    try:
        (keep_when_hidden or keep_timer_resolution_when_hidden)()
        if winmm is None:
            import ctypes

            winmm = vars(ctypes)["WinDLL"]("winmm")
        if int(winmm.timeBeginPeriod(FINE_TIMER_MS)) != 0:
            return lambda: None
    except (OSError, AttributeError, ValueError, LookupError):
        return lambda: None
    module = winmm
    return lambda: module.timeEndPeriod(FINE_TIMER_MS)


def answer_while_working() -> Callable[[], None]:
    """The 1 ms switch interval and the fine timer for this process; the returned callable
    restores both."""

    previous = sys.getswitchinterval()
    sys.setswitchinterval(SWITCH_INTERVAL_SECONDS)
    restore_timer = request_fine_timer()

    def restore() -> None:
        restore_timer()
        sys.setswitchinterval(previous)

    return restore


def freeze_start_up_objects() -> None:
    """Leave the objects made so far out of every later cyclic garbage collection.

    Called once by a process that answers for long, when it is ready to: its modules, classes and
    services live as long as it does. Frozen (``gc.freeze``) they are no longer walked, so a full
    collection costs what was made since. Reference counting still frees them, and the
    collector keeps its thresholds. ``gc.get_freeze_count`` is never asked: it walks every frozen
    object while holding the lock. A server undoes it (``gc.unfreeze``) when it stops, for a
    process that goes on without it."""

    gc.collect(1)  # the young generations' garbage is freed, not frozen (a few thousand objects)
    gc.freeze()


__all__ = [
    "FINE_TIMER_MS",
    "SWITCH_INTERVAL_SECONDS",
    "answer_while_working",
    "freeze_start_up_objects",
    "keep_timer_resolution_when_hidden",
    "request_fine_timer",
]
