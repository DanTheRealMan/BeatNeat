"""A small local projection of the server. Never open the library to draw an icon.

Even Activity's last-finished note can call a reader. Take only live counters and the
last *already calculated* whole-job progress, never arguments, paths or recovery text.
The startup observer and publisher work before HTTP or the main service are imported.
"""

from __future__ import annotations

from dataclasses import replace
from threading import Lock
from typing import TYPE_CHECKING

from beatneat.application.service_control import Job, JobCommand, PanelFacts, Snapshot, Writer
from beatneat.application.startup_progress import StartupEvent, StartupStep

if TYPE_CHECKING:
    from beatneat.application.tray_health import HealthFacts
    from beatneat.automation.service import AutomationService


class LocalStatus:
    """An immutable observation per change. Its sequence belongs to one process only."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._health_gate = Lock()
        self._service: AutomationService | None = None
        self._starting = StartupStep.PROGRAM.value
        self._update = False
        self._last = Snapshot()
        self._review_port: int | None = None

    def startup(self, event: StartupEvent) -> None:
        if event.state == "working":
            with self._lock:
                if self._service is None:
                    self._starting = event.step.value

    def attach(self, service: AutomationService, *, review_port: int | None = None) -> None:
        with self._lock:
            self._service = service
            self._review_port = review_port

    def update_waiting(self) -> None:
        with self._lock:
            self._update = True

    def panel_facts(self) -> PanelFacts | None:
        """Use the same bounded data drive check as Health, never music or recovery folders."""
        facts = self.health_facts(folders=False)
        if facts is None:
            return None
        return PanelFacts(
            facts.backup_time, facts.database_bytes, facts.data_free, facts.space_level
        )

    def health_facts(self, *, folders: bool) -> HealthFacts | None:
        """The server alone may look at its saved folders, on an explicit check."""
        from beatneat.automation.tray_health import read_health

        with self._lock:
            service = self._service
        if service is None:
            return None
        return read_health(service, self._health_gate, folders=folders)

    def snapshot(self) -> Snapshot:
        with self._lock:
            current = self._read()
            if current != replace(self._last, sequence=0):
                self._last = replace(current, sequence=self._last.sequence + 1)
            return self._last

    def control(self, action: JobCommand, job: Job) -> None:
        """An explicit local choice uses the same manager and writer fence as the desktop."""
        from beatneat.automation.writer_permit import WriterPermit

        with self._lock:
            service = self._service
        if service is None or not job.permits(action):
            raise ValueError("No job to control.")
        runs = service.operation_runs
        permit = WriterPermit.admit(service)
        if permit is None or self.snapshot().work.control != job:
            raise ValueError("The writer or job changed.")
        with runs.fenced(permit):
            if action == "pause_job":
                runs.pause(job.run_id, running_segment=job.segment)
            elif action == "continue_job":
                runs.resume(job.run_id, paused_segment=job.segment)
            elif action == "cancel_job":
                if job.paused:
                    runs.cancel(job.run_id, paused_segment=job.segment)
                else:
                    runs.cancel(job.run_id, running_segment=job.segment)
            else:
                raise ValueError("Unknown job choice.")

    def _read(self) -> Snapshot:
        service = self._service
        if service is None or service.writer_readiness is None:
            return Snapshot(starting=self._starting, update=self._update)
        document = service.writer_readiness.document()
        state = document.get("state")
        recovery = document.get("recovery") or {}
        problems = recovery.get("state") == "failed" or any(
            name.endswith("_error") for name in recovery.get("summary") or {}
        )
        writer: Writer = "unknown"
        if state == "ready" or document.get("lease_held"):
            writer = "server"
        elif holder := getattr(service.writer_lease, "other_holder_record", None):
            writer = "window" if holder.kind == "desktop app" else "another"
        work = service.operation_runs.local_progress()
        # Include direct calls without counting background runs twice.
        active = service.activity.activities_in_flight()
        if (
            state != "ready"
            or self._update
            or problems
            or active > work.running
            or work.running > 1
        ):
            work = replace(work, control=None)
        return Snapshot(
            starting=StartupStep.RECOVERY.value if state == "recovering" else "",
            writer=writer,
            writing=service.activity.media_writes_in_flight() > 0,
            attention=problems,
            stopping=state in {"draining", "drained"},
            update=self._update,
            work=replace(work, running=max(work.running, active)),
            review_port=self._review_port,
        )
