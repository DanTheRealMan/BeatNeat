"""The current writer's startup checks on Home, separate from retryable Activity rows."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

_CHECKS = {
    "transactions_error": "interrupted changes",
    "interrupted_jobs_error": "interrupted scans and research",
    "plex_history_repair_error": "Plex history",
    "maintenance_activity_error": "interrupted maintenance",
    "settings_conversion_error": "settings from older versions",
    "operation_runs_error": "interrupted operations",
    "restart_resume_error": "resuming paused work",
}


def _since(started: datetime | None) -> str:
    if started is None:
        return ""
    try:
        return f" since {started.astimezone():%d %b %Y at %H:%M}"
    except (ValueError, OSError, OverflowError):
        return ""


def failed_checks_line(
    steps: tuple[str, ...], started: datetime | None, *, server: bool = False
) -> str:
    """Whole checks need a restart. A waiting file has its own Try again now in Activity."""
    writer = "Server" if server else "BeatNeat"
    action = "Restart the server" if server else "Restart BeatNeat"
    checks = ", ".join(dict.fromkeys(steps)) or "interrupted changes"
    return f"{writer} checks unfinished{_since(started)} · {checks}. {action} to try again."


@dataclass(frozen=True, slots=True)
class ServerRecovery:
    """Only copy plain status into the window. The report can include private file names."""

    requested: int
    runs: int = 0
    text: str = ""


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
        text = f"The server has been checking interrupted changes{_since(started)}."
        return ServerRecovery(requested, runs, text)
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
                steps.append(_CHECKS.get(key, "interrupted work"))
    if not steps and state != "failed":
        return ServerRecovery(requested, runs)
    return ServerRecovery(requested, runs, failed_checks_line(tuple(steps), started, server=True))
