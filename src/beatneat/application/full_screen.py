"""Foreground monitor coverage on an interactive Windows desktop."""

import ctypes
import sys
from ctypes import wintypes

type Bounds = tuple[int, int, int, int]


def covers(window: Bounds, monitor: Bounds) -> bool:
    left, top, right, bottom = monitor
    return (
        left < right
        and top < bottom
        and window[0] <= left
        and window[1] <= top
        and window[2] >= right
        and window[3] >= bottom
    )


class _Monitor(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("bounds", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


def _bounds(rect: wintypes.RECT) -> Bounds:
    return rect.left, rect.top, rect.right, rect.bottom


def app_fills_screen() -> bool:
    if sys.platform != "win32":
        return False
    user = ctypes.WinDLL("user32")
    for fn in (
        user.GetForegroundWindow,
        user.GetShellWindow,
        user.GetDesktopWindow,
        user.MonitorFromWindow,
    ):
        fn.restype = wintypes.HWND
    handle = user.GetForegroundWindow()
    if not handle or handle in (user.GetShellWindow(), user.GetDesktopWindow()):
        return False
    window = wintypes.HWND(handle)
    if user.IsIconic(window) or not user.IsWindowVisible(window):
        return False
    rect = wintypes.RECT()
    monitor = _Monitor()
    monitor.size = ctypes.sizeof(monitor)
    target = user.MonitorFromWindow(window, 0)
    return bool(
        target
        and user.GetWindowRect(window, ctypes.byref(rect))
        and user.GetMonitorInfoW(wintypes.HANDLE(target), ctypes.byref(monitor))
        and covers(_bounds(rect), _bounds(monitor.bounds))
    )
