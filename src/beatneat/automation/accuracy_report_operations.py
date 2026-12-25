"""The accuracy report and the model refit as automation operations, and their schedule.

* ``library.accuracy_report.run`` makes and stores a report (``application/accuracy_report``);
  ``.latest`` and ``.history`` read them.
* ``library.evidence_confidence.refit.preview`` / ``.execute`` / ``.undo``
  (``application/evidence_confidence_refit``) refit the evidence confidence on the owner's
  decisions, only on an explicit confirmation.
* 0.8.59: the report and the refit preview take a run's checkpoint hooks (``checkpoint``, the
  position a stopped run saved, and ``save_checkpoint``), so Continue goes on after the last
  finished batch or fit instead of starting again.
* The API server's monitor (``ManifestCheckMonitor`` with :func:`decide_monthly`) submits the
  report as an operation run (transport ``schedule``) once a month under
  ``accuracy_report_schedule``; never while the server drains, never twice at once, and never a
  refit.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from beatneat.application import accuracy_report, evidence_confidence_refit
from beatneat.application.manifest_schedule import ManifestCheckStateStore

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_WRITER = "needs the database writer to store its result"


def _require_writer(service: AutomationService, what: str) -> None:
    if not service.derived_writes_allowed():
        raise ValueError(f"{what} {_WRITER}: run it through the background server.")


def run_report(
    service: AutomationService,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
    restart_count: Callable[[], None] | None = None,
) -> dict[str, Any]:
    _require_writer(service, "The accuracy report")
    return accuracy_report.run_report(
        service.session_factory,
        service._settings(),
        model=evidence_confidence_refit.active_model_of(service.session_factory),
        is_cancelled=is_cancelled,
        progress=progress,
        checkpoint=checkpoint,
        save_checkpoint=save_checkpoint,
        restart_count=restart_count,
    )


def _state_store(service: AutomationService) -> ManifestCheckStateStore:
    return ManifestCheckStateStore(service.paths.data_dir / accuracy_report.STATE_FILE_NAME)


def latest(service: AutomationService) -> dict[str, Any]:
    document = accuracy_report.latest_report(service.session_factory)
    settings = service._settings()
    document["schedule"] = accuracy_report.schedule_document(
        settings, _state_store(service).last_handled(), datetime.now().astimezone()
    )
    window, threshold, rule = accuracy_report.report_settings(settings)
    document["settings"] = {
        "day": int(settings.accuracy_report_day),
        "time": settings.accuracy_report_time,
        "window_days": window,
        "threshold_percent": threshold,
        "refit_rule": rule,
        "minimum_sample": settings.accuracy_report_min_decisions,
    }
    document["model"] = evidence_confidence_refit.active_model_of(service.session_factory).name
    return document


def history(service: AutomationService, *, limit: int = 24) -> dict[str, Any]:
    if not 1 <= limit <= 120:
        raise ValueError("limit must be 1 to 120.")
    return accuracy_report.history(service.session_factory, limit=limit)


def preview_refit(
    service: AutomationService,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
    restart_count: Callable[[], None] | None = None,
) -> dict[str, Any]:
    _require_writer(service, "The refit preview")
    return evidence_confidence_refit.preview(
        service.session_factory,
        folds=evidence_confidence_refit.FOLDS,
        # The saved minimum; a Continue keeps the one its run started with (in ``checkpoint``).
        minimum=service._settings().confidence_refit_min_examples,
        is_cancelled=is_cancelled,
        progress=progress,
        checkpoint=checkpoint,
        save_checkpoint=save_checkpoint,
        restart_count=restart_count,
    )


def execute_refit(service: AutomationService, *, confirmation_id: str) -> dict[str, Any]:
    _require_writer(service, "Applying the refit")
    return evidence_confidence_refit.execute(
        service.session_factory, confirmation_id=confirmation_id
    )


def undo_refit(service: AutomationService, *, operation_id: str) -> dict[str, Any]:
    _require_writer(service, "Undoing the refit")
    return evidence_confidence_refit.undo(service.session_factory, operation_id=operation_id)


def submit_scheduled_report(service: AutomationService, scheduled_for: datetime) -> str | None:
    """Submit the month's report as a run (None: not now, or one is already running)."""

    if not service._writes_accepted_for_runs():
        return None
    runs = service.operation_runs
    active = runs.list_runs(status="active", operation=accuracy_report.OPERATION, limit=1)
    if int(active.get("total") or 0):
        return None
    # The state file records the month handled (``scheduled_for``); the run takes no argument.
    document = runs.submit(accuracy_report.OPERATION, {}, transport="schedule")
    run_id = document.get("run_id")
    if (
        isinstance(run_id, str)
        and run_id
        and document.get("persisted") is True
        and document.get("status") in {"queued", "running", "paused", "completed"}
    ):
        return run_id
    return None


def start_monitor(service: AutomationService, report: Callable[[str], None] | None) -> Any:
    """The API server's monthly report monitor (started beside the other schedules)."""

    from beatneat.application.manifest_schedule import ManifestCheckMonitor

    monitor = ManifestCheckMonitor(
        read_settings=lambda: accuracy_report.report_schedule(service._settings()),
        store=_state_store(service),
        submit=lambda moment: submit_scheduled_report(service, moment),
        decide_slot=accuracy_report.decide_monthly,
        label="accuracy report",
        thread_name="mp3-cleaner-accuracy-report",
        paused=service._update_checks_paused,
        report=report,
        first_delay_seconds=max(60.0, service.update_check_start_delay_seconds),
    )
    monitor.start()
    return monitor


__all__ = [
    "execute_refit",
    "history",
    "latest",
    "preview_refit",
    "run_report",
    "start_monitor",
    "submit_scheduled_report",
    "undo_refit",
]
