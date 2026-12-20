"""The current writer's startup checks on Home, separate from retryable Activity rows."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from beatneat.messages import display_date, display_time, viewing_draft
from beatneat.ui import review_messages as msg

_CHECKS = {
    "transactions_error": msg.RECOVERY_CHECK_CHANGES,
    "interrupted_jobs_error": msg.RECOVERY_CHECK_JOBS,
    "plex_history_repair_error": msg.RECOVERY_CHECK_PLEX,
    "maintenance_activity_error": msg.RECOVERY_CHECK_MAINTENANCE,
    "settings_conversion_error": msg.RECOVERY_CHECK_SETTINGS,
    "operation_runs_error": msg.RECOVERY_CHECK_OPERATIONS,
    "restart_resume_error": msg.RECOVERY_CHECK_RESUME,
}


def _since(started: datetime | None) -> str:
    if started is None:
        return ""
    try:
        local = started.astimezone()
        if viewing_draft():
            return msg.RECOVERY_SINCE(day=display_date(local), time=display_time(local))
        return msg.RECOVERY_SINCE(day=local.strftime("%d %b %Y"), time=local.strftime("%H:%M"))
    except (ValueError, OSError, OverflowError):
        return ""


def failed_checks_line(
    steps: tuple[str, ...], started: datetime | None, *, server: bool = False
) -> str:
    """Whole checks need a restart. A waiting file has its own Try again now in Activity."""
    names = {item.text: item for item in (*_CHECKS.values(), msg.RECOVERY_CHECK_WORK)}
    checks = ", ".join(names[step]() if step in names else step for step in dict.fromkeys(steps))
    failure = msg.RECOVERY_SERVER_FAILED if server else msg.RECOVERY_LOCAL_FAILED
    return failure(since=_since(started), checks=checks or msg.RECOVERY_CHECK_CHANGES())


@dataclass(frozen=True, slots=True)
class ServerRecovery:
    """Only copy plain status into the window. The report can include private file names."""

    requested: int
    runs: int = 0
    started: datetime | None = None
    checking: bool = False
    failed: tuple[str, ...] | None = None

    @property
    def text(self) -> str:
        """Render on the display thread, after the server worker has returned."""
        if self.checking:
            return msg.RECOVERY_RUNNING(since=_since(self.started))
        if self.failed is not None:
            return failed_checks_line(self.failed, self.started, server=True)
        return ""


def server_recovery(requested: int, recovery: object) -> ServerRecovery:
    if not isinstance(recovery, Mapping):
        return ServerRecovery(requested)
    runs = recovery.get("runs")
    if type(runs) is not int or runs < 0:
        runs = 0
    stamp = recovery.get("started_at")
    try:
        started = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
    except ValueError:
        started = None

    # A new run can still carry the previous run's summary until it finishes.
    state = recovery.get("state")
    if state == "running":
        return ServerRecovery(requested, runs, started, checking=True)
    summary = recovery.get("summary")
    steps: list[str] = []
    if state in ("completed", "failed") and isinstance(summary, Mapping):
        transactions = summary.get("transactions")
        if isinstance(transactions, Mapping):
            failures = transactions.get("step_failures")
            if isinstance(failures, (tuple, list)):
                for failure in failures:
                    name = failure.get("step") if isinstance(failure, Mapping) else None
                    if isinstance(name, str) and name:
                        steps.append(name)
        for key, value in summary.items():
            if isinstance(key, str) and key.endswith("_error") and value:
                if key == "interrupted_jobs_error":
                    jobs = summary.get("interrupted_jobs_steps")
                    if (
                        isinstance(jobs, (list, tuple))
                        and jobs
                        and all(isinstance(job, str) and job for job in jobs)
                    ):
                        steps.extend(jobs)
                        continue
                steps.append(_CHECKS.get(key, msg.RECOVERY_CHECK_WORK).text)
    if not steps and state != "failed":
        return ServerRecovery(requested, runs)
    return ServerRecovery(requested, runs, started, failed=tuple(steps))
