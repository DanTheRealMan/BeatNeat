"""The window's integrity check: the run it follows (0.8.63, for Check files again).

The Integrity check page (``ui/integrity_check_page``) starts ``library.integrity_recheck.run``
through it. Like every long job, the check is an operation run (``OperationRunJob``) in this
window's service while it holds the writer, else on the automation server. **Pause** ends the
run's segment after the files being read and keeps the run for **Continue**, also after a restart
(``follow_paused`` finds it at start-up). **Cancel** ends it and forgets its place; every verdict
saved so far stays. Closing the main window pauses a check of its own service.

0.9.10: when the server stops answering, the check may go on there. ``lost`` says so, and the
run is looked for again until it is found: its row says how it goes, also without the server.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, QTimer, Slot

from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.integrity_recheck.run"
JOB_KEY: Final = "integrity_recheck"
JOB_LABEL: Final = "Checking files for damage"
WRITE_POLL_MS: Final = 1_000
CLOSE_WAIT_SECONDS: Final = 5.0
LOOK_AGAIN_MS: Final = 5_000
_FOLLOWED: Final = frozenset({"queued", "running", "paused", "interrupted"})


class IntegrityRecheck(QObject):
    """The check: an operation run the window follows (see the module). Made by the main window;
    it outlives the page (the activity strip and Home follow it)."""

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        writes_running: Callable[[], bool] | None = None,
        server_factory: ServerFactory = lambda: None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = service_factory
        self._writes_running = writes_running
        self._writes = threading.Event()
        self._closed = False
        self.run_job = OperationRunJob(
            self,
            self._service,
            OPERATION,
            key=JOB_KEY,
            label=JOB_LABEL,
            unit="files",
            server_factory=server_factory,
            poll_milliseconds=500,
        )
        self._write_timer = QTimer(self)
        self._write_timer.setInterval(WRITE_POLL_MS)
        self._write_timer.timeout.connect(self._poll_writes)
        self.run_job.changed.connect(self._follow_writes)
        self._run_id = ""  # the run it follows, or followed when the server stopped answering
        self._look_again = QTimer(self)
        self._look_again.setSingleShot(True)
        self._look_again.setInterval(LOOK_AGAIN_MS)
        self._look_again.timeout.connect(self._find_run)
        self.run_job.changed.connect(self._remember_run)
        self._probe = TaskRunner(self)
        self._probe.succeeded.connect(self._on_probe)

    def fitting_repairs(self, paths: list[Path]) -> dict[str, tuple[str, ...]]:
        """A read-only check on the results worker, separate from the later confirmation."""
        from beatneat.automation.repair_files import RepairFiles

        if not paths:
            return {}
        check = RepairFiles(self._factory())
        fits = {}
        for path in paths:
            if self._closed:
                break
            try:
                fits[str(path)] = check.fitting_repairs(path)
            except (OSError, ValueError):
                fits[str(path)] = ("unavailable",)
        return fits

    def _service(self) -> AutomationService:
        """This window's service (on a worker thread): the check waits for the window's writes."""

        service = self._factory()
        service.desktop_writes_running = self._writes.is_set
        return service

    @property
    def lost(self) -> bool:
        """The check was running when its server stopped answering."""

        return bool(self._run_id) and bool(self.run_job.error) and not self.run_job.run

    @Slot()
    def _remember_run(self) -> None:
        run_id = str(self.run_job.run.get("run_id") or "")
        if run_id:
            self._run_id = run_id
        elif not self.run_job.error:  # a new check
            self._run_id = ""
        if self.lost and not self.run_job.active and not self._closed:
            self._look_again.start()

    @Slot()
    def _find_run(self) -> None:
        if self.lost and not self._closed:
            self.run_job.attach(self._run_id)

    @Slot()
    def _poll_writes(self) -> None:
        running = bool(self._writes_running()) if self._writes_running is not None else False
        if running:
            self._writes.set()
        else:
            self._writes.clear()

    @Slot()
    def _follow_writes(self) -> None:
        if self._closed:
            return
        if self.run_job.active:
            self._poll_writes()
            if not self._write_timer.isActive():
                self._write_timer.start()
        else:
            self._write_timer.stop()

    def follow_paused(self, session_factory: sessionmaker[Session]) -> None:
        """Look for the newest check (one row, off the GUI thread); one left paused or
        interrupted, or running elsewhere, is followed, so the activity strip and Home offer its
        Continue after a restart."""

        if self._closed or self._probe.busy or self.run_job.run:
            return

        def read(_progress: Any) -> tuple[str, str] | None:
            from sqlalchemy import text

            with session_factory() as session:
                row = session.execute(
                    text(
                        "SELECT run_id, status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": OPERATION},
                ).first()
            return None if row is None else (str(row[0]), str(row[1]))

        self._probe.start("integrity_recheck_probe", read)

    @Slot(str, object)
    def _on_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or self.run_job.run:
            return
        run_id, status = result
        if status in _FOLLOWED:
            self.run_job.attach(run_id)

    def shutdown(self) -> None:
        """The main window is closing: a check of its own service pauses before its next file
        and is waited for (a few seconds), so it is kept for Continue."""

        if self._closed:
            return
        self._closed = True
        self._write_timer.stop()
        self._look_again.stop()
        self._probe.discard()
        self.run_job.pause_for_close(CLOSE_WAIT_SECONDS)
        self.run_job.shutdown()


__all__ = ["JOB_KEY", "JOB_LABEL", "OPERATION", "IntegrityRecheck"]
