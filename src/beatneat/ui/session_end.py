"""Pause only jobs in this window for Windows session end."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QAbstractNativeEventFilter, QByteArray, QEventLoop
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.application.session_end import Cancel, SessionEnd

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.window_jobs import WindowJob


class DesktopPause:
    def __init__(self, window: MainWindow) -> None:
        self.window = window

    def jobs(self) -> list[WindowJob[Any]]:
        jobs = [*self.window.controller_jobs(), *self.window.tool_jobs()]
        return list({id(job): job for job in jobs}.values())

    def writing(self) -> int:
        return sum(
            1
            for job in self.jobs()
            if job.controls.writes_files and job.active() and job.shown_state() != "paused"
        )

    def pause(self) -> Cancel:
        held = []
        for job in self.jobs():
            if job.can_pause() and job.pause() and job.cancellation is not None:
                held.append((job, job.cancellation))

        def cancel() -> None:
            current = self.jobs()
            for item, token in held:
                if (
                    item in current
                    and item.active()
                    and item.cancellation is token
                    and item.state == "paused"
                ):
                    item.continue_()

        return cancel


def _tick(seconds: float) -> None:
    # 0.9.10: held meanwhile. This can run inside the event of a window that nobody holds, and the
    # collector's timer may have its turn here.
    held = QApplication.topLevelWidgets()
    QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents, 10)
    del held
    time.sleep(seconds)


class _SessionMessages(QAbstractNativeEventFilter):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.handle = int(window.winId())
        pause = DesktopPause(window)
        self.hold = SessionEnd(pause.pause, pause.writing, sleep=_tick)

    def nativeEventFilter(
        self, eventType: QByteArray | bytes | bytearray | memoryview, message: int
    ) -> tuple[bool, int]:
        kind = eventType.data() if isinstance(eventType, QByteArray) else bytes(eventType)
        if kind == b"windows_generic_MSG" and message:
            from ctypes import wintypes as w

            native = w.MSG.from_address(int(message))
            if native.hWnd == self.handle:
                with suppress(RuntimeError, OSError):
                    self.hold.message(self.handle, native.message, native.wParam, native.lParam)
        # Qt still receives the event and can perform its normal session cleanup.
        return False, 0


@contextmanager
def watch_session(app: QApplication, window: MainWindow) -> Iterator[None]:
    if (
        sys.platform != "win32"
        or not isinstance(window, QWidget)
        or app.platformName() != "windows"
    ):
        yield
        return
    watcher = _SessionMessages(window)
    app.installNativeEventFilter(watcher)
    try:
        yield
    finally:
        app.removeNativeEventFilter(watcher)
