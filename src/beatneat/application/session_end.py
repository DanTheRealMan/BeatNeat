"""Handle Windows sign-out in the writer process, independently of the status icon."""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from threading import Event, Thread
from typing import Any

QUERY = 0x11  # WM_QUERYENDSESSION
END = 0x16  # WM_ENDSESSION
CRITICAL = 0x40000000
type Cancel = Callable[[], None]


def reason_for_window(window: int, text: str | None) -> None:
    user = ctypes.WinDLL("user32")
    if text:
        user.ShutdownBlockReasonCreate(ctypes.c_void_p(window), ctypes.c_wchar_p(text))
    else:
        user.ShutdownBlockReasonDestroy(ctypes.c_void_p(window))


class SessionEnd:
    """Answer the query immediately. Bound the final wait, including time already elapsed."""

    def __init__(
        self,
        pause: Callable[[], Cancel],
        writing: Callable[[], int],
        *,
        reason: Callable[[int, str | None], None] = reason_for_window,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pause = pause
        self.writing = writing
        self.reason = reason
        self.sleep = sleep
        self.clock = clock
        self._deadline = 0.0
        self._cancel: Cancel | None = None
        self._window: int | None = None

    def message(self, window: int, event: int, wparam: int, lparam: int) -> int | None:
        if event == QUERY:
            if self._cancel is None:
                self._deadline = self.clock() + 60
                self._cancel = self.pause()
                count = self.writing()
                if count and not lparam & CRITICAL:
                    self._window = window
                    text = "Finishing 1 file" if count == 1 else "Finishing changes to your files"
                    self.reason(window, text)
            return 1
        if event != END:
            return None
        if self._cancel is None:
            return 0
        cancel = self._cancel
        self._cancel = None
        try:
            if wparam and self._window and not lparam & CRITICAL:
                while self.writing() and (remaining := self._deadline - self.clock()) > 0:
                    self.sleep(min(0.05, remaining))
        finally:
            if self._window:
                self.reason(self._window, None)
                self._window = None
        if not wparam:
            cancel()
        return 0


@contextmanager
def server_window(hold: SessionEnd) -> Iterator[None]:
    """Use a hidden top-level window. A message-only window misses session broadcasts."""
    if sys.platform != "win32":
        yield
        return
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = w.HWND
    user.SetWindowLongPtrW.restype = ctypes.c_void_p
    user.CallWindowProcW.restype = ctypes.c_ssize_t
    callback = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    ready = Event()
    closing = Event()
    hwnd = w.HWND()

    def watch() -> None:
        def receive(window: int, event: int, first: int, second: int) -> int:
            # Never propagate a Python exception out of a Windows callback.
            if event in (QUERY, END):
                with suppress(Exception):
                    return int(hold.message(window, event, first, second) or 0)
                return int(event == QUERY)
            if event == 0x10:  # WM_CLOSE
                user.PostQuitMessage(0)
                return 0
            return int(
                user.CallWindowProcW(
                    ctypes.c_void_p(previous),
                    w.HWND(window),
                    w.UINT(event),
                    w.WPARAM(first),
                    w.LPARAM(second),
                )
            )

        procedure: Any = callback(receive)
        hwnd.value = user.CreateWindowExW(
            0,
            "STATIC",
            "BeatNeat background server",
            w.DWORD(0x80000000),
            0,
            0,
            0,
            0,
            None,
            None,
            None,
            None,
        )
        previous = None
        try:
            if not hwnd:
                return
            previous = user.SetWindowLongPtrW(hwnd, -4, ctypes.cast(procedure, ctypes.c_void_p))
            if not previous:
                return
            ready.set()
            message = w.MSG()
            while not closing.is_set() and user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user.DispatchMessageW(ctypes.byref(message))
        finally:
            if previous:
                user.SetWindowLongPtrW(hwnd, -4, ctypes.c_void_p(previous))
            if hwnd:
                user.DestroyWindow(hwnd)
            ready.set()

    thread = Thread(target=watch, daemon=True, name="BeatNeat session messages")
    thread.start()
    ready.wait(2)
    try:
        yield
    finally:
        closing.set()
        if hwnd and thread.is_alive():
            user.PostMessageW(hwnd, 0x10, 0, 0)
        thread.join(timeout=2)
