"""After a scan, offer the desktop's existing cover reader one idle turn."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.cover_facts_dialog import CoverFactsRead


def on_power_and_available() -> bool:
    """Windows must report AC power and allow notifications (no fullscreen game or talk)."""
    if sys.platform != "win32":
        return False
    try:
        # SYSTEM_POWER_STATUS starts with ACLineStatus and occupies twelve bytes.
        power = (ctypes.c_ubyte * 12)()
        state = ctypes.c_int()
        return (
            bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)))
            and power[0] == 1
            and ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0
            and state.value == 5  # QUNS_ACCEPTS_NOTIFICATIONS
        )
    except (AttributeError, OSError):
        return False


def _start_remaining(service: AutomationService) -> dict[str, Any]:
    """Worker thread. Never resume somebody's paused selection or reread known pictures."""
    status = service.cover_facts_status()
    left = (status.get("coverage") or {}).get("tracks_without_facts")
    if (
        status.get("active_runs") != []
        or type(left) is not int
        or left <= 0
        or not on_power_and_available()
    ):
        return {}
    service.operation_runs.background = True
    return dict(service.start_cover_facts_read({})["run"])


class IdleCoverFacts(QObject):
    """One request per successful scan. A paused or stopped job needs a person to continue."""

    def __init__(self, read: CoverFactsRead, idle: Callable[[], bool]) -> None:
        super().__init__(read)
        self.job = read.run_job
        self.can_start = idle
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.tick)
        self.queued = self.following = False
        self.job.finished.connect(self._ended)

    def after_scan(self) -> None:
        if not self.following and not self.job.active and not self.job.can_continue:
            self.queued = True
            self.timer.start()

    def tick(self) -> None:
        job = self.job
        if self.following:
            if not job.active:
                self.shutdown()
            elif not on_power_and_available() and not job.command_pending:
                job.pause()
            return
        if not self.queued:
            return
        if job.active or job.can_continue or job.lost_run_id:
            self.shutdown()
        elif self.can_start() and on_power_and_available():
            self.queued = False
            self.following = job.start({}, local_start=_start_remaining)
            if not self.following:
                self.shutdown()

    def _ended(self, _run: object) -> None:
        self.shutdown()

    def shutdown(self) -> None:
        self.queued = self.following = False
        self.timer.stop()
