"""SQLite release checks in the desktop (0.7.95).

The desktop monitors for SQLite updates and updates SQLite for the user automatically, the same
way it checks for new versions of BeatNeat.
:class:`DesktopSqliteMonitor` is :class:`ui.update_checks.DesktopUpdateScheduler`'s twin for
SQLite: one single-shot ``QTimer`` decides on the GUI thread
(:func:`application.sqlite_updates.plan_next_sqlite_check`, paced by ``update_check_schedule``),
and a due check (``sqlite_auto_update`` = ``automatic`` or ``notify``) runs off the GUI thread on a
:class:`ui.service_task.TaskRunner`. While a job or a maintenance action runs (or Safe Mode is on)
it waits and tries again in five minutes, so an automatic update is never staged during a write.
``changed`` is emitted on the GUI thread after each check; the window then refreshes the SQLite
status line in Settings > Appearance & diagnostics > Maintenance and the strip's SQLite notice.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import Final

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.application.maintenance_activity import MaintenanceActivity
from beatneat.application.sqlite_updates import (
    SqliteUpdateError,
    SqliteUpdates,
    plan_next_sqlite_check,
)
from beatneat.application.update_schedule import (
    BUSY_RETRY,
    IDLE_RECHECK,
    MINIMUM_GAP,
    utc_now,
)
from beatneat.config import UserSettings
from beatneat.ui import thread_lifetime
from beatneat.ui.service_task import TaskRunner

STARTUP_DELAY_MS: Final = 20_000


class DesktopSqliteMonitor(QObject):
    """Scheduled and explicit SQLite checks of the desktop (see the module)."""

    changed = Signal(object)

    def __init__(
        self,
        parent: QObject,
        *,
        updates: SqliteUpdates,
        settings: Callable[[], UserSettings],
        busy: Callable[[], bool],
        now: Callable[[], datetime] = utc_now,
        startup_delay_ms: int = STARTUP_DELAY_MS,
        busy_retry_ms: int = int(BUSY_RETRY.total_seconds() * 1000),
    ) -> None:
        super().__init__(parent)
        self.updates = updates
        self._settings = settings
        self._busy = busy
        self._now = now
        self._startup_delay_ms = max(0, startup_delay_ms)
        self._busy_retry_ms = max(1, busy_retry_ms)
        self.started_at: datetime | None = None
        self._enabled = False
        self._last_attempt: float | None = None
        self.checks_started = 0
        self._timer = QTimer(self)
        self._timer.setObjectName("sqliteCheckScheduleTimer")
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timer)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.busy_changed.connect(self._on_busy_changed)

    @property
    def running(self) -> bool:
        return self._runner.busy

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self) -> None:
        if self._enabled:
            return
        self._enabled = True
        self.started_at = self._now()
        self._plan(minimum_ms=self._startup_delay_ms)

    def stop(self) -> None:
        self._enabled = False
        self._timer.stop()
        self._runner.discard()

    def shutdown(self, *, wait_ms: int = 2_000) -> None:
        self.stop()
        if self._runner.busy:
            thread_lifetime.release_threads_before_destruction(self, wait_ms=wait_ms)

    def reschedule(self) -> None:
        if self._enabled and not self._runner.busy:
            self._plan()

    def check_now(self, activity: MaintenanceActivity | None = None) -> bool:
        """The user's own check (Check SQLite Now); False while one runs or a job runs."""

        if self._runner.busy or self._busy():
            return False
        self._start("manual", activity)
        return True

    def _plan(self, *, minimum_ms: int = 0) -> None:
        if not self._enabled:
            return
        settings = self._settings()
        now = self._now()
        state = self.updates.store.load()
        plan = plan_next_sqlite_check(
            settings.update_check_schedule,
            settings.sqlite_auto_update,
            state,
            started_at=self.started_at,
            now=now,
        )
        deferred = (state.stage or {}).get("outcome") == "deferred_writes"
        if plan.due_at is None and not deferred:
            self._timer.stop()
            return
        limit_ms = int((BUSY_RETRY if deferred else IDLE_RECHECK).total_seconds() * 1000)
        remaining_ms = (
            limit_ms if plan.due_at is None else int((plan.due_at - now).total_seconds() * 1000)
        )
        self._timer.start(min(max(remaining_ms, minimum_ms, 0), limit_ms))

    @Slot()
    def _on_timer(self) -> None:
        if not self._enabled or self._runner.busy:
            return
        settings = self._settings()
        if self._busy():
            self._timer.start(self._busy_retry_ms)
            return
        state = self.updates.store.load()
        if (state.stage or {}).get("outcome") == "deferred_writes":
            self._start("deferred")
            return
        now = self._now()
        plan = plan_next_sqlite_check(
            settings.update_check_schedule,
            settings.sqlite_auto_update,
            state,
            started_at=self.started_at,
            now=now,
        )
        if plan.due_at is None or plan.due_at > now:
            self._plan()
            return
        if self._last_attempt is not None:
            since = time.monotonic() - self._last_attempt
            if since < MINIMUM_GAP.total_seconds():
                self._timer.start(int((MINIMUM_GAP.total_seconds() - since) * 1000) + 1)
                return
        self._start("scheduled")

    def _start(self, trigger: str, activity: MaintenanceActivity | None = None) -> None:
        self._last_attempt = time.monotonic()
        self.checks_started += 1
        updates = self.updates
        auto_update = self._settings().sqlite_auto_update

        def check() -> object:
            # The GUI thread saw no job running before it started this check; staging touches
            # only the staged-package folder beside the database, never the database itself.
            if trigger == "deferred":
                return updates.retry_deferred_stage(auto_update=auto_update, idle=lambda: True)
            try:
                return updates.check(auto_update=auto_update, idle=lambda: True, trigger=trigger)
            except SqliteUpdateError as exc:
                return {"failure": f"{exc} [{exc.kind}]"}

        def work(_progress: object) -> object:
            if activity is None:
                return check()
            activity.record("STARTED")
            try:
                outcome = check()
            except Exception as exc:
                activity.record("FAILED", type(exc).__name__)
                raise
            failure = outcome.get("failure") if isinstance(outcome, dict) else None
            if failure:
                activity.record("FAILED", str(failure))
            else:
                activity.record("COMPLETED", "Checked available SQLite releases")
            return outcome

        self._runner.start(f"sqlite_check_{trigger}", work)

    @Slot(bool)
    def _on_busy_changed(self, busy: bool) -> None:
        if not busy and self._enabled and not self._timer.isActive():
            self._plan()

    @Slot(str, object)
    def _on_succeeded(self, _phase: str, outcome: object) -> None:
        self._plan()
        self.changed.emit(outcome)

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        self._timer.start(self._busy_retry_ms)
        self.changed.emit({"failure": message})


__all__ = ["STARTUP_DELAY_MS", "DesktopSqliteMonitor"]
