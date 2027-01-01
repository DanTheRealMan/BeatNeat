"""What closing the window does to the long jobs it started (0.8.62): one policy, every route.

Every long job has Start, Pause, Continue and Cancel, and Pause keeps the
progress on disk and survives closing the window. Until 0.8.62 the routes disagreed: a track
menu's server job kept running, the Duplicates comparison paused, and an operation run on the
automation server was left running on purpose. Now:

* **Jobs that run in the window's own process** can't go on once the window is gone, so closing
  always pauses them at their next safe point, whatever the setting says:

  - the window's own jobs (a scan, fingerprinting, identification, a conversion ...): the close
    loop in ``MainWindow.closeEvent`` asks each to stop at its safe point and waits for it; the
    job keeps what is left on disk (``ui/durable_job.py``);
  - operation runs of the window's own automation services (an accuracy report, a refit, a
    leveling or conversion batch, a check-up, Check matched tracks against MusicBrainz ...):
    each is asked to pause (``OperationRunManager.pause_live_runs``) and waited for a few
    seconds (``pause_local_runs``); its run keeps its saved position for Continue, and one that
    does not end in time is recorded interrupted at the next start and continues from its last
    saved item;
  - 0.9.11: one that still changes the library, and every other change of this window, is waited
    for longer (``ui/desktop_end``), since writing is not given back before it has ended.

* **Jobs this window started or continued on the automation server** (``FOLLOWED_RUNS``: a
  track menu's fingerprinting or identification, Full Auto, a removal, Plex sync, a tool's run,
  a run continued from Home ...) follow the setting "When you close the window during a server
  job" (``server_job_on_window_close``): keep them running there (the provisional default,
  ``DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE``), or pause each one at its next safe point
  (``pause_server_runs``: one Pause per run, a short timeout, never an error). A run that can't
  hold part-way keeps running either way. Jobs another program started on the server are never
  touched.

Nothing here reads or writes the database on the GUI thread: local runs are paused in memory,
and a server run's Pause is one request to the local server.
"""

from __future__ import annotations

import time
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from beatneat.automation.desktop_server import (
    CLOSE_PAUSE_TIMEOUT_SECONDS,
    FOLLOWED_RUNS,
    FollowedRuns,
)
from beatneat.logging import diagnostic_event
from beatneat.ui.desktop_end import ChangesHere, wait_for_changes

if TYPE_CHECKING:
    from beatneat.automation.runs import OperationRunManager

# How long closing waits, in all, for the window's own runs to reach their safe point.
LOCAL_PAUSE_WAIT_SECONDS: Final = 5.0
KEEP_RUNNING: Final = "keep_running"
PAUSE: Final = "pause"


@dataclass(slots=True)
class CloseReport:
    """What closing did (for the diagnostic log and tests): run ids by outcome."""

    local_paused: list[str] = field(default_factory=list)
    local_still_running: list[str] = field(default_factory=list)
    # 0.9.11: what still changed the library when the close waited no longer (internal names).
    still_writing: list[str] = field(default_factory=list)
    server_paused: list[str] = field(default_factory=list)
    server_kept: list[str] = field(default_factory=list)
    server_unanswered: list[str] = field(default_factory=list)


class LocalRunManagers:
    """The run managers of the window's own automation services (weakly held: a service the
    window no longer uses goes, and a manager whose runs still work stays alive by them)."""

    def __init__(self) -> None:
        self._managers: weakref.WeakSet[OperationRunManager] = weakref.WeakSet()

    def add(self, manager: OperationRunManager) -> None:
        self._managers.add(manager)

    def managers(self) -> tuple[OperationRunManager, ...]:
        return tuple(self._managers)


def pause_local_runs(
    managers: Iterable[OperationRunManager],
    report: CloseReport,
    *,
    wait_seconds: float = LOCAL_PAUSE_WAIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Pause every run of the window's own services at its next safe point (always, whatever
    the setting), then wait for them, ``wait_seconds`` in all (in memory only)."""

    asked: list[tuple[OperationRunManager, str]] = []
    for manager in managers:
        asked.extend((manager, run_id) for run_id in manager.pause_live_runs())
    deadline = clock() + max(0.0, wait_seconds)
    for manager, run_id in asked:
        if manager.wait_live(run_id, max(0.0, deadline - clock())):
            report.local_paused.append(run_id)
        else:
            report.local_still_running.append(run_id)


def pause_server_runs(
    choice: str,
    report: CloseReport,
    *,
    followed: FollowedRuns = FOLLOWED_RUNS,
    timeout: float = CLOSE_PAUSE_TIMEOUT_SECONDS,
) -> None:
    """Apply the setting to the server runs this window started or continued: with "Pause it"
    one Pause each (a short timeout; a run that can't hold part-way, or a server that does not
    answer, keeps it running); with "Keep it running on the server" nothing is sent."""

    for run in followed.runs():
        if choice != PAUSE or run.can_pause is False:
            report.server_kept.append(run.run_id)
            continue
        try:
            run.client.pause_for_close(run.run_id, timeout=timeout)
        except Exception as error:  # closing never fails on the server's answer
            report.server_unanswered.append(run.run_id)
            diagnostic_event(
                "window_close_server_run_not_paused",
                operation=run.operation,
                error_type=type(error).__name__,
            )
        else:
            report.server_paused.append(run.run_id)
        finally:
            followed.forget(run.run_id)


def apply_close_policy(
    choice: str,
    managers: Iterable[OperationRunManager],
    *,
    followed: FollowedRuns = FOLLOWED_RUNS,
    wait_seconds: float = LOCAL_PAUSE_WAIT_SECONDS,
    timeout: float = CLOSE_PAUSE_TIMEOUT_SECONDS,
    writer: ChangesHere | None = None,
    deadline: float | None = None,
) -> CloseReport:
    """The window is closing (its close was allowed): pause its own runs, apply the setting to
    its server runs, then wait until ``deadline`` for what still changes the library here (see
    the module)."""

    report = CloseReport()
    held = tuple(managers)
    pause_local_runs(held, report, wait_seconds=wait_seconds)
    pause_server_runs(choice, report, followed=followed, timeout=timeout)
    if deadline is not None:
        report.still_writing.extend(wait_for_changes(held, writer, deadline=deadline))
    if any(
        (
            report.local_paused,
            report.local_still_running,
            report.still_writing,
            report.server_paused,
            report.server_kept,
            report.server_unanswered,
        )
    ):
        diagnostic_event(
            "window_close_jobs",
            choice=choice,
            local_paused=len(report.local_paused),
            local_still_running=len(report.local_still_running),
            still_writing=", ".join(report.still_writing),
            server_paused=len(report.server_paused),
            server_kept_running=len(report.server_kept),
            server_not_answered=len(report.server_unanswered),
        )
    return report


__all__ = [
    "KEEP_RUNNING",
    "LOCAL_PAUSE_WAIT_SECONDS",
    "PAUSE",
    "CloseReport",
    "LocalRunManagers",
    "apply_close_policy",
    "pause_local_runs",
    "pause_server_runs",
]
